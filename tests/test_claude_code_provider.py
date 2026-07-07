"""Unit tests for ClaudeCodeProvider (subprocess fully mocked — no real CLI)."""

from __future__ import annotations

import json
import subprocess
from unittest.mock import patch

import pytest

from signal2claude.config import ClaudeCodeConfig
from signal2claude.providers.base import AIRequest
from signal2claude.providers.claude_code import (
    ClaudeCodeError,
    ClaudeCodeExitError,
    ClaudeCodeOutputError,
    ClaudeCodeProvider,
    ClaudeCodeTimeoutError,
)


def _completed(
    returncode: int = 0, stdout: str = "", stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=["claude"], returncode=returncode, stdout=stdout, stderr=stderr
    )


def _success(text: str = "Hi there") -> subprocess.CompletedProcess[str]:
    body = {"is_error": False, "result": text, "session_id": "server-side-id"}
    return _completed(stdout=json.dumps(body))


def _new_request(**overrides: object) -> AIRequest:
    fields: dict[str, object] = {
        "prompt": "Hello",
        "conversation_id": "demo",
        "session_id": "sess-uuid",
        "is_new": True,
        "system_prompt": "SYSTEM",
    }
    fields.update(overrides)
    return AIRequest(**fields)  # type: ignore[arg-type]


def _resume_request(**overrides: object) -> AIRequest:
    fields: dict[str, object] = {
        "prompt": "Hello again",
        "conversation_id": "demo",
        "session_id": "sess-uuid",
        "is_new": False,
    }
    fields.update(overrides)
    return AIRequest(**fields)  # type: ignore[arg-type]


def _provider(**config_overrides: object) -> ClaudeCodeProvider:
    return ClaudeCodeProvider(ClaudeCodeConfig(**config_overrides))  # type: ignore[arg-type]


# --- new session ---------------------------------------------------------------


async def test_new_session_builds_expected_argv() -> None:
    with patch("subprocess.run", return_value=_success()) as run:
        response = await _provider().generate(_new_request())

    argv = run.call_args.args[0]
    assert argv[0] == "claude"
    assert "--print" in argv
    assert argv[argv.index("--output-format") + 1] == "json"
    assert argv[argv.index("--permission-mode") + 1] == "bypassPermissions"
    assert argv[argv.index("--session-id") + 1] == "sess-uuid"
    assert argv[argv.index("--append-system-prompt") + 1] == "SYSTEM"
    assert "--resume" not in argv
    assert "--bare" not in argv  # never re-introduce the Anthropic API
    assert response.text == "Hi there"


async def test_prompt_is_passed_via_stdin_not_argv() -> None:
    with patch("subprocess.run", return_value=_success()) as run:
        await _provider().generate(_new_request(prompt="secret text"))

    assert run.call_args.kwargs["input"] == "secret text"
    assert "secret text" not in run.call_args.args[0]


# --- resume session ------------------------------------------------------------


async def test_resume_builds_expected_argv() -> None:
    with patch("subprocess.run", return_value=_success()) as run:
        await _provider().generate(_resume_request())

    argv = run.call_args.args[0]
    assert argv[argv.index("--resume") + 1] == "sess-uuid"
    assert "--session-id" not in argv
    assert "--append-system-prompt" not in argv


# --- config knobs --------------------------------------------------------------


async def test_model_flag_added_when_configured() -> None:
    with patch("subprocess.run", return_value=_success()) as run:
        await _provider(model="opus").generate(_new_request())

    argv = run.call_args.args[0]
    assert argv[argv.index("--model") + 1] == "opus"


async def test_extra_args_appended() -> None:
    with patch("subprocess.run", return_value=_success()) as run:
        await _provider(extra_args=["--foo", "bar"]).generate(_new_request())

    assert run.call_args.args[0][-2:] == ["--foo", "bar"]


async def test_timeout_seconds_passed_to_subprocess() -> None:
    with patch("subprocess.run", return_value=_success()) as run:
        await _provider(timeout_seconds=42).generate(_new_request())

    assert run.call_args.kwargs["timeout"] == 42


# --- error handling ------------------------------------------------------------


async def test_timeout_raises_typed_error() -> None:
    with (
        patch(
            "subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="claude", timeout=1),
        ),
        pytest.raises(ClaudeCodeTimeoutError),
    ):
        await _provider().generate(_new_request())


async def test_nonzero_exit_raises_with_code_and_stderr() -> None:
    with (
        patch("subprocess.run", return_value=_completed(returncode=2, stderr="boom")),
        pytest.raises(ClaudeCodeExitError) as excinfo,
    ):
        await _provider().generate(_new_request())

    assert excinfo.value.exit_code == 2
    assert "boom" in str(excinfo.value)


async def test_malformed_json_raises_output_error() -> None:
    with (
        patch("subprocess.run", return_value=_completed(stdout="not json at all")),
        pytest.raises(ClaudeCodeOutputError),
    ):
        await _provider().generate(_new_request())


async def test_missing_result_field_raises_output_error() -> None:
    with (
        patch("subprocess.run", return_value=_completed(stdout=json.dumps({"is_error": False}))),
        pytest.raises(ClaudeCodeOutputError),
    ):
        await _provider().generate(_new_request())


async def test_is_error_payload_raises_provider_error() -> None:
    body = json.dumps({"is_error": True, "subtype": "error_max_turns"})
    with (
        patch("subprocess.run", return_value=_completed(stdout=body)),
        pytest.raises(ClaudeCodeError),
    ):
        await _provider().generate(_new_request())


async def test_missing_session_id_raises_before_spawning() -> None:
    request = AIRequest(prompt="x", conversation_id="demo", is_new=True)
    with patch("subprocess.run") as run, pytest.raises(ClaudeCodeError):
        await _provider().generate(request)
    run.assert_not_called()


# --- startup -------------------------------------------------------------------


async def test_start_raises_when_binary_missing() -> None:
    with patch("shutil.which", return_value=None), pytest.raises(ClaudeCodeError):
        await _provider().start()


async def test_start_succeeds_when_binary_present() -> None:
    with patch("shutil.which", return_value="/usr/bin/claude"):
        await _provider().start()  # must not raise
