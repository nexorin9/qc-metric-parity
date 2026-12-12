"""口径版本注册表（append-only）。

口径变更 = 写一条新版本记录，**不覆盖**旧版本。版本号 = 口径版本名 + 生效期 + 内容哈希。
这样历史差异可以回放：上期为什么判「合法」，换个口径版本重跑一遍就知道。

提供三类查询：

* ``append``        —— 追加一个版本（同内容重复写入幂等返回已有记录）
* ``version_at``    —— 按 指标 + 统计期间 取当期生效的版本
* ``history``       —— 列出某指标的全部版本与变更点
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping

from ..caliber.dimensions import DIMENSION_LABELS, DIMENSION_KEYS
from ..common.errors import AppendOnlyError
from .db import connect as db_connect


def content_hash(payload: Mapping[str, Any]) -> str:
    """口径内容的稳定哈希（键排序后序列化，避免 dict 顺序影响）。"""
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class CaliberVersion:
    """一条口径版本记录。"""

    id: int
    metric_code: str
    version: str
    effective_from: str
    hash: str
    payload: dict[str, Any]
    created_at: str

    @property
    def full_version(self) -> str:
        return f"{self.version}@{self.effective_from}#{self.hash}"


class RegistryStore:
    """append-only 口径版本注册表。"""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._conn = connection

    @classmethod
    def open(cls, db_path: str) -> "RegistryStore":
        return cls(db_connect(db_path))

    # ---------------------------------------------------------------- 写入
    def append(
        self,
        metric_code: str,
        version: str,
        effective_from: str,
        payload: Mapping[str, Any],
    ) -> CaliberVersion:
        """追加口径版本。同一内容重复写入幂等返回已有记录。

        **没有 update / delete 入口** —— 口径版本一旦落库即不可变。
        """
        digest = content_hash(payload)
        row = self._conn.execute(
            "SELECT * FROM caliber_registry WHERE metric_code=? AND version=? AND content_hash=?",
            (metric_code, version, digest),
        ).fetchone()
        if row is not None:
            return self._to_version(row)

        created = datetime.now().isoformat(timespec="seconds")
        cursor = self._conn.execute(
            "INSERT INTO caliber_registry"
            "(metric_code, version, effective_from, content_hash, payload, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (
                metric_code,
                version,
                effective_from,
                digest,
                json.dumps(payload, ensure_ascii=False, sort_keys=True),
                created,
            ),
        )
        self._conn.commit()
        return CaliberVersion(
            id=int(cursor.lastrowid),
            metric_code=metric_code,
            version=version,
            effective_from=effective_from,
            hash=digest,
            payload=dict(payload),
            created_at=created,
        )

    def update(self, *args: Any, **kwargs: Any) -> None:  # pragma: no cover - 断言无入口
        raise AppendOnlyError("口径版本注册表为 append-only，不提供 update 入口")

    def delete(self, *args: Any, **kwargs: Any) -> None:  # pragma: no cover - 断言无入口
        raise AppendOnlyError("口径版本注册表为 append-only，不提供 delete 入口")

    # ---------------------------------------------------------------- 查询
    def version_at(self, metric_code: str, period: str) -> CaliberVersion | None:
        """取统计期间 ``period`` 生效的口径版本。

        生效期格式为 ``YYYY-MM`` 或 ``YYYY-MM-DD``；取 effective_from ≤ period 的最大者。
        """
        rows = self._conn.execute(
            "SELECT * FROM caliber_registry WHERE metric_code=? AND effective_from<=? "
            "ORDER BY effective_from DESC, id DESC",
            (metric_code, period),
        ).fetchall()
        return self._to_version(rows[0]) if rows else None

    def history(self, metric_code: str) -> list[CaliberVersion]:
        """列出某指标的全部历史版本（按生效期、落库顺序）。"""
        rows = self._conn.execute(
            "SELECT * FROM caliber_registry WHERE metric_code=? ORDER BY effective_from, id",
            (metric_code,),
        ).fetchall()
        return [self._to_version(row) for row in rows]

    def replay(self, metric_code: str, period: str) -> CaliberVersion:
        """回放某期生效的口径版本；无记录或歧义均报错，不猜最近邻。"""
        version = self.version_at(metric_code, period)
        if version is None:
            from ..common.errors import CaliberError

            raise CaliberError(
                f"指标 {metric_code} 在 {period} 无生效的口径版本",
                code="E_CALIBER_MISSING_VALUE",
                hint="请先登记该期的口径版本，或人工指定版本",
            )
        return version

    @staticmethod
    def _to_version(row: sqlite3.Row) -> CaliberVersion:
        return CaliberVersion(
            id=int(row["id"]),
            metric_code=row["metric_code"],
            version=row["version"],
            effective_from=row["effective_from"],
            hash=row["content_hash"],
            payload=json.loads(row["payload"]),
            created_at=row["created_at"],
        )


def diff_versions(
    older: Mapping[str, Any], newer: Mapping[str, Any]
) -> list[dict[str, str]]:
    """给出前后两版在 7 个口径维度上的逐维差异。"""
    changes: list[dict[str, str]] = []
    for key in DIMENSION_KEYS:
        old_value = str(older.get(key, ""))
        new_value = str(newer.get(key, ""))
        if old_value != new_value:
            changes.append(
                {
                    "dimension": key,
                    "label": DIMENSION_LABELS[key],
                    "old": old_value,
                    "new": new_value,
                }
            )
    return changes
