"""SQLite persistence: command queue, event journal, seen-event keys and settings.

One connection guarded by a lock (sync tools run in worker threads). WAL journal so the
file survives container restarts on the persistent disk (``/config``).
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS commands (
    cmd_id       INTEGER PRIMARY KEY,
    created_at   REAL NOT NULL,
    expires_at   REAL NOT NULL,
    type         TEXT NOT NULL,
    payload      TEXT NOT NULL,
    source       TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL,              -- queued | sent | done | failed | expired | unknown | dry
    sent_count   INTEGER NOT NULL DEFAULT 0,
    last_sent_at REAL,
    acked_at     REAL,
    message      TEXT NOT NULL DEFAULT '',
    result       TEXT
);
CREATE INDEX IF NOT EXISTS commands_status ON commands(status);
CREATE INDEX IF NOT EXISTS commands_status_type ON commands(status, type, cmd_id);
CREATE TABLE IF NOT EXISTS events (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    ts    REAL NOT NULL,
    type  TEXT NOT NULL,
    data  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS seen_events (
    key   TEXT PRIMARY KEY,
    ts    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

OPEN_STATUSES = ("queued", "sent")


class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            if self.path != ":memory:":
                self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
            self._db.executescript(SCHEMA)
        self._last_id = 0

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ------------------------------------------------------------------ settings
    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set_setting(self, key: str, value: Any) -> None:
        with self._lock:
            self._db.execute("INSERT INTO settings(key, value) VALUES(?, ?) "
                             "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))

    # ------------------------------------------------------------------ commands
    def _next_id(self) -> int:
        # Time based (ms) so ids keep growing even if the database is wiped; the EA keeps a
        # list of executed ids and must never see an old id again.
        with self._lock:
            row = self._db.execute("SELECT MAX(cmd_id) AS m FROM commands").fetchone()
            last = max(self._last_id, int(row["m"] or 0))
            new = max(int(time.time() * 1000), last + 1)
            self._last_id = new
            return new

    def add_command(self, ctype: str, payload: dict, *, ttl_s: float, source: str = "",
                    status: str = "queued") -> dict:
        with self._lock:
            cmd_id = self._next_id()
            now = time.time()
            self._db.execute(
                "INSERT INTO commands(cmd_id, created_at, expires_at, type, payload, source, status) "
                "VALUES(?,?,?,?,?,?,?)",
                (cmd_id, now, now + ttl_s, ctype, json.dumps(payload), source, status))
            return self.get_command(cmd_id)  # type: ignore[return-value]

    def get_command(self, cmd_id: int) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM commands WHERE cmd_id=?", (cmd_id,)).fetchone()
        return _cmd(row) if row else None

    def open_commands(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM commands WHERE status IN ('queued','sent') ORDER BY cmd_id").fetchall()
        return [_cmd(r) for r in rows]

    def mark_sent(self, cmd_ids: list[int]) -> None:
        if not cmd_ids:
            return
        now = time.time()
        with self._lock:
            self._db.executemany(
                "UPDATE commands SET status='sent', sent_count=sent_count+1, last_sent_at=? "
                "WHERE cmd_id=? AND status IN ('queued','sent')", [(now, i) for i in cmd_ids])

    def finish(self, cmd_id: int, status: str, message: str = "", result: Any = None) -> bool:
        """Set a final status once. Returns True only for the first transition (idempotent)."""
        with self._lock:
            cur = self._db.execute(
                "UPDATE commands SET status=?, message=?, acked_at=?, result=COALESCE(?, result) "
                "WHERE cmd_id=? AND status IN ('queued','sent')",
                (status, message[:500], time.time(), json.dumps(result) if result is not None else None, cmd_id))
            return cur.rowcount == 1

    def resolve_unknown(self, cmd_id: int, status: str, message: str) -> bool:
        """Reconcile only: an ``unknown`` command whose outcome was found in the EA's position list. True once."""
        with self._lock:
            cur = self._db.execute("UPDATE commands SET status=?, message=? WHERE cmd_id=? AND status='unknown'",
                                   (status, message[:500], cmd_id))
            return cur.rowcount == 1

    def unreconciled(self, ts: float, statuses: tuple[str, ...], types: tuple[str, ...], *, after: int = 0,
                     limit: int = 200) -> list[dict]:
        """One page (cmd_id > ``after``) of commands of the given statuses + types not yet marked
        ``reconcile:<cmd_id>`` in ``seen_events``. Callers page until a page comes back empty (never truncated)."""
        s_marks, t_marks = ",".join("?" * len(statuses)), ",".join("?" * len(types))
        with self._lock:
            rows = self._db.execute(
                f"SELECT c.* FROM commands c WHERE c.status IN ({s_marks}) AND c.type IN ({t_marks}) "
                "AND c.cmd_id>? AND c.created_at>=? AND NOT EXISTS (SELECT 1 FROM seen_events s "
                "WHERE s.key = 'reconcile:' || c.cmd_id) ORDER BY c.cmd_id LIMIT ?",
                (*statuses, *types, after, ts, limit)).fetchall()
        return [_cmd(r) for r in rows]

    def attach_result(self, cmd_id: int, result: Any) -> None:
        with self._lock:
            self._db.execute("UPDATE commands SET result=? WHERE cmd_id=?", (json.dumps(result), cmd_id))

    def recent_commands(self, limit: int = 20) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM commands ORDER BY cmd_id DESC LIMIT ?", (limit,)).fetchall()
        return [_cmd(r) for r in rows]

    # ------------------------------------------------------------------ events
    def seen(self, key: str) -> bool:
        """Mark ``key`` as seen; True if it was already seen (EA re-sends events after a failed sync)."""
        with self._lock:
            cur = self._db.execute("INSERT OR IGNORE INTO seen_events(key, ts) VALUES(?, ?)", (key, time.time()))
            return cur.rowcount == 0

    def log_event(self, etype: str, data: Any) -> None:
        with self._lock:
            self._db.execute("INSERT INTO events(ts, type, data) VALUES(?,?,?)",
                             (time.time(), etype, json.dumps(data, ensure_ascii=False)))

    def recent_events(self, limit: int = 50) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{"id": r["id"], "ts": r["ts"], "type": r["type"], "data": json.loads(r["data"])} for r in rows]

    def events_since(self, ts: float, etype: str, limit: int = 2000) -> list[dict]:
        """Events of one type at or after ``ts`` (oldest first). Used by the admin UI (today's P/L)."""
        with self._lock:
            rows = self._db.execute("SELECT * FROM events WHERE type=? AND ts>=? ORDER BY id LIMIT ?",
                                    (etype, ts, limit)).fetchall()
        return [{"id": r["id"], "ts": r["ts"], "type": r["type"], "data": json.loads(r["data"])} for r in rows]

    def prune(self, keep_days: float = 30.0) -> None:
        cutoff = time.time() - keep_days * 86400
        with self._lock:
            self._db.execute("DELETE FROM seen_events WHERE ts < ?", (cutoff,))
            self._db.execute("DELETE FROM events WHERE ts < ?", (cutoff,))


def _cmd(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["payload"] = json.loads(d["payload"])
    d["result"] = json.loads(d["result"]) if d.get("result") else None
    return d
