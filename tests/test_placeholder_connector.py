"""Tests for the placeholder connector."""

from __future__ import annotations

from signal2claude.connectors import PlaceholderConnector
from signal2claude.models import Reply


async def test_placeholder_receive_yields_nothing() -> None:
    connector = PlaceholderConnector()
    await connector.start()
    messages = [message async for message in connector.receive()]
    await connector.stop()

    assert messages == []


async def test_placeholder_send_does_not_raise() -> None:
    connector = PlaceholderConnector()
    reply = Reply(recipient="+15550000000", text="hi", conversation_id="conv-1")

    await connector.send(reply)  # should simply log
