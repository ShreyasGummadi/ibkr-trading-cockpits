#!/usr/bin/env python3
"""CLI for the isolated Weekend Futures & 24/7 Crypto Lab."""

from __future__ import annotations

import argparse
import asyncio
import json
import signal
import sys
from datetime import datetime
from pathlib import Path

WORKSPACE_ROOT = Path(__file__).resolve().parents[4]
SRC_DIR = WORKSPACE_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from weekend_trader.cockpit import WeekendCockpitServer  # noqa: E402
from weekend_trader.config import WeekendConfig, load_weekend_config  # noqa: E402
from weekend_trader.daemon import WeekendRuntime  # noqa: E402
from weekend_trader.executor import WeekendOrderExecutor  # noqa: E402
from weekend_trader.ibkr_weekend_client import IBKRWeekendClient  # noqa: E402
from weekend_trader.journal import WeekendJournal  # noqa: E402
from weekend_trader.market_hours import ET_TZ, globex_status  # noqa: E402
from weekend_trader.risk_gate import WeekendRiskGate  # noqa: E402


async def cmd_check_connection(cfg: WeekendConfig) -> int:
    client = IBKRWeekendClient(cfg)
    try:
        port = await client.connect(readonly=True, client_id=cfg.ibkr.cli_client_id)
        acct = await client.account_summary()
        g = globex_status(datetime.now(ET_TZ))
        print(json.dumps({"connected": True, "port": port, "account": acct, "globex": g}, indent=2))
        return 0
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"connected": False, "error": str(exc)}, indent=2))
        return 1
    finally:
        client.disconnect()


async def cmd_contracts(cfg: WeekendConfig) -> int:
    client = IBKRWeekendClient(cfg)
    try:
        await client.connect(readonly=True, client_id=cfg.ibkr.cli_client_id)
        fut = await client.resolve_active_futures()
        paxos = await client.qualify_paxos()
        out = {
            "futures": {k: v.to_dict() for k, v in fut.items()},
            "paxos_crypto": {
                k: {"localSymbol": c.localSymbol, "conId": c.conId, "exchange": c.exchange}
                for k, c in paxos.items()
            },
            "local_sim_crypto": [
                s for s in cfg.crypto_symbols if not cfg.spec(s).paxos_supported
            ],
        }
        print(json.dumps(out, indent=2))
        return 0
    finally:
        client.disconnect()


def cmd_status(cfg: WeekendConfig) -> int:
    journal = WeekendJournal(
        cfg.resolve_path(cfg.cockpit.db_path),
        cfg.resolve_path(cfg.cockpit.jsonl_path),
        cfg.bankroll.virtual_bankroll_usd,
    )
    rg = WeekendRiskGate(cfg)
    ex = WeekendOrderExecutor(cfg, journal, rg, None)
    now = datetime.now(ET_TZ)
    print(
        json.dumps(
            {
                "wallet": ex.wallet_state(now),
                "globex": globex_status(now),
                "open_positions": [p.to_dict() for p in journal.open_positions()],
                "analytics": journal.analytics(),
            },
            indent=2,
        )
    )
    return 0


def cmd_reset_wallet(cfg: WeekendConfig) -> int:
    journal = WeekendJournal(
        cfg.resolve_path(cfg.cockpit.db_path),
        cfg.resolve_path(cfg.cockpit.jsonl_path),
        cfg.bankroll.virtual_bankroll_usd,
    )
    ep = journal.reset_wallet(cfg.bankroll.virtual_bankroll_usd)
    print(json.dumps({"ok": True, "epoch": ep, "baseline_usd": cfg.bankroll.virtual_bankroll_usd}, indent=2))
    return 0


async def cmd_flatten(cfg: WeekendConfig, offline: bool) -> int:
    rt = WeekendRuntime(cfg, offline=offline, client_id_override=cfg.ibkr.cli_client_id)
    if not offline and rt.ibkr is not None:
        try:
            await rt.ibkr.connect(readonly=False, client_id=cfg.ibkr.cli_client_id)
            await rt.ibkr.resolve_active_futures()
            await rt.ibkr.qualify_paxos()
        except Exception as exc:  # noqa: BLE001
            print(f"Warning: IBKR connect failed during flatten: {exc}", file=sys.stderr)
    closed = await rt.executor.flatten_all(rt.quotes, datetime.now(ET_TZ), reason="CLI Emergency Flatten")
    print(json.dumps({"closed_count": len(closed), "positions": [p.to_dict() for p in closed]}, indent=2))
    if rt.ibkr is not None:
        rt.ibkr.disconnect()
    return 0


async def cmd_cockpit(cfg: WeekendConfig, host: str, port: int, offline: bool, with_bot: bool) -> int:
    from aiohttp import web

    cid = cfg.ibkr.client_id if with_bot else cfg.ibkr.cockpit_client_id
    rt = WeekendRuntime(cfg, offline=offline, client_id_override=cid)
    if not with_bot:
        rt.auto_bot_enabled = False
    await rt.start()
    srv = WeekendCockpitServer(rt)
    runner = web.AppRunner(srv.app)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    await site.start()

    stop_ev = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_ev.set)
        except NotImplementedError:
            pass

    print(
        json.dumps(
            {
                "status": "RUNNING",
                "url": f"http://{host}:{port}",
                "ibkr_connected": bool(rt.ibkr and rt.ibkr.is_connected),
                "account_id": rt.ibkr.account_id if rt.ibkr else "OFFLINE",
                "auto_bot_enabled": rt.auto_bot_enabled,
                "futures_resolved": list(rt.ibkr.futures.keys()) if rt.ibkr else [],
            }
        ),
        flush=True,
    )
    try:
        await stop_ev.wait()
    finally:
        await runner.cleanup()
        await rt.stop()
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Weekend Futures & 24/7 Crypto Lab CLI")
    p.add_argument("--config", help="Path to weekend_config.toml", default=None)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-connection", help="Verify IBKR Paper connectivity (7497/4002)")
    sub.add_parser("contracts", help="Resolve active volume-aware futures and PAXOS crypto pairs")
    sub.add_parser("status", help="Print virtual $10k wallet, open trades, and analytics")
    sub.add_parser("reset-wallet", help="Start a fresh $10,000 virtual wallet epoch")
    fl = sub.add_parser("flatten", help="Emergency flatten all open weekend positions")
    fl.add_argument("--offline", action="store_true")
    for name in ("cockpit", "daemon"):
        sp = sub.add_parser(name, help="Start live Weekend Cockpit on 127.0.0.1:8766")
        sp.add_argument("--host", default=None)
        sp.add_argument("--port", type=int, default=None)
        sp.add_argument("--offline", action="store_true", help="Run offline on synthetic/cached feeds")
        if name == "cockpit":
            sp.add_argument("--no-bot", action="store_true", help="Start cockpit in manual-only mode")
    return p


def main() -> int:
    args = build_parser().parse_args()
    cfg = load_weekend_config(args.config)
    if args.cmd == "check-connection":
        return asyncio.run(cmd_check_connection(cfg))
    if args.cmd == "contracts":
        return asyncio.run(cmd_contracts(cfg))
    if args.cmd == "status":
        return cmd_status(cfg)
    if args.cmd == "reset-wallet":
        return cmd_reset_wallet(cfg)
    if args.cmd == "flatten":
        return asyncio.run(cmd_flatten(cfg, offline=args.offline))
    if args.cmd in ("cockpit", "daemon"):
        host = args.host or cfg.cockpit.host
        port = args.port or cfg.cockpit.port
        with_bot = args.cmd == "daemon" or not getattr(args, "no_bot", False)
        return asyncio.run(cmd_cockpit(cfg, host, port, args.offline, with_bot))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
