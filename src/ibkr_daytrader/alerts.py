"""Multi-channel AlertDispatcher: SSE toast/chime queue, macOS notifications, and webhook."""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

import aiohttp

from .config import TradingConfig

logger = logging.getLogger(__name__)
ET_TZ = ZoneInfo("America/New_York")


@dataclass(slots=True)
class AlertEvent:
    alert_id: int
    ts_et: str
    event_type: str  # STAGED, FILLED, SCALE_OUT, STOP_OUT, CIRCUIT_BREAKER, EOD_FLATTEN, INFO
    severity: str    # info, success, warning, error
    title: str
    message: str
    chime: str = "chime"  # chime, alert, none

    def to_dict(self) -> dict:
        return {
            "alert_id": self.alert_id,
            "ts_et": self.ts_et,
            "event_type": self.event_type,
            "severity": self.severity,
            "title": self.title,
            "message": self.message,
            "chime": self.chime,
        }


class AlertDispatcher:
    """Broadcasts trading alerts to cockpit SSE streams, macOS Notification Center, and webhook."""

    def __init__(self, cfg: TradingConfig) -> None:
        self.cfg = cfg
        self._seq = 0
        self._recent: deque[AlertEvent] = deque(maxlen=50)

    def recent_alerts(self) -> list[dict]:
        return [a.to_dict() for a in self._recent]

    async def emit(
        self,
        event_type: str,
        title: str,
        message: str,
        severity: str = "info",
    ) -> AlertEvent:
        self._seq += 1
        chime = "none"
        if self.cfg.alerts.enable_browser_chime:
            chime = "alert" if severity in ("warning", "error") else "chime"

        ev = AlertEvent(
            alert_id=self._seq,
            ts_et=datetime.now(ET_TZ).isoformat(),
            event_type=event_type,
            severity=severity,
            title=title,
            message=message,
            chime=chime,
        )
        self._recent.append(ev)

        if self.cfg.alerts.enable_macos_notifications:
            await self._send_macos_notification(title, message)

        if self.cfg.alerts.webhook_url.strip():
            await self._send_webhook(ev)

        return ev

    @staticmethod
    async def _send_macos_notification(title: str, message: str) -> None:
        safe_title = title.replace('"', "'").replace("\\", "")
        safe_msg = message.replace('"', "'").replace("\\", "")
        script = f'display notification "{safe_msg}" with title "{safe_title}"'
        try:
            proc = await asyncio.create_subprocess_exec(
                "osascript",
                "-e",
                script,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(proc.wait(), timeout=2.0)
        except Exception as exc:
            logger.debug("macOS notification skipped: %s", exc)

    async def _send_webhook(self, ev: AlertEvent) -> None:
        url = self.cfg.alerts.webhook_url.strip()
        if not url:
            return
        payload = {
            "content": f"[{ev.severity.upper()}] **{ev.title}** — {ev.message}",
            "text": f"[{ev.severity.upper()}] {ev.title} — {ev.message}",
            "alert": ev.to_dict(),
        }
        try:
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=3.0)
            ) as session:
                await session.post(
                    url,
                    data=json.dumps(payload),
                    headers={"Content-Type": "application/json"},
                )
        except Exception as exc:
            logger.debug("Webhook alert skipped: %s", exc)
