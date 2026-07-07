"""ClaudeCodeProvider — drive the Claude Code CLI as a subprocess.

Produces replies by invoking the local ``claude`` binary, authenticated through a
**Claude Max subscription**. It never talks to the Anthropic API and never handles
an API key: all model access is the subprocess, which carries the subscription
credentials itself.

This milestone proves communication only. Each :meth:`generate` call runs the CLI
once in non-interactive ("print") mode and returns the assistant's text::

    claude --print --output-format json --permission-mode bypassPermissions \
        ( --session-id <uuid> --append-system-prompt <sys>   # new session
          | --resume <uuid> )                                 # existing session
        [ --model <alias> ]

The prompt is written to the process's **stdin** (not argv), so untrusted message
text can never be parsed as a flag and does not appear in ``ps`` output. The
process is spawned with :func:`subprocess.run` and an argv list — **never** a
shell — so message text can never be interpreted as shell syntax.

Out of scope for this milestone: streaming, attachments, voice, tool use.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import subprocess

from signal2claude.config import ClaudeCodeConfig
from signal2claude.providers.base import (
    AIProvider,
    AIProviderError,
    AIRequest,
    AIResponse,
)

logger = logging.getLogger(__name__)

_PERMISSION_MODE = "bypassPermissions"
_OUTPUT_FORMAT = "json"


class ClaudeCodeError(AIProviderError):
    """Base error for the Claude Code provider (subclass of AIProviderError)."""


class ClaudeCodeTimeoutError(ClaudeCodeError):
    """The CLI did not finish within ``timeout_seconds``."""


class ClaudeCodeExitError(ClaudeCodeError):
    """The CLI exited with a non-zero status."""

    def __init__(self, exit_code: int, stderr: str) -> None:
        self.exit_code = exit_code
        self.stderr = stderr
        detail = stderr.strip()
        if len(detail) > 300:
            detail = detail[:300] + "…"
        super().__init__(f"Claude Code exited with code {exit_code}: {detail}")


class ClaudeCodeOutputError(ClaudeCodeError):
    """The CLI produced output that could not be parsed into a reply."""


class ClaudeCodeProvider(AIProvider):
    """Produce replies by invoking the local Claude Code CLI once per turn."""

    def __init__(self, config: ClaudeCodeConfig) -> None:
        self._config = config

    async def start(self) -> None:
        """Verify the CLI binary is resolvable; fail fast with a clear message."""
        if shutil.which(self._config.binary) is None:
            raise ClaudeCodeError(
                f"Claude Code CLI not found: {self._config.binary!r}. Install it and "
                "log in to your Claude Max subscription (no Anthropic API key is used)."
            )
        logger.info("ClaudeCodeProvider ready (binary=%s).", self._config.binary)

    async def generate(self, request: AIRequest) -> AIResponse:
        if not request.session_id:
            # The session id is assigned upstream (SessionManager); the provider
            # never invents one. Missing it is a programming error, not a CLI failure.
            raise ClaudeCodeError(
                "AIRequest.session_id is required; it is assigned by the SessionManager."
            )

        argv = self._build_argv(request)
        logger.debug("invoking claude session=%s is_new=%s", request.session_id, request.is_new)
        try:
            completed = await asyncio.to_thread(
                subprocess.run,
                argv,
                input=request.prompt,
                capture_output=True,
                text=True,
                timeout=self._config.timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ClaudeCodeTimeoutError(
                f"Claude Code timed out after {self._config.timeout_seconds}s."
            ) from exc

        if completed.returncode != 0:
            raise ClaudeCodeExitError(completed.returncode, completed.stderr or "")

        text = self._parse_output(completed.stdout)
        return AIResponse(text=text)

    def _build_argv(self, request: AIRequest) -> list[str]:
        argv = [
            self._config.binary,
            "--print",
            "--output-format",
            _OUTPUT_FORMAT,
            "--permission-mode",
            _PERMISSION_MODE,
        ]
        if request.is_new:
            argv += ["--session-id", request.session_id or ""]
            if request.system_prompt:
                argv += ["--append-system-prompt", request.system_prompt]
        else:
            argv += ["--resume", request.session_id or ""]
        if self._config.model:
            argv += ["--model", self._config.model]
        argv += list(self._config.extra_args)
        return argv

    def _parse_output(self, stdout: str) -> str:
        try:
            payload = json.loads(stdout)
        except json.JSONDecodeError as exc:
            snippet = stdout.strip()[:200]
            raise ClaudeCodeOutputError(
                f"Claude Code returned non-JSON output: {snippet!r}"
            ) from exc

        if not isinstance(payload, dict):
            raise ClaudeCodeOutputError("Claude Code JSON output was not an object.")

        if payload.get("is_error"):
            reason = payload.get("subtype") or payload.get("result") or "unknown error"
            raise ClaudeCodeError(f"Claude Code reported an error: {reason}")

        result = payload.get("result")
        if not isinstance(result, str):
            raise ClaudeCodeOutputError(
                "Claude Code JSON output is missing a string 'result' field."
            )
        return result
