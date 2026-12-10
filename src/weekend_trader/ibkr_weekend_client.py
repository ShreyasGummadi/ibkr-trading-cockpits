"""IBKR Paper adapter for the Weekend Lab: volume-aware futures resolver, PAXOS crypto, brackets."""

from __future__ import annotations

import asyncio
import logging
import math
import time as _time
from datetime import UTC, date, datetime
from typing import Any

from ib_async import IB, Contract, Crypto, Future, LimitOrder, MarketOrder, StopOrder

from .config import LIVE_PORTS, PAPER_PORTS, WeekendConfig
from .indicators import round_to_tick
from .models import Bar, InstrumentSpec, Quote, ResolvedFutureContract

logger = logging.getLogger(__name__)


def _num(x: Any) -> float:
    try:
        f = float(x)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if math.isnan(f) or f < 0 else f


def choose_front_month(candidates: list[dict[str, Any]], today: date | None = None) -> dict[str, Any] | None:
    """Pick the active contract among the 2 nearest unexpired expirations by recent volume.

    Each candidate: {local_symbol, con_id, expiry 'YYYYMMDD', vol20, ...}.
    Avoids dead delivery months (e.g. MGCZ6 with 0 volume past First Notice Day).
    """
    today = today or datetime.now(UTC).date()
    live = [c for c in candidates if datetime.strptime(c["expiry"][:8], "%Y%m%d").date() >= today]
    live.sort(key=lambda c: c["expiry"])
    nearest = live[:2]
    if not nearest:
        return None
    front = nearest[0]
    chosen = max(nearest, key=lambda c: (c.get("vol20", 0.0), -int(c["expiry"][:8])))
    if chosen.get("vol20", 0.0) <= 0:
        chosen = front
    result = dict(chosen)
    result["rolled_ahead"] = chosen is not front
    other = nearest[1] if len(nearest) > 1 and chosen is front else (front if chosen is not front else None)
    result["next_local_symbol"] = other["local_symbol"] if other else ""
    result["next_vol20"] = other.get("vol20", 0.0) if other else 0.0
    exp_d = datetime.strptime(chosen["expiry"][:8], "%Y%m%d").date()
    result["days_to_expiry"] = (exp_d - today).days
    return result


def bars_from_ib(ib_bars: Any) -> list[Bar]:
    out: list[Bar] = []
    for b in ib_bars or []:
        d = b.date
        if isinstance(d, datetime):
            ts = d if d.tzinfo else d.replace(tzinfo=UTC)
        else:
            ts = datetime(d.year, d.month, d.day, tzinfo=UTC)
        out.append(Bar(ts=ts.astimezone(UTC), open=float(b.open), high=float(b.high), low=float(b.low), close=float(b.close), volume=_num(b.volume)))
    return out


class IBKRWeekendClient:
    """Async ib_async wrapper strictly locked to IBKR paper ports (7497 / 4002)."""

    def __init__(self, cfg: WeekendConfig, ib: IB | None = None) -> None:
        self.cfg = cfg
        self.ib = ib or IB()
        self.connected_port: int | None = None
        self.account_id: str = ""
        self.futures: dict[str, ResolvedFutureContract] = {}
        self.contracts: dict[str, Contract] = {}  # symbol (root / coin) -> qualified contract
        self._tickers: dict[str, Any] = {}
        self.paxos_restricted: bool = False
        self._acct_summary_subscribed: bool = False
        self._last_account_summary: dict[str, Any] = {}
        self._resolved_date: date | None = None
        self.upstream_degraded: bool = False
        self.competing_session: bool = False
        self.needs_resubscribe: bool = False
        self.last_status_note: str = ""
        self._wire_ib_events()

    def _wire_ib_events(self) -> None:
        ev = getattr(self.ib, "errorEvent", None)
        if ev is not None:
            try:
                ev += self._on_ib_error
            except Exception:  # noqa: BLE001
                pass

    def _on_ib_error(
        self, req_id: Any, error_code: int, error_string: str, contract: Any = None
    ) -> None:
        if error_code == 1100:
            self.upstream_degraded = True
            self.last_status_note = "TWS lost link to IBKR servers (1100)"
        elif error_code == 1101:
            self.upstream_degraded = False
            self.needs_resubscribe = True
            self.last_status_note = "IBKR link restored; resubscribing feeds (1101)"
        elif error_code == 1102:
            self.upstream_degraded = False
            self.last_status_note = ""
        elif error_code == 10197:
            self.competing_session = True
            self.last_status_note = "Competing IBKR Mobile/Web session detected (10197)"
        elif error_code in (2104, 2106) and self.upstream_degraded:
            self.upstream_degraded = False

    @property
    def is_connected(self) -> bool:
        return bool(self.ib.isConnected())

    async def connect(self, readonly: bool = False, client_id: int | None = None) -> int:
        cid = client_id if client_id is not None else self.cfg.ibkr.client_id
        last_err: Exception | None = None
        for port in self.cfg.ibkr.candidate_ports():
            if port in LIVE_PORTS or port not in PAPER_PORTS:
                raise RuntimeError(f"Refusing non-paper port {port}")
            for attempt in range(2):
                try:
                    await self.ib.connectAsync(
                        host=self.cfg.ibkr.host,
                        port=port,
                        clientId=cid,
                        timeout=self.cfg.ibkr.connect_timeout_sec,
                        readonly=readonly,
                    )
                    self.connected_port = port
                    accts = self.ib.managedAccounts()
                    self.account_id = self.cfg.ibkr.account_id or (accts[0] if accts else "")
                    self.ib.reqMarketDataType(1)
                    self._acct_summary_subscribed = False
                    self.upstream_degraded = False
                    self.competing_session = False
                    self.needs_resubscribe = False
                    self.last_status_note = ""
                    return port
                except Exception as exc:  # noqa: BLE001
                    last_err = exc
                    try:
                        self.ib.disconnect()
                    except Exception:  # noqa: BLE001
                        pass
                    msg = str(exc).lower()
                    if attempt == 0 and ("client id is already in use" in msg or "326" in msg):
                        await asyncio.sleep(1.5)
                        continue
                    break
        self.last_status_note = f"TWS/Gateway unreachable on {self.cfg.ibkr.candidate_ports()}"
        raise ConnectionError(f"Could not connect to IBKR paper ports {self.cfg.ibkr.candidate_ports()}: {last_err}")

    def disconnect(self) -> None:
        self._acct_summary_subscribed = False
        try:
            self.ib.disconnect()
        except Exception:  # noqa: BLE001
            pass

    def resubscribe_all_quotes(self) -> None:
        """Cancel stale market data streams and re-subscribe all cached contracts."""
        for t in list(self._tickers.values()):
            c = getattr(t, "contract", None)
            if c is not None:
                try:
                    self.ib.cancelMktData(c)
                except Exception:  # noqa: BLE001
                    pass
        self._tickers.clear()
        if self.is_connected:
            try:
                self.ib.reqMarketDataType(1)
            except Exception:  # noqa: BLE001
                pass
            for sym in self.contracts:
                self.subscribe_quote(sym)
        self.needs_resubscribe = False

    async def ping(self, timeout: float = 5.0) -> bool:
        """Verify live socket responsiveness via reqCurrentTimeAsync."""
        if not self.is_connected:
            return False
        req_fn = getattr(self.ib, "reqCurrentTimeAsync", None)
        if not callable(req_fn):
            return True
        try:
            await asyncio.wait_for(req_fn(), timeout=timeout)
            return True
        except Exception as exc:  # noqa: BLE001
            self.last_status_note = f"Socket heartbeat failed ({exc})"
            self.disconnect()
            return False

    async def reconnect(self, client_id: int | None = None, force_resolve: bool = False) -> int:
        """Reset IBKR session and re-subscribe futures and PAXOS contracts."""
        self.disconnect()
        self.ib = IB()
        self._wire_ib_events()
        self._tickers.clear()
        self._acct_summary_subscribed = False
        port = await self.connect(readonly=False, client_id=client_id)
        today = datetime.now(UTC).date()
        if force_resolve or not self.futures or self._resolved_date != today:
            await self.resolve_active_futures()
            await self.qualify_paxos()
        for sym in self.contracts:
            self.subscribe_quote(sym)
        return port

    async def account_summary(self) -> dict[str, Any]:
        # Prefer auto-streamed accountValues to avoid Error 322 summary subscription leaks
        if not self.is_connected:
            return dict(self._last_account_summary) if self._last_account_summary else {"account_id": self.account_id, "port": self.connected_port}
        summary_fn = getattr(self.ib, "accountSummary", None)
        vals = list(self.ib.accountValues(self.account_id)) or (
            list(summary_fn(self.account_id)) if callable(summary_fn) else []
        )
        if not vals and not self._acct_summary_subscribed:
            self._acct_summary_subscribed = True
            try:
                vals = await self.ib.accountSummaryAsync(self.account_id) if self.account_id else await self.ib.accountSummaryAsync()
            except Exception as exc:  # noqa: BLE001
                self._acct_summary_subscribed = False
                logger.warning("accountSummaryAsync skipped: %s", exc)
                vals = []
        out: dict[str, Any] = {"account_id": self.account_id, "port": self.connected_port}
        for v in vals:
            if v.tag in ("NetLiquidation", "AvailableFunds", "BuyingPower", "AccountType") and v.account == self.account_id:
                out[v.tag] = v.value
                out[f"{v.tag}_currency"] = v.currency
        if len(out) > 2:
            self._last_account_summary = dict(out)
        return out

    # ------------------------------------------------------------ contract resolution

    async def _vol20(self, contract: Contract) -> float:
        try:
            bars = await self.ib.reqHistoricalDataAsync(
                contract, endDateTime="", durationStr="2 D", barSizeSetting="5 mins",
                whatToShow="TRADES", useRTH=False, formatDate=2,
            )
            return float(sum(_num(b.volume) for b in bars[-20:])) if bars else 0.0
        except Exception as exc:  # noqa: BLE001
            logger.warning("vol20 failed for %s: %s", contract.localSymbol, exc)
            return 0.0

    async def resolve_active_futures(self, roots: list[str] | None = None) -> dict[str, ResolvedFutureContract]:
        roots = roots or self.cfg.futures_symbols
        today = datetime.now(UTC).date()
        for root in roots:
            spec = self.cfg.spec(root)
            try:
                details = await self.ib.reqContractDetailsAsync(Future(symbol=root, exchange=spec.exchange, currency="USD"))
            except Exception as exc:  # noqa: BLE001
                logger.warning("contract details failed for %s: %s", root, exc)
                continue
            cands = []
            for d in details:
                c = d.contract
                exp = c.lastTradeDateOrContractMonth
                if not exp or datetime.strptime(exp[:8], "%Y%m%d").date() < today:
                    continue
                cands.append({"contract": c, "local_symbol": c.localSymbol, "con_id": c.conId, "expiry": exp[:8], "min_tick": float(d.minTick or spec.min_tick)})
            cands.sort(key=lambda x: x["expiry"])
            for cand in cands[:2]:
                cand["vol20"] = await self._vol20(cand["contract"])
            chosen = choose_front_month(cands[:2], today)
            if not chosen:
                continue
            c = chosen["contract"]
            self.contracts[root] = c
            self.futures[root] = ResolvedFutureContract(
                root=root,
                local_symbol=c.localSymbol,
                con_id=c.conId,
                expiry=chosen["expiry"],
                exchange=c.exchange or spec.exchange,
                multiplier=float(c.multiplier or spec.multiplier),
                min_tick=chosen.get("min_tick", spec.min_tick),
                vol20=chosen.get("vol20", 0.0),
                next_local_symbol=chosen.get("next_local_symbol", ""),
                next_vol20=chosen.get("next_vol20", 0.0),
                rolled_ahead=bool(chosen.get("rolled_ahead")),
                days_to_expiry=int(chosen.get("days_to_expiry", 0)),
            )
        if self.futures:
            self._resolved_date = today
        return self.futures

    async def qualify_paxos(self, symbols: list[str] | None = None) -> dict[str, Contract]:
        symbols = symbols or [s for s in self.cfg.crypto_symbols if self.cfg.spec(s).paxos_supported]
        for sym in symbols:
            try:
                details = await self.ib.reqContractDetailsAsync(Crypto(symbol=sym, exchange="PAXOS", currency="USD"))
            except Exception as exc:  # noqa: BLE001
                logger.warning("PAXOS qualify failed for %s: %s", sym, exc)
                continue
            if details:
                self.contracts[sym] = details[0].contract
        return {s: c for s, c in self.contracts.items() if getattr(c, "secType", "") == "CRYPTO"}

    # ------------------------------------------------------------ market data

    async def fetch_bars(self, symbol: str, bar_size: str = "5m", duration: str = "2 D") -> list[Bar]:
        contract = self.contracts.get(symbol)
        if contract is None:
            return []
        is_crypto = contract.secType == "CRYPTO"
        bs = "1 min" if bar_size == "1m" else "5 mins"
        if bar_size == "1m" and duration == "2 D":
            duration = "1 D" if not is_crypto else "28800 S"
        try:
            bars = await self.ib.reqHistoricalDataAsync(
                contract, endDateTime="", durationStr=duration, barSizeSetting=bs,
                whatToShow="AGGTRADES" if is_crypto else "TRADES", useRTH=False, formatDate=2,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("bars failed for %s: %s", symbol, exc)
            return []
        return bars_from_ib(bars)

    def subscribe_quote(self, symbol: str) -> None:
        if symbol in self._tickers or symbol not in self.contracts:
            return
        self._tickers[symbol] = self.ib.reqMktData(self.contracts[symbol], "", False, False)

    def get_quote(self, symbol: str) -> Quote | None:
        t = self._tickers.get(symbol)
        if t is None:
            return None
        bid, ask, last = _num(t.bid), _num(t.ask), _num(t.last)
        if last <= 0:
            last = _num(t.close) or (bid + ask) / 2.0
        if bid <= 0 and ask <= 0 and last <= 0:
            return None
        return Quote(
            symbol=symbol, bid=bid, ask=ask, last=last,
            bid_size=_num(t.bidSize), ask_size=_num(t.askSize),
            source="IBKR", stale=(bid <= 0 or ask <= 0), ts=_time.time(),
        )

    # ------------------------------------------------------------ orders

    async def _await_fill(self, trade: Any, timeout: float = 6.0) -> tuple[str, float, float]:
        deadline = _time.monotonic() + timeout
        while _time.monotonic() < deadline:
            st = trade.orderStatus.status
            if st in ("Filled", "Cancelled", "ApiCancelled", "Inactive"):
                break
            if any(getattr(e, "errorCode", 0) in (201, 202) for e in getattr(trade, "log", [])):
                break
            await asyncio.sleep(0.25)
        os_ = trade.orderStatus
        return os_.status, float(os_.filled or 0.0), float(os_.avgFillPrice or 0.0)

    def _find_trade(self, order_id: int) -> Any | None:
        for t in self.ib.trades():
            if t.order.orderId == order_id:
                return t
        return None

    def order_status(self, order_id: int) -> tuple[str, float, float]:
        t = self._find_trade(order_id)
        if t is None:
            return ("Unknown", 0.0, 0.0)
        return t.orderStatus.status, float(t.orderStatus.filled or 0.0), float(t.orderStatus.avgFillPrice or 0.0)

    async def place_future_bracket(
        self, root: str, side: str, qty: int, stop: float, target: float,
        order_type: str = "MARKET", limit_price: float | None = None,
    ) -> dict[str, Any]:
        contract = self.contracts[root]
        spec: InstrumentSpec = self.cfg.spec(root)
        tick = self.futures[root].min_tick if root in self.futures else spec.min_tick
        action = "BUY" if side == "LONG" else "SELL"
        exit_action = "SELL" if side == "LONG" else "BUY"
        parent_id = self.ib.client.getReqId()
        if order_type == "LIMIT" and limit_price:
            parent = LimitOrder(action, qty, round_to_tick(limit_price, tick), orderId=parent_id, tif="DAY", outsideRth=True, transmit=False)
        else:
            parent = MarketOrder(action, qty, orderId=parent_id, tif="DAY", outsideRth=True, transmit=False)
        tp = LimitOrder(exit_action, qty, round_to_tick(target, tick), orderId=self.ib.client.getReqId(), parentId=parent_id, tif="GTC", outsideRth=True, transmit=False)
        sl = StopOrder(exit_action, qty, round_to_tick(stop, tick), orderId=self.ib.client.getReqId(), parentId=parent_id, tif="GTC", outsideRth=True, transmit=True)
        if self.account_id:
            for o in (parent, tp, sl):
                o.account = self.account_id
        p_trade = self.ib.placeOrder(contract, parent)
        self.ib.placeOrder(contract, tp)
        self.ib.placeOrder(contract, sl)
        status, filled, avg = await self._await_fill(p_trade, timeout=6.0 if order_type == "MARKET" else 2.0)
        return {"status": status, "filled": filled, "avg_fill_price": avg, "parent_order_id": parent_id, "target_order_id": tp.orderId, "stop_order_id": sl.orderId, "local_symbol": contract.localSymbol, "con_id": contract.conId}

    def modify_order_price(self, order_id: int, new_price: float, tick: float, qty: float | None = None) -> bool:
        t = self._find_trade(order_id)
        if t is None or t.isDone():
            return False
        o = t.order
        if isinstance(o, StopOrder) or o.orderType == "STP":
            o.auxPrice = round_to_tick(new_price, tick)
        else:
            o.lmtPrice = round_to_tick(new_price, tick)
        if qty is not None:
            o.totalQuantity = qty
        o.transmit = True
        self.ib.placeOrder(t.contract, o)
        return True

    def modify_order_qty(self, order_id: int, qty: float) -> bool:
        t = self._find_trade(order_id)
        if t is None or t.isDone():
            return False
        t.order.totalQuantity = qty
        t.order.transmit = True
        self.ib.placeOrder(t.contract, t.order)
        return True

    def cancel_order(self, order_id: int) -> None:
        t = self._find_trade(order_id)
        if t is not None and not t.isDone():
            self.ib.cancelOrder(t.order)

    async def market_close_future(self, root: str, side: str, qty: float) -> tuple[str, float, float]:
        contract = self.contracts[root]
        action = "SELL" if side == "LONG" else "BUY"
        o = MarketOrder(action, qty, tif="DAY", outsideRth=True)
        if self.account_id:
            o.account = self.account_id
        trade = self.ib.placeOrder(contract, o)
        return await self._await_fill(trade, timeout=6.0)

    async def place_paxos_ioc(self, coin: str, action: str, qty: float, limit_price: float) -> tuple[str, float, float]:
        """PAXOS spot: marketable LIMIT with tif=IOC (PAXOS rejects DAY/GTC and server-side STP)."""
        contract = self.contracts[coin]
        spec = self.cfg.spec(coin)
        o = LimitOrder(action, qty, round_to_tick(limit_price, spec.min_tick), tif="IOC")
        if self.account_id:
            o.account = self.account_id
        trade = self.ib.placeOrder(contract, o)
        st, filled, avg = await self._await_fill(trade, timeout=4.0)
        for entry in getattr(trade, "log", []):
            msg = getattr(entry, "message", "") or ""
            if getattr(entry, "errorCode", 0) == 201 or "Regulatory Restrictions" in msg or "Not allowed to open" in msg:
                self.paxos_restricted = True
                return ("RegulatoryRestricted", 0.0, 0.0)
        return (st, filled, avg)

    def broker_positions(self) -> list[dict[str, Any]]:
        out = []
        tracked = set(self.cfg.futures_symbols) | set(self.cfg.crypto_symbols)
        for p in self.ib.positions():
            c = p.contract
            if c.secType in ("FUT", "CRYPTO") and c.symbol in tracked and p.position != 0:
                out.append({"account": p.account, "symbol": c.symbol, "local_symbol": c.localSymbol, "sec_type": c.secType, "position": float(p.position), "avg_cost": float(p.avgCost)})
        return out
