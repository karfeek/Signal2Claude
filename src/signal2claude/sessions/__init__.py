"""Session identity and persistence.

Maps a Signal user to their current Claude Code session (``signal_user_id →
claude_session_id``). Only the id mapping is stored here — Claude Code owns the
full conversation history.

The application depends on the abstract :class:`SessionRepository`; v0.1 provides
:class:`SqliteSessionRepository` as the storage backend.
"""

from signal2claude.sessions.repository import (
    SessionRecord,
    SessionRepository,
    SessionRepositoryError,
)
from signal2claude.sessions.sqlite_repository import SqliteSessionRepository

__all__ = [
    "SessionRecord",
    "SessionRepository",
    "SessionRepositoryError",
    "SqliteSessionRepository",
]
