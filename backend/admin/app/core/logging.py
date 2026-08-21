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
import re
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

    _install_noisy_request_filters()


def _install_noisy_request_filters() -> None:
    """Silence high-frequency HTTP requests from uvicorn's access logger.

    Two noisy patterns would otherwise dominate the logs:
    - Docker healthcheck pings (GET /) fire every 10s.
    - Frontend chat-status polls (GET /api/v1/client/chat/{task_id}) fire every
      ~2s while a chat task runs.

    Filters are attached to BOTH the ``uvicorn.access`` logger and its handler(s)
    so they survive any later logging re-configuration (uvicorn applies its own
    log config before the app is imported, and a re-configured handler would
    otherwise lose the logger-level filter). Idempotent — repeated calls (e.g.
    ``force=True``) never stack duplicates.
    """
    targets = [logging.getLogger("uvicorn.access")]
    targets.extend(logging.getLogger("uvicorn.access").handlers)
    for logger in targets:
        _add_once(logger, _HealthcheckFilter)
        _add_once(logger, _ChatPollFilter)


def _add_once(target, filter_cls: type[logging.Filter]) -> None:
    """Add ``filter_cls()`` to ``target`` unless an instance is already present."""
    if not any(isinstance(f, filter_cls) for f in target.filters):
        target.addFilter(filter_cls())


class _HealthcheckFilter(logging.Filter):
    """Drop uvicorn access log entries for ``GET / HTTP/...`` healthcheck pings."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        # uvicorn format: '... - "GET / HTTP/1.1" 200'
        if '"GET / HTTP/' in msg:
            return False
        return True


class _ChatPollFilter(logging.Filter):
    """Drop uvicorn access log entries for chat task-status polls.

    The frontend polls ``GET /api/v1/client/chat/{task_id}`` every ~2s while a
    chat task runs; each poll is a 32-hex-char task id and adds zero signal."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        # uvicorn format: '... - "GET /api/v1/client/chat/<32 hex> HTTP/1.1" 200 OK'
        if re.search(r'"GET /api/v1/client/chat/[0-9a-f]{32} HTTP/', msg):
            return False
        return True
