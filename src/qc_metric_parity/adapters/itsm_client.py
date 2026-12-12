"""院内任务系统出站适配器（T16）。

这是本产品「真的改变院内业务状态」的落点：一次幂等 POST 生成《口径整改任务》并拿回执号。

规范（spec.md §7 / §11 S3）逐字段落盘并在**发送前校验**：

* ``POST {ITSM_BASE_URL}/api/v1/quality-metric-tasks``
* ``Authorization: Bearer {ITSM_TOKEN}``、``Idempotency-Key`` 头
* body 字段：``task_no / metric_code / caliber_version / period / scope /
  diff_summary{cell_count,max_abs_diff,columns[]} /
  attribution[{dimension,value,clause,quote,offset,action,confirmed}] /
  owner_dept / due_date / evidence_uri``

失败语义：

* 缺字段 → ``FieldMissingError``，**不发请求、不推进状态**
* 4xx → ``Non2xxError``（business），业务拒绝不重投
* 5xx → 指数退避重投 ≤2 次，耗尽 ``Non2xxError``（system）并提示 pending_writeback
* 超时 → ``TimeoutError``（错误码 E_TIMEOUT）
* 幂等键相同 → 返回原回执，不新建任务

``transport`` 与 ``sleep`` 均可注入：测试用本地假传输覆盖全部路径，不联网、不真睡。
凭据只从环境变量读；日志里只出现 mask_secret / mask_url 的结果。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Protocol, runtime_checkable

from ..common.config import Config, load_config, mask_secret, mask_url
from ..common.errors import (
    ConnectionError,
    FieldMissingError,
    Non2xxError,
    QcMetricParityError,
    TimeoutError as QcTimeoutError,
)
from ..common.logging import log_event

TASK_PATH = "/api/v1/quality-metric-tasks"
DEFAULT_TIMEOUT = 10.0
DEFAULT_BACKOFF = 0.01

#: body 字段顺序固定：既是对外契约，也是发送前校验清单。
BODY_FIELDS: tuple[str, ...] = (
    "task_no",
    "metric_code",
    "caliber_version",
    "period",
    "scope",
    "diff_summary",
    "attribution",
    "owner_dept",
    "due_date",
    "evidence_uri",
)
DIFF_SUMMARY_FIELDS: tuple[str, ...] = ("cell_count", "max_abs_diff", "columns")
ATTRIBUTION_FIELDS: tuple[str, ...] = (
    "dimension",
    "value",
    "clause",
    "quote",
    "offset",
    "action",
    "confirmed",
)

_TIMEOUT_TEXT = re.compile(r"timeout|timed out|read timeout|connect timeout", re.I)


@dataclass(frozen=True)
class HttpResponse:
    """传输层返回的最小响应面（测试替身只需实现这一层）。"""

    status_code: int
    body: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class Transport(Protocol):
    """HTTP 传输协议：真实实现用 requests，测试用本地假传输。"""

    def post(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        json: Mapping[str, Any],
        timeout: float,
    ) -> HttpResponse: ...


@dataclass(frozen=True)
class SubmissionResult:
    """一次成功提交的回执；同一幂等键重投返回同一个对象。"""

    task_no: str
    status_code: int
    idempotency_key: str
    attempts: int
    partial: bool = False
    items: tuple[Any, ...] = ()


class RequestsTransport:
    """真实出站传输：用 requests.Session 发 POST。"""

    def __init__(self) -> None:
        import requests

        self._session = requests.Session()

    def post(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        json: Mapping[str, Any],
        timeout: float,
    ) -> HttpResponse:
        response = self._session.post(
            url, headers=dict(headers), json=dict(json), timeout=timeout
        )
        try:
            body = response.json()
        except ValueError:
            body = {"raw": response.text}
        return HttpResponse(status_code=response.status_code, body=body)


def _stringify(value: Any) -> str:
    """幂等键拼接用的稳定字符串：dict 按 key 排序，避免插入序影响哈希。"""
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def idempotency_key(payload: Mapping[str, Any], *, def_hash: str | None = None) -> str:
    """幂等键 = sha256(metric_code|period|def_hash|scope)。

    def_hash 缺省用 caliber_version 代替（口径版本即定义版本的稳定标识）；
    外部可显式传入 def_hash 参与哈希，但它**不进入 body**，body 字段严格按规范。
    """
    definition = def_hash if def_hash is not None else _stringify(payload.get("caliber_version", ""))
    raw = "|".join(
        (
            _stringify(payload.get("metric_code", "")),
            _stringify(payload.get("period", "")),
            definition,
            _stringify(payload.get("scope", "")),
        )
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _missing_from(mapping: Mapping[str, Any], fields: tuple[str, ...]) -> list[str]:
    return [name for name in fields if name not in mapping or mapping[name] is None or mapping[name] == ""]


def validate_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    """发送前逐字段校验；任何缺项都拦下且**不产生请求**。"""
    if not isinstance(payload, Mapping):
        raise FieldMissingError(
            "整改任务 payload 必须是映射",
            hint="请按 BODY_FIELDS 契约构造 payload；缺字段时不发送请求、不推进状态",
        )
    missing = _missing_from(payload, BODY_FIELDS)
    if missing:
        raise FieldMissingError(
            f"整改任务 payload 缺字段：{missing}",
            hint="补齐字段后再提交；缺字段时不发送请求、不推进状态",
        )

    diff = payload["diff_summary"]
    if not isinstance(diff, Mapping):
        raise FieldMissingError(
            "diff_summary 必须是包含 cell_count / max_abs_diff / columns 的对象",
            hint="请按出站字段规范补齐 diff_summary；未发送任何请求",
        )
    missing_diff = _missing_from(diff, DIFF_SUMMARY_FIELDS)
    if missing_diff:
        raise FieldMissingError(
            f"diff_summary 缺字段：{missing_diff}",
            hint="请补齐差异汇总字段；未发送任何请求",
        )
    if not isinstance(diff["columns"], (list, tuple)):
        raise FieldMissingError(
            "diff_summary.columns 必须是数组",
            hint="columns 列出本次差异涉及的维度；未发送任何请求",
        )

    attributions = payload["attribution"]
    if not isinstance(attributions, (list, tuple)):
        raise FieldMissingError(
            "attribution 必须是数组",
            hint="每条归因需带 dimension/value/clause/quote/offset/action/confirmed；未发送任何请求",
        )
    for index, item in enumerate(attributions):
        if not isinstance(item, Mapping):
            raise FieldMissingError(
                f"attribution[{index}] 必须是对象",
                hint="请补齐该条归因字段；未发送任何请求",
            )
        missing_attr = _missing_from(item, ATTRIBUTION_FIELDS)
        if missing_attr:
            raise FieldMissingError(
                f"attribution[{index}] 缺字段：{missing_attr}",
                hint="归因缺字段时不得提交；未发送任何请求、状态不推进",
            )
    return {name: payload[name] for name in BODY_FIELDS}


class ItsmClient:
    """院内任务系统出站客户端。"""

    def __init__(
        self,
        *,
        config: Config | None = None,
        transport: Transport | None = None,
        sleep: Callable[[float], None] | None = None,
        base_url: str | None = None,
        token: str | None = None,
        timeout: float | None = None,
        max_retries: int | None = None,
        backoff_base: float = DEFAULT_BACKOFF,
        receipts: dict[str, SubmissionResult] | None = None,
    ) -> None:
        cfg = config if config is not None else load_config()
        self.base_url = base_url if base_url is not None else cfg.require("itsm_base_url")
        self.token = token if token is not None else cfg.require("itsm_token")
        self.timeout = float(timeout) if timeout is not None else DEFAULT_TIMEOUT
        self.max_retries = int(max_retries) if max_retries is not None else int(cfg.max_retries)
        self.backoff_base = float(backoff_base)
        self.transport = transport if transport is not None else RequestsTransport()
        self._sleep = sleep if sleep is not None else time.sleep
        self._receipts = receipts if receipts is not None else {}

    @property
    def endpoint(self) -> str:
        return self.base_url.rstrip("/") + TASK_PATH

    def idempotency_key(self, payload: Mapping[str, Any], *, def_hash: str | None = None) -> str:
        return idempotency_key(payload, def_hash=def_hash)

    def _error(self, error: QcMetricParityError, key: str, attempt: int) -> QcMetricParityError:
        log_event(
            "itsm.submit.fail",
            level=logging.ERROR,
            error_code=error.code,
            idempotency_key=key,
            attempts=attempt,
            base_url_masked=mask_url(self.base_url),
        )
        return error

    def submit(
        self, payload: Mapping[str, Any], *, def_hash: str | None = None
    ) -> SubmissionResult:
        """校验 → 幂等查表 → POST → 错误分类与重投；返回回执。"""
        body = validate_payload(payload)
        key = idempotency_key(body, def_hash=def_hash)
        if key in self._receipts:
            cached = self._receipts[key]
            log_event(
                "itsm.idempotent_hit",
                task_no=cached.task_no,
                idempotency_key=key,
                base_url_masked=mask_url(self.base_url),
            )
            return cached  # 幂等重投返回原回执，不新建任务

        headers = {
            "Authorization": f"Bearer {self.token}",
            "Idempotency-Key": key,
            "Content-Type": "application/json",
        }
        log_event(
            "itsm.submit.start",
            idempotency_key=key,
            task_no=body["task_no"],
            metric_code=body["metric_code"],
            period=body["period"],
            token_masked=mask_secret(self.token),
            base_url_masked=mask_url(self.base_url),
            endpoint=TASK_PATH,
        )

        attempt = 0
        while True:
            try:
                response = self.transport.post(
                    self.endpoint, headers=headers, json=body, timeout=self.timeout
                )
            except QcMetricParityError as exc:
                raise self._error(exc, key, attempt + 1) from exc
            except Exception as exc:  # noqa: BLE001 - 传输层异常统一分类
                name = type(exc).__name__
                if _TIMEOUT_TEXT.search(name) or _TIMEOUT_TEXT.search(str(exc)):
                    error: QcMetricParityError = QcTimeoutError(
                        f"任务系统请求超时（{name}）",
                        hint="已按指数退避重投；耗尽请置 pending_writeback 并提示，不静默丢弃",
                    )
                else:
                    error = ConnectionError(
                        f"任务系统不可达（{name}）",
                        hint="请检查 ITSM_BASE_URL 与内网连通性；失败不静默丢弃",
                    )
                if isinstance(error, QcTimeoutError) and attempt < self.max_retries:
                    delay = self.backoff_base * (2**attempt)
                    self._sleep(delay)
                    attempt += 1
                    continue
                raise self._error(error, key, attempt + 1) from exc

            status = int(response.status_code)
            if 200 <= status < 300:
                task_no = str(
                    response.body.get("task_no")
                    or response.body.get("receipt_no")
                    or (response.body.get("data") or {}).get("task_no")
                    or ""
                )
                if not task_no:
                    error = Non2xxError(
                        f"任务系统回执缺少 task_no（HTTP {status}）",
                        hint="请信息科确认任务系统回执字段规范；本次提交不能确认成功",
                    )
                    raise self._error(error, key, attempt + 1)
                items = response.body.get("results", ())
                result = SubmissionResult(
                    task_no=task_no,
                    status_code=status,
                    idempotency_key=key,
                    attempts=attempt + 1,
                    partial=status == 207,
                    items=tuple(items),
                )
                self._receipts[key] = result
                log_event(
                    "itsm.submit.ok",
                    task_no=task_no,
                    idempotency_key=key,
                    attempts=attempt + 1,
                    partial=result.partial,
                )
                return result

            if 400 <= status < 500:
                error = Non2xxError(
                    f"任务系统业务拒绝（HTTP {status}）",
                    hint="业务拒绝：字段或口径内容未被受理，不重投；请修正后由主管重新提交",
                )
                error.kind = "business"  # type: ignore[attr-defined]
                raise self._error(error, key, attempt + 1)

            if status >= 500:
                if attempt < self.max_retries:
                    delay = self.backoff_base * (2**attempt)
                    self._sleep(delay)
                    attempt += 1
                    continue
                error = Non2xxError(
                    f"任务系统系统错误（HTTP {status}），已重投 {attempt} 次",
                    hint="系统错误：重投耗尽，置 pending_writeback 并提示，绝不静默丢弃",
                )
                error.kind = "system"  # type: ignore[attr-defined]
                raise self._error(error, key, attempt + 1)

            error = Non2xxError(
                f"任务系统返回非 2xx（HTTP {status}）",
                hint="请按回执错误码分类处理；本次提交未确认成功",
            )
            raise self._error(error, key, attempt + 1)
