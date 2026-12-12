"""配置面自检（T5）：环境变量加载、必填校验、三种脱敏与日志 scrub。"""

from __future__ import annotations

import pytest

from qc_metric_parity.common.config import (
    Config,
    load_config,
    mask_dsn,
    mask_secret,
    mask_url,
)
from qc_metric_parity.common.errors import ConfigError
from qc_metric_parity.common.logging import configure, scrub

ENV = {
    "QC_METRIC_PG_DSN": "postgresql://qc_ro:p3gsecret@db.internal:5432/qc",
    "QC_METRIC_ORACLE_DSN": "qc_ro/ora_secret@his.internal:1521/his",
    "ITSM_BASE_URL": "https://itsm.internal/api?debug=1",
    "ITSM_TOKEN": "itsm-token-9f8e7d6c",
    "MODEL_BASE_URL": "https://model.internal/v1",
    "MODEL_API_KEY": "sk-model-abcdef123456",
    "MODEL_NAME": "qc-local-v1",
    "MODEL_TIMEOUT": "7.5",
    "QC_METRIC_QUERY_TIMEOUT": "3.25",
    "QC_METRIC_MAX_RETRIES": "1",
}


def test_load_config_from_mapping():
    """显式传入映射时全部凭据位都应被读入，超时转成 float。"""
    cfg = load_config(ENV)
    assert cfg.pg_dsn == ENV["QC_METRIC_PG_DSN"]
    assert cfg.oracle_dsn == ENV["QC_METRIC_ORACLE_DSN"]
    assert cfg.itsm_base_url == ENV["ITSM_BASE_URL"]
    assert cfg.itsm_token == ENV["ITSM_TOKEN"]
    assert cfg.model_name == "qc-local-v1"
    assert cfg.model_timeout == 7.5
    assert cfg.query_timeout == 3.25
    assert cfg.max_retries == 1


def test_load_config_reads_os_environ(monkeypatch):
    """默认路径必须读 os.environ，且空白值视为未设置。"""
    monkeypatch.setattr("os.environ", dict(ENV | {"MODEL_NAME": "   "}))
    cfg = load_config()
    assert cfg.pg_dsn == ENV["QC_METRIC_PG_DSN"]
    assert cfg.model_name is None
    assert cfg.query_timeout == 3.25


def test_require_missing_reports_env_name_and_code():
    """缺项报明确错误码与建议动作，不默默用空串替代。"""
    with pytest.raises(ConfigError) as caught:
        Config().require("pg_dsn")
    error = caught.value
    assert error.code == "E_CONFIG_MISSING"
    assert "QC_METRIC_PG_DSN" in str(error)
    assert error.hint
    assert "环境变量" in error.hint


def test_require_present_returns_value():
    assert Config(itsm_token=ENV["ITSM_TOKEN"]).require("itsm_token") == ENV["ITSM_TOKEN"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, ""),
        ("", ""),
        ("abcd", "****"),
        ("itsm-token-9f8e7d6c", "***************7d6c"),
    ],
)
def test_mask_secret(value, expected):
    masked = mask_secret(value)
    assert masked == expected
    assert len(masked) == len(value or "")


def test_mask_dsn_removes_user_password_and_database():
    masked = mask_dsn(ENV["QC_METRIC_PG_DSN"])
    assert masked == "postgresql://***@db.internal:5432/***"
    assert "p3gsecret" not in masked
    assert "qc_ro" not in masked


def test_mask_dsn_without_database_keeps_host():
    assert mask_dsn("postgresql://u:p@db.internal:5432") == "postgresql://***@db.internal:5432"


def test_mask_url_drops_query_and_userinfo():
    assert mask_url(ENV["ITSM_BASE_URL"]) == "https://itsm.internal/api"
    assert mask_url("https://u:p@model.internal/v1") == "https://model.internal/v1"


def test_config_masked_exposes_no_plaintext():
    """给日志/审计用的视图里不得出现任何明文凭据。"""
    masked = load_config(ENV).masked()
    rendered = str(masked)
    for secret in ("p3gsecret", "qc_ro", "ora_secret", "itsm-token-9f8e7d6c", "sk-model-abcdef123456"):
        assert secret not in rendered
    assert masked["pg_dsn"] == "postgresql://***@db.internal:5432/***"
    assert masked["itsm_token"] == mask_secret(ENV["ITSM_TOKEN"])


def test_scrub_recursively_masks_sensitive_keys():
    payload = {
        "event": "fetch.start",
        "pg_dsn": ENV["QC_METRIC_PG_DSN"],
        "itsm_token": ENV["ITSM_TOKEN"],
        "model_api_key": ENV["MODEL_API_KEY"],
        "itsm_base_url": ENV["ITSM_BASE_URL"],
        "nested": {"token": ENV["ITSM_TOKEN"], "metric_code": "QC-MR-01"},
        "items": [{"dsn": ENV["QC_METRIC_PG_DSN"]}, {"period": "2026-09"}],
    }
    cleaned = scrub(payload)
    rendered = str(cleaned)
    for secret in ("p3gsecret", "itsm-token-9f8e7d6c", "sk-model-abcdef123456", "debug=1"):
        assert secret not in rendered
    assert cleaned["event"] == "fetch.start"
    assert cleaned["nested"]["metric_code"] == "QC-MR-01"
    assert cleaned["items"][1]["period"] == "2026-09"


def test_json_log_has_no_plaintext_credentials(tmp_path):
    """结构化日志走 scrub 后仍不得出现明文 DSN/令牌。"""
    from qc_metric_parity.common.logging import log_event

    path = configure(log_dir=tmp_path, to_stderr=False)
    log_event(
        "config.check",
        dsn=ENV["QC_METRIC_PG_DSN"],
        token=ENV["ITSM_TOKEN"],
        api_key=ENV["MODEL_API_KEY"],
        metric_code="QC-MR-01",
        period="2026-09",
    )
    text = path.read_text(encoding="utf-8")
    for secret in ("p3gsecret", "itsm-token-9f8e7d6c", "sk-model-abcdef123456"):
        assert secret not in text
    assert '"event": "config.check"' in text
    assert "QC-MR-01" in text
