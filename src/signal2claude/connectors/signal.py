"""Signal connector — driving signal-cli.

Receives inbound 1:1 text messages and sends replies by invoking **signal-cli**
as a subprocess (mirroring how :class:`ClaudeCodeProvider` drives the Claude CLI:
exec, never a shell; mockable in tests; no new Python dependency).

This module also holds the pure parser that turns the JSON that
``signal-cli -a <account> receive --output=json`` emits (one JSON object per line)
into transport-level :class:`Message` objects.

Scope for the MVP: **1:1 text only**. Group messages, receipts, typing
indicators, sync messages, and attachment-only messages are ignored (parsed to
``None``).

NOTE: the envelope shape and invocation below follow signal-cli's documented
behaviour. signal-cli is not available in this environment, so both must be
confirmed against the installed signal-cli during manual end-to-end testing.
Parsing is deliberately defensive: any missing or unexpected field yields
``None`` rather than raising, so a surprising envelope can never crash the
receive loop.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import subprocess
from collections.abc import AsyncIterator
from datetime import UTC, datetime

from signal2claude.config import SignalConfig
from signal2claude.connectors.base import Connector
from signal2claude.models import Message, Reply

logger = logging.getLogger(__name__)

_SEND_TIMEOUT_SECONDS = 30
_RECEIVE_TIMEOUT_SECONDS = 60


class SignalCliError(RuntimeError):
    """A signal-cli invocation failed (non-zero exit, timeout, or missing tool)."""


def parse_json_line(line: str) -> Message | None:
    """Parse one line of signal-cli JSON output into a Message, or None.

    Returns None for blank lines, malformed JSON, and any envelope that is not a
    1:1 text message we should handle.
    """
    line = line.strip()
    if not line:
        return None
    try:
        payload = json.loads(line)
    except json.JSONDecodeError:
        logger.debug("skipping non-JSON signal-cli line")
        return None
    if not isinstance(payload, dict):
        return None
    return envelope_to_message(payload)


def envelope_to_message(payload: dict[str, object]) -> Message | None:
    """Convert a parsed signal-cli envelope into a Message, or None if it is not
    a 1:1 text message."""
    envelope = payload.get("envelope")
    if not isinstance(envelope, dict):
        return None

    data = envelope.get("dataMessage")
    if not isinstance(data, dict):
        return None  # receipt / typing / sync / etc. — not a user message

    if data.get("groupInfo"):
        return None  # group message — out of scope for the 1:1 MVP

    text = data.get("message")
    if not isinstance(text, str) or not text.strip():
        return None  # no text body (e.g. attachment-only)

    sender = envelope.get("sourceNumber") or envelope.get("source")
    if not isinstance(sender, str) or not sender:
        return None

    return Message(
        sender=sender,
        text=text,
        timestamp=_timestamp(envelope.get("timestamp")),
        conversation_id=sender,  # 1:1: the conversation is the sender
    )


def _timestamp(raw: object) -> datetime:
    """signal-cli timestamps are milliseconds since the epoch; fall back to now."""
    if isinstance(raw, int | float):
        try:
            return datetime.fromtimestamp(raw / 1000, tz=UTC)
        except (OverflowError, OSError, ValueError):
            pass
    return datetime.now(UTC)


class SignalConnector(Connector):
    """Send/receive Signal messages by invoking signal-cli as a subprocess."""

    def __init__(self, config: SignalConfig) -> None:
        self._config = config
        self._stopped = False

    async def start(self) -> None:
        """Verify signal-cli is available and an account is configured (fail fast)."""
        if shutil.which(self._config.signal_cli) is None:
            raise SignalCliError(
                f"signal-cli not found: {self._config.signal_cli!r}. Install it and "
                "register your Signal account."
            )
        if not self._config.account:
            raise SignalCliError("No Signal account configured (set connector.signal.account).")
        logger.info("SignalConnector ready (account=%s).", self._config.account)

    async def stop(self) -> None:
        """Ask the receive loop to finish after its current poll."""
        self._stopped = True

    async def receive(self) -> AsyncIterator[Message]:
        """Poll ``signal-cli receive`` and yield inbound 1:1 text messages.

        Loops until :meth:`stop` is called (or the consumer stops iterating). A
        transient signal-cli failure (non-zero exit or timeout) is logged and the
        poll is retried, so one bad poll never ends the loop.
        """
        while not self._stopped:
            for message in await self._receive_once():
                yield message
            if self._stopped:
                break
            await asyncio.sleep(self._config.poll_interval_seconds)

    async def send(self, reply: Reply) -> None:
        argv = [
            self._config.signal_cli,
            "-a",
            self._config.account,
            "send",
            "-m",
            reply.text,
            reply.recipient,
        ]
        try:
            completed = await asyncio.to_thread(
                subprocess.run,
                argv,
                capture_output=True,
                text=True,
                timeout=_SEND_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise SignalCliError(
                f"signal-cli send timed out after {_SEND_TIMEOUT_SECONDS}s."
            ) from exc
        if completed.returncode != 0:
            detail = (completed.stderr or "").strip()[:200]
            raise SignalCliError(f"signal-cli send exited {completed.returncode}: {detail}")

    async def _receive_once(self) -> list[Message]:
        """Run one `signal-cli receive` and parse its output into Messages.

        A transient failure (timeout or non-zero exit) is logged and yields an
        empty batch rather than raising, so the receive loop keeps polling.
        """
        argv = [
            self._config.signal_cli,
            "--output=json",
            "-a",
            self._config.account,
            "receive",
        ]
        try:
            completed = await asyncio.to_thread(
                subprocess.run,
                argv,
                capture_output=True,
                text=True,
                timeout=_RECEIVE_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired:
            logger.warning("signal-cli receive timed out; retrying")
            return []
        if completed.returncode != 0:
            detail = (completed.stderr or "").strip()[:200]
            logger.warning("signal-cli receive exited %s: %s", completed.returncode, detail)
            return []
        return [
            message
            for line in completed.stdout.splitlines()
            if (message := parse_json_line(line)) is not None
        ]
