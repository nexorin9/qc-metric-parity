"""归因证据：口径维度 → 原文引句 + 字符偏移 + 编码校验层级。

归因要回答两个问题：

1. **差在哪一维** —— 由口径消融定位（见 ``rules.md`` 的消融归因算子）
2. **依据哪句话** —— 到口径说明文档里把那句原话找出来，并记住它在原文中的字符偏移

引句必须**逐字来自原文**：偏移处切片对不上即丢弃该条归因，绝不静默写入。
"""

from __future__ import annotations

from dataclasses import dataclass

from ..caliber.dimensions import DIMENSION_LABELS
from ..ingest.label_normalizer import LabelNormalizer
from ..ingest.sectioner import Section, first_sentence, split_sentences, verify_quote

# R2 的三层编码校验，按优先级排列（命中即取第一个）
CODING_LAYERS: tuple[str, ...] = ("结构校验", "字典映射校验", "业务校验")


@dataclass(frozen=True)
class AttributionEvidence:
    """一条归因的证据。"""

    dimensions: tuple[str, ...]
    quote: str | None
    offset: int | None
    layer: str
    matched: bool

    @property
    def dimension_labels(self) -> str:
        return "、".join(DIMENSION_LABELS.get(key, key) for key in self.dimensions)


def find_caliber_section(
    sections: list[Section], normalizer: LabelNormalizer, dimension_key: str
) -> Section | None:
    """找到描述该口径维度的小节。

    先按小节标题归一（标题写成「四、排除规则」也算），找不到再退到正文关键词匹配。
    """
    label = DIMENSION_LABELS.get(dimension_key, dimension_key)
    for section in sections:
        if not section.title:
            continue
        if normalizer.normalize(section.title) == dimension_key:
            return section
    for section in sections:
        if label in section.body:
            return section
    return None


def find_caliber_quote(
    text: str,
    sections: list[Section],
    normalizer: LabelNormalizer,
    dimension_key: str,
) -> tuple[str | None, int | None]:
    """在口径说明里找出描述该口径维度的那句话。

    找不到就返回 ``(None, None)`` —— **不编造引句**。
    """
    section = find_caliber_section(sections, normalizer, dimension_key)
    if section is None:
        return None, None

    sentence = first_sentence(text, section)
    if sentence is not None:
        quote, offset = sentence
        if verify_quote(text, quote, offset):
            return quote, offset

    label = DIMENSION_LABELS.get(dimension_key, dimension_key)
    for quote, offset in split_sentences(text, section.body_start, section.body_end):
        if label in quote and verify_quote(text, quote, offset):
            return quote, offset
    return None, None


def detect_coding_layer(text: str | None) -> str:
    """识别命中的编码校验层级（R2）；命中多层时取优先级最高的一层。"""
    if not text:
        return ""
    for layer in CODING_LAYERS:
        if layer in text:
            return layer
    return ""


def build_evidence(
    text: str,
    sections: list[Section],
    normalizer: LabelNormalizer,
    dimension_keys: tuple[str, ...] | list[str],
) -> AttributionEvidence:
    """为一条归因组装证据：引句取自**主维度**（归因维度集合的第一个）。

    归因层级取自主维度所在**小节**的正文：引句负责「这条差异依据哪句口径」，
    层级负责「这条口径涉及哪一层编码校验」，两者是不同的事，取的范围也不同。
    """
    keys = tuple(dimension_keys)
    if not keys:
        return AttributionEvidence((), None, None, "", False)

    primary = keys[0]
    quote, offset = find_caliber_quote(text, sections, normalizer, primary)
    if quote is None:
        return AttributionEvidence(keys, None, None, "", False)

    section = find_caliber_section(sections, normalizer, primary)
    layer = detect_coding_layer(section.body) if section is not None else ""
    return AttributionEvidence(
        dimensions=keys,
        quote=quote,
        offset=offset,
        layer=layer,
        matched=True,
    )
