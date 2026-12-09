"""Structured (JSON lines) logging to a file and the console."""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "msg": record.getMessage(),
        }
        data = getattr(record, "data", None)
        if isinstance(data, dict):
            entry.update(data)
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def setup_logging(log_path: str | Path) -> None:
    """Attach file + console handlers to the ``bridge`` logger (safe to call twice)."""
    logger = logging.getLogger("bridge")
    if logger.handlers:
        return
    logger.setLevel(logging.INFO)
    path = Path(log_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for handler in (logging.FileHandler(path, encoding="utf-8"), logging.StreamHandler(sys.stdout)):
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
    logger.propagate = False
