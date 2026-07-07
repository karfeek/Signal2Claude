"""Command-line entrypoint for Signal2Claude."""

from __future__ import annotations

import argparse
import asyncio
import sys

from signal2claude import __version__
from signal2claude.app import build_application
from signal2claude.config import load_config
from signal2claude.logging_setup import setup_logging


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="signal2claude", description="Relay Signal messages to Claude."
    )
    parser.add_argument(
        "-c",
        "--config",
        default="config.yaml",
        help="Path to the configuration file (default: config.yaml).",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Program entrypoint. Returns a process exit code."""
    args = parse_args(argv)
    config = load_config(args.config)
    setup_logging(config.app.log_level, config.app.log_dir)

    app = build_application(config)
    try:
        asyncio.run(app.run())
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
