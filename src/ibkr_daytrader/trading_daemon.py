"""Hybrid TradingDaemon: streaming marks, 52w IVR, 50% scale-out, MAE/MFE, 15m/30m post-exit, 15:50 ET flatten."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .alerts import AlertDispatcher
from .config import TradingConfig
from .executor import OrderExecutor
from .ibkr_client import IBKRClient
from .indicators import compute_indicator_snapshot
from .journal import TradeJournal
from .models import DecisionLogEntry, StrategyType, TrackedPosition
from .news_catalyst import MacroBlackoutChecker, NewsCatalystService
from .risk_gate import RiskGate
from .scanner import DynamicWatchlistScanner
from .strategy_engine import StrategyEngine

logger = logging.getLogger(__name__)
ET_TZ = ZoneInfo("America/New_York")


def _to_et(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=ET_TZ)
    return dt.astimezone(ET_TZ)


def compute_position_pnl_pct(pos: TrackedPosition, current_mark: float) -> float:
    """Compute PnL % relative to entry debit or credit collected."""
    if pos.is_credit:
        init_credit = abs(pos.entry_price)
        if init_credit <= 0:
            return 0.0
        return (init_credit - current_mark) / init_credit
    if pos.entry_price <= 0:
        return 0.0
    return (current_mark - pos.entry_price) / pos.entry_price


def compute_position_unrealized_usd(pos: TrackedPosition, current_mark: float) -> float:
    if pos.is_credit:
        pnl_per_share = abs(pos.entry_price) - abs(current_mark)
    else:
        pnl_per_share = current_mark - pos.entry_price
    return round(pnl_per_share * 100.0 * pos.quantity, 2)


def update_excursion_metrics(pos: TrackedPosition, current_mark: float) -> float:
    """Update last_mark_price, unrealized_pnl_usd, MAE %, and MFE % in-place."""
    pnl_pct = compute_position_pnl_pct(pos, current_mark)
    pos.last_mark_price = round(current_mark, 2)
    pos.unrealized_pnl_usd = compute_position_unrealized_usd(pos, current_mark)
    if pnl_pct > pos.mfe_pct:
        pos.mfe_pct = round(pnl_pct, 4)
    if pnl_pct < pos.mae_pct:
        pos.mae_pct = round(pnl_pct, 4)
    if pnl_pct > pos.peak_pnl_pct:
        pos.peak_pnl_pct = round(pnl_pct, 4)
    return pnl_pct


def evaluate_position_exit(
    pos: TrackedPosition,
    current_mark: float,
    now_et: datetime,
    cfg: TradingConfig,
) -> str | None:
    """Pure exit evaluator returning exit reason string if position should close, else None."""
    ref = _to_et(now_et)
    eod_time = cfg.session.time_of("eod_flatten_time")
    if ref.time() >= eod_time:
        return f"EOD {cfg.session.eod_flatten_time} ET mandatory flatten"

    pnl_pct = update_excursion_metrics(pos, current_mark)
    strat = StrategyType(pos.strategy_type)

    # Hard stop always remains active even if auto_manage_exits is toggled off
    if strat.is_single_leg:
        if current_mark <= pos.stop_loss_price or pnl_pct <= -cfg.exits.long_stop_loss_pct:
            return f"Stop-Loss hit ({pnl_pct * 100:.1f}% <= -{cfg.exits.long_stop_loss_pct * 100:.0f}%)"
        if not pos.auto_manage_exits:
            return None

        if pnl_pct >= cfg.exits.long_trail_activation_pct:
            pos.trailing_active = True
            pos.trailing_stop_pnl_pct = round(
                pos.peak_pnl_pct - cfg.exits.long_trail_retrace_pct, 4
            )
        elif pos.trailing_active:
            pos.trailing_stop_pnl_pct = round(
                max(
                    pos.trailing_stop_pnl_pct,
                    pos.peak_pnl_pct - cfg.exits.long_trail_retrace_pct,
                ),
                4,
            )

        if pos.trailing_active and pnl_pct <= pos.trailing_stop_pnl_pct:
            return (
                f"Trailing profit stop hit (PnL {pnl_pct * 100:.1f}% <= trail "
                f"{pos.trailing_stop_pnl_pct * 100:.1f}%, peak {pos.peak_pnl_pct * 100:.1f}%)"
            )

        held = ref - _to_et(pos.opened_at)
        if held >= timedelta(minutes=cfg.exits.long_stagnant_minutes):
            band = cfg.exits.long_stagnant_band_pct
            if -band <= pnl_pct <= band:
                return (
                    f"45m Theta Time-Stop ({int(held.total_seconds() // 60)}m held, "
                    f"stagnant PnL {pnl_pct * 100:.1f}%)"
                )
        return None

    if strat.is_debit_spread:
        if current_mark <= pos.stop_loss_price or pnl_pct <= -cfg.exits.debit_spread_stop_loss_pct:
            return f"Debit Spread Stop-Loss ({pnl_pct * 100:.1f}%)"
        if not pos.auto_manage_exits:
            return None
        if current_mark >= pos.take_profit_price:
            return f"Debit Spread Take-Profit target (${current_mark:.2f} >= ${pos.take_profit_price:.2f})"
        return None

    # Credit spread / Iron Condor
    init_credit = abs(pos.entry_price)
    if current_mark >= max(pos.stop_loss_price, init_credit * cfg.exits.credit_stop_loss_credit_mult):
        return f"Credit Spread 2.0x Credit Stop-Loss (${current_mark:.2f})"
    if not pos.auto_manage_exits:
        return None
    if current_mark <= init_credit * (1.0 - cfg.exits.credit_take_profit_pct):
        return f"Credit Spread 50% Profit Target (${current_mark:.2f})"
    return None


class TradingDaemon:
    """Async session daemon managing streaming marks, watchlist, setups, exits, and EOD flatten."""

    def __init__(
        self,
        cfg: TradingConfig,
        client: IBKRClient,
        journal: TradeJournal,
        alerts: AlertDispatcher | None = None,
    ) -> None:
        self.cfg = cfg
        self.client = client
        self.journal = journal
        self.alerts = alerts or AlertDispatcher(cfg)
        self.catalyst_svc = NewsCatalystService(cfg)
        self.scanner = DynamicWatchlistScanner(cfg, self.catalyst_svc)
        self.strategy = StrategyEngine(cfg)
        self.risk_gate = RiskGate(cfg)
        self.executor = OrderExecutor(cfg, client, journal, alerts=self.alerts)
        self.watchlist_symbols: list[str] = list(cfg.watchlist.pinned_symbols)
        self._last_watchlist_refresh: datetime | None = None
        self._last_scan_run: datetime | None = None
        self._flattened_today: set[str] = set()
        self._audited_today: set[str] = set()
        self._reconciled_startup = False

    async def _estimate_position_mark(self, pos: TrackedPosition) -> float:
        """Prefer persistent streaming reqMktData ticker mark; fallback to snapshot poll if unsubscribed."""
        await self.client.subscribe_position_legs(pos)
        streamed = self.client.get_live_position_mark_and_greeks(pos)
        if streamed is not None and streamed > 0:
            return streamed

        try:
            bars = await self.client.fetch_intraday_bars(pos.symbol, bar_size="5 mins", duration="1 D")
            spot = bars[-1].close if bars else 0.0
            if spot <= 0:
                return pos.last_mark_price or abs(pos.entry_price)
            quotes = await self.client.fetch_option_chain_quotes(
                pos.symbol,
                underlying_price=spot,
                valid_expirations=[pos.expiry],
                rights=("C", "P"),
                strike_band_pct=0.12,
                allow_delayed_fallback=(self.client.market_data_type == 3),
            )
            by_con = {q.con_id: q for q in quotes}
            if len(pos.legs) == 1:
                q = by_con.get(pos.legs[0].con_id)
                return q.mid if q and q.mid > 0 else (pos.last_mark_price or abs(pos.entry_price))

            net = 0.0
            for leg in pos.legs:
                q = by_con.get(leg.con_id)
                if not q or q.mid <= 0:
                    return pos.last_mark_price or abs(pos.entry_price)
                if pos.is_credit:
                    net += q.mid if leg.action == "SELL" else -q.mid
                else:
                    net += q.mid if leg.action == "BUY" else -q.mid
            return round(max(0.01, net), 2)
        except Exception:
            return pos.last_mark_price or abs(pos.entry_price)

    async def _sample_post_exit_prices(self, ref: datetime) -> None:
        """Populate 15m and 30m post-exit option prices on recently closed trades today."""
        today_str = ref.strftime("%Y-%m-%d")
        closed_today = [
            p
            for p in self.journal.get_all_positions(days=1)
            if p.status == "CLOSED"
            and p.closed_at is not None
            and p.closed_at.strftime("%Y-%m-%d") == today_str
            and (p.post_exit_15m_price is None or p.post_exit_30m_price is None)
            and p.legs
        ]
        for p in closed_today:
            assert p.closed_at is not None
            elapsed = (ref - _to_et(p.closed_at)).total_seconds() / 60.0
            if elapsed < 15.0:
                continue
            mark = await self._estimate_position_mark(p)
            updated = False
            if elapsed >= 15.0 and p.post_exit_15m_price is None:
                p.post_exit_15m_price = mark
                updated = True
            if elapsed >= 30.0 and p.post_exit_30m_price is None:
                p.post_exit_30m_price = mark
                updated = True
                self.client.unsubscribe_position_legs(p)
            if updated:
                self.journal.upsert_position(p)

    async def run_once(self, now_et: datetime | None = None) -> dict:
        """Execute one full daemon tick: startup reconcile, exits/scale-out, watchlist, setup scan."""
        ref = _to_et(now_et or datetime.now(ET_TZ))
        date_key = ref.strftime("%Y-%m-%d")
        summary: dict = {"ts_et": ref.isoformat(), "exits": [], "entries": [], "flattened": False}

        if not self._reconciled_startup:
            self.executor.reconcile_startup_positions()
            self._reconciled_startup = True

        # 1. Mandatory 15:50 ET flatten check
        if ref.time() >= self.cfg.session.time_of("eod_flatten_time") and date_key not in self._flattened_today:
            closed = await self.executor.flatten_all_positions(
                f"EOD {self.cfg.session.eod_flatten_time} ET mandatory flatten"
            )
            self._flattened_today.add(date_key)
            summary["flattened"] = True
            summary["exits"].extend(p.position_id for p in closed)

        # 2. EOD audit at 15:55 ET
        if ref.time() >= self.cfg.session.time_of("eod_audit_time") and date_key not in self._audited_today:
            self.journal.generate_daily_audit(date_key)
            self._audited_today.add(date_key)

        # 3. Monitor active open positions continuously (MAE/MFE, scale-out 50%, exits)
        for pos in self.journal.get_positions(statuses=("OPEN", "WORKING", "PARTIAL")):
            mark = await self._estimate_position_mark(pos)
            pnl_pct = update_excursion_metrics(pos, mark)

            # Optional automatic 50% runner scale-out at +35% when qty >= 2
            if (
                pos.status == "OPEN"
                and pos.auto_manage_exits
                and self.cfg.exits.enable_partial_scale_out
                and not pos.scaled_out
                and pos.quantity >= 2
                and pnl_pct >= self.cfg.exits.long_trail_activation_pct
            ):
                await self.executor.scale_out_half(pos, mark, reason="Auto 50% Runner Scale-Out (+35%)")
                continue

            exit_reason = evaluate_position_exit(pos, mark, ref, self.cfg)
            self.journal.upsert_position(pos)
            if exit_reason and pos.status == "OPEN":
                closed_pos = await self.executor.close_position(pos, mark, exit_reason)
                summary["exits"].append(closed_pos.position_id)

        # 3b. Sample 15m / 30m post-exit prices on recently closed trades
        await self._sample_post_exit_prices(ref)

        # 4. Refresh dynamic watchlist pre-market / every 15 mins
        if (
            self._last_watchlist_refresh is None
            or (ref - self._last_watchlist_refresh).total_seconds() >= self.cfg.session.watchlist_refresh_sec
        ) and ref.time() >= self.cfg.session.time_of("premarket_scan_time"):
            candidates = await self.scanner.build_watchlist(self.client, now_et=ref)
            self.watchlist_symbols = [c.symbol for c in candidates]
            self.journal.record_watchlist_snapshot(candidates, ts_et=ref)
            self._last_watchlist_refresh = ref

        # 5. Scan setups during entry window (09:35 - 15:30 ET) unless scanner paused
        entry_start = self.cfg.session.time_of("entry_start_time")
        entry_cutoff = self.cfg.session.time_of("entry_cutoff_time")
        scanner_paused = self.journal.is_scanner_paused(date_key)
        if (
            not scanner_paused
            and entry_start <= ref.time() <= entry_cutoff
            and (
                self._last_scan_run is None
                or (ref - self._last_scan_run).total_seconds() >= self.cfg.session.scan_interval_sec
            )
        ):
            self._last_scan_run = ref
            acct = await self.client.get_account_metrics_usd()
            daily_stats = self.journal.get_daily_stats(date_key)
            open_pos = self.journal.get_positions(statuses=("OPEN", "WORKING", "PARTIAL", "STAGED"))

            if (
                acct.net_liq_usd > 0
                and daily_stats.total_daily_pnl_usd
                <= -(acct.net_liq_usd * self.cfg.risk.max_daily_loss_pct)
                and not daily_stats.halted
            ):
                self.journal.set_daily_halt(date_key, "Max daily loss limit reached")
                daily_stats = self.journal.get_daily_stats(date_key)
                await self.alerts.emit(
                    "CIRCUIT_BREAKER",
                    "Daily Loss Circuit Breaker Tripped",
                    f"Daily PnL ${daily_stats.total_daily_pnl_usd:,.2f} breached 2.5% limit. New entries halted.",
                    severity="error",
                )

            macro_events = await self.catalyst_svc.finnhub.fetch_macro_timestamps()
            blackout = MacroBlackoutChecker.from_config(self.cfg, macro_events).active_blackout(ref)
            catalysts = await self.catalyst_svc.collect_catalysts(self.watchlist_symbols, now_et=ref)

            from .strategy_engine import select_valid_expirations

            for sym in self.watchlist_symbols:
                try:
                    bars = await self.client.fetch_intraday_bars(sym, bar_size="5 mins", duration="2 D")
                    if len(bars) < 10:
                        continue
                    spot = bars[-1].close
                    cand_exps = self.scanner._candidate_expiry_dates(
                        ref, sym in {s.upper() for s in self.cfg.dte.index_symbols}
                    )
                    valid_exps = select_valid_expirations(sym, cand_exps, ref, self.cfg)
                    if not valid_exps:
                        continue
                    quotes = await self.client.fetch_option_chain_quotes(
                        sym,
                        underlying_price=spot,
                        valid_expirations=[e for e, _ in valid_exps],
                        rights=("C", "P"),
                        strike_band_pct=0.08,
                        allow_delayed_fallback=self.cfg.mode.allow_delayed_paper_testing,
                    )
                    if not quotes:
                        continue
                    avg_iv = sum(q.implied_vol for q in quotes if q.implied_vol > 0) / max(
                        1, sum(1 for q in quotes if q.implied_vol > 0)
                    )
                    iv_rank, iv_pct, iv_hv = await self.client.fetch_iv_metrics(sym, current_chain_iv=avg_iv)
                    plan = self.strategy.build_plan(
                        sym,
                        bars,
                        quotes,
                        iv_rank=iv_rank,
                        catalyst=catalysts[sym],
                        now_et=ref,
                    )
                    if not plan:
                        continue
                    decision = self.risk_gate.evaluate(
                        plan,
                        acct,
                        daily_stats,
                        open_pos,
                        now_et=ref,
                        macro_blackout=blackout,
                    )
                    self.journal.record_decision(
                        DecisionLogEntry(
                            decision_id=f"DEC-{sym}-{uuid.uuid4().hex[:8]}",
                            ts_et=ref,
                            symbol=sym,
                            origin="AUTO",
                            setup_type=plan.setup_type.value,
                            strategy_type=plan.strategy_type.value,
                            direction=plan.direction.value,
                            approved=decision.approved,
                            quantity=decision.quantity,
                            allowed_risk_usd=decision.allowed_risk_usd,
                            total_max_risk_usd=decision.total_max_risk_usd,
                            reasons=decision.reasons,
                            rationale=plan.rationale,
                            catalyst_score=catalysts[sym].score,
                            catalyst_headline=catalysts[sym].top_headline,
                            iv_rank=iv_rank,
                            dte=plan.dte,
                            expiry=plan.expiry,
                            entry_limit_price=plan.entry_limit_price,
                        )
                    )
                    if decision.approved:
                        snap = compute_indicator_snapshot(sym, bars)
                        pos = await self.executor.execute_plan(
                            plan,
                            decision,
                            origin="AUTO",
                            catalyst=catalysts[sym],
                            indicators=snap,
                            bars=bars,
                            iv_percentile=iv_pct,
                            iv_hv_ratio=iv_hv,
                        )
                        open_pos.append(pos)
                        summary["entries"].append(pos.position_id)
                except Exception as exc:
                    logger.warning("Daemon scan failed for %s: %s", sym, exc)

        return summary

    async def run_session(self) -> None:
        """Run continuously until 16:00 ET session end."""
        logger.info("Starting TradingDaemon in mode=%s", self.cfg.mode.execution_mode.value)
        while True:
            now_et = datetime.now(ET_TZ)
            if now_et.time() >= self.cfg.session.time_of("session_end_time"):
                logger.info("Market session ended (16:00 ET). Stopping daemon.")
                break
            if not self.client.is_connected:
                self.client._stream_tickers.clear()
                try:
                    port = await self.client.connect(readonly=False)
                    logger.info("Reconnected to IBKR on port %s", port)
                except Exception as exc:
                    logger.warning("IBKR disconnected (%s); retrying in 5s...", exc)
                    await asyncio.sleep(5.0)
                    continue
            try:
                await self.run_once(now_et=now_et)
            except Exception as exc:
                logger.warning("Daemon tick error (%s); will retry next cycle", exc)
            await asyncio.sleep(self.cfg.session.monitor_interval_sec)
