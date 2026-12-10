"""TOML configuration loader and port/safety validation."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from datetime import time
from pathlib import Path

from .models import ExecutionMode

PAPER_PORTS = {7497, 4002}
LIVE_PORTS = {7496, 4001}


def _parse_hhmm(value: str) -> time:
    parts = value.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid HH:MM time string: {value!r}")
    return time(hour=int(parts[0]), minute=int(parts[1]))


@dataclass(slots=True)
class ModeConfig:
    execution_mode: ExecutionMode = ExecutionMode.PAPER_AUTO
    allow_live_auto: bool = False
    allow_delayed_paper_testing: bool = False


@dataclass(slots=True)
class IBKRConfig:
    host: str = "127.0.0.1"
    connection_target: str = "auto"
    tws_paper_port: int = 7497
    gateway_paper_port: int = 4002
    tws_live_port: int = 7496
    gateway_live_port: int = 4001
    client_id: int = 17
    dashboard_client_id: int = 18
    connect_timeout_sec: float = 8.0
    account_id: str = ""
    fallback_cad_to_usd: float = 0.72
    use_adaptive_algo: bool = True

    def candidate_ports(self, mode: ExecutionMode) -> list[int]:
        """Return ordered candidate ports strictly isolated by paper vs live mode."""
        if mode == ExecutionMode.PAPER_AUTO:
            if self.connection_target == "tws":
                ports = [self.tws_paper_port]
            elif self.connection_target == "gateway":
                ports = [self.gateway_paper_port]
            else:
                ports = [self.gateway_paper_port, self.tws_paper_port]
            for port in ports:
                if port in LIVE_PORTS:
                    raise ValueError(
                        f"Safety violation: live port {port} cannot be used in paper_auto mode"
                    )
            return ports

        # LIVE_CONFIRM or LIVE_AUTO
        if self.connection_target == "tws":
            ports = [self.tws_live_port]
        elif self.connection_target == "gateway":
            ports = [self.gateway_live_port]
        else:
            ports = [self.gateway_live_port, self.tws_live_port]
        for port in ports:
            if port in PAPER_PORTS:
                raise ValueError(
                    f"Port configuration error: paper port {port} used in live mode {mode.value}"
                )
        return ports


@dataclass(slots=True)
class SessionConfig:
    timezone: str = "America/New_York"
    premarket_scan_time: str = "09:15"
    entry_start_time: str = "09:35"
    entry_cutoff_time: str = "15:30"
    index_range_start_time: str = "10:30"
    index_range_cutoff_time: str = "14:30"
    eod_flatten_time: str = "15:50"
    eod_audit_time: str = "15:55"
    session_end_time: str = "16:00"
    scan_interval_sec: int = 60
    watchlist_refresh_sec: int = 900
    monitor_interval_sec: int = 3

    def time_of(self, attr: str) -> time:
        return _parse_hhmm(getattr(self, attr))


@dataclass(slots=True)
class WatchlistConfig:
    pinned_symbols: list[str] = field(default_factory=lambda: ["SPY", "QQQ"])
    max_total_symbols: int = 12
    min_underlying_price: float = 20.0
    min_rvol: float = 1.5
    min_gap_pct: float = 1.5
    max_option_spread_pct: float = 2.5
    max_sub2_option_spread_abs: float = 0.10
    min_option_open_interest: int = 1000
    min_option_volume: int = 500
    universe_path: str = "config/sp500_nasdaq100_universe.json"


@dataclass(slots=True)
class DTEConfig:
    index_symbols: list[str] = field(default_factory=lambda: ["SPY", "QQQ"])
    index_min_dte: int = 1
    index_max_dte: int = 4
    allow_index_0dte_before_et: str = "13:00"
    stock_min_dte: int = 5
    stock_max_dte: int = 14


@dataclass(slots=True)
class StrategyConfig:
    high_iv_rank_threshold: float = 50.0
    index_range_min_iv_rank: float = 45.0
    index_range_max_adx: float = 20.0
    trend_min_adx: float = 22.0
    pullback_atr_mult: float = 0.25
    long_option_delta_min: float = 0.45
    long_option_delta_max: float = 0.60
    debit_spread_long_delta: float = 0.50
    debit_spread_short_delta: float = 0.28
    credit_spread_short_delta: float = 0.22
    credit_spread_wing_width_spy_qqq: float = 3.0
    iron_condor_short_delta: float = 0.20
    iron_condor_wing_width_spy_qqq: float = 3.0


@dataclass(slots=True)
class RiskConfig:
    max_risk_pct_per_trade: float = 0.01
    max_risk_usd_per_trade: float = 250.0
    max_daily_loss_pct: float = 0.025
    max_consecutive_losses: int = 3
    max_open_positions: int = 3
    max_positions_per_symbol: int = 1
    max_same_direction_positions: int = 2
    estimated_commission_per_leg_usd: float = 0.70
    max_single_leg_spread_pct: float = 2.5
    max_combo_spread_pct: float = 4.0
    min_option_mid_price: float = 0.15
    macro_blackout_minutes: int = 15


@dataclass(slots=True)
class ExitConfig:
    long_stop_loss_pct: float = 0.28
    long_trail_activation_pct: float = 0.35
    long_trail_retrace_pct: float = 0.12
    long_stagnant_minutes: int = 45
    long_stagnant_band_pct: float = 0.10
    debit_spread_stop_loss_pct: float = 0.45
    debit_spread_take_profit_max_pct: float = 0.65
    credit_take_profit_pct: float = 0.50
    credit_stop_loss_credit_mult: float = 2.0
    enable_partial_scale_out: bool = True
    scale_out_fraction: float = 0.50


@dataclass(slots=True)
class NewsConfig:
    finnhub_env_var: str = "FINNHUB_API_KEY"
    rss_feeds: list[str] = field(default_factory=list)
    macro_event_timestamps: list[str] = field(default_factory=list)


@dataclass(slots=True)
class StorageConfig:
    db_path: str = "logs/trading_journal.db"
    jsonl_path: str = "logs/trades.jsonl"
    audit_dir: str = "logs/audits"


@dataclass(slots=True)
class DashboardConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    sse_interval_sec: int = 2
    demo_db_path: str = "logs/demo_journal.db"


@dataclass(slots=True)
class AlertsConfig:
    enable_browser_chime: bool = True
    enable_macos_notifications: bool = False
    webhook_url: str = ""


@dataclass(slots=True)
class TradingConfig:
    workspace_root: Path
    mode: ModeConfig = field(default_factory=ModeConfig)
    ibkr: IBKRConfig = field(default_factory=IBKRConfig)
    session: SessionConfig = field(default_factory=SessionConfig)
    watchlist: WatchlistConfig = field(default_factory=WatchlistConfig)
    dte: DTEConfig = field(default_factory=DTEConfig)
    strategies: StrategyConfig = field(default_factory=StrategyConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)
    exits: ExitConfig = field(default_factory=ExitConfig)
    news: NewsConfig = field(default_factory=NewsConfig)
    storage: StorageConfig = field(default_factory=StorageConfig)
    dashboard: DashboardConfig = field(default_factory=DashboardConfig)
    alerts: AlertsConfig = field(default_factory=AlertsConfig)

    def resolve_path(self, rel_or_abs: str) -> Path:
        p = Path(rel_or_abs)
        return p if p.is_absolute() else (self.workspace_root / p)

    def validate(self) -> None:
        if (
            self.mode.execution_mode == ExecutionMode.LIVE_AUTO
            and not self.mode.allow_live_auto
        ):
            raise ValueError(
                "execution_mode='live_auto' requires allow_live_auto=true in [mode]"
            )
        self.ibkr.candidate_ports(self.mode.execution_mode)


def default_workspace_root() -> Path:
    # src/ibkr_daytrader/config.py -> workspace root is 2 parents up from src/
    return Path(__file__).resolve().parents[2]


def load_config(config_path: str | Path | None = None) -> TradingConfig:
    root = default_workspace_root()
    path = Path(config_path) if config_path else (root / "config" / "trading_config.toml")
    if not path.exists():
        cfg = TradingConfig(workspace_root=root)
        cfg.validate()
        return cfg

    with path.open("rb") as f:
        raw = tomllib.load(f)

    mode_raw = raw.get("mode", {})
    mode_cfg = ModeConfig(
        execution_mode=ExecutionMode(mode_raw.get("execution_mode", "paper_auto")),
        allow_live_auto=bool(mode_raw.get("allow_live_auto", False)),
        allow_delayed_paper_testing=bool(
            mode_raw.get("allow_delayed_paper_testing", False)
        ),
    )

    ibkr_cfg = IBKRConfig(**raw.get("ibkr", {}))
    session_cfg = SessionConfig(**raw.get("session", {}))
    watchlist_cfg = WatchlistConfig(**raw.get("watchlist", {}))
    dte_cfg = DTEConfig(**raw.get("dte", {}))
    strategy_cfg = StrategyConfig(**raw.get("strategies", {}))
    risk_cfg = RiskConfig(**raw.get("risk", {}))
    exit_cfg = ExitConfig(**raw.get("exits", {}))
    news_cfg = NewsConfig(**raw.get("news", {}))
    storage_cfg = StorageConfig(**raw.get("storage", {}))
    dashboard_cfg = DashboardConfig(**raw.get("dashboard", {}))
    alerts_cfg = AlertsConfig(**raw.get("alerts", {}))

    cfg = TradingConfig(
        workspace_root=root,
        mode=mode_cfg,
        ibkr=ibkr_cfg,
        session=session_cfg,
        watchlist=watchlist_cfg,
        dte=dte_cfg,
        strategies=strategy_cfg,
        risk=risk_cfg,
        exits=exit_cfg,
        news=news_cfg,
        storage=storage_cfg,
        dashboard=dashboard_cfg,
        alerts=alerts_cfg,
    )
    cfg.validate()
    return cfg
