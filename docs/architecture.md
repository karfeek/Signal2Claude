# Architecture

Signal2Claude relays messages between a **connector** (message transport) and an
**AI provider** (Claude Code), with two thin layers in between: a transport-only
**Router** and an orchestration layer, the **ConversationService**. Session
identity is owned by a **SessionManager** backed by a storage-agnostic
**SessionRepository** (SQLite in v0.1). **Claude Code owns the conversation
history**; Python stores only a `signal_user_id → claude_session_id` mapping.

This is **v0.1**: one daemon, **one request at a time**, one `claude` invocation
per turn. No queues, no workers, no Redis, no multiprocessing. The layering is
chosen so those things can be added later *without* touching the core contracts.

```
             ┌──────────────┐   Message    ┌──────────┐  Message  ┌──────────────────────┐
 Signal ───► │  Connector   │ ───────────► │  Router  │ ────────► │ ConversationService  │
             │ (transport)  │ ◄─────────── │(transport│ ◄──────── │   (orchestration)    │
             └──────────────┘    Reply     │  loop)   │   Reply   └───────┬──────────────┘
                                           └──────────┘                   │
                                                             resolve/commit│      │ AIRequest
                                                                           ▼      ▼
                                                              ┌───────────────┐  ┌──────────────────┐
                                                              │ SessionManager│  │   AIProvider     │
                                                              └──────┬────────┘  │ ClaudeCodeProvider│
                                                                     │           └────────┬─────────┘
                                                              SessionRepository           │ claude -p
                                                                     │              --permission-mode
                                                              ┌──────▼────────┐     bypassPermissions
                                                              │  SQLite (db)  │           │
                                                              │  sessions     │           ▼
                                                              └───────────────┘   Claude Max subscription
                                                              (ids only —          (owns FULL history;
                                                               NOT history)         NO Anthropic API)
```

## Layers and seams

### 1. Connector — transport in/out
`connectors/base.py` defines `Connector` (async `receive()` / `send()`). Signal is
one future implementation; `PlaceholderConnector` stands in until then. Knows
nothing about Claude, sessions, or prompts.

### 2. Router — transport-only dispatch loop
Owns the `receive → dispatch → send` loop and transport-level policy only:
freshness/validity dropping, **one-turn-at-a-time serialization** (inherent in
v0.1's sequential `await`), correlation ids for logging, and a last-resort
catch so one bad message never kills the daemon. It calls the
`ConversationService` and nothing else. **No knowledge of sessions, prompts, or
Claude.**

### 3. ConversationService — orchestration
The new orchestration layer and the place all conversation logic accumulates.

**v0.1 responsibility:** turn one inbound `Message` into a `Reply` — resolve the
session via `SessionManager`, build the `AIRequest`, call the provider, commit the
session, and own the user-facing text of any error.

**Deliberately reserved for later (the reason this layer exists):**
system-prompt management, conversation **reset** / `/new`, `/help`, voice
transcription, attachments, moderation, and memory. Each is a change *inside*
this service, invisible to Router and provider.

### 4. SessionManager — session identity
Decides **new vs. resume** and owns the `signal_user_id → claude_session_id`
mapping *semantically*. It is **independent of the storage backend**: it depends
on the `SessionRepository` abstraction, not on SQLite.

- `resolve(signal_user_id) -> (claude_session_id, is_new)` — return the stored id
  (and mark it used), or mint a fresh session UUID with `is_new=True` (not yet
  persisted).
- `commit(signal_user_id, claude_session_id)` — after a successful turn, create
  the row on a new session or update `last_used` on an existing one.

### 5. SessionRepository — storage abstraction
A narrow persistence interface so the storage engine is swappable and testable.

- `get(signal_user_id) -> SessionRecord | None`
- `create(record) -> None`
- `touch(signal_user_id, last_used) -> None`

`SessionRecord` = `{ signal_user_id, claude_session_id, created_at, last_used }`.

**v0.1 backend:** `SqliteSessionRepository`, using **only the Python standard
library (`sqlite3`)** — no ORM, no external dependency. One table:

```sql
CREATE TABLE sessions (
    signal_user_id    TEXT PRIMARY KEY,
    claude_session_id TEXT NOT NULL,
    created_at        TEXT NOT NULL,   -- ISO-8601
    last_used         TEXT NOT NULL    -- ISO-8601
);
```

The database holds **ids only, never conversation content**. Swapping SQLite for
another backend later means one new `SessionRepository` implementation and nothing
else.

### 6. AIProvider / ClaudeCodeProvider — reply generation
`providers/base.py` defines `AIProvider` (`generate(AIRequest) -> AIResponse`,
plus `start()`/`stop()`). It knows nothing about HTTP, keys, models, or Anthropic.

`ClaudeCodeProvider` executes exactly one turn by spawning the local `claude`
binary (exec, never a shell). v0.1 invocation:

```
claude -p "<prompt>" \
    --output-format json \
    --permission-mode bypassPermissions \
    ( --session-id <uuid> --append-system-prompt <tmpl>   # new session
      | --resume <uuid> )                                  # existing session
    [ --model <alias> ]
```

The system prompt is appended **only on a new session**; on resume Claude Code
already has it. **Forbidden:** `--bare` (forces `ANTHROPIC_API_KEY`, re-introducing
the API) and anything that reaches the Anthropic API. Still **not implemented** —
raises `NotImplementedError`; see [claude-code-cli.md](claude-code-cli.md).

## Security posture (v0.1) — deliberate MVP trade-off

v0.1 runs `--permission-mode bypassPermissions`, which grants Claude Code its full
tool set with **no permission prompts**. This is an accepted, conscious MVP
simplification, not an oversight. Signal message text is untrusted and reaches a
capable agent, so **tool restriction, sandboxing, and running as an unprivileged
user in a constrained working directory are a dedicated hardening milestone**
(see the roadmap), not part of v0.1. The one guardrail kept even in v0.1 is the
**no-API rule** (never `--bare`, never an API key).

## Why no Anthropic API

The project targets a **Claude Max subscription** through the Claude Code CLI.
There is no API key, SDK, or endpoint anywhere in the codebase. All model access
flows through `ClaudeCodeProvider` invoking `claude` as a subprocess, which carries
the subscription credentials itself. This keeps billing on the subscription, keeps
credentials out of the app, and keeps the provider seam clean.

## Why Claude Code owns history

Python persists **only** `signal_user_id → claude_session_id`. The full transcript
lives inside Claude Code's own session store (under `~/.claude/…`, keyed by the
session UUID) and is rehydrated by `--resume`. This means **one source of truth**,
no history duplication or drift in Python, and continuity that survives restarts —
reload the mapping, and every known user resumes seamlessly.

## Wiring

`app.py` builds the object graph from `config.yaml`
(`Connector → Router → ConversationService → SessionManager → SessionRepository`,
plus the `AIProvider`) and runs the Router loop. Adding a provider or a connector
is a new implementation of the respective interface registered in the builder;
swapping the session store is a new `SessionRepository`.

## Data models

- `Message` / `Reply` (`models.py`) — transport-facing domain objects. `signal_user_id`
  is the Signal sender identifier (in v0.1's 1:1 DMs it is also the conversation key).
- `AIRequest` / `AIResponse` (`providers/base.py`) — provider-facing I/O, carrying
  the session id and `is_new` flag.
- `SessionRecord` (`sessions/repository.py`) — persistence row.

Keeping these separate stops transport, orchestration, session, and provider
concerns from leaking into one another.
