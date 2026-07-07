# MVP — Signal2Claude v0.1

**The entire product:** a Signal user sends `Hello`, Claude Code replies in the same
chat. One user, one message at a time, one daemon. Nothing else.

## User story

1. I install Signal2Claude on a Linux host.
2. I register my Signal account (via signal-cli) and log in the Claude Code CLI to my
   Claude Max subscription.
3. I send **`Hello`** from Signal.
4. **Claude replies** in the same conversation.

## Goals

- Receive a **direct text message** from Signal.
- Generate a reply via the **Claude Code CLI** (`claude -p`, Claude Max, **no
  Anthropic API**).
- Send that reply back to the **same sender**.
- Keep multi-turn context by mapping `signal_user_id → claude_session_id` in
  **SQLite** and using `--resume`; **Claude Code owns the history**.
- Support the **`/new`** command to reset the conversation (start a fresh Claude
  session on the next message).
- Run as **one long-lived daemon**, **one message at a time**.
- Configuration via `config.yaml`; structured logs under `logs/` (no message bodies
  at INFO).

## Non-goals (explicitly out of scope for v0.1)

- Group chats, attachments, images, voice/transcription, reactions, receipts.
- Commands beyond `/new` (e.g. `/help`, `/status`), moderation, memory, custom
  system-prompt management.
- Streaming replies, multiple simultaneous users, concurrency, queues, workers,
  Redis, multiprocessing.
- Rate-limit governance / backoff / fairness.
- Security hardening (tool restriction, sandboxing) — v0.1 runs
  `--permission-mode bypassPermissions` by design.
- Docker/systemd packaging, metrics dashboards, web UI.

## Acceptance criteria

1. **Given** the daemon is running, signal-cli is registered, and the Claude Code CLI
   is logged in, **when** I send `Hello`, **then** I receive a coherent Claude reply
   in the same Signal chat within the configured timeout.
2. **A second message** in the same chat is answered **with prior context** (session
   resumed via the stored `claude_session_id`).
3. **After a daemon restart**, the next message still resumes the existing session
   (mapping survives in SQLite; history survives in Claude Code).
4. **No Anthropic API** is used: no API key, no `anthropic` dependency, `--bare` never
   passed. Auth is the Claude Max subscription only.
5. A **stale** (older than `max_message_age_seconds`) or **empty** message is dropped
   with no reply.
6. Any single failure (timeout, CLI error, send failure) is logged and **does not
   crash the daemon**; at most one short, non-technical reply is sent.
7. Logs contain a per-message correlation id and **no message body at INFO**.

## Definition of Done

- [ ] A fresh operator can go install → register → send `Hello` → get a reply using
      only the README, with no code changes.
- [ ] All acceptance criteria (1–7) pass, verified manually end-to-end on a real
      Signal account.
- [ ] Modules match the v0.1 design: `SignalConnector · Router · ConversationService
      · SessionManager · SqliteSessionRepository · ClaudeCodeProvider`.
- [ ] `sessions` table created/used with columns `signal_user_id, claude_session_id,
      created_at, last_used`; ids only, never history.
- [ ] `ruff check`, `ruff format --check`, `mypy`, and `pytest` all pass.
- [ ] Tests cover: session new-vs-resume logic, provider error→typed-error mapping,
      and stale/empty drop — with the CLI and Signal mocked (no live account in CI).
- [ ] Docs consistent: `README.md`, `docs/architecture.md`, `docs/message-flow-v0.1.md`.

**One-line DoD:** send `Hello` on Signal, get Claude's reply, context persists across
turns and restarts — with no Anthropic API anywhere.
