"""AIProvider interface and its request/response types.

An :class:`AIProvider` is the single abstraction the rest of the application
uses to obtain a reply from an AI. It deliberately says **nothing** about *how*
the reply is produced: the first implementation drives the Claude Code CLI as a
subprocess (see :mod:`signal2claude.providers.claude_code`), but a provider
could equally wrap any other local agent or tool.

Design rules:

* No HTTP/API concepts leak into this interface (no keys, tokens, endpoints,
  models, temperature, ...). Those, if needed at all, belong to a concrete
  provider's own configuration.
* Providers are stateful services with a :meth:`~AIProvider.start` /
  :meth:`~AIProvider.stop` lifecycle so they can manage subprocesses, sessions,
  or caches.
* Conversation continuity is expressed via ``conversation_id`` on the request.
  How that maps onto the underlying tool (e.g. a Claude Code session id) is the
  provider's concern.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from pydantic import BaseModel, Field


class AIRequest(BaseModel):
    """A request for the AI to produce a reply."""

    prompt: str = Field(..., description="The user's message text.")
    conversation_id: str = Field(
        ...,
        description="Stable id used to keep multi-turn context together.",
    )
    system_prompt: str | None = Field(
        default=None,
        description="Optional system prompt / instructions for this turn.",
    )
    session_id: str | None = Field(
        default=None,
        description=(
            "Provider session id to use for this turn. Assigned upstream (by the "
            "SessionManager), never by the provider — it is an input, not an output."
        ),
    )
    is_new: bool = Field(
        default=False,
        description=(
            "True to start a new session (create), False to resume an existing one. "
            "The system prompt is applied only when starting a new session."
        ),
    )


class AIResponse(BaseModel):
    """The AI's reply to an :class:`AIRequest`."""

    text: str = Field(..., description="Reply text to return to the user.")


class AIProviderError(RuntimeError):
    """Raised when a provider fails to produce a reply."""


class AIProvider(ABC):
    """Abstract source of AI replies.

    Concrete providers implement :meth:`generate`; :meth:`start` and
    :meth:`stop` are optional lifecycle hooks with no-op defaults.
    """

    async def start(self) -> None:  # noqa: B027 - optional no-op lifecycle hook
        """Prepare the provider (spawn processes, verify the tool exists, ...)."""

    async def stop(self) -> None:  # noqa: B027 - optional no-op lifecycle hook
        """Release any resources held by the provider."""

    @abstractmethod
    async def generate(self, request: AIRequest) -> AIResponse:
        """Produce a reply for ``request``.

        Raises:
            AIProviderError: if the provider cannot produce a reply.
        """
        raise NotImplementedError
