"""错误码与异常分类。

原则：**失败必须可观测、可定位**。
任何一条失败路径都要落到一个明确错误码上，并带一句「下一步该做什么」，
不允许静默返回半截数据、不允许用空值掩盖失败。

错误码分组：

============ ==================================================
前缀         含义
============ ==================================================
E_CONFIG_*   配置 / 凭据缺失
E_CALIBER_*  口径定义、占位符、标签集校验失败
E_INPUT_*    输入材料解析失败（编码、列、行）
E_EXEC_*     指标骨架执行失败
E_ENGINE_*   对拍内核失败（实体键、歧义、对齐）
E_CLASSIFY_* 分类与归因失败
E_OUTPUT_*   产物落盘失败
============ ==================================================
"""

from __future__ import annotations

ERROR_CATALOG: dict[str, str] = {
    "E_CONFIG_MISSING": "配置项缺失：请检查环境变量是否已设置",
    "E_CALIBER_UNDEFINED_PLACEHOLDER": "口径骨架含未定义的占位符",
    "E_CALIBER_MISSING_VALUE": "口径向量缺项：该维度无取值，无法渲染骨架",
    "E_CALIBER_UNKNOWN_DIMENSION": "口径维度取值域外：不在 7 维封闭标签集内",
    "E_INPUT_ENCODING": "输入文件编码无法识别",
    "E_INPUT_MISSING_COLUMN": "输入文件缺必需列",
    "E_INPUT_EMPTY": "输入文件为空",
    "E_EXEC_FAILED": "指标骨架执行失败",
    "E_ENGINE_AMBIGUOUS_KEY": "实体键歧义：同键多行，需人工裁决",
    "E_ENGINE_MISSING_KEY": "实体键缺失：两侧键集对不上",
    "E_CLASSIFY_UNMAPPED_DIMENSION": "口径维度不可映射到固定标签集",
    "E_OUTPUT_WRITE": "产物落盘失败",
    # 取数适配层（T5/T14/T15/T16）
    "E_CONN_FAILED": "连接失败：服务未启动或网络不通，请检查 DSN 主机名与端口",
    "E_FIELD_MISSING": "字段缺失：只读视图列名已变更，请信息科确认最新列名",
    "E_PERMISSION_DENIED": "权限不足：只读账号缺少必要的 SELECT 授权范围",
    "E_ENCODING": "编码异常：字段值不是 UTF-8，已归入编码错误，不做猜测解码",
    "E_TIMEOUT": "查询超时：已超过配置的超时上限，未返回半截数据",
    "E_NON_2XX": "出站接口返回非 2xx：按回执错误码区分业务拒绝与系统错误",
    "E_PARTIAL": "部分成功：逐条结果已分别记录，未合并为整体成功",
    # 模型网关与归因（T6/T26/T27/T41/T42/T47）
    "E_MODEL_TIMEOUT": "模型调用超时：已通用指数退避重试，仍不可用则进入降级",
    "E_MODEL_4XX": "模型端点返回 4xx：请求或凭据有误",
    "E_MODEL_5XX": "模型端点返回 5xx：服务端错误",
    "E_MODEL_UNPARSEABLE": "模型响应无法解析为 JSON",
    "E_SCHEMA_INVALID": "结构化输出校验失败：维度取值域外或字段缺失，不静默修正",
    "E_QUOTE_MISMATCH": "引句与偏移逐字比对不通过：该条归因已丢弃",
    "E_MODEL_UNREACHABLE": "模型不可达：差异清单仍可确认提交，归因待人工补",
    # 确认与写回（T11/T44/T45）
    "E_ILLEGAL_STATE": "非法状态跳转：未确认不得提交、未对拍不得确认",
    "E_IDEMPOTENCY": "幂等冲突：同一幂等键已提交，返回原回执，不新建任务",
    "E_SUBMIT_RETRY_EXHAUSTED": "重投已耗尽（≤2 次）：置 pending_writeback 并提示，不静默丢弃",
    "E_PENDING_WRITEBACK": "待写回：出站失败但差异清单已保留，等待重试或人工介入",
    # 并发锁（T32）
    "E_LOCK_BUSY": "已在跑：同一指标的同批次正在处理，后到者跳过不排队",
    "E_LOCK_STALE": "陈旧锁已回收：进程崩溃遗留的锁按超时阈值清理",
    # 口径注册表与快照（T21/T22）
    "E_APPEND_ONLY": "注册表为 append-only：不提供更新/删除既有版本的入口",
    "E_AMBIGUOUS_REPLAY": "历史回放歧义：同一期间命中多个口径版本，需人工指定",
}


class QcMetricParityError(Exception):
    """本产品所有可预期失败的基类。

    携带错误码与处置建议，便于界面与日志直接呈现，不做二次包装。
    """

    code = "E_UNKNOWN"

    def __init__(self, message: str, code: str | None = None, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        self.hint = hint or ERROR_CATALOG.get(self.code, "")

    def __str__(self) -> str:  # pragma: no cover - 展示用
        if self.hint:
            return f"[{self.code}] {self.message}（{self.hint}）"
        return f"[{self.code}] {self.message}"


class ConfigError(QcMetricParityError):
    code = "E_CONFIG_MISSING"


class CaliberError(QcMetricParityError):
    """口径定义、占位符渲染或标签集校验失败。"""

    code = "E_CALIBER_UNKNOWN_DIMENSION"


class InputError(QcMetricParityError):
    """输入材料解析失败。"""

    code = "E_INPUT_MISSING_COLUMN"


class ExecutionError(QcMetricParityError):
    """指标骨架执行失败。"""

    code = "E_EXEC_FAILED"


class EngineError(QcMetricParityError):
    """对拍内核失败（实体键歧义 / 缺键等）。"""

    code = "E_ENGINE_AMBIGUOUS_KEY"


class ClassifyError(QcMetricParityError):
    """分类与归因失败。"""

    code = "E_CLASSIFY_UNMAPPED_DIMENSION"


class OutputError(QcMetricParityError):
    """产物落盘失败。"""

    code = "E_OUTPUT_WRITE"


class ConnectionError(QcMetricParityError):
    """数据库连接失败。"""

    code = "E_CONN_FAILED"


class FieldMissingError(QcMetricParityError):
    """只读视图列名变更 / payload 缺字段。"""

    code = "E_FIELD_MISSING"


class PermissionError(QcMetricParityError):
    """只读账号权限不足。"""

    code = "E_PERMISSION_DENIED"


class EncodingError(QcMetricParityError):
    """字段值编码异常。"""

    code = "E_ENCODING"


class TimeoutError(QcMetricParityError):
    """查询 / 调用超时。"""

    code = "E_TIMEOUT"


class Non2xxError(QcMetricParityError):
    """出站接口非 2xx。"""

    code = "E_NON_2XX"


class SchemaError(QcMetricParityError):
    """结构化输出校验失败（域外 / 缺字段 / 类型不符）。"""

    code = "E_SCHEMA_INVALID"


class IllegalStateError(QcMetricParityError):
    """非法状态跳转。"""

    code = "E_ILLEGAL_STATE"


class IdempotencyError(QcMetricParityError):
    """幂等键冲突（已提交，返回原回执）。"""

    code = "E_IDEMPOTENCY"


class LockBusyError(QcMetricParityError):
    """并发锁被占用：已在跑。"""

    code = "E_LOCK_BUSY"


class AppendOnlyError(QcMetricParityError):
    """append-only 存储被要求更新/删除。"""

    code = "E_APPEND_ONLY"

