"""审计链：只增不改的证据留痕。

内审 / 飞检要回答「谁确认的、依据哪句条款、跑的时候用了什么参数」。
三条记录各有固定证据字段：

* ``record_attribution_basis`` —— 两端口径原句 + 字符偏移 + 命中条款出处；
* ``record_model_call``        —— 模型、脱敏 base_url、请求/响应指纹、耗时、
  token 用量、重试次数、是否降级、最终采纳还是驳回；
* ``record_human_action``      —— 采纳 / 驳回（必填原因）/ 改写（保留前后两版）。

事件落在 ``storage.db.audit_event`` 表，**只提供追加入口**：没有改单条事件、
删单条事件的方法；调用 ``update`` / ``delete`` 直接抛 ``AppendOnlyError``。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import urlsplit

from ..common.errors import AppendOnlyError, FieldMissingError, QcMetricParityError
from .db import connect as db_connect

__all__ = [
    "AuditChain",
    "fingerprint",
    "mask_base_url",
    "record_attribution_basis",
    "record_model_call",
    "record_human_action",
]

BASIS = "attribution_basis"
MODEL_CALL = "model_call"
HUMAN_ACTION = "human_action"
_VALID_ACTIONS = ("accept", "reject", "rewrite")


class AuditChain:
    """append-only 审计链。"""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._conn = connection

    @classmethod
    def open(cls, db_path: str | Path) -> "AuditChain":
        return cls(db_connect(db_path))

    # ---- 唯一写入口 ------------------------------------------------------
    def _append(
        self,
        event_type: str,
        actor_role: str,
        metric_code: str,
        period: str,
        caliber_version: str,
        payload: Mapping[str, Any],
    ) -> int:
        created = datetime.now().isoformat(timespec="seconds")
        cursor = self._conn.execute(
            "INSERT INTO audit_event"
            "(event_type, actor_role, metric_code, period, caliber_version, payload, created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (
                event_type,
                actor_role,
                metric_code,
                period,
                caliber_version,
                json.dumps(payload, ensure_ascii=False, sort_keys=True),
                created,
            ),
        )
        self._conn.commit()
        return int(cursor.lastrowid)

    # ---- 三类证据 --------------------------------------------------------
    def record_attribution_basis(
        self,
        *,
        actor_role: str,
        metric_code: str,
        period: str,
        caliber_version: str,
        dimension: str,
        value: str,
        hospital_quote: str,
        hospital_offset: int,
        platform_quote: str,
        platform_offset: int,
        clause: str,
        cell: str | None = None,
        evidence_uri: str | None = None,
    ) -> int:
        """记一条归因依据：两端口径原句 + 字符偏移 + 条款出处。"""
        payload: dict[str, Any] = {
            "dimension": dimension,
            "value": value,
            "cell": cell,
            "hospital": {"quote": hospital_quote, "offset": hospital_offset},
            "platform": {"quote": platform_quote, "offset": platform_offset},
            "clause": clause,
            "evidence_uri": evidence_uri,
        }
        return self._append(
            BASIS, actor_role, metric_code, period, caliber_version, payload
        )

    def record_model_call(
        self,
        *,
        actor_role: str,
        metric_code: str,
        period: str,
        caliber_version: str,
        model: str,
        base_url: str,
        request_fingerprint: str,
        response_fingerprint: str,
        latency_ms: int,
        token_usage: Mapping[str, int],
        retries: int,
        degraded: bool,
        accepted: bool = False,
        prompt_version: str | None = None,
        evidence_uri: str | None = None,
    ) -> int:
        """记一次模型调用元数据；base_url 先脱敏，凭据不进链。"""
        payload: dict[str, Any] = {
            "model": model,
            "base_url": mask_base_url(base_url),
            "request_fingerprint": request_fingerprint,
            "response_fingerprint": response_fingerprint,
            "latency_ms": latency_ms,
            "token_usage": dict(token_usage),
            "retries": retries,
            "degraded": degraded,
            "accepted": accepted,
            "prompt_version": prompt_version,
            "evidence_uri": evidence_uri,
        }
        return self._append(
            MODEL_CALL, actor_role, metric_code, period, caliber_version, payload
        )

    def record_human_action(
        self,
        *,
        actor_role: str,
        metric_code: str,
        period: str,
        caliber_version: str,
        action: str,
        item_id: str | None = None,
        dimension: str | None = None,
        reason: str | None = None,
        before: Mapping[str, Any] | None = None,
        after: Mapping[str, Any] | None = None,
        evidence_uri: str | None = None,
    ) -> int:
        """记一条人工动作：驳回必须填原因，改写必须留前后两版。"""
        if action not in _VALID_ACTIONS:
            raise QcMetricParityError(
                f"未知人工动作：{action}",
                code="E_ILLEGAL_STATE",
                hint=f"仅支持 {' / '.join(_VALID_ACTIONS)}",
            )
        if action == "reject" and not (reason or "").strip():
            raise FieldMissingError(
                "驳回归因必须填写原因",
                code="E_FIELD_MISSING",
                hint="请先在驳回原因框写清依据，原因会原样进审计链",
            )
        if action == "rewrite" and (before is None or after is None):
            raise FieldMissingError(
                "改写归因必须同时保留改写前与改写后两版",
                code="E_FIELD_MISSING",
                hint="请把 before / after 两份内容都传进来，不覆盖历史版本",
            )
        payload: dict[str, Any] = {
            "action": action,
            "item_id": item_id,
            "dimension": dimension,
            "reason": reason,
            "before": dict(before) if before is not None else None,
            "after": dict(after) if after is not None else None,
            "evidence_uri": evidence_uri,
        }
        return self._append(
            HUMAN_ACTION, actor_role, metric_code, period, caliber_version, payload
        )

    # ---- 只读查询与归档 --------------------------------------------------
    def events(
        self,
        metric_code: str,
        period: str | None = None,
        event_type: str | None = None,
    ) -> list[dict[str, Any]]:
        """按指标 / 期间 / 事件类型列出审计事件（只读，不改历史）。"""
        clauses = ["metric_code=?"]
        params: list[str] = [metric_code]
        if period is not None:
            clauses.append("period=?")
            params.append(period)
        if event_type is not None:
            clauses.append("event_type=?")
            params.append(event_type)
        rows = self._conn.execute(
            "SELECT * FROM audit_event WHERE " + " AND ".join(clauses) + " ORDER BY id",
            params,
        ).fetchall()
        return [_to_event(row) for row in rows]

    def export_archive(self, metric: str, period: str, path: str | Path) -> Path:
        """按指标 × 期间导出《口径差异与整改归档》（含全部证据字段）。"""
        events = self.events(metric, period)
        archive_path = Path(path)
        archive_path.parent.mkdir(parents=True, exist_ok=True)
        grouped: dict[str, list[dict[str, Any]]] = {BASIS: [], MODEL_CALL: [], HUMAN_ACTION: []}
        for event in events:
            if event["event_type"] in grouped:
                grouped[event["event_type"]].append(event["payload"])
        payload = {
            "metric_code": metric,
            "period": period,
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "evidence_uri": sorted(
                {
                    str(uri)
                    for event in events
                    if (uri := event["payload"].get("evidence_uri"))
                }
            ),
            "events": events,
            "evidence": grouped,
        }
        try:
            archive_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        except OSError as exc:
            raise QcMetricParityError(
                f"审计归档落盘失败：{archive_path}（{exc}）",
                code="E_OUTPUT_WRITE",
                hint="请检查归档目录是否可写、文件是否正被其他程序占用",
            ) from exc
        return archive_path

    # ---- 明确没有的入口 --------------------------------------------------
    def update(self, *args: Any, **kwargs: Any) -> None:
        """审计链只增不改：不存在更新入口。"""
        raise AppendOnlyError("审计链为 append-only，不提供 update 入口")

    def delete(self, *args: Any, **kwargs: Any) -> None:
        """审计链只增不改：不存在删除入口。"""
        raise AppendOnlyError("审计链为 append-only，不提供 delete 入口")


# ---- 模块级函数（与类方法同语义，便于函数式调用）------------------------


def record_attribution_basis(chain: AuditChain, **kwargs: Any) -> int:
    return chain.record_attribution_basis(**kwargs)


def record_model_call(chain: AuditChain, **kwargs: Any) -> int:
    return chain.record_model_call(**kwargs)


def record_human_action(chain: AuditChain, **kwargs: Any) -> int:
    return chain.record_human_action(**kwargs)


def fingerprint(payload: Mapping[str, Any] | str | bytes) -> str:
    """请求 / 响应指纹（稳定序列化后取 SHA-256 前 16 位）。"""
    if isinstance(payload, bytes):
        raw = payload
    elif isinstance(payload, str):
        raw = payload.encode("utf-8")
    else:
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def mask_base_url(base_url: str) -> str:
    """脱敏 base_url：只留协议 + 主机 + 端口，路径与凭据一律不外泄。"""
    parts = urlsplit(str(base_url or ""))
    if not parts.scheme or not parts.hostname:
        return "***"
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme}://{parts.hostname}{port}/***"


def _to_event(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "event_type": str(row["event_type"]),
        "actor_role": str(row["actor_role"]),
        "metric_code": str(row["metric_code"] or ""),
        "period": str(row["period"] or ""),
        "caliber_version": str(row["caliber_version"] or ""),
        "created_at": str(row["created_at"]),
        "payload": json.loads(row["payload"]),
    }
