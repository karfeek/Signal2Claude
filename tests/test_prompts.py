"""Tests for the prompt loader."""

from __future__ import annotations

import pytest

from signal2claude.prompts import load_prompt


def test_load_default_prompt() -> None:
    text = load_prompt("default")
    assert "Signal2Claude" in text


def test_load_missing_prompt_raises() -> None:
    with pytest.raises(FileNotFoundError):
        load_prompt("does-not-exist")
