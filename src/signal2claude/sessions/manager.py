"""SessionManager — decide *new vs. resume* and own the mapping semantically.

The manager sits between orchestration (the future ``ConversationService``) and
persistence (:class:`SessionRepository`). It answers one question per turn —
"does this user already have a Claude session, or do we start one?" — and records
the outcome after a successful turn.

It depends only on the **abstract** :class:`SessionRepository`, never on a
concrete backend, so the storage engine stays swappable.

Split of duties, matching the v0.1 message flow:

* :meth:`resolve` is **read-only**. For a returning user it reports the stored
  session id (resume); for a new user it *mints* a fresh id but does **not**
  persist it — so a turn that fails before committing leaves no orphan row.
* :meth:`commit` **persists** the outcome of a successful turn: it creates the
  row for a new session or updates (touches) it for an existing one.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from typing import NamedTuple

from signal2claude.sessions.repository import SessionRecord, SessionRepository

logger = logging.getLogger(__name__)


class ResolvedSession(NamedTuple):
    """Result of :meth:`SessionManager.resolve`.

    ``is_new`` drives provider behaviour: a new session is created with
    ``--session-id`` and gets the system prompt appended; an existing one is
    picked up with ``--resume`` and needs neither.
    """

    session_id: str
    is_new: bool


def _new_session_id() -> str:
    """Generate a fresh Claude Code session id (a valid UUID, as the CLI requires)."""
    return str(uuid.uuid4())


class SessionManager:
    """Map a Signal user to their current Claude session, deciding new vs. resume.

    Args:
        repository: The persistence backend (any :class:`SessionRepository`).
        id_factory: Callable that produces a new session id. Injectable so tests
            can make ids deterministic; defaults to a random UUID.
    """

    def __init__(
        self,
        repository: SessionRepository,
        id_factory: Callable[[], str] = _new_session_id,
    ) -> None:
        self._repository = repository
        self._id_factory = id_factory

    def resolve(self, signal_user_id: str) -> ResolvedSession:
        """Return the session to use for ``signal_user_id`` (read-only).

        Returning user → their stored id with ``is_new=False`` (resume).
        Unknown user → a freshly minted id with ``is_new=True``, **not yet
        persisted** (that happens in :meth:`commit`).
        """
        record = self._repository.get(signal_user_id)
        if record is not None:
            logger.debug("resolve user=%s -> resume", signal_user_id)
            return ResolvedSession(record.claude_session_id, is_new=False)
        session_id = self._id_factory()
        logger.debug("resolve user=%s -> new session", signal_user_id)
        return ResolvedSession(session_id, is_new=True)

    def commit(self, signal_user_id: str, claude_session_id: str) -> SessionRecord:
        """Persist the result of a successful turn and return the stored row.

        Creates the mapping for a new user; for an existing user updates it,
        which refreshes ``last_used`` and replaces the session id (the latter
        supports a future conversation reset / ``/new``).
        """
        existing = self._repository.get(signal_user_id)
        if existing is None:
            logger.debug("commit user=%s -> create", signal_user_id)
            return self._repository.create(signal_user_id, claude_session_id)
        logger.debug("commit user=%s -> update", signal_user_id)
        return self._repository.update(signal_user_id, claude_session_id)

    def reset(self, signal_user_id: str) -> bool:
        """Forget the user's session so their next message starts a new one.

        Drops the stored mapping (if any). Returns ``True`` if a session was
        cleared, ``False`` if there was nothing to reset. The next
        :meth:`resolve` for this user will mint a fresh session.
        """
        removed = self._repository.delete(signal_user_id)
        logger.debug("reset user=%s removed=%s", signal_user_id, removed)
        return removed
