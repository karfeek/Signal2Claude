"""Tests for the core engine."""

from __future__ import annotations

from signal2claude.core import Engine
from signal2claude.models import Message, Reply
from signal2claude.providers import AIProvider, AIRequest, AIResponse


class _StubProvider(AIProvider):
    """Records the last request and echoes it back."""

    def __init__(self) -> None:
        self.last_request: AIRequest | None = None

    async def generate(self, request: AIRequest) -> AIResponse:
        self.last_request = request
        return AIResponse(text=f"echo: {request.prompt}")


async def test_engine_handle_produces_reply(sample_message: Message) -> None:
    provider = _StubProvider()
    engine = Engine(provider, system_prompt="test prompt")

    reply = await engine.handle(sample_message)

    assert isinstance(reply, Reply)
    assert reply.recipient == sample_message.sender
    assert reply.conversation_id == sample_message.conversation_id
    assert reply.text == "echo: Hello there"


async def test_engine_passes_context_to_provider(sample_message: Message) -> None:
    provider = _StubProvider()
    engine = Engine(provider, system_prompt="test prompt")

    await engine.handle(sample_message)

    assert provider.last_request is not None
    assert provider.last_request.conversation_id == sample_message.conversation_id
    assert provider.last_request.system_prompt == "test prompt"
