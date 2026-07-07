# E2E validation runbook — first real Signal ↔ Claude conversation

Goal: replace assumptions with reality. Validate the **current** implementation
end to end against a real Signal account. This is a validation runbook, not a
redesign — if something is wrong, the fix is localized (usually the parser), and
only a `Message`-shape change would be an architectural trigger.

The golden rule of this runbook: **prove each external tool works standalone
before blaming the glue.** signal-cli and Claude Code are each validated on their
own first, so any remaining failure is isolated to our code.

---

## 0. Prerequisites

- A Linux host to run the daemon on.
- **Python 3.12+** with the project installed. (The repo's committed `.venv` is
  Python 3.10 and unusable; create a real 3.12 env.)
  ```bash
  python3.12 -m venv .venv && source .venv/bin/activate && pip install -e .
  # (or reuse the uv-managed .venv312 if present)
  ```
- **Claude Code CLI** installed and logged in to a Claude Max subscription.
- **signal-cli** installed (below).
- **Two Signal identities:** the *bot's* number (driven by signal-cli) and *your*
  personal Signal app to message it from.
- `sqlite3` CLI (optional, for inspecting the session DB).

Run the doctor to confirm the Python/Claude/SQLite/config side:
```bash
python scripts/doctor.py     # expect Overall PASS
```
Note: the doctor does **not** check signal-cli — that's verified separately below.

---

## 1. Install signal-cli

1. Install a JRE 17+ (for the standard build) **or** use the native build (no
   Java). Download a release from https://github.com/AsamK/signal-cli/releases.
2. Extract and put `signal-cli` on your `PATH`.
3. Verify and **record the version** (the JSON envelope shape can vary by version):
   ```bash
   signal-cli --version        # e.g. "signal-cli 0.13.x"
   ```

---

## 2. Register the bot's account

Pick ONE:

**A. Dedicated number (recommended — the bot is a distinct identity):**
```bash
signal-cli -a +BOTNUMBER register            # may require a captcha:
# If prompted, get a token from https://signalcaptcha.org and:
# signal-cli -a +BOTNUMBER register --captcha <token>
signal-cli -a +BOTNUMBER verify 123456       # code from SMS/voice
```

**B. Link to your existing Signal account (no new number, shares your identity):**
```bash
signal-cli link -n "signal2claude"           # prints a tsdevice:/… URI / QR
# Scan it from Signal app → Settings → Linked devices.
```

### 2.1 Prove signal-cli works standalone (critical)

Before touching the daemon, confirm the account can send and receive:
```bash
# Send yourself a message — it should arrive in your Signal app:
signal-cli -a +BOTNUMBER send -m "standalone send test" +YOURNUMBER

# Now text the bot from your phone, then:
signal-cli --output=json -a +BOTNUMBER receive
```
You should see a JSON envelope for your message. **Keep that JSON** — it is the
ground truth for the parser (§8). If send and receive work here, Signal is not the
problem later.

> ⚠️ Only one reader per account. Do **not** run `signal-cli receive` manually
> while the daemon is running — each `receive` consumes messages, so they'd race.

---

## 3. Configure the daemon

Edit `config.yaml`:
```yaml
app:
  log_level: DEBUG          # DEBUG for the first run — see provider + session logs
  log_dir: logs
connector:
  type: signal
  signal:
    account: "+BOTNUMBER"
    signal_cli: signal-cli   # or an absolute path
    poll_interval_seconds: 2
provider:
  type: claude_code
  claude_code:
    binary: claude
    system_prompt: default
    timeout_seconds: 120
processing:
  max_message_age_seconds: 0   # 0 disables the freshness drop for testing (see note)
sessions:
  db_path: sessions.db
```

> **Freshness gotcha:** with `max_message_age_seconds: 300`, any messages queued
> for more than 5 minutes when the daemon starts are **dropped** (logged
> `dropped … reason=stale`). Set it to `0` for the first validation, or just send
> a fresh message after startup. Clock skew between the host and Signal's
> timestamps can also trip this.

---

## 4. Run and read the logs

```bash
python -m signal2claude --config config.yaml
# (logs go to the console and to rotating files under logs/)
```

### 4.1 Expected startup logs (INFO)
```
ClaudeCodeProvider ready (binary=claude).
SignalConnector ready (account=+BOTNUMBER).
Signal2Claude is running.
```
If it exits with a traceback here, it's a **startup** failure (§7).

### 4.2 Text the bot "Hello" — expected logs
```
handling message from +YOURNUMBER (session=new)
invoking claude session=<uuid> is_new=True        # DEBUG only
dispatched msg_id=<8-hex>
```
…and **your Signal app receives Claude's reply** within a few seconds.

### 4.3 Follow-up "Do you remember what I said?" — expected logs
```
handling message from +YOURNUMBER (session=resume)
invoking claude session=<same uuid> is_new=False  # DEBUG only
dispatched msg_id=<8-hex>
```
Claude's reply should reference the prior turn (context via `--resume`).

### 4.4 Send "/new" — expected logs
```
command /new from +YOURNUMBER (cleared=True)
dispatched msg_id=<8-hex>
```
Reply: **"Started a new conversation."** — note **no** `invoking claude` line (the
command short-circuits the provider).

> Message **bodies are never logged** — you'll see the sender and session state,
> not the text. That's by design.

---

## 5. Full message flow (what just happened)

```
Your Signal app
      │  text
      ▼
signal-cli (bot account) inbox
      │  daemon poll: `signal-cli --output=json -a +BOT receive`   [SignalConnector.receive]
      ▼
parse envelope → Message                                          [envelope_to_message]
      ▼
Router: freshness/empty filter → _dispatch                        [core/router.py]
      ▼
ConversationService: resolve session → build AIRequest            [conversation/service.py]
      ▼
ClaudeCodeProvider: `claude --print --permission-mode bypassPermissions …`  → real Claude
      ▼
AIResponse(text) → commit session → Reply                         [SessionManager + service]
      ▼
Router: connector.send(reply)                                     [opaque forward]
      ▼
SignalConnector.send: `signal-cli -a +BOT send -m <text> +YOU`
      ▼
Your Signal app  ← Claude's reply
```

---

## 6. Verify every architectural boundary

| Boundary | Observable check |
|---|---|
| **Connector → Router** | After you text the bot, a `handling message from …` line appears — the connector produced a `Message` and the Router dispatched it. |
| **Router filtering** | (optional) leave the daemon down for >5 min with `max_message_age_seconds: 300`, send a message, start it → `dropped … reason=stale`. |
| **Router → ConversationService** | `handling message from +YOU (session=new/resume)` — the service received it. |
| **ConversationService → Provider** | DEBUG `invoking claude session=… is_new=True` on the first message, `is_new=False` on the follow-up. |
| **SessionManager → Repository** | After turn 1: `sqlite3 sessions.db 'SELECT signal_user_id, claude_session_id FROM sessions;'` → one row for `+YOU`. |
| **Provider → Claude** | You get a coherent reply, and the follow-up shows real memory (multi-turn `--resume`). |
| **Router → Connector (send)** | The reply arrives in your Signal app. |
| **Reset path (all layers)** | After `/new`: the `sessions.db` row is gone; the next message creates a **different** `claude_session_id`. |

Session DB probe:
```bash
sqlite3 sessions.db 'SELECT signal_user_id, claude_session_id, created_at, last_used FROM sessions;'
```

---

## 7. Common failure modes

| Symptom | Likely cause | Where it shows |
|---|---|---|
| Startup traceback `signal-cli not found` | binary not on PATH | `SignalCliError` at `connector.start()` |
| Startup traceback `No Signal account configured` | `account` unset | `connector.start()` |
| Startup traceback about Claude | Claude CLI missing/not logged in | `provider.start()` |
| Daemon runs, repeated `signal-cli receive exited N: …` warnings, no messages processed | account not registered / auth / wrong number | `SignalConnector._receive_once` |
| You text the bot, **no** `handling message` log at all | envelopes arriving but parsed to `None` (format mismatch), or nothing arriving | parser vs connector — see §8 |
| `handling message …` then `message dispatch failed msg_id=…` (traceback), **no reply** | Claude error **or** send error (both are caught by the Router's silent error boundary) | §9 to isolate |
| Reply never arrives but logs look clean | `signal-cli send` failed | §9 |
| `dropped … reason=stale` | freshness filter dropped a queued/old message | set `max_message_age_seconds: 0` |
| Captcha error during `register` | Signal requires a captcha | re-run `register --captcha <token>` |

> The Router error boundary logs and continues **without replying** on failure
> (by design — user-facing error replies are a future milestone). So "no reply +
> `message dispatch failed`" is the signature of a downstream failure.

---

## 8. Parser issue vs. connector issue

The **connector** = invoking signal-cli (does the subprocess run and return
output?). The **parser** = turning that output into a `Message`.

- Logs show `signal-cli receive exited N` / `timed out` → **connector** (signal-cli
  invocation itself failing: account, auth, binary, Java).
- Receive succeeds (no such warnings) but **no `handling message` line** when you
  text the bot → **parser** (envelopes received, `parse_json_line` returned
  `None`) — or no message actually arrived.

**Decisive probe** (daemon stopped):
```bash
# 1) text the bot from your phone, then:
signal-cli --output=json -a +BOTNUMBER receive
```
- Raw JSON envelope printed → signal-cli/connector layer is **fine**. Compare its
  shape to what `envelope_to_message` expects:
  `envelope.dataMessage.message` (text), `envelope.sourceNumber`/`source` (sender),
  `envelope.timestamp`. If the real fields differ → **parser fix** in
  `connectors/signal.py` (localized; a `Message`-field addition would be the only
  architectural trigger).
- Nothing / an error → **connector/account** issue (back to §2.1).

> Reminder: manual `receive` consumes the message, so restart the daemon and send
> a fresh one afterward.

---

## 9. Signal problem vs. Claude problem

Isolate each side independently:

- **Claude, standalone:**
  ```bash
  python scripts/demo_claude_code.py     # expect PASS
  ```
  PASS → Claude works; the fault is Signal-side/glue. FAIL → Claude problem
  (login, quota, CLI) — fix that first.
- **Signal, standalone:** §2.1 (`signal-cli send` / `receive`). Works → Signal is
  fine; the fault is the daemon/glue.

Decision matrix:

| Claude smoke test | signal-cli standalone | Daemon reply? | Conclusion |
|---|---|---|---|
| PASS | send+receive OK | works | ✅ success |
| PASS | send+receive OK | no reply, `dispatch failed` | glue/send — inspect DEBUG for `invoking claude`; if present, isolate `signal-cli send` manually |
| PASS | send+receive OK | no `handling message` | parser/format (§8) |
| **FAIL** | — | — | Claude problem (login/quota) |
| — | **FAIL** | — | Signal problem (registration/auth) |

---

## 10. Rollback

Nothing here is destructive; prefer config rollback over code changes.

1. **Stop the daemon:** `Ctrl-C` (clean shutdown: connector/provider stop, DB closed).
2. **Disable Signal:** set `connector.type: placeholder` in `config.yaml` — the app
   runs but processes nothing. No code change, fully reversible.
3. **Reset session state:** `rm sessions.db` — recreated on next start; users begin
   fresh sessions. Safe (ids only, no history in it).
4. **Remove the bot identity (optional):** `signal-cli -a +BOTNUMBER unregister`, or
   remove the linked device from your Signal app.
5. **Code revert (only if the implementation is fundamentally wrong):**
   `git revert` the Signal commits `d3b7bae..8ade71d` — restores the `"signal"`
   branch to `NotImplementedError`. The goal is to validate, so prefer steps 1–2.

---

## 11. Success criteria

The milestone is validated when **all** of these hold on a real account:

1. Daemon starts cleanly (the three startup INFO lines, no traceback).
2. Texting the bot **"Hello"** returns a coherent Claude reply in Signal within a
   few seconds.
3. Logs show `handling message … (session=new)` → (DEBUG `invoking claude …
   is_new=True`) → `dispatched msg_id=…`.
4. `sessions.db` has a row for your number with a `claude_session_id`.
5. A follow-up message is answered **with prior context**; logs show
   `session=resume`, `is_new=False`, same session id.
6. **`/new`** replies "Started a new conversation.", logs `command /new … cleared=True`,
   does **not** invoke Claude, clears the DB row; the next message mints a new
   `claude_session_id`.
7. Every boundary in §6 was observably exercised.
8. No Anthropic API involved (by construction; optionally confirm no
   `ANTHROPIC_API_KEY` in the daemon's environment).

**Meta-criterion:** reality matched the documented assumptions (envelope shape,
signal-cli invocation). Record any deviation as a finding:
- envelope field names differ → localized parser fix;
- a needed field is missing from `Message` (e.g. a source message id) → that's the
  first legitimate **trigger #4** (real integration disproves an assumption) — stop
  and propose, don't silently change the frozen contract.
```
