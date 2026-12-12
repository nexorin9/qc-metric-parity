# 设计说明 · 质控指标口径比对系统

> 面向实现者：本文件说明**界面长什么样、为什么这样长**。
> 取值唯一真源是 `src/qc_metric_parity/theme.py` 的 `TOKENS` 字典；
> 样式唯一真源是项目根 `theme.qss`（QSS 模板，只含双花括号占位符）。
> 两者不一致时，以 `theme.py` 为准，并重新生成 `design-system/default/theme.qss` 快照。
> 硬约束：`uis/UI_BASELINE.md`；冲突时以基线为准。

---

## 0. 一句话

**一屏一个主角**：主屏的中部是「指标 × 口径维度 × 科室」差异矩阵（约 160 格），它是这个产品存在的唯一理由；
左侧是指标树，右侧是归因抽屉，底部是状态栏。除矩阵外不再放第二块同等权重的卡片区。

---

## 1. 令牌层结构

| 文件 | 角色 | 谁读它 |
|---|---|---|
| `src/qc_metric_parity/theme.py` | **唯一真源**：`TOKENS` 字典（color / font / space / radius / motion / size / shadow） | 运行期 |
| `theme.qss`（项目根） | **QSS 模板**：只写 `{{color.primary}}` 这类占位符，零色值零字号 | 运行期（被 `theme.py` 渲染） |
| `design-system/default/theme.qss` | 渲染快照（评审与审计用，勿手改） | 人 / 审计 |
| `design-system/default/tokens.json` | W3C design tokens 导出 | 人 / 工具 |
| `design-system/default/tokens.css` | 同源 CSS 投影（含 `prefers-reduced-motion` 降级块） | 人 / 工具 |
| `design-system/default/MASTER.md` | 设计系统主文件 + 改写记录 | 人 |

**改色流程**：改 `theme.py` 的 `TOKENS` → `PYTHONPATH=src python3 -m qc_metric_parity.theme --dump --tokens-json` → 刷新快照。
**改样式流程**：改 `theme.qss` 模板 → 同上命令刷新快照。源码里出现裸色值即为不合格（机检：`python3 scripts/check_tokens.py`）。

> **与 `docs/ui-stack.md` 决策二的落点差异**：决策二写的是「`theme.py`（项目根）」。实际落在
> `src/qc_metric_parity/theme.py`——因为它是运行期要 `import` 的模块，必须随包走；
> 样式模板仍留在项目根 `theme.qss`（运行期按包目录向上查找，也可用环境变量
> `QC_METRIC_THEME_QSS` 指定）。两种写法不冲突，取值真源仍是同一份 `TOKENS`。

---

## 2. 主色与语义四色

### 2.1 中性层（先建中性层，再上主色）

| 角色 | 值 | 用在哪里 |
|---|---|---|
| 页面背景 | `#F7F8F8` | 窗口底、滚动区底（比纯白柔和，长时间看不刺眼） |
| 卡片背景 | `#FFFFFF` | 差异矩阵、归因抽屉面板 |
| 面板底 / 禁用底 | `#EEF1F3` | 分组框、禁用控件底 |
| 表头底 / 斑马纹 | `#FAFBFB` | 表头、隔行 |
| 行悬停底 | `#F1F4F6` | 行悬停、菜单项悬停 |
| 选中底 | `#E8F0FD` | 行选中、标签页选中 |
| 分隔线 | `#E3E7EA` | 1px hairline（QSS 无 box-shadow，**分层靠它**，不堆阴影） |
| 输入框边框 | `#C9D1D8` | 输入类控件边框 |
| 主文字 | `#1A1F24` | 正文（不用纯黑） |
| 次要文字 | `#5B6670` | 说明、来源、时间、状态栏 |
| 占位文字 | `#98A2AC` | placeholder、禁用态文字 |

### 2.2 主色

**`#175CD3`（深蓝）**。只出现在三处：主按钮、选中态、焦点环 / 关键数据。
**不给主色配大面积背景**（基线 §4）。主色三态：hover `#1249B0`、pressed `#0F3C91`、disabled `#A9C0E8`。

### 2.3 语义四色（状态专用，不得挪用为装饰）

| 语义 | 值 | 在本产品里的含义 | 出现位置 |
|---|---|---|---|
| danger | `#B42318` | **算错**（差异落在口径未声明的维度上） | 格子底色淡染 + 状态文字 |
| warning | `#B54708` | **舍入差**、**待确认** | 格子底色淡染 + 状态文字 |
| success | `#067647` | **一致**、**已闭环** | 状态文字、抽屉标签 |
| info | `#175CD3` | **口径合法差异**（差异但不是错） | 格子底色淡染 + 状态文字 |

逐格底色用语义色的**淡染**（`#FDE7E4` / `#FDF0E3` / `#E8F0FD` / `#F0F2F4`），语义原色留给文字与描边，避免整屏大面积色块。
**颜色不单独承载含义**：每格同时给状态文字（一致 / 合法差异 / 舍入差 / 算错 / 不可判定），抽屉里另有图标 + 文案（WCAG 1.4.1）。
医疗告警语境下红色一律表示危险，不与「红涨绿跌」的金融语义混用。

---

## 3. 字体与字号

### 3.1 字体栈（不联网加载）

```
界面全文："Microsoft YaHei", "PingFang SC", "Source Han Sans SC",
          "Noto Sans CJK SC", "WenQuanYi Micro Hei", system-ui, sans-serif
数值列：  "Cascadia Mono", Consolas, "SF Mono", Menlo, ui-monospace, monospace
```

Windows 落到**微软雅黑**，macOS 落到**苹方**；院内网出不去，因此**不引入需要联网加载的中文字体**。
数值列用等宽字形承载 `tabular-nums`（Qt 侧用等宽字体族实现；Qt ≥ 6.7 可用 `QFont.Tag("tnum")`）。

### 3.2 字号阶梯（基数 14，不是 16 —— 核查类界面密度高）

| 令牌 | 值 | 用途 |
|---|---|---|
| `font.size_2xs` | 11px | 单位、轴标签 |
| `font.size_xs` | 12px | 表头、辅助说明、状态栏 |
| `font.size_sm` | 13px | 表格正文、紧凑列表 |
| `font.size_base` | 14px | 正文、表单、按钮 |
| `font.size_lg` | 16px | 区块标题 |
| `font.size_xl` | 20px | 页面主标题 |
| `font.size_2xl` | 26px | 概览数字（本轮不用） |
| `font.size_3xl` | 32px | 大屏标题（本轮不用） |

**行高**：标题 1.25 · 正文 1.5 · **表格 1.35**。
**字重**：仅 400 / 500 / 600 —— 700 以上中文会糊。
**禁止**：正文小于 12px；用颜色单独表意；全大写强调（中文没有这个传统）。

---

## 4. 信息层级

四级足够，不再加第五级：

| 级 | 令牌 | 例子 |
|---|---|---|
| L1 页面标题 | 20px / 600 | 「本月质控指标口径比对」 |
| L2 区块标题 | 16px / 600 | 「差异矩阵」「归因待确认」 |
| L3 正文 / 表格正文 | 14px / 400、13px / 400 | 单元格、按钮、表单 |
| L4 辅助文字 | 12px / 400 | 表头、来源、时间、状态栏、错误说明 |

颜色承载层级差：L1/L2 用主文字，L3 用主文字，L4 用次要文字。
**一屏一个主角**：矩阵区占屏约 70%，抽屉 380px，左侧指标树 240px 固定；内容最大宽 1280px。

---

## 5. 留白与密度

- 间距栅格 4px 基数、8px 主格：`4 / 8 / 12 / 16 / 20 / 24 / 32 / 40`。
- 卡片内边距 16px，区块间距 24px，页面顶部留白 40px。
- 表格密度按**核查类高密度**：行高 32px、表头 40px、单元格左右内边距 8px；超过 200 行分页（每页 100 行）。
- 抽屉内部留白比矩阵宽一档（16px → 20px），让「要逐条读」的区域不显拥挤。

---

## 6. 七态落法

| 态 | 落法 |
|---|---|
| 默认 | `theme.qss` 中控件基础规则 |
| 悬停 | `:hover`（行悬停、菜单项、按钮、滚动条把手） |
| 按下 | `:pressed`（按钮 120ms 位移 1px + 底色加深） |
| 焦点可见 | `:focus` + 2px 主色描边（Qt 无 `:focus-visible`，统一用 `:focus`；禁用态仍保留焦点描边逻辑） |
| 禁用 | `:disabled`（底色转 muted、文字转 placeholder、边框转 border） |
| 选中 | `:selected`（选中底 + 主色文字；与悬停底色可区分） |
| 加载 | 控件级：按钮 `[busy="true"]` + 禁用；`QProgressBar` 走不确定态；状态栏显示当前阶段 |
| 空 · 错 | 文案级：状态栏与文案词典给**下一步动作**，不是一句「暂无数据」（文案清单见 `docs/ui-stack.md` 决策五） |

---

## 7. 动效与降级

四档时长**只允许在三处使用**：

| 令牌 | 时长 | 用处 |
|---|---|---|
| `motion.dur_1` | 120ms | 按钮按下位移 1px |
| `motion.dur_2` | 180ms | 矩阵行悬停 / 选中底色切换 |
| `motion.dur_3` | 240ms | 归因抽屉展开收起（`QPropertyAnimation` + `QEasingCurve.OutCubic`） |
| `motion.dur_4` | 320ms | 备用（本轮不使用） |

**降级策略（reduced-motion）**：
桌面端读 `QStyleHints.animationDuration()`——系统开启「减少动画」时返回 0，此时全部 `QPropertyAnimation` 的 `duration` 取 0，
直接落到终态（抽屉立刻展开到最终宽度，按钮按下无位移）。
**降级只改表现，不改功能路径**：抽屉仍能展开、按钮仍能按下、提交仍能提交。
Web 侧同源令牌在 `design-system/default/tokens.css` 的 `@media (prefers-reduced-motion: reduce)` 块里把四档归零。

不做：路由切换动画、装饰性循环动画、用动效掩盖加载慢、动 `width`/`height` 之外的几何属性。

---

## 8. 图标

**Lucide 离线 SVG**（ISC），打包进 `assets/icons/`，由 `QIcon` 加载，尺寸 14 / 16 / 20 三档。
**禁止 emoji 当图标**（`scripts/check_tokens.py` 与 `cf_ui_ref.py --audit` 都会扫）。
图标着色走 `QPalette` 单一入口，不做运行时任意改色，避免主题色漂移。

---

## 9. 已登记的偏离项

| 偏离 | 理由 |
|---|---|
| **只做浅色主题**，不做深色模式 | 本产品是月频 20–40 分钟的核查会话 + 托盘常驻，深色收益低而令牌翻倍成本高；浅色自身七态齐备，不以「只做浅色」交差 |
| **不引图表库** | 首版一屏一个主角 = 差异矩阵，没有趋势/饼图/仪表盘；将来若需要用 Qt 自带 `QChart`，同栈不新增依赖 |
| **图标用 Lucide 而非 Material Symbols** | Lucide 线条风格在 14px 密集表格状态图标下辨识度更好，打包成本更低 |
| **数值列用等宽字体族承载 tabular-nums** | Qt 无 `font-variant-numeric`；用等宽字形等价实现，右对齐兜底 |

---

## 10. 视觉验收

- 机检：`python3 ../cf_ui_ref.py --audit .` —— error 必须清零。
- 令牌自检：`python3 scripts/check_tokens.py` —— 裸色值 / 裸字号 / emoji / 控件覆盖 / 状态覆盖 / 对比度全查。
- 截图证据：`docs/screenshots/`（真实运行渲染，见收尾三段的第一段）。
- 概念对照：`docs/concepts/visual-target.md`（视觉目标）与 `docs/screenshots/`（实测）分列，README 写明两者差距。

### 已知的机检噪音（已核对，非缺陷）

| 机检项 | 现状 | 说明 |
|---|---|---|
| `NO_VISUAL_EVIDENCE` | error | 本条任务只出令牌层，真实截图在收尾三段的第一段（T52）采集，届时清零 |
| `PX_FONT_SIZE` | warn | 命中的是 `design-system/default/theme.qss`（渲染快照，**Qt 样式表**）。基线的「字号用 rem」是 **Web 端**规则（尊重浏览器字号偏好）；Qt 不支持 `rem` 单位，只支持 px / pt / em。Web 侧的同源导出 `design-system/default/tokens.css` 已按规范改用 `rem`（8 项字号全部 rem） |
