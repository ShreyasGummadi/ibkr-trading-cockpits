"""Unit tests for weekend_trader indicators, rollover resolver, strategies, RiskGate, PracticeTape, and Coach."""

import json
import sys
import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from weekend_trader.coach import grade_trade
from weekend_trader.config import WeekendConfig, load_weekend_config
from weekend_trader.crypto_feed import LocalCryptoPaperEngine, synthetic_bars
from weekend_trader.daemon import closed_bars
from weekend_trader.executor import WeekendOrderExecutor
from weekend_trader.ibkr_weekend_client import choose_front_month
from weekend_trader.indicators import (
    compute_snapshot,
    resample_bars,
    round_to_tick,
    session_levels,
    session_vwap,
)
from weekend_trader.journal import WeekendJournal
from weekend_trader.market_hours import globex_status, is_globex_open
from weekend_trader.models import (
    IBKR_FUTURES,
    IBKR_PAXOS,
    LOCAL_CRYPTO_SIM,
    PRACTICE_TAPE,
    SETUP_PULLBACK,
    SETUP_RANGE,
    SETUP_SQUEEZE,
    Bar,
    OrderRequest,
    Quote,
    WeekendPosition,
)
from weekend_trader.practice_tape import PracticeTape
from weekend_trader.risk_gate import WeekendRiskGate
from weekend_trader.strategy_engine import StrategySettings, WeekendStrategyEngine

ET_TZ = ZoneInfo("America/New_York")


def _make_bars(closes: list[float], volumes: list[float] | None = None, spread: float = 0.5, start: datetime | None = None) -> list[Bar]:
    t0 = start or datetime(2026, 12, 4, 15, 0, tzinfo=ET_TZ)
    bars: list[Bar] = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i > 0 else c
        hi = max(o, c) + spread
        lo = min(o, c) - spread
        vol = volumes[i] if volumes else 500.0
        bars.append(Bar(ts=(t0 + timedelta(minutes=5 * i)).astimezone(UTC), open=o, high=hi, low=lo, close=c, volume=vol))
    return bars


class TestWeekendEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg: WeekendConfig = load_weekend_config()
        self.engine = WeekendStrategyEngine()
        self.gate = WeekendRiskGate(self.cfg)
        self.sun_live = datetime(2026, 12, 6, 19, 0, tzinfo=ET_TZ)  # Globex live, past whip guard

    def test_tick_rounding_resample_vwap_and_cme_gap(self) -> None:
        self.assertEqual(round_to_tick(7299.38, 0.25), 7299.5)
        self.assertEqual(round_to_tick(3820.14, 0.10), 3820.1)
        self.assertEqual(round_to_tick(0.091234, 0.00001), 0.09123)

        # Build bars crossing Friday 17:00 ET halt -> Sunday 18:00 ET Globex open
        fri_1630 = datetime(2026, 12, 4, 16, 30, tzinfo=ET_TZ)
        bars: list[Bar] = []
        for i in range(6):  # 16:30..16:55 (ends at 17:00)
            bars.append(Bar(ts=(fri_1630 + timedelta(minutes=5 * i)).astimezone(UTC), open=7300, high=7301, low=7299, close=7300.0 + i * 0.25, volume=100))
        sun_1800 = datetime(2026, 12, 6, 18, 0, tzinfo=ET_TZ)
        for i in range(12):  # 18:00..18:55
            c = 7320.0 + i * 0.5
            bars.append(Bar(ts=(sun_1800 + timedelta(minutes=5 * i)).astimezone(UTC), open=7318.0 if i == 0 else c - 0.5, high=c + 1, low=c - 1, close=c, volume=200))

        htf = resample_bars(bars, 15)
        self.assertLess(len(htf), len(bars))
        vw, sd = session_vwap(bars, "FUTURE")
        self.assertEqual(len(vw), len(bars))
        self.assertGreater(sd[-1], 0.0)

        lv = session_levels(bars, sun_1800 + timedelta(hours=1))
        self.assertEqual(lv.ref_close, 7301.25)
        self.assertEqual(lv.globex_open, 7318.0)
        self.assertIsNotNone(lv.gap_pct)
        self.assertGreater(lv.gap_pct or 0.0, 0.0)

    def test_volume_aware_front_month_picks_mgcg7_over_dead_mgcz6(self) -> None:
        cands = [
            {"local_symbol": "MGCZ6", "con_id": 751494403, "expiry": "20261229", "vol20": 0.0},
            {"local_symbol": "MGCG7", "con_id": 772435617, "expiry": "20270224", "vol20": 12693.0},
        ]
        chosen = choose_front_month(cands, today=date(2026, 12, 6))
        self.assertIsNotNone(chosen)
        assert chosen is not None
        self.assertEqual(chosen["local_symbol"], "MGCG7")
        self.assertTrue(chosen["rolled_ahead"])
        self.assertEqual(chosen["next_local_symbol"], "MGCZ6")

    def test_market_hours_whip_guard_and_friday_cutoff(self) -> None:
        sat = datetime(2026, 12, 5, 14, 0, tzinfo=ET_TZ)
        sun_open_whip = datetime(2026, 12, 6, 18, 4, tzinfo=ET_TZ)
        fri_cut = datetime(2026, 12, 4, 16, 52, tzinfo=ET_TZ)
        self.assertFalse(is_globex_open(sat))
        self.assertTrue(is_globex_open(sun_open_whip))
        self.assertTrue(globex_status(sun_open_whip)["whip_guard_active"])
        self.assertTrue(globex_status(fri_cut)["friday_cutoff_active"])

    def test_strategy_engine_three_setups_and_signal_anatomy(self) -> None:
        mes = self.cfg.spec("MES")
        st = StrategySettings.from_config(self.cfg.strategies, mtf_filter=False)

        # 1. Squeeze Breakout: flat compression -> clean breakout on high RVOL
        closes = [7300.0 + (0.05 if i % 2 == 0 else -0.05) for i in range(55)]
        vols = [200.0] * 55
        closes.append(7300.8)
        vols.append(900.0)
        bars_sq = _make_bars(closes, vols, spread=0.15)
        bars_sq[-1] = Bar(ts=bars_sq[-1].ts, open=7300.0, high=7300.9, low=7299.9, close=7300.8, volume=900.0)
        ev_sq = self.engine.evaluate("MES", bars_sq, mes, st)
        self.assertEqual(len(ev_sq.anatomies), 3)
        self.assertTrue(any(s.setup == SETUP_SQUEEZE and s.direction == "LONG" for s in ev_sq.signals))

        # 2. Trend Pullback: oscillating uptrend (RSI ~50-62) -> pullback to EMA21/VWAP -> green reclaim
        pb_closes = [7250.0 + i * 0.55 + (1.2 if i % 4 in (0, 1) else -1.1) for i in range(53)]
        pb_closes.extend([pb_closes[-1] - 1.5, pb_closes[-1] - 2.6, pb_closes[-1] - 0.5])
        bars_pb = _make_bars(pb_closes, volumes=[400.0] * 55 + [500.0], spread=0.6)
        snap_pre = compute_snapshot(bars_pb, "FUTURE")
        anchor = max(snap_pre.vwap, snap_pre.ema21)
        bars_pb[-2] = Bar(ts=bars_pb[-2].ts, open=anchor + 1.0, high=anchor + 1.5, low=anchor - 0.5, close=anchor - 0.2, volume=450)
        bars_pb[-1] = Bar(ts=bars_pb[-1].ts, open=anchor, high=snap_pre.ema9 + 0.8, low=anchor - 0.3, close=snap_pre.ema9 + 0.35, volume=500)
        ev_pb = self.engine.evaluate("MES", bars_pb, mes, st)
        self.assertTrue(any(s.setup == SETUP_PULLBACK and s.direction == "LONG" for s in ev_pb.signals), ev_pb.anatomies[1].to_dict())

        # Over-extended waterfall crash must NOT trigger Trend Pullback (anti-chase guard)
        wf_closes = [7320.0 - i * 0.4 + (0.6 if i % 3 == 0 else -0.5) for i in range(53)]
        wf_closes.extend([wf_closes[-1] - 6.0, wf_closes[-1] - 14.0, wf_closes[-1] - 24.0])
        ev_wf = self.engine.evaluate("MES", _make_bars(wf_closes, spread=0.5), mes, st)
        self.assertFalse(any(s.setup == SETUP_PULLBACK for s in ev_wf.signals))

        # 3. Range Mean Reversion: sideways oscillation -> extreme oversold spike below lower 2σ band
        rng_closes = [7300.0 + (2.0 if i % 4 < 2 else -2.0) for i in range(54)]
        rng_closes.extend([7298.0, 7295.0, 7291.0, 7287.0, 7282.0, 7275.0])
        bars_rg = _make_bars(rng_closes, spread=0.3)
        ev_rg = self.engine.evaluate("MES", bars_rg, mes, st)
        self.assertTrue(any(s.setup == SETUP_RANGE and s.direction == "LONG" for s in ev_rg.signals))

    def test_risk_gate_caps_drawdown_liquidation_fee_drag_and_whip_guard(self) -> None:
        mes = self.cfg.spec("MES")
        btc = self.cfg.spec("BTC")

        # 1. MES normal approved & sized to <= $100
        d_ok = self.gate.evaluate(
            spec=mes, venue=IBKR_FUTURES, side="LONG", origin="AUTO",
            entry=7300.0, stop=7290.0, target=7320.0, requested_qty=None,
            equity=10000.0, free_equity=10000.0, session_pnl_usd=0.0,
            open_positions=[], now=self.sun_live,
        )
        self.assertTrue(d_ok.approved)
        self.assertEqual(d_ok.quantity, 1.0)  # 10 pts * $5 + $1.24 fee = $51.24; 2 would be $102.48 > $100
        self.assertLessEqual(d_ok.preview.risk_usd, 100.0)

        # 2. Session drawdown halt at -$300
        d_dd = self.gate.evaluate(
            spec=mes, venue=IBKR_FUTURES, side="LONG", origin="MANUAL",
            entry=7300.0, stop=7290.0, target=7320.0, requested_qty=1,
            equity=9700.0, free_equity=9700.0, session_pnl_usd=-300.0,
            open_positions=[], now=self.sun_live,
        )
        self.assertFalse(d_dd.approved)
        self.assertTrue(any("drawdown" in r.lower() for r in d_dd.reasons))

        # 3. Sunday 18:05 ET whip guard blocks AUTO futures
        d_whip = self.gate.evaluate(
            spec=mes, venue=IBKR_FUTURES, side="LONG", origin="AUTO",
            entry=7300.0, stop=7290.0, target=7320.0, requested_qty=1,
            equity=10000.0, free_equity=10000.0, session_pnl_usd=0.0,
            open_positions=[], now=datetime(2026, 12, 6, 18, 5, tzinfo=ET_TZ),
        )
        self.assertFalse(d_whip.approved)

        # 4. Tight crypto scalp triggers fee-drag > 20% warning + 3x leverage computes liquidation price
        d_fee = self.gate.evaluate(
            spec=btc, venue=LOCAL_CRYPTO_SIM, side="SHORT", origin="MANUAL",
            entry=50000.0, stop=50400.0, target=49200.0, requested_qty=None,
            equity=10000.0, free_equity=10000.0, session_pnl_usd=0.0,
            open_positions=[], now=self.sun_live, leverage=3.0, maker=False,
        )
        self.assertTrue(d_fee.approved)
        self.assertIsNotNone(d_fee.preview.liquidation_price)
        self.assertGreater(d_fee.preview.liquidation_price or 0.0, 50400.0)
        self.assertTrue(d_fee.preview.fee_warning)
        self.assertGreater(d_fee.preview.fee_drag_pct_of_1r, 20.0)

        # 5. LocalCryptoPaperEngine fees
        eng = LocalCryptoPaperEngine(self.cfg)
        q = Quote("BTC", 49995.0, 50005.0, 50000.0)
        self.assertGreater(eng.entry_fill("LONG", q, maker=False), eng.entry_fill("LONG", q, maker=True))
        self.assertLess(eng.fee(1000.0, maker=True), eng.fee(1000.0, maker=False))

        # 6. AUTO fee-drag >= 20% hard block + 120s correlated cluster guard
        d_auto_fee = self.gate.evaluate(
            spec=btc, venue=LOCAL_CRYPTO_SIM, side="SHORT", origin="AUTO",
            entry=50000.0, stop=50400.0, target=49200.0, requested_qty=None,
            equity=10000.0, free_equity=10000.0, session_pnl_usd=0.0,
            open_positions=[], now=self.sun_live, leverage=1.0, maker=False,
        )
        self.assertFalse(d_auto_fee.approved)
        self.assertTrue(any("fees eat" in r.lower() for r in d_auto_fee.reasons))

        open_mes = WeekendPosition(
            position_id="open-mes", symbol="MES", asset_class="FUTURE", venue=IBKR_FUTURES, side="LONG",
            quantity=1, entry_price=7300.0, stop_price=7290.0, target_price=7320.0,
            opened_at=self.sun_live - timedelta(seconds=30), origin="AUTO", setup=SETUP_PULLBACK,
        )
        d_corr = self.gate.evaluate(
            spec=self.cfg.spec("MNQ"), venue=IBKR_FUTURES, side="LONG", origin="AUTO",
            entry=26000.0, stop=25970.0, target=26060.0, requested_qty=None,
            equity=10000.0, free_equity=10000.0, session_pnl_usd=0.0,
            open_positions=[open_mes], now=self.sun_live,
        )
        self.assertFalse(d_corr.approved)
        self.assertTrue(any("cooldown" in r.lower() for r in d_corr.reasons))

    def test_closed_bars_strips_forming_candle(self) -> None:
        t0 = datetime(2026, 12, 6, 20, 40, tzinfo=ET_TZ)
        bars = _make_bars([7300.0, 7301.0, 7302.0], start=t0)  # 20:40, 20:45, 20:50
        trimmed = closed_bars(bars, "5m", t0 + timedelta(minutes=11))  # 20:51 -> 20:50 bar still forming
        self.assertEqual(len(trimmed), 2)
        kept = closed_bars(bars, "5m", t0 + timedelta(minutes=15))  # 20:55 -> 20:50 bar completed
        self.assertEqual(len(kept), 3)

    def test_practice_tape_and_trade_coach_grades(self) -> None:
        bars = synthetic_bars("MES", n=250, minutes=5)
        tape = PracticeTape("MES", bars, warmup=80)
        c0 = tape.cursor
        tape.step(3)
        self.assertEqual(tape.cursor, c0 + 3)

        st = StrategySettings.from_config(self.cfg.strategies, mtf_filter=False)
        spec = self.cfg.spec("MES")
        tape.jump_to_next_signal(lambda v: bool(self.engine.evaluate("MES", v, spec, st).signals), max_bars=160)
        self.assertGreater(tape.cursor, c0 + 3)

        # Coach Grade A vs Grade D
        good = WeekendPosition(
            position_id="p1", symbol="MES", asset_class="FUTURE", venue=IBKR_FUTURES, side="LONG",
            quantity=1, entry_price=7300.0, stop_price=7290.0, target_price=7320.0, opened_at=self.sun_live,
            setup=SETUP_PULLBACK, realized_pnl_usd=95.0, realized_r=1.9, mae_r=-0.2, mfe_r=2.1,
            entry_context_json=json.dumps({"mtf_bias": "LONG", "fee_drag_pct": 4.0, "atr": 5.0, "vwap": 7299.0}),
        )
        g_a, s_a, _ = grade_trade(good)
        self.assertEqual(g_a, "A")
        self.assertGreaterEqual(s_a, 85.0)

        bad = WeekendPosition(
            position_id="p2", symbol="BTC", asset_class="CRYPTO", venue=LOCAL_CRYPTO_SIM, side="LONG",
            quantity=0.1, entry_price=50000.0, stop_price=49500.0, target_price=51000.0, opened_at=self.sun_live,
            setup=SETUP_SQUEEZE, realized_pnl_usd=-70.0, realized_r=-1.4, mae_r=-1.4, mfe_r=1.2,
            entry_context_json=json.dumps({"mtf_bias": "SHORT", "fee_drag_pct": 42.0, "atr": 100.0, "vwap": 49600.0}),
        )
        g_d, s_d, tips_d = grade_trade(bad)
        self.assertEqual(g_d, "D")
        self.assertLess(s_d, 55.0)
        self.assertGreaterEqual(len(tips_d), 3)


class TestWeekendExecutionFixes(unittest.IsolatedAsyncioTestCase):
    async def test_auto_trail_and_paxos_error_201_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = load_weekend_config()
            journal = WeekendJournal(Path(tmpdir) / "w.db", Path(tmpdir) / "w.jsonl")
            gate = WeekendRiskGate(cfg)

            mock_ib = MagicMock()
            mock_ib.is_connected = True
            mock_ib.paxos_restricted = False
            mock_ib.contracts = {"BTC": object()}
            mock_ib.place_paxos_ioc = AsyncMock(side_effect=lambda *a, **kw: (setattr(mock_ib, "paxos_restricted", True) or ("RegulatoryRestricted", 0.0, 0.0)))
            mock_ib.modify_order_price = MagicMock(return_value=True)

            ex = WeekendOrderExecutor(cfg, journal, gate, mock_ib)
            now = datetime(2026, 12, 6, 20, 0, tzinfo=ET_TZ)
            q_btc = Quote("BTC", 46490.0, 46510.0, 46500.0)
            req = OrderRequest(
                symbol="BTC", side="LONG", origin="MANUAL", setup="MANUAL",
                stop_mode="PRICE", stop_price=45500.0, target_price=48500.0,
            )
            dec, pos = await ex.submit_order(req, q_btc, None, None, now)
            self.assertTrue(dec.approved)
            self.assertIsNotNone(pos)
            assert pos is not None
            self.assertEqual(pos.venue, LOCAL_CRYPTO_SIM)
            self.assertTrue(mock_ib.paxos_restricted)
            self.assertEqual(ex.resolve_venue(cfg.spec("BTC"), "LONG", 1.0, now), LOCAL_CRYPTO_SIM)

            # Test +1.0R auto-breakeven and +1.5R profit trail on open position
            mes_pos = WeekendPosition(
                position_id="trail-1", symbol="MES", asset_class="FUTURE", venue=PRACTICE_TAPE,
                side="LONG", quantity=1.0, entry_price=7300.0, stop_price=7290.0,
                target_price=7330.0, opened_at=now, initial_quantity=1.0,
                initial_stop_price=7290.0, initial_risk_usd=50.0,
            )
            journal.upsert_position(mes_pos)
            await ex.mark_and_guard_positions({"MES": Quote("MES", 7310.0, 7310.5, 7310.25)}, now)
            after_1r = journal.get_position("trail-1")
            assert after_1r is not None
            self.assertAlmostEqual(after_1r.stop_price, 7301.0)  # +0.10R = 7301.00

            await ex.mark_and_guard_positions({"MES": Quote("MES", 7318.0, 7318.5, 7318.25)}, now)
            after_18r = journal.get_position("trail-1")
            assert after_18r is not None
            self.assertGreaterEqual(after_18r.stop_price, 7307.5)  # trailed >= +0.75R

            # Stale quotes must NOT corrupt MFE or stop_price, and reconcile_with_broker closes flat IBKR_FUTURES locally
            fut_pos = WeekendPosition(
                position_id="fut-rec", symbol="MGC", asset_class="FUTURE", venue=IBKR_FUTURES,
                side="SHORT", quantity=1.0, entry_price=3800.0, stop_price=3810.0,
                target_price=3780.0, opened_at=now, initial_quantity=1.0,
                initial_stop_price=3810.0, initial_risk_usd=100.0,
            )
            journal.upsert_position(fut_pos)
            mock_ib.market_close_future = AsyncMock()
            await ex.mark_and_guard_positions({"MGC": Quote("MGC", 3600.0, 3601.0, 3600.5, stale=True)}, now)
            still_clean = journal.get_position("fut-rec")
            assert still_clean is not None
            self.assertEqual(still_clean.mfe_r, 0.0)
            self.assertEqual(still_clean.stop_price, 3810.0)

            reconciled = await ex.reconcile_with_broker([], {"MGC": Quote("MGC", 3781.0, 3781.5, 3781.2)}, now)
            self.assertEqual(len(reconciled), 1)
            self.assertEqual(reconciled[0].status, "CLOSED")
            self.assertIn("Reconciled", reconciled[0].close_reason)
            mock_ib.market_close_future.assert_not_called()


if __name__ == "__main__":
    unittest.main()
