"""Core transport/dispatch layer.

Houses the Router (the transport-only receive -> dispatch -> send loop; see
ADR-0001). Turn orchestration lives in
:class:`signal2claude.conversation.ConversationService`; process lifecycle in
:class:`signal2claude.app.Application`.
"""

from signal2claude.core.router import Router

__all__ = ["Router"]
