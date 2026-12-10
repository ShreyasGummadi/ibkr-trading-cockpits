"""Zero-key public 24/7 crypto feed (Coinbase -> Kraken fallback) + local paper matching engine."""

from __future__ import annotations

import logging
import math
import random
import time as _time
from datetime import UTC, datetime, timedelta
from typing import Any

import aiohttp

from .config import WeekendConfig
from .models import Bar, InstrumentSpec, Quote

logger = logging.getLogger(__name__)

COINBASE = "https://api.exchange.coinbase.com"
KRAKEN = "https://api.kraken.com"

# Offline/synthetic anchors (used only when no live data is reachable, e.g. sandboxed tests)
SYNTH_BASE = {
    "BTC": 46600.0, "ETH": 1650.0, "SOL": 95.0, "LINK": 9.5, "XRP": 0.55, "DOGE": 0.09,
    "MES": 7300.0, "MNQ": 26000.0, "MGC": 3820.0, "MCL": 62.0, "MBT": 46600.0, "MET": 1650.0,
}


def synthetic_bars(symbol: str, n: int = 300, minutes: int = 5, end: datetime | None = None, seed: int | None = None) -> list[Bar]:
    """Deterministic regime-switching random walk (trend / range / squeeze) for offline practice."""
    rng = random.Random(seed if seed is not None else sum(ord(c) for c in symbol) * 7919)
    base = SYNTH_BASE.get(symbol.upper(), 100.0)
    end = end or datetime.now(UTC).replace(second=0, microsecond=0)
    end = end - timedelta(minutes=end.minute % minutes)
    start = end - timedelta(minutes=minutes * (n - 1))
    price = base
    vol = base * 0.0012
    bars: list[Bar] = []
    drift = 0.0
    for i in range(n):
        if i % 60 == 0:
            regime = rng.choice(["trend_up", "trend_down", "range", "squeeze"])
            drift = {"trend_up": 0.35, "trend_down": -0.35, "range": 0.0, "squeeze": 0.0}[regime]
            vmult = {"trend_up": 1.0, "trend_down": 1.0, "range": 0.8, "squeeze": 0.4}[regime]
        step_vol = vol * vmult * (2.5 if (i % 60) > 50 and vmult < 0.5 else 1.0)
        o = price
        c = o + rng.gauss(drift * step_vol, step_vol)
        hi = max(o, c) + abs(rng.gauss(0, step_vol * 0.5))
        lo = min(o, c) - abs(rng.gauss(0, step_vol * 0.5))
        v = max(1.0, rng.gauss(1000, 250) * (2.2 if step_vol > vol else 1.0))
        bars.append(Bar(ts=start + timedelta(minutes=minutes * i), open=o, high=hi, low=lo, close=c, volume=v))
        price = c
    return bars


class PublicCryptoFeed:
    """Polls Coinbase Exchange public REST (no API key) with Kraken fallback."""

    def __init__(self, cfg: WeekendConfig, offline: bool = False) -> None:
        self.cfg = cfg
        self.offline = offline
        self._session: aiohttp.ClientSession | None = None
        self._fail_until: dict[str, float] = {}

    async def _sess(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=6),
                headers={"User-Agent": "weekend-trader-lab/0.1"},
            )
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()

    async def _get_json(self, url: str, params: dict[str, Any] | None = None) -> Any:
        host = url.split("/")[2]
        if self._fail_until.get(host, 0) > _time.monotonic():
            raise ConnectionError(f"{host} in backoff")
        try:
            s = await self._sess()
            async with s.get(url, params=params) as r:
                r.raise_for_status()
                return await r.json()
        except Exception:
            self._fail_until[host] = _time.monotonic() + 20.0
            raise

    async def fetch_quote(self, spec: InstrumentSpec, with_depth: bool = False) -> Quote | None:
        if self.offline:
            return None
        try:
            t = await self._get_json(f"{COINBASE}/products/{spec.coinbase_product}/ticker")
            q = Quote(symbol=spec.symbol, bid=float(t["bid"]), ask=float(t["ask"]), last=float(t["price"]), source="COINBASE", ts=_time.time())
            if with_depth:
                book = await self._get_json(f"{COINBASE}/products/{spec.coinbase_product}/book", {"level": 2})
                q.bid_size = sum(float(b[1]) for b in book.get("bids", [])[:5])
                q.ask_size = sum(float(a[1]) for a in book.get("asks", [])[:5])
            return q
        except Exception as exc:  # noqa: BLE001
            logger.debug("coinbase quote failed %s: %s", spec.symbol, exc)
        try:
            data = await self._get_json(f"{KRAKEN}/0/public/Ticker", {"pair": spec.kraken_pair})
            res = next(iter(data["result"].values()))
            return Quote(
                symbol=spec.symbol, bid=float(res["b"][0]), ask=float(res["a"][0]), last=float(res["c"][0]),
                bid_size=float(res["b"][2]), ask_size=float(res["a"][2]), source="KRAKEN", ts=_time.time(),
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("kraken quote failed %s: %s", spec.symbol, exc)
        return None

    async def fetch_candles(self, spec: InstrumentSpec, bar_size: str = "5m") -> list[Bar]:
        if self.offline:
            return []
        gran = 60 if bar_size == "1m" else 300
        try:
            rows = await self._get_json(f"{COINBASE}/products/{spec.coinbase_product}/candles", {"granularity": gran})
            bars = [Bar(ts=datetime.fromtimestamp(int(r[0]), tz=UTC), low=float(r[1]), high=float(r[2]), open=float(r[3]), close=float(r[4]), volume=float(r[5])) for r in rows]
            bars.sort(key=lambda b: b.ts)
            if bars:
                return bars
        except Exception as exc:  # noqa: BLE001
            logger.debug("coinbase candles failed %s: %s", spec.symbol, exc)
        try:
            data = await self._get_json(f"{KRAKEN}/0/public/OHLC", {"pair": spec.kraken_pair, "interval": gran // 60})
            key = next(k for k in data["result"] if k != "last")
            rows = data["result"][key]
            return [Bar(ts=datetime.fromtimestamp(int(r[0]), tz=UTC), open=float(r[1]), high=float(r[2]), low=float(r[3]), close=float(r[4]), volume=float(r[6])) for r in rows][-300:]
        except Exception as exc:  # noqa: BLE001
            logger.debug("kraken candles failed %s: %s", spec.symbol, exc)
        return []


class LocalCryptoPaperEngine:
    """Realistic local fills: spread crossing, slippage, maker/taker fees, leverage & liquidation."""

    def __init__(self, cfg: WeekendConfig) -> None:
        self.cfg = cfg
        self.fees = cfg.crypto_fees

    def entry_fill(self, side: str, quote: Quote, maker: bool = False, limit_price: float | None = None) -> float:
        slip = self.fees.slippage_bps / 10000.0
        bid = quote.bid or quote.last
        ask = quote.ask or quote.last
        if maker:
            if limit_price:
                return limit_price
            return bid if side == "LONG" else ask
        return ask * (1 + slip) if side == "LONG" else bid * (1 - slip)

    def exit_fill(self, side: str, quote: Quote) -> float:
        slip = self.fees.slippage_bps / 10000.0
        bid = quote.bid or quote.last
        ask = quote.ask or quote.last
        return bid * (1 - slip) if side == "LONG" else ask * (1 + slip)

    def fee(self, notional: float, maker: bool = False) -> float:
        return abs(notional) * (self.fees.maker_fee_pct if maker else self.fees.taker_fee_pct)

    def paxos_fee(self, notional: float) -> float:
        return max(abs(notional) * self.fees.paxos_fee_pct, self.fees.paxos_min_fee_usd)

    def liquidation_price(self, side: str, entry: float, leverage: float) -> float | None:
        if leverage <= 1.0 and side == "LONG":
            return None
        mmr = self.fees.maintenance_margin_rate
        lev = max(leverage, 1.0)
        if side == "LONG":
            return max(entry * (1 - 1 / lev + mmr), 0.0)
        return entry * (1 + 1 / lev - mmr)

    def is_liquidated(self, side: str, entry: float, leverage: float, mark: float) -> bool:
        liq = self.liquidation_price(side, entry, leverage)
        if liq is None or mark <= 0:
            return False
        return mark <= liq if side == "LONG" else mark >= liq


def finite(x: float) -> bool:
    return isinstance(x, (int, float)) and math.isfinite(x)
