"""Intraday 5-minute Session Replay & Strategy Simulator powered by PricingEngine."""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .config import TradingConfig
from .models import (
    AccountMetricsUSD,
    Bar,
    CatalystSummary,
    DailyRiskStats,
    DirectionBias,
    OptionContractQuote,
    StrategyType,
    TrackedPosition,
)
from .pricing import bs_price_and_greeks
from .risk_gate import RiskGate
from .strategy_engine import StrategyEngine
from .trading_daemon import evaluate_position_exit

ET_TZ = ZoneInfo("America/New_York")


@dataclass(slots=True)
class ReplayParams:
    symbol: str = "SPY"
    days: int = 5
    iv_rank_override: float | None = None
    long_stop_loss_pct: float | None = None
    long_trail_activation_pct: float | None = None
    long_stagnant_minutes: int | None = None
    slippage_bps: float = 15.0  # simulated half-spread slippage per fill


def generate_synthetic_5m_sessions(
    symbol: str, days: int = 5, base_dt: datetime | None = None
) -> list[list[Bar]]:
    """Generate deterministic multi-day 5m RTH sessions covering trend, ORB, and range days."""
    ref = (base_dt or datetime(2026, 12, 4, 9, 30, tzinfo=ET_TZ)).date()
    sym = symbol.upper()
    start_px = 600.0 if sym == "SPY" else (520.0 if sym == "QQQ" else 142.0)

    sessions: list[list[Bar]] = []
    for d in range(days):
        day_date = ref - timedelta(days=(days - 1 - d))
        # Ensure weekday for realistic date labels
        while day_date.weekday() >= 5:
            day_date -= timedelta(days=1)
        start_ts = datetime.combine(day_date, time(9, 30), tzinfo=ET_TZ)
        bars: list[Bar] = []
        px = start_px + (d - days // 2) * 1.4
        regime = d % 3  # 0: bullish ORB trend, 1: range-bound chop, 2: bearish breakdown

        for i in range(78):  # 09:30 to 15:55 (78 x 5m bars)
            ts = start_ts + timedelta(minutes=5 * i)
            if i < 3:
                delta = 0.08 if regime != 2 else -0.08
                vol = 95000.0
            elif regime == 0:
                # Bullish ORB breakout + morning pullback
                if 3 <= i <= 7:
                    delta = 0.55 if i == 3 else 0.25
                    vol = 220000.0
                elif 14 <= i <= 18:
                    delta = -0.18
                    vol = 120000.0
                elif i < 40:
                    delta = 0.14
                    vol = 135000.0
                else:
                    delta = 0.04 * math.sin(i * 0.4)
                    vol = 90000.0
            elif regime == 1:
                # Range-bound day ideal for SPY/QQQ high-IV Iron Condor / Credit Spread
                delta = 0.22 * math.sin(i * 0.55)
                vol = 82000.0
            else:
                # Bearish ORB breakdown
                if 3 <= i <= 7:
                    delta = -0.60 if i == 3 else -0.26
                    vol = 230000.0
                elif i < 36:
                    delta = -0.13
                    vol = 140000.0
                else:
                    delta = 0.05 * math.cos(i * 0.35)
                    vol = 95000.0

            o = px
            c = max(10.0, px + delta)
            h = max(o, c) + 0.18
            l = min(o, c) - 0.18
            bars.append(
                Bar(
                    timestamp=ts,
                    open=round(o, 2),
                    high=round(h, 2),
                    low=round(l, 2),
                    close=round(c, 2),
                    volume=vol,
                )
            )
            px = c
        sessions.append(bars)
    return sessions


def synthesize_option_chain_for_bar(
    symbol: str,
    spot: float,
    now_et: datetime,
    iv: float,
    is_index: bool,
) -> list[OptionContractQuote]:
    """Synthesize liquid SMART option chain quotes & Greeks around spot using Black-Scholes."""
    dte = 1 if is_index else 7
    exp = (now_et.date() + timedelta(days=dte)).strftime("%Y%m%d")
    t_years = max(float(dte), 0.35) / 365.0
    step = 1.0 if (spot < 200 or is_index) else 2.0
    center = round(spot / step) * step

    quotes: list[OptionContractQuote] = []
    for idx in range(-10, 11):
        k = round(center + idx * step, 2)
        for r_idx, right in enumerate(("C", "P")):
            bs = bs_price_and_greeks(spot, k, t_years, iv, right)
            half_spr = 0.01 if is_index else max(0.01, round(bs.price * 0.005, 2))
            quotes.append(
                OptionContractQuote(
                    symbol=symbol.upper(),
                    con_id=800000 + (idx + 15) * 10 + r_idx,
                    expiry=exp,
                    strike=k,
                    right=right,
                    bid=max(0.01, round(bs.price - half_spr, 2)),
                    ask=round(bs.price + half_spr, 2),
                    last=round(bs.price, 2),
                    delta=bs.delta,
                    gamma=bs.gamma,
                    theta=bs.theta,
                    vega=bs.vega,
                    implied_vol=iv,
                    open_interest=8500,
                    volume=3200,
                )
            )
    return quotes


class SessionReplayEngine:
    """Replays multi-day 5m sessions bar-by-bar through StrategyEngine, RiskGate, and exits."""

    def __init__(self, cfg: TradingConfig) -> None:
        self.base_cfg = cfg

    def run_replay(
        self,
        params: ReplayParams,
        sessions: list[list[Bar]] | None = None,
    ) -> dict[str, Any]:
        cfg = copy.deepcopy(self.base_cfg)
        if params.long_stop_loss_pct is not None:
            cfg.exits.long_stop_loss_pct = params.long_stop_loss_pct
        if params.long_trail_activation_pct is not None:
            cfg.exits.long_trail_activation_pct = params.long_trail_activation_pct
        if params.long_stagnant_minutes is not None:
            cfg.exits.long_stagnant_minutes = params.long_stagnant_minutes

        sym = params.symbol.upper()
        is_index = sym in {s.upper() for s in cfg.dte.index_symbols}
        all_sessions = sessions or generate_synthetic_5m_sessions(sym, days=params.days)
        strategy = StrategyEngine(cfg)
        gate = RiskGate(cfg)
        acct = AccountMetricsUSD(
            account_id="REPLAY-SIM",
            base_currency="USD",
            fx_cad_to_usd=1.0,
            net_liq_usd=35000.0,
            available_funds_usd=30000.0,
            buying_power_usd=60000.0,
            account_type="MARGIN",
        )

        trades_out: list[dict[str, Any]] = []
        equity_curve: list[dict[str, Any]] = []
        cum_net = 0.0
        peak_eq = 0.0
        max_dd = 0.0
        gross_win = 0.0
        gross_loss = 0.0
        total_comm = 0.0

        for day_idx, day_bars in enumerate(all_sessions):
            if len(day_bars) < 12:
                continue
            date_key = day_bars[0].timestamp.strftime("%Y-%m-%d")
            stats = DailyRiskStats(trade_date=date_key)
            open_pos: list[TrackedPosition] = []
            # Alternate IV regimes across days unless overridden
            day_iv = 0.34 if (day_idx % 3 == 1) else 0.22
            iv_rank = (
                params.iv_rank_override
                if params.iv_rank_override is not None
                else (62.0 if day_idx % 3 == 1 else 36.0)
            )
            cat_bias = (
                DirectionBias.BULLISH
                if day_idx % 3 == 0
                else (DirectionBias.BEARISH if day_idx % 3 == 2 else DirectionBias.NEUTRAL)
            )
            cat = CatalystSummary(
                symbol=sym,
                score=7.4 if day_idx % 3 != 1 else 2.5,
                bias=cat_bias,
                top_headline=f"Replay {sym} session #{day_idx + 1}",
                event_count=2,
            )

            for bar_idx in range(3, len(day_bars)):
                window = day_bars[: bar_idx + 1]
                cur_bar = window[-1]
                now_et = cur_bar.timestamp
                spot = cur_bar.close

                # 1. Monitor open replay positions
                still_open: list[TrackedPosition] = []
                for pos in open_pos:
                    elapsed_days = max(0.0, (now_et - pos.opened_at).total_seconds() / 86400.0)
                    t_rem = max(0.25, float(pos.dte) - elapsed_days) / 365.0
                    mark = 0.0
                    for leg in pos.legs:
                        q = bs_price_and_greeks(spot, leg.strike, t_rem, day_iv, leg.right)
                        if len(pos.legs) == 1:
                            mark = q.price
                        elif pos.is_credit:
                            mark += q.price if leg.action == "SELL" else -q.price
                        else:
                            mark += q.price if leg.action == "BUY" else -q.price
                    mark = round(max(0.01, mark), 2)
                    exit_reason = evaluate_position_exit(pos, mark, now_et, cfg)
                    if exit_reason:
                        slip_px = mark * (params.slippage_bps / 10000.0)
                        exit_fill = round(
                            max(0.01, mark + slip_px if pos.is_credit else mark - slip_px), 2
                        )
                        pnl_sh = (
                            abs(pos.entry_price) - exit_fill
                            if pos.is_credit
                            else exit_fill - pos.entry_price
                        )
                        gross = round(pnl_sh * 100.0 * pos.quantity, 2)
                        comm = round(
                            2.0 * len(pos.legs) * pos.quantity * cfg.risk.estimated_commission_per_leg_usd,
                            2,
                        )
                        net = round(gross - comm, 2)
                        total_comm += comm
                        cum_net = round(cum_net + net, 2)
                        peak_eq = max(peak_eq, cum_net)
                        dd = round(cum_net - peak_eq, 2)
                        max_dd = min(max_dd, dd)

                        stats.realized_pnl_usd = round(stats.realized_pnl_usd + net, 2)
                        stats.trades_today += 1
                        if net > 0:
                            stats.wins_today += 1
                            stats.consecutive_losses = 0
                            gross_win += net
                        elif net < 0:
                            stats.losses_today += 1
                            stats.consecutive_losses += 1
                            gross_loss += abs(net)

                        trades_out.append(
                            {
                                "date": date_key,
                                "symbol": sym,
                                "setup_type": pos.setup_type,
                                "strategy_type": pos.strategy_type,
                                "opened_at": pos.opened_at.strftime("%H:%M"),
                                "closed_at": now_et.strftime("%H:%M"),
                                "qty": pos.quantity,
                                "entry_price": pos.entry_price,
                                "exit_price": exit_fill,
                                "commission_usd": comm,
                                "net_pnl_usd": net,
                                "reason": exit_reason,
                            }
                        )
                        equity_curve.append(
                            {"ts": now_et.isoformat(), "equity_usd": cum_net, "drawdown_usd": dd}
                        )
                    else:
                        still_open.append(pos)
                open_pos = still_open

                # 2. Check new entry signals if flat on symbol
                if open_pos:
                    continue
                quotes = synthesize_option_chain_for_bar(sym, spot, now_et, day_iv, is_index)
                plan = strategy.build_plan(
                    sym, window, quotes, iv_rank=iv_rank, catalyst=cat, now_et=now_et
                )
                if not plan:
                    continue
                decision = gate.evaluate(plan, acct, stats, open_pos, now_et=now_et)
                if not decision.approved:
                    continue

                entry_px = round(plan.entry_limit_price, 2)
                pos = TrackedPosition(
                    position_id=f"RPL-{sym}-{day_idx}-{bar_idx}",
                    symbol=sym,
                    setup_type=plan.setup_type.value,
                    strategy_type=plan.strategy_type.value,
                    expiry=plan.expiry,
                    dte=plan.dte,
                    quantity=decision.quantity,
                    initial_quantity=decision.quantity,
                    entry_price=entry_px,
                    is_credit=plan.is_credit,
                    max_loss_usd=decision.total_max_risk_usd,
                    max_profit_usd=round(plan.max_profit_per_contract_usd * decision.quantity, 2),
                    stop_loss_price=plan.stop_loss_price,
                    take_profit_price=plan.take_profit_price,
                    opened_at=now_et,
                    legs=plan.legs,
                    status="OPEN",
                    direction=plan.direction.value,
                    rationale=plan.rationale,
                )
                open_pos.append(pos)

        n_trades = len(trades_out)
        wins = sum(1 for t in trades_out if t["net_pnl_usd"] > 0)
        losses = sum(1 for t in trades_out if t["net_pnl_usd"] < 0)
        pf = round(gross_win / gross_loss, 2) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)
        return {
            "symbol": sym,
            "days": len(all_sessions),
            "total_trades": n_trades,
            "wins": wins,
            "losses": losses,
            "win_rate_pct": round((wins / n_trades) * 100.0, 1) if n_trades else 0.0,
            "net_pnl_usd": round(cum_net, 2),
            "commissions_usd": round(total_comm, 2),
            "profit_factor": pf,
            "max_drawdown_usd": round(max_dd, 2),
            "equity_curve": equity_curve,
            "trades": trades_out,
        }
