"""Persistence contract for Signal-user → Claude-session mappings.

The rest of the application depends on the abstract :class:`SessionRepository`,
never on a concrete storage engine. v0.1 ships a single implementation,
:class:`~signal2claude.sessions.sqlite_repository.SqliteSessionRepository`.
Keeping the interface here is what lets the (future) ``SessionManager`` stay
independent of the storage backend — swapping SQLite for anything else is one new
implementation of this class and nothing more.

The repository stores **ids only, never conversation content**: the full history
lives inside Claude Code's own session store, keyed by ``claude_session_id``.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime

from pydantic import BaseModel, Field


class SessionRecord(BaseModel):
    """One row of the ``sessions`` table: a user's current Claude session."""

    signal_user_id: str = Field(..., description="Signal sender identifier; the primary key.")
    claude_session_id: str = Field(
        ..., description="Claude Code session UUID used with --session-id/--resume."
    )
    created_at: datetime = Field(..., description="When the mapping was first stored.")
    last_used: datetime = Field(..., description="When the mapping was last used or updated.")


class SessionRepositoryError(RuntimeError):
    """Backend-neutral error raised by a :class:`SessionRepository`.

    Concrete backends translate their own storage errors (e.g. a SQLite
    integrity violation) into this type so callers never depend on the engine.
    """


class SessionRepository(ABC):
    """Abstract store for :class:`SessionRecord` rows, keyed by ``signal_user_id``.

    Contract:

    * :meth:`create` inserts a *new* mapping; it fails if one already exists.
    * :meth:`get` returns the mapping or ``None``.
    * :meth:`update` modifies an *existing* mapping; it fails if none exists.
    * :meth:`delete` removes a mapping if present and reports whether it did.

    Implementations must create their backing store automatically on
    construction so callers never manage schema/setup.
    """

    @abstractmethod
    def create(self, signal_user_id: str, claude_session_id: str) -> SessionRecord:
        """Insert and return a new mapping (``created_at == last_used == now``).

        Raises:
            SessionRepositoryError: if a mapping for ``signal_user_id`` exists.
        """
        raise NotImplementedError

    @abstractmethod
    def get(self, signal_user_id: str) -> SessionRecord | None:
        """Return the mapping for ``signal_user_id``, or ``None`` if absent."""
        raise NotImplementedError

    @abstractmethod
    def update(self, signal_user_id: str, claude_session_id: str | None = None) -> SessionRecord:
        """Refresh ``last_used`` (a "touch"), optionally replacing the session id.

        Passing ``claude_session_id`` swaps the stored session (e.g. on reset);
        omitting it only bumps ``last_used``.

        Raises:
            SessionRepositoryError: if no mapping for ``signal_user_id`` exists.
        """
        raise NotImplementedError

    @abstractmethod
    def delete(self, signal_user_id: str) -> bool:
        """Delete the mapping if present. Returns ``True`` if a row was removed."""
        raise NotImplementedError

    def close(self) -> None:  # noqa: B027 - optional no-op lifecycle hook
        """Release any resources (e.g. a database connection). No-op by default."""
