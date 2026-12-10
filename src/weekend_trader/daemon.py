"""WeekendRuntime orchestrator: IBKR futures & PAXOS + public crypto feed + Practice Tape + Auto-Bot."""

from __future__ import annotations

import asyncio
import json
import logging
import time as _time
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np

from .config import WeekendConfig, parse_hhmm
from .crypto_feed import PublicCryptoFeed, synthetic_bars
from .executor import WeekendOrderExecutor
from .ibkr_weekend_client import IBKRWeekendClient
from .indicators import chart_overlays, pct_change, session_levels
from .journal import WeekendJournal
from .market_hours import ET_TZ, globex_status, is_globex_open, to_et
from .models import (
    IBKR_FUTURES,
    IBKR_PAXOS,
    LOCAL_CRYPTO_SIM,
    PRACTICE_TAPE,
    VENUE_LABELS,
    Bar,
    LeadLagSnapshot,
    OrderRequest,
    Quote,
    SessionLevels,
)
from .practice_tape import PracticeTapeManager
from .risk_gate import WeekendRiskGate
from .strategy_engine import EvaluationResult, StrategySettings, WeekendStrategyEngine

logger = logging.getLogger(__name__)


def _lead_lag(leader: str, follower: str, l_bars: list[Bar], f_bars: list[Bar]) -> LeadLagSnapshot:
    l15 = pct_change(l_bars, 15)
    f15 = pct_change(f_bars, 15)
    corr = lag_corr = 0.0
    n = min(len(l_bars), len(f_bars), 60)
    if n >= 12:
        lr = np.diff([b.close for b in l_bars[-n:]])
        fr = np.diff([b.close for b in f_bars[-n:]])
        if np.std(lr) > 0 and np.std(fr) > 0:
            corr = float(np.corrcoef(lr, fr)[0, 1])
        if len(lr) >= 6 and np.std(lr[:-1]) > 0 and np.std(fr[1:]) > 0:
            lag_corr = float(np.corrcoef(lr[:-1], fr[1:])[0, 1])
    if abs(l15) >= 0.25 and abs(l15 - f15) >= 0.15:
        bias = "LONG" if l15 > f15 else "SHORT"
        note = f"{leader} {l15:+.2f}% leading {follower} {f15:+.2f}%"
    else:
        bias = "NEUTRAL"
        note = "In sync"
    return LeadLagSnapshot(leader, follower, round(l15, 2), round(f15, 2), round(corr, 2), round(lag_corr, 2), bias, note)


def closed_bars(bars: list[Bar], bar_size: str, now: datetime) -> list[Bar]:
    """Exclude the live forming candle so setups only evaluate completed 1m/5m bars."""
    if not bars:
        return bars
    span = 60 if bar_size == "1m" else 300
    now_utc = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
    if (bars[-1].ts + timedelta(seconds=span)) > now_utc:
        return bars[:-1]
    return bars


class WeekendRuntime:
    def __init__(self, cfg: WeekendConfig, offline: bool = False, client_id_override: int | None = None) -> None:
        self.cfg = cfg
        self.offline = offline
        self.client_id_override = client_id_override
        self.journal = WeekendJournal(
            cfg.resolve_path(cfg.cockpit.db_path),
            cfg.resolve_path(cfg.cockpit.jsonl_path),
            baseline_usd=cfg.bankroll.virtual_bankroll_usd,
        )
        self.ibkr = None if offline else IBKRWeekendClient(cfg)
        self.crypto_feed = PublicCryptoFeed(cfg, offline=offline)
        self.tape_mgr = PracticeTapeManager(cfg.resolve_path(cfg.cockpit.tape_cache_path))
        self.strategy_engine = WeekendStrategyEngine()
        self.risk_gate = WeekendRiskGate(cfg)
        self.executor = WeekendOrderExecutor(cfg, self.journal, self.risk_gate, self.ibkr)

        saved_st = self.journal.get_kv("strategy_settings", {})
        self.settings = StrategySettings.from_config(cfg.strategies, cfg.mode.enable_mtf_15m_filter)
        if isinstance(saved_st, dict) and saved_st:
            self.settings.update(saved_st)

        self.auto_bot_enabled = bool(self.journal.get_kv("auto_bot_enabled", cfg.mode.auto_bot_enabled))
        self.active_symbol: str = cfg.futures_symbols[0] if cfg.futures_symbols else "MES"

        self.bars: dict[str, list[Bar]] = {}
        self.quotes: dict[str, Quote] = {}
        self.evals: dict[str, EvaluationResult] = {}
        self.levels: dict[str, SessionLevels] = {}
        self.lead_lag: list[LeadLagSnapshot] = []
        self.account_info: dict[str, Any] = {}
        self.broker_positions: list[dict[str, Any]] = []

        self._seen_signals: set[tuple[str, str, int]] = set()
        self._last_bar_fetch: dict[str, float] = {}
        self._last_bar_bucket: dict[str, int] = {}
        self._running = False
        self._tasks: list[asyncio.Task] = []
        self._reconnect_lock = asyncio.Lock()

    async def start(self) -> None:
        self._running = True
        if not self.offline and self.ibkr is not None:
            try:
                cid = self.client_id_override or self.cfg.ibkr.cockpit_client_id
                await self.ibkr.connect(readonly=False, client_id=cid)
                self.account_info = await self.ibkr.account_summary()
                await self.ibkr.resolve_active_futures()
                await self.ibkr.qualify_paxos()
                for sym in self.ibkr.contracts:
                    self.ibkr.subscribe_quote(sym)
                self.broker_positions = self.ibkr.broker_positions()
            except Exception as exc:  # noqa: BLE001
                logger.warning("IBKR connect failed (using local/tape feeds): %s", exc)

        await self._bootstrap_data()
        if not self.offline and self.ibkr and self.ibkr.is_connected:
            await self.executor.reconcile_with_broker(self.broker_positions, self.quotes, datetime.now(ET_TZ))
        await self.step_engine()
        self._tasks = [
            asyncio.create_task(self._data_loop()),
            asyncio.create_task(self._engine_loop()),
        ]

    async def stop(self) -> None:
        self._running = False
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except asyncio.CancelledError:
                pass
        self._tasks.clear()
        await self.crypto_feed.close()
        if self.ibkr is not None:
            self.ibkr.disconnect()

    # ------------------------------------------------------------ data loading

    async def _bootstrap_data(self) -> None:
        bs = self.settings.bar_size
        # Futures: fetch real 5m Globex bars into cache / bars, ensure Practice Tape ready
        for root in self.cfg.futures_symbols:
            bars: list[Bar] = []
            local_sym = root
            if self.ibkr and self.ibkr.is_connected and root in self.ibkr.contracts:
                bars = await self.ibkr.fetch_bars(root, bs, "2 D")
                f5 = bars if bs == "5m" else await self.ibkr.fetch_bars(root, "5m", "2 D")
                local_sym = self.ibkr.contracts[root].localSymbol
                if f5:
                    self.tape_mgr.save_to_cache(root, f5, local_sym)
                    self.tape_mgr.ensure(root, f5, source=f"IBKR {local_sym}")
                else:
                    self.tape_mgr.ensure(root)
            else:
                self.tape_mgr.ensure(root)
            self.bars[root] = bars or self.tape_mgr.tapes[root].bars
            self._last_bar_fetch[root] = _time.monotonic()

        # Crypto: IBKR PAXOS bars first, then Coinbase/Kraken, then synthetic fallback
        for coin in self.cfg.crypto_symbols:
            spec = self.cfg.spec(coin)
            bars = []
            if self.ibkr and self.ibkr.is_connected and coin in self.ibkr.contracts:
                bars = await self.ibkr.fetch_bars(coin, bs, "1 D")
            if not bars and not self.offline:
                bars = await self.crypto_feed.fetch_candles(spec, bs)
            if not bars:
                bars = synthetic_bars(coin, n=260, minutes=1 if bs == "1m" else 5)
            self.bars[coin] = bars
            self._last_bar_fetch[coin] = _time.monotonic()

        await self._refresh_quotes(with_depth=True)

    async def _refresh_quotes(self, with_depth: bool = False) -> None:
        now = datetime.now(ET_TZ)
        for sym, spec in self.cfg.instruments.items():
            q: Quote | None = None
            if spec.is_future:
                tape_mode = self.executor.resolve_venue(spec, "LONG", 1.0, now, self.tape_mgr.force_tape) == PRACTICE_TAPE
                if tape_mode and sym in self.tape_mgr.tapes:
                    q = self.tape_mgr.tapes[sym].quote(spec)
                elif self.ibkr and self.ibkr.is_connected:
                    q = self.ibkr.get_quote(sym)
                if q is None and self.bars.get(sym):
                    last = self.bars[sym][-1].close
                    q = Quote(sym, last - spec.min_tick, last + spec.min_tick, last, source="BAR", stale=True, ts=_time.time())
            else:
                if self.ibkr and self.ibkr.is_connected and sym in self.ibkr.contracts:
                    q = self.ibkr.get_quote(sym)
                if q is None or q.stale:
                    pub = await self.crypto_feed.fetch_quote(spec, with_depth=(with_depth or sym == self.active_symbol))
                    if pub is not None:
                        q = pub
                if q is None and self.bars.get(sym):
                    last = self.bars[sym][-1].close
                    q = Quote(sym, last - spec.min_tick, last + spec.min_tick, last, source="SYNTH", stale=True, ts=_time.time())
            if q is not None:
                self.quotes[sym] = q

    async def _refresh_bars_if_due(self) -> None:
        now_m = _time.monotonic()
        now_ep = _time.time()
        bs = self.settings.bar_size
        span = 60 if bs == "1m" else 300
        cur_bucket = int(max(now_ep - 3.0, 0.0) // span)
        for sym, spec in self.cfg.instruments.items():
            last_f = self._last_bar_fetch.get(sym, 0.0)
            if now_m - last_f < 10.0:
                continue
            bucket_changed = cur_bucket != self._last_bar_bucket.get(sym)
            due = self.cfg.session.bar_refresh_active_sec if sym == self.active_symbol else self.cfg.session.bar_refresh_background_sec
            if not bucket_changed and (now_m - last_f) < due:
                continue
            self._last_bar_fetch[sym] = now_m
            self._last_bar_bucket[sym] = cur_bucket
            bars: list[Bar] = []
            if self.ibkr and self.ibkr.is_connected and sym in self.ibkr.contracts:
                bars = await self.ibkr.fetch_bars(sym, bs, "2 D" if spec.is_future else "1 D")
            elif not spec.is_future and not self.offline:
                bars = await self.crypto_feed.fetch_candles(spec, bs)
            if bars:
                self.bars[sym] = bars

    def bars_for(self, symbol: str) -> list[Bar]:
        spec = self.cfg.spec(symbol)
        now = datetime.now(ET_TZ)
        if spec.is_future and self.executor.resolve_venue(spec, "LONG", 1.0, now, self.tape_mgr.force_tape) == PRACTICE_TAPE:
            if symbol in self.tape_mgr.tapes:
                return self.tape_mgr.tapes[symbol].visible()
        return self.bars.get(symbol, [])

    # ------------------------------------------------------------ engine & loops

    async def step_engine(self, now: datetime | None = None) -> None:
        now = to_et(now or datetime.now(ET_TZ))
        self.tape_mgr.tick_all()
        await self._refresh_quotes()

        # Recompute indicators, session levels & strategy anatomies across all 12 symbols
        for sym, spec in self.cfg.instruments.items():
            b = self.bars_for(sym)
            if not b:
                continue
            tape_mode = (
                spec.is_future
                and self.executor.resolve_venue(spec, "LONG", 1.0, now, self.tape_mgr.force_tape) == PRACTICE_TAPE
            )
            eval_bars = b if (tape_mode or self.offline) else closed_bars(b, self.settings.bar_size, now)
            ev = self.strategy_engine.evaluate(sym, eval_bars, spec, self.settings)
            self.evals[sym] = ev
            self.levels[sym] = session_levels(b, now)

            if self.auto_bot_enabled and ev.signals:
                for sig in ev.signals:
                    if sig.anatomy.mode != "AUTO":
                        continue
                    key = (sig.symbol, sig.setup, sig.bar_ts)
                    if key in self._seen_signals:
                        continue
                    self._seen_signals.add(key)
                    req = OrderRequest(
                        symbol=sig.symbol,
                        side=sig.direction,
                        origin="AUTO",
                        setup=sig.setup,
                        order_type="MARKET",
                        stop_mode="PRICE",
                        stop_price=sig.stop_price,
                        target_price=sig.target_price,
                        rationale=sig.rationale,
                        anatomy_json=json.dumps(sig.anatomy.to_dict()),
                    )
                    await self.executor.submit_order(
                        req, self.quotes.get(sym), sig.snapshot, eval_bars, now, force_tape=self.tape_mgr.force_tape
                    )

        # Cross-asset lead-lag strip
        self.lead_lag = [
            _lead_lag("BTC", "MNQ", self.bars_for("BTC"), self.bars_for("MNQ")),
            _lead_lag("BTC", "MES", self.bars_for("BTC"), self.bars_for("MES")),
            _lead_lag("SOL", "MNQ", self.bars_for("SOL"), self.bars_for("MNQ")),
        ]

        await self.executor.mark_and_guard_positions(self.quotes, now)

        # Friday 16:50 ET Futures flatten (+ optional Mon-Thu 16:55 maintenance flatten)
        t = now.time()
        fri_cut = parse_hhmm(self.cfg.session.friday_futures_cutoff)
        maint_cut = parse_hhmm(self.cfg.session.daily_maintenance_flatten_time)
        if now.weekday() == 4 and fri_cut <= t < parse_hhmm("17:10"):
            await self.executor.flatten_all(self.quotes, now, reason="Friday Futures Weekend Flatten", asset_class="FUTURE")
        elif self.cfg.mode.daily_maintenance_flatten and now.weekday() <= 3 and maint_cut <= t < parse_hhmm("17:00"):
            await self.executor.flatten_all(self.quotes, now, reason="Daily Maintenance Flatten", asset_class="FUTURE")

    async def force_reconnect(self, force_resolve: bool = False) -> dict[str, Any]:
        if self.offline or self.ibkr is None:
            return {"ok": False, "ibkr_connected": False, "note": "Offline mode"}
        async with self._reconnect_lock:
            cid = self.client_id_override or self.cfg.ibkr.cockpit_client_id
            try:
                await self.ibkr.reconnect(client_id=cid, force_resolve=force_resolve)
                self.account_info = await self.ibkr.account_summary()
                self.broker_positions = self.ibkr.broker_positions()
                await self._refresh_quotes(with_depth=True)
                await self.executor.reconcile_with_broker(
                    self.broker_positions, self.quotes, datetime.now(ET_TZ)
                )
                return {
                    "ok": True,
                    "ibkr_connected": self.ibkr.is_connected,
                    "port": self.ibkr.connected_port,
                    "note": self.ibkr.last_status_note,
                }
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "ibkr_connected": False, "note": str(exc)}

    async def _data_loop(self) -> None:
        last_reconnect = 0.0
        reconnect_backoff = 3.0
        last_ping = _time.monotonic()
        while self._running:
            try:
                if not self.offline and self.ibkr is not None:
                    if self.ibkr.is_connected and self.ibkr.needs_resubscribe:
                        self.ibkr.resubscribe_all_quotes()
                    if self.ibkr.is_connected and (_time.monotonic() - last_ping) >= 30.0:
                        last_ping = _time.monotonic()
                        await self.ibkr.ping(timeout=5.0)
                    if (
                        not self.ibkr.is_connected
                        and (_time.monotonic() - last_reconnect) >= reconnect_backoff
                    ):
                        last_reconnect = _time.monotonic()
                        res = await self.force_reconnect(force_resolve=False)
                        if res.get("ok"):
                            reconnect_backoff = 3.0
                            last_ping = _time.monotonic()
                        else:
                            reconnect_backoff = min(reconnect_backoff * 1.5, 12.0)
                            logger.warning(
                                "IBKR reconnect failed (retry in %.1fs): %s",
                                reconnect_backoff,
                                res.get("note", ""),
                            )
                await self._refresh_bars_if_due()
                await self._refresh_quotes(with_depth=True)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("data loop err: %s", exc)
            await asyncio.sleep(self.cfg.session.crypto_quote_poll_sec)

    async def _engine_loop(self) -> None:
        while self._running:
            try:
                await self.step_engine()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("engine loop err: %s", exc)
            await asyncio.sleep(self.cfg.session.loop_interval_sec)

    # ------------------------------------------------------------ UI payloads

    def chart_payload(self, symbol: str, bar_size: str | None = None) -> dict[str, Any]:
        sym = symbol.upper()
        self.active_symbol = sym
        spec = self.cfg.spec(sym)
        bars = self.bars_for(sym)[-180:]
        ov = chart_overlays(bars, spec.asset_class)
        lv = self.levels.get(sym) or session_levels(bars)
        ev = self.evals.get(sym)
        return {
            "symbol": sym,
            "bar_size": bar_size or self.settings.bar_size,
            "min_tick": spec.min_tick,
            "bars": [b.to_dict() for b in bars],
            "overlays": ov,
            "levels": lv.to_dict(),
            "snapshot": ev.snapshot.to_dict() if ev else {},
            "anatomies": [a.to_dict() for a in ev.anatomies] if ev else [],
        }

    def overview_payload(self) -> dict[str, Any]:
        now = datetime.now(ET_TZ)
        ws = self.executor.wallet_state(now)
        g_st = globex_status(now, parse_hhmm(self.cfg.session.friday_futures_cutoff), self.cfg.session.sunday_whip_guard_minutes)

        watchlist = []
        for sym, spec in self.cfg.instruments.items():
            q = self.quotes.get(sym)
            b = self.bars_for(sym)
            ev = self.evals.get(sym)
            venue = self.executor.resolve_venue(spec, "LONG", 1.0, now, self.tape_mgr.force_tape)
            fc = self.ibkr.futures.get(sym) if self.ibkr else None
            watchlist.append({
                "symbol": sym,
                "asset_class": spec.asset_class,
                "exchange": fc.exchange if fc else spec.exchange,
                "local_symbol": fc.local_symbol if fc else sym,
                "venue": venue,
                "venue_label": VENUE_LABELS.get(venue, venue),
                "spec": spec.to_dict(),
                "quote": q.to_dict() if q else None,
                "chg_15m_pct": round(pct_change(b, 15), 2) if b else 0.0,
                "snapshot": ev.snapshot.to_dict() if ev else {},
                "triggered": [s.setup for s in ev.signals] if ev else [],
                "rolled_ahead": fc.rolled_ahead if fc else False,
                "days_to_expiry": fc.days_to_expiry if fc else None,
            })

        rollovers = [fc.to_dict() for fc in (self.ibkr.futures.values() if self.ibkr else []) if fc.rolled_ahead]
        all_pos = self.journal.get_positions()
        tape = self.tape_mgr.tapes.get(self.active_symbol) or next(iter(self.tape_mgr.tapes.values()), None)

        return {
            "ts_et": now.isoformat(),
            "ibkr_connected": bool(self.ibkr and self.ibkr.is_connected),
            "ibkr_port": self.ibkr.connected_port if self.ibkr else None,
            "ibkr_upstream_degraded": bool(self.ibkr and self.ibkr.upstream_degraded),
            "ibkr_competing_session": bool(self.ibkr and self.ibkr.competing_session),
            "ibkr_status_note": self.ibkr.last_status_note if self.ibkr else "",
            "account_id": self.ibkr.account_id if self.ibkr else "OFFLINE",
            "account_info": self.account_info,
            "globex": g_st,
            "force_tape": self.tape_mgr.force_tape,
            "auto_bot_enabled": self.auto_bot_enabled,
            "wallet": ws,
            "rollovers": rollovers,
            "lead_lag": [ll.to_dict() for ll in self.lead_lag],
            "tape": tape.to_dict() if tape else None,
            "settings": self.settings.to_dict(),
            "watchlist": watchlist,
            "positions": [p.to_dict() for p in all_pos],
            "decisions": self.journal.recent_decisions(50),
            "active_chart": self.chart_payload(self.active_symbol),
            "broker_positions": self.broker_positions,
        }
