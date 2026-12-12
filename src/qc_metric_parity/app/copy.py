"""界面文案词典（空态 / 错态 / 加载态 / 状态栏）。

硬约束：**每一条空态与错态文案都必须给出下一步动作**。
「暂无数据」「操作失败」这类只说结果、不说怎么办的句子不算合格文案，
所以本文件里的每条文案都带：

``title``        一句话说清当前处于什么状态
``body``         为什么会出现这个状态（业务语言，不写字段名与协议名）
``action``       下一步该做什么（给人看）
``action_label`` 按钮上写什么（给按钮看）

文案与代码分离：改文案不碰界面代码，界面代码不写死句子。
"""

from __future__ import annotations

from typing import Any, Dict

__all__ = [
    "COPY",
    "empty_copy",
    "error_copy",
    "loading_copy",
    "status_copy",
    "has_action",
]


def _entry(title: str, body: str, action: str, action_label: str, **extra: str) -> Dict[str, str]:
    entry: Dict[str, str] = {
        "title": title,
        "body": body,
        "action": action,
        "action_label": action_label,
    }
    entry.update(extra)
    return entry


COPY: Dict[str, Dict[str, Dict[str, str]]] = {
    # ---- 空态：还没产出可看的东西 -----------------------------------------
    "empty": {
        "no_material": _entry(
            "还没有载入本院指标定义",
            "差异矩阵要先有本院的指标骨架和上级的公布值快照，才能逐格比出两端口径差在哪一格。",
            "先在工具栏载入平台公布值快照与口径说明，再点「一键对拍」。",
            "载入平台公布值快照",
        ),
        "no_result": _entry(
            "本次对拍没有产出任何差异格",
            "两侧按各自口径跑出来的值完全一致，说明本期口径变更没有影响这个指标。",
            "把这一期记入口径版本注册表，下期同一处差异就不会再问一遍。",
            "查看本批汇总",
        ),
        "no_attribution": _entry(
            "这一批还没有待确认的归因",
            "差异格已经列出来了，但每格还没有落到具体口径句子上，主管暂时没有可确认的内容。",
            "点开差异矩阵里的任一行，逐条补齐依据原句与字符偏移。",
            "打开差异矩阵",
        ),
        "filtered_out": _entry(
            "当前筛选条件下没有差异格",
            "筛选器把差异矩阵过滤空了，但材料本身还在，随时可以改回「全部分类」。",
            "把分类筛选改回「全部分类」，或清空科室与维度关键词。",
            "清空筛选条件",
        ),
    },
    # ---- 错态：出了可预期的问题 -------------------------------------------
    "error": {
        "E_CONFIG_MISSING": _entry(
            "缺少运行配置",
            "本机没有读到数据库连接串或院内任务系统的令牌，这一段跑不起来。",
            "让信息科把只读视图连接串与令牌写进环境变量，再重开程序。",
            "重新检查配置",
            code="E_CONFIG_MISSING",
        ),
        "E_INPUT_ENCODING": _entry(
            "公布值快照读不出来",
            "文件不是常见的编码（本轮按 GB18030 与 UTF-8 尝试），正文出现乱码或解码中断。",
            "让上级重新导出为 UTF-8 带 BOM 的表格，或把原文件放到投递目录后重试。",
            "重新载入快照",
            code="E_INPUT_ENCODING",
        ),
        "E_INPUT_MISSING_COLUMN": _entry(
            "公布的快照缺必需列",
            "缺少指标编号、统计期间或科室其中一列，这一批没法逐格对上号。",
            "对照「数据格式与字段要求」补齐这三列，或换一份导出版式的快照。",
            "查看字段要求",
            code="E_INPUT_MISSING_COLUMN",
        ),
        "E_EXEC_FAILED": _entry(
            "指标骨架没跑起来",
            "本院只读视图执行失败，这一侧的数没取到。",
            "让信息科确认只读账号仍然可用、视图没改名，然后点「重试对拍」。",
            "重试对拍",
            code="E_EXEC_FAILED",
        ),
        "E_ENGINE_MISSING_KEY": _entry(
            "两侧的键对不上",
            "指标编号、口径版本、统计期间、科室这四项在两侧对不齐，这一格没法直接比。",
            "确认本院与平台用的是同一个统计期间，再逐条看缺的是哪一侧。",
            "查看缺失明细",
            code="E_ENGINE_MISSING_KEY",
        ),
        "E_ENGINE_AMBIGUOUS_KEY": _entry(
            "同一个键出现了多行",
            "同一指标同一期间同一科室在某一侧出现了多条记录，程序不会替你挑一条。",
            "在缺失明细里选定候选行，或让信息科把只读视图的取数口径收敛到唯一一行。",
            "查看候选行",
            code="E_ENGINE_AMBIGUOUS_KEY",
        ),
        "E_MODEL_UNREACHABLE": _entry(
            "归因模型没连上",
            "差异清单是算出来的，照样能确认提交；只是每格依据哪句口径暂时得人工补。",
            "确认模型服务地址与密钥可用；也可以直接在右侧「人工补录」写依据原句。",
            "人工补录依据",
            code="E_MODEL_UNREACHABLE",
        ),
        "E_UNKNOWN": _entry(
            "出了点没预料到的问题",
            "这一步没有对上已登记的错误码，只能把现场信息原样留下来。",
            "把错误码连同截图发给信息科，复现后补一条错误码登记。",
            "复制错误详情",
            code="E_UNKNOWN",
        ),
    },
    # ---- 加载态：正在做一件要花时间的事 -----------------------------------
    "loading": {
        "compare": _entry(
            "正在对拍",
            "按两套口径各跑一遍指标骨架，再逐格比对；材料越大越慢。",
            "等它跑完；中途可以取消，已取到的结果不会写库。",
            "取消对拍",
        ),
        "attribution": _entry(
            "正在归因",
            "把差异格的统计特征和口径原句放在一起匹配，找出每格最可能依据的那句。",
            "等它跑完；模型不可达时会降级为「本批归因待人工补」，差异清单照常可用。",
            "取消归因",
        ),
        "commit": _entry(
            "正在提交整改任务",
            "把已确认的归因一次性提交到院内任务系统，回执号会回填到差异矩阵。",
            "等它提交完；失败会留在待提交状态，不会静默丢弃。",
            "取消提交",
        ),
    },
    # ---- 状态栏：常驻的一句话 ---------------------------------------------
    "status": {
        "idle": "尚未载入本院指标定义",
        "ready": "本批 {cells} 格待看，其中 {pending} 条归因待确认",
        "page": "第 {page}/{pages} 页 · 共 {total} 格",
        "caliber": "口径版本 {version}",
        "degraded": "模型不可达，本批归因待人工补",
    },
}


def _lookup(group: str, key: str) -> Dict[str, str]:
    table = COPY.get(group, {})
    entry = table.get(key)
    if entry is None:
        entry = table.get("E_UNKNOWN" if group == "error" else next(iter(table)), {})
    return dict(entry)


def empty_copy(key: str) -> Dict[str, str]:
    """取一条空态文案。"""
    return _lookup("empty", key)


def error_copy(code: str) -> Dict[str, str]:
    """按错误码取一条错态文案；未登记的错误码落到通用条目。"""
    return _lookup("error", code)


def loading_copy(key: str) -> Dict[str, str]:
    """取一条加载态文案。"""
    return _lookup("loading", key)


def status_copy(key: str, **fields: Any) -> str:
    """取状态栏文案并填入字段。"""
    template = COPY["status"].get(key, "")
    return template.format(**fields) if fields else template


def has_action(entry: Dict[str, str]) -> bool:
    """一条文案是否带可执行的下一步动作。"""
    return bool(entry.get("action", "").strip()) and bool(entry.get("action_label", "").strip())
