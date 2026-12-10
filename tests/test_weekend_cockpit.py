"""In-process sandboxed tests for WeekendCockpitServer, CSRF, DOM bracket orders, pro actions, and wallet reset."""

import json
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from aiohttp.streams import StreamReader
from aiohttp.test_utils import make_mocked_request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from weekend_trader.cockpit import WeekendCockpitServer
from weekend_trader.config import WeekendConfig, load_weekend_config
from weekend_trader.daemon import WeekendRuntime
from weekend_trader.ibkr_weekend_client import IBKRWeekendClient


class TestWeekendCockpit(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmpdir.name)
        self.cfg: WeekendConfig = load_weekend_config()
        self.cfg.mode.auto_bot_enabled = False
        self.cfg.cockpit.db_path = str(self.tmp / "wk.db")
        self.cfg.cockpit.jsonl_path = str(self.tmp / "wk.jsonl")
        self.cfg.cockpit.tape_cache_path = str(self.tmp / "tape.json")
        self.rt = WeekendRuntime(self.cfg, offline=True)
        await self.rt.start()
        self.srv = WeekendCockpitServer(self.rt)

    async def asyncTearDown(self) -> None:
        await self.rt.stop()
        self.tmpdir.cleanup()

    async def _call(self, method: str, path: str, body: dict | None = None, headers: dict | None = None):
        hdrs = dict(headers or {})
        reader = StreamReader(MagicMock(), 2**16, loop=None)
        if body is not None:
            hdrs.setdefault("Content-Type", "application/json")
            reader.feed_data(json.dumps(body).encode("utf-8"))
        reader.feed_eof()
        req = make_mocked_request(method, path, headers=hdrs, payload=reader, app=self.srv.app)
        return await self.srv._security_middleware(req, self.srv.app._handle)

    async def test_get_routes_and_csrf_protection(self) -> None:
        r_idx = await self._call("GET", "/")
        self.assertEqual(r_idx.status, 200)
        self.assertIn("Weekend Futures", r_idx.text)

        r_ov = await self._call("GET", "/api/overview")
        self.assertEqual(r_ov.status, 200)
        ov = json.loads(r_ov.text)
        self.assertEqual(len(ov["watchlist"]), 12)
        self.assertEqual(ov["wallet"]["baseline_usd"], 10000.0)

        r_ch = await self._call("GET", "/api/chart?symbol=MGC&bar_size=5m")
        self.assertEqual(r_ch.status, 200)
        ch = json.loads(r_ch.text)
        self.assertEqual(ch["symbol"], "MGC")
        self.assertGreater(len(ch["bars"]), 20)
        self.assertEqual(len(ch["anatomies"]), 3)

        # Missing CSRF token -> 403
        r_no = await self._call("POST", "/api/tape/action", body={"action": "step"})
        self.assertEqual(r_no.status, 403)

    async def test_manual_orders_pro_actions_tape_settings_and_wallet_reset(self) -> None:
        hdr = {"X-CSRF-Token": self.srv.csrf_token}

        # 1. Invalid stop direction rejected by WeekendRiskGate
        q_btc = self.rt.quotes["BTC"]
        r_bad = await self._call("POST", "/api/orders/submit", body={
            "symbol": "BTC", "side": "LONG", "stop_mode": "PRICE",
            "stop_price": q_btc.last * 1.05, "target_price": q_btc.last * 1.10,
        }, headers=hdr)
        self.assertEqual(r_bad.status, 400)

        # 2. Preview & submit a manual MES Practice Tape bracket with qty=2 and 2R target
        q_mes = self.rt.quotes["MES"]
        mes_order = {
            "symbol": "MES", "side": "LONG", "order_type": "MARKET",
            "stop_mode": "TICKS", "stop_value": 24, "target_r": 2.0,
            "quantity": 2, "thesis_note": "VWAP reclaim test",
        }
        r_prev = await self._call("POST", "/api/orders/preview", body=mes_order, headers=hdr)
        self.assertEqual(r_prev.status, 200)
        prev = json.loads(r_prev.text)
        self.assertEqual(prev["venue"], "PRACTICE_TAPE")
        self.assertTrue(prev["decision"]["approved"])

        r_sub = await self._call("POST", "/api/orders/submit", body=mes_order, headers=hdr)
        self.assertEqual(r_sub.status, 200)
        pos = json.loads(r_sub.text)["position"]
        pid = pos["position_id"]
        self.assertEqual(pos["quantity"], 2.0)

        # 3. Move to B/E + Scale 50%
        r_be = await self._call("POST", f"/api/positions/{pid}/action", body={"action": "move_be"}, headers=hdr)
        self.assertEqual(r_be.status, 200)
        r_sc = await self._call("POST", f"/api/positions/{pid}/action", body={"action": "scale_half"}, headers=hdr)
        self.assertEqual(r_sc.status, 200)
        self.assertEqual(json.loads(r_sc.text)["position"]["quantity"], 1.0)

        # 4. Close -> populates Trade Coach grade A-D
        r_cl = await self._call("POST", f"/api/positions/{pid}/action", body={"action": "close"}, headers=hdr)
        self.assertEqual(r_cl.status, 200)
        closed_pos = json.loads(r_cl.text)["position"]
        self.assertIn(closed_pos["coach_grade"], ("A", "B", "C", "D"))

        # 5. Short 2x DOGE routes to LOCAL_CRYPTO_SIM and supports Reverse
        r_doge = await self._call("POST", "/api/orders/submit", body={
            "symbol": "DOGE", "side": "SHORT", "stop_mode": "PCT", "stop_value": 1.0,
            "target_r": 2.0, "leverage": 2.0, "thesis_note": "Short resistance fade",
        }, headers=hdr)
        self.assertEqual(r_doge.status, 200)
        dpid = json.loads(r_doge.text)["position"]["position_id"]

        r_rev = await self._call("POST", f"/api/positions/{dpid}/action", body={"action": "reverse"}, headers=hdr)
        self.assertEqual(r_rev.status, 200)
        self.assertEqual(json.loads(r_rev.text)["opened"]["side"], "LONG")

        # 6. Practice Tape Step + Strategy Settings + Analytics + 1-Click Reset Wallet
        r_tp = await self._call("POST", "/api/tape/action", body={"symbol": "MES", "action": "step", "steps": 2}, headers=hdr)
        self.assertEqual(r_tp.status, 200)

        r_st = await self._call("POST", "/api/strategy/settings", body={"mtf_filter": False, "auto_bot_enabled": False}, headers=hdr)
        self.assertEqual(r_st.status, 200)
        self.assertFalse(json.loads(r_st.text)["auto_bot_enabled"])

        r_an = await self._call("GET", "/api/analytics")
        self.assertEqual(r_an.status, 200)
        an_payload = json.loads(r_an.text)
        # Ensure strict RFC 8259 JSON (no NaN / Infinity tokens)
        json.dumps(an_payload, allow_nan=False)
        self.assertGreaterEqual(an_payload["analytics"]["manual"]["trades"], 2)

        r_rst = await self._call("POST", "/api/session/reset-wallet", body={"flatten_open": True}, headers=hdr)
        self.assertEqual(r_rst.status, 200)
        rst = json.loads(r_rst.text)
        self.assertEqual(rst["epoch"], 2)
        self.assertEqual(rst["wallet"]["equity_usd"], 10000.0)

        # 7. Reconnect endpoint enforces CSRF and returns structured 503 when offline
        r_rec_no = await self._call("POST", "/api/session/reconnect", body={})
        self.assertEqual(r_rec_no.status, 403)
        r_rec = await self._call("POST", "/api/session/reconnect", body={}, headers=hdr)
        self.assertEqual(r_rec.status, 503)
        self.assertFalse(json.loads(r_rec.text)["ok"])

    async def test_ibkr_weekend_client_disconnect_guards_and_fast_reconnect(self) -> None:
        fake_ib = MagicMock()
        fake_ib.isConnected.return_value = True
        fake_ib.accountValues.return_value = []
        fake_ib.accountSummary.return_value = []
        fake_ib.accountSummaryAsync = AsyncMock(return_value=[])
        fake_ib.reqMktData.side_effect = lambda c, *args: SimpleNamespace(contract=c)

        client = IBKRWeekendClient(self.cfg, ib=fake_ib)
        client.account_id = "DU0000000"
        client.connected_port = 7497
        client.contracts = {"MES": SimpleNamespace(symbol="MES")}

        # Error 1100 -> 1101 -> resubscribe_all_quotes -> Error 10197
        client._on_ib_error(-1, 1100, "Connectivity lost")
        self.assertTrue(client.upstream_degraded)
        client._on_ib_error(-1, 1101, "Connectivity restored")
        self.assertFalse(client.upstream_degraded)
        self.assertTrue(client.needs_resubscribe)
        client.resubscribe_all_quotes()
        self.assertFalse(client.needs_resubscribe)
        self.assertIn("MES", client._tickers)
        client._on_ib_error(10, 10197, "Competing live session")
        self.assertTrue(client.competing_session)

        # Error 322 guard: accountSummaryAsync called once across repeated empty polls
        await client.account_summary()
        await client.account_summary()
        self.assertEqual(fake_ib.accountSummaryAsync.await_count, 1)

        # Fast reconnect skips resolve_active_futures when cached today
        client._resolved_date = datetime.now(UTC).date()
        client.futures = {"MES": MagicMock()}
        with (
            patch.object(client, "connect", new=AsyncMock(return_value=7497)),
            patch.object(client, "resolve_active_futures", new=AsyncMock()) as m_res,
            patch.object(client, "qualify_paxos", new=AsyncMock()) as m_pax,
            patch.object(client, "subscribe_quote") as m_sub,
        ):
            port = await client.reconnect(client_id=27, force_resolve=False)
            self.assertEqual(port, 7497)
            m_res.assert_not_awaited()
            m_pax.assert_not_awaited()
            m_sub.assert_called_once_with("MES")


if __name__ == "__main__":
    unittest.main()
