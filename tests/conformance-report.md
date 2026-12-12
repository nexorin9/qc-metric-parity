# 三路取数一致性报告（T17）

## 结论

- 黄金样例：`tests/samples/conformance_golden.json`，20 科室 × 8 维度 = 160 行。
- PostgreSQL 只读视图、Oracle 只读视图、文件投递 xlsx 三路产出的 `MetricCellRow` 在 7 个字段（指标编号 / 口径版本 / 统计期间 / 科室 / 维度 / 值 / 来源侧）上逐字段相等。
- 失败路径一致性：缺必需列 → `E_FIELD_MISSING`；编码异常 → `E_ENCODING`；无权限 → `E_PERMISSION_DENIED`，三路错误类别一致，且每条错误都带建议动作。
- PG / Oracle 使用本地假连接（与黄金样例同源）注入，不连生产库；耗时为本次 pytest 运行实测。

## 各路耗时

| 取数形态 | 行数 | 耗时（ms） |
|---|---:|---:|
| PostgreSQL 只读视图 | 160 | 0.332 |
| Oracle 只读视图 | 160 | 0.236 |
| 文件投递 xlsx | 160 | 13.337 |

## 逐字段比对

| 字段 | 三路是否相等 |
|---|---|
| metric_code | 是 |
| caliber_version | 是 |
| period | 是 |
| dept | 是 |
| dimension | 是 |
| value | 是 |
| source_side | 是 |
