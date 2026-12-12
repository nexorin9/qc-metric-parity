# 金标准夹具说明（T4 / T20）

本目录的人工标注夹具是**唯一的准确率证据**：

- `case_judgement.jsonl`：判定基准，62 例（负样本 36 例），正类 = `算错`。
- `case_attribution.jsonl`：归因基准，60 例（负样本 28 例）。

夹具由人工标注产生，**禁止由对拍内核、规则生成器或压力集生成器写入**。
生成器只能写 `tests/stress/`，其数据只用于性能与鲁棒性，不得用于准确率声明。
`tests/test_gold_integrity.py` 静态扫描 `scripts/` 与 `tests/stress/`，
断言生成器不引用、不写入这两份夹具；`scripts/eval_attribution.py` 是只读评测脚本，
白名单允许读取，但不得写入。

## 标注岗位、复核与仲裁

| 事项 | 责任 | 说明 |
|---|---|---|
| 初标 | 医务部质控岗 | 依据 `tests/samples/caliber_note.txt` 原文与规则表 R1–R7 逐例标注 |
| 复核 | 信息科数据岗 | 核对字段语义、偏移与维度标签，逐例给出复核意见 |
| 分歧仲裁 | 质控科主管（唯一可确认归因的人） | 三人意见不一致时以主管结论为准，仲裁结论写入用例 `arbiter` 字段 |
| 复核日期 | 2026-11-18 | 逐例写入 `review_date` 字段；换版需重新标注并刷新日期 |

判定夹具逐例含 `case_id / input / expected_verdict / expected_basis / is_negative`
及标注人、复核人、仲裁人字段；归因夹具逐例含 `dimension / value / quote / offset /
confidence / expected_clause / is_negative / note` 及同样的复核字段。

## 负样本构造

归因负样本覆盖四类幻觉/错位：引句非原文逐字片段（12 例）、
偏移越界（3 例）、维度落在 7 维封闭标签集之外（9 例）、
置信度低于 0.5 应被拒绝（4 例），共 28 例。
正样本 32 例的引句均在 `caliber_note.txt` 对应偏移处逐字命中。

## 归因命中条件（三项同时成立才算命中）

1. **引句逐字**：`note[offset:offset+len(quote)] == quote`，一字不差；
2. **偏移命中**：`0 <= offset < len(note)` 且 `offset + len(quote) <= len(note)`；
3. **维度一致**：候选维度落在 7 维固定标签集内，且与该偏移所在口径说明小节的维度一致。

三缺一即判为未命中；域外维度**不做就近归类**，直接整条失败。
另设采纳门槛：置信度 `>= 0.5` 才允许判出，低于门槛的候选只拒判、不产出归因。

## 评测口径

评测脚本：`scripts/eval_attribution.py`，报告：`reports/attribution-matrix.md`。

- 正类：`is_negative == false`（应当产出归因的用例）。
- `precision = TP / (TP + FP)`，其中 `FP` = 应拒判却被判出的负样本数。
- `recall = TP / (TP + FN)`，其中 `FN` = 应产出却被拒判的正样本数。
- `拒判率 = (未判出的用例数) / 总用例数`，单列，不设门槛；拒判是合法结论。
- `口径合法差异误判率 = 合法差异类用例误判数 / 合法差异类用例数`，门槛 `<= 0.10`
  （误报会把合法差异错升级为整改任务，代价最高）。

判定夹具的评测口径见 `src/qc_metric_parity/engine/report_eval.py` 与 `reports/gold-matrix.md`：
precision ≥ 0.90、recall ≥ 0.85、合法差异误判率 ≤ 0.10，拒判率单列。
