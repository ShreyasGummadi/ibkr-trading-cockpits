"""Isolated --demo journal seeder & simulated IBKR broker adapter for Sunday testing."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from .config import TradingConfig
from .journal import TradeJournal
from .models import (
    AccountMetricsUSD,
    Bar,
    CatalystSummary,
    DecisionLogEntry,
    DirectionBias,
    OptionContractQuote,
    OptionLegSpec,
    RiskDecision,
    SetupType,
    StrategyOrderPlan,
    StrategyType,
    TrackedPosition,
    WatchlistCandidate,
)
from .pricing import bs_price_and_greeks
from .replay import ReplayParams, SessionReplayEngine
from .scanner import offline_demo_watchlist
from .strategy_engine import select_valid_expirations

ET_TZ = ZoneInfo("America/New_York")


def _demo_bars(spot_base: float, bull: bool = True) -> list[dict]:
    out = []
    px = spot_base - (1.8 if bull else -1.8)
    start = datetime(2026, 12, 4, 9, 30, tzinfo=ET_TZ)
    for i in range(18):
        ts = start + timedelta(minutes=5 * i)
        step = (0.14 if bull else -0.14) if i >= 3 else (0.04 if bull else -0.04)
        o = px
        c = px + step
        out.append(
            {
                "t": ts.strftime("%H:%M"),
                "o": round(o, 2),
                "h": round(max(o, c) + 0.16, 2),
                "l": round(min(o, c) - 0.14, 2),
                "c": round(c, 2),
                "v": 115000 if i != 3 else 245000,
            }
        )
        px = c
    return out


def seed_demo_journal(journal: TradeJournal, force_reset: bool = False) -> None:
    """Populate isolated logs/demo_journal.db with realistic 7-strategy multi-day attribution data."""
    if not force_reset and journal.get_all_positions():
        return

    now = datetime.now(ET_TZ).replace(hour=11, minute=40, second=0, microsecond=0)
    today = now.date()

    def _dt(days_ago: int, h: int, m: int) -> datetime:
        d = today - timedelta(days=days_ago)
        return datetime.combine(d, time(h, m), tzinfo=ET_TZ)

    def _exp(days_ahead: int) -> str:
        return (today + timedelta(days=days_ahead)).strftime("%Y%m%d")

    sample_positions: list[TrackedPosition] = [
        # 1. Closed AUTO Long Call Winner (NVDA News ORB)
        TrackedPosition(
            position_id="DEMO-NVDA-01",
            symbol="NVDA",
            setup_type=SetupType.NEWS_ORB_BREAKOUT.value,
            strategy_type=StrategyType.LONG_CALL.value,
            expiry=_exp(7),
            dte=7,
            quantity=1,
            initial_quantity=1,
            entry_price=2.15,
            submitted_mid_price=2.15,
            avg_fill_price=2.16,
            is_credit=False,
            max_loss_usd=215.0,
            max_profit_usd=430.0,
            stop_loss_price=1.55,
            take_profit_price=3.28,
            opened_at=_dt(4, 9, 45),
            closed_at=_dt(4, 10, 32),
            close_price=3.02,
            gross_pnl_usd=87.0,
            commission_usd=1.40,
            realized_pnl_usd=85.60,
            close_reason="Trailing profit stop hit (PnL +40.5%, peak +52.5%)",
            status="CLOSED",
            origin="AUTO",
            direction="BULLISH",
            rationale="ORB breakout above 143.10 & VWAP 142.40 (RVOL 2.45x, Catalyst 8.4)",
            catalyst_score=8.4,
            catalyst_bias="BULLISH",
            catalyst_headline="NVDA raises Q4 data-center GPU guidance on hyperscaler demand",
            catalyst_source="Finnhub:Reuters",
            catalyst_url="https://finance.yahoo.com/quote/NVDA",
            catalyst_events_json=json.dumps([
                {"headline": "NVDA raises Q4 data-center GPU guidance on hyperscaler demand", "source": "Reuters", "url": "https://finance.yahoo.com/quote/NVDA"},
                {"headline": "Major cloud providers accelerate Blackwell cluster orders", "source": "CNBC", "url": "https://www.cnbc.com"},
            ]),
            underlying_entry_price=143.40,
            iv_rank=36.0,
            iv_percentile=38.0,
            iv_hv_ratio=1.08,
            indicators_json=json.dumps({"vwap": 142.40, "orb5_high": 142.85, "orb15_high": 143.10, "ema9": 142.95, "ema21": 142.20, "rsi14": 64.2, "adx14": 29.4, "rvol": 2.45}),
            entry_bars_json=json.dumps(_demo_bars(143.4, True)),
            mae_pct=-0.06,
            mfe_pct=0.525,
            post_exit_15m_price=2.88,
            post_exit_30m_price=2.74,
            review_tags_json=json.dumps(["A+ Setup", "News Aligned"]),
            review_note="Clean ORB + volume confirmation; trailing stop protected peak nicely.",
            legs=[OptionLegSpec(con_id=7001, symbol="NVDA", expiry=_exp(7), strike=144.0, right="C", action="BUY", mid=2.15, delta=0.52, implied_vol=0.41)],
        ),
        # 2. Closed AUTO Bear Put Debit Spread Winner (TSLA High IV)
        TrackedPosition(
            position_id="DEMO-TSLA-02",
            symbol="TSLA",
            setup_type=SetupType.NEWS_ORB_BREAKOUT.value,
            strategy_type=StrategyType.BEAR_PUT_DEBIT_SPREAD.value,
            expiry=_exp(7),
            dte=7,
            quantity=1,
            initial_quantity=1,
            entry_price=1.80,
            submitted_mid_price=1.80,
            avg_fill_price=1.81,
            is_credit=False,
            max_loss_usd=180.0,
            max_profit_usd=320.0,
            stop_loss_price=0.99,
            take_profit_price=3.88,
            opened_at=_dt(3, 9, 50),
            closed_at=_dt(3, 11, 18),
            close_price=2.95,
            gross_pnl_usd=115.0,
            commission_usd=2.80,
            realized_pnl_usd=112.20,
            close_reason="Debit Spread Take-Profit target ($2.95)",
            status="CLOSED",
            origin="AUTO",
            direction="BEARISH",
            rationale="ORB breakdown below 371.20 & VWAP 372.50 | High IVR (64.0%) -> Debit Spread",
            catalyst_score=7.6,
            catalyst_bias="BEARISH",
            catalyst_headline="TSLA faces European margin warning following delivery price cuts",
            catalyst_source="RSS:CNBC",
            catalyst_url="https://www.cnbc.com",
            underlying_entry_price=370.40,
            iv_rank=64.0,
            iv_percentile=68.0,
            iv_hv_ratio=1.24,
            indicators_json=json.dumps({"vwap": 372.50, "orb5_low": 371.40, "orb15_low": 371.20, "ema9": 371.10, "ema21": 372.40, "rsi14": 34.5, "adx14": 27.8, "rvol": 1.98}),
            entry_bars_json=json.dumps(_demo_bars(370.4, False)),
            mae_pct=-0.09,
            mfe_pct=0.66,
            post_exit_15m_price=2.82,
            post_exit_30m_price=2.70,
            review_tags_json=json.dumps(["A+ Setup", "IVR Spread Selection"]),
            legs=[
                OptionLegSpec(con_id=7002, symbol="TSLA", expiry=_exp(7), strike=370.0, right="P", action="BUY", mid=5.40, delta=-0.50, implied_vol=0.55),
                OptionLegSpec(con_id=7003, symbol="TSLA", expiry=_exp(7), strike=365.0, right="P", action="SELL", mid=3.60, delta=-0.29, implied_vol=0.54),
            ],
        ),
        # 3. Closed AUTO SPY Iron Condor Winner (Setup 3 Range High-IV)
        TrackedPosition(
            position_id="DEMO-SPY-03",
            symbol="SPY",
            setup_type=SetupType.INDEX_RANGE_HIGH_IV.value,
            strategy_type=StrategyType.IRON_CONDOR.value,
            expiry=_exp(2),
            dte=2,
            quantity=1,
            initial_quantity=1,
            entry_price=-0.96,
            submitted_mid_price=-0.96,
            avg_fill_price=-0.96,
            is_credit=True,
            max_loss_usd=204.0,
            max_profit_usd=96.0,
            stop_loss_price=1.92,
            take_profit_price=0.48,
            opened_at=_dt(2, 10, 45),
            closed_at=_dt(2, 14, 15),
            close_price=0.44,
            gross_pnl_usd=52.0,
            commission_usd=5.60,
            realized_pnl_usd=46.40,
            close_reason="Credit Spread 50% Profit Target ($0.44)",
            status="CLOSED",
            origin="AUTO",
            direction="NEUTRAL",
            rationale="SPY range-bound high-IV regime (ADX 15.2, IVR 54.0%, RSI 51.0)",
            catalyst_score=2.4,
            catalyst_bias="NEUTRAL",
            catalyst_headline="US equities consolidate ahead of Treasury auction",
            catalyst_source="RSS:Yahoo",
            underlying_entry_price=601.50,
            iv_rank=54.0,
            iv_percentile=56.0,
            iv_hv_ratio=1.18,
            indicators_json=json.dumps({"vwap": 601.40, "orb5_high": 602.10, "orb5_low": 600.90, "ema9": 601.45, "ema21": 601.48, "rsi14": 51.0, "adx14": 15.2, "rvol": 0.94}),
            entry_bars_json=json.dumps(_demo_bars(601.5, True)),
            mae_pct=-0.12,
            mfe_pct=0.54,
            post_exit_15m_price=0.47,
            post_exit_30m_price=0.50,
            review_tags_json=json.dumps(["Range Regime", "50% Credit Target"]),
            legs=[
                OptionLegSpec(con_id=7004, symbol="SPY", expiry=_exp(2), strike=597.0, right="P", action="SELL", mid=0.82, delta=-0.20, implied_vol=0.24),
                OptionLegSpec(con_id=7005, symbol="SPY", expiry=_exp(2), strike=594.0, right="P", action="BUY", mid=0.36, delta=-0.10, implied_vol=0.25),
                OptionLegSpec(con_id=7006, symbol="SPY", expiry=_exp(2), strike=606.0, right="C", action="SELL", mid=0.84, delta=0.20, implied_vol=0.23),
                OptionLegSpec(con_id=7007, symbol="SPY", expiry=_exp(2), strike=609.0, right="C", action="BUY", mid=0.34, delta=0.10, implied_vol=0.23),
            ],
        ),
        # 4. Closed AUTO Long Put Loss (45m Theta Time-Stop saved capital)
        TrackedPosition(
            position_id="DEMO-META-04",
            symbol="META",
            setup_type=SetupType.VWAP_EMA_PULLBACK.value,
            strategy_type=StrategyType.LONG_PUT.value,
            expiry=_exp(8),
            dte=8,
            quantity=1,
            initial_quantity=1,
            entry_price=2.40,
            submitted_mid_price=2.40,
            avg_fill_price=2.42,
            is_credit=False,
            max_loss_usd=240.0,
            max_profit_usd=480.0,
            stop_loss_price=1.73,
            take_profit_price=3.66,
            opened_at=_dt(2, 11, 20),
            closed_at=_dt(2, 12, 6),
            close_price=2.24,
            gross_pnl_usd=-18.0,
            commission_usd=1.40,
            realized_pnl_usd=-19.40,
            close_reason="45m Theta Time-Stop (46m held, stagnant PnL -6.7%)",
            status="CLOSED",
            origin="AUTO",
            direction="BEARISH",
            rationale="Downtrend pullback to VWAP/EMA9 (ADX 24.5, ATR tol 0.85)",
            catalyst_score=3.1,
            catalyst_bias="NEUTRAL",
            catalyst_headline="META digital ad spend commentary mixed in midday note",
            catalyst_source="RSS:Yahoo",
            underlying_entry_price=592.10,
            iv_rank=32.0,
            indicators_json=json.dumps({"vwap": 592.40, "ema9": 592.05, "ema21": 593.10, "rsi14": 44.0, "adx14": 24.5, "rvol": 1.15}),
            entry_bars_json=json.dumps(_demo_bars(592.1, False)),
            mae_pct=-0.11,
            mfe_pct=0.06,
            post_exit_15m_price=1.95,
            post_exit_30m_price=1.78,
            review_tags_json=json.dumps(["Theta Stop Saved Capital"]),
            legs=[OptionLegSpec(con_id=7008, symbol="META", expiry=_exp(8), strike=592.0, right="P", action="BUY", mid=2.40, delta=-0.50, implied_vol=0.33)],
        ),
        # 5. Closed MANUAL Bull Call Debit Spread (User Thesis)
        TrackedPosition(
            position_id="DEMO-PLTR-05",
            symbol="PLTR",
            setup_type=SetupType.NEWS_ORB_BREAKOUT.value,
            strategy_type=StrategyType.BULL_CALL_DEBIT_SPREAD.value,
            expiry=_exp(9),
            dte=9,
            quantity=2,
            initial_quantity=2,
            entry_price=1.10,
            submitted_mid_price=1.10,
            avg_fill_price=1.10,
            is_credit=False,
            max_loss_usd=220.0,
            max_profit_usd=380.0,
            stop_loss_price=0.61,
            take_profit_price=2.34,
            opened_at=_dt(1, 10, 12),
            closed_at=_dt(1, 13, 40),
            close_price=1.78,
            gross_pnl_usd=136.0,
            commission_usd=5.60,
            realized_pnl_usd=130.40,
            close_reason="Manual Close @ Mid via Cockpit",
            status="CLOSED",
            origin="MANUAL",
            direction="BULLISH",
            rationale="Manual cockpit order — Bull Call Debit Spread",
            thesis_note="Defense AI contract gap-and-go holding above VWAP; capped high IV with 72/75 call vertical.",
            catalyst_score=7.9,
            catalyst_bias="BULLISH",
            catalyst_headline="PLTR wins $480M defense AI platform expansion",
            catalyst_source="Finnhub:Benzinga",
            underlying_entry_price=72.40,
            iv_rank=59.0,
            indicators_json=json.dumps({"vwap": 71.85, "orb5_high": 72.10, "ema9": 72.20, "ema21": 71.60, "rsi14": 66.5, "adx14": 31.2, "rvol": 2.75}),
            entry_bars_json=json.dumps(_demo_bars(72.4, True)),
            mae_pct=-0.05,
            mfe_pct=0.68,
            post_exit_15m_price=1.82,
            post_exit_30m_price=1.71,
            review_tags_json=json.dumps(["Manual Thesis", "A+ Setup"]),
            legs=[
                OptionLegSpec(con_id=7009, symbol="PLTR", expiry=_exp(9), strike=72.0, right="C", action="BUY", mid=2.35, delta=0.52, implied_vol=0.62),
                OptionLegSpec(con_id=7010, symbol="PLTR", expiry=_exp(9), strike=75.0, right="C", action="SELL", mid=1.25, delta=0.30, implied_vol=0.60),
            ],
        ),
        # 6. Closed AUTO QQQ Bull Put Credit Spread
        TrackedPosition(
            position_id="DEMO-QQQ-06",
            symbol="QQQ",
            setup_type=SetupType.INDEX_RANGE_HIGH_IV.value,
            strategy_type=StrategyType.BULL_PUT_CREDIT_SPREAD.value,
            expiry=_exp(2),
            dte=2,
            quantity=1,
            initial_quantity=1,
            entry_price=-0.78,
            submitted_mid_price=-0.78,
            avg_fill_price=-0.78,
            is_credit=True,
            max_loss_usd=222.0,
            max_profit_usd=78.0,
            stop_loss_price=1.56,
            take_profit_price=0.39,
            opened_at=_dt(1, 11, 5),
            closed_at=_dt(1, 14, 50),
            close_price=0.36,
            gross_pnl_usd=42.0,
            commission_usd=2.80,
            realized_pnl_usd=39.20,
            close_reason="Credit Spread 50% Profit Target ($0.36)",
            status="CLOSED",
            origin="AUTO",
            direction="BULLISH",
            rationale="QQQ oversold range support high-IV (ADX 17.8, IVR 48.5%)",
            catalyst_score=4.5,
            catalyst_bias="BULLISH",
            catalyst_headline="Mega-cap semis stabilize at morning VWAP support",
            catalyst_source="RSS:Yahoo",
            underlying_entry_price=520.20,
            iv_rank=48.5,
            indicators_json=json.dumps({"vwap": 520.40, "rsi14": 38.2, "adx14": 17.8, "rvol": 1.12}),
            entry_bars_json=json.dumps(_demo_bars(520.2, True)),
            mae_pct=-0.14,
            mfe_pct=0.54,
            post_exit_15m_price=0.38,
            post_exit_30m_price=0.33,
            legs=[
                OptionLegSpec(con_id=7011, symbol="QQQ", expiry=_exp(2), strike=516.0, right="P", action="SELL", mid=1.42, delta=-0.22, implied_vol=0.25),
                OptionLegSpec(con_id=7012, symbol="QQQ", expiry=_exp(2), strike=513.0, right="P", action="BUY", mid=0.64, delta=-0.12, implied_vol=0.26),
            ],
        ),
        # 7. Closed AUTO SPY Bear Call Credit Spread (Hard Stop Loss example)
        TrackedPosition(
            position_id="DEMO-SPY-07",
            symbol="SPY",
            setup_type=SetupType.INDEX_RANGE_HIGH_IV.value,
            strategy_type=StrategyType.BEAR_CALL_CREDIT_SPREAD.value,
            expiry=_exp(2),
            dte=2,
            quantity=1,
            initial_quantity=1,
            entry_price=-0.72,
            submitted_mid_price=-0.72,
            avg_fill_price=-0.72,
            is_credit=True,
            max_loss_usd=228.0,
            max_profit_usd=72.0,
            stop_loss_price=1.44,
            take_profit_price=0.36,
            opened_at=_dt(0, 10, 35),
            closed_at=_dt(0, 11, 22),
            close_price=1.46,
            gross_pnl_usd=-74.0,
            commission_usd=2.80,
            realized_pnl_usd=-76.80,
            close_reason="Credit Spread 2.0x Credit Stop-Loss ($1.46)",
            status="CLOSED",
            origin="AUTO",
            direction="BEARISH",
            rationale="SPY overbought range resistance high-IV (ADX 18.4, IVR 47.0%)",
            catalyst_score=2.1,
            catalyst_bias="NEUTRAL",
            catalyst_headline="Treasury yields dip, lifting index futures into midday",
            catalyst_source="RSS:CNBC",
            underlying_entry_price=601.20,
            iv_rank=47.0,
            indicators_json=json.dumps({"vwap": 600.80, "rsi14": 63.1, "adx14": 18.4, "rvol": 1.05}),
            entry_bars_json=json.dumps(_demo_bars(601.2, True)),
            mae_pct=-1.03,
            mfe_pct=0.08,
            post_exit_15m_price=1.62,
            post_exit_30m_price=1.70,
            review_tags_json=json.dumps(["Stop Respected"]),
            legs=[
                OptionLegSpec(con_id=7013, symbol="SPY", expiry=_exp(2), strike=605.0, right="C", action="SELL", mid=1.34, delta=0.22, implied_vol=0.22),
                OptionLegSpec(con_id=7014, symbol="SPY", expiry=_exp(2), strike=608.0, right="C", action="BUY", mid=0.62, delta=0.11, implied_vol=0.22),
            ],
        ),
        # 8. ACTIVE OPEN Position (SPY x2 Long Call — ready for Scale 50% or Move B/E!)
        TrackedPosition(
            position_id="DEMO-SPY-OPEN",
            symbol="SPY",
            setup_type=SetupType.VWAP_EMA_PULLBACK.value,
            strategy_type=StrategyType.LONG_CALL.value,
            expiry=_exp(2),
            dte=2,
            quantity=2,
            initial_quantity=2,
            entry_price=1.18,
            submitted_mid_price=1.18,
            avg_fill_price=1.18,
            is_credit=False,
            max_loss_usd=236.0,
            max_profit_usd=472.0,
            stop_loss_price=0.85,
            take_profit_price=1.80,
            opened_at=_dt(0, 11, 25),
            status="OPEN",
            origin="AUTO",
            direction="BULLISH",
            rationale="Uptrend pullback to VWAP/EMA9 (ADX 26.4, ATR tol 0.22)",
            catalyst_score=6.2,
            catalyst_bias="BULLISH",
            catalyst_headline="SPY holds VWAP higher low as tech breadth expands",
            catalyst_source="RSS:Yahoo",
            underlying_entry_price=602.10,
            iv_rank=34.0,
            indicators_json=json.dumps({"vwap": 602.05, "orb5_high": 601.40, "orb15_high": 601.70, "ema9": 602.15, "ema21": 601.60, "rsi14": 58.4, "adx14": 26.4, "rvol": 1.62}),
            entry_bars_json=json.dumps(_demo_bars(602.1, True)),
            last_mark_price=1.46,
            unrealized_pnl_usd=56.0,
            mae_pct=-0.04,
            mfe_pct=0.24,
            commission_usd=1.40,
            legs=[OptionLegSpec(con_id=7015, symbol="SPY", expiry=_exp(2), strike=603.0, right="C", action="BUY", bid=1.44, ask=1.48, mid=1.46, delta=0.53, implied_vol=0.22)],
        ),
        # 9. ACTIVE STAGED Position (QQQ awaiting live_confirm approval)
        TrackedPosition(
            position_id="DEMO-QQQ-STAGED",
            symbol="QQQ",
            setup_type=SetupType.NEWS_ORB_BREAKOUT.value,
            strategy_type=StrategyType.BULL_CALL_DEBIT_SPREAD.value,
            expiry=_exp(2),
            dte=2,
            quantity=1,
            initial_quantity=1,
            entry_price=1.42,
            submitted_mid_price=1.42,
            is_credit=False,
            max_loss_usd=142.0,
            max_profit_usd=158.0,
            stop_loss_price=0.78,
            take_profit_price=2.45,
            opened_at=_dt(0, 11, 36),
            status="STAGED",
            origin="AUTO",
            direction="BULLISH",
            rationale="QQQ ORB breakout above 521.40 & VWAP 520.90 (RVOL 1.72x)",
            catalyst_score=5.8,
            catalyst_bias="BULLISH",
            catalyst_headline="Nasdaq-100 semis extend breakout on cloud capex outlook",
            catalyst_source="Finnhub:MarketWatch",
            underlying_entry_price=521.80,
            iv_rank=52.0,
            indicators_json=json.dumps({"vwap": 520.90, "orb5_high": 521.20, "orb15_high": 521.40, "ema9": 521.55, "ema21": 520.95, "rsi14": 63.0, "adx14": 25.1, "rvol": 1.72}),
            entry_bars_json=json.dumps(_demo_bars(521.8, True)),
            last_mark_price=1.42,
            legs=[
                OptionLegSpec(con_id=7016, symbol="QQQ", expiry=_exp(2), strike=522.0, right="C", action="BUY", bid=2.98, ask=3.04, mid=3.01, delta=0.51, implied_vol=0.24),
                OptionLegSpec(con_id=7017, symbol="QQQ", expiry=_exp(2), strike=525.0, right="C", action="SELL", bid=1.56, ask=1.62, mid=1.59, delta=0.30, implied_vol=0.23),
            ],
        ),
    ]

    for p in sample_positions:
        journal.upsert_position(p)

    # Seed Watchlist Snapshot
    journal.record_watchlist_snapshot(offline_demo_watchlist(), ts_et=now)

    # Seed RiskGate Decision Log (Taken + Blocked)
    decisions = [
        DecisionLogEntry("DEC-DEMO-01", _dt(0, 11, 25), "SPY", "AUTO", "VWAP_EMA_PULLBACK", "LONG_CALL", "BULLISH", True, 2, 250.0, 236.0, [], "Uptrend pullback to VWAP/EMA9 (ADX 26.4)", 6.2, "SPY holds VWAP higher low", 34.0, 2, _exp(2), 1.18),
        DecisionLogEntry("DEC-DEMO-02", _dt(0, 11, 28), "AMD", "AUTO", "NEWS_ORB_BREAKOUT", "LONG_CALL", "BULLISH", False, 0, 250.0, 0.0, ["Option bid-ask spread 3.80% exceeds cap 2.50%"], "ORB breakout above 141.20 (RVOL 2.05x)", 6.8, "AMD announces enterprise AI partnership", 42.0, 7, _exp(7), 2.10),
        DecisionLogEntry("DEC-DEMO-03", _dt(0, 11, 32), "AAPL", "AUTO", "NEWS_ORB_BREAKOUT", "LONG_CALL", "BULLISH", False, 0, 250.0, 0.0, ["0DTE is strictly banned on single-name stock AAPL"], "Test 0DTE single stock block", 4.1, "AAPL supply chain note", 29.0, 0, _exp(0), 1.45),
        DecisionLogEntry("DEC-DEMO-04", _dt(0, 11, 34), "META", "AUTO", "VWAP_EMA_PULLBACK", "LONG_CALL", "BULLISH", False, 0, 250.0, 0.0, ["Max same-direction positions reached for BULLISH (2 >= 2)"], "Uptrend pullback to EMA9", 3.5, "Ad pricing check", 35.0, 7, _exp(7), 2.10),
        DecisionLogEntry("DEC-DEMO-05", _dt(0, 11, 36), "QQQ", "AUTO", "NEWS_ORB_BREAKOUT", "BULL_CALL_DEBIT_SPREAD", "BULLISH", True, 1, 250.0, 142.0, [], "QQQ ORB breakout | High IVR -> Debit Spread", 5.8, "Nasdaq-100 semis extend breakout", 52.0, 2, _exp(2), 1.42),
    ]
    for d in decisions:
        journal.record_decision(d)


class DemoBrokerAdapter:
    """Simulated IBKR broker for --demo mode: option chains, fills, adjustments & replay."""

    def __init__(self, cfg: TradingConfig, journal: TradeJournal) -> None:
        self.cfg = cfg
        self.journal = journal
        self.connected_port = 4002

    def get_account_metrics_usd(self) -> AccountMetricsUSD:
        stats = self.journal.get_daily_stats()
        base_usd = 35000.0 + stats.realized_pnl_usd
        return AccountMetricsUSD(
            account_id="DU0000000-DEMO",
            base_currency="CAD",
            fx_cad_to_usd=self.cfg.ibkr.fallback_cad_to_usd,
            net_liq_usd=round(base_usd, 2),
            available_funds_usd=round(base_usd * 0.88, 2),
            buying_power_usd=round(base_usd * 2.0, 2),
            account_type="MARGIN",
        )

    def get_chain_snapshot(self, symbol: str) -> dict:
        sym = symbol.upper()
        now_et = datetime.now(ET_TZ)
        is_idx = sym in {s.upper() for s in self.cfg.dte.index_symbols}
        base_map = {
            "SPY": 602.45,
            "QQQ": 521.80,
            "NVDA": 144.20,
            "AMD": 141.60,
            "TSLA": 368.90,
            "PLTR": 72.40,
            "AAPL": 236.50,
            "MSFT": 438.10,
            "META": 594.30,
        }
        spot = base_map.get(sym, 185.0)
        iv = 0.22 if is_idx else 0.38
        iv_rank = 48.0 if is_idx else 41.0
        cand_exps = [
            (now_et.date() + timedelta(days=d)).strftime("%Y%m%d")
            for d in range(0, 15)
        ]
        # Allow morning demo preview if called after 13:00 on Sunday by including 1-4 DTE
        valid = select_valid_expirations(sym, cand_exps, now_et, self.cfg)
        if not valid and is_idx:
            valid = [((now_et.date() + timedelta(days=2)).strftime("%Y%m%d"), 2)]
        elif not valid:
            valid = [((now_et.date() + timedelta(days=7)).strftime("%Y%m%d"), 7)]

        expirations = [{"expiry": e, "dte": d} for e, d in valid[:4]]
        step = 1.0 if spot < 200 else 2.0
        center = round(spot / step) * step

        chains_by_exp: dict[str, list[dict]] = {}
        for exp, dte in valid[:4]:
            t_y = max(float(dte), 0.35) / 365.0
            rows = []
            for idx in range(-6, 7):
                k = round(center + idx * step, 2)
                for r_i, right in enumerate(("C", "P")):
                    bs = bs_price_and_greeks(spot, k, t_y, iv, right)
                    spr = max(0.01, round(bs.price * 0.008, 2))
                    rows.append(
                        {
                            "con_id": 910000 + abs(hash(f"{sym}{exp}{k}{right}")) % 80000,
                            "symbol": sym,
                            "expiry": exp,
                            "strike": k,
                            "right": right,
                            "bid": max(0.01, round(bs.price - spr, 2)),
                            "ask": round(bs.price + spr, 2),
                            "mid": round(bs.price, 2),
                            "delta": bs.delta,
                            "gamma": bs.gamma,
                            "theta": bs.theta,
                            "vega": bs.vega,
                            "implied_vol": iv,
                            "open_interest": 12400 - abs(idx) * 800,
                            "volume": 4200 - abs(idx) * 300,
                        }
                    )
            chains_by_exp[exp] = rows

        return {
            "symbol": sym,
            "spot": spot,
            "iv": iv,
            "iv_rank": iv_rank,
            "expirations": expirations,
            "chains": chains_by_exp,
        }

    def execute_simulated_manual(
        self,
        plan: StrategyOrderPlan,
        decision: RiskDecision,
        thesis_note: str,
        auto_manage_exits: bool,
    ) -> TrackedPosition:
        now = datetime.now(ET_TZ)
        pos_id = f"DEMO-MAN-{plan.symbol}-{uuid.uuid4().hex[:5]}"
        comm = round(len(plan.legs) * decision.quantity * self.cfg.risk.estimated_commission_per_leg_usd, 2)
        pos = TrackedPosition(
            position_id=pos_id,
            symbol=plan.symbol,
            setup_type=plan.setup_type.value,
            strategy_type=plan.strategy_type.value,
            expiry=plan.expiry,
            dte=plan.dte,
            quantity=decision.quantity,
            initial_quantity=decision.quantity,
            entry_price=round(plan.entry_limit_price, 2),
            submitted_mid_price=round(plan.entry_limit_price, 2),
            avg_fill_price=round(plan.entry_limit_price, 2),
            is_credit=plan.is_credit,
            max_loss_usd=decision.total_max_risk_usd,
            max_profit_usd=round(plan.max_profit_per_contract_usd * decision.quantity, 2),
            stop_loss_price=round(plan.stop_loss_price, 2),
            take_profit_price=round(plan.take_profit_price, 2),
            opened_at=now,
            legs=plan.legs,
            status="OPEN",
            origin="MANUAL",
            direction=plan.direction.value,
            rationale=plan.rationale,
            thesis_note=thesis_note,
            underlying_entry_price=plan.underlying_price,
            iv_rank=plan.iv_rank,
            auto_manage_exits=auto_manage_exits,
            commission_usd=comm,
            last_mark_price=round(abs(plan.entry_limit_price), 2),
            unrealized_pnl_usd=0.0,
            entry_bars_json=json.dumps(_demo_bars(plan.underlying_price, plan.direction != DirectionBias.BEARISH)),
        )
        self.journal.upsert_position(pos)
        return pos

    def run_replay(self, params: ReplayParams) -> dict:
        return SessionReplayEngine(self.cfg).run_replay(params)
