"""Shared pytest fixtures."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from signal2claude.models import Message


@pytest.fixture
def sample_message() -> Message:
    return Message(
        sender="+15550000000",
        text="Hello there",
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        conversation_id="conv-1",
    )
