"""TOML loader for the Weekend Lab with strict paper-port isolation."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from datetime import time
from pathlib import Path

from .models import InstrumentSpec

PAPER_PORTS = {7497, 4002}
LIVE_PORTS = {7496, 4001}
SETUP_MODES = {"AUTO", "SIGNAL_ONLY", "OFF"}


def parse_hhmm(value: str) -> time:
    hh, mm = value.strip().split(":")
    return time(int(hh), int(mm))


@dataclass(slots=True)
class ModeConfig:
    execution_mode: str = "paper_auto"
    allow_live_auto: bool = False
    crypto_execution_target: str = "ibkr_paxos_hybrid"
    enable_mtf_15m_filter: bool = True
    daily_maintenance_flatten: bool = False
    enable_practice_tape_when_closed: bool = True
    auto_bot_enabled: bool = True


@dataclass(slots=True)
class IBKRConfig:
    host: str = "127.0.0.1"
    connection_target: str = "auto"
    tws_paper_port: int = 7497
    gateway_paper_port: int = 4002
    client_id: int = 27
    cockpit_client_id: int = 28
    cli_client_id: int = 29
    connect_timeout_sec: float = 8.0
    account_id: str = ""

    def candidate_ports(self) -> list[int]:
        if self.connection_target == "tws":
            ports = [self.tws_paper_port]
        elif self.connection_target == "gateway":
            ports = [self.gateway_paper_port]
        else:
            ports = [self.tws_paper_port, self.gateway_paper_port]
        for p in ports:
            if p in LIVE_PORTS or p not in PAPER_PORTS:
                raise ValueError(f"Weekend Lab refuses non-paper IBKR port {p}")
        return ports


@dataclass(slots=True)
class BankrollConfig:
    virtual_bankroll_usd: float = 10000.0
    max_risk_pct_per_trade: float = 0.01
    max_risk_usd_per_trade: float = 100.0
    max_session_drawdown_pct: float = 0.03
    max_session_drawdown_usd: float = 300.0
    max_open_positions: int = 3
    max_auto_positions: int = 2
    max_same_direction_positions: int = 2
    max_positions_per_symbol: int = 1
    fee_drag_warn_pct_of_1r: float = 20.0


@dataclass(slots=True)
class SessionConfig:
    timezone: str = "America/New_York"
    friday_futures_cutoff: str = "16:50"
    daily_maintenance_flatten_time: str = "16:55"
    sunday_whip_guard_minutes: int = 10
    loop_interval_sec: float = 2.0
    crypto_quote_poll_sec: float = 3.0
    bar_refresh_active_sec: int = 30
    bar_refresh_background_sec: int = 300


@dataclass(slots=True)
class StrategyConfig:
    bar_size: str = "5m"
    squeeze_breakout_mode: str = "AUTO"
    trend_pullback_mode: str = "AUTO"
    range_reversion_mode: str = "AUTO"
    donchian_len: int = 20
    rvol_min: float = 1.5
    adx_trend_min: float = 22.0
    adx_range_max: float = 20.0
    rsi_low: float = 25.0
    rsi_high: float = 75.0
    pullback_atr: float = 0.35
    atr_stop_mult: float = 1.2
    reward_r: float = 2.0


@dataclass(slots=True)
class CryptoFeeConfig:
    paxos_fee_pct: float = 0.0018
    paxos_min_fee_usd: float = 1.75
    maker_fee_pct: float = 0.0012
    taker_fee_pct: float = 0.0026
    slippage_bps: float = 2.0
    max_leverage: float = 3.0
    maintenance_margin_rate: float = 0.005


@dataclass(slots=True)
class CockpitConfig:
    host: str = "127.0.0.1"
    port: int = 8766
    sse_interval_sec: int = 2
    db_path: str = "logs/weekend_journal.db"
    jsonl_path: str = "logs/weekend_trades.jsonl"
    tape_cache_path: str = "logs/globex_tape_cache.json"


@dataclass(slots=True)
class WeekendConfig:
    workspace_root: Path
    mode: ModeConfig = field(default_factory=ModeConfig)
    ibkr: IBKRConfig = field(default_factory=IBKRConfig)
    bankroll: BankrollConfig = field(default_factory=BankrollConfig)
    session: SessionConfig = field(default_factory=SessionConfig)
    strategies: StrategyConfig = field(default_factory=StrategyConfig)
    crypto_fees: CryptoFeeConfig = field(default_factory=CryptoFeeConfig)
    cockpit: CockpitConfig = field(default_factory=CockpitConfig)
    instruments: dict[str, InstrumentSpec] = field(default_factory=dict)

    def resolve_path(self, rel: str) -> Path:
        p = Path(rel)
        return p if p.is_absolute() else self.workspace_root / p

    @property
    def futures_symbols(self) -> list[str]:
        return [s for s, i in self.instruments.items() if i.asset_class == "FUTURE"]

    @property
    def crypto_symbols(self) -> list[str]:
        return [s for s, i in self.instruments.items() if i.asset_class == "CRYPTO"]

    def spec(self, symbol: str) -> InstrumentSpec:
        sym = symbol.upper()
        if sym not in self.instruments:
            raise KeyError(f"Unknown weekend instrument {symbol!r}")
        return self.instruments[sym]

    def validate(self) -> None:
        if self.mode.execution_mode != "paper_auto":
            raise ValueError("Weekend Lab only supports execution_mode = 'paper_auto'")
        if self.mode.allow_live_auto:
            raise ValueError("Weekend Lab refuses allow_live_auto = true")
        self.ibkr.candidate_ports()
        if self.ibkr.client_id in (17, 18) or self.ibkr.cockpit_client_id in (17, 18):
            raise ValueError("client_id 17/18 are reserved for the weekday options system")
        if self.cockpit.port == 8765:
            raise ValueError("Port 8765 is reserved for the weekday options cockpit")
        for name in ("squeeze_breakout_mode", "trend_pullback_mode", "range_reversion_mode"):
            if getattr(self.strategies, name).upper() not in SETUP_MODES:
                raise ValueError(f"Invalid strategies.{name}")
        if self.strategies.bar_size not in ("1m", "5m"):
            raise ValueError("strategies.bar_size must be '1m' or '5m'")
        if not 1.0 <= self.crypto_fees.max_leverage <= 3.0:
            raise ValueError("crypto_fees.max_leverage must be within 1x-3x")


def default_workspace_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _default_instruments() -> dict[str, InstrumentSpec]:
    return {
        "MES": InstrumentSpec("MES", "FUTURE", "CME", 5.0, 0.25, 1.0, 2400.0, 2200.0, 0.62, description="Micro E-mini S&P 500"),
        "BTC": InstrumentSpec("BTC", "CRYPTO", "PAXOS", 1.0, 0.25, 0.0001, paxos_supported=True, coinbase_product="BTC-USD", kraken_pair="XBTUSD", description="Bitcoin"),
    }


def _parse_instruments(raw: dict) -> dict[str, InstrumentSpec]:
    out: dict[str, InstrumentSpec] = {}
    for sym, f in raw.get("futures", {}).items():
        out[sym.upper()] = InstrumentSpec(
            symbol=sym.upper(),
            asset_class="FUTURE",
            exchange=f.get("exchange", "CME"),
            multiplier=float(f["multiplier"]),
            min_tick=float(f["min_tick"]),
            qty_step=1.0,
            initial_margin_usd=float(f.get("initial_margin_usd", 0.0)),
            maintenance_margin_usd=float(f.get("maintenance_margin_usd", 0.0)),
            fee_per_side_usd=float(f.get("fee_per_side_usd", 0.0)),
            description=f.get("description", sym),
        )
    for sym, c in raw.get("crypto", {}).items():
        out[sym.upper()] = InstrumentSpec(
            symbol=sym.upper(),
            asset_class="CRYPTO",
            exchange="PAXOS" if c.get("paxos_supported", False) else "LOCAL",
            multiplier=1.0,
            min_tick=float(c.get("min_tick", 0.01)),
            qty_step=float(c.get("qty_step", 0.0001)),
            paxos_supported=bool(c.get("paxos_supported", False)),
            coinbase_product=c.get("coinbase_product", f"{sym.upper()}-USD"),
            kraken_pair=c.get("kraken_pair", f"{sym.upper()}USD"),
            description=c.get("description", sym),
        )
    return out


def load_weekend_config(config_path: str | Path | None = None) -> WeekendConfig:
    root = default_workspace_root()
    path = Path(config_path) if config_path else root / "config" / "weekend_config.toml"
    if not path.exists():
        cfg = WeekendConfig(workspace_root=root, instruments=_default_instruments())
        cfg.validate()
        return cfg
    with path.open("rb") as fh:
        raw = tomllib.load(fh)
    cfg = WeekendConfig(
        workspace_root=root,
        mode=ModeConfig(**raw.get("mode", {})),
        ibkr=IBKRConfig(**raw.get("ibkr", {})),
        bankroll=BankrollConfig(**raw.get("bankroll", {})),
        session=SessionConfig(**raw.get("session", {})),
        strategies=StrategyConfig(**raw.get("strategies", {})),
        crypto_fees=CryptoFeeConfig(**raw.get("crypto_fees", {})),
        cockpit=CockpitConfig(**raw.get("cockpit", {})),
        instruments=_parse_instruments(raw) or _default_instruments(),
    )
    cfg.validate()
    return cfg
