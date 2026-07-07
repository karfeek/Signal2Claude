"""Tests for ConversationService (real session stack, fake provider)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime

import pytest

from signal2claude.conversation import ConversationService
from signal2claude.models import Message, Reply
from signal2claude.providers import AIProvider, AIProviderError, AIRequest, AIResponse
from signal2claude.sessions.manager import SessionManager
from signal2claude.sessions.sqlite_repository import SqliteSessionRepository


class _StubProvider(AIProvider):
    """Records each request and returns a canned reply (or raises)."""

    def __init__(self, text: str = "assistant reply", error: Exception | None = None) -> None:
        self.requests: list[AIRequest] = []
        self._text = text
        self._error = error

    async def generate(self, request: AIRequest) -> AIResponse:
        self.requests.append(request)
        if self._error is not None:
            raise self._error
        return AIResponse(text=self._text)


def _sequential_ids(*ids: str) -> Callable[[], str]:
    stream = iter(ids)
    return lambda: next(stream)


def _message(sender: str = "+15550000001", text: str = "Hello") -> Message:
    return Message(
        sender=sender,
        text=text,
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        conversation_id=sender,
    )


@pytest.fixture
def repo() -> Iterator[SqliteSessionRepository]:
    repository = SqliteSessionRepository(":memory:")
    yield repository
    repository.close()


def _service(
    repo: SqliteSessionRepository,
    provider: _StubProvider,
    *,
    ids: tuple[str, ...] = ("sess-1", "sess-2", "sess-3"),
    system_prompt: str | None = "SYSTEM",
) -> ConversationService:
    manager = SessionManager(repo, id_factory=_sequential_ids(*ids))
    return ConversationService(provider, manager, system_prompt=system_prompt)


# --- success paths -------------------------------------------------------------


async def test_handle_returns_reply_with_provider_text(
    repo: SqliteSessionRepository,
) -> None:
    provider = _StubProvider(text="Hi there")
    reply = await _service(repo, provider).handle(_message(sender="+1", text="Hello"))

    assert isinstance(reply, Reply)
    assert reply.recipient == "+1"
    assert reply.text == "Hi there"
    assert reply.conversation_id == "+1"


async def test_request_carries_the_user_message(
    repo: SqliteSessionRepository,
) -> None:
    provider = _StubProvider()
    await _service(repo, provider).handle(_message(text="What is the time?"))

    assert len(provider.requests) == 1
    assert provider.requests[0].prompt == "What is the time?"


async def test_first_turn_starts_new_session_and_persists(
    repo: SqliteSessionRepository,
) -> None:
    provider = _StubProvider()
    await _service(repo, provider, ids=("sess-1",)).handle(_message(sender="+1"))

    request = provider.requests[0]
    assert request.is_new is True
    assert request.session_id == "sess-1"
    assert request.system_prompt == "SYSTEM"  # system prompt applied on new session

    stored = repo.get("+1")
    assert stored is not None
    assert stored.claude_session_id == "sess-1"


async def test_second_turn_resumes_same_session(
    repo: SqliteSessionRepository,
) -> None:
    provider = _StubProvider()
    service = _service(repo, provider, ids=("sess-1", "sess-2"))

    await service.handle(_message(sender="+1", text="first"))
    await service.handle(_message(sender="+1", text="second"))

    first, second = provider.requests
    assert first.is_new is True and first.session_id == "sess-1"
    assert second.is_new is False and second.session_id == "sess-1"  # same session
    assert second.system_prompt is None  # no system prompt on resume


async def test_different_users_get_independent_sessions(
    repo: SqliteSessionRepository,
) -> None:
    provider = _StubProvider()
    service = _service(repo, provider, ids=("sess-a", "sess-b"))

    await service.handle(_message(sender="+1"))
    await service.handle(_message(sender="+2"))

    a, b = repo.get("+1"), repo.get("+2")
    assert a is not None and a.claude_session_id == "sess-a"
    assert b is not None and b.claude_session_id == "sess-b"


# --- expected failures ---------------------------------------------------------


async def test_provider_error_propagates_and_session_not_persisted(
    repo: SqliteSessionRepository,
) -> None:
    provider = _StubProvider(error=AIProviderError("boom"))
    service = _service(repo, provider, ids=("sess-1",))

    with pytest.raises(AIProviderError):
        await service.handle(_message(sender="+1"))

    # A failed turn must leave no new session mapping behind.
    assert repo.get("+1") is None


async def test_provider_error_on_resume_leaves_mapping_intact(
    repo: SqliteSessionRepository,
) -> None:
    # First turn succeeds and persists the mapping.
    ok_provider = _StubProvider()
    await _service(repo, ok_provider, ids=("sess-1",)).handle(_message(sender="+1"))
    before = repo.get("+1")
    assert before is not None

    # Second turn fails on resume; the existing mapping must be unchanged.
    failing = _StubProvider(error=AIProviderError("boom"))
    with pytest.raises(AIProviderError):
        await _service(repo, failing, ids=("sess-2",)).handle(_message(sender="+1"))

    after = repo.get("+1")
    assert after is not None
    assert after.claude_session_id == before.claude_session_id


# --- /new command --------------------------------------------------------------


async def test_new_command_resets_session_without_calling_provider(
    repo: SqliteSessionRepository,
) -> None:
    provider = _StubProvider()
    service = _service(repo, provider, ids=("sess-1",))
    await service.handle(_message(sender="+1", text="hello"))  # establish a session
    assert repo.get("+1") is not None
    provider.requests.clear()

    reply = await service.handle(_message(sender="+1", text="/new"))

    assert repo.get("+1") is None  # session cleared
    assert provider.requests == []  # provider never called for a command
    assert "new conversation" in reply.text.lower()
    assert reply.recipient == "+1"


async def test_new_command_with_no_session_reports_nothing_to_reset(
    repo: SqliteSessionRepository,
) -> None:
    provider = _StubProvider()
    service = _service(repo, provider, ids=("sess-1",))

    reply = await service.handle(_message(sender="+1", text="/new"))

    assert provider.requests == []
    assert "no active conversation" in reply.text.lower()


async def test_new_command_is_case_insensitive_and_trimmed(
    repo: SqliteSessionRepository,
) -> None:
    provider = _StubProvider()
    service = _service(repo, provider, ids=("sess-1",))
    await service.handle(_message(sender="+1", text="hello"))
    provider.requests.clear()

    await service.handle(_message(sender="+1", text="  /NEW  "))

    assert repo.get("+1") is None  # still recognised as the reset command
    assert provider.requests == []


async def test_message_merely_containing_new_is_a_normal_turn(
    repo: SqliteSessionRepository,
) -> None:
    provider = _StubProvider()
    service = _service(repo, provider, ids=("sess-1",))

    await service.handle(_message(sender="+1", text="please /new the thing"))

    # Not a command: goes to the provider as an ordinary message.
    assert len(provider.requests) == 1
    assert provider.requests[0].prompt == "please /new the thing"
    assert repo.get("+1") is not None
