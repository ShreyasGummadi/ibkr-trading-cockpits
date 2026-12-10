"""Unit tests for OrderExecutor (paper_auto vs live_confirm, BAG combos) and TradingDaemon exits."""

import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ibkr_daytrader.config import load_config
from ibkr_daytrader.executor import OrderExecutor
from ibkr_daytrader.ibkr_client import IBKRClient
from ibkr_daytrader.journal import TradeJournal
from ibkr_daytrader.models import (
    DirectionBias,
    ExecutionMode,
    OptionLegSpec,
    RiskDecision,
    SetupType,
    StrategyOrderPlan,
    StrategyType,
    TrackedPosition,
)
from ibkr_daytrader.trading_daemon import evaluate_position_exit

ET_TZ = ZoneInfo("America/New_York")


class _FakeBracket:
    def __init__(self, action: str, quantity: float, limitPrice: float, takeProfitPrice: float, stopLossPrice: float) -> None:
        self.parent = SimpleNamespace(orderId=101, parentId=0, action=action, totalQuantity=quantity, lmtPrice=limitPrice, transmit=False, tif="DAY")
        self.takeProfit = SimpleNamespace(orderId=102, parentId=101, action="SELL", totalQuantity=quantity, lmtPrice=takeProfitPrice, transmit=False, tif="DAY")
        self.stopLoss = SimpleNamespace(orderId=103, parentId=101, action="SELL", totalQuantity=quantity, auxPrice=stopLossPrice, transmit=True, tif="DAY")


class TestExecutorAndDaemon(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        tmp = Path(self.tmpdir.name)
        self.cfg = load_config()
        self.journal = TradeJournal(
            db_path=tmp / "journal.db",
            jsonl_path=tmp / "trades.jsonl",
            audit_dir=tmp / "audits",
        )
        self.fake_ib = MagicMock()
        self.fake_ib.isConnected.return_value = True
        self.fake_ib.bracketOrder.side_effect = _FakeBracket
        self.placed_calls: list[tuple] = []

        def _record_place(contract, order):
            if not getattr(order, "orderId", None):
                order.orderId = 200 + len(self.placed_calls)
            self.placed_calls.append((contract, order))
            return SimpleNamespace(contract=contract, order=order)

        self.fake_ib.placeOrder.side_effect = _record_place
        self.fake_ib.openTrades.return_value = []

        self.client = IBKRClient(self.cfg, ib=self.fake_ib)
        self.client.connected_port = 4002

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def _single_leg_plan(self) -> StrategyOrderPlan:
        now = datetime(2026, 12, 4, 10, 30, tzinfo=ET_TZ)
        return StrategyOrderPlan(
            symbol="SPY",
            setup_type=SetupType.NEWS_ORB_BREAKOUT,
            strategy_type=StrategyType.LONG_CALL,
            direction=DirectionBias.BULLISH,
            expiry="20261206",
            dte=2,
            legs=[
                OptionLegSpec(
                    con_id=501,
                    symbol="SPY",
                    expiry="20261206",
                    strike=600.0,
                    right="C",
                    action="BUY",
                    ratio=1,
                    bid=1.98,
                    ask=2.02,
                    mid=2.00,
                    delta=0.52,
                )
            ],
            entry_limit_price=2.00,
            is_credit=False,
            max_loss_per_contract_usd=200.0,
            max_profit_per_contract_usd=400.0,
            stop_loss_price=1.44,
            take_profit_price=3.05,
            iv_rank=35.0,
            underlying_price=600.0,
            rationale="Test single leg",
            created_at=now,
            combo_spread_pct=2.0,
        )

    async def test_paper_auto_refuses_live_port(self) -> None:
        self.client.connected_port = 7496  # TWS Live port
        executor = OrderExecutor(self.cfg, self.client, self.journal)
        dec = RiskDecision(approved=True, quantity=1, allowed_risk_usd=250.0, total_max_risk_usd=200.0)
        with self.assertRaises(RuntimeError):
            await executor.execute_plan(self._single_leg_plan(), dec)

    async def test_live_confirm_stages_all_bracket_legs_with_transmit_false(self) -> None:
        self.cfg.mode.execution_mode = ExecutionMode.LIVE_CONFIRM
        self.client.connected_port = 7496
        executor = OrderExecutor(self.cfg, self.client, self.journal)
        dec = RiskDecision(approved=True, quantity=1, allowed_risk_usd=250.0, total_max_risk_usd=200.0)

        pos = await executor.execute_plan(self._single_leg_plan(), dec)
        self.assertEqual(pos.status, "STAGED")
        self.assertEqual(len(self.placed_calls), 3)
        for _, order in self.placed_calls:
            self.assertFalse(order.transmit)

    async def test_credit_combo_bag_signs_and_closing_reverse_bag(self) -> None:
        now = datetime(2026, 12, 4, 11, 30, tzinfo=ET_TZ)
        legs = [
            OptionLegSpec(con_id=701, symbol="SPY", expiry="20261206", strike=595.0, right="P", action="SELL", ratio=1, mid=1.80),
            OptionLegSpec(con_id=702, symbol="SPY", expiry="20261206", strike=592.0, right="P", action="BUY", ratio=1, mid=0.80),
        ]
        plan = StrategyOrderPlan(
            symbol="SPY",
            setup_type=SetupType.INDEX_RANGE_HIGH_IV,
            strategy_type=StrategyType.BULL_PUT_CREDIT_SPREAD,
            direction=DirectionBias.BULLISH,
            expiry="20261206",
            dte=2,
            legs=legs,
            entry_limit_price=-1.00,
            is_credit=True,
            max_loss_per_contract_usd=200.0,
            max_profit_per_contract_usd=100.0,
            stop_loss_price=2.00,
            take_profit_price=0.50,
            iv_rank=58.0,
            underlying_price=600.0,
            rationale="Credit spread",
            created_at=now,
            combo_spread_pct=2.5,
        )
        executor = OrderExecutor(self.cfg, self.client, self.journal)
        dec = RiskDecision(approved=True, quantity=1, allowed_risk_usd=250.0, total_max_risk_usd=200.0)

        pos = await executor.execute_plan(plan, dec)
        open_contract, open_order = self.placed_calls[0]
        self.assertEqual(open_contract.secType, "BAG")
        self.assertEqual(open_order.action, "BUY")
        self.assertEqual(open_order.lmtPrice, -1.00)
        self.assertTrue(open_order.transmit)

        # Close at $0.45 debit -> profit = (1.00 - 0.45)*100 = $55.00
        closed = await executor.close_position(pos, 0.45, "Credit Spread 50% Profit Target")
        close_contract, close_order = self.placed_calls[1]
        self.assertEqual(close_contract.secType, "BAG")
        # Reversed actions on legs: SELL->BUY and BUY->SELL
        self.assertEqual(close_contract.comboLegs[0].action, "BUY")
        self.assertEqual(close_contract.comboLegs[1].action, "SELL")
        self.assertEqual(close_order.action, "BUY")
        self.assertGreater(close_order.lmtPrice, 0)
        self.assertEqual(closed.realized_pnl_usd, 55.0)

    def test_daemon_45m_theta_time_stop_trailing_and_eod_flatten(self) -> None:
        opened = datetime(2026, 12, 4, 10, 0, tzinfo=ET_TZ)
        pos = TrackedPosition(
            position_id="p-long",
            symbol="SPY",
            setup_type=SetupType.NEWS_ORB_BREAKOUT.value,
            strategy_type=StrategyType.LONG_CALL.value,
            expiry="20261206",
            dte=2,
            quantity=1,
            entry_price=2.00,
            is_credit=False,
            max_loss_usd=200.0,
            max_profit_usd=400.0,
            stop_loss_price=1.44,
            take_profit_price=3.05,
            opened_at=opened,
            legs=[],
        )

        # 45 minutes later with stagnant +4% PnL -> triggers theta time-stop
        t_46m = opened + timedelta(minutes=46)
        reason_time = evaluate_position_exit(pos, 2.08, t_46m, self.cfg)
        self.assertIsNotNone(reason_time)
        assert reason_time is not None
        self.assertIn("45m Theta Time-Stop", reason_time)

        # Trailing profit stop: hit +40% ($2.80) at 10:15, then retrace below 28% ($2.50) at 10:20
        pos.peak_pnl_pct = 0.0
        pos.trailing_active = False
        self.assertIsNone(evaluate_position_exit(pos, 2.80, opened + timedelta(minutes=15), self.cfg))
        self.assertTrue(pos.trailing_active)
        reason_trail = evaluate_position_exit(pos, 2.48, opened + timedelta(minutes=20), self.cfg)
        self.assertIsNotNone(reason_trail)
        assert reason_trail is not None
        self.assertIn("Trailing profit stop", reason_trail)

        # Mandatory 15:50 ET EOD flatten
        pos.trailing_active = False
        eod_time = datetime(2026, 12, 4, 15, 50, tzinfo=ET_TZ)
        reason_eod = evaluate_position_exit(pos, 2.15, eod_time, self.cfg)
        self.assertIsNotNone(reason_eod)
        assert reason_eod is not None
        self.assertIn("EOD 15:50 ET", reason_eod)


if __name__ == "__main__":
    unittest.main()
