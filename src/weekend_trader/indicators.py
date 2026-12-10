"""Pure numpy indicator engine: tick rounding, MTF resampling, VWAP bands, squeeze, session levels."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import numpy as np

from .market_hours import ET_TZ, to_et
from .models import Bar, IndicatorSnapshot, SessionLevels


# ---------------------------------------------------------------- precision helpers

def tick_decimals(tick: float) -> int:
    s = f"{tick:.10f}".rstrip("0")
    return len(s.split(".")[1]) if "." in s else 0


def round_to_tick(price: float, min_tick: float) -> float:
    """Snap a price to the instrument's tick grid (prevents IBKR Error 110)."""
    if min_tick <= 0:
        return price
    n = round(price / min_tick)
    return round(n * min_tick, tick_decimals(min_tick))


def floor_to_step(qty: float, step: float) -> float:
    if step <= 0:
        return qty
    n = math.floor(qty / step + 1e-9)
    return round(n * step, tick_decimals(step))


# ---------------------------------------------------------------- core series

def _arr(bars: list[Bar], attr: str) -> np.ndarray:
    return np.array([getattr(b, attr) for b in bars], dtype=float)


def ema(values: np.ndarray, n: int) -> np.ndarray:
    out = np.empty_like(values, dtype=float)
    if len(values) == 0:
        return out
    k = 2.0 / (n + 1.0)
    out[0] = values[0]
    for i in range(1, len(values)):
        out[i] = values[i] * k + out[i - 1] * (1.0 - k)
    return out


def rma(values: np.ndarray, n: int) -> np.ndarray:
    """Wilder smoothing; NaN until n samples available."""
    out = np.full(len(values), np.nan)
    if len(values) < n:
        return out
    out[n - 1] = float(np.mean(values[:n]))
    for i in range(n, len(values)):
        out[i] = (out[i - 1] * (n - 1) + values[i]) / n
    return out


def true_range(high: np.ndarray, low: np.ndarray, close: np.ndarray) -> np.ndarray:
    prev = np.concatenate([[close[0]], close[:-1]])
    return np.maximum(high - low, np.maximum(np.abs(high - prev), np.abs(low - prev)))


def rsi_series(close: np.ndarray, n: int = 14) -> np.ndarray:
    if len(close) < 2:
        return np.full(len(close), 50.0)
    diff = np.diff(close, prepend=close[0])
    gain = np.where(diff > 0, diff, 0.0)
    loss = np.where(diff < 0, -diff, 0.0)
    ag = rma(gain[1:], n)
    al = rma(loss[1:], n)
    with np.errstate(divide="ignore", invalid="ignore"):
        rs = np.where(al > 0, ag / al, np.inf)
        r = 100.0 - 100.0 / (1.0 + rs)
    r = np.where(np.isnan(ag), 50.0, r)
    return np.concatenate([[50.0], r])


def atr_series(high: np.ndarray, low: np.ndarray, close: np.ndarray, n: int = 14) -> np.ndarray:
    return rma(true_range(high, low, close), n)


def adx_value(high: np.ndarray, low: np.ndarray, close: np.ndarray, n: int = 14) -> float:
    if len(close) < 2 * n + 2:
        return 0.0
    up = high[1:] - high[:-1]
    down = low[:-1] - low[1:]
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    tr = true_range(high, low, close)[1:]
    s_tr = rma(tr, n)
    s_p = rma(plus_dm, n)
    s_m = rma(minus_dm, n)
    with np.errstate(divide="ignore", invalid="ignore"):
        pdi = 100.0 * s_p / s_tr
        mdi = 100.0 * s_m / s_tr
        dx = 100.0 * np.abs(pdi - mdi) / (pdi + mdi)
    dx = dx[~np.isnan(dx)]
    if len(dx) < n:
        return 0.0
    adx = rma(dx, n)
    val = adx[-1]
    return 0.0 if np.isnan(val) else float(val)


def bollinger(close: np.ndarray, n: int = 20, k: float = 2.0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    mid = np.full(len(close), np.nan)
    sd = np.full(len(close), np.nan)
    for i in range(n - 1, len(close)):
        w = close[i - n + 1 : i + 1]
        mid[i] = w.mean()
        sd[i] = w.std()
    return mid, mid + k * sd, mid - k * sd


def compute_rvol(volume: np.ndarray, lookback: int = 20) -> float:
    if len(volume) < lookback + 1:
        return 1.0
    base = volume[-lookback - 1 : -1]
    avg = float(np.mean(base))
    if avg <= 0:
        return 1.0
    return float(volume[-1] / avg)


# ---------------------------------------------------------------- sessions & VWAP

def _session_anchor_key(ts: datetime, asset_class: str) -> str:
    if asset_class == "FUTURE":
        et = to_et(ts)
        return (et + timedelta(hours=6)).strftime("%Y-%m-%d")
    return ts.astimezone(UTC).strftime("%Y-%m-%d")


def session_vwap(bars: list[Bar], asset_class: str) -> tuple[np.ndarray, np.ndarray]:
    """Session-anchored VWAP and volume-weighted std-dev (18:00 ET futures / 00:00 UTC crypto)."""
    vw = np.zeros(len(bars))
    sd = np.zeros(len(bars))
    cur_key = None
    pv = vv = pv2 = 0.0
    for i, b in enumerate(bars):
        key = _session_anchor_key(b.ts, asset_class)
        if key != cur_key:
            cur_key = key
            pv = vv = pv2 = 0.0
        tp = (b.high + b.low + b.close) / 3.0
        v = b.volume if b.volume > 0 else 1.0
        pv += tp * v
        pv2 += tp * tp * v
        vv += v
        mean = pv / vv
        vw[i] = mean
        sd[i] = math.sqrt(max(pv2 / vv - mean * mean, 0.0))
    return vw, sd


def resample_bars(bars: list[Bar], target_minutes: int = 15) -> list[Bar]:
    if not bars:
        return []
    span = target_minutes * 60
    out: list[Bar] = []
    cur: Bar | None = None
    cur_bucket = None
    for b in bars:
        bucket = int(b.ts.timestamp()) // span
        if bucket != cur_bucket:
            if cur is not None:
                out.append(cur)
            cur_bucket = bucket
            cur = Bar(
                ts=datetime.fromtimestamp(bucket * span, tz=UTC),
                open=b.open,
                high=b.high,
                low=b.low,
                close=b.close,
                volume=b.volume,
            )
        else:
            assert cur is not None
            cur.high = max(cur.high, b.high)
            cur.low = min(cur.low, b.low)
            cur.close = b.close
            cur.volume += b.volume
    if cur is not None:
        out.append(cur)
    return out


def mtf_bias(bars: list[Bar], target_minutes: int = 15) -> str:
    htf = resample_bars(bars, target_minutes)
    if len(htf) < 22:
        return "NEUTRAL"
    c = _arr(htf, "close")
    e9 = ema(c, 9)[-1]
    e21 = ema(c, 21)[-1]
    if c[-1] > e21 and e9 > e21:
        return "LONG"
    if c[-1] < e21 and e9 < e21:
        return "SHORT"
    return "NEUTRAL"


def _most_recent(now_et: datetime, hhmm: tuple[int, int], weekdays: set[int]) -> datetime:
    for i in range(0, 8):
        d = (now_et - timedelta(days=i)).date()
        cand = datetime(d.year, d.month, d.day, hhmm[0], hhmm[1], tzinfo=ET_TZ)
        if cand <= now_et and cand.weekday() in weekdays:
            return cand
    return now_et


def session_levels(bars: list[Bar], now: datetime | None = None) -> SessionLevels:
    """CME reference close (gap anchor), Globex open, and Asia / London ranges."""
    lv = SessionLevels()
    if not bars:
        return lv
    now_et = to_et(now or bars[-1].ts)
    last_halt = _most_recent(now_et, (17, 0), {0, 1, 2, 3, 4})
    last_open = _most_recent(now_et, (18, 0), {6, 0, 1, 2, 3})
    before_halt = [b for b in bars if b.ts <= last_halt]
    if before_halt:
        # bar timestamps are bar-start; the bar starting before the halt closes at the halt
        lv.ref_close = before_halt[-1].close
        if lv.ref_close:
            lv.gap_pct = round((bars[-1].close - lv.ref_close) / lv.ref_close * 100.0, 3)
    if last_open > last_halt:
        sess = [b for b in bars if b.ts >= last_open]
        if sess:
            lv.globex_open = sess[0].open
            asia = [b for b in sess if b.ts < last_open + timedelta(hours=9)]
            london = [b for b in sess if last_open + timedelta(hours=9) <= b.ts < last_open + timedelta(hours=15)]
            if asia:
                lv.asia_high = max(b.high for b in asia)
                lv.asia_low = min(b.low for b in asia)
            if london:
                lv.london_high = max(b.high for b in london)
                lv.london_low = min(b.low for b in london)
    return lv


# ---------------------------------------------------------------- snapshots & chart overlays

def compute_snapshot(bars: list[Bar], asset_class: str, donchian_len: int = 20) -> IndicatorSnapshot:
    snap = IndicatorSnapshot()
    if len(bars) < 3:
        if bars:
            snap.last = bars[-1].close
        return snap
    h, l, c, v = _arr(bars, "high"), _arr(bars, "low"), _arr(bars, "close"), _arr(bars, "volume")
    snap.last = float(c[-1])
    snap.ema9 = float(ema(c, 9)[-1])
    snap.ema21 = float(ema(c, 21)[-1])
    snap.rsi14 = float(rsi_series(c, 14)[-1])
    atr = atr_series(h, l, c, 14)
    snap.atr14 = float(atr[-1]) if not np.isnan(atr[-1]) else float(np.mean(h - l))
    snap.adx14 = adx_value(h, l, c, 14)
    snap.rvol = compute_rvol(v, 20)
    vw, sd = session_vwap(bars, asset_class)
    snap.vwap = float(vw[-1])
    snap.vwap_sd = float(sd[-1])
    mid, up, lo = bollinger(c, 20, 2.0)
    if not np.isnan(mid[-1]):
        snap.bb_mid, snap.bb_upper, snap.bb_lower = float(mid[-1]), float(up[-1]), float(lo[-1])
        width = (up - lo) / np.where(mid != 0, mid, 1.0)
        snap.bb_width = float(width[-1])
        snap.bb_width_prev = float(width[-6]) if len(width) >= 6 and not np.isnan(width[-6]) else snap.bb_width
        # Squeeze: Bollinger inside Keltner (EMA20 +/- 1.5 ATR) at any point in the last 12 bars
        e20 = ema(c, 20)
        kc_up = e20 + 1.5 * np.nan_to_num(atr, nan=snap.atr14)
        kc_lo = e20 - 1.5 * np.nan_to_num(atr, nan=snap.atr14)
        recent = range(max(19, len(c) - 13), len(c) - 1)
        snap.squeeze_recent = any(up[i] < kc_up[i] and lo[i] > kc_lo[i] for i in recent)
    n = min(donchian_len, len(bars) - 1)
    snap.donchian_high = float(h[-n - 1 : -1].max())
    snap.donchian_low = float(l[-n - 1 : -1].min())
    snap.mtf_bias = mtf_bias(bars, 15)
    return snap


def chart_overlays(bars: list[Bar], asset_class: str) -> dict[str, list[float | None]]:
    if not bars:
        return {}
    c = _arr(bars, "close")
    vw, sd = session_vwap(bars, asset_class)
    mid, up, lo = bollinger(c, 20, 2.0)

    def clean(a: np.ndarray) -> list[float | None]:
        return [None if np.isnan(x) else round(float(x), 6) for x in a]

    return {
        "ema9": clean(ema(c, 9)),
        "ema21": clean(ema(c, 21)),
        "vwap": clean(vw),
        "vwap_u1": clean(vw + sd),
        "vwap_l1": clean(vw - sd),
        "vwap_u2": clean(vw + 2 * sd),
        "vwap_l2": clean(vw - 2 * sd),
        "bb_upper": clean(up),
        "bb_lower": clean(lo),
    }


def pct_change(bars: list[Bar], minutes: int) -> float:
    if len(bars) < 2:
        return 0.0
    cutoff = bars[-1].ts - timedelta(minutes=minutes)
    base = next((b.close for b in reversed(bars) if b.ts <= cutoff), bars[0].close)
    if base == 0:
        return 0.0
    return (bars[-1].close - base) / base * 100.0
