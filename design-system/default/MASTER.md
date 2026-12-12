# Design System Master File

> **LOGIC:** 本项目是 PySide6 桌面程序（单岗桌面工具 · 托盘常驻）。
> 界面代码只允许从 `src/qc_metric_parity/theme.py` 的 `TOKENS` 取值；
> 样式只允许改项目根 `theme.qss`（QSS 模板，双花括号占位符）。
> `design-system/` 下的文件是**令牌层的投影与快照**，供评审、审计与交接，不在运行路径上被直接读取（运行期读的是 `theme.py` + 项目根模板）。

**Project:** 质控指标口径比对系统（qc-metric-parity）
**Stack:** PySide6 6.x（QMainWindow + QSystemTrayIcon）
**Generated:** 2026-11-21（`python3 ../cf_ui_ref.py --design-system -p "质控指标口径比对系统" --query "clinical quality metric reconciliation desktop" --stack pyqt --out .`）
**Token files:** `tokens.json`（W3C design tokens）· `tokens.css`（CSS 投影）· `theme.qss`（由 `theme.py` 渲染的快照）
**Hard constraints:** `uis/UI_BASELINE.md`（冲突时以基线为准）
**Self-check:** `python3 ../cf_ui_ref.py --audit .`

---

## 改写记录（自动生成稿 → 基线改写稿）

自动生成器给的是一套面向 Web 营销页的默认稿，与本产品的桌面核查场景不符。
按 `uis/UI_BASELINE.md` 逐条改写，改动项与理由：

| 项 | 自动生成稿 | 改写后 | 依据 |
|---|---|---|---|
| 主色 | `#0284C7` 天蓝 | `#175CD3` 深蓝 | 基线 §4「主色只用于主按钮、选中态、关键数据」；ui-stack 决策二 |
| 中性层 | 无（背景 `#F0F9FF` 蓝调） | `#F7F8F8` / `#FFFFFF` / `#E3E7EA` / `#1A1F24` / `#5B6670` / `#98A2AC` | 基线 §4 中性色表 |
| 语义四色 | 仅 destructive `#DC2626` | danger `#B42318` · warning `#B54708` · success `#067647` · info `#175CD3` | 基线 §4 语义四色表 |
| 字体 | Outfit + Work Sans（Google Fonts 联网加载） | 中文系统栈（微软雅黑 / 苹方 / 思源黑体），不联网加载 | 基线 §2；院内网通常出不去 |
| 字号阶梯 | 12 / 16 / 18 / 24 | 11 / 12 / 13 / 14 / 16 / 20 / 26 / 32（正文基数 14，表格 13，表头 12） | 基线 §2 字号阶梯表 |
| 间距 | 4 / 8 / 16 / 24 / 32 / 48 / 64 | 4 / 8 / 12 / 16 / 20 / 24 / 32 / 40（8px 主格） | 基线 §3 |
| 动效 | 200ms 过渡 + GSAP 300–450ms 交错 | 四档 120 / 180 / 240 / 320ms，只允许三处使用 | 基线 §6 |
| 页面模式 | Hero + Features + CTA | 桌面三区骨架：指标树 \| 差异矩阵 \| 归因抽屉 | 基线 §1「一屏一个主角」 |
| 组件写法 | CSS class（`.btn-primary`） | QSS 选择器 + 动态属性（`QPushButton[variant="primary"]`） | 基线 §8 桌面端专项 |

> 生成器原稿保留在 `design-system/default/` 的同目录历史里由 git 记录；
> 本文件描述的是**交付态**令牌。

---

## Color Palette

| 角色 | Hex | 用途 |
|------|-----|------|
| 页面背景 | `#F7F8F8` | 窗口底、滚动区底 |
| 卡片背景 | `#FFFFFF` | 差异矩阵、归因抽屉面板 |
| 面板底 / 禁用底 | `#EEF1F3` | 分组框、禁用态 |
| 表头底 / 斑马纹 | `#FAFBFB` | 表头、隔行 |
| 行悬停底 | `#F1F4F6` | 行悬停、菜单项 |
| 选中底 | `#E8F0FD` | 行选中、标签页选中 |
| 分隔线 | `#E3E7EA` | 1px hairline（QSS 无 box-shadow，分层靠它） |
| 输入框边框 | `#C9D1D8` | 输入类控件边框 |
| 主文字 | `#1A1F24` | 正文 |
| 次要文字 | `#5B6670` | 说明、来源、时间、状态栏 |
| 占位文字 | `#98A2AC` | placeholder、禁用态文字 |
| 主色 | `#175CD3` | 主按钮、焦点环、选中态 |
| 主色 hover / pressed / disabled | `#1249B0` / `#0F3C91` / `#A9C0E8` | 按钮三态 |
| 焦点环 | `#175CD3` | 2px 描边 |
| danger | `#B42318` | 计算错误、危险动作 |
| warning | `#B54708` | 舍入差、待确认 |
| success | `#067647` | 一致、已闭环 |
| info | `#175CD3` | 口径合法差异（差异但不是错） |

**逐格底色（语义淡染）**：`danger_tint #FDE7E4`（算错）· `warning_tint #FDF0E3`（舍入差）· `info_tint #E8F0FD`（口径合法差异）· `neutral_tint #F0F2F4`（不可判定）。
**状态不靠颜色单独承载**：每格同时带状态文字，抽屉另有图标 + 文案（WCAG 1.4.1）。

---

## Typography

- **无衬线（界面全文）**：`"Microsoft YaHei", "PingFang SC", "Source Han Sans SC", "Noto Sans CJK SC", "WenQuanYi Micro Hei", system-ui, sans-serif`
- **等宽（数值列）**：`"Cascadia Mono", Consolas, "SF Mono", Menlo, ui-monospace, monospace`
- **字号阶梯**：`11 / 12 / 13 / 14 / 16 / 20 / 26 / 32`（正文 14，表格正文 13，表头 12，区块标题 16，页面标题 20）
- **行高**：标题 1.25 · 正文 1.5 · 表格 1.35
- **字重**：仅 400 / 500 / 600（700 以上中文发糊）
- **数字对齐**：矩阵全部数值列用等宽字形（`tabular-nums` 等价），并右对齐

---

## Spacing & Grid

`4 / 8 / 12 / 16 / 20 / 24 / 32 / 40`（4px 基数，8px 主格）。
布局骨架：左侧指标树 240px 固定 · 中部差异矩阵自适应（最大 1280px）· 右侧归因抽屉 380px。
表格：行高 32px（紧凑档）· 表头 40px · 超过 200 行分页（每页 100 行）。

---

## Radius & Elevation

圆角 `4 / 6 / 8 / 999`（按钮 6px）。
**QSS 不支持 box-shadow**：桌面端分层靠 hairline + 背景色深浅，不堆阴影。
阴影令牌（`shadow.sm/md/lg`）只登记语义，供 Web 投影使用。

---

## Component Specs（QSS 口径）

七态落法：**默认 / 悬停 `:hover` / 按下 `:pressed` / 焦点可见 `:focus` / 禁用 `:disabled` / 选中 `:selected`** 写进 `theme.qss`；
**加载**（按钮 `busy="true"` + `QProgressBar`）与**空·错**（状态栏与文案词典）属控件级行为，在 `theme.qss` 中以动态属性与状态栏样式承载。

| 控件 | 主色用法 | 关键状态 |
|---|---|---|
| `QPushButton` | `[variant="primary"]` 全屏仅一个主按钮 | hover/pressed/focus/disabled/busy |
| `QTableView` | 逐格 `[diffState="…"]` 语义淡染 | hover/selected/focus/disabled |
| `QHeaderView::section` | 中性底 + 12px 辅助文字 | hover/pressed/focus |
| `QLineEdit` | `[state="error"]` 红框 + 就近文案 | hover/focus/disabled/error |
| `QComboBox` | 面板与选中底 | hover/focus/disabled |
| `QTextEdit` | `[readOnly="true"]` 归因原句只读区 | hover/focus/disabled |
| `QCheckBox` | 指示器取主色 | hover/checked/focus/disabled |
| `QMenuBar` / `QMenu` | 菜单项 hover 底 | hover/pressed/selected/focus/disabled |
| `QToolBar` / `QToolButton` | 图标 16px | hover/pressed/checked/focus/disabled |
| `QTabBar` | 选中项主色文字 | hover/pressed/selected/focus/disabled |
| `QScrollBar` | 细滚动条 10px | handle hover/pressed |
| `QStatusBar` | 顶部 hairline + 12px 次要文字 | 常态 |
| `QProgressBar` | 主色 chunk | 常态 + 不确定态 |
| `QToolTip` | 深底浅字 | 常态 |
| `QGroupBox` / `QSplitter` / `QLabel` / `QDialog` / `QScrollArea` | 中性层 | 常态 + 角色化文字 |

**焦点环**：Qt 无 `:focus-visible`，统一用 `:focus` + 2px `border` 描边；禁用态仍保留焦点描边逻辑（`QStyle.State_Focus` 显式绘制）。

---

## Motion

| 令牌 | 时长 | 用处（本轮仅三处） |
|---|---|---|
| `--dur-1` | 120ms | 按钮按下位移 1px |
| `--dur-2` | 180ms | 矩阵行悬停 / 选中底色切换 |
| `--dur-3` | 240ms | 归因抽屉展开收起（`QPropertyAnimation`，`QEasingCurve.OutCubic`） |
| `--dur-4` | 320ms | 备用（视图切换，本轮不使用） |

**降级**：读取 `QStyleHints.animationDuration()`，系统开启「减少动画」时返回 0，全部动效直接落到终态；功能路径不受影响（抽屉仍能展开、按钮仍能按下）。
不做：路由动画、装饰性循环动画、用动效掩盖加载慢。

---

## Data Visualization

首版**不引图表库**：一屏一个主角 = 差异矩阵，没有趋势图 / 饼图 / 仪表盘。
若后续需要趋势，用 Qt 自带 `QChart`（同栈，不新增依赖，不引入第二套令牌）。
矩阵与导出的表格实现见 `docs/ui-stack.md` 决策五。

---

## 依据

`uis/UI_BASELINE.md`（§1 令牌先行 / §2 排版 / §3 栅格 / §4 色彩 / §5 组件 / §6 动效 / §8 桌面端 / §9 验收清单）·
`uis/modern-web-guidance/`（表格密度与焦点纪律）· `uis/ant-design/`（令牌分层与中后台表格惯例）·
`uis/shadcn-ui/`（七态样式）· `uis/govuk-frontend/`（错误就近提示）·
`uis/qdarkstyle/`（QSS 变量化写法参考，MIT）· `uis/pyqt-fluent-widgets/`（Qt 视觉参照，GPL-3.0，仅看结构不搬代码）。
