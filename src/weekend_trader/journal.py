"""Isolated SQLite + JSONL journal: positions, decisions, virtual wallet epochs, You-vs-Bot analytics."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo

from .market_hours import session_key
from .models import WeekendPosition

ET_TZ = ZoneInfo("America/New_York")


class WeekendJournal:
    def __init__(self, db_path: Path, jsonl_path: Path, baseline_usd: float = 10000.0) -> None:
        self.db_path = Path(db_path)
        self.jsonl_path = Path(jsonl_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.jsonl_path.parent.mkdir(parents=True, exist_ok=True)
        self.default_baseline = baseline_usd
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            yield conn
            conn.commit()

    def _init_db(self) -> None:
        with self._connect() as c:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS positions (
                    position_id TEXT PRIMARY KEY,
                    epoch INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    origin TEXT NOT NULL,
                    setup TEXT NOT NULL,
                    venue TEXT NOT NULL,
                    status TEXT NOT NULL,
                    opened_at TEXT NOT NULL,
                    closed_at TEXT,
                    realized_pnl REAL,
                    data TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS ix_pos_status ON positions(status, epoch);
                CREATE TABLE IF NOT EXISTS decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    epoch INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    origin TEXT NOT NULL,
                    setup TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    action TEXT NOT NULL,
                    approved INTEGER NOT NULL,
                    reasons TEXT NOT NULL,
                    data TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS wallet_epochs (
                    epoch INTEGER PRIMARY KEY,
                    reset_at TEXT NOT NULL,
                    baseline REAL NOT NULL
                );
                """
            )
            row = c.execute("SELECT COUNT(*) AS n FROM wallet_epochs").fetchone()
            if row["n"] == 0:
                c.execute("INSERT INTO wallet_epochs(epoch, reset_at, baseline) VALUES (1, ?, ?)", (datetime.now(ET_TZ).isoformat(), self.default_baseline))

    # ------------------------------------------------------------ wallet

    def current_epoch(self) -> int:
        with self._connect() as c:
            return int(c.execute("SELECT MAX(epoch) AS e FROM wallet_epochs").fetchone()["e"])

    def baseline(self, epoch: int | None = None) -> float:
        ep = epoch or self.current_epoch()
        with self._connect() as c:
            row = c.execute("SELECT baseline FROM wallet_epochs WHERE epoch = ?", (ep,)).fetchone()
            return float(row["baseline"]) if row else self.default_baseline

    def reset_wallet(self, baseline: float | None = None) -> int:
        ep = self.current_epoch() + 1
        with self._connect() as c:
            c.execute("INSERT INTO wallet_epochs(epoch, reset_at, baseline) VALUES (?, ?, ?)", (ep, datetime.now(ET_TZ).isoformat(), baseline or self.default_baseline))
        self.append_event("WALLET_RESET", {"epoch": ep, "baseline": baseline or self.default_baseline})
        return ep

    def wallet_epochs(self) -> list[dict[str, Any]]:
        with self._connect() as c:
            return [dict(r) for r in c.execute("SELECT * FROM wallet_epochs ORDER BY epoch")]

    # ------------------------------------------------------------ positions

    def upsert_position(self, pos: WeekendPosition) -> None:
        with self._connect() as c:
            c.execute(
                """
                INSERT INTO positions(position_id, epoch, symbol, origin, setup, venue, status, opened_at, closed_at, realized_pnl, data)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(position_id) DO UPDATE SET
                    status=excluded.status, closed_at=excluded.closed_at,
                    realized_pnl=excluded.realized_pnl, data=excluded.data
                """,
                (
                    pos.position_id, pos.epoch, pos.symbol, pos.origin, pos.setup, pos.venue, pos.status,
                    pos.opened_at.isoformat(), pos.closed_at.isoformat() if pos.closed_at else None,
                    pos.realized_pnl_usd, pos.to_json(),
                ),
            )

    def get_position(self, position_id: str) -> WeekendPosition | None:
        with self._connect() as c:
            row = c.execute("SELECT data FROM positions WHERE position_id = ?", (position_id,)).fetchone()
        return WeekendPosition.from_dict(json.loads(row["data"])) if row else None

    def get_positions(self, statuses: tuple[str, ...] | None = None, epoch: int | None = None, all_epochs: bool = False) -> list[WeekendPosition]:
        q = "SELECT data FROM positions WHERE 1=1"
        args: list[Any] = []
        if not all_epochs:
            q += " AND epoch = ?"
            args.append(epoch or self.current_epoch())
        if statuses:
            q += f" AND status IN ({','.join('?' * len(statuses))})"
            args.extend(statuses)
        q += " ORDER BY opened_at"
        with self._connect() as c:
            rows = c.execute(q, args).fetchall()
        return [WeekendPosition.from_dict(json.loads(r["data"])) for r in rows]

    def open_positions(self) -> list[WeekendPosition]:
        # Open positions are tracked across epochs (a reset never orphans a live broker position)
        return self.get_positions(("WORKING", "OPEN"), all_epochs=True)

    def realized_total(self, epoch: int | None = None) -> float:
        with self._connect() as c:
            row = c.execute("SELECT COALESCE(SUM(realized_pnl), 0) AS s FROM positions WHERE status='CLOSED' AND epoch = ?", (epoch or self.current_epoch(),)).fetchone()
        return float(row["s"])

    def session_realized(self, now: datetime) -> float:
        key = session_key(now)
        total = 0.0
        for p in self.get_positions(("CLOSED",)):
            if p.closed_at and session_key(p.closed_at) == key:
                total += p.realized_pnl_usd or 0.0
        return round(total, 2)

    # ------------------------------------------------------------ decisions & kv

    def record_decision(self, *, symbol: str, origin: str, setup: str, direction: str, action: str, approved: bool, reasons: list[str], data: dict[str, Any] | None = None) -> None:
        with self._connect() as c:
            c.execute(
                "INSERT INTO decisions(ts, epoch, symbol, origin, setup, direction, action, approved, reasons, data) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (datetime.now(ET_TZ).isoformat(), self.current_epoch(), symbol, origin, setup, direction, action, 1 if approved else 0, json.dumps(reasons), json.dumps(data or {})),
            )

    def recent_decisions(self, limit: int = 60) -> list[dict[str, Any]]:
        with self._connect() as c:
            rows = c.execute("SELECT * FROM decisions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["reasons"] = json.loads(d["reasons"])
            d["data"] = json.loads(d["data"])
            d["approved"] = bool(d["approved"])
            out.append(d)
        return out

    def get_kv(self, key: str, default: Any = None) -> Any:
        with self._connect() as c:
            row = c.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set_kv(self, key: str, value: Any) -> None:
        with self._connect() as c:
            c.execute("INSERT INTO kv(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))

    def append_event(self, event_type: str, payload: dict[str, Any]) -> None:
        rec = {"ts": datetime.now(ET_TZ).isoformat(), "type": event_type, **payload}
        with self.jsonl_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, default=str) + "\n")

    # ------------------------------------------------------------ analytics

    @staticmethod
    def _stats(rows: list[WeekendPosition]) -> dict[str, Any]:
        n = len(rows)
        pnl = [p.realized_pnl_usd or 0.0 for p in rows]
        wins = [x for x in pnl if x > 0]
        losses = [x for x in pnl if x <= 0]
        rs = [p.realized_r or 0.0 for p in rows]
        fees = sum(p.fees_usd for p in rows)
        gross_abs = sum(abs(p.gross_pnl_usd or 0.0) for p in rows)
        gl = abs(sum(losses))
        grades = [p.coach_score for p in rows if p.coach_grade]
        return {
            "trades": n,
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": round(len(wins) / n * 100.0, 1) if n else 0.0,
            "net_pnl_usd": round(sum(pnl), 2),
            "profit_factor": round(sum(wins) / gl, 2) if gl > 0 else None,
            "expectancy_r": round(sum(rs) / n, 3) if n else 0.0,
            "avg_win_usd": round(sum(wins) / len(wins), 2) if wins else 0.0,
            "avg_loss_usd": round(sum(losses) / len(losses), 2) if losses else 0.0,
            "fees_usd": round(fees, 2),
            "fee_drag_pct": round(fees / gross_abs * 100.0, 1) if gross_abs > 0 else 0.0,
            "avg_coach_score": round(sum(grades) / len(grades), 1) if grades else None,
        }

    def analytics(self, epoch: int | None = None) -> dict[str, Any]:
        ep = epoch or self.current_epoch()
        closed = sorted(self.get_positions(("CLOSED",), epoch=ep), key=lambda p: p.closed_at or p.opened_at)
        baseline = self.baseline(ep)

        def curve(rows: list[WeekendPosition]) -> list[dict[str, Any]]:
            cum = 0.0
            pts = []
            for p in rows:
                cum += p.realized_pnl_usd or 0.0
                pts.append({"t": (p.closed_at or p.opened_at).isoformat(), "pnl": round(cum, 2), "r": p.realized_r or 0.0, "symbol": p.symbol})
            return pts

        def group(key) -> dict[str, Any]:
            buckets: dict[str, list[WeekendPosition]] = {}
            for p in closed:
                buckets.setdefault(key(p), []).append(p)
            return {k: self._stats(v) for k, v in sorted(buckets.items())}

        manual = [p for p in closed if p.origin == "MANUAL"]
        auto = [p for p in closed if p.origin == "AUTO"]
        grades: dict[str, int] = {"A": 0, "B": 0, "C": 0, "D": 0}
        for p in closed:
            if p.coach_grade in grades:
                grades[p.coach_grade] += 1
        return {
            "epoch": ep,
            "baseline_usd": baseline,
            "overall": self._stats(closed),
            "manual": self._stats(manual),
            "auto": self._stats(auto),
            "curves": {"ALL": curve(closed), "MANUAL": curve(manual), "AUTO": curve(auto)},
            "by_setup": group(lambda p: p.setup),
            "by_symbol": group(lambda p: p.symbol),
            "by_venue": group(lambda p: p.venue),
            "by_asset_class": group(lambda p: p.asset_class),
            "grades": grades,
        }
