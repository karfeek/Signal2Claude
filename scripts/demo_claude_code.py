#!/usr/bin/env python
"""Manual integration smoke test: prove ClaudeCodeProvider can start AND resume.

This is **not** a unit test. It runs two real turns against the local ``claude``
CLI (Claude Max subscription) through the existing :class:`ClaudeCodeProvider`:

1. **New session** — plant a random code word.
2. **Resume the same session** — ask "Do you remember my previous message?" and
   check that the resumed reply brings the code word back.

If the code word survives into the second reply, the provider resumed the
conversation successfully and the script prints ``PASS``; otherwise ``FAIL``.

It touches nothing else — no Signal, Router, ConversationService, SessionManager,
or SQLite. It makes real, subscription-billed calls, so you run it yourself. If
Claude Code is missing or not authenticated, it prints a friendly message.

Usage:
    python scripts/demo_claude_code.py
    python scripts/demo_claude_code.py --model opus
"""

from __future__ import annotations

import argparse
import asyncio
import uuid

from signal2claude.config import ClaudeCodeConfig
from signal2claude.providers.base import AIRequest
from signal2claude.providers.claude_code import ClaudeCodeError, ClaudeCodeProvider

_SEPARATOR = "-" * 50
_SYSTEM_PROMPT = "You are a helpful assistant. Keep replies short."
_RESUME_PROMPT = "Do you remember my previous message?"


def _print_not_installed(exc: ClaudeCodeError) -> None:
    print("[smoke test] Could not start the Claude Code CLI.")
    print(f"  {exc}")
    print("  -> Install Claude Code and make sure `claude` is on your PATH:")
    print("     https://docs.claude.com/en/docs/claude-code")


def _print_call_failed(stage: str, exc: ClaudeCodeError) -> None:
    print(f"[smoke test] The {stage} call did not succeed.")
    print(f"  {type(exc).__name__}: {exc}")
    print("  -> If you are not logged in yet, run `claude` once and complete the login.")
    print("  -> This uses your Claude Max subscription — no Anthropic API key is involved.")
    print("\nResult: FAIL")


async def _run(model: str | None) -> int:
    provider = ClaudeCodeProvider(ClaudeCodeConfig(model=model))

    # 0. Can we invoke the CLI at all?
    try:
        await provider.start()
    except ClaudeCodeError as exc:
        _print_not_installed(exc)
        return 1

    session_id = str(uuid.uuid4())
    code_word = uuid.uuid4().hex[:8]
    first_prompt = (
        f'Hello! Please remember this code word: "{code_word}". If I later ask '
        "whether you remember my previous message, include the code word in your reply."
    )

    stage = "new-session"
    try:
        first = await provider.generate(
            AIRequest(
                prompt=first_prompt,
                conversation_id="smoke-test",
                session_id=session_id,
                is_new=True,
                system_prompt=_SYSTEM_PROMPT,
            )
        )
        stage = "resume"
        second = await provider.generate(
            AIRequest(
                prompt=_RESUME_PROMPT,
                conversation_id="smoke-test",
                session_id=session_id,  # same session
                is_new=False,  # resume, not create
            )
        )
    except ClaudeCodeError as exc:
        _print_call_failed(stage, exc)
        return 1
    finally:
        await provider.stop()

    remembered = code_word.lower() in second.text.lower()

    print(_SEPARATOR)
    print("\n[Turn 1 - new session]\n")
    print("Prompt:")
    print(first_prompt)
    print("\nClaude reply:")
    print(first.text)
    print("\nClaude session:")
    print(session_id)
    print()
    print(_SEPARATOR)
    print("\n[Turn 2 - resume same session]\n")
    print("Prompt:")
    print(_RESUME_PROMPT)
    print("\nClaude reply:")
    print(second.text)
    print()
    print(_SEPARATOR)
    print("\nResume manually:\n")
    print(f"claude --resume {session_id}")
    print(f'\nMemory check: looking for code word "{code_word}" in the resumed reply')
    print(f"Result: {'PASS' if remembered else 'FAIL'}")
    print(_SEPARATOR)
    return 0 if remembered else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Smoke-test ClaudeCodeProvider: start a session, then resume it."
    )
    parser.add_argument("--model", help="Optional model alias, e.g. opus or sonnet.")
    args = parser.parse_args()
    return asyncio.run(_run(args.model))


if __name__ == "__main__":
    raise SystemExit(main())
