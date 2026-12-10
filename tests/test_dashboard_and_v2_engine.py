"""Unit tests for v0.2 SQLite migration, RiskGate cluster guard, executor scale-out, and DashboardServer."""

import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

from aiohttp.streams import StreamReader
from aiohttp.test_utils import make_mocked_request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ibkr_daytrader.config import load_config
from ibkr_daytrader.dashboard import DashboardServer, export_standalone_dashboard_html
from ibkr_daytrader.executor import OrderExecutor
from ibkr_daytrader.ibkr_client import IBKRClient, _finite_float, _finite_int
from ibkr_daytrader.journal import TradeJournal
from ibkr_daytrader.models import (
    AccountMetricsUSD,
    DailyRiskStats,
    DirectionBias,
    OptionLegSpec,
    RiskDecision,
    SetupType,
    StrategyOrderPlan,
    StrategyType,
    TrackedPosition,
)
from ibkr_daytrader.risk_gate import RiskGate
from ibkr_daytrader.trading_daemon import TradingDaemon, evaluate_position_exit

ET_TZ = ZoneInfo("America/New_York")


class TestDashboardAndV2Engine(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmpdir.name)
        self.cfg = load_config()

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_sqlite_migrates_legacy_v01_schema_without_data_loss(self) -> None:
        db_path = self.tmp / "legacy.db"
        with closing(sqlite3.connect(db_path)) as conn:
            conn.execute(
                """
                CREATE TABLE positions (
                    position_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    setup_type TEXT NOT NULL,
                    strategy_type TEXT NOT NULL,
                    expiry TEXT NOT NULL,
                    dte INTEGER NOT NULL,
                    quantity INTEGER NOT NULL,
                    entry_price REAL NOT NULL,
                    is_credit INTEGER NOT NULL,
                    max_loss_usd REAL NOT NULL,
                    max_profit_usd REAL NOT NULL,
                    stop_loss_price REAL NOT NULL,
                    take_profit_price REAL NOT NULL,
                    opened_at TEXT NOT NULL,
                    legs_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    peak_pnl_pct REAL NOT NULL DEFAULT 0.0,
                    trailing_active INTEGER NOT NULL DEFAULT 0,
                    trailing_stop_pnl_pct REAL NOT NULL DEFAULT 0.0,
                    broker_order_id INTEGER,
                    close_price REAL,
                    realized_pnl_usd REAL,
                    closed_at TEXT,
                    close_reason TEXT DEFAULT ''
                )
                """
            )
            conn.execute(
                """
                INSERT INTO positions VALUES (
                    'OLD-1', 'SPY', 'NEWS_ORB_BREAKOUT', 'LONG_CALL', '20261206', 2,
                    1, 1.50, 0, 150.0, 300.0, 1.08, 2.25, '2026-12-04T10:00:00-05:00',
                    '[]', 'CLOSED', 0.2, 0, 0.0, 10, 1.90, 40.0, '2026-12-04T10:30:00-05:00', 'TP'
                )
                """
            )
            conn.commit()

        journal = TradeJournal(db_path, self.tmp / "legacy.jsonl", self.tmp / "audits")
        pos = journal.get_position("OLD-1")
        self.assertIsNotNone(pos)
        assert pos is not None
        self.assertEqual(pos.origin, "AUTO")
        self.assertEqual(pos.realized_pnl_usd, 40.0)

    def test_risk_gate_enforces_directional_cluster_cap_of_2(self) -> None:
        gate = RiskGate(self.cfg)
        now = datetime(2026, 12, 4, 10, 30, tzinfo=ET_TZ)
        acct = AccountMetricsUSD("U1", "USD", 1.0, 40000.0, 35000.0, 80000.0, "MARGIN")
        stats = DailyRiskStats(trade_date="2026-12-04")
        open_pos = [
            TrackedPosition("p1", "SPY", "S1", "LONG_CALL", "20261206", 2, 1, 1.0, False, 100, 200, 0.7, 1.5, now, [], direction="BULLISH"),
            TrackedPosition("p2", "QQQ", "S1", "LONG_CALL", "20261206", 2, 1, 1.0, False, 100, 200, 0.7, 1.5, now, [], direction="BULLISH"),
        ]
        plan = StrategyOrderPlan(
            symbol="NVDA",
            setup_type=SetupType.NEWS_ORB_BREAKOUT,
            strategy_type=StrategyType.LONG_CALL,
            direction=DirectionBias.BULLISH,
            expiry="20261211",
            dte=7,
            legs=[OptionLegSpec(con_id=9, symbol="NVDA", expiry="20261211", strike=145.0, right="C", action="BUY", mid=1.2)],
            entry_limit_price=1.20,
            is_credit=False,
            max_loss_per_contract_usd=120.0,
            max_profit_per_contract_usd=240.0,
            stop_loss_price=0.86,
            take_profit_price=1.80,
            iv_rank=35.0,
            underlying_price=144.0,
            rationale="3rd bullish bet",
            created_at=now,
            combo_spread_pct=1.5,
        )
        dec = gate.evaluate(plan, acct, stats, open_pos, now_et=now)
        self.assertFalse(dec.approved)
        self.assertTrue(any("same-direction" in r for r in dec.reasons))

    async def test_executor_scale_out_half_and_move_be_and_manual_toggle(self) -> None:
        journal = TradeJournal(self.tmp / "j.db", self.tmp / "j.jsonl", self.tmp / "audits")
        fake_ib = MagicMock()
        fake_ib.isConnected.return_value = True
        fake_ib.openTrades.return_value = []
        fake_ib.positions.return_value = []
        client = IBKRClient(self.cfg, ib=fake_ib)
        client.connected_port = 4002
        executor = OrderExecutor(self.cfg, client, journal)

        opened = datetime(2026, 12, 4, 10, 0, tzinfo=ET_TZ)
        pos = TrackedPosition(
            position_id="POS-SCALE-1",
            symbol="SPY",
            setup_type="NEWS_ORB_BREAKOUT",
            strategy_type="LONG_CALL",
            expiry="20261206",
            dte=2,
            quantity=2,
            initial_quantity=2,
            entry_price=1.00,
            is_credit=False,
            max_loss_usd=200.0,
            max_profit_usd=400.0,
            stop_loss_price=0.72,
            take_profit_price=1.52,
            opened_at=opened,
            auto_manage_exits=False,
            legs=[OptionLegSpec(con_id=501, symbol="SPY", expiry="20261206", strike=600.0, right="C", action="BUY", mid=1.00)],
        )
        journal.upsert_position(pos)

        # With auto_manage_exits=False, 45m theta stop does not trigger, while hard stop still works
        self.assertIsNone(evaluate_position_exit(pos, 1.02, opened + timedelta(minutes=50), self.cfg))
        self.assertIsNotNone(evaluate_position_exit(pos, 0.70, opened + timedelta(minutes=10), self.cfg))

        # Scale out 50% at $1.40 -> leaves 1 contract with stop moved to B/E $1.00
        await executor.scale_out_half(pos, 1.40)
        self.assertEqual(pos.quantity, 1)
        self.assertTrue(pos.scaled_out)
        self.assertEqual(pos.stop_loss_price, 1.00)
        slice_pos = journal.get_position("POS-SCALE-1-S1")
        self.assertIsNotNone(slice_pos)
        assert slice_pos is not None
        self.assertEqual(slice_pos.status, "CLOSED")
        self.assertGreater(slice_pos.realized_pnl_usd or 0.0, 35.0)

    async def test_dashboard_server_csrf_payoff_manual_order_and_export(self) -> None:
        demo_db = self.tmp / "demo.db"
        journal = TradeJournal(demo_db, self.tmp / "demo.jsonl", self.tmp / "audits")
        srv = DashboardServer(self.cfg, journal, client=None, demo_mode=True)

        # Export standalone side-pane HTML artifact and verify generative_ui tokens
        art_path = self.tmp / "cockpit_snapshot.html"
        html = export_standalone_dashboard_html(journal, self.cfg, output_path=str(art_path), demo_mode=True)
        self.assertTrue(art_path.exists())
        self.assertIn("tailwindcss.min.js", html)
        self.assertIn("var(--background)", html)
        self.assertIn("themechange", html)

        # Exercise DashboardServer handlers + CSRF middleware in-process (zero OS sockets)
        async def _call(method: str, path: str, body: dict | None = None, headers: dict | None = None):
            hdrs = dict(headers or {})
            if body is not None:
                raw = json.dumps(body).encode("utf-8")
                hdrs.setdefault("Content-Type", "application/json")
                reader = StreamReader(MagicMock(), 2**16, loop=None)
                reader.feed_data(raw)
                reader.feed_eof()
            else:
                reader = StreamReader(MagicMock(), 2**16, loop=None)
                reader.feed_eof()
            req = make_mocked_request(method, path, headers=hdrs, payload=reader, app=srv.app)
            return await srv._security_middleware(req, srv.app._handle)

        # 1. GET overview & chain
        r_ov = await _call("GET", "/api/overview")
        self.assertEqual(r_ov.status, 200)
        ov = json.loads(r_ov.text)
        self.assertTrue(ov["demo_mode"])
        self.assertGreaterEqual(len(ov["positions"]), 8)

        r_ch = await _call("GET", "/api/chain?symbol=AMD")
        self.assertEqual(r_ch.status, 200)
        chain = json.loads(r_ch.text)
        self.assertEqual(chain["symbol"], "AMD")

        # 2. POST without X-CSRF-Token must return 403
        r_nocsrf = await _call("POST", "/api/session/pause-scanner", body={})
        self.assertEqual(r_nocsrf.status, 403)

        headers = {"X-CSRF-Token": srv.csrf_token}

        # 3. Unified RiskGate blocks manual Credit Spread on non-SPY/QQQ (e.g. AMD)
        exp = chain["expirations"][0]["expiry"]
        puts = [r for r in chain["chains"][exp] if r["right"] == "P"]
        bad_payload = {
            "symbol": "AMD",
            "strategy_type": "BULL_PUT_CREDIT_SPREAD",
            "expiry": exp,
            "legs": [
                {**puts[2], "action": "SELL"},
                {**puts[0], "action": "BUY"},
            ],
        }
        r_bad = await _call("POST", "/api/orders/manual", body=bad_payload, headers=headers)
        self.assertEqual(r_bad.status, 400)
        self.assertIn("RiskGate blocked", json.loads(r_bad.text)["error"])

        # 4. Valid manual Long Put on TSLA passes payoff preview & submits cleanly
        r_tsla = await _call("GET", "/api/chain?symbol=TSLA")
        tsla_chain = json.loads(r_tsla.text)
        t_exp = tsla_chain["expirations"][0]["expiry"]
        t_puts = [r for r in tsla_chain["chains"][t_exp] if r["right"] == "P"]
        atm_put = min(t_puts, key=lambda r: abs(abs(r["delta"]) - 0.50))
        atm_put = {**atm_put, "bid": 1.80, "ask": 1.84, "mid": 1.82}
        good_payload = {
            "symbol": "TSLA",
            "strategy_type": "LONG_PUT",
            "expiry": t_exp,
            "spot": tsla_chain["spot"],
            "thesis_note": "Bearish margin warning rejection at VWAP",
            "legs": [{**atm_put, "action": "BUY"}],
        }
        r_prev = await _call("POST", "/api/payoff-preview", body=good_payload, headers=headers)
        self.assertEqual(r_prev.status, 200)
        prev = json.loads(r_prev.text)
        self.assertTrue(prev["decision"]["approved"])
        self.assertEqual(len(prev["payoff"]["expiration_pnl_usd"]), 61)

        r_ok = await _call("POST", "/api/orders/manual", body=good_payload, headers=headers)
        self.assertEqual(r_ok.status, 200)
        created = json.loads(r_ok.text)
        self.assertEqual(created["position"]["origin"], "MANUAL")
        self.assertEqual(created["position"]["symbol"], "TSLA")

    def test_nan_quote_safety_and_persistent_csrf_across_restarts(self) -> None:
        self.assertEqual(_finite_int(float("nan")), 0)
        self.assertEqual(_finite_int(-1.0, 5), 5)
        self.assertEqual(_finite_float(float("nan"), 0.25), 0.25)

        db_path = self.tmp / "persist.db"
        j1 = TradeJournal(db_path, self.tmp / "p1.jsonl", self.tmp / "a1")
        j2 = TradeJournal(db_path, self.tmp / "p2.jsonl", self.tmp / "a2")
        s1 = DashboardServer(self.cfg, j1, client=None, demo_mode=False)
        s2 = DashboardServer(self.cfg, j2, client=None, demo_mode=False)
        self.assertEqual(s1.csrf_token, s2.csrf_token)
        self.assertGreaterEqual(len(s1.csrf_token), 32)

    async def test_account_metrics_error_322_guard_and_daemon_reconnect(self) -> None:
        fake_ib = MagicMock()
        fake_ib.isConnected.return_value = False
        fake_ib.accountValues.return_value = []
        fake_ib.accountSummary.return_value = []
        fake_ib.accountSummaryAsync = AsyncMock(return_value=[])

        client = IBKRClient(self.cfg, ib=fake_ib)
        offline = await client.get_account_metrics_usd()
        self.assertEqual(offline.account_id, "OFFLINE")
        fake_ib.accountSummaryAsync.assert_not_awaited()

        # When connected with empty values, accountSummaryAsync is called once (guards Error 322)
        fake_ib.isConnected.return_value = True
        await client.get_account_metrics_usd()
        await client.get_account_metrics_usd()
        self.assertEqual(fake_ib.accountSummaryAsync.await_count, 1)

        # Populated values cache last valid metrics across subsequent disconnects
        fake_ib.accountValues.return_value = [
            SimpleNamespace(account="DU0000000", tag="NetLiquidation", currency="USD", value="100000"),
        ]
        live = await client.get_account_metrics_usd()
        self.assertEqual(live.net_liq_usd, 100000.0)
        fake_ib.isConnected.return_value = False
        cached = await client.get_account_metrics_usd()
        self.assertEqual(cached.net_liq_usd, 100000.0)

        # TradingDaemon.run_session survives transient disconnect/errors and reconnects cleanly
        journal = TradeJournal(self.tmp / "daemon.db", self.tmp / "dp.jsonl", self.tmp / "da")
        daemon_client = MagicMock()
        daemon_client._stream_tickers = {"stale": object()}
        daemon_client.is_connected = False

        async def _fake_connect(readonly: bool = False) -> int:
            daemon_client.is_connected = True
            return 7497

        daemon_client.connect = AsyncMock(side_effect=_fake_connect)
        calls = {"run_once": 0}

        async def _fake_run_once(now_et: datetime | None = None) -> dict:
            calls["run_once"] += 1
            if calls["run_once"] == 1:
                daemon_client.is_connected = False
                raise ConnectionError("Socket disconnect")
            return {"ok": True}

        daemon = TradingDaemon(self.cfg, daemon_client, journal)
        daemon.run_once = AsyncMock(side_effect=_fake_run_once)

        times = iter(
            [
                datetime(2026, 12, 7, 10, 0, tzinfo=ET_TZ),
                datetime(2026, 12, 7, 10, 1, tzinfo=ET_TZ),
                datetime(2026, 12, 7, 16, 1, tzinfo=ET_TZ),
            ]
        )

        with (
            patch("ibkr_daytrader.trading_daemon.datetime") as mock_dt,
            patch("ibkr_daytrader.trading_daemon.asyncio.sleep", new=AsyncMock()),
        ):
            mock_dt.now.side_effect = lambda tz=None: next(times)
            await daemon.run_session()

        self.assertEqual(daemon_client.connect.await_count, 2)
        self.assertEqual(calls["run_once"], 2)


if __name__ == "__main__":
    unittest.main()
