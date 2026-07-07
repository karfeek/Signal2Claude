"""The engine orchestrates the receive -> think -> reply loop."""

from __future__ import annotations

import logging

from signal2claude.models import Message, Reply
from signal2claude.providers import AIProvider, AIRequest

logger = logging.getLogger(__name__)


class Engine:
    """Turns inbound messages into replies via an :class:`AIProvider`."""

    def __init__(self, provider: AIProvider, system_prompt: str | None = None) -> None:
        self._provider = provider
        self._system_prompt = system_prompt

    async def handle(self, message: Message) -> Reply:
        """Process a single inbound message and produce a reply.

        Args:
            message: The inbound message.

        Returns:
            The reply to be sent back to the sender.
        """
        logger.info("Handling message from %s", message.sender)
        request = AIRequest(
            prompt=message.text,
            conversation_id=message.conversation_id,
            system_prompt=self._system_prompt,
        )
        response = await self._provider.generate(request)
        return Reply(
            recipient=message.sender,
            text=response.text,
            conversation_id=message.conversation_id,
        )
