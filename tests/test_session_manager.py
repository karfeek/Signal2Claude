"""Tests for SessionManager (new-vs-resume decision + commit)."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator

import pytest

from signal2claude.sessions.manager import SessionManager
from signal2claude.sessions.sqlite_repository import SqliteSessionRepository


def _sequential_ids(*ids: str) -> Callable[[], str]:
    """A deterministic id_factory that hands out the given ids in order."""
    stream = iter(ids)
    return lambda: next(stream)


@pytest.fixture
def repo() -> Iterator[SqliteSessionRepository]:
    # The manager only needs a SessionRepository; the real (approved) SQLite
    # backend in-memory keeps the test realistic without touching disk.
    repository = SqliteSessionRepository(":memory:")
    yield repository
    repository.close()


def test_resolve_new_user_mints_new_session_without_persisting(
    repo: SqliteSessionRepository,
) -> None:
    manager = SessionManager(repo, id_factory=_sequential_ids("sess-1"))

    resolved = manager.resolve("+15550000001")

    assert resolved.is_new is True
    assert resolved.session_id == "sess-1"
    # resolve() is read-only: nothing is written until commit().
    assert repo.get("+15550000001") is None


def test_resolve_existing_user_resumes(repo: SqliteSessionRepository) -> None:
    manager = SessionManager(repo, id_factory=_sequential_ids("sess-1"))
    manager.commit("+15550000002", "sess-1")

    resolved = manager.resolve("+15550000002")

    assert resolved.is_new is False
    assert resolved.session_id == "sess-1"


def test_commit_new_user_creates_record(repo: SqliteSessionRepository) -> None:
    manager = SessionManager(repo)

    record = manager.commit("+15550000003", "sess-new")

    assert record.claude_session_id == "sess-new"
    stored = repo.get("+15550000003")
    assert stored is not None
    assert stored.claude_session_id == "sess-new"


def test_commit_existing_user_replaces_session(
    repo: SqliteSessionRepository,
) -> None:
    manager = SessionManager(repo)
    manager.commit("+15550000004", "sess-old")

    updated = manager.commit("+15550000004", "sess-new")

    assert updated.claude_session_id == "sess-new"
    stored = repo.get("+15550000004")
    assert stored is not None
    assert stored.claude_session_id == "sess-new"


def test_resolve_after_commit_round_trip(repo: SqliteSessionRepository) -> None:
    manager = SessionManager(repo, id_factory=_sequential_ids("sess-1", "sess-2"))

    first = manager.resolve("+15550000005")  # new -> sess-1
    manager.commit("+15550000005", first.session_id)
    second = manager.resolve("+15550000005")  # resume -> same sess-1

    assert first.is_new is True
    assert second.is_new is False
    assert second.session_id == "sess-1"


def test_default_id_factory_produces_valid_uuid(
    repo: SqliteSessionRepository,
) -> None:
    manager = SessionManager(repo)

    resolved = manager.resolve("+15550000006")

    assert resolved.is_new is True
    # Must be a valid UUID because the CLI requires --session-id <uuid>.
    uuid.UUID(resolved.session_id)


def test_users_are_independent(repo: SqliteSessionRepository) -> None:
    manager = SessionManager(repo, id_factory=_sequential_ids("id-a", "id-b"))

    a = manager.resolve("+15550000007")
    manager.commit("+15550000007", a.session_id)
    b = manager.resolve("+15550000008")
    manager.commit("+15550000008", b.session_id)

    stored_a = repo.get("+15550000007")
    stored_b = repo.get("+15550000008")
    assert stored_a is not None and stored_a.claude_session_id == "id-a"
    assert stored_b is not None and stored_b.claude_session_id == "id-b"


def test_reset_clears_existing_session(repo: SqliteSessionRepository) -> None:
    manager = SessionManager(repo, id_factory=_sequential_ids("sess-1", "sess-2"))
    manager.commit("+15550000009", "sess-1")

    assert manager.reset("+15550000009") is True
    assert repo.get("+15550000009") is None  # mapping cleared


def test_reset_unknown_user_returns_false(repo: SqliteSessionRepository) -> None:
    manager = SessionManager(repo)

    assert manager.reset("+15550000010") is False


def test_resolve_after_reset_mints_new_session(repo: SqliteSessionRepository) -> None:
    manager = SessionManager(repo, id_factory=_sequential_ids("new-session"))
    manager.commit("+15550000011", "old-session")

    manager.reset("+15550000011")
    resolved = manager.resolve("+15550000011")

    assert resolved.is_new is True
    assert resolved.session_id == "new-session"  # freshly minted
    assert resolved.session_id != "old-session"  # not the cleared one
