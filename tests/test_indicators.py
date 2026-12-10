"""Unit tests for pure NumPy intraday technical indicators."""

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ibkr_daytrader.indicators import (
    compute_adx,
    compute_atr,
    compute_ema,
    compute_indicator_snapshot,
    compute_opening_range,
    compute_rsi,
    compute_rvol,
    compute_vwap,
)
from ibkr_daytrader.models import Bar

ET_TZ = ZoneInfo("America/New_York")


def _make_trending_bars(count: int = 20) -> list[Bar]:
    start = datetime(2026, 12, 4, 9, 30, tzinfo=ET_TZ)
    bars: list[Bar] = []
    price = 100.0
    for i in range(count):
        ts = start + timedelta(minutes=5 * i)
        o = price
        c = price + 0.5
        h = c + 0.25
        l = o - 0.15
        vol = 1000.0 if i < count - 1 else 2500.0
        bars.append(Bar(timestamp=ts, open=o, high=h, low=l, close=c, volume=vol))
        price = c
    return bars


class TestIndicators(unittest.TestCase):
    def test_vwap_and_ema_ordering_in_uptrend(self) -> None:
        bars = _make_trending_bars(25)
        closes = [b.close for b in bars]
        vwap = compute_vwap(bars)
        ema9 = compute_ema(closes, 9)
        ema21 = compute_ema(closes, 21)
        self.assertGreater(bars[-1].close, vwap)
        self.assertGreater(ema9, ema21)

    def test_rsi_atr_adx_rvol(self) -> None:
        bars = _make_trending_bars(30)
        closes = [b.close for b in bars]
        rsi = compute_rsi(closes, 14)
        atr = compute_atr(bars, 14)
        adx = compute_adx(bars, 14)
        rvol = compute_rvol(bars, 20)
        self.assertGreater(rsi, 70.0)
        self.assertGreater(atr, 0.5)
        self.assertGreater(adx, 25.0)
        self.assertAlmostEqual(rvol, 2.5, places=2)

    def test_opening_range_5m_and_15m(self) -> None:
        bars = _make_trending_bars(10)
        orb5_h, orb5_l = compute_opening_range(bars, minutes=5)
        orb15_h, orb15_l = compute_opening_range(bars, minutes=15)
        self.assertAlmostEqual(orb5_h, bars[0].high, places=4)
        self.assertAlmostEqual(orb5_l, bars[0].low, places=4)
        # 15m covers 09:30, 09:35, 09:40 bars (first 3 bars)
        self.assertAlmostEqual(orb15_h, max(b.high for b in bars[:3]), places=4)
        self.assertAlmostEqual(orb15_l, min(b.low for b in bars[:3]), places=4)

    def test_snapshot_builds_all_fields(self) -> None:
        bars = _make_trending_bars(25)
        snap = compute_indicator_snapshot("SPY", bars)
        self.assertEqual(snap.symbol, "SPY")
        self.assertGreater(snap.last_price, snap.orb15_high)
        self.assertGreater(snap.rvol, 2.0)


if __name__ == "__main__":
    unittest.main()
