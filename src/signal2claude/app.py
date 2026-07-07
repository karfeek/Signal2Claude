"""Application composition root and run loop.

``build_application`` is the single composition root: it constructs the object
graph from configuration and injects it into :class:`Application`. Nothing here
holds business logic — turn orchestration lives in
:class:`~signal2claude.conversation.ConversationService`.

    CLI -> Application -> ConversationService -> SessionManager -> Provider -> Claude Code
"""

from __future__ import annotations

import logging

from signal2claude.config import Config
from signal2claude.connectors import Connector, PlaceholderConnector
from signal2claude.conversation import ConversationService
from signal2claude.core import Router
from signal2claude.prompts import load_prompt
from signal2claude.providers import AIProvider, ClaudeCodeProvider
from signal2claude.sessions import SessionRepository, SqliteSessionRepository
from signal2claude.sessions.manager import SessionManager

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


def build_session_repository(config: Config) -> SessionRepository:
    """Instantiate the session persistence backend."""
    return SqliteSessionRepository(config.sessions.db_path)


def build_conversation_service(
    config: Config, provider: AIProvider, repository: SessionRepository
) -> ConversationService:
    """Assemble the orchestration layer from its collaborators."""
    sessions = SessionManager(repository)
    system_prompt = load_prompt(config.provider.claude_code.system_prompt)
    return ConversationService(provider, sessions, system_prompt)


def build_application(config: Config) -> Application:
    """Composition root: build the full object graph and inject it."""
    connector = build_connector(config)
    provider = build_provider(config)
    repository = build_session_repository(config)
    service = build_conversation_service(config, provider, repository)
    router = Router(
        connector,
        service,
        max_message_age_seconds=config.processing.max_message_age_seconds,
    )
    return Application(connector, provider, router, repository, name=config.app.name)


class Application:
    """Owns process lifecycle and drives the Router's transport loop.

    Dependencies are injected (built by :func:`build_application`). This class owns
    runtime lifecycle only — construction lives in the composition root, transport
    dispatch in the :class:`~signal2claude.core.Router`, and business logic in the
    :class:`~signal2claude.conversation.ConversationService`.
    """

    def __init__(
        self,
        connector: Connector,
        provider: AIProvider,
        router: Router,
        repository: SessionRepository,
        *,
        name: str = "Signal2Claude",
    ) -> None:
        self._connector = connector
        self._provider = provider
        self._router = router
        self._repository = repository
        self._name = name

    async def run(self) -> None:
        """Start collaborators, run the transport loop, then clean up."""
        await self._provider.start()
        await self._connector.start()
        logger.info("%s is running.", self._name)
        try:
            await self._router.run()
        finally:
            await self._connector.stop()
            await self._provider.stop()
            self._repository.close()
