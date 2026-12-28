"""N11: configurable LOG_LEVEL/LOG_FORMAT and durable stdout logging.

The console handler writes to stdout at the configured level and preserves the
admin log viewer's in-memory capture handler when logging is reconfigured.
"""
import logging
import sys

import pytest

import app.main as main
from app.api.admin import LogCaptureHandler, _log_buffer, _log_lock
from app.core.config import Settings


def _stdout_handlers(root: logging.Logger):
    # Other libraries/test runners may add their own handlers to the root logger;
    # only count the console handler configured by _configure_logging (stdout).
    return [
        h for h in root.handlers
        if isinstance(h, logging.StreamHandler)
        and not isinstance(h, LogCaptureHandler)
        and getattr(h, "stream", None) is sys.stdout
    ]


@pytest.fixture
def restore_logging():
    root = logging.getLogger()
    old_level = root.level
    old_handlers = root.handlers[:]
    try:
        yield root
    finally:
        root.setLevel(old_level)
        root.handlers[:] = old_handlers


def test_log_level_validator_normalizes_and_rejects_invalid():
    assert Settings(log_level="debug").log_level == "DEBUG"
    assert Settings(log_level="warning").log_level == "WARNING"
    with pytest.raises(ValueError, match="LOG_LEVEL"):
        Settings(log_level="NOISY")


def test_log_format_validator_rejects_invalid():
    assert Settings(log_format="JSON").log_format == "json"
    with pytest.raises(ValueError, match="LOG_FORMAT"):
        Settings(log_format="xml")


def test_configure_logging_applies_level_to_root_and_stdout(monkeypatch, restore_logging):
    root = restore_logging
    monkeypatch.setattr(main.settings, "log_level", "DEBUG")
    monkeypatch.setattr(main.settings, "log_format", "text")
    main._configure_logging()

    assert root.level == logging.DEBUG
    handlers = _stdout_handlers(root)
    assert len(handlers) == 1
    assert handlers[0].level == logging.DEBUG
    # Console output goes to stdout so Docker log collection keeps it.
    assert handlers[0].stream is sys.stdout
    # The admin log viewer's capture handler survives reconfiguration.
    assert any(isinstance(h, LogCaptureHandler) for h in root.handlers)


def test_configure_logging_json_format(monkeypatch, restore_logging):
    root = restore_logging
    monkeypatch.setattr(main.settings, "log_level", "WARNING")
    monkeypatch.setattr(main.settings, "log_format", "json")
    main._configure_logging()

    handlers = _stdout_handlers(root)
    assert len(handlers) == 1
    assert "Json" in type(handlers[0].formatter).__name__


def test_capture_handler_still_records_logs_after_configure(monkeypatch, restore_logging):
    monkeypatch.setattr(main.settings, "log_level", "INFO")
    monkeypatch.setattr(main.settings, "log_format", "text")
    main._configure_logging()

    logger = logging.getLogger("tests.n11")
    marker = "n11-capture-marker"
    logger.info(marker)
    try:
        with _log_lock:
            assert any(marker in line for line in _log_buffer)
    finally:
        with _log_lock:
            _log_buffer[:] = [line for line in _log_buffer if marker not in line]
