"""Router — the transport-only dispatch loop (see ADR-0001).

The Router receives transport messages, dispatches each to the
:class:`ConversationService`, delivers the reply, and keeps the loop alive across
per-message failures. It is **completely domain-agnostic**: it treats ``Message``
and ``Reply`` as opaque transport envelopes and knows nothing about sessions,
prompts, providers, persistence, or business rules.

Error boundary: each per-message dispatch runs inside a catch-all so one bad
message never terminates the loop — the Router logs the failure and continues,
sends no reply, performs no retry, and does not translate the exception into any
user-facing message. A failure of the receive *stream itself* is not a per-message
error and propagates to the caller (``Application``).
"""

from __future__ import annotations

import logging
import uuid

from signal2claude.connectors import Connector
from signal2claude.conversation import ConversationService
from signal2claude.models import Message

logger = logging.getLogger(__name__)


class Router:
    """Transport dispatch loop: receive -> dispatch -> deliver -> continue."""

    def __init__(self, connector: Connector, service: ConversationService) -> None:
        self._connector = connector
        self._service = service

    async def run(self) -> None:
        """Consume messages and dispatch each until the stream ends.

        Assumes the connector is already started. Per-message failures are
        contained; a failure of the receive stream itself propagates.
        """
        async for message in self._connector.receive():
            await self._dispatch(message)

    async def _dispatch(self, message: Message) -> None:
        # A short correlation id for tracing this message through the Router logs.
        msg_id = uuid.uuid4().hex[:8]
        try:
            reply = await self._service.handle(message)
            # The Reply is an opaque envelope: forwarded unchanged, never inspected.
            await self._connector.send(reply)
            logger.info("dispatched msg_id=%s", msg_id)
        except Exception:
            # Error boundary (ADR-0001): log and continue. No reply, no retry, no
            # translation — user-visible recovery belongs to higher layers.
            logger.exception("message dispatch failed msg_id=%s", msg_id)
