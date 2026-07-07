# Talking to Claude without the Anthropic API

Signal2Claude **never** calls the Anthropic API. It does not hold an API key,
an endpoint URL, or an SDK client. Instead, every AI reply is produced by
invoking the **Claude Code CLI** (`claude`) that is already installed and logged
in to a **Claude Max subscription** on the host.

This document describes how the (not-yet-implemented) `ClaudeCodeProvider` is
expected to bridge the application to that CLI.

## Why this approach

- **Subscription, not metered API.** A Claude Max plan grants access through the
  Claude Code CLI's own login. Reusing it means no separate billing, no API key
  management, and no secret to leak.
- **Local trust boundary.** The credential lives inside the CLI's config, owned
  by the OS user. Signal2Claude only spawns a process; it never sees the token.
- **Swappable.** The CLI is just one `AIProvider` implementation. The rest of
  the app is unaware of it.

## Authentication

Authentication is entirely out of band and is **not** Signal2Claude's job:

1. The operator installs Claude Code.
2. The operator logs in once (interactive login tied to the Claude Max
   subscription). Credentials are cached by the CLI for the OS user.
3. Signal2Claude runs as that same OS user and simply executes `claude`.

If the CLI is not logged in, provider `start()` should fail fast with a clear
message rather than at the first message.

## Invocation model

Each reply is one **non-interactive** ("print") CLI run — no persistent TUI:

```bash
claude --print "<user prompt>" \
    --output-format json \
    --append-system-prompt "<system prompt from prompts/>" \
    [--model <model>] \
    [--session-id <uuid> | --resume <uuid>] \
    [<extra_args...>]
```

Flag-by-flag:

| Flag | Purpose |
| --- | --- |
| `-p` / `--print` | Run a single turn and exit; suppresses the interactive UI. |
| `--output-format json` | Emit a structured result (assistant text + metadata) instead of raw text, so parsing is robust. `stream-json` is available if we later stream. |
| `--append-system-prompt` | Inject the template loaded from `prompts/` as the system prompt. |
| `--model` | Optional; pin a model. Omitted → CLI/subscription default. |
| `--session-id` / `--resume` / `--continue` | Preserve multi-turn context (see below). |

The exact flag names/behaviour must be confirmed against the installed CLI
version (`claude --help`) before implementation.

## Mapping conversations to sessions

`AIRequest.conversation_id` (one per Signal thread) must map onto a Claude Code
**session** so context carries across turns:

- **First turn** of a conversation: start a session with a caller-chosen
  `--session-id <uuid>`, deriving a stable UUID from `conversation_id`.
- **Later turns**: `--resume <uuid>` (or `--continue`) to reuse it.

The provider keeps the `conversation_id → session-id` mapping. Where that
mapping lives (in-memory vs. persisted) is a follow-up decision; in-memory is
acceptable for the first cut, with a note that context is lost on restart.

## Process handling

The provider must:

1. **Locate the binary** (`config.provider.claude_code.binary`, default
   `claude`) and verify it exists during `start()`.
2. **Spawn without a shell** — `asyncio.create_subprocess_exec(...)`, never
   `create_subprocess_shell`, so untrusted message text can never be
   interpreted as shell syntax. The prompt is passed as a distinct argv entry
   (or via stdin).
3. **Enforce a timeout** (`timeout_seconds`); kill the process group on expiry.
4. **Parse stdout as JSON** and extract the assistant's final text.
5. **Map failures** (non-zero exit, timeout, unparseable output, not-logged-in)
   to `AIProviderError` with actionable messages.

## Security notes

- Treat all Signal message text as untrusted: it is data, never a command. Only
  `exec`-style spawning with argv arrays is acceptable.
- Do not log full prompts/replies at `INFO`; they may contain private content.
- The CLI runs with the host user's permissions and tools. Consider running it
  in a constrained working directory / sandbox so a prompt cannot drive it into
  unintended file or shell actions. This is an open hardening item.

## Out of scope for now

- Streaming partial replies back to Signal.
- Tool-use / attachments.
- Concurrency limits across many simultaneous conversations.

These are deferred until after the first working `ClaudeCodeProvider`.
