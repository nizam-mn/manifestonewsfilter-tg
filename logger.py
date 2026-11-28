"""Logging configuration with security filters to prevent leaking bot tokens."""

import logging
import os
import re
import sys
from typing import Optional

# Telegram bot tokens typically match this pattern: 8-10 digits followed by colon and 35 chars
TOKEN_PATTERN = re.compile(r"\b(\d{8,12}:[A-Za-z0-9_-]{35})\b")


class TokenRedactionFilter(logging.Filter):
    """Logging filter that redacts Telegram bot API tokens from all log messages."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = TOKEN_PATTERN.sub("[REDACTED_TOKEN]", record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    k: (TOKEN_PATTERN.sub("[REDACTED_TOKEN]", v) if isinstance(v, str) else v)
                    for k, v in record.args.items()
                }
            elif isinstance(record.args, tuple):
                record.args = tuple(
                    TOKEN_PATTERN.sub("[REDACTED_TOKEN]", a) if isinstance(a, str) else a
                    for a in record.args
                )
        return True


def setup_logger(
    name: str = "newsbot",
    log_level: str = "INFO",
    log_file: Optional[str] = "data/newsbot.log",
) -> logging.Logger:
    """Configure and return a structured logger with console and optional file output."""
    logger = logging.getLogger(name)
    level = getattr(logging, log_level.upper(), logging.INFO)
    logger.setLevel(level)

    # Avoid duplicate handlers if setup is called multiple times
    if logger.handlers:
        return logger

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s:%(funcName)s:%(lineno)d - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    redaction_filter = TokenRedactionFilter()

    # Console handler (stdout)
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(level)
    console_handler.setFormatter(formatter)
    console_handler.addFilter(redaction_filter)
    logger.addHandler(console_handler)

    # File handler (if specified)
    if log_file:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(log_file)), exist_ok=True)
            file_handler = logging.FileHandler(log_file, encoding="utf-8")
            file_handler.setLevel(level)
            file_handler.setFormatter(formatter)
            file_handler.addFilter(redaction_filter)
            logger.addHandler(file_handler)
        except OSError as e:
            logger.warning("Failed to initialize file logger at %s: %s", log_file, e)

    # Also attach redaction filter to root logger and httpx/telegram loggers
    for ext_name in ("httpx", "telegram", "telegram.ext"):
        ext_logger = logging.getLogger(ext_name)
        ext_logger.addFilter(redaction_filter)
        ext_logger.setLevel(logging.WARNING)

    return logger

