"""回执入账自检（T44）：撤回生成新版本、历史只读、签收进审计。"""

from __future__ import annotations

from qc_metric_parity.confirm.receipt import ReceiptBook
from qc_metric_parity.confirm.submitter import SubmitReceipt

META = dict(
    metric_code="QC-MR-DIAG-01",
    period="2026-09",
    caliber_version="hospital-2026.09",
)


def make_receipt(batch: str = "BATCH-001", key: str = "key-v1", task: str = "TASK-001"):
    return SubmitReceipt(
        task_no=task,
        idempotency_key=key,
        batch_id=batch,
        attempts=2,
        partial=True,
        items=({"ok": True}, {"ok": False}),
    )


def test_receipt_links_batch_and_idempotency_key():
    """回执号与幂等键、批次号一并入账，差异矩阵行可回指批次。"""
    book = ReceiptBook()
    entry = book.record(make_receipt(), **META)
    assert entry.task_no == "TASK-001"
    assert entry.idempotency_key == "key-v1"
    assert entry.batch_id == "BATCH-001"
    assert entry.attempts == 2 and entry.partial and len(entry.items) == 2

    cell_key = ("QC-MR-DIAG-01", "hospital-2026.09", "2026-09", "呼吸内科")
    book.link_cells([cell_key], entry)
    assert book.batch_for_cell(cell_key) == "BATCH-001"


def test_withdraw_creates_new_version_and_history_is_unchanged():
    """撤回 = 提交新版本：新批次 + 新幂等键 + 新任务号，旧记录一字不改。"""
    notes: list[dict] = []
    book = ReceiptBook(audit=notes.append)
    original = book.record(make_receipt(), **META)
    snapshot = original.as_dict()

    withdrawn = book.withdraw(original)

    assert withdrawn.version == 2
    assert withdrawn.batch_id != original.batch_id
    assert withdrawn.idempotency_key != original.idempotency_key
    assert withdrawn.task_no != original.task_no
    history = book.history()
    assert len(history) == 2
    assert history[0].as_dict() == snapshot  # 历史只读保留
    assert history[1].version == 2
    assert any(item["event"] == "receipt.withdraw" for item in notes)


def test_sign_off_event_goes_to_audit_without_changing_history():
    """签收事件写审计链，不改历史条目、不自动推进其他状态。"""
    notes: list[dict] = []
    book = ReceiptBook(audit=notes.append)
    entry = book.record(make_receipt(), **META)
    before = tuple(item.as_dict() for item in book.history())

    event = book.sign_off(entry, actor_role="质控科主管")

    assert event["event"] == "receipt.sign_off"
    assert event["actor_role"] == "质控科主管"
    assert any(item["event"] == "receipt.sign_off" for item in notes)
    assert tuple(item.as_dict() for item in book.history()) == before


def test_export_includes_all_versions():
    """导出含撤回产生的全部版本，供回放核对。"""
    book = ReceiptBook()
    first = book.record(make_receipt(), **META)
    book.withdraw(first)
    rows = book.export_rows()
    assert [row["version"] for row in rows] == [1, 2]
    assert {row["batch_id"] for row in rows} == {"BATCH-001", "BATCH-001#v2"}
