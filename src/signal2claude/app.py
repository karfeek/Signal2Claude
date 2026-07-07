"""Application wiring: build components from config and run the loop."""

from __future__ import annotations

import logging

from signal2claude.config import Config
from signal2claude.connectors import Connector, PlaceholderConnector
from signal2claude.core import Engine
from signal2claude.prompts import load_prompt
from signal2claude.providers import AIProvider, ClaudeCodeProvider

logger = logging.getLogger(__name__)


def build_connector(config: Config) -> Connector:
    """Instantiate the connector selected in the configuration."""
    connector_type = config.connector.type
    if connector_type == "placeholder":
        return PlaceholderConnector()
    if connector_type == "signal":
        # TODO: return SignalConnector(config.connector.signal) once implemented.
        raise NotImplementedError("The Signal connector is not implemented yet.")
    raise ValueError(f"Unknown connector type: {connector_type!r}")


def build_provider(config: Config) -> AIProvider:
    """Instantiate the AI provider selected in the configuration."""
    provider_type = config.provider.type
    if provider_type == "claude_code":
        return ClaudeCodeProvider(config.provider.claude_code)
    raise ValueError(f"Unknown provider type: {provider_type!r}")


def build_engine(config: Config, provider: AIProvider) -> Engine:
    """Instantiate the core engine with its provider and system prompt."""
    system_prompt = load_prompt(config.provider.claude_code.system_prompt)
    return Engine(provider, system_prompt)


class Application:
    """Owns the connector, provider, and engine and runs the message loop."""

    def __init__(self, config: Config) -> None:
        self._config = config
        self._connector = build_connector(config)
        self._provider = build_provider(config)
        self._engine = build_engine(config, self._provider)

    async def run(self) -> None:
        """Start the connector and provider and process messages until stopped."""
        await self._provider.start()
        await self._connector.start()
        logger.info("%s is running.", self._config.app.name)
        try:
            async for message in self._connector.receive():
                reply = await self._engine.handle(message)
                await self._connector.send(reply)
        finally:
            await self._connector.stop()
            await self._provider.stop()
