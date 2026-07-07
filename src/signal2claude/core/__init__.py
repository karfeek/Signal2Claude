"""Core transport/dispatch layer.

Reserved for the Router (the transport-only receive -> dispatch -> send loop).
That loop currently lives in :class:`signal2claude.app.Application` until the
Router is extracted; turn orchestration lives in
:class:`signal2claude.conversation.ConversationService`.
"""
