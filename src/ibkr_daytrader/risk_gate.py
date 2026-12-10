"""Pure deterministic Python RiskGate — non-overridable pre-trade safety checks."""

from __future__ import annotations

import math
from datetime import datetime, time
from zoneinfo import ZoneInfo

from .config import TradingConfig
from .models import (
    AccountMetricsUSD,
    DailyRiskStats,
    DirectionBias,
    RiskDecision,
    StrategyOrderPlan,
    TrackedPosition,
)

ET_TZ = ZoneInfo("America/New_York")


def _to_et(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=ET_TZ)
    return dt.astimezone(ET_TZ)


def has_naked_short_leg(plan: StrategyOrderPlan) -> bool:
    """Verify every short option leg is paired with an equal/greater protective long leg
    of the same symbol, expiry, and right (C or P)."""
    if not plan.legs:
        return True
    for right in ("C", "P"):
        by_exp: dict[str, list[tuple[str, int]]] = {}
        for leg in plan.legs:
            if leg.right != right:
                continue
            by_exp.setdefault(leg.expiry, []).append((leg.action.upper(), leg.ratio))
        for exp, entries in by_exp.items():
            sell_ratio = sum(r for act, r in entries if act == "SELL")
            buy_ratio = sum(r for act, r in entries if act == "BUY")
            if sell_ratio > buy_ratio:
                return True
    return False


class RiskGate:
    """Deterministic hard-cap risk evaluator. Cannot be overridden by LLM prompts."""

    def __init__(self, cfg: TradingConfig) -> None:
        self.cfg = cfg

    def evaluate(
        self,
        plan: StrategyOrderPlan,
        account_usd: AccountMetricsUSD,
        daily_stats: DailyRiskStats,
        open_positions: list[TrackedPosition],
        now_et: datetime | None = None,
        macro_blackout: tuple[bool, str] = (False, ""),
    ) -> RiskDecision:
        ref = _to_et(now_et or datetime.now(ET_TZ))
        reasons: list[str] = []
        sym = plan.symbol.upper()
        index_set = {s.upper() for s in self.cfg.dte.index_symbols}

        # 1. Defined-risk & naked-short prohibition
        if has_naked_short_leg(plan):
            reasons.append("Naked short option or unbalanced short ratio detected (strictly banned)")
        if plan.max_loss_per_contract_usd <= 0:
            reasons.append("Invalid max_loss_per_contract_usd <= 0")

        # 2. Strategy-to-ticker restriction (Credit spreads & Iron Condors strictly SPY/QQQ)
        if plan.strategy_type.is_credit and sym not in index_set:
            reasons.append(
                f"Strategy {plan.strategy_type.value} is restricted to {sorted(index_set)}, not {sym}"
            )

        # 3. Guarded DTE policy
        cutoff_parts = self.cfg.dte.allow_index_0dte_before_et.split(":")
        cutoff_0dte = time(int(cutoff_parts[0]), int(cutoff_parts[1]))
        if sym not in index_set:
            if plan.dte <= 0:
                reasons.append(f"0DTE is strictly banned on single-name stock {sym}")
            elif not (self.cfg.dte.stock_min_dte <= plan.dte <= self.cfg.dte.stock_max_dte):
                reasons.append(
                    f"Single-stock DTE {plan.dte} outside [{self.cfg.dte.stock_min_dte}, {self.cfg.dte.stock_max_dte}]"
                )
        else:
            if plan.dte < 0:
                reasons.append(f"Expired contract DTE={plan.dte}")
            elif plan.dte == 0 and ref.time() >= cutoff_0dte:
                reasons.append(
                    f"0DTE on {sym} blocked at/after {self.cfg.dte.allow_index_0dte_before_et} ET"
                )
            elif plan.dte > self.cfg.dte.index_max_dte:
                reasons.append(
                    f"Index DTE {plan.dte} exceeds index_max_dte={self.cfg.dte.index_max_dte}"
                )

        # 4. Macro blackout check
        if macro_blackout[0]:
            reasons.append(macro_blackout[1] or "Active macro release blackout window")

        # 5. Registered account check
        if any(k in account_usd.account_type.upper() for k in ("TFSA", "RRSP", "RESP", "FHSA")):
            reasons.append(
                f"Registered Canadian account ({account_usd.account_type}) is ineligible for automated day trading"
            )

        # 6. Account equity & daily circuit breakers
        if account_usd.net_liq_usd <= 0:
            reasons.append("Account NetLiquidation USD is <= 0")
        if daily_stats.halted:
            reasons.append(f"Daily circuit breaker active: {daily_stats.halt_reason}")
        if daily_stats.consecutive_losses >= self.cfg.risk.max_consecutive_losses:
            reasons.append(
                f"Consecutive loss circuit breaker reached ({daily_stats.consecutive_losses} >= {self.cfg.risk.max_consecutive_losses})"
            )
        max_daily_loss_usd = account_usd.net_liq_usd * self.cfg.risk.max_daily_loss_pct
        if account_usd.net_liq_usd > 0 and daily_stats.total_daily_pnl_usd <= -max_daily_loss_usd:
            reasons.append(
                f"Daily loss limit breached (PnL ${daily_stats.total_daily_pnl_usd:,.2f} <= -${max_daily_loss_usd:,.2f})"
            )

        # 7. Concurrency & Directional Cluster caps
        active = [
            p
            for p in open_positions
            if p.status in ("OPEN", "WORKING", "PARTIAL", "STAGED", "CLOSING")
        ]
        if len(active) >= self.cfg.risk.max_open_positions:
            reasons.append(
                f"Max open positions reached ({len(active)} >= {self.cfg.risk.max_open_positions})"
            )
        same_sym = [p for p in active if p.symbol.upper() == sym]
        if len(same_sym) >= self.cfg.risk.max_positions_per_symbol:
            reasons.append(
                f"Max positions per symbol reached for {sym} ({len(same_sym)} >= {self.cfg.risk.max_positions_per_symbol})"
            )
        if plan.direction in (DirectionBias.BULLISH, DirectionBias.BEARISH):
            same_dir = [
                p
                for p in active
                if getattr(p, "direction", "BULLISH").upper() == plan.direction.value
                and p.strategy_type != "IRON_CONDOR"
            ]
            if len(same_dir) >= self.cfg.risk.max_same_direction_positions:
                reasons.append(
                    f"Max same-direction positions reached for {plan.direction.value} ({len(same_dir)} >= {self.cfg.risk.max_same_direction_positions})"
                )

        # 8. Liquidity & price sanity
        if abs(plan.entry_limit_price) <= self.cfg.risk.min_option_mid_price:
            reasons.append(
                f"Entry option mid/limit ${abs(plan.entry_limit_price):.2f} <= min ${self.cfg.risk.min_option_mid_price:.2f}"
            )
        max_spread = (
            self.cfg.risk.max_single_leg_spread_pct
            if plan.strategy_type.is_single_leg
            else self.cfg.risk.max_combo_spread_pct
        )
        if plan.combo_spread_pct > max_spread:
            reasons.append(
                f"Option bid-ask spread {plan.combo_spread_pct:.2f}% exceeds cap {max_spread:.2f}%"
            )

        # 9. Position sizing: min(1% equity, $250 USD cap)
        allowed_risk_usd = round(
            min(
                max(account_usd.net_liq_usd, 0.0) * self.cfg.risk.max_risk_pct_per_trade,
                self.cfg.risk.max_risk_usd_per_trade,
            ),
            2,
        )
        qty = (
            int(math.floor(allowed_risk_usd / plan.max_loss_per_contract_usd))
            if plan.max_loss_per_contract_usd > 0
            else 0
        )
        if qty < 1:
            reasons.append(
                f"Per-contract max risk ${plan.max_loss_per_contract_usd:.2f} exceeds allowed risk budget ${allowed_risk_usd:.2f} (qty=0)"
            )

        total_risk = round(qty * plan.max_loss_per_contract_usd, 2)
        if account_usd.available_funds_usd > 0 and total_risk > account_usd.available_funds_usd:
            reasons.append(
                f"Required max risk ${total_risk:.2f} exceeds available funds ${account_usd.available_funds_usd:.2f}"
            )

        approved = len(reasons) == 0 and qty >= 1
        return RiskDecision(
            approved=approved,
            quantity=qty if approved else 0,
            allowed_risk_usd=allowed_risk_usd,
            total_max_risk_usd=total_risk if approved else 0.0,
            reasons=reasons,
        )
