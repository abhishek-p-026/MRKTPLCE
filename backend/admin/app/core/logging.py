"""Centralized logging for the whole MRKTPLC project.

Single source of truth for log format, levels, and noise filtering. Every Python
component (admin backend, client backend, MCP python servers) calls
``setup_logging()`` so all logs share one format across the stack:

    LEVEL   | <logger>:<line> in <func> | <message>

No timestamps in the line itself — ``docker compose logs`` already prefixes
container timestamps. Logs go to stdout (docker-native central view). Failures
should use ``logger.exception`` so the traceback is included.
"""
from __future__ import annotations

import logging
import logging.config
import os
import sys

LOG_FORMAT = "%(levelname)-7s | %(name)s:%(lineno)d in %(funcName)s | %(message)s"

# Noisy third-party loggers are silenced to WARNING unless overridden.
NOISY_LOGGERS = ("mcp", "httpx", "httpcore", "anyio", "urllib3", "openai", "aiosqlite", "asyncio")

_configured = False


def _default_level() -> int:
    level = os.environ.get("LOG_LEVEL", "INFO").upper()
    return getattr(logging, level, logging.INFO)


def setup_logging(force: bool = False, stream=None) -> None:
    """Apply the centralized logging config once (idempotent).

    ``stream`` defaults to stdout. MCP stdio server processes MUST pass
    ``sys.stderr`` — their stdout carries the JSON-RPC protocol and would be
    corrupted by log output.
    """
    global _configured
    if _configured and not force:
        return
    _configured = True

    handlers = [
        {
            "class": "logging.StreamHandler",
            "stream": stream if stream is not None else sys.stdout,
            "formatter": "standard",
        }
    ]
    config = {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "standard": {
                "format": LOG_FORMAT,
            },
        },
        "handlers": {"console": handlers[0]},
        "root": {
            "level": _default_level(),
            "handlers": ["console"],
        },
    }
    logging.config.dictConfig(config)

    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)

    # Suppress Docker healthcheck pings from uvicorn access logs.
    # These fire every 10s and add zero diagnostic value.
    logging.getLogger("uvicorn.access").addFilter(_HealthcheckFilter())


class _HealthcheckFilter(logging.Filter):
    """Drop uvicorn access log entries for ``GET / HTTP/...`` healthcheck pings."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        # uvicorn format: '... - "GET / HTTP/1.1" 200'
        if '"GET / HTTP/' in msg:
            return False
        return True


def get_logger(name: str) -> logging.Logger:
    """Return a project-configured logger for ``name``."""
    return logging.getLogger(name)