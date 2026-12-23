"""SQLite persistence: scanned mail, extracted codes, Telegram offsets."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    message_id          TEXT PRIMARY KEY,
    uid                 INTEGER,
    sender              TEXT,
    subject             TEXT,
    received_at         TEXT,
    code                TEXT,
    confidence          TEXT,
    bank                TEXT,
    created_at          TEXT NOT NULL,
    telegram_message_id INTEGER,
    chat_id             INTEGER,
    forwarded_at        TEXT,
    deleted             INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_messages_code ON messages (code, created_at);
CREATE TABLE IF NOT EXISTS calls (
    id             TEXT PRIMARY KEY,
    sid            TEXT,
    kind           TEXT NOT NULL,
    phone          TEXT NOT NULL,
    name           TEXT,
    company        TEXT,
    digits         INTEGER,
    card_type      TEXT,
    last4          TEXT,
    script         TEXT,
    status         TEXT NOT NULL,
    stage          TEXT,
    data           TEXT,
    code           TEXT,
    recording_path TEXT,
    chat_id        INTEGER,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_calls_created ON calls (created_at DESC);
"""


@dataclass(frozen=True)
class CodeRecord:
    message_id: str
    code: str
    confidence: str
    bank: str
    sender: str
    subject: str
    received_at: str
    created_at: str
    forwarded_at: str | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript(_SCHEMA)

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA busy_timeout=10000")
            yield db
            db.commit()
        finally:
            db.close()

    # -- meta ---------------------------------------------------------------
    def get_meta(self, key: str, default: str | None = None) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def delete_meta(self, key: str) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM meta WHERE key = ?", (key,))

    # -- messages -----------------------------------------------------------
    def has_message(self, message_id: str) -> bool:
        with self._connect() as db:
            row = db.execute(
                "SELECT 1 FROM messages WHERE message_id = ?", (message_id,)
            ).fetchone()
        return row is not None

    def record_message(
        self,
        *,
        message_id: str,
        uid: int,
        sender: str,
        subject: str,
        received_at: str,
        code: str | None = None,
        confidence: str | None = None,
        bank: str = "",
    ) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO messages"
                "(message_id, uid, sender, subject, received_at, code, confidence, bank, created_at)"
                " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    message_id, uid, sender[:200], subject[:300], received_at,
                    code, confidence, bank, _now(),
                ),
            )

    def mark_forwarded(self, message_id: str, chat_id: int | None, telegram_message_id: int | None) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE messages SET forwarded_at = ?, chat_id = ?, telegram_message_id = ?"
                " WHERE message_id = ?",
                (_now(), chat_id, telegram_message_id, message_id),
            )

    def due_for_deletion(self, older_than_iso: str) -> list[sqlite3.Row]:
        with self._connect() as db:
            return db.execute(
                "SELECT message_id, chat_id, telegram_message_id FROM messages"
                " WHERE forwarded_at IS NOT NULL AND forwarded_at < ?"
                " AND deleted = 0 AND telegram_message_id IS NOT NULL",
                (older_than_iso,),
            ).fetchall()

    def mark_deleted(self, message_id: str) -> None:
        with self._connect() as db:
            db.execute("UPDATE messages SET deleted = 1 WHERE message_id = ?", (message_id,))

    def last_uid(self) -> int | None:
        raw = self.get_meta("last_uid")
        return int(raw) if raw else None

    def set_last_uid(self, uid: int) -> None:
        self.set_meta("last_uid", str(uid))

    # -- queries ------------------------------------------------------------
    def recent_codes(self, limit: int = 5) -> list[CodeRecord]:
        return self.codes_page(limit, 0)

    def codes_page(self, limit: int = 20, offset: int = 0) -> list[CodeRecord]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT message_id, code, confidence, bank, sender, subject,"
                " received_at, created_at, forwarded_at FROM messages"
                " WHERE code IS NOT NULL ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return [CodeRecord(**dict(row)) for row in rows]

    def stats(self) -> dict[str, int]:
        with self._connect() as db:
            scanned = db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            codes = db.execute("SELECT COUNT(*) FROM messages WHERE code IS NOT NULL").fetchone()[0]
        return {"scanned": scanned, "codes": codes}

    # -- voice calls --------------------------------------------------------
    def create_call(self, **fields) -> None:
        fields.setdefault("status", "queued")
        fields.setdefault("data", "{}")
        now = _now()
        columns = ", ".join(fields)
        placeholders = ", ".join("?" for _ in fields)
        with self._connect() as db:
            db.execute(
                f"INSERT INTO calls ({columns}, created_at, updated_at) "
                f"VALUES ({placeholders}, ?, ?)",
                (*fields.values(), now, now),
            )

    def get_call(self, call_id: str) -> dict | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM calls WHERE id = ?", (call_id,)).fetchone()
        return dict(row) if row else None

    def update_call(self, call_id: str, **fields) -> None:
        if not fields:
            return
        allowed = {
            "sid", "status", "stage", "data", "code", "recording_path", "chat_id",
        }
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return
        assignments = ", ".join(f"{key} = ?" for key in updates)
        with self._connect() as db:
            db.execute(
                f"UPDATE calls SET {assignments}, updated_at = ? WHERE id = ?",
                (*updates.values(), _now(), call_id),
            )

    def recent_calls(self, limit: int = 5) -> list[dict]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM calls ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]
