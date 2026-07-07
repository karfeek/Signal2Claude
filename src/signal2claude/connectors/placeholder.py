"""Placeholder connector.

Used until the Signal connector is implemented. It receives nothing and only
logs outbound replies, allowing the rest of the pipeline to be wired up and
tested end to end.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator

from signal2claude.connectors.base import Connector
from signal2claude.models import Message, Reply

logger = logging.getLogger(__name__)


class PlaceholderConnector(Connector):
    """A no-op connector that produces no messages and drops replies."""

    async def start(self) -> None:
        logger.info("PlaceholderConnector started (Signal not implemented yet).")

    async def stop(self) -> None:
        logger.info("PlaceholderConnector stopped.")

    async def receive(self) -> AsyncIterator[Message]:
        """Yield no messages.

        The ``return``/``yield`` combination makes this an empty async
        generator so callers can iterate over it safely.
        """
        return
        yield  # pragma: no cover - makes this an async generator

    async def send(self, reply: Reply) -> None:
        logger.info(
            "PlaceholderConnector.send -> [%s] %s",
            reply.conversation_id,
            reply.text,
        )
