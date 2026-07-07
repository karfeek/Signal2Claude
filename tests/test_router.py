"""Tests for the Router transport loop (ADR-0001)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest

from signal2claude.core import Router
from signal2claude.models import Message, Reply


class _RecordingConnector:
    """Yields the given messages, then records whatever replies are sent."""

    def __init__(self, messages: list[Message]) -> None:
        self._messages = messages
        self.sent: list[Reply] = []

    async def receive(self) -> AsyncIterator[Message]:
        for message in self._messages:
            yield message

    async def send(self, reply: Reply) -> None:
        self.sent.append(reply)


class _FailingStreamConnector:
    """Yields one message, then the receive stream itself raises."""

    def __init__(self, message: Message) -> None:
        self._message = message
        self.sent: list[Reply] = []

    async def receive(self) -> AsyncIterator[Message]:
        yield self._message
        raise RuntimeError("stream died")

    async def send(self, reply: Reply) -> None:
        self.sent.append(reply)


class _StubService:
    """Duck-typed ConversationService: records calls, returns a reply or raises."""

    def __init__(self, reply: Reply | None = None, error: Exception | None = None) -> None:
        self.calls: list[Message] = []
        self._reply = reply
        self._error = error

    async def handle(self, message: Message) -> Reply:
        self.calls.append(message)
        if self._error is not None:
            raise self._error
        return self._reply or Reply(
            recipient=message.sender, text="ok", conversation_id=message.conversation_id
        )


def _message(sender: str = "+1", text: str = "Hello", timestamp: datetime | None = None) -> Message:
    return Message(
        sender=sender,
        text=text,
        timestamp=timestamp or datetime(2026, 1, 1, tzinfo=UTC),
        conversation_id=sender,
    )


async def test_router_dispatches_and_delivers() -> None:
    connector = _RecordingConnector([_message(text="hi")])
    service = _StubService()

    await Router(connector, service).run()  # type: ignore[arg-type]

    assert len(service.calls) == 1
    assert service.calls[0].text == "hi"
    assert len(connector.sent) == 1


async def test_router_forwards_reply_unchanged() -> None:
    # I3: the Reply is an opaque envelope forwarded without inspection/mutation.
    reply = Reply(recipient="+1", text="opaque", conversation_id="+1")
    connector = _RecordingConnector([_message()])
    service = _StubService(reply=reply)

    await Router(connector, service).run()  # type: ignore[arg-type]

    assert connector.sent[0] is reply  # exact same object, not reconstructed


async def test_router_processes_all_messages_in_order() -> None:
    messages = [_message(text="a"), _message(text="b"), _message(text="c")]
    connector = _RecordingConnector(messages)
    service = _StubService()

    await Router(connector, service).run()  # type: ignore[arg-type]

    assert [m.text for m in service.calls] == ["a", "b", "c"]
    assert len(connector.sent) == 3


async def test_router_survives_service_error_and_continues() -> None:
    # First message raises; the loop must continue to the second.
    class _FailFirst:
        def __init__(self) -> None:
            self.calls: list[Message] = []

        async def handle(self, message: Message) -> Reply:
            self.calls.append(message)
            if len(self.calls) == 1:
                raise RuntimeError("boom")
            return Reply(
                recipient=message.sender,
                text="ok",
                conversation_id=message.conversation_id,
            )

    connector = _RecordingConnector([_message(text="first"), _message(text="second")])
    service = _FailFirst()

    await Router(connector, service).run()  # type: ignore[arg-type]

    # Both handled; only the successful one produced a delivered reply.
    assert [m.text for m in service.calls] == ["first", "second"]
    assert len(connector.sent) == 1


async def test_router_sends_no_reply_when_service_raises() -> None:
    connector = _RecordingConnector([_message()])
    service = _StubService(error=RuntimeError("boom"))

    await Router(connector, service).run()  # type: ignore[arg-type]

    assert connector.sent == []  # no reply generated on failure


async def test_router_propagates_receive_stream_failure() -> None:
    # The error boundary wraps per-message work only; a stream failure propagates.
    connector = _FailingStreamConnector(_message())
    service = _StubService()

    with pytest.raises(RuntimeError, match="stream died"):
        await Router(connector, service).run()  # type: ignore[arg-type]


# --- transport-level filtering -------------------------------------------------


async def test_router_drops_empty_message() -> None:
    connector = _RecordingConnector([_message(text="")])
    service = _StubService()

    await Router(connector, service).run()  # type: ignore[arg-type]

    assert service.calls == []  # never dispatched
    assert connector.sent == []  # no reply


async def test_router_drops_whitespace_only_message() -> None:
    connector = _RecordingConnector([_message(text="   \n\t ")])
    service = _StubService()

    await Router(connector, service).run()  # type: ignore[arg-type]

    assert service.calls == []
    assert connector.sent == []


async def test_router_drops_stale_message() -> None:
    connector = _RecordingConnector([_message(text="hi")])  # old default timestamp
    service = _StubService()

    await Router(connector, service, max_message_age_seconds=60).run()  # type: ignore[arg-type]

    assert service.calls == []  # dropped as stale


async def test_router_keeps_fresh_message() -> None:
    connector = _RecordingConnector([_message(text="hi", timestamp=datetime.now(UTC))])
    service = _StubService()

    await Router(connector, service, max_message_age_seconds=60).run()  # type: ignore[arg-type]

    assert len(service.calls) == 1
    assert len(connector.sent) == 1


async def test_router_age_check_disabled_when_zero() -> None:
    # max_message_age_seconds=0 disables freshness filtering entirely.
    connector = _RecordingConnector([_message(text="hi")])  # old default timestamp
    service = _StubService()

    await Router(connector, service, max_message_age_seconds=0).run()  # type: ignore[arg-type]

    assert len(service.calls) == 1
