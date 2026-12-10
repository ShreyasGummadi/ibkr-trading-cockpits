"""IBKR Options Daytrader package."""

__version__ = "0.2.0"

from .config import TradingConfig, load_config
from .models import (
    AccountMetricsUSD,
    Bar,
    CatalystEvent,
    CatalystSummary,
    DailyRiskStats,
    DecisionLogEntry,
    DirectionBias,
    ExecutionMode,
    IndicatorSnapshot,
    OptionContractQuote,
    OptionLegSpec,
    PortfolioGreeks,
    RiskDecision,
    SetupType,
    StrategyOrderPlan,
    StrategyType,
    TrackedPosition,
    WatchlistCandidate,
)

__all__ = [
    "__version__",
    "TradingConfig",
    "load_config",
    "AccountMetricsUSD",
    "Bar",
    "CatalystEvent",
    "CatalystSummary",
    "DailyRiskStats",
    "DecisionLogEntry",
    "DirectionBias",
    "ExecutionMode",
    "IndicatorSnapshot",
    "OptionContractQuote",
    "OptionLegSpec",
    "PortfolioGreeks",
    "RiskDecision",
    "SetupType",
    "StrategyOrderPlan",
    "StrategyType",
    "TrackedPosition",
    "WatchlistCandidate",
]
