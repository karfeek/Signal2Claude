"""Tests for the SQLite session repository."""

from __future__ import annotations

from pathlib import Path

import pytest

from signal2claude.sessions import (
    SessionRecord,
    SessionRepositoryError,
    SqliteSessionRepository,
)


@pytest.fixture
def repo(tmp_path: Path) -> SqliteSessionRepository:
    repository = SqliteSessionRepository(tmp_path / "state" / "sessions.db")
    yield repository
    repository.close()


def test_database_and_table_created_automatically(tmp_path: Path) -> None:
    db_path = tmp_path / "nested" / "dir" / "sessions.db"
    repo = SqliteSessionRepository(db_path)
    try:
        # File materialised (including missing parent dirs) ...
        assert db_path.is_file()
        # ... and the table exists, so a query on an empty store just returns None.
        assert repo.get("+15550000000") is None
    finally:
        repo.close()


def test_create_returns_record_and_sets_timestamps(
    repo: SqliteSessionRepository,
) -> None:
    record = repo.create("+15550000001", "session-abc")

    assert isinstance(record, SessionRecord)
    assert record.signal_user_id == "+15550000001"
    assert record.claude_session_id == "session-abc"
    # A brand-new mapping starts with created_at == last_used.
    assert record.created_at == record.last_used


def test_get_returns_created_record(repo: SqliteSessionRepository) -> None:
    repo.create("+15550000002", "session-xyz")

    fetched = repo.get("+15550000002")

    assert fetched is not None
    assert fetched.claude_session_id == "session-xyz"


def test_get_missing_returns_none(repo: SqliteSessionRepository) -> None:
    assert repo.get("+15550009999") is None


def test_create_duplicate_raises(repo: SqliteSessionRepository) -> None:
    repo.create("+15550000003", "session-1")

    with pytest.raises(SessionRepositoryError):
        repo.create("+15550000003", "session-2")


def test_update_replaces_session_id_and_bumps_last_used(
    repo: SqliteSessionRepository,
) -> None:
    created = repo.create("+15550000004", "session-old")

    updated = repo.update("+15550000004", "session-new")

    assert updated.claude_session_id == "session-new"
    assert updated.created_at == created.created_at  # created_at is preserved
    assert updated.last_used >= created.last_used


def test_update_without_session_id_only_touches_last_used(
    repo: SqliteSessionRepository,
) -> None:
    created = repo.create("+15550000005", "session-keep")

    touched = repo.update("+15550000005")

    assert touched.claude_session_id == "session-keep"
    assert touched.last_used >= created.last_used


def test_update_missing_raises(repo: SqliteSessionRepository) -> None:
    with pytest.raises(SessionRepositoryError):
        repo.update("+15550008888", "session-x")


def test_delete_existing_returns_true_and_removes(
    repo: SqliteSessionRepository,
) -> None:
    repo.create("+15550000006", "session-del")

    assert repo.delete("+15550000006") is True
    assert repo.get("+15550000006") is None


def test_delete_missing_returns_false(repo: SqliteSessionRepository) -> None:
    assert repo.delete("+15550007777") is False


def test_mapping_survives_reopen(tmp_path: Path) -> None:
    db_path = tmp_path / "sessions.db"

    first = SqliteSessionRepository(db_path)
    first.create("+15550000007", "session-persist")
    first.close()

    # A new repository on the same file re-runs CREATE TABLE IF NOT EXISTS
    # without clobbering data, proving durability across daemon restarts.
    second = SqliteSessionRepository(db_path)
    try:
        fetched = second.get("+15550000007")
        assert fetched is not None
        assert fetched.claude_session_id == "session-persist"
    finally:
        second.close()
