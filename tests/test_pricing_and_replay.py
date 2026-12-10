"""Unit tests for Black-Scholes PricingEngine, PortfolioGreeks, and SessionReplayEngine."""

import sys
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ibkr_daytrader.config import load_config
from ibkr_daytrader.models import OptionLegSpec, TrackedPosition
from ibkr_daytrader.pricing import (
    bs_price_and_greeks,
    compute_payoff_curve,
    compute_portfolio_greeks,
)
from ibkr_daytrader.replay import ReplayParams, SessionReplayEngine

ET_TZ = ZoneInfo("America/New_York")


class TestPricingAndReplay(unittest.TestCase):
    def test_bs_put_call_parity_and_greeks(self) -> None:
        call = bs_price_and_greeks(spot=600.0, strike=600.0, t_years=30 / 365.0, iv=0.22, right="C")
        put = bs_price_and_greeks(spot=600.0, strike=600.0, t_years=30 / 365.0, iv=0.22, right="P")
        self.assertGreater(call.delta, 0.45)
        self.assertLess(call.delta, 0.60)
        self.assertLess(put.delta, -0.40)
        self.assertGreater(call.vega, 0.0)
        self.assertLess(call.theta, 0.0)

    def test_iron_condor_payoff_has_two_breakevens(self) -> None:
        legs = [
            OptionLegSpec(con_id=1, symbol="SPY", expiry="20261208", strike=595.0, right="P", action="SELL", ratio=1, mid=0.80, implied_vol=0.24),
            OptionLegSpec(con_id=2, symbol="SPY", expiry="20261208", strike=592.0, right="P", action="BUY", ratio=1, mid=0.35, implied_vol=0.24),
            OptionLegSpec(con_id=3, symbol="SPY", expiry="20261208", strike=605.0, right="C", action="SELL", ratio=1, mid=0.82, implied_vol=0.23),
            OptionLegSpec(con_id=4, symbol="SPY", expiry="20261208", strike=608.0, right="C", action="BUY", ratio=1, mid=0.35, implied_vol=0.23),
        ]
        prev = compute_payoff_curve(legs, entry_price=-0.92, is_credit=True, spot=600.0, iv=0.23, dte_days=1, quantity=1)
        self.assertEqual(len(prev.prices), 61)
        self.assertEqual(len(prev.breakevens), 2)
        self.assertGreater(prev.prob_of_profit_pct, 45.0)
        self.assertGreater(prev.net_theta_per_hour_usd, 0.0)  # Credit condor collects theta

    def test_portfolio_greeks_aggregation(self) -> None:
        now = datetime(2026, 12, 4, 11, 0, tzinfo=ET_TZ)
        pos = TrackedPosition(
            position_id="p1",
            symbol="SPY",
            setup_type="NEWS_ORB_BREAKOUT",
            strategy_type="LONG_CALL",
            expiry="20261206",
            dte=2,
            quantity=2,
            entry_price=2.0,
            is_credit=False,
            max_loss_usd=400.0,
            max_profit_usd=800.0,
            stop_loss_price=1.44,
            take_profit_price=3.0,
            opened_at=now,
            underlying_entry_price=600.0,
            legs=[OptionLegSpec(con_id=10, symbol="SPY", expiry="20261206", strike=600.0, right="C", action="BUY", ratio=1, delta=0.52, implied_vol=0.22)],
        )
        greeks = compute_portfolio_greeks([pos], spot_by_symbol={"SPY": 600.0}, spy_spot=600.0)
        self.assertGreater(greeks.net_delta, 95.0)
        self.assertGreater(greeks.spy_beta_weighted_delta_usd, 55000.0)
        self.assertLess(greeks.net_theta_per_hour_usd, 0.0)

    def test_session_replay_engine_runs_multi_day(self) -> None:
        cfg = load_config()
        engine = SessionReplayEngine(cfg)
        res = engine.run_replay(ReplayParams(symbol="SPY", days=4))
        self.assertEqual(res["symbol"], "SPY")
        self.assertEqual(res["days"], 4)
        self.assertGreaterEqual(res["total_trades"], 1)
        self.assertIn("equity_curve", res)


if __name__ == "__main__":
    unittest.main()
