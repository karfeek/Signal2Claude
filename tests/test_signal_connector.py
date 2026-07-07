"""Tests for the Signal connector — envelope parsing and signal-cli send."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from signal2claude.config import SignalConfig
from signal2claude.connectors.signal import (
    SignalCliError,
    SignalConnector,
    envelope_to_message,
    parse_json_line,
)
from signal2claude.models import Reply


def _envelope(
    text: str | None = "hello",
    sender: str = "+15551230000",
    ts: int = 1_700_000_000_000,
    *,
    group: bool = False,
    with_data: bool = True,
) -> dict[str, object]:
    data: dict[str, object] = {"timestamp": ts}
    if text is not None:
        data["message"] = text
    if group:
        data["groupInfo"] = {"groupId": "abc"}
    envelope: dict[str, object] = {
        "source": sender,
        "sourceNumber": sender,
        "timestamp": ts,
    }
    if with_data:
        envelope["dataMessage"] = data
    return {"envelope": envelope, "account": "+15550000000"}


# --- happy path ----------------------------------------------------------------


def test_parses_one_to_one_text_message() -> None:
    message = envelope_to_message(_envelope(text="hi there", sender="+15551230000"))

    assert message is not None
    assert message.sender == "+15551230000"
    assert message.text == "hi there"
    assert message.conversation_id == "+15551230000"  # 1:1
    assert message.timestamp == datetime.fromtimestamp(1_700_000_000, tz=UTC)


def test_sender_falls_back_to_source_when_source_number_missing() -> None:
    env = _envelope(sender="+15551230000")
    del env["envelope"]["sourceNumber"]  # type: ignore[index]

    message = envelope_to_message(env)
    assert message is not None
    assert message.sender == "+15551230000"


def test_parse_json_line_roundtrip() -> None:
    line = json.dumps(_envelope(text="from a line"))
    message = parse_json_line(line)
    assert message is not None
    assert message.text == "from a line"


# --- ignored envelopes (return None) -------------------------------------------


def test_group_message_is_ignored() -> None:
    assert envelope_to_message(_envelope(group=True)) is None


def test_non_data_message_is_ignored() -> None:
    # e.g. a receipt or typing indicator: no dataMessage.
    assert envelope_to_message(_envelope(with_data=False)) is None


def test_attachment_only_message_is_ignored() -> None:
    # dataMessage present but no text body.
    assert envelope_to_message(_envelope(text=None)) is None


def test_empty_or_whitespace_text_is_ignored() -> None:
    assert envelope_to_message(_envelope(text="")) is None
    assert envelope_to_message(_envelope(text="   \n")) is None


def test_missing_envelope_is_ignored() -> None:
    assert envelope_to_message({"account": "+15550000000"}) is None


def test_missing_sender_is_ignored() -> None:
    env = _envelope()
    del env["envelope"]["sourceNumber"]  # type: ignore[index]
    del env["envelope"]["source"]  # type: ignore[index]
    assert envelope_to_message(env) is None


# --- parse_json_line robustness ------------------------------------------------


def test_blank_line_returns_none() -> None:
    assert parse_json_line("") is None
    assert parse_json_line("   ") is None


def test_malformed_json_returns_none() -> None:
    assert parse_json_line("not json at all") is None


def test_non_object_json_returns_none() -> None:
    assert parse_json_line("[1, 2, 3]") is None


def test_missing_timestamp_falls_back_to_a_datetime() -> None:
    env = _envelope()
    del env["envelope"]["timestamp"]  # type: ignore[index]
    env["envelope"]["dataMessage"].pop("timestamp")  # type: ignore[union-attr]

    message = envelope_to_message(env)
    assert message is not None
    assert message.timestamp.tzinfo is not None  # tz-aware fallback


# --- send via signal-cli -------------------------------------------------------


def _connector(account: str = "+15550000000", poll_interval: float = 2.0) -> SignalConnector:
    return SignalConnector(
        SignalConfig(account=account, signal_cli="signal-cli", poll_interval_seconds=poll_interval)
    )


def _completed(
    returncode: int = 0, stdout: str = "", stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=["signal-cli"], returncode=returncode, stdout=stdout, stderr=stderr
    )


async def test_send_invokes_signal_cli_with_expected_argv() -> None:
    reply = Reply(recipient="+15559990000", text="hi there", conversation_id="+1")
    with patch("subprocess.run", return_value=_completed()) as run:
        await _connector(account="+15550000000").send(reply)

    argv = run.call_args.args[0]
    assert argv == [
        "signal-cli",
        "-a",
        "+15550000000",
        "send",
        "-m",
        "hi there",
        "+15559990000",
    ]


async def test_send_raises_on_nonzero_exit() -> None:
    with (
        patch("subprocess.run", return_value=_completed(returncode=1, stderr="boom")),
        pytest.raises(SignalCliError, match="boom"),
    ):
        await _connector().send(Reply(recipient="+1", text="x", conversation_id="+1"))


async def test_send_raises_on_timeout() -> None:
    with (
        patch(
            "subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="signal-cli", timeout=30),
        ),
        pytest.raises(SignalCliError, match="timed out"),
    ):
        await _connector().send(Reply(recipient="+1", text="x", conversation_id="+1"))


# --- start (lifecycle checks) --------------------------------------------------


async def test_start_raises_when_binary_missing() -> None:
    with (
        patch("shutil.which", return_value=None),
        pytest.raises(SignalCliError, match="not found"),
    ):
        await _connector().start()


async def test_start_raises_when_no_account() -> None:
    with (
        patch("shutil.which", return_value="/usr/bin/signal-cli"),
        pytest.raises(SignalCliError, match="account"),
    ):
        await _connector(account="").start()


async def test_start_succeeds_when_binary_and_account_present() -> None:
    with patch("shutil.which", return_value="/usr/bin/signal-cli"):
        await _connector().start()  # must not raise


# --- receive via signal-cli polling --------------------------------------------


async def _collect(connector: SignalConnector, limit: int) -> list[str]:
    texts: list[str] = []
    async for message in connector.receive():
        texts.append(message.text)
        if len(texts) >= limit:
            break
    return texts


async def test_receive_yields_parsed_messages() -> None:
    stdout = "\n".join(json.dumps(_envelope(text=t, sender="+1")) for t in ("one", "two"))
    with patch("subprocess.run", return_value=_completed(stdout=stdout)):
        texts = await _collect(_connector(), limit=2)

    assert texts == ["one", "two"]


async def test_receive_skips_non_message_lines() -> None:
    stdout = "\n".join(
        [
            json.dumps(_envelope(with_data=False)),  # receipt -> ignored
            "not json at all",  # garbage -> ignored
            json.dumps(_envelope(text="real", sender="+1")),
        ]
    )
    with patch("subprocess.run", return_value=_completed(stdout=stdout)):
        texts = await _collect(_connector(), limit=1)

    assert texts == ["real"]


async def test_receive_survives_nonzero_exit_and_keeps_polling() -> None:
    good = _completed(stdout=json.dumps(_envelope(text="after failure", sender="+1")))
    with patch("subprocess.run", side_effect=[_completed(returncode=1), good]):
        texts = await _collect(_connector(poll_interval=0), limit=1)

    assert texts == ["after failure"]


async def test_receive_survives_timeout_and_keeps_polling() -> None:
    good = _completed(stdout=json.dumps(_envelope(text="after timeout", sender="+1")))
    timeout = subprocess.TimeoutExpired(cmd="signal-cli", timeout=60)
    with patch("subprocess.run", side_effect=[timeout, good]):
        texts = await _collect(_connector(poll_interval=0), limit=1)

    assert texts == ["after timeout"]


async def test_stop_ends_the_receive_loop() -> None:
    connector = _connector(poll_interval=0)

    def _run_then_stop(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        connector._stopped = True  # simulate stop() during the poll
        return _completed(stdout="")

    with patch("subprocess.run", side_effect=_run_then_stop):
        texts = [message.text async for message in connector.receive()]

    assert texts == []


async def test_stop_sets_the_flag() -> None:
    connector = _connector()
    await connector.stop()
    assert connector._stopped is True
