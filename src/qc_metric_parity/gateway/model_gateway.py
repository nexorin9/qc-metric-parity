"""唯一的 OpenAI-compatible 模型网关。

院内自建端点、本地模型与云服务共用同一配置面（``MODEL_BASE_URL / MODEL_API_KEY /
MODEL_NAME / MODEL_TIMEOUT``），业务层只经本模块调用模型，不引入任何厂商 SDK。

硬约束：

* 请求体带 JSON Schema 约束（dimension / value / quote / offset / confidence / reason）；
* 维度域外即校验失败，**不产出归因行**；
* 超时 / 5xx / 解析失败按指数退避重试 ≤2 次，4xx 与 schema 失败不重试；
* 所有凭据只用于 HTTP 头，不进请求指纹、日志与审计；
* 网关**永不自动落库、永不自动推进状态** —— 输出只是待人工确认的候选草稿。
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass, replace
from typing import Any, Callable, Mapping, Sequence

import requests

from ..common.config import Config, load_config, mask_url
from ..common.errors import QcMetricParityError
from ..common.logging import log_event
from ..ingest.schema_guard import ensure_dimension_domain, unwrap_candidates, validate_json_schema

Transport = Callable[[dict[str, Any]], tuple[int, dict[str, Any]]]
Sleep = Callable[[float], None]

#: 审计的 8 类字段（请求/响应指纹合并为一类；dataclass 中分别保留两个指纹便于追踪）。
AUDIT_CATEGORY_KEYS: tuple[str, ...] = (
    "model",
    "masked_base_url",
    "fingerprints",
    "latency_ms",
    "token_usage",
    "retry_count",
    "degraded",
    "final_decision",
)


def _fingerprint(payload: Any) -> str:
    """稳定指纹：键排序后序列化取 SHA-256 前 16 位，不含任何凭据。"""
    raw = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _token_usage(body: Mapping[str, Any] | None) -> dict[str, int]:
    usage = body.get("usage", {}) if isinstance(body, Mapping) else {}
    if not isinstance(usage, Mapping):
        return {}
    return {
        key: int(usage[key])
        for key in ("prompt_tokens", "completion_tokens", "total_tokens")
        if isinstance(usage.get(key), (int, float)) and not isinstance(usage.get(key), bool)
    }


def _validate_structured(data: Any, schema: Mapping[str, Any]) -> list[str]:
    """校验结构化响应：逐个候选校验，空候选批次合法，不把外层 carriers 当候选。"""
    items = unwrap_candidates(data)
    if not items and isinstance(data, dict) and isinstance(data.get("candidates"), list):
        return []
    if not items:
        items = [data]
    errors: list[str] = []
    for index, item in enumerate(items):
        errors.extend(validate_json_schema(item, schema, f"$[{index}]"))
    return errors


def _extract_content(body: Any) -> Any:
    """从 OpenAI-compatible 响应体里取结构化内容并解析 JSON。"""
    if not isinstance(body, Mapping):
        raise GatewayParseError("模型响应体不是 JSON 对象")
    choices = body.get("choices")
    content: Any = None
    if isinstance(choices, list) and choices and isinstance(choices[0], Mapping):
        message = choices[0].get("message")
        if isinstance(message, Mapping):
            content = message.get("content")
    if content is None:
        content = body.get("content", body.get("output"))
    if isinstance(content, str):
        try:
            return json.loads(content)
        except json.JSONDecodeError as exc:
            raise GatewayParseError(f"模型响应 content 不是合法 JSON：{exc.msg}") from exc
    if isinstance(content, (dict, list)):
        return content
    raise GatewayParseError("模型响应缺少可解析的 content 字段")


@dataclass(frozen=True)
class AuditMetadata:
    """一次模型调用的审计元数据：恰好 8 个字段。

    请求与响应指纹合为一类（``fingerprints``），同时以只读属性分别暴露
    ``request_fingerprint`` / ``response_fingerprint``，便于逐项追踪。
    """

    model: str
    masked_base_url: str
    fingerprints: dict[str, str]
    latency_ms: float
    token_usage: dict[str, int]
    retry_count: int
    degraded: bool
    final_decision: str

    @property
    def request_fingerprint(self) -> str:
        return self.fingerprints.get("request", "")

    @property
    def response_fingerprint(self) -> str:
        return self.fingerprints.get("response", "")

    def as_audit_dict(self) -> dict[str, Any]:
        """给日志/审计链用的 8 类字段视图；不含 api_key 与完整 URL。"""
        return {
            "model": self.model,
            "masked_base_url": self.masked_base_url,
            "fingerprints": dict(self.fingerprints),
            "latency_ms": round(self.latency_ms, 3),
            "token_usage": dict(self.token_usage),
            "retry_count": self.retry_count,
            "degraded": self.degraded,
            "final_decision": self.final_decision,
        }


@dataclass(frozen=True)
class GatewayResponse:
    """一次成功的结构化调用结果。输出永远是候选草稿，不会被网关落库。"""

    data: Any
    audit: AuditMetadata

    @property
    def candidates(self) -> list[dict[str, Any]]:
        return unwrap_candidates(self.data)

    def record_decision(self, decision: str) -> "GatewayResponse":
        """由人工显式记下采纳/驳回决定；不写库、不推进任何状态。"""
        if decision not in {"accepted", "rejected"}:
            raise QcMetricParityError(
                f"未知的人工决策 {decision!r}",
                code="E_ILLEGAL_STATE",
                hint="最终决策只能是 accepted 或 rejected，且必须由人工给出",
            )
        return replace(self, audit=replace(self.audit, final_decision=decision))


class GatewayFailure(QcMetricParityError):
    """带完整审计元数据的模型调用失败。"""

    code = "E_MODEL_UNREACHABLE"

    def __init__(
        self,
        message: str,
        *,
        audit: AuditMetadata | None = None,
        code: str | None = None,
        hint: str | None = None,
    ) -> None:
        super().__init__(message, code=code, hint=hint)
        self.audit = audit


class GatewayTimeoutError(GatewayFailure):
    code = "E_MODEL_TIMEOUT"


class Gateway4xxError(GatewayFailure):
    code = "E_MODEL_4XX"


class Gateway5xxError(GatewayFailure):
    code = "E_MODEL_5XX"


class GatewayParseError(GatewayFailure):
    code = "E_MODEL_UNPARSEABLE"


class GatewaySchemaError(GatewayFailure):
    code = "E_SCHEMA_INVALID"


class ModelGateway:
    """OpenAI-compatible 单一网关；注入 ``transport`` 即可完全离线测试。"""

    def __init__(
        self,
        config: Config | None = None,
        *,
        transport: Transport | None = None,
        sleep: Sleep | None = None,
        max_retries: int | None = None,
    ) -> None:
        self.config = config or load_config()
        self._transport = transport
        self._sleep: Sleep = sleep or time.sleep
        configured = self.config.max_retries if max_retries is None else max_retries
        self.max_retries = max(0, min(2, int(configured)))

    def _build_request(
        self, messages: Sequence[Mapping[str, Any]] | str, schema: Mapping[str, Any]
    ) -> dict[str, Any]:
        model = self.config.require("model_name")
        if isinstance(messages, str):
            normalized: list[dict[str, Any]] = [{"role": "user", "content": messages}]
        else:
            normalized = [dict(message) for message in messages]
        return {
            "model": model,
            "messages": normalized,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "qc_metric_candidate",
                    "schema": dict(schema),
                    "strict": True,
                },
            },
        }

    def _http_transport(
        self, request: Mapping[str, Any], api_key: str, base_url: str
    ) -> tuple[int, dict[str, Any]]:
        """唯一真实网络出口；api_key 只出现在请求头，不进请求体与日志。"""
        url = base_url.rstrip("/") + "/chat/completions"
        response = requests.post(
            url,
            json=dict(request),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            timeout=self.config.model_timeout,
        )
        try:
            return response.status_code, response.json()
        except ValueError as exc:
            raise GatewayParseError("模型响应体不是合法 JSON") from exc

    def complete_structured(
        self,
        messages: Sequence[Mapping[str, Any]] | str,
        schema: Mapping[str, Any],
        *,
        transport: Transport | None = None,
        sleep: Sleep | None = None,
    ) -> GatewayResponse:
        """发起一次结构化调用；失败抛带审计的 GatewayFailure，不返回半截结果。"""
        model = self.config.require("model_name")
        base_url = self.config.require("model_base_url")
        api_key = self.config.require("model_api_key")
        request = self._build_request(messages, schema)
        audit = AuditMetadata(
            model=model,
            masked_base_url=mask_url(base_url),
            fingerprints={"request": _fingerprint(request), "response": ""},
            latency_ms=0.0,
            token_usage={},
            retry_count=0,
            degraded=False,
            final_decision="pending_confirmation",
        )
        active_transport: Transport = (
            transport or self._transport or (lambda req: self._http_transport(req, api_key, base_url))
        )
        active_sleep: Sleep = sleep or self._sleep
        started = time.monotonic()
        attempt = 0

        while True:
            failure: GatewayFailure | None = None
            body: dict[str, Any] | None = None
            data: Any = None
            try:
                status, body = active_transport(request)
            except (requests.exceptions.Timeout, TimeoutError) as exc:
                failure = GatewayTimeoutError(f"模型调用超时：{type(exc).__name__}", audit=audit)
            except GatewayParseError as exc:
                failure = exc
            except QcMetricParityError as exc:
                failure = GatewayFailure(
                    exc.message, code=exc.code, hint=exc.hint, audit=audit
                )
            except Exception as exc:  # 传输层异常统一按服务端不可达处理
                failure = Gateway5xxError(
                    f"模型端点调用异常：{type(exc).__name__}", audit=audit
                )
            else:
                if isinstance(status, int) and status >= 500:
                    failure = Gateway5xxError(f"模型端点返回 {status}", audit=audit)
                elif isinstance(status, int) and status >= 400:
                    failure = Gateway4xxError(
                        f"模型端点返回 {status}：请求或凭据有误", audit=audit
                    )
                else:
                    try:
                        data = _extract_content(body)
                    except GatewayParseError as exc:
                        failure = exc
                    else:
                        schema_errors = _validate_structured(data, schema)
                        if schema_errors:
                            failure = GatewaySchemaError(
                                "响应不符合 JSON Schema：" + "；".join(schema_errors),
                                audit=audit,
                            )
                        else:
                            try:
                                ensure_dimension_domain(data)
                            except QcMetricParityError as exc:
                                failure = GatewaySchemaError(exc.message, audit=audit)

            if failure is None:
                finished = replace(
                    audit,
                    fingerprints={
                        "request": audit.request_fingerprint,
                        "response": _fingerprint(body if body is not None else data),
                    },
                    latency_ms=(time.monotonic() - started) * 1000,
                    token_usage=_token_usage(body),
                    retry_count=attempt,
                    degraded=False,
                    final_decision="pending_confirmation",
                )
                log_event("model_gateway_success", **finished.as_audit_dict())
                return GatewayResponse(data=data, audit=finished)

            retryable = isinstance(
                failure, (GatewayTimeoutError, Gateway5xxError, GatewayParseError)
            )
            if retryable and attempt < self.max_retries:
                attempt += 1
                audit = replace(audit, retry_count=attempt)
                active_sleep(0.5 * (2 ** (attempt - 1)))
                continue

            failed_audit = replace(
                audit,
                fingerprints={
                    "request": audit.request_fingerprint,
                    "response": _fingerprint(body) if body is not None else "",
                },
                latency_ms=(time.monotonic() - started) * 1000,
                token_usage=_token_usage(body),
                retry_count=attempt,
                degraded=True,
                final_decision="rejected",
            )
            failure.audit = failed_audit
            log_event(
                "model_gateway_failure",
                level=logging.WARNING,
                code=failure.code,
                reason=failure.message,
                **failed_audit.as_audit_dict(),
            )
            raise failure
