"""Signal connector — driving signal-cli.

This module turns the JSON that ``signal-cli -a <account> receive --output=json``
emits (one JSON object per line) into transport-level :class:`Message` objects.
The ``SignalConnector`` itself is added in a later commit; this first slice is the
pure, I/O-free parser so the one format-dependent piece is isolated and fully
tested on its own.

Scope for the MVP: **1:1 text only**. Group messages, receipts, typing
indicators, sync messages, and attachment-only messages are ignored (parsed to
``None``).

NOTE: the envelope shape below follows signal-cli's documented ``--output=json``
format. signal-cli is not available in this environment, so it must be confirmed
against the installed signal-cli during manual end-to-end testing. Parsing is
deliberately defensive: any missing or unexpected field yields ``None`` rather
than raising, so a surprising envelope can never crash the receive loop.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime

from signal2claude.models import Message

logger = logging.getLogger(__name__)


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
