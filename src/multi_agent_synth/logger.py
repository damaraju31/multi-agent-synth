"""Logging configuration for multi-agent-synth."""

import logging
import sys


def get_logger(name: str) -> logging.Logger:
    """Return a logger with a sensible default handler if none is configured."""
    logger = logging.getLogger(name)
    if not logging.root.handlers and not logger.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
        logging.root.addHandler(handler)
        logging.root.setLevel(logging.INFO)
    return logger
