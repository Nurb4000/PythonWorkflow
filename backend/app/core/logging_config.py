"""Shared logging setup for the API, worker and scheduler processes."""
import logging
import sys


def configure_logging() -> None:
    """Configure the root logger (stdout) from LOG_LEVEL and LOG_FORMAT.

    Called by ``app.main`` and by the dedicated process roles in
    ``app.process_roles`` so every process logs in the same format.
    """
    from app.core.config import settings

    level = getattr(logging, settings.log_level, logging.INFO)
    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    # Remove existing stream handlers to avoid duplicates on reload, but keep the
    # admin log viewer's in-memory capture handler attached (it is registered when
    # app.api.admin is imported).
    for handler in root_logger.handlers[:]:
        if handler.__class__.__name__ == "LogCaptureHandler":
            continue
        root_logger.removeHandler(handler)

    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(level)

    if settings.log_format == "json":
        from pythonjsonlogger import jsonlogger
        formatter = jsonlogger.JsonFormatter(
            "%(asctime)s %(levelname)s %(name)s %(message)s %(filename)s %(lineno)d",
            datefmt="%Y-%m-%dT%H:%M:%S%z",
        )
    else:
        formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )

    handler.setFormatter(formatter)
    root_logger.addHandler(handler)
