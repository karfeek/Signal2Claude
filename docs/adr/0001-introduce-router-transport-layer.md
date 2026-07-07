# ADR 0001 — Introduce a Router transport layer

- **Status:** Proposed
- **Date:** 2026-07-07
- **Deciders:** lead architect
- **Supersedes / relates to:** `docs/message-flow-v0.1.md`, `docs/architecture.md`

## Context

The application is now vertically integrated: a message flows
`CLI → Application → ConversationService → SessionManager → Provider → Claude Code`
and back, with the session persisted in SQLite. This ADR reviews the current
layering before any new functionality is added and decides whether a dedicated
**transport orchestration layer (Router)** is now justified.

### Current dependency graph (verified, acyclic)

```
__main__  → app, config, logging_setup
app       → config, connectors, conversation, prompts, providers, sessions(.manager)
conversation.service → models, providers, sessions.manager
sessions.manager     → sessions.repository
sessions.sqlite_repository → sessions.repository
providers.claude_code → providers.base, config
connectors.*          → models
```

No import cycles. Layer direction is correct (composition root at the top,
persistence at the leaves). The graph is healthy; the issue is **responsibility
placement**, not structure.

### What is well-placed today

- **`ConversationService`** owns turn orchestration only (resolve → generate →
  commit). Clean.
- **Providers** are model adapters; **repositories** are persistence-only;
  **`SessionManager`** does new-vs-resume only. These boundaries hold.
- **`build_application`** is a single composition root using dependency injection.

### Separation-of-concerns violations still present

1. **`Application` conflates two roles.** It is both the *process supervisor*
   (start/stop provider & connector, close repository) **and** the *transport
   dispatcher* (the `async for message in connector.receive(): reply =
   service.handle(message); connector.send(reply)` loop). Dispatch is a distinct
   concern from lifecycle.
2. **No transport-level robustness — concrete daemon-killing bug.** If
   `service.handle()` raises (e.g. `ClaudeCodeTimeoutError`), the exception
   propagates out of the loop → `run()` → `asyncio.run()` → `main()` (which
   catches only `KeyboardInterrupt`) → **the process exits.** One bad message
   takes down the daemon. `docs/message-flow-v0.1.md` explicitly requires "one
   message failing never takes down the daemon"; that guarantee does not exist.
3. **Specified transport policy is unimplemented and homeless.**
   `processing.max_message_age_seconds` is defined in config but **consumed
   nowhere** — no freshness/validity drop exists. There is no correlation id per
   message, and no single place where per-conversation serialization or (later)
   concurrency will live.
4. **No home for user-facing error replies.** The design assigned friendly error
   text to `ConversationService` and a last-resort catch to the Router; neither
   exists, so errors are simply uncaught.

### Minor couplings (noted, not urgent)

- `providers.claude_code` imports `config.ClaudeCodeConfig` — provider-specific
  config lives in the central `config.py`.
- Provider selection is a hardcoded `if/else` in `build_provider`.
- `processing.history_limit` is dead and contradicts the "Claude owns history"
  decision.

## Decision

**Yes — introduce a `Router` now.** The app is integrated enough that the
transport loop is real and has an overloaded owner, and there is a concrete
robustness gap (violation #2) that a Router directly fixes. Introducing it before
adding Streaming/Tools/MCP/Providers keeps the transport seam clean so those
features slot in without touching dispatch.

Keep it **v0.1-simple**: extract the loop, add freshness filtering, a correlation
id, and a last-resort catch. **Do not** add queues, worker pools, a rate governor,
or concurrency — those remain the v1 tier described in
`docs/communication-strategies.md`.

### Router responsibilities (transport only)

- Own the `receive → filter → dispatch → send` loop over an already-started
  connector.
- **Freshness/validity drop:** ignore messages older than
  `max_message_age_seconds` (0 disables) and empty/whitespace messages — log and
  drop, no reply.
- **Correlation id:** assign a short `msg_id` per message and include it in log
  lines.
- **Last-resort catch:** wrap the per-message dispatch so any exception is logged
  and the loop continues — the daemon never dies from one message.
- **One-turn-at-a-time** remains inherent (sequential `await`); the Router is the
  designated seam where limited concurrency will later be added.

The Router knows **nothing** about sessions, prompts, providers, or Claude. It
depends only on `Connector`, `ConversationService`, and a freshness policy value.

### The Router is explicitly NOT responsible for (authoritative)

| Not the Router's job | Owner |
| --- | --- |
| Session management | `SessionManager` |
| Prompt construction | `ConversationService` (provider applies it) |
| Provider selection | composition root (`build_provider` / `build_application`) |
| Retries | nobody in v0.1 — deferred to the future rate-governor / worker tier |
| Persistence | `SessionManager` / `SessionRepository` |
| Business logic | `ConversationService` |
| User-visible responses (**authoring** the content) | `ConversationService` |

Clarification on the last row: the Router **delivers** a reply by calling
`connector.send(reply)` — delivery is transport and belongs to the loop — but it
**never authors or composes** response content. In particular, the last-resort
catch must **not** fabricate an error reply to the user; it logs and continues.
Any user-facing error text, if desired, is composed by `ConversationService`.

### Public API (proposed)

```python
class Router:
    def __init__(
        self,
        connector: Connector,
        service: ConversationService,
        *,
        max_message_age_seconds: int = 0,
    ) -> None: ...

    async def run(self) -> None:
        """Consume messages from the connector, dispatch each, send replies.

        Assumes the connector is already started; drops stale/empty messages;
        never propagates a per-message error (logs and continues).
        """
```

Internal-only helper (not public): `async def _dispatch(message: Message) -> None`
— filter, `service.handle`, `connector.send`, wrapped in the safety-net catch.

### Router invariants

The Router is a **transport layer only** and must remain **completely
domain-agnostic**. The following hold at all times:

- **I1 — Narrow dependencies.** It depends only on the `Connector` transport
  abstraction and a single downstream dispatch target (`ConversationService`). It
  imports no session, provider, prompt, repository, model, or config-domain type.
- **I2 — Opaque envelopes.** It treats `Message` and `Reply` as opaque transport
  envelopes. It inspects only *transport-level* attributes (arrival time; whether
  a payload is present) and never interprets domain fields (identity, conversation,
  session, content).
- **I3 — Reply is an opaque transport envelope.** The Router may *transport* a
  `Reply` but must never **inspect, modify, construct, enrich, or interpret** it.
  On success it passes the `Reply` produced by `ConversationService` to
  `connector.send(...)` as an opaque whole — it does not read `recipient`, `text`,
  or any field, and it never authors one. A `Reply`'s contents belong exclusively
  to higher layers; the **Connector** (the transport adapter) is the component that
  interprets the envelope in order to deliver it.
- **I4 — Total loop.** A single message's failure never terminates the loop. Over
  the connector's stream, the loop is total.
- **I5 — Stateless per message.** It holds no per-conversation or cross-message
  state beyond loop mechanics and the current correlation id. (v0.1: no queue, no
  concurrency, no buffering.)
- **I6 — I/O only via injected collaborators.** Its only I/O is through the
  injected `Connector` and the logger. No filesystem, network, or database.
- **I7 — Trichotomy.** Exactly one outcome occurs per received message:
  *dispatched-and-delivered*, *dropped-by-filter*, or *failed-and-logged*.

### Explicit non-goals

The Router MUST NOT know or care about, and is explicitly **not** responsible for:

- users, conversations, sessions
- prompts, providers, AI models
- repositories, persistence
- business rules / domain logic
- response generation
- user-facing error messages (translation of exceptions into user text)
- retries / retry policy
- authorization logic
- rate limiting, concurrency, queueing (deferred v1 tier)

If any of these appears inside the Router in review, the change is rejected: it
belongs in `ConversationService` or a higher layer introduced later.

### Error boundary

The Router is the **outermost error boundary of the transport loop**. Its contract
is *the daemon survives any single message*.

- Each per-message dispatch runs inside a catch-all boundary (`except Exception`).
  The broad catch is deliberate and correct **here specifically** — a top-level
  loop boundary whose job is survival + observability — and is not license for
  broad catches elsewhere.
- **When `ConversationService` raises**, the Router:
  1. **logs** the failure (correlation id + exception type; no message body at
     INFO),
  2. **does not send a reply**,
  3. **does not retry**,
  4. **does not translate** the exception into any user-facing message,
  5. **continues** to the next message.
- **User-visible recovery is not the Router's concern.** `ConversationService`
  (or a higher recovery layer introduced later) owns any user-facing recovery,
  including whether to reply with an apology.
- **Scope of the boundary:** it wraps *per-message* processing only. A failure of
  the transport *stream itself* (e.g. `connector.receive()` dies) is not a
  per-message error; the Router lets that propagate to `Application` (the lifecycle
  owner) to drive shutdown/restart. The boundary catches message-handling failures,
  not loop-fatal transport failures.

### Sequence: receive → dispatch → exception → log → continue

```
Connector            Router                 ConversationService        Logger
    |                   |                            |                    |
    |== receive() =====>|  message N                 |                    |
    |                   |- assign correlation id     |                    |
    |                   |- transport filter          |                    |
    |                   |  (age / empty payload)      |                    |
    |                   |                            |                    |
    |                   |--- handle(message) -------->|                    |
    |                   |                            |- resolve/generate  |
    |                   |                            |  (raises)          |
    |                   |<==== raises Exception ======|                    |
    |                   |                            |                    |
    |                   |------------ log(failure, id, exc type) --------->|
    |                   |    (no reply, no retry,     |                    |
    |                   |     no translation)         |                    |
    |                   |                            |                    |
    |                   |----- continue: next message                     |
    |== receive() =====>|  message N+1  ...          |                    |
```

For contrast, the **success** path ends `handle()` returning a `Reply`, which the
Router forwards unchanged: `Router --- connector.send(reply) ---> Connector`
(transport-out; the Router does not author the reply). A **filtered** message ends
at the transport-filter step: logged and dropped, `handle()` is never called.

### What moves from `Application` into `Router`

- The `async for message in connector.receive(): reply = service.handle(message);
  connector.send(reply)` loop body.
- (New) freshness/validity filtering (consuming `processing.max_message_age_seconds`).
- (New) correlation-id assignment and the last-resort try/except.

### What must **not** move (stays where it is)

- **Composition** — the `build_*` functions and object construction stay in
  `app.build_application`.
- **Process lifecycle** — `provider.start/stop`, `connector.start/stop`,
  `repository.close()` stay in `Application`. `Application` remains the supervisor
  and calls `await router.run()` between startup and cleanup.
- **Turn business logic** — session resolve, provider call, and commit stay in
  `ConversationService`. The Router must never gain session/provider/prompt
  knowledge.
- **Persistence** stays in `SessionManager`/`SessionRepository`; **model
  interaction** stays in the provider.
- **User-facing error *reply text*** is *not* the Router's job. The Router's catch
  is a safety net (log + continue, no reply). Friendly error replies, if wanted,
  belong in `ConversationService` and are deferred.

This split makes the Router trivially unit-testable: inject a fake connector that
yields messages and a stub service; assert dispatch, dropping, and error survival
— with no lifecycle involved.

## Migration plan (small atomic commits)

Each commit is independently shippable, keeps the suite green, and preserves the
public CLI.

1. **`feat: extract Router transport loop`** — add `core/router.py` with the loop,
   correlation id, and last-resort catch; `build_application` builds a `Router`;
   `Application` holds the router and delegates dispatch to `router.run()` between
   start and cleanup. Add `tests/test_router.py` (dispatch, error-survival). Update
   `tests/test_app.py` to the new wiring. *Behavior change: a per-message failure
   no longer crashes the daemon.*
2. **`feat: drop stale and empty messages in Router`** — consume
   `processing.max_message_age_seconds`; drop empty/whitespace text; tests for both
   drop paths. *Now the `processing` config is actually used.*
3. **`chore: remove dead history_limit config`** — delete `processing.history_limit`
   (contradicts "Claude owns history"); update `config.yaml` and docs. *Pure
   cleanup; optional but recommended before more config accretes.*

(Deferred, not part of this ADR's migration: per-conversation locking, queue/worker
pool, rate governor — the v1 tier.)

## Consequences

**Positive**

- The daemon becomes resilient: one failing message is logged and skipped, not
  fatal — closing a real v0.1 gap.
- `Application` shrinks to composition + lifecycle; `Router` owns transport. Both
  become smaller and independently testable.
- The transport seam is defined *before* Streaming/Tools/MCP/Providers, so those
  features have a clean place to plug in (or explicitly not touch).
- `processing` config stops being dead.

**Negative / cost**

- One more class and indirection (`Application → Router → ConversationService`).
  Justified by the robustness gap and the imminent feature surface; not
  speculative.
- Slight reference duplication: both `Application` (lifecycle) and `Router`
  (receive/send) hold the connector. Acceptable — same injected instance, distinct
  responsibilities.

## Technical debt to address before Streaming / Tools / MCP / Providers

Ranked by how blocking each is for the named feature:

1. **Transport robustness (this ADR, commit 1)** — prerequisite for *any* further
   surface area. A daemon that dies on one error should not gain more failure
   modes first.
2. **Security posture before Tools/MCP (highest risk).** v0.1 runs
   `--permission-mode bypassPermissions` with the full tool set. Enabling **Tools**
   or **MCP** means untrusted Signal text drives a capable agent. The hardening
   milestone (tool restriction via `--allowedTools`/`--tools ""`, sandbox,
   unprivileged user) **must precede** intentional Tools/MCP — not follow it.
3. **Provider contract is single-shot text.** `AIProvider.generate() -> AIResponse`
   with `AIResponse.text` only. **Streaming** needs a streaming-capable seam
   (async iterator / callback), not a bolt-on. Design that contract change before
   implementing streaming; do not overload `generate`.
4. **Provider response carries no metadata; errors are provider-specific.**
   `AIResponse` lacks model/stop-reason/usage; typed errors are `ClaudeCode*`.
   Before a **second Provider**, promote a shared error taxonomy (Timeout,
   RateLimited, NotLoggedIn, …) to `providers/base`, and add structured metadata to
   `AIResponse`, so providers are interchangeable.
5. **Provider selection + config placement.** `build_provider` is a hardcoded
   `if/else`, and `ClaudeCodeConfig` sits in the central `config.py` (imported by
   the provider). Before multiple **Providers**, introduce a small registry/factory
   and move provider-specific config beside its provider, so `config.py` doesn't
   become a dump and providers stop depending on the central config module.
6. **MCP/tool config has no flow path.** MCP servers and allowed tools would be
   configured per invocation (`--mcp-config`, `--allowedTools`). Define how such
   capability config flows `config → provider invocation` before **MCP** — it
   shares the same currently-closed "agent capabilities" seam as Tools.
7. **`history_limit` dead config** (commit 3) — remove to prevent confusion as
   config grows.
8. **Operational debt (before production, not before features):** no session
   retention/eviction (`~/.claude` transcript growth), no rate governor for the
   shared subscription. Documented in `communication-strategies.md` as the v1 tier.

## Alternatives considered

- **Do nothing; keep dispatch in `Application`.** Rejected: leaves the
  daemon-killing bug and gives freshness/concurrency no home, worsening as features
  land.
- **Put the safety-net catch directly in `Application.run`, no Router.** Fixes only
  robustness, not the conflation of lifecycle and dispatch, and still has nowhere
  clean for freshness/correlation/concurrency. A local patch, not an architecture.
- **Router also owns connector start/stop.** Viable, but splits lifecycle across
  `Application` and `Router`. Rejected in favor of centralizing all lifecycle in
  `Application` (supervisor) and keeping `Router` a pure loop — which is also the
  more testable shape.
- **Jump straight to the queue/worker + rate-governor design.** Rejected as
  premature for v0.1 (single daemon, one shared subscription, latency-tolerant).
  The Router is the seam that lets that land later without rework.

## Recommendation

Adopt the Router as specified, via the three-commit migration. It closes a real
robustness gap, restores single-responsibility to `Application`, activates dead
config, and establishes the clean transport seam that Streaming/Tools/MCP/Providers
will need — without adding any user-facing functionality now.
