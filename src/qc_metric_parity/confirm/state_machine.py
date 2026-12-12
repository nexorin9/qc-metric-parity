"""确认写回的业务状态机。

五态严格单向：待跑 → 已对拍 → 待确认 → 已提交 → 已签收。

归因草稿 ≠ 结论：**未确认不得提交、未对拍不得确认**。非法跳转一律抛
``IllegalStateError``（``E_ILLEGAL_STATE``），并**不改动当前状态**。

``transition`` 是纯函数；``StateMachine`` 是可变封装，只在合法跳转时才更新
``state``，便于界面与提交器共用同一套判定。
"""

from __future__ import annotations

from ..common.errors import IllegalStateError

STATES: tuple[str, ...] = ("待跑", "已对拍", "待确认", "已提交", "已签收")

#: 当前状态 → 动作 → 下一状态（中英文别名并存，便于 CLI 与界面复用）。
_TRANSITIONS: dict[str, dict[str, str]] = {
    "待跑": {"对拍": "已对拍", "compare": "已对拍"},
    "已对拍": {"确认": "待确认", "confirm": "待确认"},
    "待确认": {"提交": "已提交", "submit": "已提交"},
    "已提交": {"签收": "已签收", "sign_off": "已签收", "signoff": "已签收"},
    "已签收": {},
}

ACTION_LABELS: dict[str, str] = {
    "对拍": "对拍",
    "确认": "确认",
    "提交": "提交",
    "签收": "签收",
}


def transitions_from(state: str) -> tuple[str, ...]:
    """列出某状态下合法动作（用于界面禁用态提示）。"""
    return tuple(_TRANSITIONS.get(state, {}))


def transition(current: str, action: str) -> str:
    """执行一步状态迁移；非法跳转抛异常且不返回新状态。"""
    if current not in STATES:
        raise IllegalStateError(
            f"未知当前状态 {current!r}，合法状态为 {list(STATES)}",
            hint="请从持久化的任务状态读取，不要手工构造状态名",
        )
    target = _TRANSITIONS.get(current, {}).get(action)
    if target is None:
        allowed = transitions_from(current) or ("无",)
        raise IllegalStateError(
            f"非法状态跳转：{current} --{action}--> ?；当前状态允许的动作为 {tuple(allowed)}",
            hint="未对拍不得确认、未确认不得提交；请先完成前置步骤，状态未被修改",
        )
    return target


class StateMachine:
    """持有当前状态的状态机；非法动作不改变 ``state``。"""

    def __init__(self, state: str = "待跑") -> None:
        if state not in STATES:
            raise IllegalStateError(
                f"未知初始状态 {state!r}", hint=f"初始状态必须是 {list(STATES)} 之一"
            )
        self.state = state

    def apply(self, action: str) -> str:
        """执行动作；先判定合法性，再赋值（失败时状态原样保留）。"""
        target = transition(self.state, action)
        self.state = target
        return target

    def can(self, action: str) -> bool:
        return action in _TRANSITIONS.get(self.state, {})
