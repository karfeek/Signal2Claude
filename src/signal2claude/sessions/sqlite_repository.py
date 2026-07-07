"""SQLite implementation of :class:`SessionRepository`.

Uses **only the Python standard library** (``sqlite3``): no ORM, no external
dependency. The database file and the ``sessions`` table are created
automatically on construction, so callers never run migrations or setup.

Timestamps are stored as ISO-8601 text — human-readable in the file and
losslessly round-tripped via :meth:`datetime.isoformat` /
:meth:`datetime.fromisoformat`.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from signal2claude.sessions.repository import (
    SessionRecord,
    SessionRepository,
    SessionRepositoryError,
)

logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    signal_user_id    TEXT PRIMARY KEY,
    claude_session_id TEXT NOT NULL,
    created_at        TEXT NOT NULL,
    last_used         TEXT NOT NULL
);
"""


class SqliteSessionRepository(SessionRepository):
    """Store session mappings in a local SQLite database.

    Args:
        db_path: Path to the database file, or ``":memory:"`` for an in-memory
            store (useful in tests). Parent directories are created as needed.
    """

    def __init__(self, db_path: str | Path) -> None:
        self._db_path = str(db_path)
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        # One connection for a single-daemon, one-request-at-a-time app.
        self._conn = sqlite3.connect(self._db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(_SCHEMA)
        self._conn.commit()
        logger.debug("SqliteSessionRepository ready at %s", self._db_path)

    def close(self) -> None:
        """Close the underlying database connection."""
        self._conn.close()

    def create(self, signal_user_id: str, claude_session_id: str) -> SessionRecord:
        now = _utcnow()
        try:
            self._conn.execute(
                "INSERT INTO sessions "
                "(signal_user_id, claude_session_id, created_at, last_used) "
                "VALUES (?, ?, ?, ?)",
                (signal_user_id, claude_session_id, now.isoformat(), now.isoformat()),
            )
            self._conn.commit()
        except sqlite3.IntegrityError as exc:
            raise SessionRepositoryError(
                f"Session already exists for user {signal_user_id!r}"
            ) from exc
        logger.debug("created session mapping for user=%s", signal_user_id)
        return SessionRecord(
            signal_user_id=signal_user_id,
            claude_session_id=claude_session_id,
            created_at=now,
            last_used=now,
        )

    def get(self, signal_user_id: str) -> SessionRecord | None:
        row = self._conn.execute(
            "SELECT signal_user_id, claude_session_id, created_at, last_used "
            "FROM sessions WHERE signal_user_id = ?",
            (signal_user_id,),
        ).fetchone()
        return _row_to_record(row) if row is not None else None

    def update(self, signal_user_id: str, claude_session_id: str | None = None) -> SessionRecord:
        existing = self.get(signal_user_id)
        if existing is None:
            raise SessionRepositoryError(f"No session to update for user {signal_user_id!r}")
        now = _utcnow()
        new_session_id = (
            claude_session_id if claude_session_id is not None else existing.claude_session_id
        )
        self._conn.execute(
            "UPDATE sessions SET claude_session_id = ?, last_used = ? WHERE signal_user_id = ?",
            (new_session_id, now.isoformat(), signal_user_id),
        )
        self._conn.commit()
        logger.debug("updated session mapping for user=%s", signal_user_id)
        return SessionRecord(
            signal_user_id=signal_user_id,
            claude_session_id=new_session_id,
            created_at=existing.created_at,
            last_used=now,
        )

    def delete(self, signal_user_id: str) -> bool:
        cursor = self._conn.execute(
            "DELETE FROM sessions WHERE signal_user_id = ?", (signal_user_id,)
        )
        self._conn.commit()
        removed = cursor.rowcount > 0
        logger.debug("delete user=%s removed=%s", signal_user_id, removed)
        return removed


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _row_to_record(row: sqlite3.Row) -> SessionRecord:
    return SessionRecord(
        signal_user_id=row["signal_user_id"],
        claude_session_id=row["claude_session_id"],
        created_at=datetime.fromisoformat(row["created_at"]),
        last_used=datetime.fromisoformat(row["last_used"]),
    )
