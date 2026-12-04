"""Shared file logging for CLI and web API calls."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

import config

_CONFIGURED = False


def get_logger(name: str = "pps") -> logging.Logger:
    """Return a logger that writes to log.txt.

    Configure the parent ``pps`` logger once. Callers should use names like
    ``pps.web`` or ``pps.jenkins`` so records propagate into that file.
    """
    global _CONFIGURED
    root = logging.getLogger("pps")
    if not _CONFIGURED:
        root.setLevel(logging.DEBUG)
        root.propagate = False
        handler = RotatingFileHandler(
            config.LOG_FILE,
            maxBytes=2_000_000,
            backupCount=3,
            encoding="utf-8",
        )
        handler.setLevel(logging.DEBUG)
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s | %(levelname)s | %(name)s | %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
        )
        root.addHandler(handler)
        _CONFIGURED = True
        root.debug("Logging started. Writing to %s", config.LOG_FILE)

    if name == "pps":
        return root
    logger = logging.getLogger(name)
    logger.setLevel(logging.DEBUG)
    return logger
