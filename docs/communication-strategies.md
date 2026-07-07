# Communicating with the Claude Code CLI — three strategies

How `ClaudeCodeProvider` (and what sits in front of the `Engine`) should drive
the `claude` CLI, given the constraints:

- Claude **Max subscription** (one shared account), **no Anthropic API**.
- Long-running **daemon** on a **Linux server**.
- Messages arrive from **Signal** (bursty, latency-tolerant).
- **Multiple simultaneous users** expected in the future.

## The binding constraint: one shared subscription

Every strategy shares a single Claude Max account. That account has **rate
limits** (rolling multi-hour windows plus weekly caps) and cannot serve
unbounded concurrency. So the real bottleneck is **not** how fast one process
starts — it is *how many Claude turns per hour the subscription allows and how
we schedule them fairly across users*. Any "production-ready for multiple users"
answer must have a single place to throttle, back off, and serialise. Keep that
in mind while reading the options.

Two facts about the CLI that matter throughout:

- **Sessions persist to disk.** A conversation is a `--session-id <uuid>` whose
  transcript lives under `~/.claude/`. Any process can `--resume` it later, so
  context survives process exit. Continuity does **not** require a resident
  process.
- **Concurrent resume of the *same* session corrupts it.** Two turns for one
  user must be serialised per conversation.

---

## Strategy 1 — Launch Claude Code per request

Spawn `claude -p "<text>" --output-format json --resume <session>` for each
incoming message; parse stdout; the process exits.

**How it meets continuity:** map each Signal thread → a session id, `--resume`
it every turn.

### Pros
- **Simplest** possible model; maps 1:1 onto the existing `AIProvider` contract
  ("one request → one reply"). No lifecycle to manage.
- **Naturally multi-user & stateless.** Each request is independent; a crash
  affects one message, not the daemon.
- **No leak surface.** The Node process dies after each turn, so long-running
  memory growth is a non-issue.
- **Crash-resilient.** Nothing to recover; the OS reaps the child.

### Cons
- **Startup cost per turn** (~1–3 s to boot Node + load auth) added to every
  reply. Tolerable for messaging, wasteful at volume.
- **No built-in concurrency control.** Nothing stops N users triggering N
  simultaneous `claude` processes → rate-limit rejections, CPU/RAM spikes, and
  possible **credential-refresh races** on the shared token file.
- **No backpressure, retries, ordering, or fairness** on its own. Two fast
  messages from one user can resume the same session concurrently → corruption.
- **No observability** beyond per-process exit codes.

**Verdict:** an excellent *execution primitive* and a fine **v0** for a single
user — but not, by itself, "production-ready for multiple simultaneous users."

---

## Strategy 2 — Keep Claude Code running continuously

Hold one (or a pool of) long-lived `claude` processes in streaming mode
(`--input-format stream-json --output-format stream-json`); write turns to
stdin, read replies from stdout. (The Claude Agent SDK is essentially a managed
wrapper around exactly this.)

### Pros
- **Lowest per-turn latency** — no cold start; the process is warm.
- **Natural in-process context** for a single ongoing conversation.
- Good fit **if** the user set is small and fixed (e.g. a personal bot).

### Cons
- **One resident process ≈ one conversation.** Serving many users means a
  **pool of resident processes** (one per active thread) → memory grows with
  concurrency; the Node footprint per process is not small. Scales badly toward
  "many users."
- **Long-lived Node processes leak** and drift; you need health checks, memory
  ceilings, and periodic recycling — the exact overhead Strategy 1 avoids.
- **Fragile lifecycle.** A hung/crashed child must be detected, drained, and
  respawned without losing queued turns; stdin/stdout framing and partial reads
  must be handled carefully.
- **Still doesn't solve the real bottleneck.** The shared subscription rate
  limit is unchanged; you've added process-management cost without adding
  throttling or fairness.
- **Concurrency control still absent** unless you build it around the pool.

**Verdict:** wins only on per-message latency for a **small, fixed** audience.
Its costs grow with the very thing the project is planning for (more users), so
it works against the stated future.

---

## Strategy 3 — Queue / worker architecture

Signal ingestion **enqueues** normalised messages onto a broker. A **bounded
pool of workers** consumes them, each worker producing a reply by invoking the
CLI (using Strategy 1's per-request spawn — or Strategy 2's resident process —
as its internal primitive). Replies are sent back to Signal.

```
Signal-cli ─► ingest ─► [ queue, keyed by conversation ] ─► worker pool ─► claude -p --resume
                                     ▲                            │
                                 backpressure              rate governor
                                                                  │
                                                             send reply ─► Signal
```

### Pros
- **Single control point for the shared subscription.** Bounded worker count +
  a global rate governor = the throttle the Max plan demands. Backpressure is
  natural: the queue absorbs bursts instead of hammering Claude.
- **Per-conversation ordering & isolation.** Key the queue by conversation (or
  use a keyed lock) so one user's turns serialise — no same-session corruption —
  while different users proceed in parallel up to the pool limit.
- **Fairness** across users (round-robin / weighted scheduling) once traffic is
  contended.
- **Resilience:** retries with backoff on rate-limit/transient failures, a
  dead-letter path after N attempts, and at-least-once delivery. A worker crash
  loses no message.
- **Observability & operability:** queue depth, per-user throughput, latency,
  and failure rates are all measurable in one place.
- **Horizontally scalable** later (multiple worker hosts) if the broker is
  external.

### Cons
- **Most moving parts** — a broker, workers, and their supervision.
- **Over-engineered for one user.** The machinery earns its keep only under
  concurrency/bursts.
- **Broker is new infrastructure** *if* you reach for Redis/RabbitMQ. Mitigated
  by starting with an **in-process async queue** inside the single daemon and
  externalising only if/when you need multi-process scale.
- Adds a small amount of **latency** (enqueue → dequeue) vs. a direct call —
  negligible for messaging.

**Verdict:** the only option that directly addresses the shared-subscription
bottleneck, per-conversation safety, fairness, and burst tolerance — i.e. the
stated constraints.

---

## Side-by-side

| Concern | 1. Per-request | 2. Continuous | 3. Queue/worker |
| --- | --- | --- | --- |
| Implementation complexity | Lowest | Medium | Highest |
| Per-turn latency | +cold start | Lowest | +cold start (+tiny queue hop) |
| Memory over time | Flat (dies each turn) | Grows / leaks; needs recycling | Flat workers (per-request primitive) |
| Multi-user scaling | Good but uncontrolled | Poor (≈1 proc/convo) | **Best** |
| Shared rate-limit control | None | None | **Central** |
| Per-conversation ordering | Manual | Per-process | **Built-in (keyed)** |
| Backpressure / bursts | None | Weak | **Native** |
| Retries / dead-letter | None | Manual | **Native** |
| Crash resilience | Excellent | Fragile | **Excellent** |
| Observability | Poor | Medium | **Best** |
| Best fit | v0 / single user | Small fixed audience, latency-critical | Many users, production |

Note the axes: Strategy 3 is a *coordination layer* whose *execution primitive*
is Strategy 1 or 2. The best production combination is **queue/worker on top of
per-request execution** — you get the queue's control and the per-request
model's statelessness and leak-freedom.

---

## Recommendation

**Adopt Strategy 3 (queue/worker) with Strategy 1 (per-request `--resume`
spawning) as the worker's execution primitive** — but reach it in stages so you
don't build the machinery before it pays off.

**Why this pairing:**
- The shared Max subscription makes **central throttling + fairness**
  non-negotiable once there is more than one user — only the queue provides it.
- Per-request spawning keeps workers **stateless and leak-free**, so the
  long-running daemon stays healthy for weeks; disk-persisted sessions give
  continuity without resident processes.
- Keying the queue by conversation gives **isolation and correct ordering** for
  free, avoiding same-session corruption.
- It preserves the existing seam: `AIProvider` stays "one request → one reply";
  the queue/worker lives **in front of the `Engine`**, not inside the provider.

**Staged rollout (no rework of the `AIProvider` contract):**
1. **v0 (now):** `ClaudeCodeProvider` = per-request spawn behind the existing
   interface. Correct for a single user; validates the CLI integration.
2. **v1 (multi-user):** introduce an **in-process asyncio queue** + **bounded
   worker pool** + **per-conversation keyed lock** + a **global rate governor**
   (semaphore + backoff on rate-limit). Still one daemon, one deployable.
3. **v2 (scale-out, only if needed):** swap the in-process queue for an external
   broker (Redis/RabbitMQ) to run workers across processes/hosts. The worker
   code and the provider are unchanged.

**Explicitly not chosen:** Strategy 2 as the primary model — its costs (memory
growth, recycling, fragile supervision) rise with user count, working against
the project's future, while doing nothing about the real rate-limit bottleneck.
Keep it in reserve only if per-message latency ever becomes critical for a small
fixed audience; even then it slots in as an alternative worker primitive behind
the same queue.
