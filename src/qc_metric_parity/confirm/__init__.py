"""确认与写回层：状态机 → 幂等提交 → 回执入账 → 模型降级。

模型输出只是待人工确认的草稿；本包不提供任何「自动确认 / 自动提交」入口。
"""

from __future__ import annotations

from .degrade import DEGRADED_ATTRIBUTION, DegradedBatch, degrade_batch
from .receipt import ReceiptBook, ReceiptEntry
from .state_machine import STATES, StateMachine, transition
from .submitter import SubmitReceipt, Submitter

__all__ = [
    "DEGRADED_ATTRIBUTION",
    "DegradedBatch",
    "ReceiptBook",
    "ReceiptEntry",
    "STATES",
    "StateMachine",
    "SubmitReceipt",
    "Submitter",
    "degrade_batch",
    "transition",
]
