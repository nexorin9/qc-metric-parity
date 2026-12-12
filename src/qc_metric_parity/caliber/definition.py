"""指标骨架解析与口径占位符渲染。

一条指标定义 = 一份 SQL 骨架（含占位符） + 一份 JSON 元数据（两套口径取值向量）。

SQL 骨架里不写任何口径相关的具体取值，取值一律以占位符出现：

* ``{{caliber.<维度键>}}`` —— 由口径取值向量填充（7 维封闭标签集）
* ``{{metric.<字段>}}``    —— 由指标元数据填充（如统计期间）

渲染时**占位符没有取值就直接报错**，不渲染成空串 —— 空串会让 SQL 悄悄跑出
一个看似合理的结果，比报错更危险。

机制来源：参考实现里「映射表解析（``old=new`` → dict，非法项直接 ``raise``）」
那套做法；本模块把载体从「库表重命名映射」换成「口径取值向量」，
但「解析阶段就把非法项挑出来」的行为保持一致。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from ..common.errors import CaliberError
from .dimensions import validate_vector

PLACEHOLDER_RE = re.compile(r"\{\{\s*(caliber|metric)\.([A-Za-z0-9_]+)\s*\}\}")


@dataclass(frozen=True)
class MetricDefinition:
    """一条指标定义（元数据 + 骨架 + 两套口径向量）。"""

    metric_code: str
    metric_name: str
    period_type: str
    period: str
    caliber_version: str
    platform_caliber_version: str
    scope: str
    dimensions: dict[str, str]
    caliber_dimension_of: dict[str, str | None]
    platform_column_aliases: dict[str, str]
    caliber_vectors: dict[str, dict[str, str]]
    sql_text: str
    source_path: Path = field(default=Path("."))

    @property
    def metric_fields(self) -> dict[str, str]:
        """可被 ``{{metric.*}}`` 引用的指标元数据。"""
        return {
            "period": self.period,
            "period_type": self.period_type,
            "metric_code": self.metric_code,
            "metric_name": self.metric_name,
            "scope": self.scope,
        }

    def vector(self, caliber_name: str) -> dict[str, str]:
        """取一套口径向量（如「院方口径」/「平台口径」）。"""
        if caliber_name not in self.caliber_vectors:
            raise CaliberError(
                f"未定义口径「{caliber_name}」；已定义 {sorted(self.caliber_vectors)}",
                code="E_CALIBER_MISSING_VALUE",
            )
        return dict(self.caliber_vectors[caliber_name])

    def dimension_label(self, dimension_key: str) -> str:
        return self.dimensions.get(dimension_key, dimension_key)


def load_definition(sql_path: str | Path, json_path: str | Path | None = None) -> MetricDefinition:
    """读取一条指标定义。

    ``sql_path`` 指向指标骨架；``json_path`` 缺省取同名 ``.json``。
    """
    sql_path = Path(sql_path)
    if not sql_path.is_file():
        raise CaliberError(
            f"指标骨架不存在：{sql_path}",
            code="E_CALIBER_MISSING_VALUE",
            hint="请用 --metric 指定真实的 .sql 文件路径",
        )
    json_path = Path(json_path) if json_path else sql_path.with_suffix(".json")
    if not json_path.is_file():
        raise CaliberError(
            f"指标元数据不存在：{json_path}",
            code="E_CALIBER_MISSING_VALUE",
            hint="指标骨架需与同名 .json（口径取值向量）配对使用",
        )

    try:
        meta = json.loads(json_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CaliberError(
            f"指标元数据不是合法 JSON：{json_path}（{exc}）",
            code="E_CALIBER_MISSING_VALUE",
        ) from exc

    sql_file = meta.get("sql_file")
    if sql_file:
        candidate = json_path.parent / sql_file
        if candidate.is_file():
            sql_path = candidate

    sql_text = sql_path.read_text(encoding="utf-8")

    caliber_vectors = meta.get("caliber_vectors") or {}
    if not caliber_vectors:
        raise CaliberError(
            "指标元数据未提供 caliber_vectors（院方口径 / 平台口径 两套取值向量）",
            code="E_CALIBER_MISSING_VALUE",
        )
    for name, vector in caliber_vectors.items():
        validate_vector(vector, context=f"口径「{name}」")

    return MetricDefinition(
        metric_code=meta.get("metric_code", ""),
        metric_name=meta.get("metric_name", ""),
        period_type=meta.get("period_type", ""),
        period=meta.get("period", ""),
        caliber_version=meta.get("caliber_version", "hospital"),
        platform_caliber_version=meta.get("platform_caliber_version", "platform"),
        scope=meta.get("scope", ""),
        dimensions=meta.get("dimensions", {}),
        caliber_dimension_of=meta.get("caliber_dimension_of", {}),
        platform_column_aliases=meta.get("platform_column_aliases", {}),
        caliber_vectors=caliber_vectors,
        sql_text=sql_text,
        source_path=sql_path,
    )


def render_sql(
    sql_text: str,
    caliber_vector: dict[str, str],
    metric_fields: dict[str, str],
    context: str = "口径向量",
) -> str:
    """把口径占位符渲染成实际取值。

    占位符无取值 → 报错；口径维度键不在 7 维标签集内 → 报错。
    """
    validate_vector(caliber_vector, context=context)
    missing: list[str] = []
    unknown: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        namespace, name = match.group(1), match.group(2)
        if namespace == "caliber":
            if name not in caliber_vector:
                missing.append(match.group(0))
                return match.group(0)
            return str(caliber_vector[name])
        if name not in metric_fields:
            missing.append(match.group(0))
            return match.group(0)
        return str(metric_fields[name])

    rendered = PLACEHOLDER_RE.sub(_replace, sql_text)

    for match in PLACEHOLDER_RE.finditer(rendered):
        if match.group(1) == "caliber" and match.group(2) not in caliber_vector:
            unknown.append(match.group(2))

    if unknown:
        raise CaliberError(
            f"指标骨架含标签集外的口径维度 {sorted(set(unknown))}",
            code="E_CALIBER_UNKNOWN_DIMENSION",
            hint="口径维度是封闭的 7 维，请修正骨架中的维度键",
        )
    if missing:
        raise CaliberError(
            f"指标骨架中的占位符没有取值：{sorted(set(missing))}",
            code="E_CALIBER_MISSING_VALUE",
            hint="请在口径向量或指标元数据中补齐对应取值",
        )
    return rendered


def placeholders_of(sql_text: str) -> list[str]:
    """列出骨架里用到的占位符（用于自检与文档）。"""
    return [match.group(0) for match in PLACEHOLDER_RE.finditer(sql_text)]
