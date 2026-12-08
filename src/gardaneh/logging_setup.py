"""Logging configuration with a redaction filter for credentials.

A raw token, an ``Authorization`` header or an ``api_key`` assignment never
reaches a log file: the filter rewrites them to ``****`` before the record is
formatted. Redaction is layered: the ``Bearer`` scheme, the project's own
``gardaneh_`` token prefix, and ``key: value`` / ``key=value`` pairs.
"""

from __future__ import annotations

import logging
import os
import re
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

from .paths import ensure_private_dir

LOGGER_NAME = "gardaneh"
LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s %(message)s"
DATE_FORMAT = "%Y-%m-%dT%H:%M:%S%z"
MAX_LOG_BYTES = 1_000_000
LOG_BACKUP_COUNT = 3
LOG_FILE_MODE = 0o600

_BEARER_RE = re.compile(r"(?i)\bbearer\s+([A-Za-z0-9._~+/=-]{6,})")
_TOKEN_RE = re.compile(r"gardaneh_[A-Za-z0-9._-]{6,}")
_SECRET_RE = re.compile(
    r"(?i)(\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|token|secret|password|passwd)\b)"
    r'(\s*"?\s*(?::|=)\s*)'
    r'("?)'
    r"([^\s\"',}]+)"
)


class RedactingFilter(logging.Filter):
    """Collapse credential-shaped substrings inside log messages."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - defensive
            return True
        redacted = _BEARER_RE.sub(
            lambda match: match.group(0)[: match.start(1) - match.start(0)] + "****", message
        )
        redacted = _TOKEN_RE.sub("gardaneh_****", redacted)
        redacted = _SECRET_RE.sub(
            lambda match: match.group(1) + match.group(2) + match.group(3) + "****", redacted
        )
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True


def configure_logging(
    level: str = "INFO",
    log_file: Optional[Path] = None,
    *,
    stderr: bool = True,
) -> logging.Logger:
    """Return the gateway logger wired to stderr and an optional file."""
    logger = logging.getLogger(LOGGER_NAME)
    close_logging(logger)
    logger.setLevel(getattr(logging, str(level).upper(), logging.INFO))
    logger.propagate = False
    logger.addFilter(RedactingFilter())

    formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)
    if stderr:
        stream_handler = logging.StreamHandler(sys.stderr)
        stream_handler.setFormatter(formatter)
        logger.addHandler(stream_handler)
    if log_file is not None:
        path = Path(log_file)
        ensure_private_dir(path.parent)
        try:
            os.close(os.open(str(path), os.O_CREAT | os.O_APPEND | os.O_WRONLY, LOG_FILE_MODE))
            path.chmod(LOG_FILE_MODE)
        except OSError:
            logger.warning("cannot prepare log file %s; continuing with stderr only", path.name)
        else:
            try:
                file_handler = RotatingFileHandler(
                    str(path),
                    maxBytes=MAX_LOG_BYTES,
                    backupCount=LOG_BACKUP_COUNT,
                    encoding="utf-8",
                )
                file_handler.setFormatter(formatter)
                logger.addHandler(file_handler)
            except OSError:
                logger.warning("cannot open log file %s; continuing with stderr only", path.name)
    return logger


def close_logging(logger: Optional[logging.Logger] = None) -> None:
    """Release every handler so an open log file is not left behind."""
    target = logger if logger is not None else logging.getLogger(LOGGER_NAME)
    for handler in list(target.handlers):
        try:
            handler.close()
        except Exception:  # pragma: no cover - shutdown is best effort
            pass
    target.handlers.clear()
