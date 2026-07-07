# Design: Integrating Claude Code (Max subscription, no Anthropic API)

**Status:** Proposed · **Audience:** maintainers · **Scope:** architecture only — no
implementation prescribed here.

Ground truth for this document was taken from the CLI actually installed on the
host: `claude` **v2.1.202**. Flag behaviour below was read from `claude --help`,
not assumed.

---

## 1. Executive summary

The project is already, structurally, on the right track: there is a clean
`AIProvider` seam, no API key anywhere, and the intent ("Claude Max via the CLI,
never the API") is stated in code, config, and docs. **The problem is not that the
code secretly calls the Anthropic API — it does not.** The problem is subtler and
more important:

> The current `AIProvider` contract models Claude Code as a **stateless
> text-completion endpoint** (`generate(prompt) -> text`). But Claude Code is an
> **autonomous agent with a tool loop, a persistent session store, its own
> permission system, and a shared-subscription rate limit.** The abstraction is
> shaped like the very API we are refusing to use.

That mismatch is the source of every real risk here: security (untrusted Signal
text driving an agent that can run Bash/Edit), correctness (who owns conversation
history — the app or the CLI session?), and operability (a single shared account
with hard rate limits and no throttle). This document keeps the good seam and
re-specifies it around what Claude Code actually *is*.

**Recommendation:** Keep the `AIProvider` seam. Redefine the provider contract to
be *session-aware* and *tool-constrained*. Implement it as a **per-request `claude
-p --resume` subprocess** with **all tools disabled by default**. Put a
**queue + rate governor + per-conversation lock** in front of the `Engine`, not
inside the provider (as `docs/communication-strategies.md` already concludes).
Persist the `conversation_id → session-id` map to disk.

---

## 2. Review of the current architecture

### What is right (keep it)

- **The provider seam exists and is honest.** `providers/base.py` deliberately
  excludes keys/endpoints/models. This is the correct boundary and the reason the
  "no API" goal is even reachable.
- **Connector/provider/core/prompts separation** is clean and testable. The
  `Engine` depends only on the abstraction.
- **Config is typed and secret-free.** No API key field exists to tempt anyone.
- **The strategy analysis is already done well.** `communication-strategies.md`
  reaches the correct conclusion (queue/worker over per-request spawn). This design
  adopts it rather than re-deriving it.

### What is wrong or under-specified (fix it)

| # | Issue | Why it matters |
|---|-------|----------------|
| R1 | **Provider contract is API-shaped**: one request → one text reply, no session identity in/out, no metadata. | Throws away session identity, cost/limit telemetry, and error typing you need for a *shared* account. See §4. |
| R2 | **Ownership of conversation history is ambiguous.** `processing.history_limit: 20` implies the *app* keeps history, but the CLI *session* also keeps the full transcript on disk. | Double source of truth. If both trim independently, context desyncs. Exactly one must own it. |
| R3 | **`system_prompt` is sent on every `AIRequest`.** | API thinking (system prompt is re-sent each call). With a resumed session the system prompt is already established; re-appending it every turn is redundant and can drift. |
| R4 | **Tool posture is undefined.** Claude Code defaults to a full tool set (Bash, Edit, file access, web). | This is the top risk. Untrusted Signal text would be driving an agent that can touch the filesystem and shell. Must be *closed by default*. See §9-S1. |
| R5 | **Session persistence is "in-memory, TBD".** | On daemon restart every conversation silently loses continuity. For a long-running server this is a correctness bug, not a nicety. |
| R6 | **No concurrency/rate control anywhere in the object model.** | One shared Max account with rolling + weekly caps. Nothing in the current wiring can serialise per-conversation or throttle globally. |
| R7 | **Hard dependency on an unversioned external CLI contract.** | Flags/output JSON shape can change between `claude` releases. Nothing pins or adapts to a version. |
| R8 | **`timeout_seconds: 120` assumes API-like latency.** | An agent turn (even tool-less) plus ~1–3 s Node cold-start is slower and burstier than an API call. Timeout must be a policy, and cold-start is per-turn in the per-request model. |

---

## 3. Anthropic-API assumption audit

The task asks specifically: *find everything that assumes the Anthropic API.* The
honest answer is **there is no live API dependency** — no `anthropic` package, no
key, no endpoint, no SDK import (`pyproject.toml` deps are only `pydantic` +
`pyyaml`). What remains is **API-shaped residue in the design**, which is what to
correct:

| Location | API-shaped assumption | Correct framing for Claude Code |
|----------|----------------------|-------------------------------|
| `providers/base.py` `AIRequest`/`AIResponse` | Stateless completion: prompt in, text out, no session identity. | Turn *within a session*: request carries/returns a session id; response carries metadata (model used, stop reason, rate-limit signal). |
| `providers/base.py` `system_prompt` per request | System prompt re-sent every call. | Established once when a session is created; not re-appended on resume. |
| `config.py` `model: str \| None` "leave empty for default" | Free model choice per call, as with the API. | Model is subscription-governed; CLI takes aliases (`opus`/`sonnet`). Treat as a coarse policy knob, not a per-request parameter. |
| `config.py` `processing.history_limit: 20` | App resends N prior turns each call (classic API pattern). | The CLI **session owns** the transcript on disk. App-side history is redundant unless deliberately chosen. Pick one owner (§4, R2). |
| `providers/claude_code.py` docstring | Frames generation as "extract assistant text from JSON". | Fine as far as it goes, but omits tools, permissions, and rate limits — the parts that distinguish an agent from an endpoint. |

**One concrete trap to document loudly:** the CLI's `--bare` flag forces auth to
`ANTHROPIC_API_KEY`/`apiKeyHelper` and *never reads OAuth/keychain*. Using `--bare`
(tempting, since it disables hooks/CLAUDE.md/plugins for a clean run) would
silently **re-introduce the Anthropic API** and break the entire premise. The
provider must **never** pass `--bare`. This belongs in an explicit "forbidden
flags" guard.

---

## 4. The reframe: Claude Code is an agent, not an endpoint

Everything downstream follows from taking this literally.

| Property | Anthropic API (rejected) | Claude Code CLI (adopted) |
|----------|--------------------------|---------------------------|
| Unit of work | Stateless completion | A **turn** inside a persistent **session** |
| History | Caller resends it each call | **CLI owns it on disk** (`~/.claude/…`, keyed by session UUID) |
| Auth | API key in the process | OAuth/subscription in the CLI's own store; app never sees it |
| Capabilities | Text (+ tools you wire) | **Full agent tool loop by default** (Bash/Edit/files/web) |
| Concurrency | Per-key rate limit, high | **One shared account**, rolling + weekly caps, low |
| Failure modes | HTTP status | exit code + JSON error + not-logged-in + rate-limit + tool-permission block |
| Startup | none | ~1–3 s Node cold start per `-p` invocation |

The provider contract must expose exactly the three things this table adds that the
API did not: **session identity**, **tool constraint**, and **rich outcome**
(so the layer above can throttle, retry, and route errors).

---

## 5. Recommended architecture

Two layers, unchanged seam:

```
                         in front of Engine (new)                    unchanged seam
  ┌─────────┐   Message   ┌───────────────────────────┐   AIRequest   ┌──────────────────┐
  │ Signal  │ ─────────►  │  Intake → Queue (keyed by  │ ───────────►  │  AIProvider      │
  │ connector│ ◄─────────  │  conversation) → Worker    │ ◄───────────  │  (session-aware) │
  └─────────┘    Reply     │  pool + Rate Governor +    │   AIResponse  └────────┬─────────┘
                           │  per-conversation lock     │                        │
                           └───────────────────────────┘                         ▼
                                                              ClaudeCodeProvider (per-request)
                                                              claude -p --resume <sid>
                                                                --output-format json
                                                                --tools ""            (closed by default)
                                                                --permission-mode manual
                                                              → parses JSON → AIResponse
                                                              (NO Anthropic API; NO --bare)
                                                                        │
                                                                        ▼
                                                              SessionStore (conversation_id ↔ session uuid,
                                                                          persisted to disk)
```

**Principles**

1. **The provider is a thin, stateless executor of one turn.** It spawns `claude
   -p`, maps a conversation to a session, parses JSON, returns a rich result. No
   queueing, no throttling, no history logic inside it.
2. **All coordination lives in front of the `Engine`.** Queue, bounded worker pool,
   global rate governor (semaphore + backoff), and a per-conversation keyed lock.
   This is the single place the shared subscription is protected.
3. **The CLI session owns conversation history** (R2 resolved: session is the sole
   owner). `history_limit` is repurposed or removed; the app does not resend turns.
4. **Tools are closed by default** (`--tools ""`). A Signal relay is a
   conversationalist, not an operator of the host. Opening any tool is an explicit,
   audited config decision.
5. **Sessions are persisted** so continuity survives daemon restarts.

---

## 6. Required interfaces

Described as contracts, not code.

### 6.1 `AIProvider` (revised)

- `start()` — verify the binary exists **and is logged in to a subscription**
  (fail fast, clear message); assert forbidden flags (`--bare`) are absent.
- `generate(AIRequest) -> AIResponse` — execute exactly one turn.
- `stop()` — release resources.

**`AIRequest` gains:**
- `prompt: str` — the user text (untrusted; passed as argv/stdin, never shell).
- `conversation_id: str` — stable per Signal thread.
- `session_id: str | None` — the mapped CLI session UUID, or `None` for a new one.
- `is_new_session: bool` — drives create-vs-resume and whether the system prompt is
  applied (R3: only on create).

**`AIResponse` gains** (beyond `text`):
- `session_id: str` — the session actually used (so the store can record it).
- `model: str | None`, `stop_reason: str | None` — telemetry.
- `usage / limit hints` — whatever the JSON exposes about rate-limit proximity.

**Typed errors** (not one generic `AIProviderError`): `NotLoggedIn`,
`RateLimited(retry_after?)`, `Timeout`, `ToolBlocked`, `MalformedOutput`,
`CliFailure(exit_code)`. The governor/worker layer routes on these (backoff vs.
user-facing message vs. dead-letter).

### 6.2 `SessionStore` (new)

- `get(conversation_id) -> session_id | None`
- `put(conversation_id, session_id)`
- Durable (SQLite or a JSON file under the app's state dir). Deterministic
  UUIDv5 from `conversation_id` is acceptable as the *derivation*, but the mapping
  and "has this session been created yet?" state must still be persisted.

### 6.3 `RateGovernor` (new)

- `acquire()` / `release()` — global concurrency cap (semaphore) sized to the
  account, plus backoff state honouring `RateLimited(retry_after)`.
- Single instance, shared by all workers. This is the shared-subscription throttle.

### 6.4 `ConversationLock` (new)

- Per-`conversation_id` mutex. Guarantees **no concurrent `--resume` of the same
  session** (the CLI corrupts a session resumed twice concurrently). Different
  conversations proceed in parallel up to the governor's cap.

### 6.5 Connector / Engine

- `Connector` and `Message`/`Reply` are unchanged.
- `Engine` stays "one message → one reply via provider," but now runs *inside a
  worker* holding the conversation lock and a governor slot; it consults the
  `SessionStore` to populate `AIRequest.session_id`/`is_new_session`.

---

## 7. Required providers

| Provider | Role | Status |
|----------|------|--------|
| `ClaudeCodeProvider` | The only production provider. Per-request `claude -p --resume`, tools closed, JSON out. | To implement against the revised contract. |
| `FakeProvider` (test) | Deterministic canned replies; no subprocess. Enables engine/queue tests without the CLI or the account. | Add — currently only a `NotImplementedError` stub is tested. |

Explicitly **not** a provider: anything named `anthropic_api`, `sdk`, or `http`.
The Claude **Agent SDK** is also **out of scope** as a provider: its default auth
path is the API key, so adopting it risks re-introducing exactly what we forbid.
Raw CLI subprocess is the auth-safe choice. Revisit only if the SDK gains a
first-class subscription-auth mode.

**Canonical invocation** (verified flags, v2.1.202):

```
claude -p "<untrusted prompt as a single argv or via stdin>" \
  --output-format json \
  --tools "" \                         # closed by default; open explicitly if ever needed
  --permission-mode manual \           # never bypassPermissions for untrusted input
  ( --session-id <uuid> --append-system-prompt <tmpl>   # first turn
    | --resume <uuid> ) \              # subsequent turns (system prompt already set)
  [ --model opus ]                     # optional coarse policy
  [ --fallback-model sonnet ]          # optional; only valid with -p
# FORBIDDEN: --bare (forces ANTHROPIC_API_KEY), --dangerously-skip-permissions,
#            --add-dir, --allow-dangerously-skip-permissions
```

Spawn with `asyncio.create_subprocess_exec` (argv array, **never** a shell).

---

## 8. Message flow

**First message in a thread:**

1. Signal connector yields `Message(sender, text, conversation_id, timestamp)`.
2. Intake drops it if older than `max_message_age_seconds`; else enqueues keyed by
   `conversation_id`.
3. A worker dequeues, acquires the conversation lock, then a governor slot.
4. `SessionStore.get(conversation_id)` → `None` ⇒ derive a new session UUID,
   `is_new_session=True`.
5. `Engine.handle` builds `AIRequest(prompt, conversation_id, session_id=new,
   is_new_session=True)`.
6. `ClaudeCodeProvider.generate` runs `claude -p --session-id <uuid>
   --append-system-prompt <tmpl> --tools "" --output-format json`.
7. On success: `SessionStore.put(conversation_id, uuid)`; return `AIResponse`.
8. Worker releases slot + lock; connector sends `Reply` to `sender`.

**Follow-up message:** identical, except step 4 finds an existing `session_id`,
step 6 uses `--resume <uuid>` and **omits** the system prompt.

**Rate-limited turn:** provider raises `RateLimited(retry_after)`; worker releases
the lock, the governor backs off globally, the message is re-queued (bounded
retries → dead-letter with a user-facing "busy, try later" reply).

**Daemon restart:** in-flight queue is lost (at-least-once only if the broker is
external), but **sessions survive** because the store and the CLI transcripts are
on disk — continuity is preserved.

---

## 9. Risks

- **S1 — Untrusted input drives a capable agent (highest).** Signal text is fully
  attacker-controlled and reaches an agent that, by default, can run Bash and edit
  files. *Mitigation:* `--tools ""` by default; `--permission-mode manual` (never
  `bypassPermissions`); run the daemon as an unprivileged user in a constrained
  working directory; forbid `--add-dir`/`--dangerously-skip-permissions`; treat any
  tool-enabling as a reviewed exception. Prompt-injection is still possible in the
  *text* of replies, so also cap/scan outbound length.
- **S2 — Silent API re-introduction via `--bare`** (or a future contributor adding
  an SDK). *Mitigation:* forbidden-flags guard in `start()`; a test asserting no
  `anthropic`/API-key code path; document the `--bare` auth behaviour.
- **S3 — Shared-account rate limits.** One account, rolling + weekly caps.
  *Mitigation:* the governor is mandatory, not optional; surface limit proximity
  from response metadata; fair scheduling across users.
- **S4 — Same-session corruption** from concurrent resume. *Mitigation:*
  per-conversation lock (§6.4).
- **S5 — CLI contract drift.** Flags/JSON shape change between releases.
  *Mitigation:* pin/record a known-good `claude --version`; parse JSON defensively;
  a thin smoke test on start; keep the invocation in one adapter.
- **S6 — Auth expiry mid-run.** The subscription login can lapse. *Mitigation:*
  detect `NotLoggedIn`, stop consuming the queue, alert the operator; do **not**
  fall back to an API key.
- **S7 — Cold-start latency & throughput.** ~1–3 s Node boot per turn.
  *Mitigation:* acceptable for messaging; if it ever isn't, a warm-process worker
  primitive (strategy 2) slots behind the same queue without contract changes.
- **S8 — Privacy in logs.** Prompts/replies may be personal. *Mitigation:* never
  log bodies at INFO; redact by default.
- **S9 — Session/disk growth** under `~/.claude`. *Mitigation:* retention/eviction
  policy for old sessions; monitor disk.

---

## 10. Trade-offs

- **Per-request spawn vs. resident process.** Chosen: per-request. Buys
  statelessness, leak-freedom, and crash isolation at the cost of cold-start
  latency. The right default for a bursty, latency-tolerant relay on one account.
- **CLI session owns history vs. app owns history.** Chosen: CLI/session owns it.
  Simpler, single source of truth, survives restart; cost is less app-level control
  over trimming (acceptable — the CLI manages context). This retires
  `history_limit`.
- **Tools closed vs. open.** Chosen: closed. Sacrifices agentic capability for
  safety. Correct for a public-facing relay; revisit per-use-case behind explicit
  config.
- **Raw CLI vs. Agent SDK.** Chosen: raw CLI. More parsing/robustness work, but it
  is the only path that *guarantees* subscription auth and no API. 
- **In-process queue vs. external broker.** Chosen: in-process first, external only
  at multi-host scale. Avoids new infra until concurrency justifies it.
- **Richer provider contract vs. minimal one.** Chosen: richer (session id +
  metadata + typed errors). More surface, but the coordination layer cannot do its
  job (throttle/retry/route) without these signals.

---

## 11. Migration steps

Each step is independently shippable; no step rewrites the `AIProvider` seam, only
sharpens it. **No implementation is prescribed here — this is the sequence.**

1. **Lock the premise.** Add a "forbidden flags / no-API" note to the CLI doc; add
   a guard contract in `start()` (reject `--bare`, API-key env) and a test asserting
   no API code path. Record the supported `claude --version`.
2. **Resolve history ownership (R2/R3).** Decide session-owns-history; remove or
   repurpose `processing.history_limit`; stop planning to re-send system prompt on
   resume.
3. **Revise the provider contract (§6.1).** Extend `AIRequest`/`AIResponse` with
   session id, `is_new_session`, metadata, and typed errors. Update the stub +
   tests; add `FakeProvider`.
4. **Add `SessionStore` (§6.2)** with durable backing; wire `Engine` to consult it.
5. **Implement `ClaudeCodeProvider` v0** — per-request `claude -p`, tools closed,
   JSON parsing, timeout, typed-error mapping. Single-user correct. Validate against
   the real CLI.
6. **Add the coordination layer (v1)** — in-process queue keyed by conversation,
   bounded worker pool, `RateGovernor`, `ConversationLock`, retry/backoff/dead-letter.
7. **Implement the Signal connector** against the unchanged `Connector` interface.
8. **Harden (S1/S6/S8/S9)** — unprivileged user, constrained cwd, log redaction,
   session retention, auth-lapse alerting; deployment (systemd) docs.
9. **(Only if needed) v2 scale-out** — swap the in-process queue for an external
   broker; provider and worker code unchanged.

---

## 12. One-line verdict

The seam is right; the *shape* of the seam is still the API's. Re-cut the provider
contract around **session + tools + rich outcome**, put the shared-account throttle
in front of the `Engine`, keep every tool closed and `--bare` forbidden — and
Claude Code becomes a first-class provider with the Anthropic API provably absent.
