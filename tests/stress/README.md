# 压力集（tests/stress/）

`generator.py` 用固定 `SEED = 20261121` 生成 **2000 格**（10 期间 × 25 科室 × 8 维度）
的三侧输入（院方口径 / 平台口径 / 平台公布值），共 4 个变体：

| 变体 | 覆盖的边界 |
|---|---|
| `shuffled_rows_cols` | 两侧行序与维度列序不同 |
| `same_key_multirow` | 同键多行冲突，须列候选拒判 |
| `missing_columns` | 公布快照缺列，缺格进待判定集合 |
| `one_side_missing_rows` | 平台口径侧整科室缺行，单侧不可用 |

## 使用边界（必须遵守）

这些数据是**生成器自产的**，只用于验证对拍内核的正确性、对齐鲁棒性、耗时与容量。
**不得用它们声称准确率**——precision / recall / 拒判率 / 合法差异误判率只在
`tests/gold/case_judgement.jsonl`（人工标注金标准）上计算，见 `reports/gold-matrix.md`
与 `spec.md` §5。禁止把压力集混入金标准或据此调阈值。

## 复现

```bash
python3 -m pytest -q tests/test_stress_kernel.py
```

生成器不写运行时数据文件；每次调用 `build_case()` / `build_cases()` 在内存中重建，
行序、列序与格值完全可复现。`tests/test_stress_kernel.py` 会把逐格正确性与分段耗时
写入 `reports/stress-kernel.md`。
