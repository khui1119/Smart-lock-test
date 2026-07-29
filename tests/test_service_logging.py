from __future__ import annotations

from pathlib import Path

from automation.service_logging import (
    LOG_ROOT,
    SERVICE_LOG_DIR,
    SERVICE_LOG_PATH,
    configure_service_logging,
)


ROOT = Path(__file__).resolve().parents[1]


def test_project_logs_have_one_structured_root():
    assert LOG_ROOT == ROOT / "logs"
    assert SERVICE_LOG_DIR == LOG_ROOT / "service"
    assert SERVICE_LOG_PATH == SERVICE_LOG_DIR / "service.log"
    assert not list(ROOT.glob("*.log"))


def test_service_logger_writes_utf8_rotating_log(tmp_path):
    log_path = tmp_path / "service" / "service.log"
    logger = configure_service_logging(log_path, console=False)

    logger.info("服务日志测试")
    for handler in logger.handlers:
        handler.flush()

    assert "服务日志测试" in log_path.read_text(encoding="utf-8")
