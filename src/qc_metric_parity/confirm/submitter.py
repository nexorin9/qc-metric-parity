"""幂等提交：确认后的归因草稿 → 院内整改任务（一次 POST 拿回执）。

幂等键 = ``sha256(metric_code|period|def_hash|scope)``，与 ITSM 出站适配器同一
算法。提交前先查本地 ``idempotent_submit`` 表：已提交批次直接返回原回执，
**不产生第二份任务**；同批次还受 ``MetricLock`` 保护，不并发提交。

出站字段校验由 ``ItsmClient`` 在发送前完成：缺字段 → ``FieldMissingError``，
不发请求、不推进状态。5xx / 超时的指数退避重投（≤2 次）也在客户端内部完成；
部分成功逐条结果原样透出，不合并成一句「已提交」。
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping

from ..adapters.itsm_client import (
    ItsmClient,
    SubmissionResult,
    idempotency_key,
    validate_payload,
)
from ..common.errors import QcMetricParityError
from ..common.logging import log_event
from ..execute.lock import MetricLock
from ..storage import db

AuditCallback = Callable[[dict[str, Any]], None]


@dataclass(frozen=True)
class SubmitReceipt:
    """一次提交的本地回执（含幂等键与批次号，供回执入账回指）。"""

    task_no: str
    idempotency_key: str
    batch_id: str
    attempts: int
    status_code: int = 200
    partial: bool = False
    items: tuple[Any, ...] = field(default_factory=tuple)
    replayed: bool = False
    created_at: str = ""


def _payload_hash(body: Mapping[str, Any]) -> str:
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Submitter:
    """带本地幂等表与文件锁的整改任务提交器。"""

    def __init__(
        self,
        client: ItsmClient | None = None,
        conn: Any = None,
        *,
        db_path: str | Path | None = None,
        lock_dir: str | Path | None = None,
        audit: AuditCallback | None = None,
    ) -> None:
        self.client = client if client is not None else ItsmClient()
        if conn is not None:
            self.conn = conn
        elif db_path is not None:
            self.conn = db.connect(db_path)
        else:
            self.conn = db.in_memory()
        self.lock_dir = lock_dir
        self.audit = audit

    def _note(self, event: str, **payload: Any) -> None:
        record = {"event": event, **payload}
        if self.audit is not None:
            self.audit(record)
        log_event(event, **{key: value for key, value in record.items() if key != "event"})

    def _cached(self, key: str) -> SubmitReceipt | None:
        row = self.conn.execute(
            "SELECT task_no, batch_id, created_at FROM idempotent_submit "
            "WHERE idempotency_key = ?",
            (key,),
        ).fetchone()
        if row is None:
            return None
        return SubmitReceipt(
            task_no=row["task_no"],
            idempotency_key=key,
            batch_id=row["batch_id"],
            attempts=0,
            replayed=True,
            created_at=row["created_at"],
        )

    def submit(
        self,
        payload: Mapping[str, Any],
        *,
        batch_id: str,
        def_hash: str | None = None,
    ) -> SubmitReceipt:
        """校验 → 幂等查表 → 加锁 POST → 回执入账；失败原样上抛。"""
        # 缺字段在发送前拦下：此时既没有锁文件，也没有外发请求。
        body = validate_payload(payload)
        definition = def_hash if def_hash is not None else str(body.get("caliber_version", ""))
        key = idempotency_key(body, def_hash=definition)

        cached = self._cached(key)
        if cached is not None:
            self._note(
                "itsm.idempotent_hit",
                idempotency_key=key,
                task_no=cached.task_no,
                batch_id=cached.batch_id,
            )
            return cached

        lock_key = (str(body["metric_code"]), str(body["period"]), str(body["caliber_version"]))
        with MetricLock(lock_key, lock_dir=self.lock_dir, audit=self.audit):
            cached = self._cached(key)  # 锁内复查，防同批次并发穿透
            if cached is not None:
                return cached
            try:
                result: SubmissionResult = self.client.submit(body, def_hash=definition)
            except QcMetricParityError as exc:
                self._note(
                    "itsm.submit.fail",
                    level=logging.ERROR,
                    idempotency_key=key,
                    error_code=exc.code,
                    batch_id=batch_id,
                )
                raise

            created_at = _now()
            self.conn.execute(
                "INSERT INTO idempotent_submit "
                "(idempotency_key, task_no, batch_id, payload_hash, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (key, result.task_no, batch_id, _payload_hash(body), created_at),
            )
            self.conn.commit()
            receipt = SubmitReceipt(
                task_no=result.task_no,
                idempotency_key=key,
                batch_id=batch_id,
                attempts=result.attempts,
                status_code=result.status_code,
                partial=result.partial,
                items=tuple(result.items),
                created_at=created_at,
            )
            self._note(
                "itsm.submit.ok",
                idempotency_key=key,
                task_no=receipt.task_no,
                batch_id=batch_id,
                attempts=receipt.attempts,
                partial=receipt.partial,
            )
            return receipt

    def receipt_for(self, key: str) -> SubmitReceipt | None:
        """按幂等键回查本地回执（供回执入账与重放核对）。"""
        return self._cached(key)
