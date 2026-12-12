-- ===========================================================================
-- 指标骨架：QC-MR-DIAG-01 出院病人主诊断构成指标
-- ---------------------------------------------------------------------------
-- 本文件是「一条指标定义」的样例：SQL 里只写指标骨架，口径相关的取值全部
-- 写成占位符，由两套口径取值向量分别填充 —— 同一份骨架在院方口径与平台
-- 口径下各跑一遍，得到两张结果表，再逐格对拍。
--
-- 占位符命名空间：
--   {{caliber.<维度键>}}  口径维度取值（7 维封闭标签集，键见 metric_one.json）
--   {{metric.period}}     指标元数据（统计期间）
--
-- 口径维度键：subject / numerator_event_def / denominator_window /
--             exclude_rule / round_digits / catalog_version / data_source
-- ===========================================================================

WITH scope AS (
    -- 口径范围内病例：受「排除规则」影响（排除规则取值 1 = 排除待补充诊断病例）
    SELECT e.enc_id, e.dept_name, e.days_in_hospital
    FROM enc e
    WHERE e.period = '{{metric.period}}'
      AND ({{caliber.exclude_rule}} = 0 OR e.needs_supplement = 0)
),
full_cohort AS (
    -- 全量出院病例：平均住院日与转入例数按全口径统计，不随排除规则变动
    SELECT e.enc_id, e.dept_name, e.days_in_hospital, e.transfer_in
    FROM enc e
    WHERE e.period = '{{metric.period}}'
),
scope_agg AS (
    SELECT
        dept_name,
        COUNT(*) AS enc_count,
        SUM(CASE WHEN days_in_hospital >= {{caliber.denominator_window}} THEN 1 ELSE 0 END) AS long_stay_cnt
    FROM scope
    GROUP BY dept_name
),
diag_agg AS (
    -- 分子：按口径声明的事件定义与编码目录筛选诊断
    SELECT
        s.dept_name,
        SUM(CASE
                WHEN d.diag_role = '{{caliber.numerator_event_def}}'
                 AND d.icd10 LIKE '{{caliber.catalog_version}}%'
                THEN 1 ELSE 0
            END) AS primary_diag_cnt
    FROM scope s
    LEFT JOIN diag d ON d.enc_id = s.enc_id
    GROUP BY s.dept_name
),
full_agg AS (
    SELECT
        dept_name,
        CAST(ROUND(AVG(days_in_hospital), {{caliber.round_digits}}) AS DOUBLE) AS avg_stay_days,
        SUM(CASE WHEN transfer_in = 1 THEN 1 ELSE 0 END) AS transfer_in_cnt
    FROM full_cohort
    GROUP BY dept_name
)
SELECT
    s.dept_name                AS dept_name,
    CAST(s.enc_count AS DOUBLE) AS enc_count,
    CAST(d.primary_diag_cnt AS DOUBLE) AS primary_diag_cnt,
    CAST(ROUND(100.0 * d.primary_diag_cnt / NULLIF(s.enc_count, 0), {{caliber.round_digits}}) AS DOUBLE) AS diag_ratio,
    CAST(s.long_stay_cnt AS DOUBLE) AS long_stay_cnt,
    f.avg_stay_days,
    CAST(f.transfer_in_cnt AS DOUBLE) AS transfer_in_cnt
FROM scope_agg s
JOIN diag_agg d ON d.dept_name = s.dept_name
JOIN full_agg f ON f.dept_name = s.dept_name
ORDER BY s.dept_name;
