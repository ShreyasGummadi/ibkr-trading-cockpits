"""Localhost aiohttp server (127.0.0.1:8766) with CSRF, SSE push, and order/tape/strategy routes."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any

from aiohttp import web

from .cockpit_ui import render_weekend_cockpit_html
from .daemon import WeekendRuntime
from .market_hours import ET_TZ
from .models import OrderRequest


def _load_or_create_csrf_token(path: Path) -> str:
    if path.exists():
        tok = path.read_text(encoding="utf-8").strip()
        if len(tok) >= 32:
            return tok
    path.parent.mkdir(parents=True, exist_ok=True)
    tok = secrets.token_hex(24)
    path.write_text(tok, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return tok


class WeekendCockpitServer:
    def __init__(self, runtime: WeekendRuntime) -> None:
        self.rt = runtime
        self.cfg = runtime.cfg
        self.csrf_token = _load_or_create_csrf_token(runtime.journal.db_path.parent / ".weekend_csrf_token")
        self._app = self._build_app()

    @property
    def app(self) -> web.Application:
        return self._app

    @web.middleware
    async def _security_middleware(self, request: web.Request, handler):
        if request.method in ("POST", "PUT", "DELETE"):
            origin = request.headers.get("Origin", "")
            if origin and not (
                origin.startswith("http://127.0.0.1") or origin.startswith("http://localhost")
            ):
                return web.json_response({"error": "Forbidden cross-origin request"}, status=403)
            token = request.headers.get("X-CSRF-Token", "")
            if not token or not secrets.compare_digest(token, self.csrf_token):
                return web.json_response({"error": "Invalid or missing X-CSRF-Token"}, status=403)
        return await handler(request)

    def _build_app(self) -> web.Application:
        app = web.Application(middlewares=[self._security_middleware])
        app.router.add_get("/", self.handle_index)
        app.router.add_get("/api/overview", self.handle_overview)
        app.router.add_get("/api/stream", self.handle_stream)
        app.router.add_get("/api/chart", self.handle_chart)
        app.router.add_get("/api/analytics", self.handle_analytics)
        app.router.add_post("/api/orders/preview", self.handle_order_preview)
        app.router.add_post("/api/orders/submit", self.handle_order_submit)
        app.router.add_post("/api/positions/{position_id}/action", self.handle_position_action)
        app.router.add_post("/api/tape/action", self.handle_tape_action)
        app.router.add_post("/api/strategy/settings", self.handle_strategy_settings)
        app.router.add_post("/api/session/flatten-all", self.handle_flatten_all)
        app.router.add_post("/api/session/reset-wallet", self.handle_reset_wallet)
        app.router.add_post("/api/session/reconnect", self.handle_reconnect)
        return app

    @staticmethod
    async def _json_body(request: web.Request) -> dict[str, Any]:
        try:
            raw = await request.text()
            return json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            return {}

    @staticmethod
    def _parse_req(body: dict[str, Any]) -> OrderRequest:
        def _opt_float(k: str) -> float | None:
            v = body.get(k)
            if v in (None, "", 0, "0"):
                return None
            return float(v)

        return OrderRequest(
            symbol=str(body.get("symbol", "MES")).upper(),
            side=str(body.get("side", "LONG")).upper(),
            origin="MANUAL",
            setup="MANUAL",
            order_type=str(body.get("order_type", "MARKET")).upper(),
            limit_price=_opt_float("limit_price"),
            stop_price=_opt_float("stop_price"),
            target_price=_opt_float("target_price"),
            stop_mode=str(body.get("stop_mode", "ATR")).upper(),
            stop_value=float(body.get("stop_value", 1.2) or 1.2),
            target_r=float(body.get("target_r", 2.0) or 2.0),
            quantity=_opt_float("quantity"),
            leverage=float(body.get("leverage", 1.0) or 1.0),
            maker=bool(body.get("maker", False)),
            thesis_note=str(body.get("thesis_note", "")).strip(),
            rationale=str(body.get("rationale", "")).strip(),
        )

    # ------------------------------------------------------------ GET routes

    async def handle_index(self, request: web.Request) -> web.Response:
        return web.Response(
            text=render_weekend_cockpit_html(csrf_token=self.csrf_token, cfg=self.cfg),
            content_type="text/html",
        )

    async def handle_overview(self, request: web.Request) -> web.Response:
        return web.json_response(self.rt.overview_payload())

    async def handle_stream(self, request: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(
            status=200,
            reason="OK",
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
            },
        )
        await resp.prepare(request)
        try:
            while True:
                payload = json.dumps(self.rt.overview_payload())
                await resp.write(f"data: {payload}\n\n".encode("utf-8"))
                await asyncio.sleep(self.cfg.cockpit.sse_interval_sec)
        except (asyncio.CancelledError, ConnectionResetError):
            pass
        return resp

    async def handle_chart(self, request: web.Request) -> web.Response:
        sym = request.query.get("symbol", self.rt.active_symbol).upper()
        bar_size = request.query.get("bar_size")
        try:
            payload = self.rt.chart_payload(sym, bar_size)
        except KeyError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response(payload)

    async def handle_analytics(self, request: web.Request) -> web.Response:
        ep_q = request.query.get("epoch")
        ep = int(ep_q) if ep_q else None
        return web.json_response({
            "analytics": self.rt.journal.analytics(ep),
            "epochs": self.rt.journal.wallet_epochs(),
        })

    # ------------------------------------------------------------ POST routes

    async def handle_order_preview(self, request: web.Request) -> web.Response:
        body = await self._json_body(request)
        try:
            req = self._parse_req(body)
            spec = self.cfg.spec(req.symbol)
        except (KeyError, ValueError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        now = datetime.now(ET_TZ)
        q = self.rt.quotes.get(req.symbol)
        ev = self.rt.evals.get(req.symbol)
        snap = ev.snapshot if ev else None
        force_tape = bool(body.get("force_tape", self.rt.tape_mgr.force_tape))
        venue = self.rt.executor.resolve_venue(spec, req.side, req.leverage, now, force_tape=force_tape)
        dec = self.rt.executor.preview_order(req, q, snap, now, force_tape=force_tape)
        return web.json_response({"venue": venue, "decision": dec.to_dict()})

    async def handle_order_submit(self, request: web.Request) -> web.Response:
        body = await self._json_body(request)
        try:
            req = self._parse_req(body)
            self.cfg.spec(req.symbol)
        except (KeyError, ValueError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        now = datetime.now(ET_TZ)
        q = self.rt.quotes.get(req.symbol)
        ev = self.rt.evals.get(req.symbol)
        snap = ev.snapshot if ev else None
        bars = self.rt.bars_for(req.symbol)
        force_tape = bool(body.get("force_tape", self.rt.tape_mgr.force_tape))
        dec, pos = await self.rt.executor.submit_order(req, q, snap, bars, now, force_tape=force_tape)
        if not dec.approved or pos is None:
            return web.json_response({"approved": False, "decision": dec.to_dict()}, status=400)
        return web.json_response({"approved": True, "decision": dec.to_dict(), "position": pos.to_dict()})

    async def handle_position_action(self, request: web.Request) -> web.Response:
        pid = request.match_info["position_id"]
        pos = self.rt.journal.get_position(pid)
        if pos is None:
            return web.json_response({"error": f"Position {pid} not found"}, status=404)
        body = await self._json_body(request)
        action = str(body.get("action", "")).lower()
        now = datetime.now(ET_TZ)
        q = self.rt.quotes.get(pos.symbol)
        mark = q.last if (q and q.last > 0) else (pos.last_price or pos.entry_price)

        try:
            if action == "close":
                out = await self.rt.executor.close_position(pos, mark, "Manual Close", now, quote=q)
                return web.json_response({"ok": True, "position": out.to_dict()})
            if action == "move_be":
                out = self.rt.executor.move_stop_to_breakeven(pos)
                return web.json_response({"ok": True, "position": out.to_dict()})
            if action == "edit_stops":
                ns = body.get("stop_price")
                nt = body.get("target_price")
                out = self.rt.executor.edit_stop_target(
                    pos,
                    float(ns) if ns not in (None, "") else None,
                    float(nt) if nt not in (None, "") else None,
                )
                return web.json_response({"ok": True, "position": out.to_dict()})
            if action == "scale_half":
                out = await self.rt.executor.scale_out_half(pos, mark)
                return web.json_response({"ok": True, "position": out.to_dict()})
            if action == "reverse":
                ev = self.rt.evals.get(pos.symbol)
                bars = self.rt.bars_for(pos.symbol)
                closed, dec, opened = await self.rt.executor.reverse_position(
                    pos, q, ev.snapshot if ev else None, bars, now, force_tape=self.rt.tape_mgr.force_tape
                )
                return web.json_response({
                    "ok": dec.approved,
                    "closed": closed.to_dict(),
                    "decision": dec.to_dict(),
                    "opened": opened.to_dict() if opened else None,
                }, status=200 if dec.approved else 400)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response({"error": f"Unknown action {action!r}"}, status=400)

    async def handle_tape_action(self, request: web.Request) -> web.Response:
        body = await self._json_body(request)
        sym = str(body.get("symbol", self.rt.active_symbol)).upper()
        if sym not in self.cfg.futures_symbols:
            sym = self.cfg.futures_symbols[0]
        action = str(body.get("action", "")).lower()
        tape = self.rt.tape_mgr.ensure(sym)

        if action == "toggle_force_tape":
            val = body.get("enabled")
            self.rt.tape_mgr.force_tape = (not self.rt.tape_mgr.force_tape) if val is None else bool(val)
        elif action == "play":
            spd = body.get("speed")
            tape.play(int(spd) if spd else None)
        elif action == "pause":
            tape.pause()
        elif action == "step":
            tape.step(int(body.get("steps", 1)))
        elif action == "rewind":
            tape.rewind()
        elif action == "jump_signal":
            spec = self.cfg.spec(sym)

            def _has_sig(vis) -> bool:
                res = self.rt.strategy_engine.evaluate(sym, vis, spec, self.rt.settings)
                return bool(res.signals)

            tape.jump_to_next_signal(_has_sig)
        else:
            return web.json_response({"error": f"Unknown tape action {action!r}"}, status=400)

        await self.rt.step_engine()
        return web.json_response({"ok": True, "force_tape": self.rt.tape_mgr.force_tape, "tape": tape.to_dict()})

    async def handle_strategy_settings(self, request: web.Request) -> web.Response:
        body = await self._json_body(request)
        prev_bar = self.rt.settings.bar_size
        self.rt.settings.update(body)
        self.rt.journal.set_kv("strategy_settings", self.rt.settings.to_dict())
        if "auto_bot_enabled" in body:
            self.rt.auto_bot_enabled = bool(body["auto_bot_enabled"])
            self.rt.journal.set_kv("auto_bot_enabled", self.rt.auto_bot_enabled)
        if self.rt.settings.bar_size != prev_bar:
            self.rt._last_bar_fetch.clear()
            await self.rt._refresh_bars_if_due()
        await self.rt.step_engine()
        return web.json_response({"ok": True, "auto_bot_enabled": self.rt.auto_bot_enabled, "settings": self.rt.settings.to_dict()})

    async def handle_flatten_all(self, request: web.Request) -> web.Response:
        body = await self._json_body(request)
        ac = body.get("asset_class")
        now = datetime.now(ET_TZ)
        closed = await self.rt.executor.flatten_all(self.rt.quotes, now, reason="Emergency Flatten", asset_class=ac)
        return web.json_response({"ok": True, "closed_count": len(closed)})

    async def handle_reset_wallet(self, request: web.Request) -> web.Response:
        body = await self._json_body(request)
        now = datetime.now(ET_TZ)
        if body.get("flatten_open", True):
            await self.rt.executor.flatten_all(self.rt.quotes, now, reason="Wallet Reset Flatten")
        ep = self.rt.journal.reset_wallet(self.cfg.bankroll.virtual_bankroll_usd)
        self.rt._seen_signals.clear()
        return web.json_response({"ok": True, "epoch": ep, "wallet": self.rt.executor.wallet_state(now)})

    async def handle_reconnect(self, request: web.Request) -> web.Response:
        body = await self._json_body(request)
        force_resolve = bool(body.get("force_resolve", False))
        res = await self.rt.force_reconnect(force_resolve=force_resolve)
        return web.json_response(res, status=200 if res.get("ok") else 503)


async def run_cockpit_forever(runtime: WeekendRuntime, host: str | None = None, port: int | None = None) -> None:
    srv = WeekendCockpitServer(runtime)
    h = host or runtime.cfg.cockpit.host
    p = port or runtime.cfg.cockpit.port
    runner = web.AppRunner(srv.app)
    await runner.setup()
    site = web.TCPSite(runner, h, p)
    await site.start()
    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        await runner.cleanup()
