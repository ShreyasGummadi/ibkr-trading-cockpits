"""Unit tests for Guarded DTE policy and 3-Setup StrategyEngine."""

import sys
import unittest
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ibkr_daytrader.config import load_config
from ibkr_daytrader.models import (
    Bar,
    CatalystSummary,
    DirectionBias,
    OptionContractQuote,
    SetupType,
    StrategyType,
)
from ibkr_daytrader.strategy_engine import (
    StrategyEngine,
    offline_demo_inputs,
    select_valid_expirations,
)

ET_TZ = ZoneInfo("America/New_York")


def _make_range_bars(base_dt: datetime, spot: float = 600.0, count: int = 24) -> list[Bar]:
    start = datetime.combine(base_dt.date(), time(9, 30), tzinfo=ET_TZ)
    bars: list[Bar] = []
    for i in range(count):
        ts = start + timedelta(minutes=5 * i)
        osc = 0.25 if i % 2 == 0 else -0.25
        o = spot + osc
        c = spot - osc
        bars.append(
            Bar(timestamp=ts, open=o, high=max(o, c) + 0.15, low=min(o, c) - 0.15, close=c, volume=80000.0)
        )
    return bars


def _make_chain(symbol: str, expiry: str, spot: float) -> list[OptionContractQuote]:
    quotes: list[OptionContractQuote] = []
    for idx, off in enumerate([-6.0, -3.0, 0.0, 3.0, 6.0]):
        k = spot + off
        c_delta = max(0.08, min(0.85, 0.50 - off * 0.08))
        p_delta = -max(0.08, min(0.85, 0.50 + off * 0.08))
        c_mid = round(max(0.45, 2.6 - off * 0.30), 2)
        p_mid = round(max(0.45, 2.6 + off * 0.30), 2)
        quotes.append(
            OptionContractQuote(
                symbol=symbol,
                con_id=1000 + idx * 2,
                expiry=expiry,
                strike=k,
                right="C",
                bid=round(c_mid - 0.02, 2),
                ask=round(c_mid + 0.02, 2),
                last=c_mid,
                delta=c_delta,
                gamma=0.05,
                theta=-0.10,
                vega=0.12,
                implied_vol=0.28,
                open_interest=5000,
                volume=2000,
            )
        )
        quotes.append(
            OptionContractQuote(
                symbol=symbol,
                con_id=1001 + idx * 2,
                expiry=expiry,
                strike=k,
                right="P",
                bid=round(p_mid - 0.02, 2),
                ask=round(p_mid + 0.02, 2),
                last=p_mid,
                delta=p_delta,
                gamma=0.05,
                theta=-0.10,
                vega=0.12,
                implied_vol=0.28,
                open_interest=5000,
                volume=2000,
            )
        )
    return quotes


class TestStrategyAndDTE(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = load_config()
        self.engine = StrategyEngine(self.cfg)

    def test_guarded_dte_spy_0dte_before_and_after_1pm(self) -> None:
        morning = datetime(2026, 12, 4, 10, 30, tzinfo=ET_TZ)
        afternoon = datetime(2026, 12, 4, 13, 5, tzinfo=ET_TZ)
        exps = ["20261204", "20261206", "20261211"]

        morning_valid = select_valid_expirations("SPY", exps, morning, self.cfg)
        self.assertIn(("20261204", 0), morning_valid)
        self.assertIn(("20261206", 2), morning_valid)

        afternoon_valid = select_valid_expirations("SPY", exps, afternoon, self.cfg)
        self.assertNotIn(("20261204", 0), afternoon_valid)
        self.assertEqual(afternoon_valid, [("20261206", 2)])

    def test_guarded_dte_bans_0dte_on_single_stocks(self) -> None:
        morning = datetime(2026, 12, 4, 10, 0, tzinfo=ET_TZ)
        exps = ["20261204", "20261207", "20261211", "20261225"]
        nvda_valid = select_valid_expirations("NVDA", exps, morning, self.cfg)
        self.assertEqual(nvda_valid, [("20261211", 7)])

    def test_setup1_low_iv_long_call_vs_high_iv_debit_spread(self) -> None:
        bars, quotes, _, cat, now_et = offline_demo_inputs("SPY")
        low_iv_plan = self.engine.build_plan("SPY", bars, quotes, iv_rank=30.0, catalyst=cat, now_et=now_et)
        self.assertIsNotNone(low_iv_plan)
        assert low_iv_plan is not None
        self.assertEqual(low_iv_plan.setup_type, SetupType.NEWS_ORB_BREAKOUT)
        self.assertEqual(low_iv_plan.strategy_type, StrategyType.LONG_CALL)
        self.assertFalse(low_iv_plan.is_credit)

        high_iv_plan = self.engine.build_plan("SPY", bars, quotes, iv_rank=68.0, catalyst=cat, now_et=now_et)
        self.assertIsNotNone(high_iv_plan)
        assert high_iv_plan is not None
        self.assertEqual(high_iv_plan.strategy_type, StrategyType.BULL_CALL_DEBIT_SPREAD)
        self.assertEqual(len(high_iv_plan.legs), 2)
        self.assertGreater(high_iv_plan.entry_limit_price, 0)

    def test_setup3_iron_condor_allowed_on_spy_never_on_nvda(self) -> None:
        now_et = datetime(2026, 12, 4, 11, 30, tzinfo=ET_TZ)
        bars = _make_range_bars(now_et, spot=600.0, count=24)
        spy_exp = (now_et.date() + timedelta(days=2)).strftime("%Y%m%d")
        nvda_exp = (now_et.date() + timedelta(days=7)).strftime("%Y%m%d")

        spy_quotes = _make_chain("SPY", spy_exp, 600.0)
        nvda_quotes = _make_chain("NVDA", nvda_exp, 600.0)
        cat = CatalystSummary("SPY", 2.0, DirectionBias.NEUTRAL, "Quiet mid-day tape", 1)

        spy_plan = self.engine.build_plan("SPY", bars, spy_quotes, iv_rank=62.0, catalyst=cat, now_et=now_et)
        self.assertIsNotNone(spy_plan)
        assert spy_plan is not None
        self.assertEqual(spy_plan.setup_type, SetupType.INDEX_RANGE_HIGH_IV)
        self.assertEqual(spy_plan.strategy_type, StrategyType.IRON_CONDOR)
        self.assertTrue(spy_plan.is_credit)
        self.assertLess(spy_plan.entry_limit_price, 0)

        nvda_cat = CatalystSummary("NVDA", 2.0, DirectionBias.NEUTRAL, "Quiet mid-day tape", 1)
        nvda_plan = self.engine.build_plan("NVDA", bars, nvda_quotes, iv_rank=62.0, catalyst=nvda_cat, now_et=now_et)
        self.assertIsNone(nvda_plan)


if __name__ == "__main__":
    unittest.main()
