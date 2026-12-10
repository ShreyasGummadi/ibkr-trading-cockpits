"""SQLite + append-only JSONL trade journal, attribution storage, and 5-angle analytics."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo

from .models import (
    DailyRiskStats,
    DecisionLogEntry,
    OptionLegSpec,
    TrackedPosition,
    WatchlistCandidate,
)

ET_TZ = ZoneInfo("America/New_York")

POSITIONS_MIGRATIONS: list[tuple[str, str]] = [
    ("origin", "TEXT NOT NULL DEFAULT 'AUTO'"),
    ("direction", "TEXT NOT NULL DEFAULT 'BULLISH'"),
    ("rationale", "TEXT NOT NULL DEFAULT ''"),
    ("thesis_note", "TEXT NOT NULL DEFAULT ''"),
    ("catalyst_score", "REAL NOT NULL DEFAULT 0.0"),
    ("catalyst_bias", "TEXT NOT NULL DEFAULT 'NEUTRAL'"),
    ("catalyst_headline", "TEXT NOT NULL DEFAULT ''"),
    ("catalyst_source", "TEXT NOT NULL DEFAULT ''"),
    ("catalyst_url", "TEXT NOT NULL DEFAULT ''"),
    ("catalyst_events_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("underlying_entry_price", "REAL NOT NULL DEFAULT 0.0"),
    ("iv_rank", "REAL NOT NULL DEFAULT 0.0"),
    ("iv_percentile", "REAL NOT NULL DEFAULT 0.0"),
    ("iv_hv_ratio", "REAL NOT NULL DEFAULT 1.0"),
    ("indicators_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("entry_bars_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("initial_quantity", "INTEGER NOT NULL DEFAULT 0"),
    ("scaled_out", "INTEGER NOT NULL DEFAULT 0"),
    ("auto_manage_exits", "INTEGER NOT NULL DEFAULT 1"),
    ("submitted_mid_price", "REAL NOT NULL DEFAULT 0.0"),
    ("avg_fill_price", "REAL"),
    ("entry_slippage_usd", "REAL NOT NULL DEFAULT 0.0"),
    ("exit_slippage_usd", "REAL NOT NULL DEFAULT 0.0"),
    ("commission_usd", "REAL NOT NULL DEFAULT 0.0"),
    ("gross_pnl_usd", "REAL"),
    ("last_mark_price", "REAL"),
    ("unrealized_pnl_usd", "REAL NOT NULL DEFAULT 0.0"),
    ("mae_pct", "REAL NOT NULL DEFAULT 0.0"),
    ("mfe_pct", "REAL NOT NULL DEFAULT 0.0"),
    ("post_exit_15m_price", "REAL"),
    ("post_exit_30m_price", "REAL"),
    ("review_tags_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("review_note", "TEXT NOT NULL DEFAULT ''"),
]

DAILY_STATE_MIGRATIONS: list[tuple[str, str]] = [
    ("scanner_paused", "INTEGER NOT NULL DEFAULT 0"),
]


class TradeJournal:
    """Persists positions, attribution metadata, watchlist snapshots, decisions, and analytics."""

    def __init__(self, db_path: Path, jsonl_path: Path, audit_dir: Path | None = None) -> None:
        self.db_path = db_path
        self.jsonl_path = jsonl_path
        self.audit_dir = audit_dir or (db_path.parent / "audits")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.jsonl_path.parent.mkdir(parents=True, exist_ok=True)
        self.audit_dir.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            yield conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS positions (
                    position_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    setup_type TEXT NOT NULL,
                    strategy_type TEXT NOT NULL,
                    expiry TEXT NOT NULL,
                    dte INTEGER NOT NULL,
                    quantity INTEGER NOT NULL,
                    entry_price REAL NOT NULL,
                    is_credit INTEGER NOT NULL,
                    max_loss_usd REAL NOT NULL,
                    max_profit_usd REAL NOT NULL,
                    stop_loss_price REAL NOT NULL,
                    take_profit_price REAL NOT NULL,
                    opened_at TEXT NOT NULL,
                    legs_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    peak_pnl_pct REAL NOT NULL DEFAULT 0.0,
                    trailing_active INTEGER NOT NULL DEFAULT 0,
                    trailing_stop_pnl_pct REAL NOT NULL DEFAULT 0.0,
                    broker_order_id INTEGER,
                    close_price REAL,
                    realized_pnl_usd REAL,
                    closed_at TEXT,
                    close_reason TEXT DEFAULT ''
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS daily_state (
                    trade_date TEXT PRIMARY KEY,
                    halted INTEGER NOT NULL DEFAULT 0,
                    halt_reason TEXT DEFAULT '',
                    scanner_paused INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS watchlist_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts_et TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    pinned INTEGER NOT NULL DEFAULT 0,
                    last_price REAL NOT NULL,
                    gap_pct REAL NOT NULL,
                    rvol REAL NOT NULL,
                    catalyst_score REAL NOT NULL,
                    catalyst_bias TEXT NOT NULL,
                    top_headline TEXT NOT NULL,
                    option_spread_pct REAL NOT NULL,
                    atm_open_interest INTEGER NOT NULL,
                    option_volume INTEGER NOT NULL,
                    composite_score REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS decision_log (
                    decision_id TEXT PRIMARY KEY,
                    ts_et TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    origin TEXT NOT NULL DEFAULT 'AUTO',
                    setup_type TEXT NOT NULL,
                    strategy_type TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    approved INTEGER NOT NULL,
                    quantity INTEGER NOT NULL,
                    allowed_risk_usd REAL NOT NULL,
                    total_max_risk_usd REAL NOT NULL,
                    reasons_json TEXT NOT NULL,
                    rationale TEXT NOT NULL DEFAULT '',
                    catalyst_score REAL NOT NULL DEFAULT 0.0,
                    catalyst_headline TEXT NOT NULL DEFAULT '',
                    iv_rank REAL NOT NULL DEFAULT 0.0,
                    dte INTEGER NOT NULL DEFAULT 0,
                    expiry TEXT NOT NULL DEFAULT '',
                    entry_limit_price REAL NOT NULL DEFAULT 0.0
                )
                """
            )
            self._migrate_table(conn, "positions", POSITIONS_MIGRATIONS)
            self._migrate_table(conn, "daily_state", DAILY_STATE_MIGRATIONS)
            conn.commit()

    @staticmethod
    def _migrate_table(
        conn: sqlite3.Connection, table: str, columns: list[tuple[str, str]]
    ) -> None:
        existing = {
            row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        for col_name, col_def in columns:
            if col_name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")

    def append_event(self, event_type: str, payload: dict) -> None:
        record = {
            "ts_et": datetime.now(ET_TZ).isoformat(),
            "event": event_type,
            **payload,
        }
        with self.jsonl_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")

    def upsert_position(self, pos: TrackedPosition) -> None:
        if pos.initial_quantity <= 0:
            pos.initial_quantity = pos.quantity
        legs_data = [
            {
                "con_id": leg.con_id,
                "symbol": leg.symbol,
                "expiry": leg.expiry,
                "strike": leg.strike,
                "right": leg.right,
                "action": leg.action,
                "ratio": leg.ratio,
                "bid": leg.bid,
                "ask": leg.ask,
                "mid": leg.mid,
                "delta": leg.delta,
                "implied_vol": leg.implied_vol,
                "open_interest": leg.open_interest,
                "volume": leg.volume,
                "multiplier": leg.multiplier,
                "exchange": leg.exchange,
            }
            for leg in pos.legs
        ]
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO positions (
                    position_id, symbol, setup_type, strategy_type, expiry, dte,
                    quantity, entry_price, is_credit, max_loss_usd, max_profit_usd,
                    stop_loss_price, take_profit_price, opened_at, legs_json, status,
                    peak_pnl_pct, trailing_active, trailing_stop_pnl_pct, broker_order_id,
                    close_price, realized_pnl_usd, closed_at, close_reason,
                    origin, direction, rationale, thesis_note,
                    catalyst_score, catalyst_bias, catalyst_headline, catalyst_source,
                    catalyst_url, catalyst_events_json, underlying_entry_price,
                    iv_rank, iv_percentile, iv_hv_ratio, indicators_json, entry_bars_json,
                    initial_quantity, scaled_out, auto_manage_exits,
                    submitted_mid_price, avg_fill_price, entry_slippage_usd, exit_slippage_usd,
                    commission_usd, gross_pnl_usd, last_mark_price, unrealized_pnl_usd,
                    mae_pct, mfe_pct, post_exit_15m_price, post_exit_30m_price,
                    review_tags_json, review_note
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                ON CONFLICT(position_id) DO UPDATE SET
                    quantity = excluded.quantity,
                    entry_price = excluded.entry_price,
                    max_loss_usd = excluded.max_loss_usd,
                    max_profit_usd = excluded.max_profit_usd,
                    stop_loss_price = excluded.stop_loss_price,
                    take_profit_price = excluded.take_profit_price,
                    status = excluded.status,
                    peak_pnl_pct = excluded.peak_pnl_pct,
                    trailing_active = excluded.trailing_active,
                    trailing_stop_pnl_pct = excluded.trailing_stop_pnl_pct,
                    broker_order_id = excluded.broker_order_id,
                    close_price = excluded.close_price,
                    realized_pnl_usd = excluded.realized_pnl_usd,
                    closed_at = excluded.closed_at,
                    close_reason = excluded.close_reason,
                    scaled_out = excluded.scaled_out,
                    auto_manage_exits = excluded.auto_manage_exits,
                    avg_fill_price = excluded.avg_fill_price,
                    entry_slippage_usd = excluded.entry_slippage_usd,
                    exit_slippage_usd = excluded.exit_slippage_usd,
                    commission_usd = excluded.commission_usd,
                    gross_pnl_usd = excluded.gross_pnl_usd,
                    last_mark_price = excluded.last_mark_price,
                    unrealized_pnl_usd = excluded.unrealized_pnl_usd,
                    mae_pct = excluded.mae_pct,
                    mfe_pct = excluded.mfe_pct,
                    post_exit_15m_price = excluded.post_exit_15m_price,
                    post_exit_30m_price = excluded.post_exit_30m_price,
                    review_tags_json = excluded.review_tags_json,
                    review_note = excluded.review_note
                """,
                (
                    pos.position_id,
                    pos.symbol,
                    pos.setup_type,
                    pos.strategy_type,
                    pos.expiry,
                    pos.dte,
                    pos.quantity,
                    pos.entry_price,
                    1 if pos.is_credit else 0,
                    pos.max_loss_usd,
                    pos.max_profit_usd,
                    pos.stop_loss_price,
                    pos.take_profit_price,
                    pos.opened_at.isoformat(),
                    json.dumps(legs_data),
                    pos.status,
                    pos.peak_pnl_pct,
                    1 if pos.trailing_active else 0,
                    pos.trailing_stop_pnl_pct,
                    pos.broker_order_id,
                    pos.close_price,
                    pos.realized_pnl_usd,
                    pos.closed_at.isoformat() if pos.closed_at else None,
                    pos.close_reason,
                    pos.origin,
                    pos.direction,
                    pos.rationale,
                    pos.thesis_note,
                    pos.catalyst_score,
                    pos.catalyst_bias,
                    pos.catalyst_headline,
                    pos.catalyst_source,
                    pos.catalyst_url,
                    pos.catalyst_events_json,
                    pos.underlying_entry_price,
                    pos.iv_rank,
                    pos.iv_percentile,
                    pos.iv_hv_ratio,
                    pos.indicators_json,
                    pos.entry_bars_json,
                    pos.initial_quantity,
                    1 if pos.scaled_out else 0,
                    1 if pos.auto_manage_exits else 0,
                    pos.submitted_mid_price,
                    pos.avg_fill_price,
                    pos.entry_slippage_usd,
                    pos.exit_slippage_usd,
                    pos.commission_usd,
                    pos.gross_pnl_usd,
                    pos.last_mark_price,
                    pos.unrealized_pnl_usd,
                    pos.mae_pct,
                    pos.mfe_pct,
                    pos.post_exit_15m_price,
                    pos.post_exit_30m_price,
                    pos.review_tags_json,
                    pos.review_note,
                ),
            )
            conn.commit()

    def _row_to_position(self, row: sqlite3.Row) -> TrackedPosition:
        legs = [OptionLegSpec(**item) for item in json.loads(row["legs_json"])]
        opened = datetime.fromisoformat(row["opened_at"])
        closed = datetime.fromisoformat(row["closed_at"]) if row["closed_at"] else None
        keys = set(row.keys())
        return TrackedPosition(
            position_id=row["position_id"],
            symbol=row["symbol"],
            setup_type=row["setup_type"],
            strategy_type=row["strategy_type"],
            expiry=row["expiry"],
            dte=int(row["dte"]),
            quantity=int(row["quantity"]),
            entry_price=float(row["entry_price"]),
            is_credit=bool(row["is_credit"]),
            max_loss_usd=float(row["max_loss_usd"]),
            max_profit_usd=float(row["max_profit_usd"]),
            stop_loss_price=float(row["stop_loss_price"]),
            take_profit_price=float(row["take_profit_price"]),
            opened_at=opened,
            legs=legs,
            status=row["status"],
            peak_pnl_pct=float(row["peak_pnl_pct"]),
            trailing_active=bool(row["trailing_active"]),
            trailing_stop_pnl_pct=float(row["trailing_stop_pnl_pct"]),
            broker_order_id=row["broker_order_id"],
            close_price=float(row["close_price"]) if row["close_price"] is not None else None,
            realized_pnl_usd=(
                float(row["realized_pnl_usd"]) if row["realized_pnl_usd"] is not None else None
            ),
            closed_at=closed,
            close_reason=row["close_reason"] or "",
            origin=row["origin"] if "origin" in keys else "AUTO",
            direction=row["direction"] if "direction" in keys else "BULLISH",
            rationale=row["rationale"] if "rationale" in keys else "",
            thesis_note=row["thesis_note"] if "thesis_note" in keys else "",
            catalyst_score=float(row["catalyst_score"]) if "catalyst_score" in keys else 0.0,
            catalyst_bias=row["catalyst_bias"] if "catalyst_bias" in keys else "NEUTRAL",
            catalyst_headline=row["catalyst_headline"] if "catalyst_headline" in keys else "",
            catalyst_source=row["catalyst_source"] if "catalyst_source" in keys else "",
            catalyst_url=row["catalyst_url"] if "catalyst_url" in keys else "",
            catalyst_events_json=row["catalyst_events_json"] if "catalyst_events_json" in keys else "[]",
            underlying_entry_price=(
                float(row["underlying_entry_price"]) if "underlying_entry_price" in keys else 0.0
            ),
            iv_rank=float(row["iv_rank"]) if "iv_rank" in keys else 0.0,
            iv_percentile=float(row["iv_percentile"]) if "iv_percentile" in keys else 0.0,
            iv_hv_ratio=float(row["iv_hv_ratio"]) if "iv_hv_ratio" in keys else 1.0,
            indicators_json=row["indicators_json"] if "indicators_json" in keys else "{}",
            entry_bars_json=row["entry_bars_json"] if "entry_bars_json" in keys else "[]",
            initial_quantity=(
                int(row["initial_quantity"]) if "initial_quantity" in keys else int(row["quantity"])
            ),
            scaled_out=bool(row["scaled_out"]) if "scaled_out" in keys else False,
            auto_manage_exits=bool(row["auto_manage_exits"]) if "auto_manage_exits" in keys else True,
            submitted_mid_price=(
                float(row["submitted_mid_price"]) if "submitted_mid_price" in keys else 0.0
            ),
            avg_fill_price=(
                float(row["avg_fill_price"])
                if "avg_fill_price" in keys and row["avg_fill_price"] is not None
                else None
            ),
            entry_slippage_usd=(
                float(row["entry_slippage_usd"]) if "entry_slippage_usd" in keys else 0.0
            ),
            exit_slippage_usd=(
                float(row["exit_slippage_usd"]) if "exit_slippage_usd" in keys else 0.0
            ),
            commission_usd=float(row["commission_usd"]) if "commission_usd" in keys else 0.0,
            gross_pnl_usd=(
                float(row["gross_pnl_usd"])
                if "gross_pnl_usd" in keys and row["gross_pnl_usd"] is not None
                else None
            ),
            last_mark_price=(
                float(row["last_mark_price"])
                if "last_mark_price" in keys and row["last_mark_price"] is not None
                else None
            ),
            unrealized_pnl_usd=(
                float(row["unrealized_pnl_usd"]) if "unrealized_pnl_usd" in keys else 0.0
            ),
            mae_pct=float(row["mae_pct"]) if "mae_pct" in keys else 0.0,
            mfe_pct=float(row["mfe_pct"]) if "mfe_pct" in keys else 0.0,
            post_exit_15m_price=(
                float(row["post_exit_15m_price"])
                if "post_exit_15m_price" in keys and row["post_exit_15m_price"] is not None
                else None
            ),
            post_exit_30m_price=(
                float(row["post_exit_30m_price"])
                if "post_exit_30m_price" in keys and row["post_exit_30m_price"] is not None
                else None
            ),
            review_tags_json=row["review_tags_json"] if "review_tags_json" in keys else "[]",
            review_note=row["review_note"] if "review_note" in keys else "",
        )

    def get_positions(self, statuses: tuple[str, ...] = ("OPEN",)) -> list[TrackedPosition]:
        placeholders = ",".join("?" for _ in statuses)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM positions WHERE status IN ({placeholders}) ORDER BY opened_at ASC",
                statuses,
            ).fetchall()
        return [self._row_to_position(r) for r in rows]

    def get_all_positions(
        self, days: int | None = None, origin: str = "ALL"
    ) -> list[TrackedPosition]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM positions ORDER BY opened_at DESC"
            ).fetchall()
        out = [self._row_to_position(r) for r in rows]
        if origin.upper() in ("AUTO", "MANUAL"):
            out = [p for p in out if p.origin.upper() == origin.upper()]
        if days is not None and days > 0:
            cutoff = datetime.now(ET_TZ) - timedelta(days=days)
            out = [
                p
                for p in out
                if (p.opened_at if p.opened_at.tzinfo else p.opened_at.replace(tzinfo=ET_TZ))
                >= cutoff
            ]
        return out

    def get_position(self, position_id: str) -> TrackedPosition | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM positions WHERE position_id = ?", (position_id,)
            ).fetchone()
        return self._row_to_position(row) if row else None

    def update_review_tags(self, position_id: str, tags: list[str], review_note: str) -> TrackedPosition | None:
        pos = self.get_position(position_id)
        if not pos:
            return None
        clean_tags = [t.strip() for t in tags if t and t.strip()]
        pos.review_tags_json = json.dumps(clean_tags)
        pos.review_note = review_note.strip()
        self.upsert_position(pos)
        self.append_event(
            "REVIEW_UPDATED",
            {"position_id": position_id, "tags": clean_tags, "note": pos.review_note},
        )
        return pos

    def set_daily_halt(self, trade_date: str, reason: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO daily_state (trade_date, halted, halt_reason)
                VALUES (?, 1, ?)
                ON CONFLICT(trade_date) DO UPDATE SET
                    halted = 1,
                    halt_reason = excluded.halt_reason
                """,
                (trade_date, reason),
            )
            conn.commit()
        self.append_event("CIRCUIT_BREAKER_HALT", {"trade_date": trade_date, "reason": reason})

    def set_scanner_paused(self, paused: bool, trade_date: str | None = None) -> None:
        date_key = trade_date or datetime.now(ET_TZ).strftime("%Y-%m-%d")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO daily_state (trade_date, scanner_paused)
                VALUES (?, ?)
                ON CONFLICT(trade_date) DO UPDATE SET
                    scanner_paused = excluded.scanner_paused
                """,
                (date_key, 1 if paused else 0),
            )
            conn.commit()
        self.append_event("SCANNER_PAUSE_TOGGLED", {"trade_date": date_key, "paused": paused})

    def is_scanner_paused(self, trade_date: str | None = None) -> bool:
        date_key = trade_date or datetime.now(ET_TZ).strftime("%Y-%m-%d")
        with self._connect() as conn:
            row = conn.execute(
                "SELECT scanner_paused FROM daily_state WHERE trade_date = ?",
                (date_key,),
            ).fetchone()
        return bool(row["scanner_paused"]) if row and "scanner_paused" in row.keys() else False

    def record_watchlist_snapshot(
        self, candidates: list[WatchlistCandidate], ts_et: datetime | None = None
    ) -> None:
        stamp = (ts_et or datetime.now(ET_TZ)).isoformat()
        with self._connect() as conn:
            conn.execute("DELETE FROM watchlist_snapshots")
            for c in candidates:
                conn.execute(
                    """
                    INSERT INTO watchlist_snapshots (
                        ts_et, symbol, pinned, last_price, gap_pct, rvol,
                        catalyst_score, catalyst_bias, top_headline,
                        option_spread_pct, atm_open_interest, option_volume, composite_score
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        stamp,
                        c.symbol,
                        1 if c.pinned else 0,
                        c.last_price,
                        c.gap_pct,
                        c.rvol,
                        c.catalyst_score,
                        c.catalyst_bias.value,
                        c.top_headline,
                        c.option_spread_pct,
                        c.atm_open_interest,
                        c.option_volume,
                        c.composite_score,
                    ),
                )
            conn.commit()

    def get_latest_watchlist(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM watchlist_snapshots ORDER BY pinned DESC, composite_score DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def record_decision(self, entry: DecisionLogEntry) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO decision_log (
                    decision_id, ts_et, symbol, origin, setup_type, strategy_type,
                    direction, approved, quantity, allowed_risk_usd, total_max_risk_usd,
                    reasons_json, rationale, catalyst_score, catalyst_headline,
                    iv_rank, dte, expiry, entry_limit_price
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry.decision_id,
                    entry.ts_et.isoformat(),
                    entry.symbol,
                    entry.origin,
                    entry.setup_type,
                    entry.strategy_type,
                    entry.direction,
                    1 if entry.approved else 0,
                    entry.quantity,
                    entry.allowed_risk_usd,
                    entry.total_max_risk_usd,
                    json.dumps(entry.reasons),
                    entry.rationale,
                    entry.catalyst_score,
                    entry.catalyst_headline,
                    entry.iv_rank,
                    entry.dte,
                    entry.expiry,
                    entry.entry_limit_price,
                ),
            )
            conn.commit()

    def get_recent_decisions(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM decision_log ORDER BY ts_et DESC LIMIT ?",
                (limit,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["approved"] = bool(d["approved"])
            d["reasons"] = json.loads(d.pop("reasons_json", "[]"))
            out.append(d)
        return out

    def get_daily_stats(
        self, trade_date: str | None = None, unrealized_pnl_usd: float | None = None
    ) -> DailyRiskStats:
        date_key = trade_date or datetime.now(ET_TZ).strftime("%Y-%m-%d")
        with self._connect() as conn:
            closed_rows = conn.execute(
                """
                SELECT realized_pnl_usd, closed_at FROM positions
                WHERE status = 'CLOSED' AND substr(opened_at, 1, 10) = ?
                ORDER BY closed_at ASC, opened_at ASC
                """,
                (date_key,),
            ).fetchall()
            open_rows = conn.execute(
                """
                SELECT unrealized_pnl_usd FROM positions
                WHERE status IN ('OPEN', 'WORKING', 'PARTIAL', 'CLOSING')
                """
            ).fetchall()
            state_row = conn.execute(
                "SELECT halted, halt_reason FROM daily_state WHERE trade_date = ?",
                (date_key,),
            ).fetchone()

        realized = 0.0
        wins = 0
        losses = 0
        streak = 0
        for row in closed_rows:
            pnl = float(row["realized_pnl_usd"] or 0.0)
            realized += pnl
            if pnl < 0:
                losses += 1
                streak += 1
            elif pnl > 0:
                wins += 1
                streak = 0

        if unrealized_pnl_usd is None:
            unrealized_pnl_usd = sum(float(r["unrealized_pnl_usd"] or 0.0) for r in open_rows)

        halted = bool(state_row["halted"]) if state_row else False
        halt_reason = str(state_row["halt_reason"]) if state_row else ""
        return DailyRiskStats(
            trade_date=date_key,
            realized_pnl_usd=round(realized, 2),
            unrealized_pnl_usd=round(unrealized_pnl_usd, 2),
            consecutive_losses=streak,
            trades_today=len(closed_rows),
            wins_today=wins,
            losses_today=losses,
            halted=halted,
            halt_reason=halt_reason,
        )

    def compute_analytics_summary(
        self, days: int | None = None, origin: str = "ALL"
    ) -> dict[str, Any]:
        """Compute 5-angle performance analytics: equity curve, strategy/setup, news buckets,
        ticker/time-of-day, and exit/MAE/MFE/regret breakdowns."""
        positions = self.get_all_positions(days=days, origin=origin)
        closed = [p for p in positions if p.status == "CLOSED"]
        # Sort chronological for equity curve
        closed_chrono = sorted(
            closed, key=lambda p: p.closed_at or p.opened_at
        )

        total_net = 0.0
        total_gross = 0.0
        total_comm = 0.0
        wins = 0
        losses = 0
        win_sum = 0.0
        loss_sum = 0.0
        hold_mins: list[float] = []
        equity_curve: list[dict[str, Any]] = []
        peak_eq = 0.0
        max_dd = 0.0

        by_strategy: dict[str, dict[str, Any]] = {}
        by_setup: dict[str, dict[str, Any]] = {}
        by_ticker: dict[str, dict[str, Any]] = {}
        by_hour: dict[str, dict[str, Any]] = {}
        by_exit: dict[str, dict[str, Any]] = {}
        by_catalyst_bucket: dict[str, dict[str, Any]] = {
            "Low (0-3)": {"bucket": "Low (0-3)", "trades": 0, "wins": 0, "net_pnl": 0.0},
            "Medium (3-7)": {"bucket": "Medium (3-7)", "trades": 0, "wins": 0, "net_pnl": 0.0},
            "High News (7-10)": {"bucket": "High News (7-10)", "trades": 0, "wins": 0, "net_pnl": 0.0},
        }
        mae_vals: list[float] = []
        mfe_vals: list[float] = []

        def _acc(bucket_map: dict[str, dict[str, Any]], key: str, pnl: float, hold: float) -> None:
            item = bucket_map.setdefault(
                key,
                {
                    "key": key,
                    "trades": 0,
                    "wins": 0,
                    "losses": 0,
                    "net_pnl": 0.0,
                    "gross_win": 0.0,
                    "gross_loss": 0.0,
                    "hold_sum": 0.0,
                },
            )
            item["trades"] += 1
            item["net_pnl"] = round(item["net_pnl"] + pnl, 2)
            item["hold_sum"] += hold
            if pnl > 0:
                item["wins"] += 1
                item["gross_win"] += pnl
            elif pnl < 0:
                item["losses"] += 1
                item["gross_loss"] += abs(pnl)

        for p in closed_chrono:
            net = float(p.realized_pnl_usd or 0.0)
            gross = float(p.gross_pnl_usd if p.gross_pnl_usd is not None else net)
            comm = float(p.commission_usd or 0.0)
            total_net += net
            total_gross += gross
            total_comm += comm

            if net > 0:
                wins += 1
                win_sum += net
            elif net < 0:
                losses += 1
                loss_sum += abs(net)

            hold = 0.0
            if p.closed_at:
                hold = max(0.0, (p.closed_at - p.opened_at).total_seconds() / 60.0)
                hold_mins.append(hold)

            peak_eq = max(peak_eq, total_net)
            dd = round(total_net - peak_eq, 2)
            max_dd = min(max_dd, dd)
            equity_curve.append(
                {
                    "position_id": p.position_id,
                    "symbol": p.symbol,
                    "ts": (p.closed_at or p.opened_at).isoformat(),
                    "equity_usd": round(total_net, 2),
                    "drawdown_usd": dd,
                    "trade_pnl_usd": round(net, 2),
                    "origin": p.origin,
                }
            )

            _acc(by_strategy, p.strategy_type, net, hold)
            _acc(by_setup, p.setup_type, net, hold)
            _acc(by_ticker, p.symbol, net, hold)

            hour_lbl = p.opened_at.strftime("%H:00")
            _acc(by_hour, hour_lbl, net, hold)

            exit_cat = self._categorize_exit_reason(p.close_reason)
            _acc(by_exit, exit_cat, net, hold)

            if p.catalyst_score >= 7.0:
                bkey = "High News (7-10)"
            elif p.catalyst_score >= 3.0:
                bkey = "Medium (3-7)"
            else:
                bkey = "Low (0-3)"
            cb = by_catalyst_bucket[bkey]
            cb["trades"] += 1
            cb["net_pnl"] = round(cb["net_pnl"] + net, 2)
            if net > 0:
                cb["wins"] += 1

            mae_vals.append(float(p.mae_pct or 0.0))
            mfe_vals.append(float(p.mfe_pct or 0.0))

        def _finalize(m: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
            rows = []
            for v in m.values():
                tr = v["trades"]
                pf = round(v["gross_win"] / v["gross_loss"], 2) if v["gross_loss"] > 0 else (99.0 if v["gross_win"] > 0 else 0.0)
                rows.append(
                    {
                        "key": v["key"],
                        "trades": tr,
                        "wins": v["wins"],
                        "losses": v["losses"],
                        "win_rate_pct": round((v["wins"] / tr) * 100.0, 1) if tr else 0.0,
                        "net_pnl": round(v["net_pnl"], 2),
                        "profit_factor": pf,
                        "expectancy": round(v["net_pnl"] / tr, 2) if tr else 0.0,
                        "avg_hold_mins": round(v["hold_sum"] / tr, 1) if tr else 0.0,
                    }
                )
            return sorted(rows, key=lambda r: r["net_pnl"], reverse=True)

        n_closed = len(closed_chrono)
        profit_factor = round(win_sum / loss_sum, 2) if loss_sum > 0 else (99.0 if win_sum > 0 else 0.0)
        catalyst_rows = []
        for cb in by_catalyst_bucket.values():
            tr = cb["trades"]
            catalyst_rows.append(
                {
                    **cb,
                    "win_rate_pct": round((cb["wins"] / tr) * 100.0, 1) if tr else 0.0,
                }
            )

        return {
            "summary": {
                "closed_trades": n_closed,
                "wins": wins,
                "losses": losses,
                "win_rate_pct": round((wins / n_closed) * 100.0, 1) if n_closed else 0.0,
                "net_pnl_usd": round(total_net, 2),
                "gross_pnl_usd": round(total_gross, 2),
                "commissions_usd": round(total_comm, 2),
                "profit_factor": profit_factor,
                "expectancy_usd": round(total_net / n_closed, 2) if n_closed else 0.0,
                "avg_hold_mins": round(sum(hold_mins) / len(hold_mins), 1) if hold_mins else 0.0,
                "max_drawdown_usd": round(max_dd, 2),
                "avg_mae_pct": round((sum(mae_vals) / len(mae_vals)) * 100.0, 1) if mae_vals else 0.0,
                "avg_mfe_pct": round((sum(mfe_vals) / len(mfe_vals)) * 100.0, 1) if mfe_vals else 0.0,
            },
            "equity_curve": equity_curve,
            "by_strategy": _finalize(by_strategy),
            "by_setup": _finalize(by_setup),
            "by_ticker": _finalize(by_ticker),
            "by_hour": sorted(_finalize(by_hour), key=lambda r: r["key"]),
            "by_exit": _finalize(by_exit),
            "by_catalyst_bucket": catalyst_rows,
        }

    @staticmethod
    def _categorize_exit_reason(reason: str) -> str:
        r = reason.lower()
        if "trailing" in r:
            return "Trailing Profit Stop"
        if "scale-out" in r or "scale out" in r:
            return "50% Runner Scale-Out"
        if "45m" in r or "theta" in r:
            return "45m Theta Time-Stop"
        if "50% profit" in r or "take-profit" in r or "target" in r:
            return "Profit Target"
        if "stop-loss" in r or "stop loss" in r:
            return "Hard Stop-Loss"
        if "eod" in r or "15:50" in r:
            return "15:50 ET EOD Flatten"
        if "manual" in r or "cockpit" in r:
            return "Manual Close"
        return "Other / Flatten"

    def generate_daily_audit(self, trade_date: str | None = None) -> tuple[Path, str]:
        date_key = trade_date or datetime.now(ET_TZ).strftime("%Y-%m-%d")
        stats = self.get_daily_stats(date_key)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM positions WHERE substr(opened_at, 1, 10) = ? ORDER BY opened_at ASC",
                (date_key,),
            ).fetchall()
        positions = [self._row_to_position(r) for r in rows]

        win_rate = (
            (stats.wins_today / stats.trades_today) * 100.0 if stats.trades_today > 0 else 0.0
        )
        lines = [
            f"# Daily Trading Audit — {date_key} (ET)",
            "",
            f"- **Closed Trades**: {stats.trades_today} (Wins: {stats.wins_today}, Losses: {stats.losses_today}, Win Rate: {win_rate:.1f}%)",
            f"- **Realized Net PnL (USD)**: ${stats.realized_pnl_usd:,.2f}",
            f"- **Consecutive Losses**: {stats.consecutive_losses}",
            f"- **Circuit Breaker Halted**: {'YES — ' + stats.halt_reason if stats.halted else 'No'}",
            "",
            "## Positions",
            "",
            "| ID | Origin | Symbol | Setup | Strategy | Expiry | Qty | Entry | Exit | Comm | Net PnL (USD) | Status | Reason |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- | :--- |",
        ]
        for p in positions:
            exit_str = f"{p.close_price:.2f}" if p.close_price is not None else "-"
            pnl_str = f"${p.realized_pnl_usd:,.2f}" if p.realized_pnl_usd is not None else "-"
            lines.append(
                f"| {p.position_id} | {p.origin} | {p.symbol} | {p.setup_type} | {p.strategy_type} | "
                f"{p.expiry} | {p.quantity} | {p.entry_price:.2f} | {exit_str} | "
                f"${p.commission_usd:.2f} | {pnl_str} | {p.status} | {p.close_reason} |"
            )
        if not positions:
            lines.append("| - | - | - | - | No trades recorded today | - | 0 | - | - | - | - | - | - |")

        report = "\n".join(lines) + "\n"
        out_path = self.audit_dir / f"audit_{date_key}.md"
        out_path.write_text(report, encoding="utf-8")
        return out_path, report
