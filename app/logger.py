"""Structured logging configuration for MiniBia bot."""
from __future__ import annotations

import json
import logging
import logging.handlers
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

from app.config import BotConfig, get_config


class JSONFormatter(logging.Formatter):
    """Custom formatter rendering log records as structured JSON."""

    def format(self, record: logging.LogRecord) -> str:
        log_payload: Dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "module": record.module,
            "line": record.lineno,
        }

        # Include custom extra metadata if supplied
        if hasattr(record, "extra_data") and isinstance(record.extra_data, dict):
            log_payload["data"] = record.extra_data

        if record.exc_info:
            log_payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(log_payload, ensure_ascii=False)


class StandardFormatter(logging.Formatter):
    """Clean color-less text formatter for human-readable console inspection."""

    def format(self, record: logging.LogRecord) -> str:
        dt = datetime.fromtimestamp(record.created, tz=timezone.utc).strftime("%H:%M:%S.%f")[:-3]
        base = f"[{dt}] [{record.levelname:<7}] [{record.name}] {record.getMessage()}"
        if hasattr(record, "extra_data") and isinstance(record.extra_data, dict):
            base += f" | data={record.extra_data}"
        if record.exc_info:
            base += f"\n{self.formatException(record.exc_info)}"
        return base


def setup_logging(config: BotConfig | None = None) -> None:
    """Initialize root and application loggers with handlers and formatters."""
    if config is None:
        config = get_config()

    root_logger = logging.getLogger()
    level = getattr(logging, config.log_level.upper(), logging.INFO)
    root_logger.setLevel(level)

    # Remove existing handlers to avoid duplicates
    for handler in list(root_logger.handlers):
        root_logger.removeHandler(handler)

    # Console Handler
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(level)

    if config.log_format.upper() == "JSON":
        formatter = JSONFormatter()
    else:
        formatter = StandardFormatter()

    console_handler.setFormatter(formatter)
    root_logger.addHandler(console_handler)

    # File Handler: rotating and human-readable. The dashboard app
    # runs for hours with no Terminal attached, so the log file is
    # the record Jose can open/paste; JSON lines were unreadable
    # for that and an unbounded file grows forever.
    if config.log_to_file:
        log_path = Path(config.log_file_path)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            str(log_path),
            maxBytes=max(10_000, int(getattr(config, "log_max_bytes", 5_000_000))),
            backupCount=max(0, int(getattr(config, "log_backup_count", 5))),
            encoding="utf-8",
        )
        file_handler.setLevel(level)
        file_handler.setFormatter(StandardFormatter())
        root_logger.addHandler(file_handler)


def get_logger(name: str) -> logging.Logger:
    """Retrieve a named logger instance."""
    return logging.getLogger(name)
