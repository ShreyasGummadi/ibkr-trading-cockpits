"""Pure NumPy intraday technical indicator calculations."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import numpy as np

from .models import Bar, IndicatorSnapshot

ET_TZ = ZoneInfo("America/New_York")


def _to_et(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=ET_TZ)
    return ts.astimezone(ET_TZ)


def compute_vwap(bars: list[Bar]) -> float:
    """Compute session cumulative VWAP from RTH bars of the latest trading date."""
    if not bars:
        return 0.0
    latest_date = _to_et(bars[-1].timestamp).date()
    session_bars = [
        b
        for b in bars
        if _to_et(b.timestamp).date() == latest_date
        and _to_et(b.timestamp).time() >= time(9, 30)
    ]
    target = session_bars if session_bars else bars
    tp = np.array([(b.high + b.low + b.close) / 3.0 for b in target], dtype=float)
    vol = np.array([max(b.volume, 0.0) for b in target], dtype=float)
    total_vol = float(np.sum(vol))
    if total_vol <= 0.0:
        return float(target[-1].close)
    return round(float(np.sum(tp * vol) / total_vol), 4)


def compute_ema(closes: list[float] | np.ndarray, period: int) -> float:
    """Compute Exponential Moving Average returning the latest value."""
    arr = np.asarray(closes, dtype=float)
    if arr.size == 0:
        return 0.0
    if arr.size == 1 or period <= 1:
        return round(float(arr[-1]), 4)
    alpha = 2.0 / (period + 1.0)
    ema = float(arr[0])
    for price in arr[1:]:
        ema = alpha * float(price) + (1.0 - alpha) * ema
    return round(ema, 4)


def compute_rsi(closes: list[float] | np.ndarray, period: int = 14) -> float:
    """Compute Wilder RSI(14) returning 0..100."""
    arr = np.asarray(closes, dtype=float)
    if arr.size < 2:
        return 50.0
    deltas = np.diff(arr)
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)

    if deltas.size < period:
        avg_gain = float(np.mean(gains))
        avg_loss = float(np.mean(losses))
    else:
        avg_gain = float(np.mean(gains[:period]))
        avg_loss = float(np.mean(losses[:period]))
        for i in range(period, deltas.size):
            avg_gain = (avg_gain * (period - 1) + float(gains[i])) / period
            avg_loss = (avg_loss * (period - 1) + float(losses[i])) / period

    if avg_loss == 0.0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 2)


def compute_atr(bars: list[Bar], period: int = 14) -> float:
    """Compute Average True Range (Wilder smoothing)."""
    if not bars:
        return 0.0
    if len(bars) == 1:
        return round(max(bars[0].high - bars[0].low, 0.0), 4)

    trs = []
    for i, b in enumerate(bars):
        if i == 0:
            tr = b.high - b.low
        else:
            prev_close = bars[i - 1].close
            tr = max(
                b.high - b.low,
                abs(b.high - prev_close),
                abs(b.low - prev_close),
            )
        trs.append(max(tr, 0.0))

    tr_arr = np.asarray(trs, dtype=float)
    if tr_arr.size <= period:
        return round(float(np.mean(tr_arr)), 4)

    atr = float(np.mean(tr_arr[:period]))
    for val in tr_arr[period:]:
        atr = (atr * (period - 1) + float(val)) / period
    return round(atr, 4)


def compute_adx(bars: list[Bar], period: int = 14) -> float:
    """Compute Wilder ADX(14) measuring trend strength."""
    if len(bars) < period + 2:
        return 15.0

    highs = np.array([b.high for b in bars], dtype=float)
    lows = np.array([b.low for b in bars], dtype=float)
    closes = np.array([b.close for b in bars], dtype=float)

    n = len(bars)
    tr = np.zeros(n - 1, dtype=float)
    plus_dm = np.zeros(n - 1, dtype=float)
    minus_dm = np.zeros(n - 1, dtype=float)

    for i in range(1, n):
        up_move = highs[i] - highs[i - 1]
        down_move = lows[i - 1] - lows[i]
        plus_dm[i - 1] = up_move if (up_move > down_move and up_move > 0) else 0.0
        minus_dm[i - 1] = down_move if (down_move > up_move and down_move > 0) else 0.0
        tr[i - 1] = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )

    tr_s = float(np.sum(tr[:period]))
    p_s = float(np.sum(plus_dm[:period]))
    m_s = float(np.sum(minus_dm[:period]))

    dx_list: list[float] = []
    for i in range(period, len(tr)):
        if i > period:
            tr_s = tr_s - (tr_s / period) + float(tr[i])
            p_s = p_s - (p_s / period) + float(plus_dm[i])
            m_s = m_s - (m_s / period) + float(minus_dm[i])
        if tr_s <= 0:
            dx_list.append(0.0)
            continue
        p_di = 100.0 * (p_s / tr_s)
        m_di = 100.0 * (m_s / tr_s)
        denom = p_di + m_di
        dx = 100.0 * abs(p_di - m_di) / denom if denom > 0 else 0.0
        dx_list.append(dx)

    if not dx_list:
        return 15.0
    if len(dx_list) < period:
        return round(float(np.mean(dx_list)), 2)

    adx = float(np.mean(dx_list[:period]))
    for dx in dx_list[period:]:
        adx = ((adx * (period - 1)) + dx) / period
    return round(adx, 2)


def compute_opening_range(bars: list[Bar], minutes: int = 5) -> tuple[float, float]:
    """Compute Opening Range (high, low) from 09:30 ET through 09:30 + minutes."""
    if not bars:
        return (0.0, 0.0)

    latest_date = _to_et(bars[-1].timestamp).date()
    rth_start = datetime.combine(latest_date, time(9, 30), tzinfo=ET_TZ)
    cutoff = rth_start + timedelta(minutes=minutes)

    rth_bars = [b for b in bars if _to_et(b.timestamp) >= rth_start]
    if not rth_bars:
        rth_bars = bars

    or_bars = [b for b in rth_bars if _to_et(b.timestamp) < cutoff]
    if not or_bars:
        or_bars = [rth_bars[0]]

    high = max(b.high for b in or_bars)
    low = min(b.low for b in or_bars)
    return (round(high, 4), round(low, 4))


def compute_rvol(bars: list[Bar], lookback: int = 20) -> float:
    """Compute relative volume of the latest bar vs prior lookback bars."""
    if len(bars) < 2:
        return 1.0
    vols = np.array([max(b.volume, 0.0) for b in bars[:-1]], dtype=float)
    if vols.size > lookback:
        vols = vols[-lookback:]
    avg_vol = float(np.mean(vols))
    if avg_vol <= 0:
        return 1.0
    return round(float(max(bars[-1].volume, 0.0) / avg_vol), 2)


def compute_indicator_snapshot(symbol: str, bars: list[Bar]) -> IndicatorSnapshot:
    """Build a complete IndicatorSnapshot from chronological intraday bars."""
    if not bars:
        raise ValueError(f"Cannot compute indicators for {symbol}: empty bar list")

    closes = [b.close for b in bars]
    latest = bars[-1]
    latest_date = _to_et(latest.timestamp).date()
    session_bars = [
        b
        for b in bars
        if _to_et(b.timestamp).date() == latest_date
        and _to_et(b.timestamp).time() >= time(9, 30)
    ]
    if not session_bars:
        session_bars = bars

    orb5_high, orb5_low = compute_opening_range(bars, minutes=5)
    orb15_high, orb15_low = compute_opening_range(bars, minutes=15)

    return IndicatorSnapshot(
        symbol=symbol.upper(),
        timestamp=_to_et(latest.timestamp),
        last_price=round(latest.close, 4),
        vwap=compute_vwap(bars),
        ema9=compute_ema(closes, 9),
        ema21=compute_ema(closes, 21),
        rsi14=compute_rsi(closes, 14),
        atr14=compute_atr(bars, 14),
        adx14=compute_adx(bars, 14),
        rvol=compute_rvol(bars, 20),
        orb5_high=orb5_high,
        orb5_low=orb5_low,
        orb15_high=orb15_high,
        orb15_low=orb15_low,
        session_high=round(max(b.high for b in session_bars), 4),
        session_low=round(min(b.low for b in session_bars), 4),
    )
