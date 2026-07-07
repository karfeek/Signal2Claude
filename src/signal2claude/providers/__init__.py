"""AI providers: the abstraction for obtaining replies from an AI.

The application depends only on :class:`AIProvider`. The first concrete
implementation, :class:`ClaudeCodeProvider`, drives the Claude Code CLI (Claude
Max subscription) — no Anthropic API is ever used.
"""

from signal2claude.providers.base import (
    AIProvider,
    AIProviderError,
    AIRequest,
    AIResponse,
)
from signal2claude.providers.claude_code import (
    ClaudeCodeError,
    ClaudeCodeExitError,
    ClaudeCodeOutputError,
    ClaudeCodeProvider,
    ClaudeCodeTimeoutError,
)

__all__ = [
    "AIProvider",
    "AIProviderError",
    "AIRequest",
    "AIResponse",
    "ClaudeCodeError",
    "ClaudeCodeExitError",
    "ClaudeCodeOutputError",
    "ClaudeCodeProvider",
    "ClaudeCodeTimeoutError",
]
