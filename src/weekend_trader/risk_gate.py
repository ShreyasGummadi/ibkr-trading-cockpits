"""WeekendRiskGate: isolated $10k virtual bankroll, 1R cap, drawdown halt, margin/liquidation/fee-drag."""

from __future__ import annotations

import math
from datetime import datetime

from .config import WeekendConfig, parse_hhmm
from .crypto_feed import LocalCryptoPaperEngine
from .indicators import floor_to_step
from .market_hours import globex_status, to_et
from .models import (
    IBKR_FUTURES,
    IBKR_PAXOS,
    LOCAL_CRYPTO_SIM,
    PRACTICE_TAPE,
    ExposurePreview,
    InstrumentSpec,
    RiskDecision,
    WeekendPosition,
)

ACTIVE_STATUSES = ("WORKING", "OPEN")
EQUITY_CLUSTER = {"MES", "MNQ"}
BTC_CLUSTER = {"BTC", "MBT"}
ETH_CLUSTER = {"ETH", "MET"}


class WeekendRiskGate:
    """Deterministic pre-trade checks applied identically to AUTO and MANUAL orders."""

    def __init__(self, cfg: WeekendConfig) -> None:
        self.cfg = cfg
        self.b = cfg.bankroll
        self.paper = LocalCryptoPaperEngine(cfg)

    # ------------------------------------------------------------ economics

    def allowed_risk_usd(self, equity: float) -> float:
        return round(min(max(equity, 0.0) * self.b.max_risk_pct_per_trade, self.b.max_risk_usd_per_trade), 2)

    def drawdown_limit_usd(self) -> float:
        return round(min(self.b.virtual_bankroll_usd * self.b.max_session_drawdown_pct, self.b.max_session_drawdown_usd), 2)

    def round_trip_fee(self, spec: InstrumentSpec, venue: str, qty: float, entry: float, maker: bool = False) -> float:
        if qty <= 0:
            return 0.0
        if spec.is_future:
            return round(spec.fee_per_side_usd * 2.0 * qty, 4)
        notional = abs(entry * qty)
        if venue == IBKR_PAXOS:
            return round(self.paper.paxos_fee(notional) * 2.0, 4)
        return round(self.paper.fee(notional, maker) + self.paper.fee(notional, False), 4)

    def size_quantity(self, spec: InstrumentSpec, venue: str, entry: float, stop: float, equity: float, free_equity: float, leverage: float = 1.0, maker: bool = False) -> float:
        budget = self.allowed_risk_usd(equity)
        per_unit = abs(entry - stop) * spec.multiplier
        if per_unit <= 0:
            return 0.0
        if spec.is_future:
            fee_unit = spec.fee_per_side_usd * 2.0
            qty = math.floor(budget / (per_unit + fee_unit))
            if spec.initial_margin_usd > 0:
                qty = min(qty, math.floor(max(free_equity, 0.0) / spec.initial_margin_usd))
            return float(max(qty, 0))
        fee_rate = (self.cfg.crypto_fees.paxos_fee_pct * 2) if venue == IBKR_PAXOS else (
            (self.cfg.crypto_fees.maker_fee_pct if maker else self.cfg.crypto_fees.taker_fee_pct) + self.cfg.crypto_fees.taker_fee_pct
        )
        qty = budget / (per_unit + entry * fee_rate)
        lev = leverage if venue == LOCAL_CRYPTO_SIM else 1.0
        max_notional = max(free_equity, 0.0) * lev * 0.95
        if entry > 0:
            qty = min(qty, max_notional / entry)
        return floor_to_step(qty, spec.qty_step)

    def exposure_preview(self, spec: InstrumentSpec, venue: str, side: str, qty: float, entry: float, stop: float, target: float, equity: float, leverage: float = 1.0, maker: bool = False) -> ExposurePreview:
        sign = 1 if side == "LONG" else -1
        notional = abs(entry * qty * spec.multiplier)
        risk = abs(entry - stop) * qty * spec.multiplier
        reward = abs(target - entry) * qty * spec.multiplier
        fee = self.round_trip_fee(spec, venue, qty, entry, maker)
        if spec.is_future:
            im = spec.initial_margin_usd * qty
            mm = spec.maintenance_margin_usd * qty
            cushion = equity - mm
            liq = entry - sign * cushion / (spec.multiplier * qty) if qty > 0 else None
            if liq is not None and liq <= 0:
                liq = None
        else:
            lev = leverage if venue == LOCAL_CRYPTO_SIM else 1.0
            im = notional / max(lev, 1.0)
            mm = notional * self.cfg.crypto_fees.maintenance_margin_rate
            liq = self.paper.liquidation_price(side, entry, lev)
        drag = (fee / risk * 100.0) if risk > 0 else 0.0
        return ExposurePreview(
            symbol=spec.symbol, venue=venue, side=side, quantity=qty, entry_price=entry,
            stop_price=stop, target_price=target, notional_usd=round(notional, 2),
            effective_leverage=round(notional / equity, 3) if equity > 0 else 0.0,
            initial_margin_usd=round(im, 2), maintenance_margin_usd=round(mm, 2),
            liquidation_price=round(liq, 6) if liq is not None else None,
            risk_usd=round(risk, 2), reward_usd=round(reward, 2), round_trip_fee_usd=round(fee, 2),
            fee_drag_pct_of_1r=round(drag, 2), fee_warning=drag >= self.b.fee_drag_warn_pct_of_1r,
            reward_r=round(reward / risk, 2) if risk > 0 else 0.0,
            ticks_to_stop=round(abs(entry - stop) / spec.min_tick, 1) if spec.min_tick > 0 else 0.0,
        )

    # ------------------------------------------------------------ gate

    def evaluate(
        self,
        *,
        spec: InstrumentSpec,
        venue: str,
        side: str,
        origin: str,
        entry: float,
        stop: float,
        target: float,
        requested_qty: float | None,
        equity: float,
        free_equity: float,
        session_pnl_usd: float,
        open_positions: list[WeekendPosition],
        now: datetime,
        leverage: float = 1.0,
        maker: bool = False,
    ) -> RiskDecision:
        reasons: list[str] = []
        warnings: list[str] = []
        allowed = self.allowed_risk_usd(equity)
        side = side.upper()
        if side not in ("LONG", "SHORT"):
            reasons.append(f"Invalid side {side!r}")
        sign = 1 if side == "LONG" else -1

        # 1. Session drawdown guard
        limit = self.drawdown_limit_usd()
        if session_pnl_usd <= -limit:
            reasons.append(f"Session drawdown guard: P&L ${session_pnl_usd:,.2f} <= -${limit:,.2f}. New entries halted until next session or wallet reset.")

        # 2. Concurrency caps
        active = [p for p in open_positions if p.status in ACTIVE_STATUSES]
        if len(active) >= self.b.max_open_positions:
            reasons.append(f"Max open positions reached ({len(active)}/{self.b.max_open_positions})")
        if origin == "AUTO":
            auto_n = sum(1 for p in active if p.origin == "AUTO")
            if auto_n >= self.b.max_auto_positions:
                reasons.append(f"Auto-bot slot cap reached ({auto_n}/{self.b.max_auto_positions}); 1 slot reserved for manual trades")
        same_sym = [p for p in active if p.symbol == spec.symbol]
        if len(same_sym) >= self.b.max_positions_per_symbol:
            reasons.append(f"Already have an open {spec.symbol} position (use Reverse or Flatten first)")
        same_dir = [p for p in active if p.side == side]
        if len(same_dir) >= self.b.max_same_direction_positions:
            reasons.append(f"Max same-direction positions reached for {side} ({len(same_dir)}/{self.b.max_same_direction_positions})")
        if origin == "AUTO":
            auto_active = [p for p in active if p.origin == "AUTO"]
            now_et = to_et(now)
            if any(abs((now_et - to_et(p.opened_at)).total_seconds()) < 120.0 for p in auto_active):
                reasons.append("Auto-bot cooldown: another auto trade opened < 120s ago (prevents correlated burst entries)")
            for cl in (EQUITY_CLUSTER, BTC_CLUSTER, ETH_CLUSTER):
                if spec.symbol in cl and any(p.symbol in cl and p.side == side for p in auto_active):
                    reasons.append(f"Auto-bot correlation guard: already holding {side} exposure in {'/'.join(sorted(cl))}")
                    break

        # 3. Price sanity
        if entry <= 0:
            reasons.append("No valid market price available")
        if sign * (entry - stop) <= 0:
            reasons.append(f"Stop {stop} must be {'below' if side == 'LONG' else 'above'} entry {entry}")
        elif abs(entry - stop) < spec.min_tick:
            reasons.append("Stop distance smaller than one tick")
        if sign * (target - entry) <= 0:
            reasons.append(f"Target {target} must be {'above' if side == 'LONG' else 'below'} entry {entry}")

        # 4. Venue / session rules
        st = globex_status(now, parse_hhmm(self.cfg.session.friday_futures_cutoff), self.cfg.session.sunday_whip_guard_minutes)
        if venue == IBKR_FUTURES:
            if not st["is_open"]:
                reasons.append("CME Globex is closed (use the Practice Tape until Sunday 18:00 ET)")
            elif st["friday_cutoff_active"]:
                reasons.append(f"Friday futures cutoff ({self.cfg.session.friday_futures_cutoff} ET) — no new futures entries before the weekend")
            if st["whip_guard_active"]:
                if origin == "AUTO":
                    reasons.append("Sunday open whip guard (18:00-18:10 ET): auto entries paused")
                else:
                    warnings.append("Sunday open whip window: spreads can be wide for the first 10 minutes")
        if venue == IBKR_PAXOS:
            if side != "LONG":
                reasons.append("IBKR PAXOS is spot long-only (shorts route to the local paper engine or MBT/MET)")
            if leverage > 1.0:
                reasons.append("IBKR PAXOS is 1x spot only")
        if venue == LOCAL_CRYPTO_SIM and leverage > self.cfg.crypto_fees.max_leverage:
            reasons.append(f"Leverage {leverage}x exceeds max {self.cfg.crypto_fees.max_leverage}x")
        if spec.is_future and venue not in (IBKR_FUTURES, PRACTICE_TAPE):
            reasons.append(f"Futures cannot route to {venue}")

        # 5. Sizing
        auto_qty = self.size_quantity(spec, venue, entry, stop, equity, free_equity, leverage, maker) if entry > 0 and stop > 0 else 0.0
        qty = auto_qty
        if requested_qty and requested_qty > 0:
            req = float(math.floor(requested_qty)) if spec.is_future else floor_to_step(requested_qty, spec.qty_step)
            if req > auto_qty + 1e-12:
                reasons.append(f"Requested qty {req:g} exceeds risk/margin budget (max {auto_qty:g} for ${allowed:,.0f} 1R)")
            qty = req
        if qty <= 0 and not reasons:
            reasons.append(f"Stop too wide: 1 unit risks more than the ${allowed:,.0f} budget (min size {spec.qty_step:g})")

        preview = self.exposure_preview(spec, venue, side, qty, entry, stop, target, equity, leverage, maker) if qty > 0 else None
        if preview is not None:
            if preview.risk_usd > allowed + 1e-6:
                reasons.append(f"Risk ${preview.risk_usd:,.2f} exceeds ${allowed:,.2f} cap")
            if preview.initial_margin_usd > max(free_equity, 0.0) + 1e-6:
                reasons.append(f"Initial margin ${preview.initial_margin_usd:,.2f} exceeds free virtual equity ${free_equity:,.2f}")
            if preview.fee_warning:
                if origin == "AUTO":
                    reasons.append(f"Auto-bot blocked: fees eat {preview.fee_drag_pct_of_1r:.1f}% of 1R (>= {self.b.fee_drag_warn_pct_of_1r:.0f}% max)")
                else:
                    warnings.append(f"Fees eat {preview.fee_drag_pct_of_1r:.1f}% of 1R (>= {self.b.fee_drag_warn_pct_of_1r:.0f}%) — widen stop/target or use maker")
            if preview.liquidation_price is not None and sign * (stop - preview.liquidation_price) <= 0:
                reasons.append(f"Stop {stop} is beyond liquidation price {preview.liquidation_price:.6g}")

        approved = not reasons and qty > 0
        return RiskDecision(approved=approved, quantity=qty if approved else 0.0, allowed_risk_usd=allowed, reasons=reasons, warnings=warnings, preview=preview)
