# Signal2Claude

Bridge that relays [Signal](https://signal.org/) messages to
[Claude](https://www.anthropic.com/claude) and returns the model's replies to
the sender.

> **No Anthropic API.** Signal2Claude reaches Claude **only** through the
> [Claude Code CLI](https://docs.claude.com/en/docs/claude-code) authenticated
> with a **Claude Max subscription**. There is no API key, SDK, or endpoint
> anywhere in the project. See [`docs/claude-code-cli.md`](docs/claude-code-cli.md).

> **Status:** working MVP. The Signal connector (signal-cli) and the Claude Code
> provider are implemented; a Signal user can hold a real conversation with Claude.
> Scope today is **1:1 text**.

## Features

- Receive 1:1 text messages from Signal (via signal-cli).
- Generate replies with Claude via the Claude Code CLI, using configurable
  prompt templates; multi-turn context is kept by Claude Code's own session.
- Send replies back to the original sender.
- `/new` command to reset the conversation.
- Configurable via a single `config.yaml`.
- Structured, rotating logs under `logs/`.

## Architecture

v0.1 is a single daemon that processes **one message at a time** — no queues, no
workers, no Redis, no multiprocessing. Messages flow through layers with a single
responsibility each:

```
SignalConnector → Router → ConversationService → SessionManager → SessionRepository
                  (transport)  (orchestration)     (session id)      (SQLite)
                                      │
                                      ▼
                               ClaudeCodeProvider → claude -p (Claude Max, no API)
```

Target package layout (the ConversationService / sessions packages are defined in
the design docs and land during implementation — see the roadmap):

```
src/signal2claude/
├── __init__.py
├── __main__.py            # CLI / entrypoint
├── config.py              # Load & validate config.yaml (pydantic models)
├── logging_setup.py       # Central logging configuration
├── models.py              # Transport-facing models (Message, Reply)
├── app.py                 # Wires the object graph and runs the Router loop
├── connectors/            # Message sources/sinks (Signal, placeholder, ...)
│   ├── base.py            # Connector interface
│   └── placeholder.py     # No-op connector used until Signal is implemented
├── core/                  # Transport dispatch
│   └── router.py          # Router — receive → dispatch → send (transport-only)
├── conversation/          # Orchestration layer
│   └── service.py         # ConversationService — message → reply; future: /new,
│                          #   /help, prompts, voice, attachments, moderation, memory
├── sessions/              # Session identity + persistence
│   ├── manager.py         # SessionManager — new vs. resume (backend-agnostic)
│   ├── repository.py      # SessionRepository interface + SessionRecord
│   └── sqlite_repository.py  # SqliteSessionRepository — stdlib sqlite3 (NOT impl.)
├── providers/             # AI reply generators (the API-free seam)
│   ├── base.py            # AIProvider interface + AIRequest/AIResponse
│   └── claude_code.py     # ClaudeCodeProvider — drives `claude` CLI (NOT impl.)
└── prompts/               # Prompt templates + loader
    ├── loader.py
    └── default.txt
```

The design keeps each concern separate and swappable:

1. **Connectors** — where messages come from and go to (`connectors/base.py`).
2. **Router** — the transport-only dispatch loop; freshness, one-turn-at-a-time,
   correlation ids. No knowledge of Claude, sessions, or prompts.
3. **ConversationService** — the orchestration layer where all conversation logic
   accumulates (commands, prompts, transcription, moderation, memory over time).
4. **SessionManager + SessionRepository** — own the `signal_user_id →
   claude_session_id` mapping; the manager is independent of the storage backend,
   which in v0.1 is a **SQLite** repository (Python stdlib `sqlite3`, one table).
5. **Providers** — how a reply is generated. `ClaudeCodeProvider` spawns the Claude
   Code CLI; the interface knows nothing about HTTP/keys/models.
6. **Prompts** — text templates loaded at runtime, versioned alongside the code.

**Claude Code owns the full conversation history** (in its own session store);
Python persists only the id mapping — one source of truth, no duplication.

**Security posture (v0.1):** the provider runs `--permission-mode bypassPermissions`
(full tool set, no prompts) as a deliberate MVP simplification. Tool restriction and
sandboxing are a dedicated hardening milestone, not part of v0.1.

Full design notes: [`docs/architecture.md`](docs/architecture.md),
[`docs/message-flow-v0.1.md`](docs/message-flow-v0.1.md), and
[`docs/claude-code-cli.md`](docs/claude-code-cli.md).

## Prerequisites

- Python 3.12+
- The **Claude Code CLI** installed and logged in to a Claude Max subscription
  (the app shells out to it; it does not manage that credential).
- For Signal delivery: **signal-cli** installed and on `PATH`, with the bot's
  Signal account already registered or linked (the app shells out to it).

## Requirements

- Python 3.12+

## Installation

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

## Running the Doctor

`scripts/doctor.py` is a pre-flight diagnostic: it checks that the machine is
ready to run Signal2Claude and prints an overall `PASS`/`FAIL` (exit code `0` or
`1`). It uses the standard library only and imports nothing from the package, so
it runs even before `pip install -e .`. It is read-only apart from a throwaway
write probe in `logs/` and a temporary database, and it never makes a
subscription-billed Claude call (only `claude --version`).

```bash
python scripts/doctor.py
```

It prints a facts block (project root, OS, Python and Claude versions) followed by
a full checklist — every check shown with `✓` or `✗` — and an overall verdict. The
checks cover Python version, the Claude CLI and its version, Claude authentication,
SQLite, project version, working directory, config file, database creation, and
`logs/` writability. The verbose output is intended for troubleshooting on remote
servers.

```
--------------------------------

Signal2Claude Doctor

Project root:
/home/misiatko/projekty/Signal2Claude

OS:
Ubuntu 22.04

Python version:
3.12.4

Claude version:
2.1.201

--------------------------------

✓ Python 3.12.4
✓ Claude CLI 2.1.201
✓ Claude authentication (credentials found)
✓ SQLite 3.45.1
✓ Project version 0.1.0
✓ Working directory /home/misiatko/projekty/Signal2Claude
✓ Config file present (config.yaml)
✓ Database create/read OK
✓ Logs writable (logs/)

--------------------------------

✓ Overall PASS

--------------------------------
```

## Usage

```bash
signal2claude --config config.yaml
# or
python -m signal2claude --config config.yaml
```

By default (`connector.type: placeholder`) the app starts a no-op connector that
yields no messages — a harmless dry run. To talk to Claude over Signal, use the
Signal connector below.

## Running with Signal

Signal delivery uses **signal-cli**: the app shells out to it to receive and send
messages (no Anthropic API; no signal-cli-rest-api container required).

**One-time setup**

1. Install `signal-cli` and put it on your `PATH`.
2. Register (or link) the Signal account the bot will use — see the signal-cli
   docs. That account *is* the bot; users message its number.
3. Log the Claude Code CLI in to your Claude Max subscription.

**Configure** `config.yaml`:

```yaml
connector:
  type: signal
  signal:
    account: "+15550000000"   # the bot's registered Signal number
    signal_cli: signal-cli    # binary name/path (default)
    poll_interval_seconds: 2  # how often to check for new messages
```

**Run**

```bash
signal2claude --config config.yaml
```

A Signal user who texts the bot's number now gets Claude's reply, with multi-turn
context and the `/new` reset command. Scope today is **1:1 text** — group messages
and attachments are ignored.

## Running the smoke test

`scripts/demo_claude_code.py` is a **manual integration test**: it invokes the
real `claude` CLI through `ClaudeCodeProvider` to prove the provider works end to
end, including **resuming a session**. It is not a unit test and is not run by
`pytest` — it makes real, subscription-billed Claude calls, so you run it yourself.

It runs two turns: (1) a new session that plants a random code word, then (2) a
resume of the same session that asks whether Claude remembers. If the code word
comes back in the resumed reply, it prints `PASS` (and exits `0`); otherwise
`FAIL` (exit `1`).

**Prerequisites:** the Claude Code CLI installed, on your `PATH`, and logged in to
a Claude Max subscription (no Anthropic API key is used).

```bash
python scripts/demo_claude_code.py
python scripts/demo_claude_code.py --model opus
```

Expected output:

```
--------------------------------------------------

[Turn 1 - new session]

Prompt:
Hello! Please remember this code word: "a1b2c3d4". ...

Claude reply:
Got it — I'll remember "a1b2c3d4".

Claude session:
89b85fb5-bf06-4b3b-9411-b11bb6a896c6

--------------------------------------------------

[Turn 2 - resume same session]

Prompt:
Do you remember my previous message?

Claude reply:
Yes — you asked me to remember the code word "a1b2c3d4".

--------------------------------------------------

Resume manually:

claude --resume 89b85fb5-bf06-4b3b-9411-b11bb6a896c6

Memory check: looking for code word "a1b2c3d4" in the resumed reply
Result: PASS
--------------------------------------------------
```

The printed session id is the one the script assigned (Python owns session ids);
Claude stored the transcript under it, so `claude --resume <id>` continues the
same conversation. If Claude Code is missing or not authenticated, the script
prints a friendly message and exits non-zero instead of a traceback.

## Configuration

All runtime settings live in `config.yaml`. There is **no API key** to set —
Claude access comes from the logged-in Claude Code CLI. The `provider` block
configures how the `claude` binary is invoked (binary path, optional model,
timeout, extra flags). Session identity is persisted in a small local **SQLite**
database (path configured under a `sessions` block during implementation); it
stores only the `signal_user_id → claude_session_id` mapping, never conversation
content. See the comments in `config.yaml` for each option.

## Development

```bash
ruff check .        # lint
ruff format .       # format
mypy                # type-check
pytest              # run tests
```

## Roadmap

- [ ] Scaffold the new packages: `core/router.py`, `conversation/service.py`,
      `sessions/{manager,repository,sqlite_repository}.py` (interfaces + stubs).
- [ ] Implement `SqliteSessionRepository` (stdlib `sqlite3`, one `sessions` table).
- [ ] Implement `SessionManager` (new vs. resume) on top of the repository.
- [ ] Implement `ClaudeCodeProvider` against the Claude Code CLI
      (`--permission-mode bypassPermissions`; see
      [`docs/claude-code-cli.md`](docs/claude-code-cli.md)).
- [ ] Implement `ConversationService` (v0.1: message → reply) and the `Router` loop.
- [ ] Implement the Signal connector (`connectors/signal.py`).
- [ ] **Hardening milestone:** tool restriction, sandboxing, unprivileged user.
- [ ] Deployment docs (systemd / Docker).
- [ ] Later: conversation commands (`/new`, `/help`), voice, attachments,
      moderation, memory (all inside `ConversationService`).

## License

MIT
