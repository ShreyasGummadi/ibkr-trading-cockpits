"""Unit tests for deterministic RiskGate safety checks and CAD->USD sizing."""

import sys
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ibkr_daytrader.config import load_config
from ibkr_daytrader.models import (
    AccountMetricsUSD,
    DailyRiskStats,
    DirectionBias,
    OptionLegSpec,
    SetupType,
    StrategyOrderPlan,
    StrategyType,
    TrackedPosition,
)
from ibkr_daytrader.risk_gate import RiskGate

ET_TZ = ZoneInfo("America/New_York")


def _sample_plan(
    symbol: str = "SPY",
    strategy: StrategyType = StrategyType.LONG_CALL,
    dte: int = 2,
    entry_limit: float = 1.20,
    max_loss_contract: float = 120.0,
    spread_pct: float = 1.5,
    legs: list[OptionLegSpec] | None = None,
) -> StrategyOrderPlan:
    now = datetime(2026, 12, 4, 10, 30, tzinfo=ET_TZ)
    default_legs = legs or [
        OptionLegSpec(
            con_id=111,
            symbol=symbol,
            expiry="20261206",
            strike=600.0,
            right="C",
            action="BUY",
            ratio=1,
            bid=1.19,
            ask=1.21,
            mid=1.20,
            delta=0.52,
        )
    ]
    return StrategyOrderPlan(
        symbol=symbol,
        setup_type=SetupType.NEWS_ORB_BREAKOUT,
        strategy_type=strategy,
        direction=DirectionBias.BULLISH,
        expiry="20261206",
        dte=dte,
        legs=default_legs,
        entry_limit_price=entry_limit,
        is_credit=strategy.is_credit,
        max_loss_per_contract_usd=max_loss_contract,
        max_profit_per_contract_usd=240.0,
        stop_loss_price=0.86,
        take_profit_price=1.80,
        iv_rank=35.0,
        underlying_price=600.0,
        rationale="Unit test plan",
        created_at=now,
        combo_spread_pct=spread_pct,
    )


class TestRiskGate(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = load_config()
        self.gate = RiskGate(self.cfg)
        self.now_et = datetime(2026, 12, 4, 10, 30, tzinfo=ET_TZ)
        # Example: 45,000 CAD * 0.72 = 32,400 USD -> 1% = 324 USD, capped at $250 USD
        self.acct = AccountMetricsUSD(
            account_id="U123456",
            base_currency="CAD",
            fx_cad_to_usd=0.72,
            net_liq_usd=32400.0,
            available_funds_usd=25000.0,
            buying_power_usd=60000.0,
            account_type="MARGIN",
        )
        self.stats = DailyRiskStats(trade_date="2026-12-04")

    def test_approves_and_sizes_under_1pct_and_250_cap(self) -> None:
        plan = _sample_plan(max_loss_contract=120.0)
        dec = self.gate.evaluate(plan, self.acct, self.stats, [], now_et=self.now_et)
        self.assertTrue(dec.approved)
        self.assertEqual(dec.allowed_risk_usd, 250.0)
        self.assertEqual(dec.quantity, 2)  # floor(250 / 120) = 2
        self.assertEqual(dec.total_max_risk_usd, 240.0)

    def test_smaller_account_uses_1pct_instead_of_250(self) -> None:
        small_acct = AccountMetricsUSD("U1", "CAD", 0.72, net_liq_usd=15000.0, available_funds_usd=10000.0, buying_power_usd=20000.0)
        plan = _sample_plan(max_loss_contract=70.0)
        dec = self.gate.evaluate(plan, small_acct, self.stats, [], now_et=self.now_et)
        self.assertTrue(dec.approved)
        self.assertEqual(dec.allowed_risk_usd, 150.0)
        self.assertEqual(dec.quantity, 2)

    def test_rejects_naked_short_option(self) -> None:
        naked_leg = [
            OptionLegSpec(con_id=222, symbol="SPY", expiry="20261206", strike=610.0, right="C", action="SELL", ratio=1, mid=1.0)
        ]
        plan = _sample_plan(legs=naked_leg)
        dec = self.gate.evaluate(plan, self.acct, self.stats, [], now_et=self.now_et)
        self.assertFalse(dec.approved)
        self.assertTrue(any("Naked short" in r for r in dec.reasons))

    def test_rejects_credit_spread_on_single_stock(self) -> None:
        legs = [
            OptionLegSpec(con_id=1, symbol="NVDA", expiry="20261211", strike=140.0, right="P", action="SELL", ratio=1, mid=1.8),
            OptionLegSpec(con_id=2, symbol="NVDA", expiry="20261211", strike=135.0, right="P", action="BUY", ratio=1, mid=0.8),
        ]
        plan = _sample_plan(
            symbol="NVDA",
            strategy=StrategyType.BULL_PUT_CREDIT_SPREAD,
            dte=7,
            entry_limit=-1.0,
            max_loss_contract=200.0,
            legs=legs,
        )
        dec = self.gate.evaluate(plan, self.acct, self.stats, [], now_et=self.now_et)
        self.assertFalse(dec.approved)
        self.assertTrue(any("restricted to" in r for r in dec.reasons))

    def test_rejects_0dte_single_stock_and_late_spy_0dte(self) -> None:
        stock_0dte = _sample_plan(symbol="AAPL", dte=0)
        dec_stock = self.gate.evaluate(stock_0dte, self.acct, self.stats, [], now_et=self.now_et)
        self.assertFalse(dec_stock.approved)
        self.assertTrue(any("0DTE is strictly banned" in r for r in dec_stock.reasons))

        spy_0dte = _sample_plan(symbol="SPY", dte=0)
        after_1pm = datetime(2026, 12, 4, 13, 15, tzinfo=ET_TZ)
        dec_spy = self.gate.evaluate(spy_0dte, self.acct, self.stats, [], now_et=after_1pm)
        self.assertFalse(dec_spy.approved)
        self.assertTrue(any("13:00 ET" in r for r in dec_spy.reasons))

    def test_circuit_breakers_daily_loss_and_streak(self) -> None:
        plan = _sample_plan()
        loss_stats = DailyRiskStats(trade_date="2026-12-04", realized_pnl_usd=-850.0)
        dec_loss = self.gate.evaluate(plan, self.acct, loss_stats, [], now_et=self.now_et)
        self.assertFalse(dec_loss.approved)
        self.assertTrue(any("Daily loss limit" in r for r in dec_loss.reasons))

        streak_stats = DailyRiskStats(trade_date="2026-12-04", consecutive_losses=3)
        dec_streak = self.gate.evaluate(plan, self.acct, streak_stats, [], now_et=self.now_et)
        self.assertFalse(dec_streak.approved)
        self.assertTrue(any("Consecutive loss" in r for r in dec_streak.reasons))

    def test_concurrency_and_macro_blackout_and_spread(self) -> None:
        plan = _sample_plan(symbol="SPY", spread_pct=5.5)
        open_pos = [
            TrackedPosition("p1", "QQQ", "S1", "LONG_CALL", "20261206", 2, 1, 1.0, False, 100, 200, 0.7, 1.5, self.now_et, []),
            TrackedPosition("p2", "NVDA", "S1", "LONG_CALL", "20261211", 7, 1, 1.0, False, 100, 200, 0.7, 1.5, self.now_et, []),
            TrackedPosition("p3", "AMD", "S1", "LONG_CALL", "20261211", 7, 1, 1.0, False, 100, 200, 0.7, 1.5, self.now_et, []),
        ]
        dec = self.gate.evaluate(
            plan,
            self.acct,
            self.stats,
            open_pos,
            now_et=self.now_et,
            macro_blackout=(True, "FOMC blackout"),
        )
        self.assertFalse(dec.approved)
        self.assertTrue(any("Max open positions" in r for r in dec.reasons))
        self.assertTrue(any("FOMC blackout" in r for r in dec.reasons))
        self.assertTrue(any("spread" in r for r in dec.reasons))


if __name__ == "__main__":
    unittest.main()
