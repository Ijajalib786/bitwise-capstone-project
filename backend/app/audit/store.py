"""The audit record: every run, every event and every reviewer decision, in SQLite.

One short-lived connection per call, so any thread can write. WAL mode lets the graph's
checkpointer and these writes share the file. Nothing here stores SQL or email text.
"""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.models.reports import ReviewDecision
from app.models.state import RequestState, RunEvent, RunStatus

_SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    run_id        TEXT PRIMARY KEY,
    status        TEXT NOT NULL,
    category      TEXT,
    source_name   TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    row_count     INTEGER NOT NULL DEFAULT 0,
    flag_count    INTEGER NOT NULL DEFAULT 0,
    error         TEXT,
    package_path  TEXT,
    reviewer      TEXT,
    decision      TEXT,
    decided_at    TEXT
);
CREATE TABLE IF NOT EXISTS events (
    seq     INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id  TEXT NOT NULL,
    ts      TEXT NOT NULL,
    node    TEXT NOT NULL,
    level   TEXT NOT NULL,
    message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_run ON events (run_id, seq);
CREATE TABLE IF NOT EXISTS decisions (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id    TEXT NOT NULL,
    ts        TEXT NOT NULL,
    reviewer  TEXT NOT NULL,
    kind      TEXT NOT NULL,
    reason    TEXT,
    note      TEXT,
    edits     TEXT NOT NULL DEFAULT '[]',
    outcome   TEXT NOT NULL,
    detail    TEXT
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

ACTIVE = (RunStatus.RECEIVED.value, RunStatus.PROCESSING.value)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class AuditStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._tx() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
        with self._tx() as conn:
            conn.executescript(_SCHEMA)

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=10000")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # --- runs -----------------------------------------------------------------------------

    def create_request(self, run_id: str, source_name: str | None) -> None:
        now = _now()
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO requests (run_id, status, source_name, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (run_id, RunStatus.RECEIVED.value, source_name, now, now),
            )

    def sync_from_state(self, state: RequestState) -> None:
        """Copy the facts a list or an audit needs. Never the SQL or the email."""
        with self._tx() as conn:
            conn.execute(
                "UPDATE requests SET status=?, category=?, row_count=?, flag_count=?, error=?, "
                "package_path=?, updated_at=? WHERE run_id=?",
                (
                    state.status.value,
                    state.classification.category if state.classification else None,
                    len(state.extraction.records),
                    len(state.flags),
                    state.error,
                    state.package_path,
                    _now(),
                    state.run_id,
                ),
            )

    def set_status(self, run_id: str, status: RunStatus, error: str | None = None) -> None:
        with self._tx() as conn:
            conn.execute(
                "UPDATE requests SET status=?, error=COALESCE(?, error), updated_at=? "
                "WHERE run_id=?",
                (status.value, error, _now(), run_id),
            )

    def get_request(self, run_id: str) -> dict[str, Any] | None:
        with self._tx() as conn:
            row = conn.execute("SELECT * FROM requests WHERE run_id=?", (run_id,)).fetchone()
        return dict(row) if row else None

    def list_requests(
        self, status: str | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[list[dict[str, Any]], int]:
        where, args = ("WHERE status=?", [status]) if status else ("", [])
        with self._tx() as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM requests {where}", args).fetchone()[0]
            rows = conn.execute(
                f"SELECT * FROM requests {where} ORDER BY created_at DESC, run_id LIMIT ? OFFSET ?",
                [*args, limit, offset],
            ).fetchall()
        return [dict(r) for r in rows], total

    def mark_interrupted(self) -> list[str]:
        """Runs still marked as working when the server starts were cut off by a restart."""
        with self._tx() as conn:
            ids = [
                r[0]
                for r in conn.execute(
                    f"SELECT run_id FROM requests WHERE status IN ({','.join('?' * len(ACTIVE))})",
                    ACTIVE,
                )
            ]
            conn.execute(
                f"UPDATE requests SET status=?, error=?, updated_at=? "
                f"WHERE status IN ({','.join('?' * len(ACTIVE))})",
                (RunStatus.FAILED.value, "Interrupted by a restart.", _now(), *ACTIVE),
            )
        return ids

    # --- events ---------------------------------------------------------------------------

    def add_event(self, run_id: str, event: RunEvent) -> int:
        with self._tx() as conn:
            cursor = conn.execute(
                "INSERT INTO events (run_id, ts, node, level, message) VALUES (?, ?, ?, ?, ?)",
                (run_id, event.timestamp.isoformat(), event.node, event.level, event.message),
            )
            return int(cursor.lastrowid)

    def events_after(self, run_id: str, seq: int = 0, limit: int = 500) -> list[dict[str, Any]]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT seq, ts, node, level, message FROM events "
                "WHERE run_id=? AND seq>? ORDER BY seq LIMIT ?",
                (run_id, seq, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    # --- decisions ------------------------------------------------------------------------

    def record_decision(
        self, run_id: str, decision: ReviewDecision, outcome: str, detail: str | None = None
    ) -> None:
        """Every decision is kept, accepted or refused. `outcome` is 'accepted' or 'refused'."""
        edits = json.dumps([e.model_dump(mode="json") for e in decision.edits])
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO decisions (run_id, ts, reviewer, kind, reason, note, edits, outcome, "
                "detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    decision.timestamp.isoformat(),
                    decision.reviewer,
                    decision.decision.value,
                    decision.reason,
                    decision.note,
                    edits,
                    outcome,
                    detail,
                ),
            )
            if outcome == "accepted":
                conn.execute(
                    "UPDATE requests SET reviewer=?, decision=?, decided_at=? WHERE run_id=?",
                    (
                        decision.reviewer,
                        decision.decision.value,
                        decision.timestamp.isoformat(),
                        run_id,
                    ),
                )

    def decisions(self, run_id: str) -> list[dict[str, Any]]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT * FROM decisions WHERE run_id=? ORDER BY id", (run_id,)
            ).fetchall()
        return [{**dict(r), "edits": json.loads(r["edits"])} for r in rows]

    # --- settings -------------------------------------------------------------------------

    def get_setting(self, key: str) -> str | None:
        with self._tx() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def set_setting(self, key: str, value: str) -> None:
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
