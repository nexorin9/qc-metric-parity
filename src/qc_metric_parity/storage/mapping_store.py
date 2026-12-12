"""口径映射的待确认态与执行门禁。

模型给出的映射候选未经人工确认**不得进入执行链路**：口径变了，指标结果就变了。
候选先写入 ``mapping_confirmation``（confirmed=0）；人工确认时只改确认标记与确认后
的维度/引句/偏移，同时向 ``audit_event`` **追加**一条事件，payload 中同时保留
确认前与确认后的值（before / after），历史不被抹掉。

门禁 ``is_all_confirmed(metric_code, period)``：无候选或任一候选未确认都返回 False，
执行侧据此把该指标标「口径待确认」并跳过，不产出差异结论。
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping

from ..common.errors import ERROR_CATALOG, FieldMissingError
from .db import connect as db_connect


@dataclass(frozen=True)
class MappingRow:
    """``mapping_confirmation`` 表的一行。"""

    id: int
    metric_code: str
    period: str
    segment_id: str
    dimension: str
    quote: str | None
    offset: int | None
    confirmed: bool
    updated_at: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "metric_code": self.metric_code,
            "period": self.period,
            "segment_id": self.segment_id,
            "dimension": self.dimension,
            "quote": self.quote,
            "offset": self.offset,
            "confirmed": self.confirmed,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class GateDecision:
    """执行门禁结论。"""

    allowed: bool
    reason: str
    code: str | None

    def as_dict(self) -> dict[str, Any]:
        return {"allowed": self.allowed, "reason": self.reason, "code": self.code}


class MappingStore:
    """待确认映射的存储与确认动作。"""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._conn = connection

    @classmethod
    def open(cls, db_path: str) -> "MappingStore":
        return cls(db_connect(db_path))

    # ---------------------------------------------------------------- 写入
    def upsert_candidate(
        self,
        metric_code: str,
        period: str,
        segment_id: str,
        dimension: str,
        quote: str | None = None,
        offset: int | None = None,
    ) -> int:
        """写入一条候选；已存在的段落不覆盖（保留人工确认结果），返回行 id。"""
        cursor = self._conn.execute(
            "INSERT INTO mapping_confirmation"
            "(metric_code, period, segment_id, dimension, quote, offset, confirmed, updated_at) "
            "VALUES (?,?,?,?,?,?,0,?) "
            "ON CONFLICT(metric_code, period, segment_id) DO NOTHING",
            (
                metric_code,
                period,
                segment_id,
                dimension,
                quote,
                offset,
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        self._conn.commit()
        if cursor.lastrowid:
            return int(cursor.lastrowid)
        row = self._conn.execute(
            "SELECT id FROM mapping_confirmation "
            "WHERE metric_code=? AND period=? AND segment_id=?",
            (metric_code, period, segment_id),
        ).fetchone()
        return int(row["id"])

    def confirm(
        self,
        metric_code: str,
        period: str,
        segment_id: str,
        *,
        actor_role: str = "质控科主管",
        dimension: str | None = None,
        quote: str | None = None,
        offset: int | None = None,
        caliber_version: str | None = None,
    ) -> dict[str, Any]:
        """人工确认一条映射：更新确认标记，并追加带 before/after 的审计事件。"""
        row = self._conn.execute(
            "SELECT * FROM mapping_confirmation "
            "WHERE metric_code=? AND period=? AND segment_id=?",
            (metric_code, period, segment_id),
        ).fetchone()
        if row is None:
            raise FieldMissingError(
                f"待确认映射不存在：{metric_code}/{period}/{segment_id}",
                code="E_FIELD_MISSING",
                hint="请先摄入映射候选；确认动作不会凭空创建候选",
            )

        before = self._to_row(row).as_dict()
        after = dict(before)
        after["dimension"] = dimension if dimension is not None else before["dimension"]
        after["quote"] = quote if quote is not None else before["quote"]
        after["offset"] = offset if offset is not None else before["offset"]
        after["confirmed"] = True
        updated_at = datetime.now().isoformat(timespec="seconds")
        after["updated_at"] = updated_at

        self._conn.execute(
            "UPDATE mapping_confirmation "
            "SET dimension=?, quote=?, offset=?, confirmed=1, updated_at=? WHERE id=?",
            (after["dimension"], after["quote"], after["offset"], updated_at, before["id"]),
        )
        payload: dict[str, Any] = {
            "event_type": "mapping_confirmed",
            "segment_id": segment_id,
            "before": before,
            "after": after,
            "rewritten": any(
                before[key] != after[key] for key in ("dimension", "quote", "offset")
            ),
            "actor_role": actor_role,
        }
        self._conn.execute(
            "INSERT INTO audit_event"
            "(event_type, actor_role, metric_code, period, caliber_version, payload, created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (
                "mapping_confirmed",
                actor_role,
                metric_code,
                period,
                caliber_version,
                json.dumps(payload, ensure_ascii=False, sort_keys=True),
                updated_at,
            ),
        )
        self._conn.commit()
        return {"before": before, "after": after, "audit_payload": payload}

    # ---------------------------------------------------------------- 查询与门禁
    def rows(self, metric_code: str, period: str) -> list[MappingRow]:
        result = self._conn.execute(
            "SELECT * FROM mapping_confirmation WHERE metric_code=? AND period=? "
            "ORDER BY segment_id",
            (metric_code, period),
        ).fetchall()
        return [self._to_row(row) for row in result]

    def pending(self, metric_code: str, period: str) -> list[MappingRow]:
        return [row for row in self.rows(metric_code, period) if not row.confirmed]

    def is_all_confirmed(self, metric_code: str, period: str) -> bool:
        """执行门禁：没有任何候选或存在未确认候选时都不允许执行。"""
        rows = self.rows(metric_code, period)
        return bool(rows) and all(row.confirmed for row in rows)

    def gate(self, metric_code: str, period: str) -> GateDecision:
        """给出门禁结论与可读原因；未确认时执行侧据此跳过该指标。"""
        if self.is_all_confirmed(metric_code, period):
            return GateDecision(True, "", None)
        pending = self.pending(metric_code, period)
        if not pending:
            return GateDecision(
                False,
                "口径待确认：本期无映射候选，无法执行",
                "E_ILLEGAL_STATE",
            )
        return GateDecision(
            False,
            f"口径待确认：{len(pending)} 条映射候选尚未人工确认（"
            + "、".join(row.segment_id for row in pending[:5])
            + "）",
            "E_ILLEGAL_STATE",
        )

    def audit_events(self, metric_code: str, period: str) -> list[dict[str, Any]]:
        """取回确认审计事件（只增不改的记录）。"""
        result = self._conn.execute(
            "SELECT * FROM audit_event WHERE metric_code=? AND period=? ORDER BY id",
            (metric_code, period),
        ).fetchall()
        return [json.loads(row["payload"]) for row in result]

    def run_if_confirmed(
        self, metric_code: str, period: str, action: Any
    ) -> dict[str, Any]:
        """门禁包装执行：未确认则跳过，不调用 action、不产出差异结论。"""
        decision = self.gate(metric_code, period)
        if not decision.allowed:
            return {
                "executed": False,
                "metric_code": metric_code,
                "period": period,
                "diff_conclusion": None,
                "reason": decision.reason,
                "code": decision.code,
                "hint": ERROR_CATALOG.get(decision.code or "", ""),
            }
        return {"executed": True, "metric_code": metric_code, "period": period, "result": action()}

    @staticmethod
    def _to_row(row: sqlite3.Row) -> MappingRow:
        return MappingRow(
            id=int(row["id"]),
            metric_code=str(row["metric_code"]),
            period=str(row["period"]),
            segment_id=str(row["segment_id"]),
            dimension=str(row["dimension"]),
            quote=row["quote"],
            offset=row["offset"],
            confirmed=bool(row["confirmed"]),
            updated_at=str(row["updated_at"]),
        )


def gate_execution(store: MappingStore, metric_code: str, period: str) -> GateDecision:
    """便捷函数：执行前用 ``is_all_confirmed`` 校验本指标本期映射。"""
    return store.gate(metric_code, period)
