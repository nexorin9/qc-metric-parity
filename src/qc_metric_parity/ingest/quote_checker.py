"""引句逐字切片比对：对不上即丢弃该条归因。

模型幻觉最常见的形态是「引用了看起来像条款但原文没有的句子」。
落库前按 ``text[offset:offset + len(quote)]`` 逐字比对，命中才算数。

边界处理：偏移越界、空引句、空白差异一律丢弃；全半角差异仅在显式开启
``normalize_width`` 时按 NFKC 规范化后比对，并保留规范化痕迹供审计。
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from ..common.errors import ERROR_CATALOG

HIT = "hit"
WIDTH_NORMALIZED_HIT = "width_normalized_hit"
OUT_OF_RANGE = "out_of_range"
EMPTY_QUOTE = "empty_quote"
WHITESPACE_DIFF = "whitespace_diff"
WIDTH_DIFF = "width_diff"
MISMATCH = "mismatch"

_DROP_REASONS = (OUT_OF_RANGE, EMPTY_QUOTE, WHITESPACE_DIFF, WIDTH_DIFF, MISMATCH)


@dataclass(frozen=True)
class CheckResult:
    """一条引句的比对结果。"""

    ok: bool
    reason: str
    code: str | None
    normalized: bool
    trace: tuple[str, ...]
    quote: str
    offset: int
    actual: str

    @property
    def dropped(self) -> bool:
        return not self.ok

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "reason": self.reason,
            "code": self.code,
            "normalized": self.normalized,
            "trace": list(self.trace),
            "quote": self.quote,
            "offset": self.offset,
            "actual": self.actual,
        }


def _failed(reason: str, quote: str, offset: int, actual: str, trace: tuple[str, ...]) -> CheckResult:
    return CheckResult(
        ok=False,
        reason=reason,
        code="E_QUOTE_MISMATCH",
        normalized=False,
        trace=trace,
        quote=quote,
        offset=offset,
        actual=actual,
    )


def check_quote(
    text: str,
    quote: str,
    offset: int,
    normalize_width: bool = False,
) -> CheckResult:
    """按偏移在原文中逐字切片比对引句。

    ``normalize_width=True`` 时，逐字比对不通过后再做 NFKC 规范化比对；
    规范化命中属于「有痕迹的放行」，trace 中记录 ``nfkc_normalized``。
    """
    trace: list[str] = ["verbatim_check"]
    if not isinstance(quote, str) or not quote:
        trace.append(EMPTY_QUOTE)
        return _failed(EMPTY_QUOTE, quote or "", offset, "", tuple(trace))
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        trace.append(OUT_OF_RANGE)
        return _failed(OUT_OF_RANGE, quote, offset, "", tuple(trace))
    if offset + len(quote) > len(text):
        trace.append(OUT_OF_RANGE)
        return _failed(OUT_OF_RANGE, quote, offset, "", tuple(trace))

    actual = text[offset : offset + len(quote)]
    if actual == quote:
        trace.append(HIT)
        return CheckResult(True, HIT, None, False, tuple(trace), quote, offset, actual)

    trace.append("verbatim_mismatch")
    if " ".join(actual.split()) == " ".join(quote.split()):
        trace.append(WHITESPACE_DIFF)
        return _failed(WHITESPACE_DIFF, quote, offset, actual, tuple(trace))

    if normalize_width:
        actual_n = unicodedata.normalize("NFKC", actual)
        quote_n = unicodedata.normalize("NFKC", quote)
        trace.append("nfkc_normalized")
        if actual_n == quote_n:
            trace.append(WIDTH_NORMALIZED_HIT)
            return CheckResult(
                True, WIDTH_NORMALIZED_HIT, None, True, tuple(trace), quote, offset, actual
            )
        trace.append(WIDTH_DIFF)
        return _failed(WIDTH_DIFF, quote, offset, actual, tuple(trace))

    trace.append(MISMATCH)
    return _failed(MISMATCH, quote, offset, actual, tuple(trace))


@dataclass
class BatchStats:
    """一批引句比对的统计：候选 / 命中 / 丢弃 / 丢弃原因分布。"""

    candidates: int = 0
    hits: int = 0
    drops: int = 0
    reasons: dict[str, int] = field(default_factory=dict)
    dropped: list[dict[str, Any]] = field(default_factory=list)

    def note(self, item: Mapping[str, Any], result: CheckResult) -> None:
        self.candidates += 1
        self.reasons[result.reason] = self.reasons.get(result.reason, 0) + 1
        if result.ok:
            self.hits += 1
        else:
            self.drops += 1
            self.dropped.append(
                {
                    "dimension": item.get("dimension"),
                    "value": item.get("value"),
                    "quote": result.quote,
                    "offset": result.offset,
                    "reason": result.reason,
                    "code": result.code,
                    "hint": ERROR_CATALOG.get(result.code or "", ""),
                }
            )

    def as_dict(self) -> dict[str, Any]:
        return {
            "candidates": self.candidates,
            "hits": self.hits,
            "drops": self.drops,
            "reason_distribution": dict(sorted(self.reasons.items())),
        }


def check_batch(
    items: Iterable[Mapping[str, Any]],
    text: str,
    *,
    normalize_width: bool = False,
) -> BatchStats:
    """批量比对：单条不命中不阻断整批，逐条计入丢弃原因分布。"""
    stats = BatchStats()
    for item in items:
        result = check_quote(
            text,
            str(item.get("quote") or ""),
            item.get("offset") if isinstance(item.get("offset"), int) else -1,
            normalize_width=normalize_width,
        )
        stats.note(item, result)
    return stats
