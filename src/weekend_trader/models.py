"""Dataclasses shared across the Weekend Futures & 24/7 Crypto Lab."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

# Venue identifiers
IBKR_FUTURES = "IBKR_FUTURES"
IBKR_PAXOS = "IBKR_PAXOS"
LOCAL_CRYPTO_SIM = "LOCAL_CRYPTO_SIM"
PRACTICE_TAPE = "PRACTICE_TAPE"
VENUES = (IBKR_FUTURES, IBKR_PAXOS, LOCAL_CRYPTO_SIM, PRACTICE_TAPE)

VENUE_LABELS = {
    IBKR_FUTURES: "IBKR PAPER · GLOBEX",
    IBKR_PAXOS: "IBKR PAPER · PAXOS",
    LOCAL_CRYPTO_SIM: "LOCAL PAPER · LIVE FEED",
    PRACTICE_TAPE: "PRACTICE TAPE",
}

SETUP_SQUEEZE = "SQUEEZE_BREAKOUT"
SETUP_PULLBACK = "TREND_PULLBACK"
SETUP_RANGE = "RANGE_REVERSION"
SETUPS = (SETUP_SQUEEZE, SETUP_PULLBACK, SETUP_RANGE)
SETUP_LABELS = {
    SETUP_SQUEEZE: "Squeeze Breakout",
    SETUP_PULLBACK: "Trend Pullback (VWAP / 9-21 EMA)",
    SETUP_RANGE: "Range RSI / Bollinger Reversion",
    "MANUAL": "Manual",
}


@dataclass(slots=True)
class InstrumentSpec:
    symbol: str
    asset_class: str  # FUTURE | CRYPTO
    exchange: str
    multiplier: float
    min_tick: float
    qty_step: float = 1.0
    initial_margin_usd: float = 0.0
    maintenance_margin_usd: float = 0.0
    fee_per_side_usd: float = 0.0
    paxos_supported: bool = False
    coinbase_product: str = ""
    kraken_pair: str = ""
    description: str = ""

    @property
    def is_future(self) -> bool:
        return self.asset_class == "FUTURE"

    @property
    def tick_value_usd(self) -> float:
        return self.min_tick * self.multiplier

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["tick_value_usd"] = self.tick_value_usd
        return d


@dataclass(slots=True)
class Bar:
    ts: datetime  # tz-aware
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "t": int(self.ts.timestamp()),
            "o": self.open,
            "h": self.high,
            "l": self.low,
            "c": self.close,
            "v": self.volume,
        }

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "Bar":
        from datetime import UTC

        return Bar(
            ts=datetime.fromtimestamp(int(d["t"]), tz=UTC),
            open=float(d["o"]),
            high=float(d["h"]),
            low=float(d["l"]),
            close=float(d["c"]),
            volume=float(d.get("v", 0.0)),
        )


@dataclass(slots=True)
class Quote:
    symbol: str
    bid: float
    ask: float
    last: float
    bid_size: float = 0.0
    ask_size: float = 0.0
    source: str = ""
    stale: bool = False
    ts: float = 0.0  # epoch seconds

    @property
    def mid(self) -> float:
        if self.bid > 0 and self.ask > 0:
            return (self.bid + self.ask) / 2.0
        return self.last

    @property
    def spread(self) -> float:
        if self.bid > 0 and self.ask > 0:
            return max(self.ask - self.bid, 0.0)
        return 0.0

    @property
    def imbalance(self) -> float:
        """Top-of-book imbalance in [-1, 1]; positive = bid-heavy (buy pressure)."""
        tot = self.bid_size + self.ask_size
        if tot <= 0:
            return 0.0
        return (self.bid_size - self.ask_size) / tot

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "bid": self.bid,
            "ask": self.ask,
            "last": self.last,
            "mid": self.mid,
            "spread": self.spread,
            "bid_size": self.bid_size,
            "ask_size": self.ask_size,
            "imbalance": round(self.imbalance, 3),
            "source": self.source,
            "stale": self.stale,
            "ts": self.ts,
        }


@dataclass(slots=True)
class ResolvedFutureContract:
    root: str
    local_symbol: str
    con_id: int
    expiry: str
    exchange: str
    multiplier: float
    min_tick: float
    vol20: float
    next_local_symbol: str = ""
    next_vol20: float = 0.0
    rolled_ahead: bool = False
    days_to_expiry: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SessionLevels:
    ref_close: float | None = None  # last close at/before most recent 17:00 ET halt (CME gap anchor)
    gap_pct: float | None = None
    globex_open: float | None = None
    asia_high: float | None = None
    asia_low: float | None = None
    london_high: float | None = None
    london_low: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class IndicatorSnapshot:
    last: float = 0.0
    ema9: float = 0.0
    ema21: float = 0.0
    rsi14: float = 50.0
    atr14: float = 0.0
    adx14: float = 0.0
    rvol: float = 1.0
    vwap: float = 0.0
    vwap_sd: float = 0.0
    bb_mid: float = 0.0
    bb_upper: float = 0.0
    bb_lower: float = 0.0
    bb_width: float = 0.0
    bb_width_prev: float = 0.0
    squeeze_recent: bool = False
    donchian_high: float = 0.0
    donchian_low: float = 0.0
    mtf_bias: str = "NEUTRAL"  # LONG | SHORT | NEUTRAL (15m)

    def to_dict(self) -> dict[str, Any]:
        return {k: (round(v, 6) if isinstance(v, float) else v) for k, v in asdict(self).items()}


@dataclass(slots=True)
class SignalCondition:
    name: str
    passed: bool
    current_value: str
    target_value: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SignalAnatomy:
    setup: str
    symbol: str
    direction: str  # LONG | SHORT
    mode: str
    conditions: list[SignalCondition] = field(default_factory=list)

    @property
    def triggered(self) -> bool:
        return bool(self.conditions) and all(c.passed for c in self.conditions)

    @property
    def score(self) -> str:
        return f"{sum(1 for c in self.conditions if c.passed)}/{len(self.conditions)}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "setup": self.setup,
            "label": SETUP_LABELS.get(self.setup, self.setup),
            "symbol": self.symbol,
            "direction": self.direction,
            "mode": self.mode,
            "triggered": self.triggered,
            "score": self.score,
            "conditions": [c.to_dict() for c in self.conditions],
        }


@dataclass(slots=True)
class Signal:
    symbol: str
    setup: str
    direction: str
    entry_price: float
    stop_price: float
    target_price: float
    bar_ts: int
    rationale: str
    anatomy: SignalAnatomy
    snapshot: IndicatorSnapshot

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "setup": self.setup,
            "direction": self.direction,
            "entry_price": self.entry_price,
            "stop_price": self.stop_price,
            "target_price": self.target_price,
            "bar_ts": self.bar_ts,
            "rationale": self.rationale,
            "anatomy": self.anatomy.to_dict(),
        }


@dataclass(slots=True)
class ExposurePreview:
    symbol: str
    venue: str
    side: str
    quantity: float
    entry_price: float
    stop_price: float
    target_price: float
    notional_usd: float = 0.0
    effective_leverage: float = 0.0
    initial_margin_usd: float = 0.0
    maintenance_margin_usd: float = 0.0
    liquidation_price: float | None = None
    risk_usd: float = 0.0
    reward_usd: float = 0.0
    round_trip_fee_usd: float = 0.0
    fee_drag_pct_of_1r: float = 0.0
    fee_warning: bool = False
    reward_r: float = 0.0
    ticks_to_stop: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {k: (round(v, 6) if isinstance(v, float) else v) for k, v in asdict(self).items()}


@dataclass(slots=True)
class OrderRequest:
    symbol: str
    side: str  # LONG | SHORT
    origin: str = "MANUAL"  # MANUAL | AUTO
    setup: str = "MANUAL"
    order_type: str = "MARKET"  # MARKET | LIMIT
    limit_price: float | None = None
    stop_price: float | None = None
    target_price: float | None = None
    stop_mode: str = "ATR"  # TICKS | PCT | ATR | PRICE
    stop_value: float = 1.2
    target_r: float = 2.0
    quantity: float | None = None  # None/0 -> auto-size from risk budget
    leverage: float = 1.0
    maker: bool = False
    thesis_note: str = ""
    rationale: str = ""
    anatomy_json: str = "{}"


@dataclass(slots=True)
class RiskDecision:
    approved: bool
    quantity: float
    allowed_risk_usd: float
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    preview: ExposurePreview | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "approved": self.approved,
            "quantity": self.quantity,
            "allowed_risk_usd": self.allowed_risk_usd,
            "reasons": self.reasons,
            "warnings": self.warnings,
            "preview": self.preview.to_dict() if self.preview else None,
        }


@dataclass(slots=True)
class WeekendPosition:
    position_id: str
    symbol: str
    asset_class: str
    venue: str
    side: str  # LONG | SHORT
    quantity: float
    entry_price: float
    stop_price: float
    target_price: float
    opened_at: datetime
    origin: str = "MANUAL"
    setup: str = "MANUAL"
    status: str = "OPEN"  # WORKING | OPEN | CLOSED | REJECTED
    leverage: float = 1.0
    multiplier: float = 1.0
    initial_quantity: float = 0.0
    initial_stop_price: float = 0.0
    initial_risk_usd: float = 0.0
    local_symbol: str = ""
    con_id: int = 0
    parent_order_id: int = 0
    stop_order_id: int = 0
    target_order_id: int = 0
    fees_usd: float = 0.0
    last_price: float = 0.0
    unrealized_pnl_usd: float = 0.0
    mae_r: float = 0.0
    mfe_r: float = 0.0
    close_price: float | None = None
    closed_at: datetime | None = None
    close_reason: str = ""
    gross_pnl_usd: float | None = None
    realized_pnl_usd: float | None = None
    realized_r: float | None = None
    partial_realized_usd: float = 0.0
    scaled_out: bool = False
    rationale: str = ""
    thesis_note: str = ""
    anatomy_json: str = "{}"
    entry_context_json: str = "{}"
    entry_bars_json: str = "[]"
    coach_grade: str = ""
    coach_score: float = 0.0
    coach_tips_json: str = "[]"
    epoch: int = 1

    @property
    def direction_sign(self) -> int:
        return 1 if self.side == "LONG" else -1

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["opened_at"] = self.opened_at.isoformat()
        d["closed_at"] = self.closed_at.isoformat() if self.closed_at else None
        d["venue_label"] = VENUE_LABELS.get(self.venue, self.venue)
        d["setup_label"] = SETUP_LABELS.get(self.setup, self.setup)
        return d

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "WeekendPosition":
        data = dict(d)
        data.pop("venue_label", None)
        data.pop("setup_label", None)
        data["opened_at"] = datetime.fromisoformat(data["opened_at"])
        if data.get("closed_at"):
            data["closed_at"] = datetime.fromisoformat(data["closed_at"])
        allowed = set(WeekendPosition.__dataclass_fields__.keys())
        return WeekendPosition(**{k: v for k, v in data.items() if k in allowed})

    def to_json(self) -> str:
        return json.dumps(self.to_dict())


@dataclass(slots=True)
class LeadLagSnapshot:
    leader: str
    follower: str
    leader_change_15m_pct: float
    follower_change_15m_pct: float
    correlation: float
    lagged_correlation: float
    bias: str  # LONG | SHORT | NEUTRAL
    note: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
