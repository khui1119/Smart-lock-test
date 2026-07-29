from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
LOG_ROOT = PROJECT_ROOT / "logs"
SERVICE_LOG_DIR = LOG_ROOT / "service"
SERVICE_LOG_PATH = SERVICE_LOG_DIR / "service.log"
SERVICE_LOGGER = logging.getLogger("protocol_automation.service")
_MANAGED_HANDLER_FLAG = "_protocol_automation_handler"


def configure_service_logging(
    log_path: Path = SERVICE_LOG_PATH,
    *,
    console: bool = True,
) -> logging.Logger:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    for handler in list(SERVICE_LOGGER.handlers):
        if getattr(handler, _MANAGED_HANDLER_FLAG, False):
            SERVICE_LOGGER.removeHandler(handler)
            handler.close()

    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(threadName)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler = RotatingFileHandler(
        log_path,
        maxBytes=10 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    setattr(file_handler, _MANAGED_HANDLER_FLAG, True)
    file_handler.setFormatter(formatter)
    SERVICE_LOGGER.addHandler(file_handler)

    if console:
        console_handler = logging.StreamHandler(sys.stdout)
        setattr(console_handler, _MANAGED_HANDLER_FLAG, True)
        console_handler.setFormatter(formatter)
        SERVICE_LOGGER.addHandler(console_handler)

    SERVICE_LOGGER.setLevel(logging.INFO)
    SERVICE_LOGGER.propagate = False
    return SERVICE_LOGGER

