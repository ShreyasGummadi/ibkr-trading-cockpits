"""IBKR async socket client wrapper using ib_async (TWS & IB Gateway)."""

from __future__ import annotations

import asyncio
import logging
import math
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
from ib_async import (
    IB,
    ComboLeg,
    Contract,
    Option,
    ScannerSubscription,
    Stock,
    TagValue,
)

from .config import PAPER_PORTS, TradingConfig
from .models import (
    AccountMetricsUSD,
    Bar,
    ExecutionMode,
    OptionContractQuote,
    OptionLegSpec,
    TrackedPosition,
)

logger = logging.getLogger(__name__)
ET_TZ = ZoneInfo("America/New_York")


def _finite_float(val: object, default: float = 0.0) -> float:
    try:
        f = float(val)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def _finite_int(val: object, default: int = 0) -> int:
    f = _finite_float(val, float(default))
    return int(f) if f >= 0 else default


class IBKRClient:
    """Async wrapper over ib_async.IB with paper/live port isolation and BAG helpers."""

    def __init__(self, cfg: TradingConfig, ib: IB | None = None) -> None:
        self.cfg = cfg
        self.ib = ib or IB()
        self.connected_port: int | None = None
        self.market_data_type: int = 1  # 1=Live, 3=Delayed
        self._iv_cache: dict[tuple[str, str], tuple[float, float, float]] = {}
        self._stream_tickers: dict[int, object] = {}
        self._last_account_metrics: AccountMetricsUSD | None = None
        self._acct_summary_subscribed: bool = False
        self._wire_ib_events()

    def _wire_ib_events(self) -> None:
        ev = getattr(self.ib, "errorEvent", None)
        if ev is not None:
            try:
                ev += self._on_ib_error
            except Exception:
                pass

    def _on_ib_error(
        self, req_id: Any, error_code: int, error_string: str, contract: Any = None
    ) -> None:
        if error_code == 1101:
            self._stream_tickers.clear()
            logger.info("IBKR connectivity restored (1101); reset option quote streams")

    @property
    def is_connected(self) -> bool:
        return bool(self.ib.isConnected())

    async def connect(
        self, readonly: bool = False, client_id_override: int | None = None
    ) -> int:
        """Connect to IB Gateway or TWS using mode-isolated candidate ports."""
        ports = self.cfg.ibkr.candidate_ports(self.cfg.mode.execution_mode)
        cid = client_id_override if client_id_override is not None else self.cfg.ibkr.client_id
        last_err: Exception | None = None
        for port in ports:
            if self.cfg.mode.execution_mode == ExecutionMode.PAPER_AUTO and port not in PAPER_PORTS:
                raise RuntimeError(f"Refusing live port {port} in paper_auto mode")
            try:
                await self.ib.connectAsync(
                    host=self.cfg.ibkr.host,
                    port=port,
                    clientId=cid,
                    timeout=self.cfg.ibkr.connect_timeout_sec,
                    readonly=readonly,
                    account=self.cfg.ibkr.account_id,
                )
                self.connected_port = port
                self._acct_summary_subscribed = False
                self.ib.reqMarketDataType(1)
                self.market_data_type = 1
                return port
            except Exception as exc:
                last_err = exc
                logger.warning("IBKR connect failed on %s:%s (%s)", self.cfg.ibkr.host, port, exc)
        raise ConnectionError(
            f"Unable to connect to IBKR ({self.cfg.mode.execution_mode.value}) on ports {ports}: {last_err}"
        )

    def disconnect(self) -> None:
        for ticker in list(self._stream_tickers.values()):
            try:
                self.ib.cancelMktData(ticker.contract)
            except Exception:
                pass
        self._stream_tickers.clear()
        self._acct_summary_subscribed = False
        if self.ib.isConnected():
            self.ib.disconnect()

    def set_market_data_type(self, data_type: int) -> None:
        """1 = Real-time OPRA/Live, 3 = Delayed (read-only diagnostics only unless opted in)."""
        self.ib.reqMarketDataType(data_type)
        self.market_data_type = data_type

    async def get_account_metrics_usd(self) -> AccountMetricsUSD:
        """Read IBKR account balances and convert CAD-denominated accounts to USD."""
        def _fallback_metrics() -> AccountMetricsUSD:
            if self._last_account_metrics is not None:
                return self._last_account_metrics
            return AccountMetricsUSD(
                account_id=self.cfg.ibkr.account_id or "OFFLINE",
                base_currency="USD",
                fx_cad_to_usd=self.cfg.ibkr.fallback_cad_to_usd,
                net_liq_usd=0.0,
                available_funds_usd=0.0,
                buying_power_usd=0.0,
            )

        if not self.is_connected:
            return _fallback_metrics()

        summary_fn = getattr(self.ib, "accountSummary", None)
        values = self.ib.accountValues(self.cfg.ibkr.account_id) or (
            summary_fn(self.cfg.ibkr.account_id) if callable(summary_fn) else []
        )
        if not values and not self._acct_summary_subscribed:
            self._acct_summary_subscribed = True
            try:
                values = await self.ib.accountSummaryAsync(self.cfg.ibkr.account_id)
            except Exception as exc:
                self._acct_summary_subscribed = False
                logger.warning("Account summary fetch failed (%s); using fallback metrics", exc)
                return _fallback_metrics()
        elif not values:
            return _fallback_metrics()

        acct_id = self.cfg.ibkr.account_id
        base_currency = "USD"
        net_liq = 0.0
        avail_funds = 0.0
        buying_power = 0.0
        fx_cad_usd = self.cfg.ibkr.fallback_cad_to_usd
        acct_type = "MARGIN"

        for item in values:
            if not acct_id and getattr(item, "account", ""):
                acct_id = item.account
            tag = getattr(item, "tag", "")
            curr = getattr(item, "currency", "")
            val = getattr(item, "value", "")

            if tag == "AccountType":
                acct_type = str(val).upper()
                if any(k in acct_type for k in ("TFSA", "RRSP", "RESP", "FHSA")):
                    logger.warning(
                        "WARNING: Registered Canadian account type detected (%s). Automated day trading should only run in Non-Registered Margin!",
                        acct_type,
                    )
            elif tag == "ExchangeRate" and curr == "CAD":
                try:
                    rate = float(val)
                    if rate > 0:
                        fx_cad_usd = rate
                except ValueError:
                    pass
            elif tag == "NetLiquidation":
                try:
                    if curr == "USD":
                        net_liq = float(val)
                        base_currency = "USD"
                    elif curr == "CAD" and net_liq == 0.0:
                        net_liq = float(val)
                        base_currency = "CAD"
                    elif curr == "BASE" and net_liq == 0.0:
                        net_liq = float(val)
                except ValueError:
                    pass
            elif tag == "AvailableFunds":
                try:
                    if curr in ("USD", "CAD", "BASE") and avail_funds == 0.0:
                        avail_funds = float(val)
                except ValueError:
                    pass
            elif tag == "BuyingPower":
                try:
                    if curr in ("USD", "CAD", "BASE") and buying_power == 0.0:
                        buying_power = float(val)
                except ValueError:
                    pass

        multiplier = fx_cad_usd if base_currency == "CAD" else 1.0
        res = AccountMetricsUSD(
            account_id=acct_id or "UNKNOWN",
            base_currency=base_currency,
            fx_cad_to_usd=fx_cad_usd,
            net_liq_usd=round(net_liq * multiplier, 2),
            available_funds_usd=round(avail_funds * multiplier, 2),
            buying_power_usd=round(buying_power * multiplier, 2),
            account_type=acct_type,
        )
        if res.net_liq_usd > 0:
            self._last_account_metrics = res
        return res

    async def run_market_scanners(
        self,
        scan_codes: tuple[str, ...] = (
            "TOP_PERC_GAIN",
            "TOP_PERC_LOSE",
            "HOT_BY_OPT_VOLUME",
            "MOST_ACTIVE",
        ),
        rows_per_scan: int = 15,
    ) -> list[str]:
        """Run IBKR US major stock scanners and return deduplicated ticker symbols."""
        symbols: list[str] = []
        seen: set[str] = set()
        for code in scan_codes:
            sub = ScannerSubscription(
                instrument="STK",
                locationCode="STK.US.MAJOR",
                scanCode=code,
                abovePrice=self.cfg.watchlist.min_underlying_price,
                aboveVolume=500000,
                numberOfRows=rows_per_scan,
            )
            try:
                rows = await self.ib.reqScannerDataAsync(sub)
            except Exception as exc:
                logger.warning("IBKR scanner %s failed: %s", code, exc)
                continue
            for item in rows:
                contract = getattr(getattr(item, "contractDetails", None), "contract", None)
                sym = getattr(contract, "symbol", "") if contract else ""
                if sym and sym not in seen:
                    seen.add(sym)
                    symbols.append(sym)
        return symbols

    async def fetch_intraday_bars(
        self,
        symbol: str,
        bar_size: str = "5 mins",
        duration: str = "2 D",
        use_rth: bool = True,
    ) -> list[Bar]:
        stock = Stock(symbol.upper(), "SMART", "USD")
        await self.ib.qualifyContractsAsync(stock)
        raw_bars = await self.ib.reqHistoricalDataAsync(
            stock,
            endDateTime="",
            durationStr=duration,
            barSizeSetting=bar_size,
            whatToShow="TRADES",
            useRTH=use_rth,
            formatDate=1,
        )
        bars: list[Bar] = []
        for b in raw_bars:
            dt = b.date
            if isinstance(dt, str):
                dt = datetime.fromisoformat(dt)
            if isinstance(dt, datetime):
                ts = dt.replace(tzinfo=ET_TZ) if dt.tzinfo is None else dt.astimezone(ET_TZ)
            else:
                ts = datetime.combine(dt, datetime.min.time(), tzinfo=ET_TZ)
            bars.append(
                Bar(
                    timestamp=ts,
                    open=float(b.open),
                    high=float(b.high),
                    low=float(b.low),
                    close=float(b.close),
                    volume=max(0.0, _finite_float(b.volume, 0.0)),
                )
            )
        return bars

    @staticmethod
    def _pick_smart_chain(symbol: str, chains: list[Any]) -> Any | None:
        """Select the main SMART option chain (matching standard tradingClass and deepest strikes)."""
        if not chains:
            return None
        smart_chains = [c for c in chains if c.exchange == "SMART"] or chains
        sym_upper = symbol.upper()
        std_chains = [c for c in smart_chains if getattr(c, "tradingClass", "").upper() == sym_upper]
        pool = std_chains or smart_chains
        return max(pool, key=lambda c: (len(getattr(c, "strikes", [])), len(getattr(c, "expirations", []))))

    async def fetch_listed_expirations(self, symbol: str) -> list[str]:
        """Query IBKR SecDef option parameters to retrieve real listed expirations."""
        stk = Stock(symbol.upper(), "SMART", "USD")
        qualified = await self.ib.qualifyContractsAsync(stk)
        if not qualified:
            return []
        stk = qualified[0]
        chains = await self.ib.reqSecDefOptParamsAsync(stk.symbol, "", stk.secType, stk.conId)
        chain = self._pick_smart_chain(symbol, chains)
        if chain is None:
            return []
        return sorted(str(exp) for exp in getattr(chain, "expirations", []) if exp)

    async def fetch_option_chain_quotes(
        self,
        symbol: str,
        underlying_price: float,
        valid_expirations: list[str],
        rights: tuple[str, ...] = ("C", "P"),
        strike_band_pct: float = 0.08,
        allow_delayed_fallback: bool = False,
    ) -> list[OptionContractQuote]:
        """Fetch qualified option contracts and live OPRA bid/ask/Greeks quotes."""
        stock = Stock(symbol.upper(), "SMART", "USD")
        qualified = await self.ib.qualifyContractsAsync(stock)
        if not qualified or not qualified[0]:
            return []
        stk = qualified[0]

        chains = await self.ib.reqSecDefOptParamsAsync(
            stk.symbol, "", stk.secType, stk.conId
        )
        chain = self._pick_smart_chain(symbol, chains)
        if chain is None:
            return []
        target_exps = [e for e in sorted(chain.expirations) if e in set(valid_expirations)]
        if not target_exps:
            return []
        target_exp = target_exps[0]

        low_k = underlying_price * (1.0 - strike_band_pct)
        high_k = underlying_price * (1.0 + strike_band_pct)
        strikes = sorted(k for k in chain.strikes if low_k <= k <= high_k)
        # Keep up to 18 strikes centered around underlying_price to avoid pacing violations
        strikes = sorted(strikes, key=lambda k: abs(k - underlying_price))[:18]
        strikes.sort()

        candidates = [
            Option(
                symbol=symbol.upper(),
                lastTradeDateOrContractMonth=target_exp,
                strike=float(k),
                right=r,
                exchange="SMART",
                currency="USD",
            )
            for k in strikes
            for r in rights
        ]
        if not candidates:
            return []

        q_contracts = await self.ib.qualifyContractsAsync(*candidates)
        q_contracts = [c for c in q_contracts if c and getattr(c, "conId", 0)]
        if not q_contracts:
            return []

        tickers = [self.ib.reqMktData(c, "100,101,106", snapshot=False) for c in q_contracts]
        await asyncio.sleep(1.5)

        switched_mdt = False
        if allow_delayed_fallback and all(
            _finite_float(getattr(t, "bid", None), -1.0) <= 0
            and _finite_float(getattr(t, "ask", None), -1.0) <= 0
            for t in tickers
        ):
            for t in tickers:
                self.ib.cancelMktData(t.contract)
            self.set_market_data_type(4)
            switched_mdt = True
            tickers = [self.ib.reqMktData(c, "100,101,106", snapshot=False) for c in q_contracts]
            await asyncio.sleep(1.5)

        quotes: list[OptionContractQuote] = []
        for t in tickers:
            c = t.contract
            greeks = getattr(t, "modelGreeks", None) or getattr(t, "lastGreeks", None)
            bid = max(0.0, _finite_float(getattr(t, "bid", None), 0.0))
            ask = max(0.0, _finite_float(getattr(t, "ask", None), 0.0))
            last = max(0.0, _finite_float(getattr(t, "last", None), 0.0))
            vol = _finite_int(getattr(t, "volume", None), 0)
            oi = _finite_int(
                getattr(t, "callOpenInterest", 0)
                if c.right == "C"
                else getattr(t, "putOpenInterest", 0),
                0,
            )
            quotes.append(
                OptionContractQuote(
                    symbol=c.symbol,
                    con_id=int(c.conId),
                    expiry=str(c.lastTradeDateOrContractMonth),
                    strike=float(c.strike),
                    right=str(c.right),
                    bid=bid,
                    ask=ask,
                    last=last,
                    delta=_finite_float(getattr(greeks, "delta", None), 0.0),
                    gamma=_finite_float(getattr(greeks, "gamma", None), 0.0),
                    theta=_finite_float(getattr(greeks, "theta", None), 0.0),
                    vega=_finite_float(getattr(greeks, "vega", None), 0.0),
                    implied_vol=max(0.0, _finite_float(getattr(greeks, "impliedVol", None), 0.0)),
                    open_interest=oi,
                    volume=vol,
                    multiplier=_finite_int(c.multiplier or 100, 100),
                    exchange="SMART",
                )
            )
            self.ib.cancelMktData(c)
        if switched_mdt:
            self.set_market_data_type(1)
        return quotes

    @staticmethod
    def build_bag_contract(symbol: str, legs: list[OptionLegSpec]) -> Contract:
        """Build an IBKR guaranteed SMART BAG contract for opening multi-leg spreads."""
        combo_legs = [
            ComboLeg(
                conId=leg.con_id,
                ratio=leg.ratio,
                action=leg.action,
                exchange=leg.exchange or "SMART",
            )
            for leg in legs
        ]
        return Contract(
            symbol=symbol.upper(),
            secType="BAG",
            currency="USD",
            exchange="SMART",
            comboLegs=combo_legs,
        )

    @staticmethod
    def build_closing_bag_contract(symbol: str, legs: list[OptionLegSpec]) -> Contract:
        """Build reverse BAG contract (BUY to close prior SELL legs, SELL to close prior BUY legs)."""
        combo_legs = [
            ComboLeg(
                conId=leg.con_id,
                ratio=leg.ratio,
                action="SELL" if leg.action == "BUY" else "BUY",
                exchange=leg.exchange or "SMART",
            )
            for leg in legs
        ]
        return Contract(
            symbol=symbol.upper(),
            secType="BAG",
            currency="USD",
            exchange="SMART",
            comboLegs=combo_legs,
        )

    @staticmethod
    def adaptive_tags(cfg: TradingConfig) -> dict:
        if not cfg.ibkr.use_adaptive_algo:
            return {}
        return {
            "algoStrategy": "Adaptive",
            "algoParams": [TagValue("adaptivePriority", "Normal")],
        }

    async def fetch_iv_metrics(
        self, symbol: str, current_chain_iv: float | None = None
    ) -> tuple[float, float, float]:
        """Compute true 52-week IV Rank, IV Percentile, and IV/HV20 ratio (cached daily)."""
        sym = symbol.upper()
        date_key = datetime.now(ET_TZ).strftime("%Y-%m-%d")
        if (sym, date_key) in self._iv_cache:
            return self._iv_cache[(sym, date_key)]

        try:
            stock = Stock(sym, "SMART", "USD")
            await self.ib.qualifyContractsAsync(stock)
            iv_bars = await self.ib.reqHistoricalDataAsync(
                stock,
                endDateTime="",
                durationStr="1 Y",
                barSizeSetting="1 day",
                whatToShow="OPTION_IMPLIED_VOLATILITY",
                useRTH=True,
                formatDate=1,
            )
            px_bars = await self.ib.reqHistoricalDataAsync(
                stock,
                endDateTime="",
                durationStr="2 M",
                barSizeSetting="1 day",
                whatToShow="TRADES",
                useRTH=True,
                formatDate=1,
            )
            iv_series = [float(b.close) for b in iv_bars if float(b.close) > 0]
            if iv_series:
                cur_iv = current_chain_iv if (current_chain_iv and current_chain_iv > 0) else iv_series[-1]
                lo = min(iv_series)
                hi = max(iv_series)
                iv_rank = ((cur_iv - lo) / (hi - lo)) * 100.0 if hi > lo else 50.0
                iv_pct = (sum(1 for x in iv_series if x <= cur_iv) / len(iv_series)) * 100.0
                closes = np.array([float(b.close) for b in px_bars if float(b.close) > 0], dtype=float)
                hv20 = 0.0
                if closes.size >= 21:
                    rets = np.diff(np.log(closes[-21:]))
                    hv20 = float(np.std(rets, ddof=1) * math.sqrt(252.0))
                iv_hv = cur_iv / hv20 if hv20 > 0 else 1.0
                res = (round(max(0.0, min(100.0, iv_rank)), 1), round(iv_pct, 1), round(iv_hv, 2))
                self._iv_cache[(sym, date_key)] = res
                return res
        except Exception as exc:
            logger.debug("52w IV history unavailable for %s (%s); using fallback", sym, exc)

        fallback_iv = current_chain_iv or 0.25
        fallback_rank = round(min(100.0, max(10.0, fallback_iv * 150.0)), 1)
        return (fallback_rank, fallback_rank, 1.0)

    async def subscribe_position_legs(self, pos: TrackedPosition) -> None:
        """Keep persistent live reqMktData streams only for active position conIds."""
        for leg in pos.legs:
            if not leg.con_id or leg.con_id in self._stream_tickers:
                continue
            c = Option(
                symbol=leg.symbol,
                lastTradeDateOrContractMonth=leg.expiry,
                strike=leg.strike,
                right=leg.right,
                exchange=leg.exchange or "SMART",
                currency="USD",
            )
            c.conId = leg.con_id
            try:
                ticker = self.ib.reqMktData(c, "100,101,106", snapshot=False)
                self._stream_tickers[leg.con_id] = ticker
            except Exception:
                pass

    def unsubscribe_position_legs(self, pos: TrackedPosition) -> None:
        for leg in pos.legs:
            ticker = self._stream_tickers.pop(leg.con_id, None)
            if ticker is not None:
                try:
                    self.ib.cancelMktData(ticker.contract)
                except Exception:
                    pass

    def get_live_position_mark_and_greeks(self, pos: TrackedPosition) -> float | None:
        """Compute live combo/single mark from persistent streaming tickers and refresh leg Greeks."""
        if not pos.legs:
            return None
        net = 0.0
        for leg in pos.legs:
            ticker = self._stream_tickers.get(leg.con_id)
            if ticker is None:
                return None
            bid = max(0.0, _finite_float(getattr(ticker, "bid", None), 0.0))
            ask = max(0.0, _finite_float(getattr(ticker, "ask", None), 0.0))
            last = max(0.0, _finite_float(getattr(ticker, "last", None), 0.0))
            mid = round((bid + ask) / 2.0, 4) if (bid > 0 and ask > 0) else last
            if mid <= 0:
                return None
            greeks = getattr(ticker, "modelGreeks", None) or getattr(ticker, "lastGreeks", None)
            if greeks:
                leg.delta = _finite_float(getattr(greeks, "delta", None), leg.delta)
                iv = _finite_float(getattr(greeks, "impliedVol", None), leg.implied_vol)
                leg.implied_vol = iv if iv > 0 else leg.implied_vol
            leg.bid = bid
            leg.ask = ask
            leg.mid = mid
            if len(pos.legs) == 1:
                return round(mid, 2)
            if pos.is_credit:
                net += mid if leg.action == "SELL" else -mid
            else:
                net += mid if leg.action == "BUY" else -mid
        return round(max(0.01, net), 2)

    def fetch_broker_open_positions(self) -> list[dict]:
        """Snapshot open option contracts in IBKR for startup reconciliation."""
        out: list[dict] = []
        for p in self.ib.positions():
            c = getattr(p, "contract", None)
            if getattr(c, "secType", "") == "OPT" and getattr(p, "position", 0) != 0:
                out.append(
                    {
                        "symbol": c.symbol,
                        "con_id": int(getattr(c, "conId", 0) or 0),
                        "expiry": getattr(c, "lastTradeDateOrContractMonth", ""),
                        "strike": float(getattr(c, "strike", 0.0) or 0.0),
                        "right": getattr(c, "right", ""),
                        "position": float(p.position),
                        "avg_cost": float(getattr(p, "avgCost", 0.0) or 0.0),
                    }
                )
        return out
