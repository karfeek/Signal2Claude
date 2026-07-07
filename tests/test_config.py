"""Tests for configuration loading."""

from __future__ import annotations

from pathlib import Path

import pytest

from signal2claude.config import Config, load_config


def test_load_config_reads_yaml(tmp_path: Path) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "app:\n  log_level: DEBUG\nconnector:\n  type: placeholder\n",
        encoding="utf-8",
    )

    config = load_config(config_file)

    assert isinstance(config, Config)
    assert config.app.log_level == "DEBUG"
    assert config.connector.type == "placeholder"


def test_load_config_applies_defaults(tmp_path: Path) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text("{}", encoding="utf-8")

    config = load_config(config_file)

    assert config.app.name == "Signal2Claude"
    assert config.provider.type == "claude_code"
    assert config.provider.claude_code.binary == "claude"


def test_load_config_missing_file(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_config(tmp_path / "does-not-exist.yaml")
