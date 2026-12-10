"""Unified order router across IBKR Futures (outsideRth), IBKR PAXOS, Local Crypto Sim, and Practice Tape."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime
from typing import Any

from .coach import grade_trade
from .config import WeekendConfig
from .crypto_feed import LocalCryptoPaperEngine
from .ibkr_weekend_client import IBKRWeekendClient
from .indicators import round_to_tick
from .journal import ET_TZ, WeekendJournal
from .market_hours import is_globex_open, to_et
from .models import (
    IBKR_FUTURES,
    IBKR_PAXOS,
    LOCAL_CRYPTO_SIM,
    PRACTICE_TAPE,
    Bar,
    IndicatorSnapshot,
    InstrumentSpec,
    OrderRequest,
    Quote,
    RiskDecision,
    WeekendPosition,
)
from .risk_gate import ACTIVE_STATUSES, WeekendRiskGate

logger = logging.getLogger(__name__)


def _serialize_bars(bars: list[Bar] | None, limit: int = 36) -> str:
    if not bars:
        return "[]"
    return json.dumps([b.to_dict() for b in bars[-limit:]])


class WeekendOrderExecutor:
    """Evaluates RiskGate, routes entries across 4 venues, runs Local OCO Guardian & Coach."""

    def __init__(
        self,
        cfg: WeekendConfig,
        journal: WeekendJournal,
        risk_gate: WeekendRiskGate,
        ibkr: IBKRWeekendClient | None = None,
    ) -> None:
        self.cfg = cfg
        self.journal = journal
        self.risk_gate = risk_gate
        self.ibkr = ibkr
        self.paper = LocalCryptoPaperEngine(cfg)

    def resolve_venue(
        self,
        spec: InstrumentSpec,
        side: str,
        leverage: float,
        now: datetime,
        force_tape: bool = False,
    ) -> str:
        ib_ok = bool(self.ibkr and self.ibkr.is_connected and spec.symbol in self.ibkr.contracts)
        if spec.is_future:
            if force_tape or not ib_ok:
                return PRACTICE_TAPE
            if not is_globex_open(now) and self.cfg.mode.enable_practice_tape_when_closed:
                return PRACTICE_TAPE
            return IBKR_FUTURES

        # Crypto: IBKR PAXOS 1x Spot Long vs Local Paper Matching Engine
        if (
            self.cfg.mode.crypto_execution_target == "ibkr_paxos_hybrid"
            and ib_ok
            and not getattr(self.ibkr, "paxos_restricted", False)
            and spec.paxos_supported
            and side.upper() == "LONG"
            and leverage <= 1.0
        ):
            return IBKR_PAXOS
        return LOCAL_CRYPTO_SIM

    def wallet_state(self, now: datetime) -> dict[str, Any]:
        ep = self.journal.current_epoch()
        baseline = self.journal.baseline(ep)
        realized = self.journal.realized_total(ep)
        open_pos = self.journal.open_positions()
        unrealized = round(sum(p.unrealized_pnl_usd for p in open_pos), 2)
        equity = round(baseline + realized + unrealized, 2)

        used_margin = 0.0
        for p in open_pos:
            spec = self.cfg.spec(p.symbol)
            if spec.is_future:
                used_margin += spec.initial_margin_usd * p.quantity
            else:
                lev = max(p.leverage, 1.0) if p.venue == LOCAL_CRYPTO_SIM else 1.0
                used_margin += abs(p.entry_price * p.quantity) / lev

        used_margin = round(used_margin, 2)
        free_equity = round(max(equity - used_margin, 0.0), 2)
        session_realized = self.journal.session_realized(now)
        session_pnl = round(session_realized + unrealized, 2)
        return {
            "epoch": ep,
            "baseline_usd": baseline,
            "realized_pnl_usd": round(realized, 2),
            "unrealized_pnl_usd": unrealized,
            "equity_usd": equity,
            "used_margin_usd": used_margin,
            "free_equity_usd": free_equity,
            "session_realized_usd": session_realized,
            "session_pnl_usd": session_pnl,
            "drawdown_limit_usd": self.risk_gate.drawdown_limit_usd(),
            "allowed_risk_usd": self.risk_gate.allowed_risk_usd(equity),
        }

    def compute_bracket_prices(
        self,
        spec: InstrumentSpec,
        side: str,
        entry: float,
        snap: IndicatorSnapshot | None,
        req: OrderRequest,
    ) -> tuple[float, float]:
        sign = 1 if side.upper() == "LONG" else -1
        atr = snap.atr14 if (snap and snap.atr14 > 0) else max(entry * 0.004, spec.min_tick * 8)

        if req.stop_mode == "PRICE" and req.stop_price and req.stop_price > 0:
            stop = req.stop_price
        elif req.stop_mode == "TICKS":
            dist = max(req.stop_value, 1.0) * spec.min_tick
            stop = entry - sign * dist
        elif req.stop_mode == "PCT":
            dist = max(req.stop_value, 0.05) / 100.0 * entry
            stop = entry - sign * dist
        else:  # ATR default
            dist = max(req.stop_value, 0.3) * atr
            stop = entry - sign * dist

        stop = round_to_tick(stop, spec.min_tick)
        risk_dist = max(abs(entry - stop), spec.min_tick * 2)

        if req.target_price and req.target_price > 0 and req.stop_mode == "PRICE":
            target = req.target_price
        elif req.target_price and req.target_price > 0 and sign * (req.target_price - entry) > 0:
            target = req.target_price
        else:
            target = entry + sign * risk_dist * max(req.target_r, 0.5)
        target = round_to_tick(target, spec.min_tick)
        return stop, target

    def _entry_reference(self, spec: InstrumentSpec, quote: Quote | None, req: OrderRequest) -> float:
        if req.order_type == "LIMIT" and req.limit_price and req.limit_price > 0:
            return round_to_tick(req.limit_price, spec.min_tick)
        if quote is None:
            return 0.0
        if req.side.upper() == "LONG":
            px = quote.ask if quote.ask > 0 else quote.last
        else:
            px = quote.bid if quote.bid > 0 else quote.last
        return px if px > 0 else quote.mid

    def preview_order(
        self,
        req: OrderRequest,
        quote: Quote | None,
        snap: IndicatorSnapshot | None,
        now: datetime,
        force_tape: bool = False,
    ) -> RiskDecision:
        spec = self.cfg.spec(req.symbol)
        side = req.side.upper()
        venue = self.resolve_venue(spec, side, req.leverage, now, force_tape=force_tape)
        entry = self._entry_reference(spec, quote, req)
        stop, target = self.compute_bracket_prices(spec, side, entry, snap, req) if entry > 0 else (0.0, 0.0)
        ws = self.wallet_state(now)
        open_pos = self.journal.open_positions()
        return self.risk_gate.evaluate(
            spec=spec,
            venue=venue,
            side=side,
            origin=req.origin,
            entry=entry,
            stop=stop,
            target=target,
            requested_qty=req.quantity,
            equity=ws["equity_usd"],
            free_equity=ws["free_equity_usd"],
            session_pnl_usd=ws["session_pnl_usd"],
            open_positions=open_pos,
            now=now,
            leverage=req.leverage if venue == LOCAL_CRYPTO_SIM else 1.0,
            maker=req.maker,
        )

    async def submit_order(
        self,
        req: OrderRequest,
        quote: Quote | None,
        snap: IndicatorSnapshot | None,
        bars: list[Bar] | None,
        now: datetime,
        force_tape: bool = False,
    ) -> tuple[RiskDecision, WeekendPosition | None]:
        spec = self.cfg.spec(req.symbol)
        side = req.side.upper()
        venue = self.resolve_venue(spec, side, req.leverage, now, force_tape=force_tape)
        entry = self._entry_reference(spec, quote, req)
        stop, target = self.compute_bracket_prices(spec, side, entry, snap, req) if entry > 0 else (0.0, 0.0)
        ws = self.wallet_state(now)
        open_pos = self.journal.open_positions()

        decision = self.risk_gate.evaluate(
            spec=spec,
            venue=venue,
            side=side,
            origin=req.origin,
            entry=entry,
            stop=stop,
            target=target,
            requested_qty=req.quantity,
            equity=ws["equity_usd"],
            free_equity=ws["free_equity_usd"],
            session_pnl_usd=ws["session_pnl_usd"],
            open_positions=open_pos,
            now=now,
            leverage=req.leverage if venue == LOCAL_CRYPTO_SIM else 1.0,
            maker=req.maker,
        )

        self.journal.record_decision(
            symbol=spec.symbol,
            origin=req.origin,
            setup=req.setup,
            direction=side,
            action="SUBMIT_ORDER",
            approved=decision.approved,
            reasons=decision.reasons or decision.warnings,
            data={
                "venue": venue,
                "entry": entry,
                "stop": stop,
                "target": target,
                "qty": decision.quantity,
                "rationale": req.rationale or req.thesis_note,
            },
        )
        if not decision.approved or decision.preview is None:
            return decision, None

        qty = decision.quantity
        fill_price = entry
        entry_fee = decision.preview.round_trip_fee_usd / 2.0
        status = "OPEN"
        parent_id = stop_id = target_id = con_id = 0
        local_sym = spec.symbol

        if venue == IBKR_FUTURES and self.ibkr and self.ibkr.is_connected:
            try:
                res = await self.ibkr.place_future_bracket(
                    spec.symbol,
                    side,
                    int(qty),
                    stop,
                    target,
                    order_type=req.order_type,
                    limit_price=entry if req.order_type == "LIMIT" else None,
                )
            except Exception as exc:  # noqa: BLE001
                decision.approved = False
                decision.reasons.append(f"IBKR futures submit failed: {exc}")
                return decision, None
            parent_id = int(res.get("parent_order_id", 0))
            stop_id = int(res.get("stop_order_id", 0))
            target_id = int(res.get("target_order_id", 0))
            con_id = int(res.get("con_id", 0))
            local_sym = str(res.get("local_symbol", spec.symbol))
            if res.get("avg_fill_price", 0.0) > 0:
                fill_price = float(res["avg_fill_price"])
            elif res.get("status") not in ("Filled",):
                status = "WORKING"
            entry_fee = round(spec.fee_per_side_usd * qty, 4)

        elif venue == IBKR_PAXOS and self.ibkr and self.ibkr.is_connected:
            # Market BUY on PAXOS requires cashQty; use tight marketable IOC Limit for exact coin qty
            lim = (
                entry
                if req.order_type == "LIMIT" and req.limit_price
                else round_to_tick(entry * 1.003, spec.min_tick)
            )
            try:
                ib_st, filled, avg = await self.ibkr.place_paxos_ioc(spec.symbol, "BUY", qty, lim)
            except Exception as exc:  # noqa: BLE001
                decision.approved = False
                decision.reasons.append(f"IBKR PAXOS IOC failed: {exc}")
                return decision, None
            if ib_st == "RegulatoryRestricted":
                venue = LOCAL_CRYPTO_SIM
                decision = self.risk_gate.evaluate(
                    spec=spec,
                    venue=venue,
                    side=side,
                    origin=req.origin,
                    entry=entry,
                    stop=stop,
                    target=target,
                    requested_qty=req.quantity,
                    equity=ws["equity_usd"],
                    free_equity=ws["free_equity_usd"],
                    session_pnl_usd=ws["session_pnl_usd"],
                    open_positions=open_pos,
                    now=now,
                    leverage=req.leverage,
                    maker=req.maker,
                )
                self.journal.record_decision(
                    symbol=spec.symbol,
                    origin=req.origin,
                    setup=req.setup,
                    direction=side,
                    action="PAXOS_FALLBACK",
                    approved=decision.approved,
                    reasons=decision.reasons or ["IBKR Canada PAXOS restricted (Error 201) -> auto-routed to Local Paper Sim"],
                    data={"venue": venue, "qty": decision.quantity},
                )
                if not decision.approved or decision.preview is None:
                    return decision, None
                qty = decision.quantity
            elif filled <= 0:
                decision.approved = False
                decision.reasons.append(f"IBKR PAXOS IOC did not fill (status={ib_st})")
                return decision, None
            else:
                qty = filled
                fill_price = avg if avg > 0 else entry
                local_sym = f"{spec.symbol}.USD"
                con_id = getattr(self.ibkr.contracts.get(spec.symbol), "conId", 0)
                entry_fee = round(self.paper.paxos_fee(fill_price * qty), 4)

        if venue == LOCAL_CRYPTO_SIM:
            if quote is not None:
                fill_price = self.paper.entry_fill(side, quote, maker=req.maker, limit_price=entry if req.order_type == "LIMIT" else None)
            entry_fee = round(self.paper.fee(fill_price * qty, maker=req.maker), 4)

        elif venue == PRACTICE_TAPE and quote is not None:
            sign = 1 if side == "LONG" else -1
            if req.order_type == "MARKET":
                fill_price = round_to_tick(entry + sign * spec.min_tick, spec.min_tick)
            entry_fee = round(spec.fee_per_side_usd * qty, 4)

        risk_usd = round(abs(fill_price - stop) * qty * spec.multiplier, 2)
        ctx = {
            "mtf_bias": snap.mtf_bias if snap else "NEUTRAL",
            "atr": snap.atr14 if snap else 0.0,
            "vwap": snap.vwap if snap else 0.0,
            "rsi14": snap.rsi14 if snap else 50.0,
            "adx14": snap.adx14 if snap else 0.0,
            "rvol": snap.rvol if snap else 1.0,
            "fee_drag_pct": decision.preview.fee_drag_pct_of_1r,
        }
        pos = WeekendPosition(
            position_id=f"wk-{uuid.uuid4().hex[:8]}",
            symbol=spec.symbol,
            asset_class=spec.asset_class,
            venue=venue,
            side=side,
            quantity=qty,
            entry_price=round(fill_price, 6),
            stop_price=stop,
            target_price=target,
            opened_at=to_et(now),
            origin=req.origin,
            setup=req.setup,
            status=status,
            leverage=req.leverage if venue == LOCAL_CRYPTO_SIM else 1.0,
            multiplier=spec.multiplier,
            initial_quantity=qty,
            initial_stop_price=stop,
            initial_risk_usd=max(risk_usd, 1.0),
            local_symbol=local_sym,
            con_id=con_id,
            parent_order_id=parent_id,
            stop_order_id=stop_id,
            target_order_id=target_id,
            fees_usd=round(entry_fee, 4),
            last_price=round(fill_price, 6),
            unrealized_pnl_usd=round(-entry_fee, 2) if status == "OPEN" else 0.0,
            rationale=req.rationale,
            thesis_note=req.thesis_note,
            anatomy_json=req.anatomy_json,
            entry_context_json=json.dumps(ctx),
            entry_bars_json=_serialize_bars(bars, 36),
            epoch=ws["epoch"],
        )
        self.journal.upsert_position(pos)
        self.journal.append_event("POSITION_OPENED", {"position_id": pos.position_id, "symbol": pos.symbol, "venue": venue, "side": side, "qty": qty, "entry": fill_price, "origin": req.origin})
        return decision, pos

    # ------------------------------------------------------------ marks & local OCO guardian

    async def mark_and_guard_positions(self, quotes: dict[str, Quote], now: datetime) -> list[WeekendPosition]:
        closed: list[WeekendPosition] = []
        for pos in self.journal.open_positions():
            spec = self.cfg.spec(pos.symbol)
            q = quotes.get(pos.symbol)

            # Sync IBKR Futures working parent + server-side child brackets
            if pos.venue == IBKR_FUTURES and self.ibkr and self.ibkr.is_connected:
                if pos.status == "WORKING" and pos.parent_order_id:
                    st, filled, avg = self.ibkr.order_status(pos.parent_order_id)
                    if st == "Filled" and filled > 0:
                        pos.status = "OPEN"
                        if avg > 0:
                            pos.entry_price = avg
                    elif st in ("Cancelled", "ApiCancelled", "Inactive"):
                        pos.status = "CLOSED"
                        pos.closed_at = to_et(now)
                        pos.close_reason = f"Working order {st}"
                        pos.realized_pnl_usd = 0.0
                        pos.gross_pnl_usd = 0.0
                        pos.realized_r = 0.0
                        self.journal.upsert_position(pos)
                        closed.append(pos)
                        continue
                if pos.status == "OPEN":
                    for oid, reason in ((pos.target_order_id, "Take Profit"), (pos.stop_order_id, "Stop Loss")):
                        if oid:
                            st, filled, avg = self.ibkr.order_status(oid)
                            if st == "Filled" and filled > 0:
                                px = avg if avg > 0 else (pos.target_price if reason == "Take Profit" else pos.stop_price)
                                closed.append(await self.close_position(pos, px, reason, now, submit_broker_exit=False))
                                break
                    if pos.status == "CLOSED":
                        continue

            if q is None or q.last <= 0:
                self.journal.upsert_position(pos)
                continue

            mark = q.bid if (pos.side == "LONG" and q.bid > 0) else (q.ask if (pos.side == "SHORT" and q.ask > 0) else q.last)
            if mark <= 0:
                mark = q.last
            outlier = pos.last_price > 0 and abs(mark - pos.last_price) / pos.last_price > 0.15
            if q.stale or outlier:
                self.journal.upsert_position(pos)
                continue

            pos.last_price = round(mark, 6)
            if pos.status == "OPEN":
                sign = pos.direction_sign
                gross = (mark - pos.entry_price) * sign * pos.quantity * spec.multiplier
                pos.unrealized_pnl_usd = round(gross - pos.fees_usd, 2)
                if pos.initial_risk_usd > 0:
                    r_now = gross / pos.initial_risk_usd
                    pos.mfe_r = round(max(pos.mfe_r, r_now), 3)
                    pos.mae_r = round(min(pos.mae_r, r_now), 3)
                    self._maybe_auto_trail_stop(pos, mark, spec)

                # Local OCO Guardian for IBKR_PAXOS, LOCAL_CRYPTO_SIM, and PRACTICE_TAPE
                if pos.venue in (IBKR_PAXOS, LOCAL_CRYPTO_SIM, PRACTICE_TAPE):
                    hit = None
                    if pos.venue == LOCAL_CRYPTO_SIM and self.paper.is_liquidated(pos.side, pos.entry_price, pos.leverage, mark):
                        hit = "Liquidation"
                    elif (sign == 1 and mark <= pos.stop_price) or (sign == -1 and mark >= pos.stop_price):
                        hit = "Stop Loss"
                    elif (sign == 1 and mark >= pos.target_price) or (sign == -1 and mark <= pos.target_price):
                        hit = "Take Profit"
                    if hit:
                        closed.append(await self.close_position(pos, mark, hit, now, quote=q))
                        continue

            self.journal.upsert_position(pos)
        return closed

    def _maybe_auto_trail_stop(self, pos: WeekendPosition, mark: float, spec: InstrumentSpec) -> bool:
        """Auto-protect winners: lock +0.10R breakeven at +1.0R MFE, trail +0.75R+ from +1.5R."""
        init_dist = abs(pos.entry_price - pos.initial_stop_price)
        if init_dist <= 0 and pos.initial_quantity > 0:
            init_dist = pos.initial_risk_usd / (pos.initial_quantity * spec.multiplier)
        if init_dist <= 0:
            return False

        if pos.mfe_r >= 1.5:
            lock_r = max(0.75, pos.mfe_r - 0.75)
        elif pos.mfe_r >= 1.0:
            lock_r = 0.10
        else:
            return False

        sign = pos.direction_sign
        desired = round_to_tick(pos.entry_price + sign * lock_r * init_dist, spec.min_tick)
        if sign == 1:
            if desired <= pos.stop_price + 1e-9 or desired > mark - 2.0 * spec.min_tick or desired >= pos.target_price:
                return False
        else:
            if desired >= pos.stop_price - 1e-9 or desired < mark + 2.0 * spec.min_tick or desired <= pos.target_price:
                return False

        pos.stop_price = desired
        if pos.venue == IBKR_FUTURES and self.ibkr and self.ibkr.is_connected and pos.stop_order_id:
            self.ibkr.modify_order_price(pos.stop_order_id, desired, spec.min_tick)
        self.journal.append_event(
            "AUTO_TRAIL_STOP",
            {"position_id": pos.position_id, "symbol": pos.symbol, "mfe_r": pos.mfe_r, "new_stop": desired},
        )
        return True

    async def reconcile_with_broker(
        self, broker_positions: list[dict[str, Any]], quotes: dict[str, Quote], now: datetime
    ) -> list[WeekendPosition]:
        """Reconcile open IBKR_FUTURES positions against live broker state after connect/reconnect."""
        by_sym = {bp["symbol"]: float(bp["position"]) for bp in broker_positions}
        reconciled: list[WeekendPosition] = []
        for pos in self.journal.open_positions():
            if pos.venue != IBKR_FUTURES:
                continue
            net_qty = by_sym.get(pos.symbol, 0.0)
            if abs(net_qty) < 1e-6:
                q = quotes.get(pos.symbol)
                exit_px = q.last if (q and q.last > 0) else (pos.last_price or pos.entry_price)
                reconciled.append(
                    await self.close_position(
                        pos, exit_px, "Bracket Filled on IBKR (Reconciled)", now, submit_broker_exit=False
                    )
                )
            elif pos.direction_sign * (pos.stop_price - pos.target_price) >= 0:
                spec = self.cfg.spec(pos.symbol)
                pos.stop_price = round_to_tick(pos.entry_price, spec.min_tick)
                self.journal.upsert_position(pos)
        return reconciled

    # ------------------------------------------------------------ position management

    async def close_position(
        self,
        pos: WeekendPosition,
        mark_price: float,
        reason: str,
        now: datetime,
        *,
        quote: Quote | None = None,
        submit_broker_exit: bool = True,
    ) -> WeekendPosition:
        spec = self.cfg.spec(pos.symbol)
        if pos.status == "WORKING":
            if pos.venue == IBKR_FUTURES and self.ibkr and self.ibkr.is_connected and pos.parent_order_id:
                self.ibkr.cancel_order(pos.parent_order_id)
            pos.status = "CLOSED"
            pos.close_price = round(pos.entry_price, 6)
            pos.closed_at = to_et(now)
            pos.close_reason = f"Cancelled working: {reason}"
            pos.gross_pnl_usd = 0.0
            pos.realized_pnl_usd = 0.0
            pos.realized_r = 0.0
            self.journal.upsert_position(pos)
            return pos

        exit_px = mark_price
        exit_fee = 0.0

        if submit_broker_exit and pos.venue == IBKR_FUTURES and self.ibkr and self.ibkr.is_connected:
            for oid in (pos.target_order_id, pos.stop_order_id):
                if oid:
                    self.ibkr.cancel_order(oid)
            try:
                _, filled, avg = await self.ibkr.market_close_future(pos.symbol, pos.side, pos.quantity)
                if filled > 0 and avg > 0:
                    exit_px = avg
            except Exception as exc:  # noqa: BLE001
                logger.warning("IBKR close future failed %s: %s", pos.symbol, exc)
            exit_fee = spec.fee_per_side_usd * pos.quantity

        elif submit_broker_exit and pos.venue == IBKR_PAXOS and self.ibkr and self.ibkr.is_connected:
            lim = round_to_tick(exit_px * 0.996, spec.min_tick)
            try:
                _, filled, avg = await self.ibkr.place_paxos_ioc(pos.symbol, "SELL", pos.quantity, lim)
                if filled > 0 and avg > 0:
                    exit_px = avg
            except Exception as exc:  # noqa: BLE001
                logger.warning("IBKR PAXOS close failed %s: %s", pos.symbol, exc)
            exit_fee = self.paper.paxos_fee(exit_px * pos.quantity)

        elif pos.venue == LOCAL_CRYPTO_SIM:
            if quote is not None and reason != "Take Profit":
                exit_px = self.paper.exit_fill(pos.side, quote)
            exit_fee = self.paper.fee(exit_px * pos.quantity, maker=(reason == "Take Profit"))
        elif pos.venue == PRACTICE_TAPE:
            exit_fee = spec.fee_per_side_usd * pos.quantity
        elif pos.venue == IBKR_FUTURES:
            exit_fee = spec.fee_per_side_usd * pos.quantity

        gross = (exit_px - pos.entry_price) * pos.direction_sign * pos.quantity * spec.multiplier + pos.partial_realized_usd
        pos.fees_usd = round(pos.fees_usd + exit_fee, 4)
        net = round(gross - pos.fees_usd, 2)
        pos.status = "CLOSED"
        pos.close_price = round(exit_px, 6)
        pos.last_price = pos.close_price
        pos.closed_at = to_et(now)
        pos.close_reason = reason
        pos.gross_pnl_usd = round(gross, 2)
        pos.realized_pnl_usd = net
        pos.unrealized_pnl_usd = 0.0
        pos.realized_r = round(net / pos.initial_risk_usd, 3) if pos.initial_risk_usd > 0 else 0.0

        grade, score, tips = grade_trade(pos, self.cfg.bankroll.fee_drag_warn_pct_of_1r)
        pos.coach_grade = grade
        pos.coach_score = score
        pos.coach_tips_json = json.dumps(tips)

        self.journal.upsert_position(pos)
        self.journal.append_event("POSITION_CLOSED", {"position_id": pos.position_id, "symbol": pos.symbol, "reason": reason, "exit": pos.close_price, "net_pnl": net, "grade": grade})
        return pos

    def move_stop_to_breakeven(self, pos: WeekendPosition) -> WeekendPosition:
        spec = self.cfg.spec(pos.symbol)
        new_stop = round_to_tick(pos.entry_price, spec.min_tick)
        pos.stop_price = new_stop
        if pos.venue == IBKR_FUTURES and self.ibkr and self.ibkr.is_connected and pos.stop_order_id:
            self.ibkr.modify_order_price(pos.stop_order_id, new_stop, spec.min_tick)
        self.journal.upsert_position(pos)
        return pos

    def edit_stop_target(self, pos: WeekendPosition, new_stop: float | None, new_target: float | None) -> WeekendPosition:
        spec = self.cfg.spec(pos.symbol)
        sign = pos.direction_sign
        if new_stop is not None and sign * (pos.entry_price - new_stop) > 0:
            s = round_to_tick(new_stop, spec.min_tick)
            pos.stop_price = s
            if pos.venue == IBKR_FUTURES and self.ibkr and self.ibkr.is_connected and pos.stop_order_id:
                self.ibkr.modify_order_price(pos.stop_order_id, s, spec.min_tick)
        if new_target is not None and sign * (new_target - pos.entry_price) > 0:
            t = round_to_tick(new_target, spec.min_tick)
            pos.target_price = t
            if pos.venue == IBKR_FUTURES and self.ibkr and self.ibkr.is_connected and pos.target_order_id:
                self.ibkr.modify_order_price(pos.target_order_id, t, spec.min_tick)
        self.journal.upsert_position(pos)
        return pos

    async def scale_out_half(self, pos: WeekendPosition, mark_price: float) -> WeekendPosition:
        spec = self.cfg.spec(pos.symbol)
        if pos.status != "OPEN":
            return pos
        if spec.is_future:
            close_qty = float(int(pos.quantity) // 2)
            rem_qty = float(int(pos.quantity) - int(close_qty))
        else:
            from .indicators import floor_to_step

            close_qty = floor_to_step(pos.quantity * 0.5, spec.qty_step)
            rem_qty = round(pos.quantity - close_qty, 8)
        if close_qty <= 0 or rem_qty <= 0:
            raise ValueError("Position size too small to scale out 50%")

        exit_px = mark_price
        if pos.venue == IBKR_FUTURES and self.ibkr and self.ibkr.is_connected:
            _, filled, avg = await self.ibkr.market_close_future(pos.symbol, pos.side, close_qty)
            if filled > 0 and avg > 0:
                exit_px = avg
            for oid in (pos.stop_order_id, pos.target_order_id):
                if oid:
                    self.ibkr.modify_order_qty(oid, rem_qty)
            exit_fee = spec.fee_per_side_usd * close_qty
        elif pos.venue == IBKR_PAXOS and self.ibkr and self.ibkr.is_connected:
            _, filled, avg = await self.ibkr.place_paxos_ioc(pos.symbol, "SELL", close_qty, round_to_tick(exit_px * 0.996, spec.min_tick))
            if filled > 0 and avg > 0:
                exit_px = avg
            exit_fee = self.paper.paxos_fee(exit_px * close_qty)
        elif pos.venue == LOCAL_CRYPTO_SIM:
            exit_fee = self.paper.fee(exit_px * close_qty, False)
        else:
            exit_fee = spec.fee_per_side_usd * close_qty

        part_gross = (exit_px - pos.entry_price) * pos.direction_sign * close_qty * spec.multiplier
        pos.partial_realized_usd = round(pos.partial_realized_usd + part_gross, 4)
        pos.fees_usd = round(pos.fees_usd + exit_fee, 4)
        pos.quantity = rem_qty
        pos.scaled_out = True
        pos.stop_price = round_to_tick(pos.entry_price, spec.min_tick)
        if pos.venue == IBKR_FUTURES and self.ibkr and self.ibkr.is_connected and pos.stop_order_id:
            self.ibkr.modify_order_price(pos.stop_order_id, pos.stop_price, spec.min_tick, qty=rem_qty)
        self.journal.upsert_position(pos)
        return pos

    async def reverse_position(
        self,
        pos: WeekendPosition,
        quote: Quote | None,
        snap: IndicatorSnapshot | None,
        bars: list[Bar] | None,
        now: datetime,
        force_tape: bool = False,
    ) -> tuple[WeekendPosition, RiskDecision, WeekendPosition | None]:
        mark = quote.last if quote else pos.last_price or pos.entry_price
        closed = await self.close_position(pos, mark, "Reversed", now, quote=quote)
        new_side = "SHORT" if pos.side == "LONG" else "LONG"
        req = OrderRequest(
            symbol=pos.symbol,
            side=new_side,
            origin="MANUAL",
            setup="MANUAL",
            order_type="MARKET",
            stop_mode="ATR",
            stop_value=self.cfg.strategies.atr_stop_mult,
            target_r=self.cfg.strategies.reward_r,
            leverage=pos.leverage,
            thesis_note=f"Reversed from {pos.side}",
        )
        decision, new_pos = await self.submit_order(req, quote, snap, bars, now, force_tape=force_tape)
        return closed, decision, new_pos

    async def flatten_all(self, quotes: dict[str, Quote], now: datetime, reason: str = "Flatten All", asset_class: str | None = None) -> list[WeekendPosition]:
        closed: list[WeekendPosition] = []
        for pos in self.journal.open_positions():
            if asset_class and pos.asset_class != asset_class:
                continue
            q = quotes.get(pos.symbol)
            mark = q.last if (q and q.last > 0) else (pos.last_price or pos.entry_price)
            closed.append(await self.close_position(pos, mark, reason, now, quote=q))
        return closed
