"""口径段落 → 7 维候选的模型映射（批量、单条失败不阻断）。

模型只负责句式不封闭的那部分映射；输出是**候选草稿**，不自动落库、不自动生效。
每条候选必须带原文引句与偏移，且经逐字切片比对通过；维度域外整条失败并计数，
缺少 quote / offset 的候选直接丢弃。提示词与模型版本写入批次元数据供审计复现。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from ..common.errors import ERROR_CATALOG, QcMetricParityError
from ..gateway.model_gateway import ModelGateway
from .quote_checker import check_quote
from .schema_guard import (
    EVIDENCE_DROP,
    ValidationContext,
    candidate_schema,
    validate_candidate,
)
from .sectioner import Section

CANDIDATE_SCHEMA: dict[str, Any] = candidate_schema()


@dataclass(frozen=True)
class MappingBatch:
    """一批段落的映射结果：有效候选、丢弃项与各类计数。"""

    candidates: list[dict[str, Any]]
    dropped: list[dict[str, Any]]
    schema_fail_count: int
    drop_count: int
    section_count: int
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def total_processed(self) -> int:
        return len(self.candidates) + len(self.dropped)


def _messages_for(section: Section, section_id: str, prompt_version: str) -> list[dict[str, str]]:
    """组装一次段落映射请求；提示词版本写入系统消息，便于事后复现。"""
    return [
        {
            "role": "system",
            "content": (
                f"质控口径映射器（提示词版本 {prompt_version}）。"
                "把小节映射到 7 维固定标签集，输出 JSON 候选数组；"
                "每条候选含 dimension/value/quote/offset/confidence/reason，"
                "quote 必须是原文逐字片段，offset 为其在整篇原文中的解码后字符位置。"
            ),
        },
        {
            "role": "user",
            "content": f"小节编号 {section_id}\n标题：{section.title}\n正文：{section.body}",
        },
    ]


def map_sections(
    sections: Iterable[Section],
    gateway: ModelGateway,
    *,
    text: str,
    prompt_version: str,
    model_version: str | None = None,
    context: ValidationContext | None = None,
) -> MappingBatch:
    """批量把小节映射为候选；单条失败记入统计，不影响其余段落。"""
    version = model_version or str(getattr(getattr(gateway, "config", None), "model_name", "unknown"))
    ctx = context or ValidationContext(prompt_version=prompt_version, model_version=version)
    section_list: Sequence[Section] = list(sections)
    candidates: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    schema_fail_count = 0
    drop_count = 0
    gateway_fail_count = 0
    section_failures: list[dict[str, str]] = []
    gateway_audits: list[dict[str, Any]] = []

    for index, section in enumerate(section_list):
        section_id = f"S{index:03d}"
        messages = _messages_for(section, section_id, prompt_version)
        try:
            response = gateway.complete_structured(messages, CANDIDATE_SCHEMA)
        except QcMetricParityError as exc:
            section_failures.append(
                {
                    "section_id": section_id,
                    "code": exc.code,
                    "message": exc.message,
                    "hint": exc.hint,
                }
            )
            if exc.code == "E_SCHEMA_INVALID":
                schema_fail_count += 1
            else:
                gateway_fail_count += 1
            continue

        gateway_audits.append(response.audit.as_audit_dict())
        for raw in response.candidates:
            validation = validate_candidate(raw, context=ctx)
            if not validation.valid:
                if validation.category == EVIDENCE_DROP:
                    drop_count += 1
                else:
                    schema_fail_count += 1
                dropped.append(
                    {
                        "section_id": section_id,
                        "candidate": raw,
                        "reason": validation.reason,
                        "code": validation.code,
                        "hint": validation.hint,
                    }
                )
                continue

            candidate = dict(validation.candidate or {})
            quote = str(candidate.get("quote") or "")
            offset = int(candidate.get("offset", -1))
            checked = check_quote(text, quote, offset)
            if not checked.ok:
                drop_count += 1
                dropped.append(
                    {
                        "section_id": section_id,
                        "candidate": candidate,
                        "reason": checked.reason,
                        "code": checked.code,
                        "hint": ERROR_CATALOG.get(checked.code or "", ""),
                    }
                )
                continue

            candidate.update(
                {
                    "section_id": section_id,
                    "section_title": section.title,
                    "prompt_version": prompt_version,
                    "model_version": version,
                    "quote_check_trace": list(checked.trace),
                }
            )
            candidates.append(candidate)

    metadata = {
        "prompt_version": prompt_version,
        "model_version": version,
        "context": ctx.as_dict(),
        "section_count": len(section_list),
        "section_failures": section_failures,
        "gateway_fail_count": gateway_fail_count,
        "gateway_audits": gateway_audits,
        "counts": {
            "candidates": len(candidates),
            "dropped": drop_count,
            "schema_fail": schema_fail_count,
            "gateway_fail": gateway_fail_count,
        },
    }
    return MappingBatch(
        candidates=candidates,
        dropped=dropped,
        schema_fail_count=schema_fail_count,
        drop_count=drop_count,
        section_count=len(section_list),
        metadata=metadata,
    )
