"""模型不可达降级：差异是事实，归因草稿不是事实。

模型超时 / 4xx / 5xx / 解析失败 / schema 校验失败耗尽重试后进入降级：
差异清单本身仍是确定性事实，照常可逐条确认与提交；归因列显示固定文案
「模型不可达，本批归因待人工补」。

硬禁止（本模块不导入提交器与状态机，从结构上保证）：

* 不自动填归因（``attribution_rows`` 永远为空元组）；
* 不自动指定责任人（``owner_dept`` 永远为 ``None``）；
* 不自动提交（``submitted`` 永远为 ``False``）；
* 不在无人工确认下推进状态（``state`` 只是原样透传的快照）。

降级状态在导出里显式可见：每行带降级标记与原因，不是藏在日志里。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping

from ..common.errors import ERROR_CATALOG

AuditCallback = Callable[[dict[str, Any]], None]

DEGRADED_ATTRIBUTION = "模型不可达，本批归因待人工补"

#: 失败原因码（与 common/errors.py 的模型错误码一致）。
MODEL_FAILURE_CODES: tuple[str, ...] = (
    "E_MODEL_TIMEOUT",
    "E_MODEL_4XX",
    "E_MODEL_5XX",
    "E_MODEL_UNPARSEABLE",
    "E_SCHEMA_INVALID",
    "E_MODEL_UNREACHABLE",
)


def classify_model_failure(error: Any) -> str:
    """把模型调用失败归类到稳定的原因码。"""
    code = getattr(error, "code", None)
    if code in MODEL_FAILURE_CODES:
        return code
    status = getattr(error, "status_code", None)
    if isinstance(status, int):
        if 400 <= status < 500:
            return "E_MODEL_4XX"
        if status >= 500:
            return "E_MODEL_5XX"
    name = f"{type(error).__name__} {error}".lower()
    if "timeout" in name or "timed out" in name:
        return "E_MODEL_TIMEOUT"
    if "schema" in name:
        return "E_SCHEMA_INVALID"
    if "parse" in name or "json" in name or "unparseable" in name:
        return "E_MODEL_UNPARSEABLE"
    return "E_MODEL_UNREACHABLE"


@dataclass(frozen=True)
class DegradedBatch:
    """降级后的差异批：可确认可提交，但归因与状态都不被自动改动。"""

    rows: tuple[Any, ...]
    reason_code: str
    reason: str
    state: str
    degraded: bool = True
    confirmable: bool = True
    submittable: bool = True
    attribution_rows: tuple[Any, ...] = field(default_factory=tuple)
    owner_dept: None = None
    submitted: bool = False

    def attribution_column(self) -> str:
        """归因列统一显示文案，不由模型或代码填充具体归因。"""
        return DEGRADED_ATTRIBUTION

    def export_rows(self) -> list[dict[str, Any]]:
        """逐行导出：降级标记与原因显式可见，供《口径差异与整改归档》使用。"""
        exported: list[dict[str, Any]] = []
        for row in self.rows:
            item = dict(row) if isinstance(row, Mapping) else {"差异": row}
            item["归因"] = DEGRADED_ATTRIBUTION
            item["降级标记"] = "是"
            item["降级原因"] = f"{self.reason_code} {self.reason}"
            exported.append(item)
        return exported

    def as_export(self) -> dict[str, Any]:
        """导出外壳：降级状态、原因码、状态快照与逐行数据。"""
        return {
            "degraded": self.degraded,
            "reason_code": self.reason_code,
            "reason": self.reason,
            "attribution_column": DEGRADED_ATTRIBUTION,
            "confirmable": self.confirmable,
            "submittable": self.submittable,
            "state": self.state,
            "owner_dept": self.owner_dept,
            "submitted": self.submitted,
            "rows": self.export_rows(),
        }


def degrade_batch(
    rows: Iterable[Any],
    *,
    failure: Any | None = None,
    reason_code: str | None = None,
    reason: str | None = None,
    state: str = "待确认",
    audit: AuditCallback | None = None,
) -> DegradedBatch:
    """产生降级批：只标注降级，不写归因、不指派、不提交、不推进状态。"""
    if reason_code is not None:
        resolved_code = reason_code
    elif failure is not None:
        resolved_code = classify_model_failure(failure)
    else:
        resolved_code = "E_MODEL_UNREACHABLE"
    resolved_reason = reason or ERROR_CATALOG.get(resolved_code, "模型调用失败")
    batch = DegradedBatch(
        rows=tuple(rows),
        reason_code=resolved_code,
        reason=resolved_reason,
        state=state,
    )
    if audit is not None:
        audit(
            {
                "event": "model.degraded",
                "reason_code": resolved_code,
                "reason": resolved_reason,
                "row_count": len(batch.rows),
                "attribution_rows": 0,
                "state": state,
                "auto_submitted": False,
                "auto_owner_assigned": False,
            }
        )
    return batch
