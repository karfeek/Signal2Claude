"""Configuration loading and validation.

Config is read from a YAML file and validated into typed pydantic models so the
rest of the application works with a well-defined, immutable object rather than
raw dictionaries.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, Field


class AppConfig(BaseModel):
    name: str = "Signal2Claude"
    log_level: str = "INFO"
    log_dir: Path = Path("logs")


class SignalConfig(BaseModel):
    account: str = ""
    service_url: str = ""
    # Name/path of the signal-cli binary on PATH.
    signal_cli: str = "signal-cli"
    # How often to poll signal-cli for new messages, in seconds.
    poll_interval_seconds: float = 2.0


class ConnectorConfig(BaseModel):
    type: str = "placeholder"
    signal: SignalConfig = Field(default_factory=SignalConfig)


class ClaudeCodeConfig(BaseModel):
    """Settings for the Claude Code CLI provider.

    No API key or endpoint: the CLI authenticates via the local Claude Max
    subscription. These options only shape how the ``claude`` binary is invoked.
    """

    binary: str = "claude"
    # Optional model name passed through to the CLI (--model); None = CLI default.
    model: str | None = None
    # Prompt template (in prompts/) used as the system prompt.
    system_prompt: str = "default"
    # Hard limit for a single CLI invocation.
    timeout_seconds: int = 120
    # Additional raw flags appended to every invocation.
    extra_args: list[str] = Field(default_factory=list)


class ProviderConfig(BaseModel):
    """Which AI provider to use and its settings."""

    # One of: "claude_code". More providers may be added later.
    type: str = "claude_code"
    claude_code: ClaudeCodeConfig = Field(default_factory=ClaudeCodeConfig)


class ProcessingConfig(BaseModel):
    max_message_age_seconds: int = 300


class SessionsConfig(BaseModel):
    """Session store settings.

    Only the ``signal_user_id -> claude_session_id`` mapping is persisted here;
    Claude Code owns the conversation history.
    """

    # SQLite database file; created automatically on first use.
    db_path: Path = Path("sessions.db")


class Config(BaseModel):
    """Top-level application configuration."""

    app: AppConfig = Field(default_factory=AppConfig)
    connector: ConnectorConfig = Field(default_factory=ConnectorConfig)
    provider: ProviderConfig = Field(default_factory=ProviderConfig)
    processing: ProcessingConfig = Field(default_factory=ProcessingConfig)
    sessions: SessionsConfig = Field(default_factory=SessionsConfig)


def load_config(path: str | Path) -> Config:
    """Load and validate configuration from a YAML file.

    Raises:
        FileNotFoundError: if the config file does not exist.
        pydantic.ValidationError: if the config is malformed.
    """
    config_path = Path(path)
    if not config_path.is_file():
        raise FileNotFoundError(f"Config file not found: {config_path}")

    raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    return Config.model_validate(raw)
