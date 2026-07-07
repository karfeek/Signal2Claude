"""Central logging configuration.

Configures the root logger with a console handler and a rotating file handler
that writes to the configured log directory.
"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

_LOG_FORMAT = "%(asctime)s %(levelname)-8s %(name)s: %(message)s"
_MAX_BYTES = 5 * 1024 * 1024  # 5 MiB per file
_BACKUP_COUNT = 5


def setup_logging(level: str = "INFO", log_dir: str | Path = "logs") -> None:
    """Configure application-wide logging.

    Args:
        level: Log level name (e.g. "INFO", "DEBUG").
        log_dir: Directory where the rotating log file is written. Created if
            it does not exist.
    """
    directory = Path(log_dir)
    directory.mkdir(parents=True, exist_ok=True)

    formatter = logging.Formatter(_LOG_FORMAT)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)

    file_handler = RotatingFileHandler(
        directory / "signal2claude.log",
        maxBytes=_MAX_BYTES,
        backupCount=_BACKUP_COUNT,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)

    root = logging.getLogger()
    root.setLevel(level.upper())
    # Avoid duplicate handlers if called more than once.
    root.handlers.clear()
    root.addHandler(console_handler)
    root.addHandler(file_handler)
