"""目标库精度补丁：数值精度、空值语义与正则捕获组下标。

口径差异里有相当一部分并不是业务口径不同，而是两套库对**同一份数据**的
数值精度 / 空值 / 正则语义处理不一致造成的假差异。本模块把三项语义对齐
集中到**转译层**：原始指标骨架一行不改（入库留痕的是原文），只有送到目标库
执行的那一份 SQL 会被改写。

三项补丁：

* ``NUMERIC`` / 裸 ``DECIMAL`` → ``DECIMAL(38, 9)``（裸 ``DECIMAL`` 默认只有 3 位
  小数，会静默截断）；
* 空串 ``''`` → ``NULL``（医院口径里「空串」与「未填」含义不同，两侧必须统一）；
* ``REGEXP_EXTRACT`` 捕获组下标按目标库语义修正（DuckDB / Oracle 的下标 0 表示
  整段匹配；PostgreSQL 的数组下标从 1 起，捕获组下标要 +1）。

所有函数都接受字符串并返回**新的**字符串，不修改传入对象，可安全重复调用。
"""

from __future__ import annotations

import sqlglot
from sqlglot import exp

#: 产品目标库名 → sqlglot 方言名（sqlglot 认 ``postgres``，不认 ``postgresql``）。
SQLGLOT_DIALECTS: dict[str, str] = {
    "oracle": "oracle",
    "postgresql": "postgres",
    "postgres": "postgres",
    "duckdb": "duckdb",
}

#: 空串统一改写成的文案（导出与界面共用）。
EMPTY_STRING_REPLACEMENT = "NULL"


def _dialect(target: str | None) -> str | None:
    return SQLGLOT_DIALECTS.get(target) if target else None


def _parse(sql: str) -> exp.Expression:
    """用通用方言解析：保留 ``NUMERIC`` / 裸 ``DECIMAL`` 的原始形态。"""
    expression = sqlglot.parse_one(sql)
    if expression is None:
        raise ValueError("待补丁的 SQL 为空")
    return expression


def _render(expression: exp.Expression, target: str | None) -> str:
    return expression.sql(dialect=_dialect(target))


# --------------------------------------------------------------------- 补丁一
def _patch_numeric_expr(expression: exp.Expression) -> None:
    """把 ``NUMERIC`` / 任意 ``DECIMAL`` 统一到 ``DECIMAL(38, 9)``。"""
    for node in list(expression.walk()):
        if not isinstance(node, exp.DataType):
            continue
        # sqlglot 把 NUMERIC 归一到 DECIMAL，故两类都落在 DECIMAL 上。
        if node.this != exp.DataType.Type.DECIMAL:
            continue
        node.set("this", exp.DataType.Type.DECIMAL)
        node.set(
            "expressions",
            [
                exp.DataTypeParam(this=exp.Literal.number(38)),
                exp.DataTypeParam(this=exp.Literal.number(9)),
            ],
        )
        node.set("nested", False)


def patch_numeric(sql: str, *, target: str | None = None) -> str:
    """数值补丁：``NUMERIC`` / 裸 ``DECIMAL`` → ``DECIMAL(38, 9)``。"""
    expression = _parse(sql)
    _patch_numeric_expr(expression)
    return _render(expression, target)


# --------------------------------------------------------------------- 补丁二
def _patch_empty_string_expr(expression: exp.Expression) -> None:
    """空串字面量 → ``NULL``；AST 改写保证 ``'it''s'`` 这类转义不被误伤。"""
    for node in list(expression.walk()):
        if isinstance(node, exp.Literal) and node.args.get("is_string") and node.this == "":
            node.replace(exp.Null())


def patch_empty_string_null(sql: str, *, target: str | None = None) -> str:
    """空值补丁：空串 ``''`` → ``NULL``（两侧语义一致，不折叠真实取值）。"""
    expression = _parse(sql)
    _patch_empty_string_expr(expression)
    return _render(expression, target)


# --------------------------------------------------------------------- 补丁三
def regexp_group_index(target: str, group: int) -> int:
    """按目标库修正捕获组下标。

    DuckDB / Oracle：0 = 整段匹配，1 = 第一个捕获组，下标原样保留。
    PostgreSQL：``regexp_match`` 返回数组，下标从 1 起，捕获组下标 +1。
    """
    if target in ("postgresql", "postgres"):
        return group + 1
    return group


def _group_number(node: exp.Expression | None) -> int:
    """从 ``REGEXP_EXTRACT`` 的 group 实参取整数下标；缺省按 0（整段）处理。"""
    if node is None:
        return 0
    try:
        return int(node.this)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def _patch_regexp_expr(expression: exp.Expression, target: str | None) -> None:
    """正则补丁：按目标库方言重写 ``REGEXP_EXTRACT`` 的函数名与下标。"""
    for node in list(expression.walk()):
        if not isinstance(node, exp.RegexpExtract):
            continue
        source = node.this.copy()
        pattern = node.expression.copy()
        # 通用方言把第 3 个实参放到 position，duckdb 方言放到 group；
        # 两者都是骨架声明的捕获组下标，统一按 group 语义处理。
        group_node = node.args.get("group") or node.args.get("position")
        group = _group_number(group_node)

        if target == "oracle":
            # REGEXP_SUBSTR(源, 模式, 起始位置, 第几次出现, 子表达式序号)
            replacement: exp.Expression = exp.Anonymous(
                this="REGEXP_SUBSTR",
                expressions=[
                    source,
                    pattern,
                    exp.Literal.number(1),
                    exp.Literal.number(1),
                    exp.Literal.number(regexp_group_index("oracle", group)),
                ],
            )
        elif target in ("postgresql", "postgres"):
            # (REGEXP_MATCH(源, 模式))[下标]。sqlglot 的 postgres 生成器会把
            # 括号下标按数组语义再 +1，这里传骨架原有的捕获组下标即可。
            inner = exp.Anonymous(this="REGEXP_MATCH", expressions=[source, pattern])
            replacement = exp.Bracket(
                this=exp.Paren(this=inner),
                expressions=[exp.Literal.number(group)],
            )
        else:
            # 本机靶场等未指定目标时，只显式写回下标，不换函数名。
            replacement = exp.RegexpExtract(
                this=source,
                expression=pattern,
                group=exp.Literal.number(group),
                null_if_pos_overflow=True,
            )
        node.replace(replacement)


def patch_regexp_extract(sql: str, *, target: str | None = None) -> str:
    """正则补丁：``REGEXP_EXTRACT`` 捕获组下标按目标库方言修正。"""
    expression = _parse(sql)
    _patch_regexp_expr(expression, target)
    return _render(expression, target)


def apply_precision_patches_to_expr(expression: exp.Expression, target: str) -> None:
    """在已有 AST 上就地施加三项补丁（转译层调用，避免二次解析）。"""
    _patch_numeric_expr(expression)
    _patch_empty_string_expr(expression)
    _patch_regexp_expr(expression, target)


def apply_precision_patches(sql: str, target: str) -> str:
    """对外入口：在转译层对 SQL 文本施加三项补丁，返回新文本。"""
    expression = _parse(sql)
    apply_precision_patches_to_expr(expression, target)
    return _render(expression, target)
