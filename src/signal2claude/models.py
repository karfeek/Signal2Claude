"""Shared domain models exchanged between the transport (connectors, Router) and
the ConversationService."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class Message(BaseModel):
    """An inbound message received from a connector."""

    sender: str = Field(..., description="Opaque identifier of the sender.")
    text: str = Field(..., description="Message body.")
    timestamp: datetime = Field(..., description="When the message was sent.")
    conversation_id: str = Field(
        ...,
        description="Identifier of the conversation/thread the message belongs to.",
    )


class Reply(BaseModel):
    """An outbound reply produced by the ConversationService."""

    recipient: str = Field(..., description="Where the reply should be delivered.")
    text: str = Field(..., description="Reply body.")
    conversation_id: str = Field(
        ...,
        description="Conversation this reply belongs to.",
    )
