#!/usr/bin/env python3
"""CLI entry point for the ibkr-options-daytrader Antigravity skill."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

# Ensure workspace src/ is importable regardless of current working directory
WORKSPACE_ROOT = Path(__file__).resolve().parents[4]
SRC_DIR = WORKSPACE_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ibkr_daytrader.alerts import AlertDispatcher
from ibkr_daytrader.config import TradingConfig, load_config
from ibkr_daytrader.dashboard import (
    DashboardServer,
    export_standalone_dashboard_html,
    start_dashboard_background,
)
from ibkr_daytrader.executor import OrderExecutor
from ibkr_daytrader.ibkr_client import IBKRClient
from ibkr_daytrader.indicators import compute_indicator_snapshot
from ibkr_daytrader.journal import TradeJournal
from ibkr_daytrader.models import AccountMetricsUSD
from ibkr_daytrader.news_catalyst import MacroBlackoutChecker, NewsCatalystService
from ibkr_daytrader.replay import ReplayParams, SessionReplayEngine
from ibkr_daytrader.risk_gate import RiskGate
from ibkr_daytrader.scanner import DynamicWatchlistScanner, offline_demo_watchlist
from ibkr_daytrader.strategy_engine import (
    StrategyEngine,
    offline_demo_inputs,
    select_valid_expirations,
)
from ibkr_daytrader.trading_daemon import TradingDaemon

ET_TZ = ZoneInfo("America/New_York")


def _journal(cfg: TradingConfig) -> TradeJournal:
    return TradeJournal(
        db_path=cfg.resolve_path(cfg.storage.db_path),
        jsonl_path=cfg.resolve_path(cfg.storage.jsonl_path),
        audit_dir=cfg.resolve_path(cfg.storage.audit_dir),
    )


async def cmd_check_connection(cfg: TradingConfig) -> int:
    client = IBKRClient(cfg)
    try:
        port = await client.connect(readonly=True)
        acct = await client.get_account_metrics_usd()
        print(
            json.dumps(
                {
                    "connected": True,
                    "execution_mode": cfg.mode.execution_mode.value,
                    "port": port,
                    "account_id": acct.account_id,
                    "account_type": acct.account_type,
                    "base_currency": acct.base_currency,
                    "fx_cad_to_usd": acct.fx_cad_to_usd,
                    "net_liq_usd": acct.net_liq_usd,
                    "available_funds_usd": acct.available_funds_usd,
                    "market_data_type": "LIVE_OPRA" if client.market_data_type == 1 else "DELAYED",
                },
                indent=2,
            )
        )
        return 0
    except Exception as exc:
        print(f"Connection check failed: {exc}", file=sys.stderr)
        return 1
    finally:
        client.disconnect()


async def cmd_scan(cfg: TradingConfig, offline_demo: bool) -> int:
    if offline_demo:
        candidates = offline_demo_watchlist()
    else:
        client = IBKRClient(cfg)
        try:
            await client.connect(readonly=True)
            scanner = DynamicWatchlistScanner(cfg)
            candidates = await scanner.build_watchlist(client)
        finally:
            client.disconnect()

    print(
        f"{'SYM':<6} {'PIN':<4} {'PRICE':>8} {'GAP%':>7} {'RVOL':>6} {'CAT':>5} {'BIAS':<8} {'SPR%':>6} {'OI':>8}  TOP HEADLINE"
    )
    print("-" * 105)
    for c in candidates:
        pin = "YES" if c.pinned else "no"
        print(
            f"{c.symbol:<6} {pin:<4} {c.last_price:>8.2f} {c.gap_pct:>+7.2f} {c.rvol:>6.2f} "
            f"{c.catalyst_score:>5.1f} {c.catalyst_bias.value:<8} {c.option_spread_pct:>6.2f} "
            f"{c.atm_open_interest:>8d}  {c.top_headline[:48]}"
        )
    return 0


async def cmd_analyze(cfg: TradingConfig, symbol: str, offline_demo: bool) -> int:
    sym = symbol.upper()
    journal = _journal(cfg)
    engine = StrategyEngine(cfg)
    gate = RiskGate(cfg)

    if offline_demo:
        bars, quotes, iv_rank, catalyst, now_et = offline_demo_inputs(sym)
        acct = AccountMetricsUSD(
            account_id="PAPER-DEMO",
            base_currency="CAD",
            fx_cad_to_usd=cfg.ibkr.fallback_cad_to_usd,
            net_liq_usd=35000.0,
            available_funds_usd=28000.0,
            buying_power_usd=70000.0,
            account_type="MARGIN",
        )
        blackout = MacroBlackoutChecker.from_config(cfg).active_blackout(now_et)
    else:
        now_et = datetime.now(ET_TZ)
        client = IBKRClient(cfg)
        try:
            await client.connect(readonly=True)
            acct = await client.get_account_metrics_usd()
            bars = await client.fetch_intraday_bars(sym, bar_size="5 mins", duration="2 D")
            if not bars:
                print(f"No intraday bars returned for {sym}", file=sys.stderr)
                return 1
            spot = bars[-1].close
            scanner = DynamicWatchlistScanner(cfg)
            is_idx = sym in {s.upper() for s in cfg.dte.index_symbols}
            cand_exps = scanner._candidate_expiry_dates(now_et, is_idx)
            valid_exps = select_valid_expirations(sym, cand_exps, now_et, cfg)
            quotes = await client.fetch_option_chain_quotes(
                sym,
                underlying_price=spot,
                valid_expirations=[e for e, _ in valid_exps],
                allow_delayed_fallback=True,
            )
            avg_iv = sum(q.implied_vol for q in quotes if q.implied_vol > 0) / max(
                1, sum(1 for q in quotes if q.implied_vol > 0)
            )
            iv_rank = min(100.0, max(10.0, avg_iv * 150.0))
            cat_svc = NewsCatalystService(cfg)
            catalyst = (await cat_svc.collect_catalysts([sym], now_et=now_et))[sym]
            macro_ts = await cat_svc.finnhub.fetch_macro_timestamps()
            blackout = MacroBlackoutChecker.from_config(cfg, macro_ts).active_blackout(now_et)
        finally:
            client.disconnect()

    snap = compute_indicator_snapshot(sym, bars)
    plan = engine.build_plan(sym, bars, quotes, iv_rank, catalyst, now_et=now_et)

    print(f"=== {sym} Intraday Analysis ({now_et.strftime('%Y-%m-%d %H:%M %Z')}) ===")
    print(
        f"Price: ${snap.last_price:.2f} | VWAP: ${snap.vwap:.2f} | EMA9/21: {snap.ema9:.2f}/{snap.ema21:.2f} | "
        f"RSI14: {snap.rsi14:.1f} | ADX14: {snap.adx14:.1f} | ATR14: {snap.atr14:.2f} | RVOL: {snap.rvol:.2f}x"
    )
    print(f"ORB5: [{snap.orb5_low:.2f}, {snap.orb5_high:.2f}] | ORB15: [{snap.orb15_low:.2f}, {snap.orb15_high:.2f}]")
    print(f"Catalyst: score={catalyst.score:.1f}/10 bias={catalyst.bias.value} | {catalyst.top_headline}")

    if not plan:
        print("\nSetup Result: NO TRADE — Current bars/regime do not match Setup 1, 2, or 3.")
        return 0

    daily_stats = journal.get_daily_stats(now_et.strftime("%Y-%m-%d"))
    open_pos = journal.get_positions(statuses=("OPEN", "STAGED"))
    decision = gate.evaluate(plan, acct, daily_stats, open_pos, now_et=now_et, macro_blackout=blackout)

    print("\n--- Selected Strategy Plan ---")
    print(
        f"Setup: {plan.setup_type.value} | Strategy: {plan.strategy_type.value} ({plan.direction.value})"
    )
    print(
        f"Expiry: {plan.expiry} ({plan.dte} DTE) | Entry Limit: ${plan.entry_limit_price:.2f} | "
        f"Stop: ${plan.stop_loss_price:.2f} | Target: ${plan.take_profit_price:.2f}"
    )
    print(
        f"Max Loss/Contract: ${plan.max_loss_per_contract_usd:.2f} | Max Profit/Contract: ${plan.max_profit_per_contract_usd:.2f}"
    )
    for leg in plan.legs:
        print(
            f"  Leg: {leg.action:<4} {leg.ratio}x {leg.symbol} {leg.expiry} {leg.strike:.1f}{leg.right} "
            f"(mid=${leg.mid:.2f}, delta={leg.delta:.2f}, OI={leg.open_interest})"
        )
    print(
        f"\nRiskGate: {'APPROVED' if decision.approved else 'REJECTED'} | Qty={decision.quantity} | "
        f"Risk Budget=${decision.allowed_risk_usd:.2f} | Total Risk=${decision.total_max_risk_usd:.2f}"
    )
    if decision.reasons:
        for r in decision.reasons:
            print(f"  - {r}")
    return 0


async def cmd_daemon(
    cfg: TradingConfig, once: bool, offline_demo: bool, with_dashboard: bool = False
) -> int:
    journal = _journal(cfg)
    if offline_demo:
        print("Offline demo daemon tick: evaluating SPY demo setup & journal state.")
        await cmd_analyze(cfg, "SPY", offline_demo=True)
        return 0

    alerts = AlertDispatcher(cfg)
    client = IBKRClient(cfg)
    runner = None
    try:
        if once:
            await client.connect(readonly=False)
        else:
            try:
                await client.connect(readonly=False)
            except Exception as exc:
                if not with_dashboard:
                    raise
                print(
                    f"Warning: Initial IBKR connect failed ({exc}); starting Live Cockpit in auto-reconnect mode."
                )
        daemon = TradingDaemon(cfg, client, journal, alerts=alerts)
        if with_dashboard:
            srv = DashboardServer(cfg, journal, client=client, alerts=alerts, demo_mode=False)
            runner = await start_dashboard_background(
                srv, cfg.dashboard.host, cfg.dashboard.port
            )
            print(
                f"Live Cockpit running at http://{cfg.dashboard.host}:{cfg.dashboard.port}"
            )
        if once:
            res = await daemon.run_once()
            print(json.dumps(res, indent=2))
        else:
            await daemon.run_session()
        return 0
    finally:
        if runner is not None:
            await runner.cleanup()
        client.disconnect()


async def cmd_dashboard(
    cfg: TradingConfig,
    port: int | None,
    demo: bool,
    export_artifact: str | None,
) -> int:
    if demo:
        demo_db = cfg.resolve_path(cfg.dashboard.demo_db_path)
        journal = TradeJournal(
            db_path=demo_db,
            jsonl_path=demo_db.with_suffix(".jsonl"),
            audit_dir=cfg.resolve_path(cfg.storage.audit_dir),
        )
    else:
        journal = _journal(cfg)

    if export_artifact:
        export_standalone_dashboard_html(
            journal, cfg, output_path=export_artifact, demo_mode=demo
        )
        print(f"Exported standalone HTML cockpit artifact to: {export_artifact}")
        return 0

    alerts = AlertDispatcher(cfg)
    client: IBKRClient | None = None
    if not demo:
        client = IBKRClient(cfg)
        try:
            await client.connect(
                readonly=False, client_id_override=cfg.ibkr.dashboard_client_id
            )
            print(
                f"Dashboard connected to IBKR port {client.connected_port} (clientId={cfg.ibkr.dashboard_client_id})"
            )
        except Exception as exc:
            print(f"Warning: IBKR offline ({exc}); cockpit running in journal-only mode.")
            client = None

    srv = DashboardServer(cfg, journal, client=client, alerts=alerts, demo_mode=demo)
    bind_port = port or cfg.dashboard.port
    runner = await start_dashboard_background(srv, cfg.dashboard.host, bind_port)
    print(
        f"IBKR Options Cockpit ({'DEMO' if demo else cfg.mode.execution_mode.value}) "
        f"listening on http://{cfg.dashboard.host}:{bind_port}"
    )
    try:
        while True:
            await asyncio.sleep(3600)
    except (KeyboardInterrupt, asyncio.CancelledError):
        return 0
    finally:
        await runner.cleanup()
        if client is not None:
            client.disconnect()


async def cmd_replay(
    cfg: TradingConfig, symbol: str, days: int, offline_demo: bool
) -> int:
    sessions = None
    if not offline_demo:
        client = IBKRClient(cfg)
        try:
            await client.connect(readonly=True)
            bars = await client.fetch_intraday_bars(
                symbol.upper(), bar_size="5 mins", duration=f"{max(1, days)} D"
            )
            by_day: dict[str, list] = {}
            for b in bars:
                by_day.setdefault(b.timestamp.strftime("%Y-%m-%d"), []).append(b)
            sessions = [by_day[k] for k in sorted(by_day)]
        except Exception as exc:
            print(f"IBKR history unavailable ({exc}); falling back to synthetic replay.")
        finally:
            client.disconnect()

    res = SessionReplayEngine(cfg).run_replay(
        ReplayParams(symbol=symbol.upper(), days=days), sessions=sessions
    )
    print(json.dumps({k: v for k, v in res.items() if k != "equity_curve"}, indent=2))
    return 0


def cmd_status(cfg: TradingConfig) -> int:
    journal = _journal(cfg)
    today = datetime.now(ET_TZ).strftime("%Y-%m-%d")
    stats = journal.get_daily_stats(today)
    open_pos = journal.get_positions(statuses=("OPEN", "STAGED", "CLOSING"))
    print(
        f"Mode: {cfg.mode.execution_mode.value} | Date: {today} | "
        f"Realized PnL: ${stats.realized_pnl_usd:,.2f} | Trades: {stats.trades_today} "
        f"(W:{stats.wins_today} L:{stats.losses_today}) | Streak Losses: {stats.consecutive_losses} | "
        f"Halted: {stats.halted}"
    )
    if not open_pos:
        print("Active / Staged Positions: None")
        return 0
    print("\nActive / Staged Positions:")
    for p in open_pos:
        print(
            f"  {p.position_id} | {p.status:<6} | {p.symbol:<5} {p.strategy_type} {p.expiry} "
            f"x{p.quantity} @ ${p.entry_price:.2f} (maxLoss=${p.max_loss_usd:.2f})"
        )
    return 0


async def cmd_approve(cfg: TradingConfig, order_id: str | None) -> int:
    journal = _journal(cfg)
    client = IBKRClient(cfg)
    try:
        await client.connect(readonly=False)
        executor = OrderExecutor(cfg, client, journal)
        approved = await executor.approve_staged_orders(position_id=order_id)
        if not approved:
            print("No staged orders matched for approval.")
        for p in approved:
            print(f"Approved & transmitted: {p.position_id} ({p.symbol} {p.strategy_type} x{p.quantity})")
        return 0
    finally:
        client.disconnect()


async def cmd_flatten(cfg: TradingConfig, reason: str) -> int:
    journal = _journal(cfg)
    client = IBKRClient(cfg)
    try:
        await client.connect(readonly=False)
        executor = OrderExecutor(cfg, client, journal)
        closed = await executor.flatten_all_positions(reason=reason)
        print(f"Flattened {len(closed)} open position(s). Reason: {reason}")
        return 0
    finally:
        client.disconnect()


def cmd_audit(cfg: TradingConfig, date_str: str | None) -> int:
    journal = _journal(cfg)
    out_path, report = journal.generate_daily_audit(date_str)
    print(report)
    print(f"Saved audit report to: {out_path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="IBKR Options Daytrader CLI")
    parser.add_argument("--config", type=str, default=None, help="Optional path to trading_config.toml")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("check-connection", help="Verify IB Gateway/TWS connection & CAD->USD balance")

    p_scan = sub.add_parser("scan", help="Build dynamic S&P500/NDX watchlist & catalyst scores")
    p_scan.add_argument("--offline-demo", action="store_true", help="Run with synthetic offline watchlist")

    p_ana = sub.add_parser("analyze", help="Analyze ticker setups, strategy plan, and RiskGate")
    p_ana.add_argument("--symbol", required=True, help="Ticker symbol (e.g. SPY, NVDA)")
    p_ana.add_argument("--offline-demo", action="store_true", help="Run with synthetic offline data")

    p_dae = sub.add_parser("daemon", help="Run TradingDaemon (continuous or --once)")
    p_dae.add_argument("--once", action="store_true", help="Execute a single daemon cycle and exit")
    p_dae.add_argument("--offline-demo", action="store_true", help="Run dry demo cycle offline")
    p_dae.add_argument("--with-dashboard", action="store_true", help="Also serve live cockpit on 127.0.0.1:8765")

    p_dash = sub.add_parser("dashboard", help="Launch 5-tab live trading & attribution cockpit")
    p_dash.add_argument("--port", type=int, default=None, help="Local port (default 8765)")
    p_dash.add_argument("--demo", action="store_true", help="Use isolated demo journal & simulated IBKR adapter")
    p_dash.add_argument("--export-artifact", default=None, help="Write standalone HTML snapshot to path and exit")

    p_rep = sub.add_parser("replay", help="Run 5m session replay simulator")
    p_rep.add_argument("--symbol", default="SPY", help="Ticker symbol to replay")
    p_rep.add_argument("--days", type=int, default=5, help="Number of 5m sessions")
    p_rep.add_argument("--offline-demo", action="store_true", help="Use deterministic synthetic 5m sessions")

    sub.add_parser("status", help="Show active/staged positions and daily risk status")

    p_app = sub.add_parser("approve", help="Transmit staged live_confirm orders")
    p_app.add_argument("--order-id", default=None, help="Specific staged position_id to approve")

    p_flat = sub.add_parser("flatten", help="Emergency kill-switch: cancel orders & flatten all positions")
    p_flat.add_argument("--reason", default="Manual Emergency Flatten", help="Flatten audit reason")

    p_aud = sub.add_parser("audit", help="Generate daily trade journal audit report")
    p_aud.add_argument("--date", default=None, help="Date YYYY-MM-DD (default today ET)")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    cfg = load_config(args.config)

    if args.command == "check-connection":
        return asyncio.run(cmd_check_connection(cfg))
    if args.command == "scan":
        return asyncio.run(cmd_scan(cfg, args.offline_demo))
    if args.command == "analyze":
        return asyncio.run(cmd_analyze(cfg, args.symbol, args.offline_demo))
    if args.command == "daemon":
        return asyncio.run(cmd_daemon(cfg, args.once, args.offline_demo, args.with_dashboard))
    if args.command == "dashboard":
        return asyncio.run(cmd_dashboard(cfg, args.port, args.demo, args.export_artifact))
    if args.command == "replay":
        return asyncio.run(cmd_replay(cfg, args.symbol, args.days, args.offline_demo))
    if args.command == "status":
        return cmd_status(cfg)
    if args.command == "approve":
        return asyncio.run(cmd_approve(cfg, args.order_id))
    if args.command == "flatten":
        return asyncio.run(cmd_flatten(cfg, args.reason))
    if args.command == "audit":
        return cmd_audit(cfg, args.date)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
