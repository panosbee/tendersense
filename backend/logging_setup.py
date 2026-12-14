"""Loguru-based structured logging."""
from __future__ import annotations

import logging
import re
import sys

from loguru import logger

from backend.config import get_settings

# 🔒 Secret redaction — ΠΟΤΕ tokens/κλειδιά στα logs (π.χ. EODHD api_token=…)
_SECRET_RX = re.compile(
    r"(api[_-]?token|api[_-]?key|apikey|access[_-]?token|secret|password)"
    r"([=:]\s*)([^\s&\"'#,;]+)", re.IGNORECASE)


def redact_secrets(text: str) -> str:
    try:
        return _SECRET_RX.sub(r"\1\2***", str(text))
    except Exception:  # noqa: BLE001
        return str(text)


def _patch_record(record) -> None:  # noqa: ANN001
    try:
        record["message"] = redact_secrets(record["message"])
    except Exception:  # noqa: BLE001
        pass


class _InterceptHandler(logging.Handler):
    """Redirect stdlib logging into loguru."""

    def emit(self, record: logging.LogRecord) -> None:  # noqa: D401
        try:
            level = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno
        frame, depth = logging.currentframe(), 2
        while frame and frame.f_code.co_filename == logging.__file__:
            frame = frame.f_back
            depth += 1
        logger.opt(depth=depth, exception=record.exc_info).log(
            level, redact_secrets(record.getMessage())
        )


def setup_logging() -> None:
    settings = get_settings()
    logger.remove()
    logger.add(
        sys.stderr,
        level=settings.log_level,
        format=(
            "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
            "<level>{level: <8}</level> | "
            "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> | "
            "<level>{message}</level>"
        ),
        backtrace=True,
        diagnose=settings.app_env == "development",
    )
    logger.add(
        settings.storage_dir / "app.log",
        level=settings.log_level,
        rotation="20 MB",
        retention="14 days",
        compression="zip",
        enqueue=True,
    )

    # 🔒 Global secret redaction σε ΚΑΘΕ loguru message
    logger.configure(patcher=_patch_record)

    # Route stdlib loggers (uvicorn, fastapi) through loguru
    logging.basicConfig(handlers=[_InterceptHandler()], level=0, force=True)
    for name in ("uvicorn", "uvicorn.access", "uvicorn.error", "fastapi", "httpx", "httpcore"):
        lg = logging.getLogger(name)
        lg.handlers = [_InterceptHandler()]
        lg.propagate = False
