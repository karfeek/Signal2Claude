"""End-to-end validation of conversation reset across the full stack.

Drives Connector -> Router -> ConversationService -> SessionManager -> Repository,
with a recording provider standing in for Claude Code. Exercises the reset chain
message -> /new -> message and proves the reset propagates through every boundary
(the second real message starts a fresh session), while the Router dispatches
/new opaquely — validating the architecture through usage.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path

from signal2claude.conversation import ConversationService
from signal2claude.core import Router
from signal2claude.models import Message, Reply
from signal2claude.providers import AIProvider, AIRequest, AIResponse
from signal2claude.sessions.manager import SessionManager
from signal2claude.sessions.sqlite_repository import SqliteSessionRepository


class _ScriptedConnector:
    """Yields a fixed sequence of messages and records the replies delivered."""

    def __init__(self, messages: list[Message]) -> None:
        self._messages = messages
        self.sent: list[Reply] = []

    async def receive(self) -> AsyncIterator[Message]:
        for message in self._messages:
            yield message

    async def send(self, reply: Reply) -> None:
        self.sent.append(reply)


class _RecordingProvider(AIProvider):
    """Records each request and echoes the prompt back."""

    def __init__(self) -> None:
        self.requests: list[AIRequest] = []

    async def generate(self, request: AIRequest) -> AIResponse:
        self.requests.append(request)
        return AIResponse(text=f"reply to: {request.prompt}")


def _sequential_ids(*ids: str) -> Callable[[], str]:
    stream = iter(ids)
    return lambda: next(stream)


def _msg(text: str, sender: str = "+1") -> Message:
    return Message(
        sender=sender,
        text=text,
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        conversation_id=sender,
    )


async def test_reset_starts_a_new_session_across_the_stack(tmp_path: Path) -> None:
    repository = SqliteSessionRepository(tmp_path / "sessions.db")
    sessions = SessionManager(repository, id_factory=_sequential_ids("S1", "S2"))
    provider = _RecordingProvider()
    service = ConversationService(provider, sessions, system_prompt="SYS")
    connector = _ScriptedConnector([_msg("hello"), _msg("/new"), _msg("hello again")])
    router = Router(connector, service)

    try:
        await router.run()

        # Three inbound messages -> three replies delivered (Router dispatched
        # /new opaquely, just like any other message).
        assert len(connector.sent) == 3
        assert "new conversation" in connector.sent[1].text.lower()  # /new confirmation

        # The provider was called only for the two real messages, not for /new.
        assert [r.prompt for r in provider.requests] == ["hello", "hello again"]

        # Crux: after /new, the second real message starts a NEW session
        # (is_new=True, different id). Without the reset it would resume S1.
        first, second = provider.requests
        assert first.is_new is True and first.session_id == "S1"
        assert second.is_new is True and second.session_id == "S2"
        assert second.session_id != first.session_id

        # Persistence reflects the current (post-reset) session.
        stored = repository.get("+1")
        assert stored is not None
        assert stored.claude_session_id == "S2"
    finally:
        repository.close()
