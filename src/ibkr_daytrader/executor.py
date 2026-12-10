"""IBKR order execution engine supporting paper_auto, live_confirm, live_auto, and pro adjustments."""

from __future__ import annotations

import json
import math
import uuid
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from ib_async import LimitOrder, MarketOrder, Option

from .alerts import AlertDispatcher
from .config import LIVE_PORTS, TradingConfig
from .ibkr_client import IBKRClient
from .journal import TradeJournal
from .models import (
    Bar,
    CatalystSummary,
    ExecutionMode,
    IndicatorSnapshot,
    OptionLegSpec,
    RiskDecision,
    StrategyOrderPlan,
    TrackedPosition,
)

ET_TZ = ZoneInfo("America/New_York")


def _serialize_indicators(snap: IndicatorSnapshot | None) -> str:
    if snap is None:
        return "{}"
    return json.dumps(
        {
            "last_price": snap.last_price,
            "vwap": snap.vwap,
            "ema9": snap.ema9,
            "ema21": snap.ema21,
            "rsi14": snap.rsi14,
            "atr14": snap.atr14,
            "adx14": snap.adx14,
            "rvol": snap.rvol,
            "orb5_high": snap.orb5_high,
            "orb5_low": snap.orb5_low,
            "orb15_high": snap.orb15_high,
            "orb15_low": snap.orb15_low,
            "session_high": snap.session_high,
            "session_low": snap.session_low,
        }
    )


def _serialize_bars(bars: list[Bar] | None, limit: int = 36) -> str:
    if not bars:
        return "[]"
    tail = bars[-limit:]
    return json.dumps(
        [
            {
                "t": b.timestamp.strftime("%H:%M"),
                "o": round(b.open, 2),
                "h": round(b.high, 2),
                "l": round(b.low, 2),
                "c": round(b.close, 2),
                "v": round(b.volume, 0),
            }
            for b in tail
        ]
    )


class OrderExecutor:
    """Places single-leg OCO brackets and multi-leg BAG combos, plus pro adjustments."""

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
        self.alerts = alerts

    def _assert_mode_port_safety(self) -> None:
        mode = self.cfg.mode.execution_mode
        if mode == ExecutionMode.LIVE_AUTO and not self.cfg.mode.allow_live_auto:
            raise RuntimeError("live_auto blocked: allow_live_auto=false in config")
        if (
            mode == ExecutionMode.PAPER_AUTO
            and self.client.connected_port in LIVE_PORTS
        ):
            raise RuntimeError(
                f"Safety abort: paper_auto connected to live port {self.client.connected_port}"
            )

    def _attach_fill_listeners(self, trade: Any, pos: TrackedPosition) -> None:
        """Attach ib_async fillEvent and statusEvent to track WORKING -> PARTIAL -> OPEN & commissions."""
        if not hasattr(trade, "fillEvent") or not hasattr(trade, "statusEvent"):
            return

        def _on_status(t: Any) -> None:
            st = str(getattr(getattr(t, "orderStatus", None), "status", "") or "")
            filled_qty = int(getattr(getattr(t, "orderStatus", None), "filled", 0) or 0)
            avg_px = float(getattr(getattr(t, "orderStatus", None), "avgFillPrice", 0.0) or 0.0)
            if st == "Submitted" and filled_qty == 0 and pos.status not in ("STAGED", "CLOSED"):
                pos.status = "WORKING"
                self.journal.upsert_position(pos)
            elif st in ("Submitted", "PreSubmitted") and 0 < filled_qty < pos.quantity:
                pos.status = "PARTIAL"
                if avg_px > 0:
                    pos.avg_fill_price = round(avg_px, 4)
                self.journal.upsert_position(pos)
            elif st == "Filled" and pos.status != "CLOSED":
                pos.status = "OPEN"
                if avg_px > 0:
                    signed_fill = -avg_px if pos.is_credit and avg_px > 0 else avg_px
                    pos.avg_fill_price = round(signed_fill, 4)
                    pos.entry_slippage_usd = round(
                        (abs(signed_fill) - abs(pos.submitted_mid_price or pos.entry_price))
                        * 100.0
                        * pos.quantity
                        * (-1.0 if pos.is_credit else 1.0),
                        2,
                    )
                self.journal.upsert_position(pos)

        def _on_fill(t: Any, fill: Any) -> None:
            report = getattr(fill, "commissionReport", None)
            comm = float(getattr(report, "commission", 0.0) or 0.0)
            if math.isfinite(comm) and 0 < comm < 1000.0:
                pos.commission_usd = round(pos.commission_usd + comm, 2)
                self.journal.upsert_position(pos)

        try:
            trade.statusEvent += _on_status
            trade.fillEvent += _on_fill
        except Exception:
            pass

    async def execute_plan(
        self,
        plan: StrategyOrderPlan,
        decision: RiskDecision,
        origin: str = "AUTO",
        thesis_note: str = "",
        auto_manage_exits: bool = True,
        catalyst: CatalystSummary | None = None,
        indicators: IndicatorSnapshot | None = None,
        bars: list[Bar] | None = None,
        iv_percentile: float | None = None,
        iv_hv_ratio: float = 1.0,
        order_type: str = "LIMIT",
    ) -> TrackedPosition:
        if not decision.approved or decision.quantity < 1:
            raise ValueError(f"Cannot execute rejected plan: {decision.reasons}")
        self._assert_mode_port_safety()

        mode = self.cfg.mode.execution_mode
        transmit_now = mode != ExecutionMode.LIVE_CONFIRM
        qty = decision.quantity
        pos_id = f"{plan.symbol}-{datetime.now(ET_TZ).strftime('%H%M%S')}-{uuid.uuid4().hex[:6]}"
        broker_order_id: int | None = None

        top_events = []
        if catalyst and catalyst.events:
            top_events = [
                {
                    "headline": e.headline,
                    "source": e.source,
                    "url": e.url,
                    "published_at": e.published_at.isoformat(),
                    "sentiment": e.sentiment_score,
                }
                for e in catalyst.events[:6]
            ]

        pos = TrackedPosition(
            position_id=pos_id,
            symbol=plan.symbol,
            setup_type=plan.setup_type.value,
            strategy_type=plan.strategy_type.value,
            expiry=plan.expiry,
            dte=plan.dte,
            quantity=qty,
            initial_quantity=qty,
            entry_price=round(plan.entry_limit_price, 2),
            submitted_mid_price=round(plan.entry_limit_price, 2),
            is_credit=plan.is_credit,
            max_loss_usd=decision.total_max_risk_usd,
            max_profit_usd=round(plan.max_profit_per_contract_usd * qty, 2),
            stop_loss_price=round(plan.stop_loss_price, 2),
            take_profit_price=round(plan.take_profit_price, 2),
            opened_at=datetime.now(ET_TZ),
            legs=plan.legs,
            status="OPEN" if transmit_now else "STAGED",
            broker_order_id=None,
            origin=origin.upper(),
            direction=plan.direction.value,
            rationale=plan.rationale,
            thesis_note=thesis_note.strip(),
            catalyst_score=catalyst.score if catalyst else 0.0,
            catalyst_bias=catalyst.bias.value if catalyst else "NEUTRAL",
            catalyst_headline=catalyst.top_headline if catalyst else "",
            catalyst_source=top_events[0]["source"] if top_events else "",
            catalyst_url=top_events[0]["url"] if top_events else "",
            catalyst_events_json=json.dumps(top_events),
            underlying_entry_price=round(plan.underlying_price, 2),
            iv_rank=round(plan.iv_rank, 1),
            iv_percentile=round(iv_percentile if iv_percentile is not None else plan.iv_rank, 1),
            iv_hv_ratio=round(iv_hv_ratio, 2),
            indicators_json=_serialize_indicators(indicators),
            entry_bars_json=_serialize_bars(bars),
            auto_manage_exits=auto_manage_exits,
            last_mark_price=round(abs(plan.entry_limit_price), 2),
        )

        if plan.strategy_type.is_single_leg:
            leg = plan.legs[0]
            contract = Option(
                symbol=leg.symbol,
                lastTradeDateOrContractMonth=leg.expiry,
                strike=leg.strike,
                right=leg.right,
                exchange=leg.exchange or "SMART",
                currency="USD",
            )
            if leg.con_id:
                contract.conId = leg.con_id

            bracket = self.client.ib.bracketOrder(
                action="BUY",
                quantity=qty,
                limitPrice=round(plan.entry_limit_price, 2),
                takeProfitPrice=round(plan.take_profit_price, 2),
                stopLossPrice=round(plan.stop_loss_price, 2),
            )
            parent, take_profit, stop_loss = bracket.parent, bracket.takeProfit, bracket.stopLoss
            parent.tif = "DAY"
            take_profit.tif = "DAY"
            stop_loss.tif = "DAY"

            if order_type.upper() == "MARKET" and transmit_now:
                parent = MarketOrder(action="BUY", totalQuantity=qty, tif="DAY", transmit=False)

            if not transmit_now:
                parent.transmit = False
                take_profit.transmit = False
                stop_loss.transmit = False
            else:
                parent.transmit = False
                take_profit.transmit = False
                stop_loss.transmit = True

            p_trade = self.client.ib.placeOrder(contract, parent)
            self.client.ib.placeOrder(contract, take_profit)
            self.client.ib.placeOrder(contract, stop_loss)
            broker_order_id = int(getattr(p_trade.order, "orderId", 0) or 0) or None
            pos.broker_order_id = broker_order_id
            self._attach_fill_listeners(p_trade, pos)
        else:
            bag = self.client.build_bag_contract(plan.symbol, plan.legs)
            if order_type.upper() == "MARKET" and transmit_now:
                order = MarketOrder(
                    action="BUY",
                    totalQuantity=qty,
                    tif="DAY",
                    transmit=transmit_now,
                )
            else:
                adaptive = (
                    self.client.adaptive_tags(self.cfg)
                    if order_type.upper() == "ADAPTIVE" or self.cfg.ibkr.use_adaptive_algo
                    else {}
                )
                order = LimitOrder(
                    action="BUY",
                    totalQuantity=qty,
                    lmtPrice=round(plan.entry_limit_price, 2),
                    tif="DAY",
                    transmit=transmit_now,
                    **adaptive,
                )
            trade = self.client.ib.placeOrder(bag, order)
            broker_order_id = int(getattr(trade.order, "orderId", 0) or 0) or None
            pos.broker_order_id = broker_order_id
            self._attach_fill_listeners(trade, pos)

        self.journal.upsert_position(pos)
        self.journal.append_event(
            "ORDER_SUBMITTED" if transmit_now else "ORDER_STAGED",
            {
                "position_id": pos.position_id,
                "origin": pos.origin,
                "symbol": pos.symbol,
                "strategy": pos.strategy_type,
                "quantity": pos.quantity,
                "entry_limit": pos.entry_price,
                "broker_order_id": pos.broker_order_id,
                "mode": mode.value,
            },
        )
        if self.alerts:
            await self.alerts.emit(
                "STAGED" if not transmit_now else "FILLED",
                f"{pos.origin} {pos.symbol} {pos.strategy_type}",
                f"{'Staged' if not transmit_now else 'Submitted'} x{pos.quantity} @ ${pos.entry_price:.2f}",
                severity="info" if transmit_now else "warning",
            )
        return pos

    async def approve_staged_orders(self, position_id: str | None = None) -> list[TrackedPosition]:
        """Transmit staged live_confirm orders after explicit user approval."""
        self._assert_mode_port_safety()
        staged = self.journal.get_positions(statuses=("STAGED",))
        if position_id:
            staged = [p for p in staged if p.position_id == position_id]

        open_trades = list(self.client.ib.openTrades())
        approved_list: list[TrackedPosition] = []
        for pos in staged:
            matched_trades = [
                t
                for t in open_trades
                if getattr(t.contract, "symbol", "") == pos.symbol
                and (
                    pos.broker_order_id is None
                    or getattr(t.order, "orderId", None) == pos.broker_order_id
                    or getattr(t.order, "parentId", None) == pos.broker_order_id
                )
            ]
            for t in matched_trades:
                t.order.transmit = True
                self.client.ib.placeOrder(t.contract, t.order)
            pos.status = "OPEN"
            self.journal.upsert_position(pos)
            self.journal.append_event(
                "ORDER_APPROVED",
                {"position_id": pos.position_id, "symbol": pos.symbol},
            )
            approved_list.append(pos)
        return approved_list

    async def cancel_staged_order(self, position_id: str) -> TrackedPosition | None:
        pos = self.journal.get_position(position_id)
        if not pos or pos.status != "STAGED":
            return None
        for t in list(self.client.ib.openTrades()):
            if getattr(t.contract, "symbol", "") == pos.symbol and (
                pos.broker_order_id is None
                or getattr(t.order, "orderId", None) == pos.broker_order_id
                or getattr(t.order, "parentId", None) == pos.broker_order_id
            ):
                try:
                    self.client.ib.cancelOrder(t.order)
                except Exception:
                    pass
        pos.status = "CLOSED"
        pos.realized_pnl_usd = 0.0
        pos.gross_pnl_usd = 0.0
        pos.closed_at = datetime.now(ET_TZ)
        pos.close_reason = "Staged order rejected/cancelled"
        self.journal.upsert_position(pos)
        return pos

    async def move_stop_to_breakeven(self, pos: TrackedPosition) -> TrackedPosition:
        """Move stop-loss to entry breakeven and update resting IBKR child STP order if active."""
        be_price = round(abs(pos.entry_price), 2)
        pos.stop_loss_price = be_price
        for t in list(self.client.ib.openTrades()):
            if getattr(t.contract, "symbol", "") == pos.symbol and getattr(t.order, "orderType", "") in ("STP", "STP LMT"):
                t.order.auxPrice = be_price
                self.client.ib.placeOrder(t.contract, t.order)
        self.journal.upsert_position(pos)
        self.journal.append_event("MOVE_STOP_BE", {"position_id": pos.position_id, "stop": be_price})
        return pos

    async def update_stop_and_target(
        self, pos: TrackedPosition, new_stop: float, new_target: float
    ) -> TrackedPosition:
        pos.stop_loss_price = round(max(0.01, new_stop), 2)
        pos.take_profit_price = round(max(0.01, new_target), 2)
        for t in list(self.client.ib.openTrades()):
            if getattr(t.contract, "symbol", "") != pos.symbol:
                continue
            otype = getattr(t.order, "orderType", "")
            if otype in ("STP", "STP LMT"):
                t.order.auxPrice = pos.stop_loss_price
                self.client.ib.placeOrder(t.contract, t.order)
            elif otype == "LMT" and getattr(t.order, "parentId", 0):
                t.order.lmtPrice = pos.take_profit_price
                self.client.ib.placeOrder(t.contract, t.order)
        self.journal.upsert_position(pos)
        self.journal.append_event(
            "EDIT_STOP_TARGET",
            {"position_id": pos.position_id, "stop": pos.stop_loss_price, "target": pos.take_profit_price},
        )
        return pos

    async def recenter_working_order_to_mid(
        self, pos: TrackedPosition, new_mid_limit: float
    ) -> TrackedPosition:
        """Nudge a resting WORKING entry limit order toward live mid price."""
        signed_lmt = -abs(round(new_mid_limit, 2)) if pos.is_credit else round(new_mid_limit, 2)
        for t in list(self.client.ib.openTrades()):
            if getattr(t.contract, "symbol", "") == pos.symbol and getattr(t.order, "orderId", None) == pos.broker_order_id:
                t.order.lmtPrice = signed_lmt
                self.client.ib.placeOrder(t.contract, t.order)
        pos.entry_price = signed_lmt
        self.journal.upsert_position(pos)
        self.journal.append_event(
            "RECENTER_MID", {"position_id": pos.position_id, "new_limit": signed_lmt}
        )
        return pos

    async def scale_out_half(
        self, pos: TrackedPosition, current_mark_price: float, reason: str = "50% Runner Scale-Out"
    ) -> TrackedPosition:
        """Close half the contracts on winners (qty >= 2), lock partial P&L, and move stop to B/E."""
        self._assert_mode_port_safety()
        if pos.quantity < 2:
            return await self.close_position(pos, current_mark_price, reason)

        close_qty = max(1, int(pos.quantity * self.cfg.exits.scale_out_fraction))
        if close_qty >= pos.quantity:
            close_qty = pos.quantity - 1
        rem_qty = pos.quantity - close_qty

        if len(pos.legs) == 1:
            leg = pos.legs[0]
            c = Option(
                symbol=leg.symbol,
                lastTradeDateOrContractMonth=leg.expiry,
                strike=leg.strike,
                right=leg.right,
                exchange=leg.exchange or "SMART",
                currency="USD",
            )
            if leg.con_id:
                c.conId = leg.con_id
            self.client.ib.placeOrder(c, MarketOrder(action="SELL", totalQuantity=close_qty, tif="DAY", transmit=True))
        else:
            close_bag = self.client.build_closing_bag_contract(pos.symbol, pos.legs)
            close_limit = round(max(0.01, abs(current_mark_price) + 0.03), 2)
            self.client.ib.placeOrder(
                close_bag,
                LimitOrder(action="BUY", totalQuantity=close_qty, lmtPrice=close_limit, tif="DAY", transmit=True),
            )

        if pos.is_credit:
            pnl_per_share = abs(pos.entry_price) - abs(current_mark_price)
        else:
            pnl_per_share = current_mark_price - pos.entry_price
        slice_gross = round(pnl_per_share * 100.0 * close_qty, 2)
        slice_comm = round(len(pos.legs) * close_qty * self.cfg.risk.estimated_commission_per_leg_usd, 2)

        # Log a CLOSED partial slice entry for accurate realized equity tracking
        slice_pos = TrackedPosition(
            position_id=f"{pos.position_id}-S1",
            symbol=pos.symbol,
            setup_type=pos.setup_type,
            strategy_type=pos.strategy_type,
            expiry=pos.expiry,
            dte=pos.dte,
            quantity=close_qty,
            initial_quantity=close_qty,
            entry_price=pos.entry_price,
            is_credit=pos.is_credit,
            max_loss_usd=round(pos.max_loss_usd * (close_qty / max(1, pos.quantity)), 2),
            max_profit_usd=round(pos.max_profit_usd * (close_qty / max(1, pos.quantity)), 2),
            stop_loss_price=pos.stop_loss_price,
            take_profit_price=pos.take_profit_price,
            opened_at=pos.opened_at,
            legs=pos.legs,
            status="CLOSED",
            close_price=round(current_mark_price, 2),
            gross_pnl_usd=slice_gross,
            commission_usd=slice_comm,
            realized_pnl_usd=round(slice_gross - slice_comm, 2),
            closed_at=datetime.now(ET_TZ),
            close_reason=reason,
            origin=pos.origin,
            direction=pos.direction,
            rationale=pos.rationale,
            thesis_note=pos.thesis_note,
            catalyst_score=pos.catalyst_score,
            catalyst_bias=pos.catalyst_bias,
            catalyst_headline=pos.catalyst_headline,
            catalyst_source=pos.catalyst_source,
            catalyst_url=pos.catalyst_url,
            catalyst_events_json=pos.catalyst_events_json,
            underlying_entry_price=pos.underlying_entry_price,
            iv_rank=pos.iv_rank,
            iv_percentile=pos.iv_percentile,
            iv_hv_ratio=pos.iv_hv_ratio,
            indicators_json=pos.indicators_json,
            entry_bars_json=pos.entry_bars_json,
            mae_pct=pos.mae_pct,
            mfe_pct=pos.mfe_pct,
        )
        self.journal.upsert_position(slice_pos)

        pos.quantity = rem_qty
        pos.scaled_out = True
        pos.max_loss_usd = round(pos.max_loss_usd * (rem_qty / max(1, rem_qty + close_qty)), 2)
        await self.move_stop_to_breakeven(pos)
        self.journal.append_event(
            "SCALE_OUT_HALF",
            {"position_id": pos.position_id, "closed_qty": close_qty, "remaining_qty": rem_qty, "mark": current_mark_price},
        )
        if self.alerts:
            await self.alerts.emit(
                "SCALE_OUT",
                f"Scaled Out 50% {pos.symbol}",
                f"Closed {close_qty}x @ ${current_mark_price:.2f} (Net ${slice_pos.realized_pnl_usd:+.2f}); runner stop -> B/E",
                severity="success",
            )
        return pos

    async def close_position(
        self,
        pos: TrackedPosition,
        exit_mark_price: float,
        reason: str,
        use_market: bool = True,
        commission_override: float | None = None,
    ) -> TrackedPosition:
        """Cancel resting orders for this symbol and submit closing market/limit order."""
        self._assert_mode_port_safety()
        for t in list(self.client.ib.openTrades()):
            if getattr(t.contract, "symbol", "") == pos.symbol:
                try:
                    self.client.ib.cancelOrder(t.order)
                except Exception:
                    pass

        if len(pos.legs) == 1:
            leg = pos.legs[0]
            contract = Option(
                symbol=leg.symbol,
                lastTradeDateOrContractMonth=leg.expiry,
                strike=leg.strike,
                right=leg.right,
                exchange=leg.exchange or "SMART",
                currency="USD",
            )
            if leg.con_id:
                contract.conId = leg.con_id
            if use_market:
                close_order = MarketOrder(action="SELL", totalQuantity=pos.quantity, tif="DAY", transmit=True)
            else:
                close_order = LimitOrder(
                    action="SELL",
                    totalQuantity=pos.quantity,
                    lmtPrice=round(max(0.01, exit_mark_price), 2),
                    tif="DAY",
                    transmit=True,
                )
            self.client.ib.placeOrder(contract, close_order)
        else:
            close_bag = self.client.build_closing_bag_contract(pos.symbol, pos.legs)
            if use_market and ("EOD" in reason or "Emergency" in reason or "Stop" in reason):
                close_order = MarketOrder(
                    action="BUY", totalQuantity=pos.quantity, tif="DAY", transmit=True
                )
            else:
                close_limit = round(max(0.01, abs(exit_mark_price) + (0.03 if use_market else 0.0)), 2)
                close_order = LimitOrder(
                    action="BUY",
                    totalQuantity=pos.quantity,
                    lmtPrice=close_limit,
                    tif="DAY",
                    transmit=True,
                )
            self.client.ib.placeOrder(close_bag, close_order)

        self.client.unsubscribe_position_legs(pos)

        if pos.is_credit:
            pnl_per_share = abs(pos.entry_price) - abs(exit_mark_price)
        else:
            pnl_per_share = exit_mark_price - pos.entry_price

        gross = round(pnl_per_share * 100.0 * pos.quantity, 2)
        if commission_override is not None:
            pos.commission_usd = round(commission_override, 2)
        net_pnl = round(gross - pos.commission_usd, 2)

        pos.status = "CLOSED"
        pos.close_price = round(exit_mark_price, 2)
        pos.gross_pnl_usd = gross
        pos.realized_pnl_usd = net_pnl
        pos.unrealized_pnl_usd = 0.0
        pos.closed_at = datetime.now(ET_TZ)
        pos.close_reason = reason
        self.journal.upsert_position(pos)
        self.journal.append_event(
            "POSITION_CLOSED",
            {
                "position_id": pos.position_id,
                "symbol": pos.symbol,
                "reason": reason,
                "exit_price": pos.close_price,
                "gross_pnl_usd": gross,
                "commission_usd": pos.commission_usd,
                "realized_pnl_usd": net_pnl,
            },
        )
        if self.alerts:
            sev = "success" if net_pnl >= 0 else "error"
            ev_type = "STOP_OUT" if "stop" in reason.lower() else ("EOD_FLATTEN" if "eod" in reason.lower() else "INFO")
            await self.alerts.emit(
                ev_type,
                f"Closed {pos.symbol} ({pos.strategy_type})",
                f"{reason} | Net P&L: ${net_pnl:+.2f}",
                severity=sev,
            )
        return pos

    async def flatten_all_positions(self, reason: str = "Emergency Flatten") -> list[TrackedPosition]:
        """Cancel all resting orders and close every open tracked position."""
        try:
            self.client.ib.reqGlobalCancel()
        except Exception:
            pass

        open_positions = self.journal.get_positions(statuses=("OPEN", "WORKING", "PARTIAL", "CLOSING"))
        closed: list[TrackedPosition] = []
        for pos in open_positions:
            est_mark = pos.last_mark_price if pos.last_mark_price else abs(pos.entry_price)
            closed_pos = await self.close_position(pos, est_mark, reason)
            closed.append(closed_pos)

        for staged in self.journal.get_positions(statuses=("STAGED",)):
            staged.status = "CLOSED"
            staged.gross_pnl_usd = 0.0
            staged.realized_pnl_usd = 0.0
            staged.closed_at = datetime.now(ET_TZ)
            staged.close_reason = f"Cancelled staged order: {reason}"
            self.journal.upsert_position(staged)
        return closed

    def reconcile_startup_positions(self) -> list[dict]:
        """Compare IBKR open option contracts vs local SQLite journal to surface mismatches."""
        broker_opts = self.client.fetch_broker_open_positions()
        local_open = self.journal.get_positions(statuses=("OPEN", "WORKING", "PARTIAL"))
        tracked_con_ids = {leg.con_id for p in local_open for leg in p.legs if leg.con_id}
        untracked = [b for b in broker_opts if b["con_id"] not in tracked_con_ids]
        if untracked:
            self.journal.append_event("STARTUP_RECONCILE_UNTRACKED", {"untracked": untracked})
        return untracked
