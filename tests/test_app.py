"""End-to-end tests for the composition root and the application run loop."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from signal2claude.app import Application, build_application, build_connector
from signal2claude.config import Config, ConnectorConfig, SessionsConfig
from signal2claude.connectors import PlaceholderConnector, SignalConnector
from signal2claude.connectors.base import Connector
from signal2claude.conversation import ConversationService
from signal2claude.core import Router
from signal2claude.models import Message, Reply
from signal2claude.providers import AIProvider, AIRequest, AIResponse
from signal2claude.sessions.manager import SessionManager
from signal2claude.sessions.sqlite_repository import SqliteSessionRepository


class _StubProvider(AIProvider):
    """Records requests and lifecycle calls; returns a canned reply."""

    def __init__(self, text: str = "assistant reply") -> None:
        self.requests: list[AIRequest] = []
        self.started = False
        self.stopped = False
        self._text = text

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.stopped = True

    async def generate(self, request: AIRequest) -> AIResponse:
        self.requests.append(request)
        return AIResponse(text=self._text)


class _OneShotConnector(Connector):
    """Yields a single message and captures whatever reply is sent back."""

    def __init__(self, message: Message) -> None:
        self._message = message
        self.sent: list[Reply] = []
        self.started = False
        self.stopped = False

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.stopped = True

    async def receive(self) -> AsyncIterator[Message]:
        yield self._message

    async def send(self, reply: Reply) -> None:
        self.sent.append(reply)


def _sequential_ids(*ids: str) -> Callable[[], str]:
    stream = iter(ids)
    return lambda: next(stream)


def _message(sender: str = "+1", text: str = "Hello") -> Message:
    return Message(
        sender=sender,
        text=text,
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        conversation_id=sender,
    )


async def test_application_end_to_end_replies_and_persists(tmp_path: Path) -> None:
    db_path = tmp_path / "sessions.db"
    repository = SqliteSessionRepository(db_path)
    sessions = SessionManager(repository, id_factory=_sequential_ids("sess-1"))
    provider = _StubProvider(text="Hi there")
    service = ConversationService(provider, sessions, system_prompt="SYS")
    connector = _OneShotConnector(_message(sender="+1", text="Hello"))
    router = Router(connector, service)

    app = Application(connector, provider, router, repository)
    await app.run()

    # CLI request -> ConversationService -> provider -> response returned.
    assert len(connector.sent) == 1
    assert connector.sent[0].recipient == "+1"
    assert connector.sent[0].text == "Hi there"
    assert len(provider.requests) == 1
    assert provider.requests[0].prompt == "Hello"

    # Lifecycle ran (provider + connector started and stopped).
    assert provider.started and provider.stopped
    assert connector.started and connector.stopped

    # Session persisted to disk. run() closed the first connection, so verify
    # with a fresh repository — this also proves durability.
    verify = SqliteSessionRepository(db_path)
    try:
        stored = verify.get("+1")
    finally:
        verify.close()
    assert stored is not None
    assert stored.claude_session_id == "sess-1"


def test_build_connector_returns_signal_connector() -> None:
    config = Config(connector=ConnectorConfig(type="signal"))
    assert isinstance(build_connector(config), SignalConnector)


def test_build_connector_returns_placeholder_by_default() -> None:
    assert isinstance(build_connector(Config()), PlaceholderConnector)


async def test_build_application_composition_root_runs(tmp_path: Path) -> None:
    config = Config(sessions=SessionsConfig(db_path=tmp_path / "sessions.db"))

    app = build_application(config)
    assert isinstance(app, Application)

    # The placeholder connector yields nothing, so run() should start the
    # provider (binary check mocked), idle, and clean up without error.
    with patch("shutil.which", return_value="/usr/bin/claude"):
        await app.run()
