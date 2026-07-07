# Message flow — v0.1

**Scope:** the complete path of one text message, from a Signal user sending it to
Claude Code's reply arriving back in Signal. **No code.** Deliberately simple:
single daemon, in-process, **one message in flight at a time** — no queue, no
worker pool, no Redis, no multiprocessing (all deferred). Locked decisions:

- **Claude Code owns conversation history** (its on-disk session). Python stores
  only `signal_user_id → claude_session_id`.
- **Permission mode is `bypassPermissions`** in v0.1 (full tool set, no prompts) —
  an accepted MVP trade-off; hardening is a later milestone.

Six moving parts: **SignalConnector · Router · ConversationService ·
SessionManager · SessionRepository (SQLite) · ClaudeCodeProvider**. Every message
gets a short **correlation id** (`msg_id`) at intake, carried into every log line.

The layering vs. v0.1's earlier draft: orchestration moved out of the Router into a
new **ConversationService**, and session storage moved from a JSON file to a
**SQLite-backed `SessionRepository`**. The Router is now **transport-only**.

---

## ASCII diagram

```
        ┌──────────────┐
        │ Signal user  │  sends "hello"
        └──────┬───────┘
               │ (1) inbound envelope
               ▼
  ┌────────────────────────┐
  │     SignalConnector    │  polls signal-cli, normalises to Message
  │  (transport in/out)    │  {signal_user_id, text, timestamp}
  └──────────┬─────────────┘
             │ (2) Message ─────────────── assign msg_id, log "received"
             ▼
  ┌────────────────────────────────────────────────────────────┐
  │                        ROUTER (transport-only)              │
  │  (3) freshness/validity ─► stale/empty? ─► DROP (log, no    │
  │                                             reply)          │
  │  (4) one turn in flight (sequential)                        │
  │  (5) hand Message to ConversationService; get Reply back    │
  └──────────┬──────────────────────────────────────┬──────────┘
             │ Message                               │ Reply
             ▼                                       ▲
  ┌───────────────────────────────────────────────────────────────────┐
  │                     ConversationService (orchestration)           │
  │  (6) (v0.1: no commands) resolve session ─────────────────────┐    │
  │  (9) build Reply from provider text; own error→user text      │    │
  └───────┬───────────────────────────────────────────────┬───────┘    │
          │ resolve(signal_user_id)                        │ generate(AIRequest)
          ▼                                                ▼
  ┌───────────────────────┐   get/create/touch   ┌───────────────────────────┐
  │    SessionManager     │◄────────────────────►│    ClaudeCodeProvider     │
  │ new vs. resume        │                       │ claude -p --output-format │
  └─────────┬─────────────┘                       │  json --permission-mode   │
            │ via                                 │  bypassPermissions        │
            ▼                                     │  (--session-id|--resume)  │
  ┌───────────────────────┐                       └───────────┬───────────────┘
  │   SessionRepository    │  (7) SQLite            AIResponse │  transcript on disk
  │   (SqliteSessionRepo)  │  sessions table                   ▼
  └──────────┬─────────────┘                       ~/.claude/… (owned by the CLI)
             │ (8) commit(signal_user_id, session_id) after success
             ▼
     sessions.db (ids only, NOT history)

        (Reply travels back: ConversationService → Router → SignalConnector)
               │
               ▼
  ┌────────────────────────┐
  │     SignalConnector    │  (10) send via signal-cli → user
  └──────────┬─────────────┘
             │ (11) release turn · log "replied" (duration, exit code)
             ▼
        ┌──────────────┐
        │ Signal user  │  receives Claude's reply
        └──────────────┘
```

---

## Step-by-step

1. **Inbound.** `SignalConnector` receives a raw envelope from signal-cli. v0.1
   handles **direct text messages only**; groups, attachments, reactions, receipts
   are ignored (DEBUG log, no reply).
2. **Normalise + intake.** The connector builds `Message{signal_user_id, text,
   timestamp}` (in v0.1's 1:1 DMs, `signal_user_id` is both sender and conversation
   key). The Router assigns `msg_id` and logs `received msg_id=… user=<hash> len=<n>`.
3. **Freshness / validity (Router).** If `now - timestamp >
   max_message_age_seconds`, or the text is empty/whitespace, the message is
   **dropped** — logged, **no reply** (avoids replying to a backlog after downtime).
4. **Serialise (Router).** v0.1 processes **one turn at a time** — the simplest
   guarantee that the CLI never resumes the same session concurrently (which would
   corrupt it). This is the natural seam where limited concurrency will later live.
5. **Dispatch (Router → ConversationService).** The Router hands the `Message` to
   `ConversationService.handle(message)` and awaits a `Reply`. The Router knows
   nothing beyond this call.
6. **Resolve session (ConversationService → SessionManager).**
   `resolve(signal_user_id)` returns `(claude_session_id, is_new)`. Unknown user ⇒
   a fresh session UUID, `is_new=True` (not yet persisted); known user ⇒ the stored
   id, `is_new=False`. *(v0.1 has no command parsing; `/new`, `/help`, etc. will be
   added here later, ahead of this step.)*
7. **Read/prepare storage (SessionManager → SessionRepository).** The manager calls
   `get(signal_user_id)` on the repository (SQLite). No write happens yet.
8. **Invoke Claude Code (ConversationService → ClaudeCodeProvider).** The service
   builds `AIRequest{prompt, signal_user_id, session_id, is_new}` and calls
   `generate(...)` **under a hard timeout**. The provider spawns
   `claude -p … --permission-mode bypassPermissions`, using `--session-id <uuid>
   --append-system-prompt <tmpl>` when `is_new`, otherwise `--resume <uuid>` (no
   system prompt). Prompt passed as argv/stdin, **never via a shell**. On timeout it
   **kills the process group** and raises `Timeout`. On clean exit it parses the JSON
   and returns `AIResponse{text, session_id}`; any failure becomes a **typed error**.
9. **Commit session (ConversationService → SessionManager → SessionRepository).** On
   success, `commit(signal_user_id, session_id)` → `create(record)` for a new session
   (`created_at = last_used = now`) or `touch(signal_user_id, now)` for an existing
   one. Continuity now survives restarts.
10. **Reply (ConversationService → Router → SignalConnector).** The service returns
    `Reply{recipient=signal_user_id, text}`; the Router hands it to the connector,
    which delivers it through signal-cli. A send failure is logged and retried once,
    then dropped.
11. **Finish.** The Router releases the in-flight turn and logs
    `replied msg_id=… duration_ms=… exit=0 session=new|resume`. The user sees the reply.

---

## Error handling (v0.1 — simple and explicit)

| Situation | Where | Behaviour |
|-----------|-------|-----------|
| Message too old / empty | Router (3) | Drop, log INFO, **no reply**. |
| CLI not logged in | Provider `start()` / `NotLoggedIn` | **Fail fast at startup**; at runtime, stop consuming, log ERROR, alert operator. **Never** fall back to an API key. |
| Turn exceeds timeout | Provider (8) | Kill process group; raise `Timeout`; ConversationService returns *"Sorry — that took too long, please try again."*; WARNING. |
| Rate-limited (shared account) | Provider → `RateLimited` | v0.1 has no governor: return *"I'm busy right now, please try again shortly."*; WARNING. |
| CLI non-zero exit / malformed JSON | Provider → `CliFailure` / `MalformedOutput` | Log ERROR (exit code + stderr tail, no body); return a generic *"Something went wrong."* |
| Resume fails (session missing/corrupt) | SessionManager / Provider | WARNING; **fall back to a new session**, retry once; overwrite the stored row on success. |
| Storage error (SQLite) | SessionRepository | Log ERROR; the turn proceeds statelessly if possible (a new session) rather than dropping the user; never crash the daemon. |
| Signal send fails | SignalConnector (10) | Log ERROR; retry once; then drop. Never crash. |

Rules: **one message failing never takes down the daemon**; the user gets **at most
one** short, non-technical reply per failure (owned by ConversationService); a
last-resort catch in the Router keeps the loop alive. Internal detail goes to logs.

---

## Timeouts

- **Provider turn timeout** = `provider.claude_code.timeout_seconds` (default 120 s),
  enforced by the provider; on expiry the **whole process group** is killed so no
  orphan `claude`/Node survives.
- **Signal send timeout** — a short bound so a stuck transport can't wedge the single
  in-flight slot.
- No rolling/weekly rate accounting in v0.1 (that is the v1 governor).

---

## Logging

- **Structured, one `msg_id` per message**, present on every line intake → reply.
- **Bodies are never logged at INFO.** Log sizes, a hashed/truncated
  `signal_user_id`, the new-vs-resume decision, provider exit code, durations. Full
  prompt/reply text only at DEBUG, redacted/opt-in — private user content.
- Key events: `received`, `dropped(reason)`, `session(new|resume)`, `provider_start`,
  `provider_exit(code,duration)`, `replied`, plus each error row above. Rotating
  files under `logs/`.

---

## Session persistence (SQLite)

Two independent on-disk stores, each owned by exactly one party:

1. **`sessions.db` — owned by `SessionRepository` (SQLite, stdlib `sqlite3`).** One
   table, `sessions(signal_user_id PK, claude_session_id, created_at, last_used)`,
   holding the id mapping **only — never conversation content**. `SessionManager`
   talks to it through the `SessionRepository` interface, so the backend is
   swappable. Loaded on demand at startup, so conversations resume correctly after a
   daemon restart.
2. **CLI transcripts — owned by Claude Code.** The actual history lives under
   `~/.claude/…`, keyed by the session UUID. Because **Claude Code owns history**,
   the app stores only the id; `--resume <uuid>` rehydrates full context for free.

On restart: the repository still has the mapping, the CLI still has the transcripts,
and the next message on any known user resumes seamlessly. Anything in flight at
crash time is not recovered (acceptable for v0.1 — the user resends).

---

## Module responsibilities

### SignalConnector
- Own the Signal transport (signal-cli): receive envelopes, send replies.
- Normalise envelopes into `Message`; drop non-text/group/attachment traffic in v0.1.
- Deliver `Reply` to the sender; retry a failed send once.
- Know nothing about Claude, sessions, prompts, or orchestration.

### Router (transport-only)
- Own the `receive → dispatch → send` loop.
- Enforce freshness/validity and **serialise turns** (one in flight in v0.1).
- Assign/propagate `msg_id`; emit lifecycle logs; last-resort catch so the loop
  survives any single failure.
- Call `ConversationService` and nothing else — **no** sessions/prompts/Claude.

### ConversationService (orchestration)
- Turn a `Message` into a `Reply`: resolve session, build `AIRequest`, call the
  provider, commit session, own user-facing error text.
- **Reserved for later:** system prompts, `/new` (reset), `/help`, voice
  transcription, attachments, moderation, memory — all added here, invisibly to
  Router and provider.

### SessionManager
- Decide **new vs. resume**; own the mapping semantically.
- `resolve(signal_user_id) -> (session_id, is_new)`, `commit(...)`.
- **Independent of the storage backend** — depends on `SessionRepository`.
- Store **ids only**; history belongs to Claude Code.

### SessionRepository (SQLite in v0.1)
- Narrow persistence contract: `get` / `create` / `touch` over `SessionRecord`.
- `SqliteSessionRepository` uses stdlib `sqlite3`, one `sessions` table, no ORM.
- Swappable: another backend is one new implementation, nothing else changes.

### ClaudeCodeProvider
- Execute **one turn** via `claude -p` (exec, never shell), `--permission-mode
  bypassPermissions`, JSON output, session flags per `is_new`.
- Append the system prompt **only on a new session**.
- Enforce the timeout (kill process group); parse JSON; map failures to **typed
  errors**; verify login and forbidden flags (never `--bare`, never an API key) at
  `start()`.
- Hold **no** conversation state and do **no** throttling.

---

## What is intentionally *not* in v0.1

Queue / worker pool, concurrency, Redis, multiprocessing, async fan-out, group
chats, attachments, voice, streaming, moderation, memory, and permission hardening.
All slot in **above** the provider or **inside** the ConversationService without
changing the six module contracts above — the point of keeping v0.1 this small.
