"""ConversationService — orchestrate a single conversation turn.

This is the orchestration layer: it turns one inbound :class:`Message` into an
outbound :class:`Reply`, coordinating the session store and the AI provider. All
turn-level business logic lives here so that:

* the **provider** stays a model/transport adapter (spawn the CLI, return text),
* the **repository** stays persistence-only (rows in, rows out),
* the **SessionManager** stays the new-vs-resume decision.

A turn (v0.1):

1. **Load the session** for the sender — new or resume.
2. **Append the user's message** — it becomes the provider request's prompt.
3. **Call the provider.**
4. **Append the assistant's reply** — retained by Claude Code's own session, which
   owns the transcript; Python stores no message history, only the session id.
5. **Persist the session** mapping (create on a new session, touch on resume).
6. **Return the assistant's reply.**

The session is persisted only *after* the provider succeeds, so a failed turn
leaves no new mapping behind and the next message starts cleanly. No streaming,
tools, retries, or attachments — those are out of scope for v0.1.
"""

from __future__ import annotations

import logging

from signal2claude.models import Message, Reply
from signal2claude.providers import AIProvider, AIRequest
from signal2claude.sessions.manager import SessionManager

logger = logging.getLogger(__name__)


class ConversationService:
    """Orchestrate one conversation turn: session -> provider -> reply."""

    def __init__(
        self,
        provider: AIProvider,
        sessions: SessionManager,
        system_prompt: str | None = None,
    ) -> None:
        self._provider = provider
        self._sessions = sessions
        self._system_prompt = system_prompt

    async def handle(self, message: Message) -> Reply:
        """Process one inbound message and return the assistant's reply.

        A recognised command (e.g. ``/new``) is handled first and short-circuits
        the turn — it never reaches the provider.

        Raises:
            AIProviderError: if the provider cannot produce a reply. The session
                is not persisted in that case, so the turn leaves no trace.
        """
        command_reply = self._try_command(message)
        if command_reply is not None:
            return command_reply

        # 1. Load the session (new vs. resume).
        resolved = self._sessions.resolve(message.sender)
        logger.info(
            "handling message from %s (session=%s)",
            message.sender,
            "new" if resolved.is_new else "resume",
        )

        # 2 + 3. Put the user's message into the request and call the provider.
        #         The system prompt is applied only when a session is created.
        request = AIRequest(
            prompt=message.text,
            conversation_id=message.conversation_id,
            session_id=resolved.session_id,
            is_new=resolved.is_new,
            system_prompt=self._system_prompt if resolved.is_new else None,
        )
        response = await self._provider.generate(request)

        # 4. Claude Code's session already retains the assistant reply; Python
        #    keeps no message history of its own.
        # 5. Persist the session mapping now that the turn has succeeded.
        self._sessions.commit(message.sender, resolved.session_id)

        # 6. Return the assistant's reply.
        return Reply(
            recipient=message.sender,
            text=response.text,
            conversation_id=message.conversation_id,
        )

    def _try_command(self, message: Message) -> Reply | None:
        """Handle a recognised command, or return None to fall through to a turn.

        Extraction trigger:

        Replace this inline command handling with a CommandRegistry when:

        1. a third built-in command is introduced, or
        2. a command requires dependencies not already owned by
           ConversationService.

        Keep the extraction local to ConversationService.
        """
        if message.text.strip().lower() != "/new":
            return None
        cleared = self._sessions.reset(message.sender)
        text = (
            "Started a new conversation."
            if cleared
            else "There was no active conversation to reset."
        )
        logger.info("command /new from %s (cleared=%s)", message.sender, cleared)
        return Reply(
            recipient=message.sender,
            text=text,
            conversation_id=message.conversation_id,
        )
