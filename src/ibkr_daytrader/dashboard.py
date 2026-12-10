"""Local aiohttp cockpit server (127.0.0.1:8765, SSE, CSRF, Unified RiskGate Manual Ticket)."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from aiohttp import web

from .alerts import AlertDispatcher
from .config import TradingConfig
from .dashboard_ui import (
    render_cockpit_html,
    render_standalone_artifact_html,
    serialize_position_for_ui,
)
from .demo_seed import DemoBrokerAdapter, seed_demo_journal
from .executor import OrderExecutor
from .ibkr_client import IBKRClient
from .journal import TradeJournal
from .models import (
    AccountMetricsUSD,
    DecisionLogEntry,
    DirectionBias,
    ExecutionMode,
    OptionLegSpec,
    SetupType,
    StrategyOrderPlan,
    StrategyType,
)
from .pricing import bs_price_and_greeks, compute_payoff_curve, compute_portfolio_greeks
from .replay import ReplayParams, SessionReplayEngine
from .risk_gate import RiskGate
from .strategy_engine import calc_dte, select_valid_expirations

ET_TZ = ZoneInfo("America/New_York")


def _build_manual_plan(
    cfg: TradingConfig, body: dict[str, Any], spot: float
) -> StrategyOrderPlan:
    now_et = datetime.now(ET_TZ)
    sym = str(body.get("symbol", "SPY")).upper()
    strat = StrategyType(str(body.get("strategy_type", "LONG_CALL")))
    expiry = str(body.get("expiry", ""))
    raw_legs = body.get("legs", [])
    if not raw_legs or not expiry:
        raise ValueError("Manual order requires expiry and at least one option leg")

    legs = [
        OptionLegSpec(
            con_id=int(l["con_id"]),
            symbol=sym,
            expiry=expiry,
            strike=float(l["strike"]),
            right=str(l["right"]).upper(),
            action=str(l["action"]).upper(),
            ratio=int(l.get("ratio", 1)),
            bid=float(l.get("bid", 0.0)),
            ask=float(l.get("ask", 0.0)),
            mid=float(l.get("mid", 0.0)),
            delta=float(l.get("delta", 0.0)),
            implied_vol=float(l.get("implied_vol", 0.25)),
            open_interest=int(l.get("open_interest", 0)),
        )
        for l in raw_legs
    ]

    dte = calc_dte(expiry, now_et)
    is_credit = strat.is_credit
    net_mid = 0.0
    for l in legs:
        if len(legs) == 1:
            net_mid = l.mid
        elif is_credit:
            net_mid += l.mid if l.action == "SELL" else -l.mid
        else:
            net_mid += l.mid if l.action == "BUY" else -l.mid

    net_mid = round(net_mid, 2)
    if net_mid <= 0:
        raise ValueError("Selected option legs produce invalid non-positive net mid price")

    if strat.is_single_leg:
        max_loss_usd = round(net_mid * 100.0, 2)
        max_profit_usd = round(net_mid * 200.0, 2)
        entry_limit = net_mid
        default_stop = round(max(0.01, net_mid * (1.0 - cfg.exits.long_stop_loss_pct)), 2)
        default_tp = round(net_mid * (1.0 + cfg.exits.long_trail_activation_pct * 1.5), 2)
        direction = DirectionBias.BULLISH if strat == StrategyType.LONG_CALL else DirectionBias.BEARISH
    elif strat.is_debit_spread:
        width = abs(legs[0].strike - legs[1].strike)
        if width <= net_mid:
            raise ValueError("Spread width must exceed net debit paid")
        max_loss_usd = round(net_mid * 100.0, 2)
        max_profit_usd = round((width - net_mid) * 100.0, 2)
        entry_limit = net_mid
        default_stop = round(max(0.01, net_mid * (1.0 - cfg.exits.debit_spread_stop_loss_pct)), 2)
        default_tp = round(net_mid + (width - net_mid) * cfg.exits.debit_spread_take_profit_max_pct, 2)
        direction = DirectionBias.BULLISH if strat == StrategyType.BULL_CALL_DEBIT_SPREAD else DirectionBias.BEARISH
    else:
        # Credit spread or Iron Condor
        if strat == StrategyType.IRON_CONDOR and len(legs) >= 4:
            w_put = abs(legs[0].strike - legs[1].strike)
            w_call = abs(legs[2].strike - legs[3].strike)
            width = max(w_put, w_call)
            direction = DirectionBias.NEUTRAL
        else:
            width = abs(legs[0].strike - legs[1].strike)
            direction = DirectionBias.BULLISH if strat == StrategyType.BULL_PUT_CREDIT_SPREAD else DirectionBias.BEARISH
        if width <= net_mid:
            raise ValueError("Credit spread wing width must exceed credit collected")
        max_loss_usd = round((width - net_mid) * 100.0, 2)
        max_profit_usd = round(net_mid * 100.0, 2)
        entry_limit = -net_mid
        default_stop = round(net_mid * cfg.exits.credit_stop_loss_credit_mult, 2)
        default_tp = round(max(0.01, net_mid * (1.0 - cfg.exits.credit_take_profit_pct)), 2)

    stop_override = body.get("stop_override")
    target_override = body.get("target_override")
    total_spread_w = sum(max(0.0, l.ask - l.bid) for l in legs if l.bid > 0 and l.ask >= l.bid)
    spread_pct = round((total_spread_w / max(abs(net_mid), 0.10)) * 100.0, 2)
    avg_iv = sum(l.implied_vol for l in legs if l.implied_vol > 0) / max(1, len(legs))

    return StrategyOrderPlan(
        symbol=sym,
        setup_type=SetupType.NEWS_ORB_BREAKOUT,
        strategy_type=strat,
        direction=direction,
        expiry=expiry,
        dte=dte,
        legs=legs,
        entry_limit_price=entry_limit,
        is_credit=is_credit,
        max_loss_per_contract_usd=max_loss_usd,
        max_profit_per_contract_usd=max_profit_usd,
        stop_loss_price=float(stop_override) if stop_override else default_stop,
        take_profit_price=float(target_override) if target_override else default_tp,
        iv_rank=round(min(100.0, avg_iv * 150.0), 1),
        underlying_price=spot,
        rationale=str(body.get("thesis_note") or f"Manual cockpit {strat.value}"),
        created_at=now_et,
        combo_spread_pct=spread_pct,
    )


def _load_or_create_csrf_token(path: Path) -> str:
    if path.exists():
        tok = path.read_text(encoding="utf-8").strip()
        if len(tok) >= 32:
            return tok
    path.parent.mkdir(parents=True, exist_ok=True)
    tok = secrets.token_hex(24)
    path.write_text(tok, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return tok


class DashboardServer:
    """Localhost aiohttp server with CSRF protection, SSE stream, and manual order routes."""

    def __init__(
        self,
        cfg: TradingConfig,
        journal: TradeJournal,
        client: IBKRClient | None = None,
        alerts: AlertDispatcher | None = None,
        demo_mode: bool = False,
    ) -> None:
        self.cfg = cfg
        self.journal = journal
        self.client = client
        self.alerts = alerts or AlertDispatcher(cfg)
        self.demo_mode = demo_mode
        self.csrf_token = _load_or_create_csrf_token(journal.db_path.parent / ".options_csrf_token")
        self.risk_gate = RiskGate(cfg)
        self.demo_adapter: DemoBrokerAdapter | None = None
        if demo_mode:
            seed_demo_journal(journal)
            self.demo_adapter = DemoBrokerAdapter(cfg, journal)
        self.executor = (
            OrderExecutor(cfg, client, journal, alerts=self.alerts) if client is not None else None
        )
        self._app = self._build_app()

    @property
    def app(self) -> web.Application:
        return self._app

    @web.middleware
    async def _security_middleware(self, request: web.Request, handler):
        if request.method in ("POST", "PUT", "DELETE"):
            origin = request.headers.get("Origin", "")
            if origin and not (
                origin.startswith("http://127.0.0.1") or origin.startswith("http://localhost")
            ):
                return web.json_response({"error": "Forbidden cross-origin request"}, status=403)
            token = request.headers.get("X-CSRF-Token", "")
            if not token or not secrets.compare_digest(token, self.csrf_token):
                return web.json_response({"error": "Invalid or missing X-CSRF-Token"}, status=403)
        return await handler(request)

    def _build_app(self) -> web.Application:
        app = web.Application(middlewares=[self._security_middleware])
        app.router.add_get("/", self.handle_index)
        app.router.add_get("/api/overview", self.handle_overview)
        app.router.add_get("/api/stream", self.handle_stream)
        app.router.add_get("/api/analytics", self.handle_analytics)
        app.router.add_get("/api/chain", self.handle_chain)
        app.router.add_post("/api/payoff-preview", self.handle_payoff_preview)
        app.router.add_post("/api/orders/manual", self.handle_manual_order)
        app.router.add_post("/api/positions/{position_id}/action", self.handle_position_action)
        app.router.add_post("/api/session/pause-scanner", self.handle_pause_scanner)
        app.router.add_post("/api/session/flatten-all", self.handle_flatten_all)
        app.router.add_post("/api/replay/run", self.handle_replay)
        return app

    async def _get_account_usd(self) -> AccountMetricsUSD:
        if self.demo_adapter is not None:
            return self.demo_adapter.get_account_metrics_usd()
        if self.client is not None and self.client.is_connected:
            try:
                return await self.client.get_account_metrics_usd()
            except Exception:
                pass
        return AccountMetricsUSD(
            account_id="OFFLINE",
            base_currency="USD",
            fx_cad_to_usd=self.cfg.ibkr.fallback_cad_to_usd,
            net_liq_usd=0.0,
            available_funds_usd=0.0,
            buying_power_usd=0.0,
        )

    async def _build_overview_payload(self) -> dict[str, Any]:
        today = datetime.now(ET_TZ).strftime("%Y-%m-%d")
        acct = await self._get_account_usd()
        stats = self.journal.get_daily_stats(today)
        positions = self.journal.get_all_positions()
        active = [p for p in positions if p.status in ("OPEN", "WORKING", "PARTIAL")]
        greeks = compute_portfolio_greeks(active)

        connected = True if self.demo_adapter is not None else bool(self.client and self.client.is_connected)
        port = self.demo_adapter.connected_port if self.demo_adapter else (self.client.connected_port if self.client else None)

        return {
            "ts_et": datetime.now(ET_TZ).isoformat(),
            "demo_mode": self.demo_mode,
            "connected": connected,
            "port": port,
            "scanner_paused": self.journal.is_scanner_paused(today),
            "account": {
                "account_id": acct.account_id,
                "base_currency": acct.base_currency,
                "net_liq_usd": acct.net_liq_usd,
                "available_funds_usd": acct.available_funds_usd,
            },
            "daily_stats": {
                "trade_date": stats.trade_date,
                "realized_pnl_usd": stats.realized_pnl_usd,
                "unrealized_pnl_usd": stats.unrealized_pnl_usd,
                "consecutive_losses": stats.consecutive_losses,
                "trades_today": stats.trades_today,
                "wins_today": stats.wins_today,
                "losses_today": stats.losses_today,
                "halted": stats.halted,
                "halt_reason": stats.halt_reason,
            },
            "portfolio_greeks": {
                "net_delta": greeks.net_delta,
                "spy_beta_weighted_delta_usd": greeks.spy_beta_weighted_delta_usd,
                "net_gamma": greeks.net_gamma,
                "net_theta_per_day_usd": greeks.net_theta_per_day_usd,
                "net_theta_per_hour_usd": greeks.net_theta_per_hour_usd,
                "net_vega_usd": greeks.net_vega_usd,
            },
            "positions": [serialize_position_for_ui(p) for p in positions],
            "watchlist": self.journal.get_latest_watchlist(),
            "decisions": self.journal.get_recent_decisions(limit=80),
            "alerts": self.alerts.recent_alerts(),
        }

    async def handle_index(self, request: web.Request) -> web.Response:
        html = render_cockpit_html(
            csrf_token=self.csrf_token, demo_mode=self.demo_mode, cfg=self.cfg
        )
        return web.Response(text=html, content_type="text/html")

    async def handle_overview(self, request: web.Request) -> web.Response:
        return web.json_response(await self._build_overview_payload())

    async def handle_stream(self, request: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(
            status=200,
            reason="OK",
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
            },
        )
        await resp.prepare(request)
        try:
            while True:
                payload = json.dumps(await self._build_overview_payload())
                await resp.write(f"data: {payload}\n\n".encode("utf-8"))
                await asyncio.sleep(self.cfg.dashboard.sse_interval_sec)
        except (asyncio.CancelledError, ConnectionResetError):
            pass
        return resp

    async def handle_analytics(self, request: web.Request) -> web.Response:
        days_raw = int(request.query.get("days", "30") or "30")
        days = None if days_raw <= 0 else days_raw
        origin = request.query.get("origin", "ALL").upper()
        return web.json_response(self.journal.compute_analytics_summary(days=days, origin=origin))

    async def handle_chain(self, request: web.Request) -> web.Response:
        sym = request.query.get("symbol", "SPY").upper()
        if self.demo_adapter is not None:
            return web.json_response(self.demo_adapter.get_chain_snapshot(sym))
        if self.client is None or not self.client.is_connected:
            return web.json_response({"error": "IBKR is not connected"}, status=503)

        now_et = datetime.now(ET_TZ)
        requested_exp = request.query.get("expiry", "").strip()
        bars = await self.client.fetch_intraday_bars(sym, bar_size="5 mins", duration="1 D")
        if not bars:
            return web.json_response({"error": f"No price bars for {sym}"}, status=404)
        spot = bars[-1].close
        is_idx = sym in {s.upper() for s in self.cfg.dte.index_symbols}
        listed_exps = await self.client.fetch_listed_expirations(sym)
        if not listed_exps:
            from datetime import timedelta

            listed_exps = [
                (now_et.date() + timedelta(days=d)).strftime("%Y%m%d")
                for d in range(
                    0 if is_idx else self.cfg.dte.stock_min_dte,
                    (self.cfg.dte.index_max_dte if is_idx else self.cfg.dte.stock_max_dte) + 1,
                )
            ]
        valid = select_valid_expirations(sym, listed_exps, now_et, self.cfg)
        if not valid:
            return web.json_response({"error": f"No Guarded DTE expirations for {sym}"}, status=404)
        valid_exp_list = [e for e, _ in valid]
        if requested_exp and requested_exp in valid_exp_list:
            query_exps = [requested_exp] + [e for e in valid_exp_list if e != requested_exp]
        else:
            query_exps = valid_exp_list
        quotes = await self.client.fetch_option_chain_quotes(
            sym,
            underlying_price=spot,
            valid_expirations=query_exps,
            allow_delayed_fallback=True,
        )
        avg_iv = sum(q.implied_vol for q in quotes if q.implied_vol > 0) / max(
            1, sum(1 for q in quotes if q.implied_vol > 0)
        )
        bs_iv = avg_iv if avg_iv > 0 else 0.22
        iv_rank, _, _ = await self.client.fetch_iv_metrics(sym, current_chain_iv=avg_iv)
        exp_used = quotes[0].expiry if quotes else query_exps[0]
        chain_rows: list[dict[str, Any]] = []
        for q in quotes:
            mid_val = q.mid
            delta_val = q.delta
            gamma_val = q.gamma
            theta_val = q.theta
            vega_val = q.vega
            iv_val = q.implied_vol
            if mid_val <= 0 and spot > 0:
                dte_days = max(calc_dte(q.expiry, now_et), 0)
                t_years = max(dte_days, 0.25) / 365.0
                bs = bs_price_and_greeks(spot, q.strike, t_years, bs_iv, q.right)
                mid_val = round(max(0.01, bs.price), 2)
                delta_val = round(bs.delta, 4)
                gamma_val = round(bs.gamma, 4)
                theta_val = round(bs.theta, 4)
                vega_val = round(bs.vega, 4)
                iv_val = round(bs_iv, 4)
            chain_rows.append(
                {
                    "con_id": q.con_id,
                    "symbol": q.symbol,
                    "expiry": q.expiry,
                    "strike": q.strike,
                    "right": q.right,
                    "bid": q.bid,
                    "ask": q.ask,
                    "mid": mid_val,
                    "delta": delta_val,
                    "gamma": gamma_val,
                    "theta": theta_val,
                    "vega": vega_val,
                    "implied_vol": iv_val,
                    "open_interest": q.open_interest,
                    "volume": q.volume,
                }
            )
        return web.json_response(
            {
                "symbol": sym,
                "spot": round(spot, 2),
                "iv": round(avg_iv or bs_iv, 4),
                "iv_rank": iv_rank,
                "selected_expiry": exp_used,
                "expirations": [{"expiry": e, "dte": d} for e, d in valid],
                "chains": {exp_used: chain_rows},
            }
        )

    def _validate_manual_body(self, body: dict[str, Any]) -> tuple[str, float, list[dict[str, Any]]]:
        """Validate manual leg payloads and resolve spot price safely without KeyError."""
        sym = str(body.get("symbol", "SPY")).upper()
        raw_legs = [
            leg
            for leg in (body.get("legs") or [])
            if isinstance(leg, dict) and leg.get("strike") is not None and leg.get("con_id")
        ]
        if not raw_legs:
            raise ValueError("Select valid option legs first")
        body["legs"] = raw_legs
        spot = float(body.get("spot", 0.0) or 0.0)
        if spot <= 0 and self.demo_adapter is not None:
            spot = self.demo_adapter.get_chain_snapshot(sym)["spot"]
        if spot <= 0:
            spot = float(raw_legs[0]["strike"])
        return sym, spot, raw_legs

    async def handle_payoff_preview(self, request: web.Request) -> web.Response:
        body = await request.json()
        try:
            sym, spot, _ = self._validate_manual_body(body)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)

        try:
            plan = _build_manual_plan(self.cfg, body, spot)
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)

        acct = await self._get_account_usd()
        today = datetime.now(ET_TZ).strftime("%Y-%m-%d")
        stats = self.journal.get_daily_stats(today)
        open_pos = self.journal.get_positions(statuses=("OPEN", "WORKING", "PARTIAL", "STAGED"))
        # Allow Sunday preview when demo_mode=True even if >13:00 on 0DTE test by keeping real RiskGate timing
        decision = self.risk_gate.evaluate(plan, acct, stats, open_pos)
        qty = max(1, decision.quantity)
        avg_iv = sum(l.implied_vol for l in plan.legs if l.implied_vol > 0) / max(1, len(plan.legs))
        payoff = compute_payoff_curve(
            plan.legs,
            plan.entry_limit_price,
            plan.is_credit,
            spot=spot,
            iv=avg_iv or 0.25,
            dte_days=plan.dte,
            quantity=qty,
        )
        return web.json_response(
            {
                "plan": {
                    "symbol": plan.symbol,
                    "strategy_type": plan.strategy_type.value,
                    "direction": plan.direction.value,
                    "expiry": plan.expiry,
                    "dte": plan.dte,
                    "entry_limit_price": plan.entry_limit_price,
                    "stop_loss_price": plan.stop_loss_price,
                    "take_profit_price": plan.take_profit_price,
                    "max_loss_per_contract_usd": plan.max_loss_per_contract_usd,
                    "max_profit_per_contract_usd": plan.max_profit_per_contract_usd,
                    "legs": [
                        {
                            "action": l.action,
                            "strike": l.strike,
                            "right": l.right,
                            "mid": l.mid,
                            "delta": l.delta,
                        }
                        for l in plan.legs
                    ],
                },
                "decision": {
                    "approved": decision.approved,
                    "quantity": decision.quantity,
                    "allowed_risk_usd": decision.allowed_risk_usd,
                    "total_max_risk_usd": decision.total_max_risk_usd,
                    "reasons": decision.reasons,
                },
                "payoff": {
                    "prices": payoff.prices,
                    "expiration_pnl_usd": payoff.expiration_pnl_usd,
                    "intraday_t2h_pnl_usd": payoff.intraday_t2h_pnl_usd,
                    "breakevens": payoff.breakevens,
                    "prob_of_profit_pct": payoff.prob_of_profit_pct,
                    "expected_move_1sigma": payoff.expected_move_1sigma,
                    "net_theta_per_hour_usd": payoff.net_theta_per_hour_usd,
                    "net_delta": payoff.net_delta,
                },
            }
        )

    async def handle_manual_order(self, request: web.Request) -> web.Response:
        body = await request.json()
        is_live = self.cfg.mode.execution_mode != ExecutionMode.PAPER_AUTO and not self.demo_mode
        if is_live and not body.get("live_confirmed"):
            return web.json_response({"error": "2-step live confirmation required"}, status=400)

        try:
            sym, spot, _ = self._validate_manual_body(body)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)

        try:
            plan = _build_manual_plan(self.cfg, body, spot)
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)

        acct = await self._get_account_usd()
        now_et = datetime.now(ET_TZ)
        stats = self.journal.get_daily_stats(now_et.strftime("%Y-%m-%d"))
        open_pos = self.journal.get_positions(statuses=("OPEN", "WORKING", "PARTIAL", "STAGED"))
        decision = self.risk_gate.evaluate(plan, acct, stats, open_pos, now_et=now_et)

        self.journal.record_decision(
            DecisionLogEntry(
                decision_id=f"DEC-MAN-{secrets.token_hex(4)}",
                ts_et=now_et,
                symbol=sym,
                origin="MANUAL",
                setup_type=plan.setup_type.value,
                strategy_type=plan.strategy_type.value,
                direction=plan.direction.value,
                approved=decision.approved,
                quantity=decision.quantity,
                allowed_risk_usd=decision.allowed_risk_usd,
                total_max_risk_usd=decision.total_max_risk_usd,
                reasons=decision.reasons,
                rationale=str(body.get("thesis_note") or plan.rationale),
                iv_rank=plan.iv_rank,
                dte=plan.dte,
                expiry=plan.expiry,
                entry_limit_price=plan.entry_limit_price,
            )
        )
        if not decision.approved:
            return web.json_response(
                {"error": "RiskGate blocked manual order: " + "; ".join(decision.reasons)},
                status=400,
            )

        thesis = str(body.get("thesis_note", "")).strip()
        auto_manage = bool(body.get("auto_manage_exits", True))
        if self.demo_adapter is not None:
            pos = self.demo_adapter.execute_simulated_manual(plan, decision, thesis, auto_manage)
            await self.alerts.emit(
                "FILLED",
                f"MANUAL {pos.symbol} {pos.strategy_type}",
                f"Simulated fill x{pos.quantity} @ ${pos.entry_price:.2f}",
                severity="success",
            )
        elif self.executor is not None and self.client is not None and self.client.is_connected:
            pos = await self.executor.execute_plan(
                plan,
                decision,
                origin="MANUAL",
                thesis_note=thesis,
                auto_manage_exits=auto_manage,
                order_type=str(body.get("order_type", "LIMIT")),
            )
        else:
            return web.json_response({"error": "No active IBKR connection"}, status=503)

        return web.json_response({"ok": True, "position": serialize_position_for_ui(pos)})

    async def handle_position_action(self, request: web.Request) -> web.Response:
        pos_id = request.match_info["position_id"]
        body = await request.json()
        action = str(body.get("action", ""))
        pos = self.journal.get_position(pos_id)
        if not pos:
            return web.json_response({"error": f"Position {pos_id} not found"}, status=404)

        if action == "tag_review":
            updated = self.journal.update_review_tags(
                pos_id, body.get("tags", []), str(body.get("review_note", ""))
            )
            return web.json_response({"ok": True, "position": serialize_position_for_ui(updated)})

        if self.demo_adapter is not None:
            mark = pos.last_mark_price or abs(pos.entry_price)
            if action in ("close_market", "close_mid"):
                pnl_sh = (abs(pos.entry_price) - mark) if pos.is_credit else (mark - pos.entry_price)
                gross = round(pnl_sh * 100.0 * pos.quantity, 2)
                comm = round(pos.commission_usd + len(pos.legs) * pos.quantity * self.cfg.risk.estimated_commission_per_leg_usd, 2)
                pos.status = "CLOSED"
                pos.close_price = round(mark, 2)
                pos.gross_pnl_usd = gross
                pos.commission_usd = comm
                pos.realized_pnl_usd = round(gross - comm, 2)
                pos.unrealized_pnl_usd = 0.0
                pos.closed_at = datetime.now(ET_TZ)
                pos.close_reason = "Manual Close @ Mkt via Cockpit" if action == "close_market" else "Manual Close @ Mid via Cockpit"
                self.journal.upsert_position(pos)
            elif action == "scale_half" and pos.quantity >= 2:
                close_qty = pos.quantity // 2
                pos.quantity -= close_qty
                pos.scaled_out = True
                pos.stop_loss_price = round(abs(pos.entry_price), 2)
                self.journal.upsert_position(pos)
            elif action == "move_be":
                pos.stop_loss_price = round(abs(pos.entry_price), 2)
                self.journal.upsert_position(pos)
            elif action == "edit_stops":
                pos.stop_loss_price = float(body.get("stop_loss_price", pos.stop_loss_price))
                pos.take_profit_price = float(body.get("take_profit_price", pos.take_profit_price))
                self.journal.upsert_position(pos)
            elif action == "recenter_mid":
                pos.status = "OPEN"
                self.journal.upsert_position(pos)
            elif action == "approve_staged":
                pos.status = "OPEN"
                self.journal.upsert_position(pos)
            elif action == "cancel_staged":
                pos.status = "CLOSED"
                pos.realized_pnl_usd = 0.0
                pos.closed_at = datetime.now(ET_TZ)
                pos.close_reason = "Staged order rejected via Cockpit"
                self.journal.upsert_position(pos)
            else:
                return web.json_response({"error": f"Unsupported action {action}"}, status=400)
            return web.json_response({"ok": True, "position": serialize_position_for_ui(pos)})

        if self.executor is None or self.client is None or not self.client.is_connected:
            return web.json_response({"error": "No active IBKR connection"}, status=503)

        mark = pos.last_mark_price or abs(pos.entry_price)
        if action in ("close_market", "close_mid"):
            await self.executor.close_position(
                pos,
                mark,
                "Manual Close @ Mkt via Cockpit" if action == "close_market" else "Manual Close @ Mid via Cockpit",
                use_market=(action == "close_market"),
            )
        elif action == "scale_half":
            await self.executor.scale_out_half(pos, mark, reason="Manual 50% Scale-Out via Cockpit")
        elif action == "move_be":
            await self.executor.move_stop_to_breakeven(pos)
        elif action == "edit_stops":
            await self.executor.update_stop_and_target(
                pos,
                float(body.get("stop_loss_price", pos.stop_loss_price)),
                float(body.get("take_profit_price", pos.take_profit_price)),
            )
        elif action == "recenter_mid":
            await self.executor.recenter_working_order_to_mid(pos, mark)
        elif action == "approve_staged":
            await self.executor.approve_staged_orders(position_id=pos_id)
        elif action == "cancel_staged":
            await self.executor.cancel_staged_order(pos_id)
        else:
            return web.json_response({"error": f"Unsupported action {action}"}, status=400)

        updated = self.journal.get_position(pos_id)
        return web.json_response({"ok": True, "position": serialize_position_for_ui(updated)})

    async def handle_pause_scanner(self, request: web.Request) -> web.Response:
        today = datetime.now(ET_TZ).strftime("%Y-%m-%d")
        new_state = not self.journal.is_scanner_paused(today)
        self.journal.set_scanner_paused(new_state, trade_date=today)
        return web.json_response({"ok": True, "scanner_paused": new_state})

    async def handle_flatten_all(self, request: web.Request) -> web.Response:
        body = await request.json()
        reason = str(body.get("reason", "Cockpit Emergency Flatten"))
        if self.demo_adapter is not None:
            for p in self.journal.get_positions(statuses=("OPEN", "WORKING", "PARTIAL", "STAGED")):
                p.status = "CLOSED"
                p.realized_pnl_usd = 0.0 if p.status == "STAGED" else p.unrealized_pnl_usd
                p.closed_at = datetime.now(ET_TZ)
                p.close_reason = reason
                self.journal.upsert_position(p)
            await self.alerts.emit("EOD_FLATTEN", "Demo Flatten All", reason, severity="warning")
            return web.json_response({"ok": True})

        if self.executor is None or self.client is None or not self.client.is_connected:
            return web.json_response({"error": "No active IBKR connection"}, status=503)
        closed = await self.executor.flatten_all_positions(reason=reason)
        return web.json_response({"ok": True, "closed_count": len(closed)})

    async def handle_replay(self, request: web.Request) -> web.Response:
        body = await request.json()
        params = ReplayParams(
            symbol=str(body.get("symbol", "SPY")).upper(),
            days=int(body.get("days", 6)),
            long_stop_loss_pct=float(body["long_stop_loss_pct"]) if body.get("long_stop_loss_pct") else None,
            long_trail_activation_pct=float(body["long_trail_activation_pct"]) if body.get("long_trail_activation_pct") else None,
            long_stagnant_minutes=int(body["long_stagnant_minutes"]) if body.get("long_stagnant_minutes") else None,
        )
        res = SessionReplayEngine(self.cfg).run_replay(params)
        return web.json_response(res)


async def start_dashboard_background(
    server: DashboardServer, host: str, port: int
) -> web.AppRunner:
    runner = web.AppRunner(server.app)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    await site.start()
    return runner


def export_standalone_dashboard_html(
    journal: TradeJournal, cfg: TradingConfig, output_path: str | None = None, demo_mode: bool = True
) -> str:
    if demo_mode:
        seed_demo_journal(journal)
    html = render_standalone_artifact_html(journal, cfg, demo_mode=demo_mode)
    if output_path:
        from pathlib import Path

        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(html, encoding="utf-8")
    return html
