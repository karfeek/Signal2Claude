#!/usr/bin/env python
"""Signal2Claude Doctor — pre-flight diagnostics.

Prints a facts block and a full, verbose checklist so a machine's readiness can be
diagnosed at a glance — including on a remote server where seeing every value
matters more than a terse verdict. Every check is shown with ✓ (pass) or ✗ (fail),
and the run ends in an overall PASS/FAIL.

It is read-only apart from a throwaway write probe in ``logs/`` and a temporary
database, and it never calls Claude in a way that bills your subscription (only
``claude --version``).

Deliberately uses the **standard library only** and imports nothing from the
``signal2claude`` package, so it still runs when the project is half-installed or
broken — exactly when you need a diagnosis.

Usage:
    python scripts/doctor.py        # exit code 0 = PASS, 1 = FAIL
"""

from __future__ import annotations

import functools
import json
import platform
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
_MIN_PYTHON = (3, 12)
_OK = "✓"
_BAD = "✗"
_RULE = "-" * 32


# --- shared helpers ------------------------------------------------------------


@functools.lru_cache(maxsize=1)
def _claude_version() -> str | None:
    """Return the Claude CLI version string, or None if unavailable. Cached."""
    if shutil.which("claude") is None:
        return None
    try:
        result = subprocess.run(
            ["claude", "--version"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (subprocess.SubprocessError, OSError):
        return None
    if result.returncode != 0:
        return None
    stdout = result.stdout.strip()
    return stdout.split()[0] if stdout else None


def _sqlite_version() -> str | None:
    try:
        import sqlite3
    except ImportError:  # pragma: no cover - sqlite3 ships with CPython
        return None
    return sqlite3.sqlite_version


def _os_name() -> str:
    try:
        info = platform.freedesktop_os_release()
        combined = f"{info.get('NAME', '')} {info.get('VERSION_ID', '')}".strip()
        if combined:
            return combined
    except (OSError, AttributeError):
        pass
    return platform.platform()


def _project_version() -> str:
    try:
        import tomllib

        with (PROJECT_ROOT / "pyproject.toml").open("rb") as handle:
            data = tomllib.load(handle)
        return data.get("project", {}).get("version", "unknown")
    except (OSError, ImportError, tomllib.TOMLDecodeError):
        return "unknown"


def _facts() -> list[tuple[str, str]]:
    return [
        ("Project root", str(PROJECT_ROOT)),
        ("OS", _os_name()),
        ("Python version", platform.python_version()),
        ("Claude version", _claude_version() or "not found"),
    ]


# --- readiness checks (each returns (ok, detail)) ------------------------------


def check_python() -> tuple[bool, str]:
    v = sys.version_info
    ok = (v.major, v.minor) >= _MIN_PYTHON
    need = f"{_MIN_PYTHON[0]}.{_MIN_PYTHON[1]}"
    label = f"Python {platform.python_version()}"
    return ok, label + ("" if ok else f" (need >= {need})")


def check_claude_cli() -> tuple[bool, str]:
    if shutil.which("claude") is None:
        return False, "Claude CLI not found on PATH"
    version = _claude_version()
    if version is None:
        return False, "Claude CLI found but `claude --version` failed"
    return True, f"Claude CLI {version}"


def check_claude_auth() -> tuple[bool, str]:
    credentials = Path.home() / ".claude" / ".credentials.json"
    if credentials.is_file():
        return True, "Claude authentication (credentials found)"
    try:
        data = json.loads((Path.home() / ".claude.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    if data.get("oauthAccount"):
        return True, "Claude authentication (oauth account found)"
    return False, "Claude authentication: no credentials. Run `claude` and log in"


def check_sqlite() -> tuple[bool, str]:
    version = _sqlite_version()
    if version is None:
        return False, "SQLite not available"
    return True, f"SQLite {version}"


def check_project_version() -> tuple[bool, str]:
    version = _project_version()
    if version == "unknown":
        return False, "Project version unknown (could not read pyproject.toml)"
    return True, f"Project version {version}"


def check_working_directory() -> tuple[bool, str]:
    cwd = Path.cwd()
    if cwd.is_dir():
        return True, f"Working directory {cwd}"
    return False, f"Working directory not accessible: {cwd}"


def check_config() -> tuple[bool, str]:
    if (PROJECT_ROOT / "config.yaml").is_file():
        return True, "Config file present (config.yaml)"
    return False, "Config file missing: config.yaml not found at project root"


def check_database() -> tuple[bool, str]:
    try:
        import sqlite3
    except ImportError as exc:  # pragma: no cover
        return False, f"Database: sqlite3 not available: {exc}"
    try:
        with tempfile.TemporaryDirectory() as tmp:
            conn = sqlite3.connect(Path(tmp) / "doctor.db")
            try:
                conn.execute("CREATE TABLE probe (id INTEGER PRIMARY KEY, v TEXT)")
                conn.execute("INSERT INTO probe (v) VALUES (?)", ("ok",))
                conn.commit()
                row = conn.execute("SELECT v FROM probe").fetchone()
            finally:
                conn.close()
    except (sqlite3.Error, OSError) as exc:
        return False, f"Database: could not create: {exc}"
    if row is None or row[0] != "ok":
        return False, "Database: round-trip failed"
    return True, "Database create/read OK"


def check_logs_writable() -> tuple[bool, str]:
    logs = PROJECT_ROOT / "logs"
    try:
        logs.mkdir(parents=True, exist_ok=True)
        probe = logs / ".doctor_write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        return False, f"Logs not writable: {exc}"
    return True, "Logs writable (logs/)"


_CHECKS: list[tuple[str, Callable[[], tuple[bool, str]]]] = [
    ("Python", check_python),
    ("Claude CLI", check_claude_cli),
    ("Claude auth", check_claude_auth),
    ("SQLite", check_sqlite),
    ("Project version", check_project_version),
    ("Working directory", check_working_directory),
    ("Config", check_config),
    ("Database", check_database),
    ("Logs", check_logs_writable),
]


def main() -> int:
    print(_RULE)
    print("\nSignal2Claude Doctor\n")
    for label, value in _facts():
        print(f"{label}:")
        print(value)
        print()

    print(_RULE)
    print()
    any_fail = False
    for name, check in _CHECKS:
        try:
            ok, detail = check()
        except Exception as exc:  # a single check must never crash the doctor
            ok, detail = False, f"{name} check errored: {exc}"
        any_fail = any_fail or not ok
        print(f"{_OK if ok else _BAD} {detail}")

    print()
    print(_RULE)
    print()
    if any_fail:
        print(f"{_BAD} Overall FAIL")
    else:
        print(f"{_OK} Overall PASS")
    print()
    print(_RULE)
    return 1 if any_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
