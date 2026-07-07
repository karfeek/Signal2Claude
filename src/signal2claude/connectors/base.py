"""Connector interface.

Every message source/sink implements this interface so the core engine is
decoupled from any specific transport (Signal, CLI, tests, ...).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator

from signal2claude.models import Message, Reply


class Connector(ABC):
    """Abstract base for message connectors."""

    async def start(self) -> None:  # noqa: B027 - optional no-op lifecycle hook
        """Perform any setup (open connections, authenticate, ...)."""

    async def stop(self) -> None:  # noqa: B027 - optional no-op lifecycle hook
        """Release resources held by the connector."""

    @abstractmethod
    def receive(self) -> AsyncIterator[Message]:
        """Yield inbound messages as they arrive.

        Implemented as an async generator; iterates until the connector stops.
        """
        raise NotImplementedError

    @abstractmethod
    async def send(self, reply: Reply) -> None:
        """Deliver an outbound reply."""
        raise NotImplementedError
