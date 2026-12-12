"""结构化输出的两层校验：JSON Schema + 7 维封闭值域。

模型输出只是**候选草稿**。两层都通过才算有效候选：

1. 第一层校验字段类型与必填项（dimension / value / quote / offset / confidence / reason）；
2. 第二层校验 dimension 必须落在 7 维封闭标签集内。

域外取值一律**整条候选失败**，不做「就近归类」——静默修正会让口径依据失真。
缺少 quote 或 offset 的候选没有出处，直接丢弃并计数。提示词与模型版本随校验上下文
一起保存，便于事后按当时的提示词复现。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from ..caliber.dimensions import DIMENSION_KEYS
from ..common.errors import ERROR_CATALOG, SchemaError

CANDIDATE_FIELDS: tuple[str, ...] = (
    "dimension",
    "value",
    "quote",
    "offset",
    "confidence",
    "reason",
)

#: 校验结果分类：``schema_fail`` 计入 schema 失败数，``evidence_drop`` 计入丢弃数。
SCHEMA_FAIL = "schema_fail"
EVIDENCE_DROP = "evidence_drop"
OK = "ok"

_TYPE_CHECKS: dict[str, Any] = {
    "object": lambda value: isinstance(value, dict),
    "array": lambda value: isinstance(value, list),
    "string": lambda value: isinstance(value, str),
    "integer": lambda value: isinstance(value, int) and not isinstance(value, bool),
    "number": lambda value: isinstance(value, (int, float)) and not isinstance(value, bool),
    "boolean": lambda value: isinstance(value, bool),
    "null": lambda value: value is None,
}


def candidate_schema() -> dict[str, Any]:
    """生成候选对象的 JSON Schema（维度枚举直接取自封闭标签集）。"""
    return {
        "type": "object",
        "required": list(CANDIDATE_FIELDS),
        "additionalProperties": True,
        "properties": {
            "dimension": {"type": "string", "enum": list(DIMENSION_KEYS)},
            "value": {"type": "string", "minLength": 1},
            "quote": {"type": "string", "minLength": 1},
            "offset": {"type": "integer", "minimum": 0},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "reason": {"type": "string", "minLength": 1},
        },
    }


def validate_json_schema(instance: Any, schema: Mapping[str, Any], path: str = "$") -> list[str]:
    """轻量 JSON Schema 校验，返回全部错误描述（空列表表示通过）。

    只实现本产品需要的 constraint 子集（type / enum / required / properties /
    items / minimum / maximum / minLength / maxLength / additionalProperties /
    anyOf），不引入额外运行时依赖。
    """
    errors: list[str] = []
    expected = schema.get("type")
    if expected is not None:
        check = _TYPE_CHECKS.get(str(expected))
        if check is None:
            errors.append(f"{path}: 未知的 schema 类型 {expected!r}")
        elif not check(instance):
            errors.append(
                f"{path}: 类型不符，期望 {expected}，实际 {type(instance).__name__}"
            )
            return errors

    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: 取值 {instance!r} 不在枚举 {list(schema['enum'])} 内")

    if isinstance(instance, dict):
        for key in schema.get("required", []):
            if key not in instance:
                errors.append(f"{path}: 缺少必填字段 {key!r}")
        properties = schema.get("properties", {})
        for key, value in instance.items():
            if key in properties:
                errors.extend(validate_json_schema(value, properties[key], f"{path}.{key}"))
        if schema.get("additionalProperties") is False:
            extras = [key for key in instance if key not in properties]
            for key in extras:
                errors.append(f"{path}: 不允许的额外字段 {key!r}")
    elif isinstance(instance, list) and "items" in schema:
        for index, value in enumerate(instance):
            errors.extend(validate_json_schema(value, schema["items"], f"{path}[{index}]"))

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: {instance} 小于最小值 {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{path}: {instance} 大于最大值 {schema['maximum']}")
    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{path}: 字符串长度不足 {schema['minLength']}")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errors.append(f"{path}: 字符串长度超过 {schema['maxLength']}")

    if "anyOf" in schema and not any(
        not validate_json_schema(instance, sub, path) for sub in schema["anyOf"]
    ):
        errors.append(f"{path}: 不满足 anyOf 中的任一分支")
    return errors


def unwrap_candidates(data: Any) -> list[dict[str, Any]]:
    """把网关返回的多种载体统一成候选列表，不修改原始内容。"""
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        if isinstance(data.get("candidates"), list):
            return [item for item in data["candidates"] if isinstance(item, dict)]
        if any(key in data for key in CANDIDATE_FIELDS):
            return [data]
    return []


def ensure_dimension_domain(data: Any) -> None:
    """第二层：所有候选的 dimension 必须在 7 维封闭标签集内。

    域外维度直接抛 ``E_SCHEMA_INVALID``；不做任何字符串相似度或就近归类。
    """
    for candidate in unwrap_candidates(data):
        dimension = candidate.get("dimension")
        if dimension not in DIMENSION_KEYS:
            raise SchemaError(
                f"维度 {dimension!r} 不在 7 维封闭标签集内",
                code="E_SCHEMA_INVALID",
                hint="域外维度整条候选判失败；请改用 7 维标签集中的维度键，不做就近归类",
            )


@dataclass(frozen=True)
class ValidationContext:
    """校验上下文：提示词与模型版本进审计，事后可按当时版本复现。"""

    prompt_version: str = "unknown"
    model_version: str = "unknown"
    schema_version: str = "v1"

    def as_dict(self) -> dict[str, str]:
        return {
            "prompt_version": self.prompt_version,
            "model_version": self.model_version,
            "schema_version": self.schema_version,
        }


@dataclass(frozen=True)
class CandidateValidation:
    """单条候选的校验结果。"""

    valid: bool
    category: str
    reason: str
    candidate: dict[str, Any] | None
    code: str | None
    hint: str
    context: ValidationContext

    def as_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "category": self.category,
            "reason": self.reason,
            "code": self.code,
            "hint": self.hint,
            **self.context.as_dict(),
        }


@dataclass
class ValidationReport:
    """一批候选的校验统计：域外/类型错计入 schema 失败，缺证据计入丢弃。"""

    total: int = 0
    valid_count: int = 0
    schema_fail_count: int = 0
    dropped_count: int = 0
    reasons: dict[str, int] = field(default_factory=dict)
    valid_candidates: list[dict[str, Any]] = field(default_factory=list)
    failures: list[CandidateValidation] = field(default_factory=list)

    def note(self, result: CandidateValidation) -> None:
        self.total += 1
        self.reasons[result.reason] = self.reasons.get(result.reason, 0) + 1
        if result.category == OK:
            self.valid_count += 1
            if result.candidate is not None:
                self.valid_candidates.append(result.candidate)
        elif result.category == EVIDENCE_DROP:
            self.dropped_count += 1
            self.failures.append(result)
        else:
            self.schema_fail_count += 1
            self.failures.append(result)

    def as_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "valid": self.valid_count,
            "schema_fail": self.schema_fail_count,
            "dropped": self.dropped_count,
            "reason_distribution": dict(sorted(self.reasons.items())),
        }


def validate_candidate(
    candidate: Any,
    *,
    context: ValidationContext | None = None,
    schema: Mapping[str, Any] | None = None,
) -> CandidateValidation:
    """校验一条候选：先结构、后值域，两层都过才有效。"""
    ctx = context or ValidationContext()
    active_schema = schema if schema is not None else candidate_schema()

    if not isinstance(candidate, dict):
        return CandidateValidation(
            False,
            SCHEMA_FAIL,
            "type_mismatch",
            None,
            "E_SCHEMA_INVALID",
            "候选必须是 JSON 对象；类型不符直接失败，不做转换",
            ctx,
        )

    errors = validate_json_schema(candidate, active_schema)
    if errors:
        joined = "；".join(errors)
        if "quote" in joined and "缺少必填字段" in joined:
            category, reason = EVIDENCE_DROP, "missing_quote"
        elif "offset" in joined and "缺少必填字段" in joined:
            category, reason = EVIDENCE_DROP, "missing_offset"
        elif candidate.get("quote") == "":
            category, reason = EVIDENCE_DROP, "empty_quote"
        elif "类型不符" in joined:
            category, reason = SCHEMA_FAIL, "type_mismatch"
        elif "dimension" in joined and "不在枚举" in joined:
            category, reason = SCHEMA_FAIL, "dimension_out_of_domain"
        else:
            category, reason = SCHEMA_FAIL, "schema_invalid"
        hint = (
            "维度必须落在 7 维封闭标签集内；域外整条候选失败，不做就近归类"
            if reason == "dimension_out_of_domain"
            else f"{ERROR_CATALOG['E_SCHEMA_INVALID']}；{joined}"
        )
        return CandidateValidation(
            False,
            category,
            reason,
            candidate,
            "E_SCHEMA_INVALID",
            hint,
            ctx,
        )

    dimension = candidate.get("dimension")
    if dimension not in DIMENSION_KEYS:
        return CandidateValidation(
            False,
            SCHEMA_FAIL,
            "dimension_out_of_domain",
            candidate,
            "E_SCHEMA_INVALID",
            "维度必须落在 7 维封闭标签集内；域外整条候选失败，不做就近归类",
            ctx,
        )

    return CandidateValidation(True, OK, "ok", candidate, None, "", ctx)


def validate_batch(
    candidates: Iterable[Any],
    *,
    context: ValidationContext | None = None,
    schema: Mapping[str, Any] | None = None,
) -> ValidationReport:
    """批量校验，单条失败不阻断整批，失败与丢弃分别计数。"""
    report = ValidationReport()
    for candidate in candidates:
        report.note(validate_candidate(candidate, context=context, schema=schema))
    return report
