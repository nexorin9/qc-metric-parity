"""方言转译：同一条指标骨架 → Oracle / PostgreSQL 两条可执行 SQL。

机制改写自参考实现的 ``transpile_query`` / ``_strip_catalog`` /
``_strip_timezone_types`` / ``_DESTINATION_DIALECTS``：目标库清单改为院内实际
使用的 Oracle 与 PostgreSQL；转译只发生在**执行前那一份 SQL** 上，原始骨架
永不改写，便于回放与留痕。

硬约束：

* 目标库名不在白名单里 → 明确报错（``E_EXEC_FAILED``），并指出失败的实参位置；
* 解析失败 / 不可转译语句（写语句、多语句）→ 明确报错并给出行列位置，
  **不静默改写语义**；
* 目录前缀（``catalog.schema.table``）与时区类型（``TIMESTAMPTZ`` 等）在
  生成目标 SQL 前剥离；
* 三项精度补丁只在转译层生效（见 ``precision_patch.py``）。
"""

from __future__ import annotations

import re

import sqlglot
from sqlglot import exp

from ..common.errors import ExecutionError
from .precision_patch import SQLGLOT_DIALECTS, apply_precision_patches_to_expr

#: 允许的目标库清单（产品契约；sqlglot 方言名见 ``SQLGLOT_DIALECTS``）。
_DESTINATION_DIALECTS = ("oracle", "postgresql")

#: 允许跨库执行的只读语句根节点。
_READ_ONLY_ROOTS = (exp.Select, exp.Union, exp.Intersect, exp.Except)

#: 时区类型 → 无时区类型。
_TIMEZONE_TYPES = {
    exp.DataType.Type.TIMESTAMPTZ,
    exp.DataType.Type.TIMESTAMPLTZ,
    exp.DataType.Type.TIMETZ,
}

_WRITE_KEYWORDS = (
    "INSERT",
    "UPDATE",
    "DELETE",
    "CREATE",
    "DROP",
    "ALTER",
    "TRUNCATE",
    "MERGE",
    "GRANT",
    "REVOKE",
    "REPLACE",
)


class TranspileError(ExecutionError):
    """转译失败：带失败位置（行、列）与可执行的修复建议。"""

    code = "E_EXEC_FAILED"

    def __init__(
        self,
        message: str,
        *,
        position: tuple[int, int] | None = None,
        hint: str | None = None,
    ) -> None:
        self.position = position
        if position is not None:
            message = f"{message}（失败位置：第 {position[0]} 行第 {position[1]} 列）"
        super().__init__(message, code="E_EXEC_FAILED", hint=hint)


def _position_of(sql: str, keyword: str | None = None) -> tuple[int, int]:
    """给出失败位置：优先定位关键字首次出现处，否则指向第 1 行第 1 列。"""
    index = -1
    if keyword:
        index = sql.upper().find(keyword.upper())
    if index < 0:
        return (1, 1)
    prefix = sql[:index]
    return (prefix.count("\n") + 1, len(prefix.rsplit("\n", 1)[-1]) + 1)


def _first_write_keyword(sql: str) -> str | None:
    """找 SQL 里最先出现的写语句关键字（用于给出准确失败位置）。"""
    found: list[tuple[int, str]] = []
    for keyword in _WRITE_KEYWORDS:
        match = re.search(rf"\b{keyword}\b", sql, re.I)
        if match:
            found.append((match.start(), keyword))
    return min(found)[1] if found else None


def _require_target(target: object) -> str:
    """校验目标库：非法名指向第 2 个实参（target），不猜近似方言。"""
    if not isinstance(target, str) or target not in _DESTINATION_DIALECTS:
        display = repr(target)
        raise TranspileError(
            f"不支持的目标库 {display}；仅支持 {', '.join(_DESTINATION_DIALECTS)}",
            position=(1, 2),
            hint="transpile(sql, target) 的 target 必须是 oracle 或 postgresql；"
            "该语句不支持跨库执行，不做静默方言猜测",
        )
    return target


def _strip_catalog(expression: exp.Expression) -> None:
    """剥离跨库限定前缀：``catalog.schema.table`` → ``table``。"""
    for node in expression.walk():
        if isinstance(node, exp.Table):
            if node.args.get("catalog") is not None:
                node.set("catalog", None)
            if node.args.get("db") is not None:
                node.set("db", None)


def _strip_timezone_types(expression: exp.Expression) -> None:
    """剥离时区类型：``TIMESTAMPTZ`` / ``TIMESTAMP WITH TIME ZONE`` → ``TIMESTAMP``。"""
    for node in expression.walk():
        if isinstance(node, exp.DataType) and node.this in _TIMEZONE_TYPES:
            node.set("this", exp.DataType.Type.TIMESTAMP)
            node.set("expressions", None)


def transpile(sql: str, target: str, *, apply_patches: bool = True) -> str:
    """把一条只读指标骨架转译成目标库可执行的 SQL。

    ``apply_patches`` 默认开启三项精度补丁；关闭只用于诊断对比，
    不改变原始骨架本身。
    """
    resolved = _require_target(target)
    if not isinstance(sql, str) or not sql.strip():
        raise TranspileError(
            "待转译的指标骨架为空",
            position=(1, 1),
            hint="请先载入指标定义（.sql）并渲染口径占位符",
        )

    try:
        expression = sqlglot.parse_one(sql)
    except sqlglot.errors.ParseError as exc:
        first = (exc.errors or [{}])[0]
        raise TranspileError(
            f"指标骨架解析失败：{first.get('description', str(exc))}",
            position=(int(first.get("line", 1) or 1), int(first.get("col", 1) or 1)),
            hint="该语句不支持跨库执行：请修正骨架语法后重试，不静默改写语义",
        ) from exc

    if expression is None:
        raise TranspileError(
            "指标骨架不含可执行语句", position=(1, 1), hint="请提供 SELECT / WITH 只读骨架"
        )
    if not isinstance(expression, _READ_ONLY_ROOTS):
        keyword = _first_write_keyword(sql)
        raise TranspileError(
            f"该语句不支持跨库执行：只读旁路仅接受 SELECT / WITH，实际为 {type(expression).__name__}",
            position=_position_of(sql, keyword),
            hint="写语句请走院内任务系统出站接口；对拍取数不得改动只读视图",
        )

    _strip_catalog(expression)
    _strip_timezone_types(expression)
    if apply_patches:
        apply_precision_patches_to_expr(expression, resolved)

    return expression.sql(dialect=SQLGLOT_DIALECTS[resolved])
