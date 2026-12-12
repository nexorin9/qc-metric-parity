"""主窗口：左侧指标树 · 中部差异矩阵 · 右侧归因抽屉 · 底部状态栏。

**一屏一个主角**：中部差异矩阵约占屏 70%；左侧指标树与右侧归因抽屉的宽度
都走令牌（``size.sidebar_width`` / ``size.drawer_width``），其余留给矩阵
（见 ``docs/DESIGN.md`` §4）。

骨架阶段：接内存中的固定示例数据，**不落业务逻辑**；
真实数据接线、确认写回与托盘常驻在后续任务完成。本条只负责把容器立起来：
七个状态（默认 / 悬停 / 按下 / 焦点可见 / 禁用 / 加载 / 空·错）都要看得见。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import List, Optional, Sequence

from PySide6.QtCore import QThread, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QTableView,
    QTextEdit,
    QToolBar,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..classify.classifier import CLASSIFICATIONS
from ..common.errors import QcMetricParityError
from ..engine.diff_matrix import DiffRow, write_matrix_csv
from ..theme import apply_theme, token_px
from . import copy as copy_module
from . import skeleton_data
from .attribution_drawer import AttributionDrawer
from .cell_delegate import DiffCellDelegate
from .diff_table_model import DiffMatrixModel, DiffMatrixProxy
from .icons import icon
from .inbox_watcher import InboxWatcher
from .state_panels import EmptyPanel, ErrorPanel, LoadingPanel
from .tray import TrayController

__all__ = ["MainWindow", "CompareWorker", "run_gui", "build_window"]

_APP_TITLE = "质控指标口径比对系统"
_EXPORT_PATH = "out/diff-matrix.csv"

#: 矩阵各列的内容驱动宽度（像素）。列宽由内容决定，不属于设计令牌范围。
#: 口径原句不在矩阵里占列 —— 它在右侧归因抽屉里逐条读（见 docs/concepts/visual-target.md）。
_COLUMN_WIDTHS = (84, 120, 112, 84, 92, 92, 76, 88)

#: 投递目录轮询间隔（毫秒）。这是 IO 轮询，不是动效，不走 motion 令牌。
INBOX_POLL_MS = 1000

#: 四步主路径的默认材料（样例随包分发；正式使用时由工具栏指定真实路径）
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_METRIC = _PROJECT_ROOT / "tests" / "samples" / "metric_one.sql"
_DEFAULT_NOTE = _PROJECT_ROOT / "tests" / "samples" / "caliber_note.txt"
_DEFAULT_SNAPSHOT = _PROJECT_ROOT / "tests" / "samples" / "platform_values.csv"


class CompareWorker(QThread):
    """在工作线程跑竖切；主线程只收结果，长任务不冻结界面。"""

    result_ready = Signal(object)
    failed = Signal(str, str)
    progress = Signal(str)

    def __init__(
        self,
        metric_path: Path,
        caliber_note_path: Path,
        platform_values_path: Path,
        out_dir: Path,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.metric_path = Path(metric_path)
        self.caliber_note_path = Path(caliber_note_path)
        self.platform_values_path = Path(platform_values_path)
        self.out_dir = Path(out_dir)
        self._cancelled = False

    def request_cancel(self) -> None:
        """取消只在阶段边界生效；已取到的结果不写库。"""
        self._cancelled = True

    def run(self) -> None:
        try:
            from ..pipeline import run_slice

            self.progress.emit("载入骨架")
            if self._cancelled:
                return
            self.progress.emit("载入公布值快照")
            result = run_slice(
                metric_path=self.metric_path,
                caliber_note_path=self.caliber_note_path,
                platform_values_path=self.platform_values_path,
                out_dir=self.out_dir,
            )
            if self._cancelled:
                return
            self.progress.emit("差异矩阵填充")
            self.result_ready.emit(result)
        except Exception as exc:  # 失败必须带错误码与建议，不静默吞掉
            code = exc.code if isinstance(exc, QcMetricParityError) else "E_EXEC_FAILED"
            self.failed.emit(code, str(exc))


class MainWindow(QMainWindow):
    """质控岗的桌面主窗口。"""

    def __init__(self, rows: Optional[Sequence[DiffRow]] = None, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("mainWindow")
        self.setWindowTitle(f"{_APP_TITLE} · {skeleton_data.METRIC_NAME}")
        self.resize(1440, 900)

        self._rows: List[DiffRow] = list(rows) if rows is not None else skeleton_data.skeleton_rows()
        self._metric_path = _DEFAULT_METRIC
        self._note_path = _DEFAULT_NOTE
        self._snapshot_path = _DEFAULT_SNAPSHOT
        self._note_text = (
            _DEFAULT_NOTE.read_text(encoding="utf-8") if _DEFAULT_NOTE.is_file() else ""
        )
        self._worker: Optional[CompareWorker] = None
        self._caliber_version = skeleton_data.CALIBER_VERSION

        self._build_menu()
        self._build_toolbar()
        self._build_central()
        self._build_status_bar()

        self._setup_tray_and_inbox()
        self.set_rows(self._rows)

    def _setup_tray_and_inbox(self) -> None:
        """常驻托盘 + 投递目录轮询：关窗口不退，新材料稳定后能看到。"""
        self.tray = TrayController(self)
        self.tray.set_window(self)
        self.inbox_dir = _PROJECT_ROOT / "inbox"
        self.inbox_watcher = InboxWatcher(self.inbox_dir, callback=self._on_inbox_event)
        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._poll_inbox)
        self._poll_timer.start(INBOX_POLL_MS)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        """关窗口只收进托盘；菜单里的「退出」才真正结束程序。"""
        if self.tray.quitting:
            event.accept()
        else:
            self.tray.on_close_event(event)

    def _poll_inbox(self) -> None:
        for event in self.inbox_watcher.poll():
            self.tray.notify_material_arrived(event.path.name)

    def _on_inbox_event(self, event) -> None:
        self.status_progress.setText(f"投递目录收到材料：{event.path.name}")

    # ---- 菜单 ------------------------------------------------------------
    def _build_menu(self) -> None:
        bar = self.menuBar()
        bar.setObjectName("appMenuBar")

        file_menu = QMenu("文件", self)
        export_action = file_menu.addAction(icon("table", "text_secondary"), "导出差异矩阵")
        export_action.triggered.connect(self.export_matrix)
        file_menu.addSeparator()
        quit_action = file_menu.addAction("退出")
        quit_action.triggered.connect(self.close)
        bar.addMenu(file_menu)

        view_menu = QMenu("视图", self)
        for name, slot in (
            ("显示指标树", self._toggle_tree),
            ("显示归因抽屉", self._toggle_drawer),
        ):
            action = view_menu.addAction(name)
            action.setCheckable(True)
            action.setChecked(True)
            action.triggered.connect(slot)
        bar.addMenu(view_menu)

        help_menu = QMenu("帮助", self)
        about = help_menu.addAction("关于")
        about.triggered.connect(self._show_about)
        bar.addMenu(help_menu)

    # ---- 工具栏 ----------------------------------------------------------
    def _build_toolbar(self) -> None:
        toolbar = QToolBar("主工具栏", self)
        toolbar.setObjectName("appToolBar")
        toolbar.setMovable(False)

        self.skeleton_button = self._tool_button("载入指标骨架", "list-tree")
        self.skeleton_button.setToolTip("第一步：载入本院指标骨架与两套口径参数向量")
        self.skeleton_button.clicked.connect(lambda: self.load_skeleton())
        toolbar.addWidget(self.skeleton_button)

        self.load_button = self._tool_button("载入平台公布值快照", "folder-open")
        self.load_button.setToolTip("第二步：载入上级下发的公布值快照与口径说明")
        self.load_button.clicked.connect(lambda: self.load_snapshot())
        toolbar.addWidget(self.load_button)

        self.compare_button = self._tool_button("一键对拍", "git-compare")
        self.compare_button.setToolTip("第三步：按两套口径各跑一遍，再逐格比出差异")
        self.compare_button.clicked.connect(self.run_compare)
        toolbar.addWidget(self.compare_button)

        spacer = QWidget(self)
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        toolbar.addWidget(spacer)

        self.export_button = self._tool_button("导出差异矩阵", "table")
        self.export_button.setToolTip("把当前看到的差异矩阵导出成 CSV")
        self.export_button.clicked.connect(self.export_matrix)
        toolbar.addWidget(self.export_button)

        self.addToolBar(toolbar)

    def _tool_button(self, text: str, icon_name: str) -> QToolButton:
        button = QToolButton(self)
        button.setText(text)
        button.setIcon(icon(icon_name, "text_secondary"))
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        return button

    # ---- 中央区域 --------------------------------------------------------
    def _build_central(self) -> None:
        root = QWidget(self)
        root.setObjectName("rootPane")
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(
            token_px("space", "4"), token_px("space", "4"),
            token_px("space", "4"), token_px("space", "4"),
        )
        root_layout.setSpacing(token_px("space", "4"))

        # 左侧：指标树
        self.tree = QTreeWidget(self)
        self.tree.setObjectName("metricTree")
        self.tree.setHeaderHidden(True)
        self.tree.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.tree.setFixedWidth(token_px("size", "sidebar_width"))
        self.tree.itemSelectionChanged.connect(self._on_tree_selection)
        root_layout.addWidget(self.tree)

        # 中间 + 右侧：矩阵与抽屉共用一个分割条（可拖动）
        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.setObjectName("mainSplitter")
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self._build_matrix_pane())
        self.splitter.addWidget(self._build_drawer_pane())
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setSizes([880, token_px("size", "drawer_width")])
        root_layout.addWidget(self.splitter, 1)

        self.setCentralWidget(root)

    def _build_matrix_pane(self) -> QWidget:
        pane = QWidget(self)
        pane.setObjectName("matrixPane")
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(token_px("space", "3"))

        # 标题区
        header = QHBoxLayout()
        header.setSpacing(token_px("space", "3"))
        title_box = QVBoxLayout()
        title_box.setSpacing(token_px("space", "1"))
        title = QLabel("本月质控指标口径比对", pane)
        title.setObjectName("pageTitle")
        title.setProperty("role", "pageTitle")
        title_box.addWidget(title)
        caption = QLabel("指标 × 口径维度 × 科室，逐格比出两端口径差在哪一格", pane)
        caption.setObjectName("pageCaption")
        caption.setProperty("role", "caption")
        title_box.addWidget(caption)
        header.addLayout(title_box)
        header.addStretch(1)

        self.period_box = QComboBox(pane)
        self.period_box.setObjectName("periodBox")
        self.period_box.addItems(["2026-09", "2026-06", "2026-03"])
        self.period_box.setToolTip("统计期间")
        header.addWidget(self.period_box)

        self.search_box = QLineEdit(pane)
        self.search_box.setObjectName("searchBox")
        self.search_box.setPlaceholderText("搜科室或维度")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.textChanged.connect(self._on_filter_changed)
        header.addWidget(self.search_box)

        self.class_box = QComboBox(pane)
        self.class_box.setObjectName("classBox")
        self.class_box.addItem("全部分类", "")
        for name in CLASSIFICATIONS:
            self.class_box.addItem(name, name)
        self.class_box.currentIndexChanged.connect(self._on_filter_changed)
        header.addWidget(self.class_box)

        layout.addLayout(header)

        # 矩阵与三态容器
        self.stack = QStackedWidget(pane)
        self.stack.setObjectName("matrixStack")

        self.table = QTableView(self)
        self.table.setObjectName("diffMatrix")
        self.model = DiffMatrixModel(self._rows, self)
        self.proxy = DiffMatrixProxy(self)
        self.proxy.setSourceModel(self.model)
        self.table.setModel(self.proxy)
        self.table.setItemDelegate(DiffCellDelegate(self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(False)
        self.table.setSortingEnabled(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(token_px("size", "row_height_md"))
        header_view = self.table.horizontalHeader()
        header_view.setObjectName("matrixHeader")
        header_view.setHighlightSections(False)
        header_view.setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        header_view.setFixedHeight(token_px("size", "header_height"))
        header_view.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header_view.setStretchLastSection(False)
        for index, width in enumerate(_COLUMN_WIDTHS):
            self.table.setColumnWidth(index, width)
        self.table.horizontalHeader().setSectionResizeMode(
            len(_COLUMN_WIDTHS) - 1, QHeaderView.ResizeMode.Stretch
        )
        self.table.setColumnHidden(len(_COLUMN_WIDTHS) - 1, False)
        self.table.selectionModel().selectionChanged.connect(self._on_cell_selected)
        self.stack.addWidget(self.table)

        self.loading_panel = LoadingPanel(self)
        self.loading_panel.action_triggered.connect(lambda _: self.cancel_compare())
        self.loading_panel.set_phase("compare")
        self.stack.addWidget(self.loading_panel)
        self.empty_panel = EmptyPanel(self)
        self.empty_panel.set_state("no_material")
        self.stack.addWidget(self.empty_panel)
        self.error_panel = ErrorPanel(self)
        self.error_panel.set_error("E_UNKNOWN")
        self.stack.addWidget(self.error_panel)

        layout.addWidget(self.stack, 1)

        # 页脚：分页
        footer = QHBoxLayout()
        footer.setSpacing(token_px("space", "2"))
        self.page_label = QLabel(pane)
        self.page_label.setObjectName("pageLabel")
        self.page_label.setProperty("role", "caption")
        footer.addWidget(self.page_label)

        self.prev_button = QToolButton(pane)
        self.prev_button.setObjectName("prevPageButton")
        self.prev_button.setIcon(icon("chevron-left", "text_secondary"))
        self.prev_button.setToolTip("上一页")
        self.prev_button.clicked.connect(self.model.prev_page)
        footer.addWidget(self.prev_button)

        self.next_button = QToolButton(pane)
        self.next_button.setObjectName("nextPageButton")
        self.next_button.setIcon(icon("chevron-right", "text_secondary"))
        self.next_button.setToolTip("下一页")
        self.next_button.clicked.connect(self.model.next_page)
        footer.addWidget(self.next_button)
        footer.addStretch(1)

        self.summary_label = QLabel(pane)
        self.summary_label.setObjectName("summaryLabel")
        self.summary_label.setProperty("role", "caption")
        footer.addWidget(self.summary_label)

        layout.addLayout(footer)
        return pane

    def _build_drawer_pane(self) -> QWidget:
        """右侧归因抽屉：展示证据、逐条采纳 / 驳回 / 改写与提交。"""
        drawer = AttributionDrawer(self._note_text, self)
        drawer.setObjectName("drawerPane")
        drawer.setFixedWidth(token_px("size", "drawer_width"))
        drawer.jump_to_cell.connect(self._focus_cell)
        drawer.submitted.connect(self._on_submit)
        drawer.item_accepted.connect(self._on_attribution_change)
        drawer.item_rejected.connect(self._on_rejection)
        drawer.item_rewritten.connect(self._on_rewrite)

        # 兼容骨架期的对象名：主窗口自检与截图脚本仍按这些名字取控件。
        self.drawer = drawer
        self.pending_label = drawer.pending_label
        self.quote_box = drawer.detail_box
        self.accept_button = drawer.accept_button
        self.reject_button = drawer.reject_button
        self.edit_button = drawer.rewrite_button
        self.submit_button = drawer.submit_button
        self.degraded_label = drawer.degraded_label
        return drawer

    # ---- 状态栏 ----------------------------------------------------------
    def _build_status_bar(self) -> None:
        bar = QStatusBar(self)
        bar.setObjectName("appStatusBar")
        self.setStatusBar(bar)

        self.status_caliber = QLabel(bar)
        self.status_caliber.setObjectName("statusCaliber")
        self.status_caliber.setProperty("role", "caption")
        bar.addWidget(self.status_caliber)

        self.status_progress = QLabel(bar)
        self.status_progress.setObjectName("statusProgress")
        self.status_progress.setProperty("role", "caption")
        bar.addWidget(self.status_progress)

        self.status_page = QLabel(bar)
        self.status_page.setObjectName("statusPage")
        self.status_page.setProperty("role", "caption")
        bar.addPermanentWidget(self.status_page)

    # ---- 四步主路径：载入骨架 → 载入快照 → 一键对拍 → 矩阵填充 ----------
    def load_skeleton(self, path: str | Path | None = None) -> bool:
        """第一步：载入指标骨架与两套口径向量，状态栏同步口径版本。"""
        candidate = Path(path) if path else self._metric_path
        if not candidate.is_file():
            self.show_error("E_EXEC_FAILED", f"指标骨架不存在：{candidate}")
            return False
        try:
            from ..caliber.definition import load_definition

            definition = load_definition(candidate)
        except QcMetricParityError as exc:
            self.show_error(exc.code, exc.message)
            return False
        self._metric_path = candidate
        self._caliber_version = (
            f"{definition.caliber_version} / {definition.platform_caliber_version}"
        )
        self.set_progress(text="第一步：骨架已载入")
        return True

    def load_snapshot(
        self, path: str | Path | None = None, note_path: str | Path | None = None
    ) -> bool:
        """第二步：载入平台公布值快照与口径说明。"""
        snapshot = Path(path) if path else self._snapshot_path
        if not snapshot.is_file():
            self.show_error("E_INPUT_MISSING_COLUMN", f"公布值快照不存在：{snapshot}")
            return False
        self._snapshot_path = snapshot
        note = Path(note_path) if note_path else self._note_path
        if note.is_file():
            self._note_path = note
            self._note_text = note.read_text(encoding="utf-8")
            self.drawer.set_source_text(self._note_text)
        self.set_progress(text="第二步：公布值快照已载入")
        return True

    def run_compare(self, out_dir: str | Path | None = None) -> bool:
        """第三步：在工作线程跑竖切，主线程不冻结。"""
        worker = CompareWorker(
            self._metric_path,
            self._note_path,
            self._snapshot_path,
            Path(out_dir) if out_dir else _PROJECT_ROOT / "out",
            self,
        )
        worker.progress.connect(self._on_compare_progress)
        worker.result_ready.connect(self._on_compare_finished)
        worker.failed.connect(self._on_compare_failed)
        worker.finished.connect(self._on_worker_finished)
        self._worker = worker
        self.show_loading("compare")
        self.set_progress(text="第三步：正在对拍")
        worker.start()
        return True

    def cancel_compare(self) -> None:
        """取消加载态：只在阶段边界生效。"""
        if self._worker is not None:
            self._worker.request_cancel()
        self.set_progress(text="对拍已取消")

    def _on_compare_progress(self, text: str) -> None:
        self.status_progress.setText(text)
        self.loading_panel.progress.setFormat(text)

    def _on_compare_finished(self, result) -> None:
        """第四步：用 DiffRow 列表填充差异矩阵并刷新状态栏。"""
        self._fill_matrix(result.rows)
        self.set_progress(text=f"第四步：差异矩阵已填充 · {result.total_cells} 格")
        self.tray.mark_compared()

    def _fill_matrix(self, rows: Sequence[DiffRow]) -> None:
        """把对拍结果灌进矩阵模型（与手动 set_rows 同一条路径）。"""
        self.set_rows(rows)

    def _on_compare_failed(self, code: str, message: str) -> None:
        self.show_error(code, message)
        self.status_progress.setText(f"对拍失败 [{code}]")

    def _on_worker_finished(self) -> None:
        self._worker = None

    def set_progress(self, version: str | None = None, text: str | None = None) -> None:
        """状态栏显示当前口径版本与进度。"""
        if version:
            self._caliber_version = version
            self.status_caliber.setText(copy_module.status_copy("caliber", version=version))
        if text:
            self.status_progress.setText(text)

    # ---- 归因动作 --------------------------------------------------------
    def _focus_cell(self, cell: str) -> None:
        """从归因抽屉跳回矩阵对应格（科室 · 维度）。"""
        dept, _, dimension = cell.partition(" · ")
        for row_index in range(self.model.rowCount()):
            row = self.model.row_at(row_index)
            if row is not None and row.dept == dept and row.dimension == dimension:
                proxy_index = self.proxy.mapFromSource(self.model.index(row_index, 0))
                self.table.selectRow(proxy_index.row())
                self.table.scrollTo(proxy_index)
                return

    def _on_attribution_change(self, item_id: str) -> None:
        self.status_progress.setText(f"归因已采纳：{item_id}")

    def _on_rejection(self, item_id: str, reason: str) -> None:
        self.status_progress.setText(f"归因已驳回（原因进审计链）：{item_id}")

    def _on_rewrite(self, item_id: str, before: object, after: object) -> None:
        self.status_progress.setText(f"归因已改写并重新逐字校验：{item_id}")

    def _on_submit(self) -> None:
        self.status_progress.setText("归因已全部确认，可提交整改任务")

    def export_view(self, degraded: bool | str = False, path: str | Path | None = None) -> Path:
        """按界面列子集 + 降级标记列导出（与所见一致）。"""
        from .exporter import export

        out_path = Path(path) if path else _PROJECT_ROOT / "out" / "diff-matrix-view.csv"
        try:
            result = export(self._rows, out_path, degraded)
        except QcMetricParityError as exc:
            self.show_error(exc.code, exc.message)
            raise
        self.status_progress.setText(f"视图差异矩阵已导出：{result}")
        return result

    # ---- 数据与状态 ------------------------------------------------------
    def set_rows(self, rows: Sequence[DiffRow]) -> None:
        """装入差异矩阵行，并刷新树、抽屉与状态栏。"""
        self._rows = list(rows)
        self.model.set_rows(self._rows)
        self._rebuild_tree()
        self._refresh_summary()
        self.drawer.set_source_text(self._note_text)
        self.drawer.set_rows(self._rows)
        self._show_matrix()

    def _rebuild_tree(self) -> None:
        self.tree.clear()
        root = QTreeWidgetItem(self.tree)
        root.setText(0, skeleton_data.METRIC_NAME)
        root.setToolTip(0, f"{skeleton_data.METRIC_CODE} · 统计期间 {skeleton_data.PERIOD}")
        for dept in skeleton_data.departments(self._rows):
            child = QTreeWidgetItem(root)
            child.setText(0, dept)
        root.setExpanded(True)
        self.tree.setCurrentItem(root)

    def _refresh_summary(self) -> None:
        summary: dict = {}
        for row in self._rows:
            key = row.verdict.classification
            summary[key] = summary.get(key, 0) + 1
        parts = " · ".join(f"{name} {count} 格" for name, count in summary.items())
        self.summary_label.setText(parts)

        pending = sum(1 for row in self._rows if row.attribution.matched)
        self.status_caliber.setText(
            copy_module.status_copy("caliber", version=self._caliber_version)
        )
        self.status_progress.setText(
            copy_module.status_copy("ready", cells=len(self._rows), pending=pending)
        )
        self.tray.set_status("已对拍")
        self.tray.set_pending(pending)
        self._refresh_page_label()

    def _refresh_page_label(self) -> None:
        self.page_label.setText(
            copy_module.status_copy(
                "page",
                page=self.model.current_page + 1,
                pages=self.model.page_count,
                total=self.model.total_rows,
            )
        )
        self.status_page.setText(self.page_label.text())
        self.prev_button.setEnabled(self.model.current_page > 0)
        self.next_button.setEnabled(self.model.current_page + 1 < self.model.page_count)

    def _show_matrix(self) -> None:
        if self.model.rowCount() == 0:
            self.empty_panel.set_state("no_result")
            self.stack.setCurrentWidget(self.empty_panel)
        else:
            self.stack.setCurrentWidget(self.table)

    def show_empty(self, key: str = "no_material") -> None:
        """切到空态（文案自带下一步动作）。"""
        self.empty_panel.set_state(key)
        self.stack.setCurrentWidget(self.empty_panel)

    def show_error(self, code: str, message: Optional[str] = None) -> None:
        """切到错态（错误码 + 建议动作）。"""
        self.error_panel.set_error(code, message)
        self.stack.setCurrentWidget(self.error_panel)

    def show_loading(self, phase: str = "compare") -> None:
        """切到加载态（当前阶段 + 可取消）。"""
        self.loading_panel.set_phase(phase)
        self.stack.setCurrentWidget(self.loading_panel)

    # ---- 交互 ------------------------------------------------------------
    def _on_filter_changed(self) -> None:
        keyword = self.search_box.text() if hasattr(self, "search_box") else ""
        classification = self.class_box.currentData() or ""
        self.model.set_filter(keyword, classification)
        self._refresh_page_label()
        self._show_matrix()

    def _on_tree_selection(self) -> None:
        item = self.tree.currentItem()
        if item is None:
            return
        text = item.text(0)
        if text == skeleton_data.METRIC_NAME:
            self.search_box.clear()
            return
        self.search_box.setText(text)

    def _on_cell_selected(self) -> None:
        indexes = self.table.selectionModel().selectedRows()
        if not indexes:
            return
        source_index = self.proxy.mapToSource(indexes[0])
        row = self.model.row_at(source_index.row())
        if row is None:
            return
        if row.attribution.quote:
            offset = "未知" if row.attribution.offset is None else str(row.attribution.offset)
            self.quote_box.setText(
                f"维度：{row.attribution.dimension_labels}\n"
                f"依据：{row.verdict.rule_ref}\n"
                f"原句：{row.attribution.quote}\n"
                f"字符偏移：{offset}\n"
                f"置信度：{row.verdict.confidence:.2f}"
            )
        else:
            self.quote_box.setText(
                f"这一格暂不下结论：{row.verdict.reason}\n依据：{row.verdict.rule_ref}"
            )

    def _toggle_tree(self) -> None:
        self.tree.setVisible(not self.tree.isVisible())

    def _toggle_drawer(self) -> None:
        drawer = self.splitter.widget(1)
        drawer.setVisible(not drawer.isVisible())

    def _show_about(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        QMessageBox.about(
            self,
            f"关于 {_APP_TITLE}",
            f"{_APP_TITLE}\n"
            f"{skeleton_data.METRIC_NAME}（{skeleton_data.METRIC_CODE}）\n"
            f"统计期间 {skeleton_data.PERIOD}\n"
            f"口径版本 {skeleton_data.CALIBER_VERSION}",
        )

    def export_matrix(self) -> None:
        """把当前差异矩阵导出成 CSV（写盘走引擎既有落盘函数，字段顺序与导出一致）。"""
        from pathlib import Path

        path = Path(_EXPORT_PATH)
        try:
            write_matrix_csv(self._rows, path)
        except Exception as exc:  # 落盘失败要看得见，不能静默
            self.show_error("E_OUTPUT_WRITE", str(exc))
            return
        self.status_progress.setText(f"差异矩阵已导出：{path}")


def build_window(rows: Optional[Sequence[DiffRow]] = None):
    """建好主题与主窗口（供自检与截图脚本复用）。

    返回 ``(app, window)``；若进程里已有 ``QApplication`` 则复用它。
    """
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv[:1])
    apply_theme(app)
    return app, MainWindow(rows)


def run_gui(argv: Optional[List[str]] = None) -> int:
    """启动桌面主窗口（本产品的交付形态：常驻窗口，不是跑一次就退的脚本）。"""
    app, window = build_window()
    window.show()
    return app.exec()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(run_gui())
