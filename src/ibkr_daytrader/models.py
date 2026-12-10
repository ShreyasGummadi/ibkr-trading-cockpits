"""Core data models and enums for the IBKR Options Daytrader."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class ExecutionMode(str, Enum):
    PAPER_AUTO = "paper_auto"
    LIVE_CONFIRM = "live_confirm"
    LIVE_AUTO = "live_auto"


class StrategyType(str, Enum):
    LONG_CALL = "LONG_CALL"
    LONG_PUT = "LONG_PUT"
    BULL_CALL_DEBIT_SPREAD = "BULL_CALL_DEBIT_SPREAD"
    BEAR_PUT_DEBIT_SPREAD = "BEAR_PUT_DEBIT_SPREAD"
    BULL_PUT_CREDIT_SPREAD = "BULL_PUT_CREDIT_SPREAD"
    BEAR_CALL_CREDIT_SPREAD = "BEAR_CALL_CREDIT_SPREAD"
    IRON_CONDOR = "IRON_CONDOR"

    @property
    def is_credit(self) -> bool:
        return self in {
            StrategyType.BULL_PUT_CREDIT_SPREAD,
            StrategyType.BEAR_CALL_CREDIT_SPREAD,
            StrategyType.IRON_CONDOR,
        }

    @property
    def is_single_leg(self) -> bool:
        return self in {StrategyType.LONG_CALL, StrategyType.LONG_PUT}

    @property
    def is_debit_spread(self) -> bool:
        return self in {
            StrategyType.BULL_CALL_DEBIT_SPREAD,
            StrategyType.BEAR_PUT_DEBIT_SPREAD,
        }


class SetupType(str, Enum):
    NEWS_ORB_BREAKOUT = "NEWS_ORB_BREAKOUT"
    VWAP_EMA_PULLBACK = "VWAP_EMA_PULLBACK"
    INDEX_RANGE_HIGH_IV = "INDEX_RANGE_HIGH_IV"


class DirectionBias(str, Enum):
    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    NEUTRAL = "NEUTRAL"


@dataclass(slots=True)
class Bar:
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(slots=True)
class IndicatorSnapshot:
    symbol: str
    timestamp: datetime
    last_price: float
    vwap: float
    ema9: float
    ema21: float
    rsi14: float
    atr14: float
    adx14: float
    rvol: float
    orb5_high: float
    orb5_low: float
    orb15_high: float
    orb15_low: float
    session_high: float
    session_low: float


@dataclass(slots=True)
class CatalystEvent:
    symbol: str
    headline: str
    source: str
    published_at: datetime
    url: str = ""
    sentiment_score: float = 0.0  # -1.0 bearish to +1.0 bullish


@dataclass(slots=True)
class CatalystSummary:
    symbol: str
    score: float  # 0.0 to 10.0
    bias: DirectionBias
    top_headline: str
    event_count: int
    events: list[CatalystEvent] = field(default_factory=list)


@dataclass(slots=True)
class WatchlistCandidate:
    symbol: str
    pinned: bool
    last_price: float
    gap_pct: float
    rvol: float
    catalyst_score: float
    catalyst_bias: DirectionBias
    top_headline: str
    option_spread_pct: float
    atm_open_interest: int
    option_volume: int
    composite_score: float


@dataclass(slots=True)
class OptionContractQuote:
    symbol: str
    con_id: int
    expiry: str  # YYYYMMDD
    strike: float
    right: str  # 'C' or 'P'
    bid: float
    ask: float
    last: float
    delta: float
    gamma: float
    theta: float
    vega: float
    implied_vol: float
    open_interest: int = 0
    volume: int = 0
    multiplier: int = 100
    exchange: str = "SMART"

    @property
    def mid(self) -> float:
        if self.bid > 0 and self.ask > 0:
            return round((self.bid + self.ask) / 2.0, 4)
        if self.last > 0:
            return self.last
        return max(self.bid, self.ask, 0.0)

    @property
    def spread_abs(self) -> float:
        if self.bid > 0 and self.ask >= self.bid:
            return round(self.ask - self.bid, 4)
        return 0.0

    @property
    def spread_pct(self) -> float:
        mid = self.mid
        if mid <= 0:
            return 100.0
        return round((self.spread_abs / mid) * 100.0, 2)


@dataclass(slots=True)
class OptionLegSpec:
    con_id: int
    symbol: str
    expiry: str  # YYYYMMDD
    strike: float
    right: str  # 'C' or 'P'
    action: str  # 'BUY' or 'SELL'
    ratio: int = 1
    bid: float = 0.0
    ask: float = 0.0
    mid: float = 0.0
    delta: float = 0.0
    implied_vol: float = 0.0
    open_interest: int = 0
    volume: int = 0
    multiplier: int = 100
    exchange: str = "SMART"


@dataclass(slots=True)
class StrategyOrderPlan:
    symbol: str
    setup_type: SetupType
    strategy_type: StrategyType
    direction: DirectionBias
    expiry: str  # YYYYMMDD
    dte: int
    legs: list[OptionLegSpec]
    entry_limit_price: float  # Positive for debit, negative for credit on BAG BUY convention
    is_credit: bool
    max_loss_per_contract_usd: float
    max_profit_per_contract_usd: float
    stop_loss_price: float  # Underlying option mark for single leg, or exit target debit
    take_profit_price: float
    iv_rank: float
    underlying_price: float
    rationale: str
    created_at: datetime
    combo_spread_pct: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class AccountMetricsUSD:
    account_id: str
    base_currency: str
    fx_cad_to_usd: float
    net_liq_usd: float
    available_funds_usd: float
    buying_power_usd: float
    account_type: str = "MARGIN"


@dataclass(slots=True)
class DailyRiskStats:
    trade_date: str  # YYYY-MM-DD (America/New_York)
    realized_pnl_usd: float = 0.0
    unrealized_pnl_usd: float = 0.0
    consecutive_losses: int = 0
    trades_today: int = 0
    wins_today: int = 0
    losses_today: int = 0
    halted: bool = False
    halt_reason: str = ""

    @property
    def total_daily_pnl_usd(self) -> float:
        return self.realized_pnl_usd + self.unrealized_pnl_usd


@dataclass(slots=True)
class RiskDecision:
    approved: bool
    quantity: int
    allowed_risk_usd: float
    total_max_risk_usd: float
    reasons: list[str] = field(default_factory=list)


@dataclass(slots=True)
class PortfolioGreeks:
    net_delta: float = 0.0
    spy_beta_weighted_delta_usd: float = 0.0
    net_gamma: float = 0.0
    net_theta_per_day_usd: float = 0.0
    net_theta_per_hour_usd: float = 0.0
    net_vega_usd: float = 0.0


@dataclass(slots=True)
class DecisionLogEntry:
    decision_id: str
    ts_et: datetime
    symbol: str
    origin: str  # AUTO or MANUAL
    setup_type: str
    strategy_type: str
    direction: str
    approved: bool
    quantity: int
    allowed_risk_usd: float
    total_max_risk_usd: float
    reasons: list[str] = field(default_factory=list)
    rationale: str = ""
    catalyst_score: float = 0.0
    catalyst_headline: str = ""
    iv_rank: float = 0.0
    dte: int = 0
    expiry: str = ""
    entry_limit_price: float = 0.0


@dataclass(slots=True)
class TrackedPosition:
    position_id: str
    symbol: str
    setup_type: str
    strategy_type: str
    expiry: str
    dte: int
    quantity: int
    entry_price: float  # Positive for debit paid, negative for credit collected (per share)
    is_credit: bool
    max_loss_usd: float
    max_profit_usd: float
    stop_loss_price: float
    take_profit_price: float
    opened_at: datetime
    legs: list[OptionLegSpec]
    status: str = "OPEN"  # STAGED, WORKING, PARTIAL, OPEN, CLOSING, CLOSED
    peak_pnl_pct: float = 0.0
    trailing_active: bool = False
    trailing_stop_pnl_pct: float = 0.0
    broker_order_id: int | None = None
    close_price: float | None = None
    realized_pnl_usd: float | None = None
    closed_at: datetime | None = None
    close_reason: str = ""
    # v0.2 Attribution, Execution Realism & Diagnostics
    origin: str = "AUTO"  # AUTO or MANUAL
    direction: str = "BULLISH"
    rationale: str = ""
    thesis_note: str = ""
    catalyst_score: float = 0.0
    catalyst_bias: str = "NEUTRAL"
    catalyst_headline: str = ""
    catalyst_source: str = ""
    catalyst_url: str = ""
    catalyst_events_json: str = "[]"
    underlying_entry_price: float = 0.0
    iv_rank: float = 0.0
    iv_percentile: float = 0.0
    iv_hv_ratio: float = 1.0
    indicators_json: str = "{}"
    entry_bars_json: str = "[]"
    initial_quantity: int = 0
    scaled_out: bool = False
    auto_manage_exits: bool = True
    submitted_mid_price: float = 0.0
    avg_fill_price: float | None = None
    entry_slippage_usd: float = 0.0
    exit_slippage_usd: float = 0.0
    commission_usd: float = 0.0
    gross_pnl_usd: float | None = None
    last_mark_price: float | None = None
    unrealized_pnl_usd: float = 0.0
    mae_pct: float = 0.0
    mfe_pct: float = 0.0
    post_exit_15m_price: float | None = None
    post_exit_30m_price: float | None = None
    review_tags_json: str = "[]"
    review_note: str = ""
