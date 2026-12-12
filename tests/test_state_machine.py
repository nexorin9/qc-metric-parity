"""状态机自检（T11）：两类非法跳转被拒且状态不变。"""

from __future__ import annotations

import pytest

from qc_metric_parity.common.errors import IllegalStateError
from qc_metric_parity.confirm.state_machine import StateMachine, transition

STATES = ("待跑", "已对拍", "待确认", "已提交", "已签收")


def test_full_happy_path():
    """合法路径：待跑 → 已对拍 → 待确认 → 已提交 → 已签收。"""
    machine = StateMachine()
    for action, expected in (
        ("对拍", "已对拍"),
        ("确认", "待确认"),
        ("提交", "已提交"),
        ("签收", "已签收"),
    ):
        assert machine.apply(action) == expected
        assert machine.state == expected
    assert machine.state == STATES[-1]


def test_submit_before_confirm_is_illegal_and_state_unchanged():
    """未确认直接提交：被拒，状态仍停在已对拍。"""
    machine = StateMachine("已对拍")
    with pytest.raises(IllegalStateError) as caught:
        machine.apply("提交")
    assert caught.value.code == "E_ILLEGAL_STATE"
    assert "未确认" in caught.value.hint or "不得提交" in caught.value.hint
    assert machine.state == "已对拍"


def test_confirm_before_compare_is_illegal_and_state_unchanged():
    """未对拍直接确认：被拒，状态仍停在待跑。"""
    machine = StateMachine("待跑")
    with pytest.raises(IllegalStateError) as caught:
        machine.apply("确认")
    assert caught.value.code == "E_ILLEGAL_STATE"
    assert "未对拍" in caught.value.hint or "不得确认" in caught.value.hint
    assert machine.state == "待跑"


def test_pure_transition_rejects_jump_without_mutating_anything():
    """纯函数形式同样拒绝非法跳转，且不会返回新状态。"""
    with pytest.raises(IllegalStateError):
        transition("待跑", "提交")
    assert transition("已对拍", "确认") == "待确认"
    with pytest.raises(IllegalStateError):
        transition("已签收", "提交")
