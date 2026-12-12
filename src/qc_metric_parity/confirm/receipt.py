"""回执入账与撤回语义。

拿到回执号才算闭环：回执号与提交幂等键、批次号一并入账，差异矩阵行通过
实体键回指到批次。**撤回不是删除** —— 撤回 = 提交新版本（新批次 + 新幂等键 +
新任务号），历史提交与回执只读保留，可全量回放。

签收事件写审计链；本模块不改动历史条目，也不自动推进状态。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Iterable, Mapping

from .submitter import SubmitReceipt

AuditCallback = Callable[[dict[str, Any]], None]


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


@dataclass(frozen=True)
class ReceiptEntry:
    """一条只读回执记录。"""

    batch_id: str
    idempotency_key: str
    task_no: str
    metric_code: str
    period: str
    caliber_version: str
    version: int
    attempts: int = 0
    partial: bool = False
    items: tuple[Any, ...] = field(default_factory=tuple)
    signed_off: bool = False
    created_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "idempotency_key": self.idempotency_key,
            "task_no": self.task_no,
            "metric_code": self.metric_code,
            "period": self.period,
            "caliber_version": self.caliber_version,
            "version": self.version,
            "attempts": self.attempts,
            "partial": self.partial,
            "items": list(self.items),
            "signed_off": self.signed_off,
            "created_at": self.created_at,
        }


class ReceiptBook:
    """append-only 回执账本；任何撤回都追加新版本，不改旧条目。"""

    def __init__(self, *, audit: AuditCallback | None = None) -> None:
        self._entries: list[ReceiptEntry] = []
        self._cell_links: dict[tuple[str, ...], str] = {}
        self._audit = audit

    def _note(self, event: str, **payload: Any) -> None:
        record = {"event": event, **payload}
        if self._audit is not None:
            self._audit(record)

    def record(
        self,
        receipt: SubmitReceipt | Mapping[str, Any],
        *,
        metric_code: str,
        period: str,
        caliber_version: str,
        version: int = 1,
        batch_id: str | None = None,
    ) -> ReceiptEntry:
        """入账一条回执；条目一经写入不可修改。"""
        if isinstance(receipt, Mapping):
            def get(name: str, default: Any = None) -> Any:
                return receipt.get(name, default)
        else:
            def get(name: str, default: Any = None) -> Any:
                return getattr(receipt, name, default)
        entry = ReceiptEntry(
            batch_id=batch_id or str(get("batch_id")),
            idempotency_key=str(get("idempotency_key")),
            task_no=str(get("task_no")),
            metric_code=metric_code,
            period=period,
            caliber_version=caliber_version,
            version=version,
            attempts=int(get("attempts") or 0),
            partial=bool(get("partial") or False),
            items=tuple(get("items") or ()),
            created_at=str(get("created_at") or _now()),
        )
        self._entries.append(entry)
        self._note(
            "receipt.record",
            batch_id=entry.batch_id,
            idempotency_key=entry.idempotency_key,
            task_no=entry.task_no,
            version=entry.version,
        )
        return entry

    def link_cells(
        self, cell_keys: Iterable[tuple[str, ...]], entry: ReceiptEntry | str
    ) -> None:
        """把差异矩阵的实体键绑定到批次（只读映射，供逐格回指回执）。"""
        batch_id = entry.batch_id if isinstance(entry, ReceiptEntry) else entry
        for key in cell_keys:
            self._cell_links[tuple(str(part) for part in key)] = batch_id

    def batch_for_cell(self, key: tuple[str, ...]) -> str | None:
        return self._cell_links.get(tuple(str(part) for part in key))

    def history(
        self, *, metric_code: str | None = None, period: str | None = None
    ) -> tuple[ReceiptEntry, ...]:
        """只读历史视图；返回元组，调用方无法改动账本。"""
        return tuple(
            entry
            for entry in self._entries
            if (metric_code is None or entry.metric_code == metric_code)
            and (period is None or entry.period == period)
        )

    def latest(
        self, *, metric_code: str | None = None, period: str | None = None
    ) -> ReceiptEntry | None:
        entries = self.history(metric_code=metric_code, period=period)
        return max(entries, key=lambda entry: entry.version) if entries else None

    def withdraw(
        self,
        entry: ReceiptEntry,
        *,
        new_batch_id: str | None = None,
        new_idempotency_key: str | None = None,
        new_task_no: str | None = None,
        new_caliber_version: str | None = None,
    ) -> ReceiptEntry:
        """撤回 = 提交新版本：追加新条目，历史条目原样保留。"""
        next_version = entry.version + 1
        if new_batch_id is None:
            new_batch_id = f"{entry.batch_id}#v{next_version}"
        if new_idempotency_key is None:
            # 新版本 = 新定义哈希 → 新幂等键，绝不与旧批次共用。
            raw = f"{entry.idempotency_key}|v{next_version}"
            new_idempotency_key = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        if new_task_no is None:
            new_task_no = f"{entry.task_no}-V{next_version}"
        new_entry = ReceiptEntry(
            batch_id=new_batch_id,
            idempotency_key=new_idempotency_key,
            task_no=new_task_no,
            metric_code=entry.metric_code,
            period=entry.period,
            caliber_version=new_caliber_version or entry.caliber_version,
            version=next_version,
            created_at=_now(),
        )
        self._entries.append(new_entry)
        self._note(
            "receipt.withdraw",
            event_type="receipt.withdraw",
            previous_batch_id=entry.batch_id,
            previous_idempotency_key=entry.idempotency_key,
            new_batch_id=new_entry.batch_id,
            new_idempotency_key=new_entry.idempotency_key,
            version=next_version,
            hint="历史提交与回执只读保留，撤回通过提交新版本实现",
        )
        return new_entry

    def sign_off(self, entry: ReceiptEntry, *, actor_role: str = "质控科主管") -> dict[str, Any]:
        """签收事件写审计链；不改历史条目、不自动推进其他状态。"""
        event = {
            "event": "receipt.sign_off",
            "event_type": "receipt.sign_off",
            "batch_id": entry.batch_id,
            "idempotency_key": entry.idempotency_key,
            "task_no": entry.task_no,
            "actor_role": actor_role,
            "signed_at": _now(),
        }
        self._note("receipt.sign_off", **{key: value for key, value in event.items() if key != "event"})
        return event

    def export_rows(self) -> list[dict[str, Any]]:
        """导出全部回执（含撤回产生的历史版本），供归档核对。"""
        return [entry.as_dict() for entry in self._entries]
