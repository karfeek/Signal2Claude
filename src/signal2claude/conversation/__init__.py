"""Conversation orchestration.

:class:`ConversationService` is the layer where conversation business logic lives.
It sits between transport (the future Router / connectors) and the session store +
AI provider, turning one inbound message into one reply.
"""

from signal2claude.conversation.service import ConversationService

__all__ = ["ConversationService"]
