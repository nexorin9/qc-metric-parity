"""结构化日志：时间 / 级别 / 事件码 / 指标编号 / 期间。

硬约束：

* **脱敏**：DSN 与令牌只以脱敏形式出现（见 ``config.mask_*``）；
  日志里出现明文凭据视为缺陷，测试会扫。
* **结构化**：每条日志是一个 JSON 对象，事件码稳定（便于聚合与排障）。
* **不打印半截数据**：失败路径记事件码 + 原因，不记半截取数结果。

日志采用 **per-session 时间戳文件**（每次启动独立文件，不共用累计日志），
同时输出到 stderr 便于桌面端实时查看。
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from .config import mask_dsn, mask_secret, mask_url

_SENSITIVE_KEYS = frozenset(
    {
        "dsn",
        "pg_dsn",
        "oracle_dsn",
        "token",
        "itsm_token",
        "api_key",
        "model_api_key",
        "password",
        "secret",
        "authorization",
        "base_url",
        "itsm_base_url",
        "model_base_url",
    }
)


def scrub(payload: Mapping[str, Any]) -> dict[str, Any]:
    """递归脱敏一个字典：敏感键按值形态选脱敏函数。"""
    cleaned: dict[str, Any] = {}
    for key, value in payload.items():
        if key.lower() in _SENSITIVE_KEYS:
            cleaned[key] = _mask_by_value(str(value))
        elif isinstance(value, dict):
            cleaned[key] = scrub(value)
        elif isinstance(value, (list, tuple)):
            cleaned[key] = [scrub(v) if isinstance(v, dict) else v for v in value]
        else:
            cleaned[key] = value
    return cleaned


def _mask_by_value(text: str) -> str:
    if "://" in text:
        if "postgres" in text.lower():
            return mask_dsn(text)
        return mask_url(text)
    return mask_secret(text)


class JsonFormatter(logging.Formatter):
    """把日志记录渲染成单行 JSON。"""

    def format(self, record: logging.LogRecord) -> str:
        base: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created).isoformat(timespec="seconds"),
            "level": record.levelname,
            "event": getattr(record, "event", record.name),
        }
        extra = getattr(record, "payload", None)
        if isinstance(extra, dict):
            base.update(scrub(extra))
        if record.msg:
            base["message"] = record.getMessage()
        if record.exc_info:
            base["exc"] = self.formatException(record.exc_info)
        return json.dumps(base, ensure_ascii=False, sort_keys=True)


def session_log_path(log_dir: str | Path = "logs") -> Path:
    """本次会话的独立日志文件（时间戳命名，不共用累计日志）。"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    return Path(log_dir) / f"qc-metric-parity-{stamp}.log"


def configure(
    *, log_dir: str | Path = "logs", level: int = logging.INFO, to_stderr: bool = True
) -> Path:
    """配置根 logger，返回本次会话的日志文件路径。"""
    path = session_log_path(log_dir)
    path.parent.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger("qc_metric_parity")
    root.setLevel(level)
    root.handlers.clear()
    formatter = JsonFormatter()

    file_handler = logging.FileHandler(path, encoding="utf-8")
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    if to_stderr:
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(formatter)
        root.addHandler(stream)
    return path


def log_event(
    event: str,
    *,
    level: int = logging.INFO,
    metric_code: str | None = None,
    period: str | None = None,
    **payload: Any,
) -> None:
    """记一条结构化事件。凭据类字段自动脱敏。"""
    logger = logging.getLogger("qc_metric_parity")
    extra: dict[str, Any] = dict(payload)
    if metric_code is not None:
        extra["metric_code"] = metric_code
    if period is not None:
        extra["period"] = period
    logger.log(level, "", extra={"event": event, "payload": extra})
