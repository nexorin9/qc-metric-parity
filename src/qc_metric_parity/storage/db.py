"""SQLite 建表与连接管理。

四张表（外加审计事件表）：

* ``caliber_registry`` 口径版本注册表（append-only，版本 = 版本名 + 生效期 + 内容哈希）
* ``diff_snapshot``    差异矩阵快照（按 指标×期间×口径版本×批次 追加，不覆盖）
* ``audit_event``      审计链（只增不改）
* ``idempotent_submit`` 幂等提交表（幂等键 → 回执号）

约束：

* 注册表与审计链**不提供 UPDATE / DELETE 入口**（append-only）；
* 连接默认 ``check_same_thread=False`` 便于桌面主线程与工作线程共享，
  但写操作在调用方用 ``execute/lock.py`` 串行化；
* 启动即建表（幂等），无外部迁移工具依赖。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS caliber_registry (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    metric_code   TEXT NOT NULL,
    version       TEXT NOT NULL,
    effective_from TEXT NOT NULL,
    content_hash  TEXT NOT NULL,
    payload       TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    UNIQUE(metric_code, version, content_hash)
);
CREATE INDEX IF NOT EXISTS idx_registry_lookup
    ON caliber_registry(metric_code, effective_from);

CREATE TABLE IF NOT EXISTS diff_snapshot (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    metric_code     TEXT NOT NULL,
    period          TEXT NOT NULL,
    caliber_version TEXT NOT NULL,
    batch_id        TEXT NOT NULL,
    content_hash    TEXT NOT NULL,
    matrix_json     TEXT NOT NULL,
    superseded      INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    UNIQUE(metric_code, period, caliber_version, batch_id)
);
CREATE INDEX IF NOT EXISTS idx_snapshot_lookup
    ON diff_snapshot(metric_code, period, caliber_version);

CREATE TABLE IF NOT EXISTS audit_event (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type    TEXT NOT NULL,
    actor_role    TEXT NOT NULL,
    metric_code   TEXT,
    period        TEXT,
    caliber_version TEXT,
    payload       TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS idempotent_submit (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    idempotency_key TEXT NOT NULL UNIQUE,
    task_no        TEXT NOT NULL,
    batch_id       TEXT NOT NULL,
    payload_hash   TEXT NOT NULL,
    created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mapping_confirmation (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    metric_code TEXT NOT NULL,
    period      TEXT NOT NULL,
    segment_id  TEXT NOT NULL,
    dimension   TEXT NOT NULL,
    quote       TEXT,
    offset      INTEGER,
    confirmed   INTEGER NOT NULL DEFAULT 0,
    updated_at  TEXT NOT NULL,
    UNIQUE(metric_code, period, segment_id)
);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    """打开连接并确保表结构就绪（幂等）。"""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path), check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA_SQL)
    connection.commit()
    return connection


def in_memory() -> sqlite3.Connection:
    """内存库（测试用）。"""
    connection = sqlite3.connect(":memory:", check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA_SQL)
    connection.commit()
    return connection
