# Contract stabilization review — v0.1

**Purpose:** freeze the public contracts between the major layers so that
Streaming, Tools, MCP, and additional Providers can be added later **without
changing existing interfaces**. This is a review, not a redesign — no code is
changed here, and ADR-0001 (Router) remains frozen.

Scope of boundaries reviewed:

```
Connector ↔ Router ↔ ConversationService ↔ Provider
                            └────────────→ SessionManager ↔ Repository
```

Legend for stability verdicts: **FREEZE** (stable as-is) · **FREEZE after a
doc/additive touch-up** · **DO NOT FREEZE yet** (needs a decision before it can be
relied on).

---

## 1. Contract review report

### Boundary A — Connector ↔ Router

| Dimension | Contract |
| --- | --- |
| **Public API** | `Connector.start()`, `stop()`, `receive() -> AsyncIterator[Message]`, `send(reply: Reply)`. Router consumes `receive()` and calls `send()`. |
| **Ownership** | Connector: transport I/O + envelope normalization (raw Signal ↔ `Message`/`Reply`), and interpreting a `Reply` to deliver it. Router: the loop, transport-level filtering, correlation id, error boundary. |
| **Dependencies** | Connector → `models` only. Router → `connectors`, `conversation`, `models`. |
| **Invariants** | Router treats `Message`/`Reply` as **opaque envelopes**; it reads only `Message.timestamp` (age) and `Message.text` (presence) and forwards `Reply` unchanged (ADR-0001 I2/I3). |
| **Failure** | Per-message errors are caught by the Router (log + continue). A failure of the `receive()` **stream itself** propagates to `Application`. `send()` failures are per-message (caught). |
| **Concurrency** | Single event loop, one message at a time. `receive()` is an async generator (natural backpressure). No concurrent `send()`. |
| **Private** | Router `_dispatch`, `_drop_reason`; Connector's transport internals (signal-cli specifics). |

**Leaks & risks**
- `Message.text: str` and single `Reply` are **single-shot**. Streaming would need
  chunked delivery — a change to `send()` and the loop. **Risk for Streaming.**
- `Message` has no `message_id` / attachments / content-type. Attachments (future)
  require new fields. Additive (optional fields) → tolerable.
- **Verdict:** FREEZE the method shapes. `Message`/`Reply` FREEZE with an
  **additive-only** rule (new optional fields OK; never remove/retype/repurpose).

### Boundary B — Router ↔ ConversationService

| Dimension | Contract |
| --- | --- |
| **Public API** | `ConversationService.handle(message: Message) -> Reply` (async). The **only** method the Router calls. |
| **Ownership** | Service: turn orchestration (session → provider → reply) + authoring the `Reply`. Router: transport only. |
| **Dependencies** | Router → concrete `ConversationService`. Service → `models`, `providers`, `sessions.manager`. |
| **Invariants** | `handle` returns exactly one `Reply` or raises. It authors reply content; the Router never inspects it. |
| **Failure** | `handle` raises `AIProviderError` (documented) or any exception; the Router's boundary catches all. On failure the session is not persisted. |
| **Concurrency** | Called sequentially, one turn at a time. Not documented as re-entrant/thread-safe. |
| **Private** | All Service internals (session resolve, provider call, commit). |

**Leaks & risks**
- `handle -> Reply` is **request→single-response**; it cannot express Streaming
  without changing the return type. **Central risk for Streaming.**
- Router depends on the **concrete** `ConversationService`, not a `handle`-shaped
  abstraction. Fine today (one handler; ADR names it), but couples transport to a
  concrete orchestrator.
- **Verdict:** FREEZE `handle(Message) -> Reply` as the v0.1 single-shot contract.
  Streaming must arrive as an **additional** method (e.g. `handle_stream`), never
  by changing `handle`.

### Boundary C — ConversationService ↔ Provider

| Dimension | Contract |
| --- | --- |
| **Public API** | `AIProvider.start()`, `stop()`, `generate(request: AIRequest) -> AIResponse` (async). `AIRequest{prompt, conversation_id, system_prompt, session_id, is_new}`, `AIResponse{text}`, `AIProviderError`. |
| **Ownership** | Service: builds `AIRequest`, applies system-prompt-on-new-session policy. Provider: model interaction + mapping `session_id`/`is_new` to the tool (`--session-id`/`--resume`). |
| **Dependencies** | Service → `providers` (interface only). Provider impl → `providers.base` + its own config. |
| **Invariants** | `session_id` is an **input, not output** (minted upstream). `system_prompt` applied only when `is_new`. Provider returns text. |
| **Failure** | Provider raises `AIProviderError`; concrete provider raises subclasses (`ClaudeCodeError`, `…TimeoutError`, `…ExitError`, `…OutputError`). |
| **Concurrency** | `generate` runs the subprocess off-thread (`to_thread`); **must not** be called concurrently for the same `session_id` (would corrupt the Claude session). v0.1 is single-flight. |
| **Private** | CLI argv construction, JSON parsing, the `ClaudeCode*` error subclasses. |

**Leaks & risks (this is the richest area)**
- **The `AIProvider` docstring is factually wrong.** It states "Conversation
  continuity is expressed via `conversation_id`… how that maps onto a session id is
  the provider's concern." That describes an **abandoned** design. In reality the
  `SessionManager` mints `session_id` and passes it in; the provider does **not**
  map `conversation_id`. **Correctness bug in the frozen contract's docs.**
- **`AIRequest.conversation_id` is dead weight** — the provider ignores it (it uses
  `session_id`). A DTO field no consumer at this boundary reads.
- **`session_id` + `is_new` are Claude-Code-shaped** (create-vs-resume, session id).
  A stateless or differently-sessioned provider would find them awkward — an
  implementation detail leaking into the *generic* interface. **Risk for multiple
  Providers.**
- **`AIResponse{text}` is text-only** — no model, finish reason, usage/cost, or
  tool-use events. **Risk for Tools/MCP and multiple Providers.**
- **Error taxonomy is provider-specific.** Only `AIProviderError` is shared; typed
  variants (`Timeout`, `RateLimited`, `NotLoggedIn`, `Output`) live in
  `claude_code`. Generic user-facing recovery or a 2nd provider can't distinguish
  them portably. **Risk for multiple Providers + user-facing recovery.**
- **Verdict:** DO NOT fully freeze. Fix the docstring now; treat `AIResponse` and
  the error taxonomy as areas that will grow **additively**; revisit
  `session_id`/`is_new` neutrality when a 2nd provider appears.

### Boundary D — ConversationService ↔ SessionManager

| Dimension | Contract |
| --- | --- |
| **Public API** | `resolve(signal_user_id) -> ResolvedSession{session_id, is_new}`, `commit(signal_user_id, claude_session_id) -> SessionRecord`. Both **synchronous**. |
| **Ownership** | Manager: new-vs-resume decision, mints session ids, owns mapping semantics. Service: sequences resolve → generate → commit. |
| **Dependencies** | Service → concrete `SessionManager`. Manager → abstract `SessionRepository`. |
| **Invariants** | `resolve` is read-only (no persist); `commit` persists (create-on-new / update-on-existing). Session id minted by the manager. |
| **Failure** | `SessionRepositoryError` propagates through the manager to the Service (and on to the Router boundary). |
| **Concurrency** | Not thread-safe; single-flight per user assumed. Concurrent turns for one user could race (create→create ⇒ `SessionRepositoryError`). |
| **Private** | `id_factory`, the repository reference. |

**Leaks & risks**
- **`commit` returns `SessionRecord`, but the only caller discards it.** The Service
  calls `commit(...)` and ignores the result — the return type over-exposes
  persistence detail the boundary doesn't consume.
- **`resolve`/`commit` are sync.** A future async persistence backend would force
  them async — a breaking change. **Risk (low-probability) for async storage.**
- **Verdict:** FREEZE the two method names/args. Note `commit`'s return as advisory
  (or narrow to `None` at v1.0). Sync-vs-async is a v1.0 question.

### Boundary E — SessionManager ↔ Repository

| Dimension | Contract |
| --- | --- |
| **Public API** | `create`, `get`, `update(…, claude_session_id=None)`, `delete`, `close`, over `SessionRecord{signal_user_id, claude_session_id, created_at, last_used}`; `SessionRepositoryError`. |
| **Ownership** | Repository: persistence only (rows in/out, auto-creates its store). Manager: policy. |
| **Dependencies** | Manager → abstract `SessionRepository`. Impls → their backend (stdlib `sqlite3`). |
| **Invariants** | `create` fails if present; `update` fails if absent; `delete` idempotent (`bool`); `get` → `None` if absent. **Ids only, never history.** |
| **Failure** | Backend errors are wrapped in `SessionRepositoryError` (backend-neutral). |
| **Concurrency** | `SqliteSessionRepository` holds one connection (`check_same_thread=True`) — **not** safe across threads. Single-threaded assumption. |
| **Private** | SQLite connection, SQL, schema. |

**Leaks & risks**
- **`SessionRecord.claude_session_id` bakes a provider name into the generic
  persistence contract.** The persistence layer is supposed to be backend-neutral,
  yet its field is named after one provider. **Risk for multiple Providers.**
- **Unused surface:** `delete` has no caller; `update`'s touch-only branch
  (`claude_session_id=None`) is never used (the manager always passes an id). Both
  are reserved for a future `/new`/reset — speculative but harmless.
- **`update` has dual behavior** (touch vs replace via an optional arg) — mild mixed
  responsibility.
- **Verdict:** FREEZE the CRUD shape. The `claude_session_id` rename is a schema
  migration that must happen **before** a 2nd provider persists sessions, not after.

---

## 2. Cross-cutting findings (the "identify" asks)

**Interfaces that leak implementation details**
- `AIRequest.session_id` / `is_new` — Claude Code's session model in the generic
  provider interface.
- `SessionRecord.claude_session_id` — provider-specific name in the neutral
  persistence layer.
- `AIProvider` docstring — documents a provider-owned session-mapping design that
  was abandoned; contradicts the actual `session_id`-as-input contract.

**Methods with mixed responsibilities**
- `SessionRepository.update(…, claude_session_id=None)` — "touch" and "replace" in
  one method.
- `AIRequest` bundles content (`prompt`), continuity (`session_id`/`is_new`),
  routing (`conversation_id`), and config (`system_prompt`) — acceptable for a
  request DTO, but `conversation_id` is unused.

**Data structures that expose too much**
- `AIRequest.conversation_id` — ignored by every provider.
- `commit(...) -> SessionRecord` — return value discarded by its only caller.
- `SessionRecord.created_at` / `last_used` — surfaced to the manager/service, which
  never read them (persistence metadata leaking upward). Harmless but noted.

**Future-compatibility risks**
- **Streaming:** `connector.send(Reply)`, `handle -> Reply`, `generate ->
  AIResponse` are all single-shot. Must grow via **new** streaming methods, not by
  changing these.
- **Tools / MCP:** `AIResponse{text}` cannot carry tool-use events; there is no
  path for tool/MCP capability config to flow `config → provider invocation`
  (`--allowedTools`, `--mcp-config`). Also gated by the security posture
  (`bypassPermissions`) — hardening must precede enabling tools (ADR-0001 debt #2).
- **Multiple Providers:** `session_id`/`is_new`, `claude_session_id`, and the
  provider-specific error taxonomy are Claude-coupled.
- **Concurrency (any of the above):** the single-flight-per-session invariant is
  real (concurrent same-session `generate`/`resume` corrupts) but **written in no
  contract**. A future concurrency feature could violate it unknowingly.

---

## 3. Recommended changes, ordered by impact

1. **Fix the `AIProvider` base docstring** to state `session_id` is an input and the
   provider does not map `conversation_id`. *(Correctness of a frozen contract.)*
2. **Document the concurrency invariants** in each interface docstring: single-flight
   per session; no concurrent `generate` on the same `session_id`; repository not
   thread-safe. *(Prevents future features from silently breaking assumptions.)*
3. **Promote a shared provider error taxonomy** to `providers/base`
   (`ProviderTimeoutError`, `ProviderRateLimitedError`, `ProviderAuthError`,
   `ProviderOutputError`) with the `ClaudeCode*` errors inheriting. *(Unblocks
   portable error handling before a 2nd provider or user-facing recovery.)*
4. **Adopt an additive-only rule for the envelope/DTO schemas** (`Message`, `Reply`,
   `AIRequest`, `AIResponse`, `SessionRecord`): new **optional** fields only; never
   remove, retype, or repurpose an existing field. *(This is the core "freeze".)*
5. **Record the streaming-as-additive decision:** freeze `handle`/`generate`/`send`
   as single-shot; Streaming lands as new methods.
6. **Clarify `AIRequest.conversation_id` and `commit`'s return** as advisory/unused,
   and mark for narrowing at v1.0.
7. **Plan the `claude_session_id → provider_session_id` rename** as a pre-second-
   provider migration (do it before, not after, a 2nd provider persists).
8. **Neutralize the provider continuity model** (`session_id`/`is_new`) — revisit
   when the 2nd provider's session semantics are known.
9. **Extend `AIResponse` with optional metadata** (model, finish reason, usage) —
   when Tools/MCP/2nd provider need it.
10. *(Optional, low value)* Introduce a `handle`-shaped handler protocol for
    Router↔Service; make persistence async; retire unused `delete`/touch branch.

---

## 4. Safe to implement now (low-risk: doc-only or purely additive)

- **#1 Fix the `AIProvider` docstring** (doc-only; corrects a factual error).
- **#2 Document concurrency/thread invariants** across the five interfaces (doc-only).
- **#3 Add the shared provider error base classes** and have `ClaudeCode*` inherit
  (purely additive; no caller changes; existing `except AIProviderError` still
  works).
- **#4 Write down the additive-only DTO rule** (in the interface docstrings / this
  doc) and **#6 annotate** `conversation_id`/`commit` return as advisory (doc-only).
- **#5 Record the streaming-additive decision** (doc-only, e.g. a short ADR-0002).

These are the touch-ups that let the contracts be **declared frozen** without
constraining future features. None changes a signature or breaks a caller.

## 5. Intentionally wait until v1.0

- **Streaming methods** (`handle_stream`/`generate_stream`/chunked `send`) — additive,
  built when Streaming is actually implemented (needs the security/robustness base).
- **`AIResponse` structured metadata** — add optional fields when Tools/MCP/2nd
  provider require them; specifics are unknown now (YAGNI).
- **`claude_session_id → provider_session_id` rename** — a schema migration;
  sequence it immediately **before** the second provider, not speculatively now.
- **Neutralizing `session_id`/`is_new`** — depends on the 2nd provider's session
  model; designing it blind risks the wrong abstraction.
- **Tool/MCP capability config flow** into provider invocation — gated behind the
  security-hardening milestone; design it with that milestone.
- **Async persistence contract** (`resolve`/`commit`/repository async) — only if a
  non-SQLite async backend is adopted; speculative under the single-daemon model.
- **`MessageHandler` protocol / removing unused repository surface** — cleanups with
  no current payoff; revisit if a second handler or reset feature appears.

---

## Summary

The **method shapes are stable and can be frozen** at all five boundaries. The
work needed *before* declaring the freeze is small and non-breaking: three doc
fixes (provider docstring, concurrency invariants, advisory-field notes), one
additive error-taxonomy change, and one recorded design rule (envelopes grow by
optional fields only; Streaming/Tools/metadata arrive additively). Everything that
would genuinely reshape a contract — streaming methods, response metadata, the
`claude_session_id` rename, provider-continuity neutrality — is correctly deferred
to the moment its driving feature lands, so we avoid designing the wrong
abstraction now.
