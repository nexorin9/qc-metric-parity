"""配置面：所有凭据与运行参数一律从环境变量读。

硬约束（spec.md §7 / §14）：

* DSN / Token / 模型凭据 **不落盘、不进日志、不硬编码**；
* 缺项报明确错误（``E_CONFIG_MISSING``），不默默用空串替代；
* 容差与超时从配置读，**不吃全局 rtol/atol**；
* 日志与审计里出现的一律是脱敏形式。

本模块只负责「读 + 校验 + 脱敏」，不做任何网络连接。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

from .errors import ConfigError

#: 环境变量名 → 用途。这张表是唯一的配置项清单（README 的配置表由它生成）。
ENV_KEYS: dict[str, str] = {
    "QC_METRIC_PG_DSN": "PostgreSQL 只读视图 DSN",
    "QC_METRIC_ORACLE_DSN": "Oracle 只读视图 DSN",
    "ITSM_BASE_URL": "院内任务系统基址",
    "ITSM_TOKEN": "院内任务系统服务令牌",
    "MODEL_BASE_URL": "OpenAI-compatible 模型端点",
    "MODEL_API_KEY": "模型 API Key",
    "MODEL_NAME": "模型名",
}


@dataclass(frozen=True)
class Config:
    """运行配置（值来自环境变量，缺省项给安全默认值）。"""

    pg_dsn: str | None = None
    oracle_dsn: str | None = None
    itsm_base_url: str | None = None
    itsm_token: str | None = None
    model_base_url: str | None = None
    model_api_key: str | None = None
    model_name: str | None = None
    model_timeout: float = 30.0
    query_timeout: float = 15.0
    db_path: Path = field(default_factory=lambda: Path("data/qc_metric_parity.sqlite3"))
    inbox_dir: Path = field(default_factory=lambda: Path("inbox"))
    out_dir: Path = field(default_factory=lambda: Path("out"))
    max_retries: int = 2

    def require(self, key: str) -> str:
        """取一个必填配置；缺失时报 ``E_CONFIG_MISSING``。"""
        value = getattr(self, key, None)
        if value is None or str(value).strip() == "":
            env_name = _ENV_NAME_OF_FIELD.get(key, key.upper())
            raise ConfigError(
                f"必填配置 {env_name} 未设置",
                code="E_CONFIG_MISSING",
                hint=f"请在环境变量中设置 {env_name}；凭据不得写入文件或命令行",
            )
        return str(value)

    def masked(self) -> dict[str, str]:
        """给日志/审计用的脱敏视图：凭据只留末尾 4 位。"""
        return {
            "pg_dsn": mask_dsn(self.pg_dsn),
            "oracle_dsn": mask_dsn(self.oracle_dsn),
            "itsm_base_url": mask_url(self.itsm_base_url),
            "itsm_token": mask_secret(self.itsm_token),
            "model_base_url": mask_url(self.model_base_url),
            "model_api_key": mask_secret(self.model_api_key),
            "model_name": self.model_name or "",
        }


_ENV_NAME_OF_FIELD: dict[str, str] = {
    "pg_dsn": "QC_METRIC_PG_DSN",
    "oracle_dsn": "QC_METRIC_ORACLE_DSN",
    "itsm_base_url": "ITSM_BASE_URL",
    "itsm_token": "ITSM_TOKEN",
    "model_base_url": "MODEL_BASE_URL",
    "model_api_key": "MODEL_API_KEY",
    "model_name": "MODEL_NAME",
}


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(
            f"配置项 {name} 不是合法数字：{raw!r}",
            code="E_CONFIG_MISSING",
            hint="请设置为正数（秒）",
        ) from exc


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(
            f"配置项 {name} 不是合法整数：{raw!r}",
            code="E_CONFIG_MISSING",
        ) from exc


def load_config(env: Mapping[str, str] | None = None) -> Config:
    """从环境变量（或传入的映射，测试用）加载配置。

    不要求任何配置项必填——各适配器在真正需要时用 ``require`` 索取，
    这样离线竖切与单元测试在无凭据环境下也能跑。
    """
    source: Mapping[str, str] = os.environ if env is None else env

    def get(name: str) -> str | None:
        value = source.get(name)
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    return Config(
        pg_dsn=get("QC_METRIC_PG_DSN"),
        oracle_dsn=get("QC_METRIC_ORACLE_DSN"),
        itsm_base_url=get("ITSM_BASE_URL"),
        itsm_token=get("ITSM_TOKEN"),
        model_base_url=get("MODEL_BASE_URL"),
        model_api_key=get("MODEL_API_KEY"),
        model_name=get("MODEL_NAME"),
        model_timeout=_env_float("MODEL_TIMEOUT", 30.0) if env is None else float(
            env.get("MODEL_TIMEOUT", "30")
        ),
        query_timeout=_env_float("QC_METRIC_QUERY_TIMEOUT", 15.0) if env is None else float(
            env.get("QC_METRIC_QUERY_TIMEOUT", "15")
        ),
        max_retries=_env_int("QC_METRIC_MAX_RETRIES", 2) if env is None else int(
            env.get("QC_METRIC_MAX_RETRIES", "2")
        ),
    )


def mask_secret(value: str | None) -> str:
    """令牌脱敏：只留末 4 位，其余以 ``*`` 代替。"""
    if not value:
        return ""
    if len(value) <= 4:
        return "*" * len(value)
    return "*" * (len(value) - 4) + value[-4:]


def mask_dsn(dsn: str | None) -> str:
    """DSN 脱敏：保留协议与主机名，抹掉用户名/口令/库名。

    例：``postgresql://qc_ro:s3cr3t@db.internal:5432/qc`` →
    ``postgresql://***@db.internal:5432/***``。
    """
    if not dsn:
        return ""
    if "://" not in dsn:
        return mask_secret(dsn)
    scheme, rest = dsn.split("://", 1)
    host_part = rest
    if "@" in rest:
        _, host_part = rest.rsplit("@", 1)
    if "/" in host_part:
        authority, _ = host_part.split("/", 1)
        return f"{scheme}://***@{authority}/***"
    return f"{scheme}://***@{host_part}"


def mask_url(url: str | None) -> str:
    """URL 脱敏：去掉 query 与 userinfo，只留 scheme://host[:port]/path。"""
    if not url:
        return ""
    if "?" in url:
        url = url.split("?", 1)[0]
    if "://" in url:
        scheme, rest = url.split("://", 1)
        if "@" in rest:
            _, rest = rest.rsplit("@", 1)
        return f"{scheme}://{rest}".rstrip("/")
    return url
