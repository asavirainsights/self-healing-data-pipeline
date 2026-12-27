"""Structured (JSON Lines) logging."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from .models import utc_now


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {"time": utc_now(), "level": record.levelname, "event": record.getMessage()}
        entry.update(getattr(record, "fields", {}))
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def get_logger(workspace: Path) -> logging.Logger:
    """Return a logger writing to <workspace>/pipeline.log."""
    logger = logging.getLogger(f"selfheal.{workspace.resolve()}")
    if not logger.handlers:
        workspace.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(workspace / "pipeline.log", encoding="utf-8", delay=True)
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


def close_logger(logger: logging.Logger) -> None:
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)


def log(logger: logging.Logger, event: str, level: int = logging.INFO, **fields: object) -> None:
    logger.log(level, event, extra={"fields": fields})
