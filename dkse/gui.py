"""Qt desktop UI. Run with python -B -m dkse.gui."""
from .desktop import main

# Preserve the original module entry point without requiring Qt at startup.
if __name__ == "__main__":
    raise SystemExit(main())

from pathlib import Path
from concurrent.futures import Future
from datetime import datetime
from threading import Thread

from PySide6.QtGui import QAction, QKeySequence, QFont, QColor, QBrush, QDesktopServices, QIcon
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSettings, Qt, QTimer, QUrl
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMainWindow, QMenu, QMessageBox, QProgressBar, QPushButton, QScrollArea,
    QSizePolicy, QSplitter, QStackedWidget, QStyle, QTableView, QVBoxLayout, QWidget,
)

from .drives import load_drives
from .explorer import select_file
from .job import ScanJob
from .models import FolderStat
from .paths import io_path, root_path, same_root
from .scanner import io_error_kind
from .presentation import capacity_state, export_report, modified_text, size_text, warning_title, warning_reason
from .i18n import CATALOG, Message, msg, render

# Older releases used the folder key for every tip. Keep it for folders only.
FOLDER_TIP = "onboarding/folderTipDismissed"
FILE_TIP = "onboarding/fileTipDismissed"
EMPTY_TIP = "onboarding/emptyTipDismissed"
SCAN_TIPS = {
    FOLDER_TIP: "点击蓝色名称，直接查看该文件夹里的文件和子目录。\n右键点击文件夹名，可在文件资源管理器中打开。",
    FILE_TIP: "在「最大文件」中右键点击文件，\n选择「在文件资源管理器中定位」即可选中它。",
    EMPTY_TIP: "没有可显示的文件。拖入其他文件夹即可开始新扫描。",
}
LANGUAGE_KEY = "ui/language"
LANGUAGES = {"zh": "简体中文", "en": "English", "ja": "日本語"}


def language():
    return QApplication.instance().property("dkseLanguage") or "zh"


def translated(value):
    return render(value, language())


def error_message(error, *, writing=False):
    if not isinstance(error, OSError):
        return msg(str(error))
    kind = io_error_kind(error)
    return msg("写入失败" if writing and kind == "io_error" else warning_title(kind))


def bind(widget, attribute, value):
    """Keep the source message so visible controls can switch languages in place."""
    bindings = getattr(widget, "_messages", {})
    if isinstance(value, str) and value in CATALOG:
        value = msg(value)
    if isinstance(value, Message):
        bindings[attribute] = value
    else:
        bindings.pop(attribute, None)
    widget._messages = bindings
    widget.setProperty(attribute, translated(value))


def label(text, role="", wrap=False):
    widget = QLabel()
    bind(widget, "text", text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(role)
    widget.setWordWrap(wrap)
    return widget


def button(text, callback, role=""):
    widget = QPushButton()
    bind(widget, "text", text)
    widget.setObjectName(role)
    widget.clicked.connect(callback)
    return widget


def panel():
    widget = QFrame()
    widget.setObjectName("panel")
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(10)
    return widget, layout


class TableModel(QAbstractTableModel):
    """Sort a row index, keeping display cells and actions tied to the same record."""
    def __init__(self, headers, numeric=(), sort_fields=None):
        super().__init__()
        self.headers = headers
        self.numeric = numeric
        self.sort_fields = sort_fields or {}
        self.rows = []
        self.records = ()
        self.order = range(0)
        self.sort_column = -1
        self.sort_order = Qt.SortOrder.AscendingOrder

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def record(self, index):
        if index.isValid() and 0 <= index.row() < len(self.order):
            return self.records[self.order[index.row()]]
        return None

    def is_link(self, index):
        if index.column() != 0:
            return False
        item = self.record(index)
        return isinstance(item, FolderStat) and bool(item.path)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[self.order[index.row()]]
        if role in (Qt.ItemDataRole.FontRole, Qt.ItemDataRole.ForegroundRole, Qt.ItemDataRole.ToolTipRole) and self.is_link(index):
            if role == Qt.ItemDataRole.FontRole:
                font = QFont()
                font.setUnderline(True)
                return font
            if role == Qt.ItemDataRole.ForegroundRole:
                return QBrush(QColor("#3B82C4"))
            if role == Qt.ItemDataRole.ToolTipRole:
                return translated(msg("单击查看此文件夹的扫描结果")) + "\n" + str(row[1])
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return str(translated(row[index.column()]))
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return int(Qt.AlignmentFlag.AlignVCenter | (
                Qt.AlignmentFlag.AlignRight if index.column() in self.numeric else Qt.AlignmentFlag.AlignLeft
            ))
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return translated(msg(self.headers[section]))
        if role == Qt.ItemDataRole.InitialSortOrderRole and section in self.numeric:
            return Qt.SortOrder.DescendingOrder
        return None

    def _ordered_rows(self):
        column = self.sort_column
        indices = range(len(self.rows))
        if column < 0:
            return indices
        field = self.sort_fields.get(column)

        def key(i):
            if field:
                return getattr(self.records[i], field)
            return str(translated(self.rows[i][column])).casefold()

        return sorted(indices, key=key, reverse=self.sort_order == Qt.SortOrder.DescendingOrder)

    def sort(self, column, order=Qt.SortOrder.AscendingOrder):
        self.sort_column, self.sort_order = column, order
        if not self.rows:
            return
        new_order = self._ordered_rows()
        self.layoutAboutToBeChanged.emit()
        # Qt keeps the current cell and selections as persistent indexes.
        old = self.persistentIndexList()
        positions = {source: row for row, source in enumerate(new_order)} if old else {}
        new = [self.index(positions[self.order[i.row()]], i.column()) for i in old]
        self.order = new_order
        self.changePersistentIndexList(old, new)
        self.layoutChanged.emit()

    def replace(self, rows, records):
        self.beginResetModel()
        self.rows = rows
        self.records = records
        self.order = self._ordered_rows()
        self.endResetModel()


class LinkTableView(QTableView):
    """Fit translated headings and leave manually resized columns alone."""
    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self._widths = ()
        self._manual = set()
        self._fitting = False

    def set_widths(self, widths):
        header = self.horizontalHeader()
        header.setMinimumSectionSize(45)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self._widths = widths
        header.sectionResized.connect(self._column_resized)
        self.fit_columns()

    def _column_resized(self, column, old, new):
        if self._fitting:
            return
        self._manual.add(column)
        self.fit_columns()

    def fit_columns(self):
        if self._fitting:
            return
        self._fitting = True
        try:
            header = self.horizontalHeader()
            space = self.viewport().width()
            fill = None
            for column, width in enumerate(self._widths):
                if column not in self._manual:
                    if width is None:
                        fill = column
                        continue
                    self.setColumnWidth(column, max(width, header.sectionSizeHint(column)))
                space -= self.columnWidth(column)
            if fill is not None:
                self.setColumnWidth(fill, max(space, header.sectionSizeHint(fill)))
        finally:
            self._fitting = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_columns()

    def mouseMoveEvent(self, event):
        index = self.indexAt(event.position().toPoint())
        if self.model() is not None and self.model().is_link(index):
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.viewport().unsetCursor()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self.viewport().unsetCursor()
        super().leaveEvent(event)


class PathLabel(QLabel):
    """Keep the complete path available when the visible text is shortened."""
    def __init__(self):
        super().__init__()
        self.setObjectName("muted")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    def set_path(self, path):
        self.setToolTip(path)
        self.setText(self.fontMetrics().elidedText(path, Qt.TextElideMode.ElideMiddle, self.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.set_path(self.toolTip())


class ResultTable(QFrame):
    def __init__(self, title, headers, numeric=(), *, widths, sort_fields=None):
        super().__init__()
        self.setObjectName("panel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 10)
        heading = QHBoxLayout()
        heading.addWidget(label(title, "section"))
        self.count = label(msg("{0} 项", 0), "muted")
        heading.addStretch()
        heading.addWidget(self.count)
        layout.addLayout(heading)
        self.model = TableModel(headers, numeric, sort_fields)
        self.view = LinkTableView()
        self.view.setModel(self.model)
        self.view.setAlternatingRowColors(True)
        self.view.setShowGrid(False)
        self.view.setWordWrap(False)
        self.view.verticalHeader().hide()
        self.view.verticalHeader().setDefaultSectionSize(34)
        self.view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.view.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.view.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        header = self.view.horizontalHeader()
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        header.setSortIndicatorClearable(True)
        self.view.setSortingEnabled(True)
        self.view.set_widths(widths)
        self.empty = label("扫描完成后将在这里显示结果", "muted")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.view, 1)
        layout.addWidget(self.empty)
        self.setMinimumHeight(140)

    def bind_copy(self, handler):
        action = QAction(self.view)
        bind(action, "text", "复制完整路径")
        action.setShortcut(QKeySequence.StandardKey.Copy)
        action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        action.triggered.connect(handler)
        self.view.addAction(action)

    def replace(self, rows, empty_text="没有可显示的项目", *, records=()):
        self.model.replace(rows, records)
        self.view.viewport().unsetCursor()
        bind(self.count, "text", msg("{0} 项", f"{len(rows):,}"))
        bind(self.empty, "text", empty_text)
        self.empty.setVisible(not rows)


class MainWindow(QMainWindow):
    def __init__(self, *, refresh_drives=True, settings: QSettings | None = None):
        super().__init__()
        self.setWindowIcon(QIcon(str(Path(__file__).with_name("dkse.ico"))))
        self.settings = settings if settings is not None else QSettings(
            QSettings.Format.IniFormat, QSettings.Scope.UserScope, "DKSE", "DKSE"
        )
        self.dismissed_scan_tips = {
            key for key in SCAN_TIPS if self.settings.value(key, False, type=bool)
        }
        saved = self.settings.value(LANGUAGE_KEY, "zh", type=str)
        QApplication.instance().setProperty("dkseLanguage", saved if saved in LANGUAGES else "zh")
        self.setAcceptDrops(True)
        bind(self, "windowTitle", "DKSE — Disk Space Explorer")
        self.resize(1240, 850)
        self.setMinimumSize(1000, 720)
        self.job = None
        self.result_data = None
        self.snapshot = None
        self.drive_future = None
        self.partition_buttons = []
        self.closing = False
        root = QWidget()
        self.setCentralWidget(root)
        shell = QHBoxLayout(root)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(192)
        nav = QVBoxLayout(sidebar)
        nav.setContentsMargins(20, 30, 20, 22)
        brand = QHBoxLayout()
        brand.setSpacing(0)
        mark = label("", "brandIcon")
        mark.setFixedSize(25, 25)
        mark.setScaledContents(True)
        # Trim the desktop icon's transparent padding only in the wordmark.
        icon = self.windowIcon().pixmap(128, 128)
        pad = icon.width() // 9
        mark.setPixmap(icon.copy(icon.rect().adjusted(pad, pad, -pad, -pad)))
        brand.addWidget(mark)
        title = label("KSE", "brand")
        title.setAccessibleName("DKSE")
        brand.addWidget(title)
        brand.addStretch()
        nav.addLayout(brand)
        nav.addWidget(label("DISK SPACE EXPLORER", "muted"))
        nav.addSpacing(34)
        nav.addWidget(label("工作空间", "muted"))
        self.nav_buttons = []
        for index, text in enumerate(("硬盘状态概览", "扫描分析")):
            entry = button(text, lambda checked=False, i=index: self.show_page(i), "nav")
            entry.setCheckable(True)
            self.nav_buttons.append(entry)
            nav.addWidget(entry)
        nav.addStretch()
        self.language_picker = QComboBox()
        for code, name in LANGUAGES.items():
            self.language_picker.addItem(name, code)
        self.language_picker.setCurrentIndex(self.language_picker.findData(language()))
        bind(self.language_picker, "accessibleName", "语言")
        bind(self.language_picker, "toolTip", "语言")
        self.language_picker.currentIndexChanged.connect(self.change_language)
        nav.addWidget(self.language_picker)
        nav.addWidget(label("v0.2.1 · Python Edition", "muted"))
        shell.addWidget(sidebar)
        self.pages = QStackedWidget()
        shell.addWidget(self.pages, 1)
        self.build_overview()
        self.build_scan()
        self.statusBar().setSizeGripEnabled(False)
        self.show_page(0)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        if refresh_drives:
            self.refresh_drives()

    def change_language(self, index):
        QApplication.instance().setProperty("dkseLanguage", self.language_picker.itemData(index))
        for widget in [self, *self.findChildren(QWidget), *self.findChildren(QAction)]:
            for attribute, message in getattr(widget, "_messages", {}).items():
                widget.setProperty(attribute, translated(message))
        for table in self.findChildren(ResultTable):
            model = table.model
            model.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, model.columnCount() - 1)
            table.view.fit_columns()
            if model.rowCount():
                if model.sort_column >= 0 and model.sort_column not in model.sort_fields:
                    model.sort(model.sort_column, model.sort_order)
                model.dataChanged.emit(model.index(0, 0), model.index(model.rowCount() - 1, model.columnCount() - 1))
        if self.closing:
            self.statusBar().showMessage(self.status.text())
        else:
            self.statusBar().clearMessage()
        self.save_setting(LANGUAGE_KEY, language())

    def show_page(self, index):
        self.pages.setCurrentIndex(index)
        for i, widget in enumerate(self.nav_buttons):
            widget.setChecked(i == index)

    def show_startup_hint(self):
        self.statusBar().showMessage(translated(msg("启动时只能指定一个文件夹。请拖入一个文件夹开始扫描。")), 8000)

    def page_header(self, layout, title):
        layout.addWidget(label(title, "title"))
        layout.addSpacing(6)

    def build_overview(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 24, 24, 20)
        layout.setSpacing(12)
        self.page_header(layout, "硬盘状态概览")
        top = QHBoxLayout()
        self.drive_note = label("正在读取本机磁盘信息…", "muted", True)
        top.addWidget(self.drive_note, 1)
        self.refresh_button = button("刷新概览", self.refresh_drives)
        top.addWidget(self.refresh_button)
        layout.addLayout(top)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.drive_container = QWidget()
        self.drive_layout = QVBoxLayout(self.drive_container)
        self.drive_layout.setContentsMargins(0, 0, 0, 0)
        self.drive_layout.setSpacing(14)
        self.drive_layout.addStretch()
        scroll.setWidget(self.drive_container)
        layout.addWidget(scroll, 1)
        self.pages.addWidget(page)

    def refresh_drives(self):
        if self.drive_future is not None and not self.drive_future.done():
            return
        self.refresh_button.setEnabled(False)
        bind(self.drive_note, "text", "正在读取本机磁盘信息…")
        self.drive_future = Future()
        future = self.drive_future

        def run():
            try:
                future.set_result(load_drives())
            except Exception as error:
                future.set_exception(error)
        Thread(target=run, daemon=True, name="dkse-drives").start()
        self.start_polling()

    def render_drives(self, drives, note):
        self.partition_buttons = []
        while self.drive_layout.count() > 1:
            item = self.drive_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        visible_note = "" if note == "容量为可访问分区合计；不包含无盘符分区。" else note
        bind(self.drive_note, "text", visible_note if drives else "没有找到可读取的分区，请通过扫描页手动选择路径。")
        for drive in drives:
            card, layout = panel()
            heading = QHBoxLayout()
            names = ("USB 磁盘（型号未知）", "磁盘（型号未知）", "其他逻辑卷")
            heading.addWidget(label(msg("{}", msg(drive.name) if drive.name in names else drive.name), "section"), 1)
            detail_button = button("详情", lambda: None)
            heading.addWidget(detail_button)
            layout.addLayout(heading)
            layout.addWidget(label(msg("{0}  ·  {1}  ·  {2} 个卷", msg(drive.media), msg(drive.bus), len(drive.partitions)), "muted"))
            percentage, status = capacity_state(drive.total, drive.free)
            summary = QHBoxLayout()
            summary.addWidget(label(msg("已用 {0}  /  共 {1}", size_text(drive.used), size_text(drive.total))
                                    if drive.total else "容量未知"))
            summary.addStretch()
            if drive.total:
                summary.addWidget(label(msg("剩余 {0}   ·   {1}   ·   {2}", size_text(drive.free), f"{percentage:.1f}%", msg(status)),
                                        "warning" if percentage >= 70 else "muted"))
            layout.addLayout(summary)
            bar = QProgressBar()
            bar.setRange(0, 1000)
            bar.setValue(int(percentage * 10))
            bar.setTextVisible(False)
            layout.addWidget(bar)
            filesystems = sorted({p.filesystem for p in drive.partitions})
            fs_names = msg(", ".join("{}" for _ in filesystems), *(msg(fs) for fs in filesystems))
            lines = [
                msg("类型：{0}     连接：{1}", msg(drive.media), msg(drive.bus)),
                msg("文件系统：{0}", fs_names),
                msg("信息来源：{0} · 容量为下列分区合计", msg(drive.source)),
            ]
            if drive.media == "未知":
                lines.append(msg("设备未提供介质类型，无法确认 SSD 或 HDD。"))
            elif drive.source == "Windows 存储信息":
                lines.append(msg("SSD 或 HDD 类型根据设备报告的寻道开销推测。"))
            details = label(msg("\n".join("{}" for _ in lines), *lines), "muted", True)
            details.hide()
            detail_button.clicked.connect(lambda checked=False, d=details, b=detail_button: (
                d.setVisible(d.isHidden()), bind(b, "text", "返回" if d.isVisible() else "详情")))
            layout.addWidget(details)
            for partition in drive.partitions:
                row = QHBoxLayout()
                default_name = "本地磁盘" if drive.source == "Windows 存储信息" else "逻辑卷"
                row.addWidget(label(msg("{} {}", partition.path, partition.label or msg(default_name)), "section"))
                usage = msg("{}  ·  {} / {}", msg(partition.filesystem), size_text(partition.used),
                            size_text(partition.total)) if partition.total else msg(partition.filesystem)
                row.addWidget(label(usage, "muted"), 1)
                choose = button("选择此分区 →", lambda checked=False, p=partition.path: self.select_partition(p))
                choose.setEnabled(self.job is None)
                self.partition_buttons.append(choose)
                row.addWidget(choose)
                layout.addLayout(row)
                partition_percent, partition_status = capacity_state(partition.total, partition.free)
                usage_row = QHBoxLayout()
                partition_bar = QProgressBar()
                partition_bar.setObjectName("partitionUsage")
                bind(partition_bar, "accessibleName", msg("{0} 分区使用率", partition.path))
                partition_bar.setRange(0, 1000)
                partition_bar.setValue(round(partition_percent * 10))
                partition_bar.setTextVisible(False)
                if partition_percent >= 70:
                    partition_bar.setStyleSheet("QProgressBar::chunk { background: #D98A4A; }")
                usage_text = (
                    msg("{0}  ·  剩余 {1}  ·  {2}", f"{partition_percent:.1f}%", size_text(partition.free), msg(partition_status))
                    if partition.total > 0 else "容量未知"
                )
                bind(partition_bar, "toolTip", usage_text)
                usage_row.addWidget(partition_bar, 1)
                usage_row.addWidget(label(usage_text, "warning" if partition_percent >= 70 else "muted"))
                layout.addLayout(usage_row)
            self.drive_layout.insertWidget(self.drive_layout.count() - 1, card)

    def select_partition(self, path):
        if self.job is not None:
            return
        self.path.setText(path)
        self.show_page(1)
        self.path.setFocus()
        bind(self.status, "text", "已选择分区，确认路径后按回车即可扫描。")

    def build_scan(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 24, 24, 20)
        layout.setSpacing(12)
        layout.addWidget(label("扫描分析", "title"))
        controls, box = panel()
        box.setContentsMargins(16, 14, 16, 14)
        box.setSpacing(10)
        row = QHBoxLayout()
        self.path = QLineEdit()
        self.path.setAcceptDrops(False)  # Forward URLs to the window, even over this field.
        bind(self.path, "placeholderText", "输入文件夹路径，例如 D:\\Data")
        bind(self.path, "accessibleName", "扫描路径")
        self.path.setMinimumHeight(42)
        self.path.returnPressed.connect(self.start_scan)
        self.browse = self.path.addAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DirOpenIcon),
            QLineEdit.ActionPosition.TrailingPosition,
        )
        bind(self.browse, "text", "选择文件夹并立即扫描")
        self.browse.setShortcut(QKeySequence.StandardKey.Open)
        self.browse.triggered.connect(self.browse_folder)
        self.start = button("选择并扫描…", self.run_scan_action, "primary")
        self.start.setMinimumSize(156, 42)
        self.path.textChanged.connect(self.update_scan_button)
        row.addWidget(self.path, 1)
        row.addWidget(self.start)
        box.addLayout(row)
        self.up = button("↑ 返回上一级", self.scan_parent)
        self.up.setEnabled(False)
        bind(self.up, "toolTip", "返回上一级目录。超出本次扫描范围时会开始新扫描。")
        self.scan_tip = QFrame()
        self.scan_tip.setObjectName("scanTip")
        tip = QHBoxLayout(self.scan_tip)
        tip.setContentsMargins(10, 3, 7, 3)
        tip.setSpacing(10)
        icon = label("i", "tipIcon")
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setFixedSize(18, 18)
        tip.addWidget(icon)
        self.scan_tip_text = label("", wrap=True)
        tip.addWidget(self.scan_tip_text, 1)
        self.scan_tip_buttons = {}
        self.scan_tip_button = None
        for key in SCAN_TIPS:
            dismiss = button("知道了", lambda checked=False, k=key: self.dismiss_scan_tip(k))
            dismiss.hide()
            self.scan_tip_buttons[key] = dismiss
            tip.addWidget(dismiss)
        self.scan_tip.hide()
        box.addWidget(self.scan_tip)
        layout.addWidget(controls)
        metrics = QHBoxLayout()
        self.metrics = []
        for caption in ("已统计空间", "文件", "文件夹", "扫描耗时"):
            card, inner = panel()
            if caption == "已统计空间":
                bind(card, "toolTip", "按逻辑大小统计。硬链接按路径分别计入，稀疏或压缩文件可能大于实际占用。")
            inner.setContentsMargins(14, 8, 14, 8)
            inner.setSpacing(2)
            inner.addWidget(label(caption, "muted"))
            value = label("—", "compactMetric")
            inner.addWidget(value)
            self.metrics.append(value)
            metrics.addWidget(card)
        layout.addLayout(metrics)
        self.status = label("输入路径后按回车，或直接拖入文件夹。", "muted")
        self.status.setWordWrap(True)
        status_row = QHBoxLayout()
        status_row.setSpacing(16)
        status_row.addWidget(self.status, 1)
        layout.addLayout(status_row)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.current_path = PathLabel()
        status_row.addWidget(self.current_path, 2)
        vertical = QSplitter(Qt.Orientation.Vertical)
        horizontal = QSplitter(Qt.Orientation.Horizontal)
        for splitter in (vertical, horizontal):
            splitter.setChildrenCollapsible(False)
            splitter.setHandleWidth(6)
        self.folder_table = ResultTable("文件夹占用排行", ["名称", "路径", "大小", "占比"], (2, 3),
                                        widths=(104, None, 86, 74), sort_fields={2: "size", 3: "percentage"})
        self.folder_table.view.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        folder_navigation = QHBoxLayout()
        folder_navigation.addWidget(self.up)
        folder_navigation.addStretch()
        self.folder_table.layout().addLayout(folder_navigation)
        self.type_table = ResultTable("文件类型占用排行", ["扩展名", "文件数", "大小", "占比"], (1, 2, 3),
                                      widths=(None, 76, 84, 74), sort_fields={1: "file_count", 2: "size", 3: "percentage"})
        self.large_table = ResultTable("最大文件 TOP 50", ["文件名", "完整路径", "大小", "修改时间"], (2,),
                                       widths=(150, None, 96, 162), sort_fields={2: "size", 3: "modified_at"})
        self.folder_table.view.clicked.connect(self.activate_folder_link)
        enter = QAction(self.folder_table.view)
        enter.setShortcuts([QKeySequence(Qt.Key.Key_Return), QKeySequence(Qt.Key.Key_Enter)])
        enter.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        enter.triggered.connect(lambda: self.scan_folder(self.folder_table.view.currentIndex()))
        self.folder_table.view.addAction(enter)
        parent_action = QAction(self.folder_table.view)
        parent_action.setShortcuts([QKeySequence("Alt+Up"), QKeySequence("Backspace")])
        parent_action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        parent_action.triggered.connect(self.scan_parent)
        self.folder_table.view.addAction(parent_action)
        for table in (self.folder_table, self.large_table):
            table.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            table.view.customContextMenuRequested.connect(
                lambda point, t=table: self.result_menu(t, point))
            table.bind_copy(lambda checked=False, t=table: self.copy_result_path(t))
        bind(self.folder_table.view, "toolTip", "单击蓝色名称查看结果。右键可在文件资源管理器中打开。Ctrl+C 复制路径。")
        bind(self.large_table.view, "toolTip", "右键定位文件或复制完整路径。Ctrl+C 复制路径。")
        horizontal.addWidget(self.folder_table)
        horizontal.addWidget(self.type_table)
        self.folder_table.setMinimumWidth(360)
        self.type_table.setMinimumWidth(374)
        horizontal.setSizes([650, 350])
        horizontal.setStretchFactor(0, 65)
        horizontal.setStretchFactor(1, 35)
        vertical.addWidget(horizontal)
        vertical.addWidget(self.large_table)
        vertical.setSizes([580, 420])
        vertical.setStretchFactor(0, 58)
        vertical.setStretchFactor(1, 42)
        layout.addWidget(vertical, 1)
        footer = QHBoxLayout()
        self.warning_button = button("跳过项详情", self.show_warnings)
        self.warning_button.setEnabled(False)
        footer.addWidget(self.warning_button)
        footer.addStretch()
        self.export_md = button("导出 Markdown", lambda: self.export("md"))
        self.export_csv = button("导出 CSV", lambda: self.export("csv"))
        footer.addWidget(self.export_md)
        footer.addWidget(self.export_csv)
        layout.addLayout(footer)
        self.export_md.setEnabled(False)
        self.export_csv.setEnabled(False)
        self.pages.addWidget(page)

    def dismiss_scan_tip(self, key):
        if self.scan_tip.isHidden() or self.scan_tip_buttons[key] is not self.scan_tip_button:
            return
        self.scan_tip.hide()
        self.dismissed_scan_tips.add(key)
        self.save_setting(key, True)

    def save_setting(self, key, value):
        self.settings.setValue(key, value)
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            self.statusBar().showMessage(translated(msg("无法保存设置，本次更改仅在当前窗口生效。")), 5000)

    def scan_path(self, path):
        if self.job is not None or self.closing:
            return
        self.path.setText(path)
        self.show_page(1)
        self.start_scan()

    def dropped_path(self, event):
        if self.job is not None or self.closing or not event.possibleActions() & Qt.DropAction.CopyAction:
            return ""
        urls = event.mimeData().urls()
        if len(urls) != 1 or not urls[0].isLocalFile():
            return ""
        return urls[0].toLocalFile()

    def dragEnterEvent(self, event):
        if self.dropped_path(event):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event):
        path = self.dropped_path(event)
        if not path:
            event.ignore()
            return
        folder = Path(path)
        try:
            valid = folder.is_absolute() and Path(io_path(root_path(folder))).is_dir()
        except (OSError, ValueError):
            valid = False
        if not valid:
            self.statusBar().showMessage(translated(msg("请拖入一个可访问的文件夹。")), 4000)
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self.scan_path(str(folder))

    def browse_folder(self):
        if self.job is not None or self.closing:
            return
        path = QFileDialog.getExistingDirectory(self, translated(msg("选择要扫描的文件夹")), self.path.text())
        if path:
            self.scan_path(path)

    def run_scan_action(self):
        if self.job is not None:
            self.cancel_scan()
        else:
            self.start_scan()

    def update_scan_button(self):
        if self.job is not None:
            return
        path = self.path.text()
        if not path.strip():
            text = "选择并扫描…"
        elif self.result_data is not None and same_root(path, self.result_data.root_path):
            text = "重新扫描"
        else:
            text = "开始扫描"
        bind(self.start, "text", text)

    def set_busy(self, busy):
        for widget in (self.path, self.browse, *self.partition_buttons,
                       self.folder_table.view, self.type_table.view, self.large_table.view):
            widget.setEnabled(not busy)
        if busy:
            bind(self.start, "text", "取消扫描")
        else:
            self.start.setEnabled(True)
            self.update_scan_button()
        self.update_parent_button(busy)
        self.progress.setVisible(busy)
        self.export_md.setEnabled(not busy and self.result_data is not None)
        self.export_csv.setEnabled(not busy and self.result_data is not None)
        self.warning_button.setEnabled(not busy and self.result_data is not None
                                       and self.result_data.warning_count > 0)

    def update_parent_button(self, busy=False):
        root = Path(self.result_data.root_path) if self.result_data else None
        self.up.setEnabled(not busy and root is not None and root.parent != root)

    def scan_parent(self):
        if self.job is not None or self.result_data is None:
            return
        root = Path(self.result_data.root_path)
        if root.parent != root:
            self.browse_result(str(root.parent))

    def browse_result(self, path):
        if self.job is not None or self.closing:
            return
        result = self.snapshot.get(path) if self.snapshot is not None else None
        if result is None:
            # Going above the original scan root needs a new scan.
            self.scan_path(path)
            return
        self.display_result(result, self.snapshot, browsing=True)
        self.update_scan_button()

    def activate_folder_link(self, index):
        if self.folder_table.model.is_link(index):
            self.scan_folder(index)

    def scan_folder(self, index):
        if self.job is not None or self.result_data is None or not index.isValid():
            return
        item = self.folder_table.model.record(index)
        if item and item.path:
            self.browse_result(item.path)

    def result_path(self, table):
        if self.result_data is None or self.job is not None:
            return ""
        item = table.model.record(table.view.currentIndex())
        if item is None or table not in (self.folder_table, self.large_table):
            return ""
        return item.path or self.result_data.root_path

    def copy_result_path(self, table):
        path = self.result_path(table)
        if path:
            QApplication.clipboard().setText(path)
            # Keep the scan-completion/incompleteness status visible.
            self.statusBar().showMessage(translated(msg("已复制完整路径")), 3000)

    def open_folder_in_explorer(self):
        self.open_directory(self.result_path(self.folder_table))

    def reveal_file(self):
        path = self.result_path(self.large_table)
        if not path:
            return
        try:
            exists = Path(io_path(path)).is_file()
        except OSError:
            exists = False
        if not exists:
            QMessageBox.warning(self, translated(msg("无法定位文件")), translated(msg("文件不存在或无法访问。")))
            return
        if not select_file(path):
            self.open_directory(str(Path(path).parent))

    def open_directory(self, path):
        if not path:
            return
        try:
            if not Path(io_path(path)).is_dir():
                QMessageBox.warning(self, translated(msg("无法打开文件夹")), translated(msg("文件夹不存在或无法访问，可能已被移动或删除。")))
                return
            opened = QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        except OSError as error:
            QMessageBox.warning(self, translated(msg("无法打开文件夹")), translated(error_message(error)))
            return
        if not opened:
            QMessageBox.warning(self, translated(msg("无法打开文件夹")), translated(msg("未能启动文件资源管理器，请稍后重试。")))

    def result_menu(self, table, point):
        index = table.view.indexAt(point)
        if not index.isValid() or self.job is not None:
            return
        table.view.setCurrentIndex(index)
        menu = QMenu(self)
        if table is self.folder_table:
            open_action = menu.addAction(translated(msg("在文件资源管理器中打开")))
            open_action.setEnabled(bool(self.result_path(table)))
            open_action.triggered.connect(self.open_folder_in_explorer)
        else:
            reveal = menu.addAction(translated(msg("在文件资源管理器中定位")))
            reveal.setEnabled(bool(self.result_path(table)))
            reveal.triggered.connect(self.reveal_file)
        menu.addSeparator()
        copy = menu.addAction(translated(msg("复制完整路径")))
        copy.triggered.connect(lambda: self.copy_result_path(table))
        copy.setEnabled(bool(self.result_path(table)))
        if table is self.folder_table and self.result_data is not None:
            target = table.model.record(index).path
            scan_action = menu.addAction(translated(msg("扫描此文件夹")))
            scan_action.setEnabled(bool(target))
            scan_action.triggered.connect(lambda: self.scan_path(target))
        menu.exec(table.view.viewport().mapToGlobal(point))
        menu.deleteLater()

    def start_scan(self):
        if self.job is not None or self.closing:
            return
        path = self.path.text()
        if not path.strip():
            self.browse_folder()
            return
        # The worker checks and opens the root before its first progress event.
        # Until then keep all previous rows and metrics, with actions locked.
        self.job = ScanJob(path).start(keep_folders=True)
        self.start_polling()
        self.scan_tip.hide()
        if self.result_data is None:
            self.clear_results()
        self.set_busy(True)
        bind(self.status, "text", "正在扫描… 可随时取消，保留已读取的结果。")
        bind(self, "windowTitle", "DKSE — 扫描中")

    def clear_results(self):
        self.result_data = None
        self.snapshot = None
        self.warning_button.setEnabled(False)
        bind(self.warning_button, "text", "跳过项详情")
        for table in (self.folder_table, self.type_table, self.large_table):
            table.replace([], "正在扫描，结果将在完成后显示")
        for value in self.metrics:
            bind(value, "text", "—")
        self.current_path.set_path("")

    def cancel_scan(self):
        if self.job is not None and self.start.isEnabled():
            self.job.cancel()
            self.start.setEnabled(False)
            bind(self.start, "text", "正在停止…")
            bind(self.status, "text", "正在停止扫描… 等待当前文件系统操作完成。")

    def set_metrics(self, size, files, folders, elapsed):
        for widget, text in zip(self.metrics, (size_text(size), f"{files:,}", f"{folders:,}", f"{elapsed:.1f} s")):
            bind(widget, "text", text)

    def start_polling(self):
        if not self.timer.isActive():
            self.timer.start(100)

    def poll(self):
        if self.drive_future is not None and self.drive_future.done():
            try:
                self.render_drives(*self.drive_future.result())
            except Exception as error:
                bind(self.drive_note, "text", msg("无法读取磁盘信息：{0}", error_message(error)))
            self.drive_future = None
            self.refresh_button.setEnabled(True)
        if self.job is not None:
            progress = self.job.progress
            if progress is not None and not self.job.done:
                if self.result_data is not None:
                    self.clear_results()
                self.set_metrics(progress.total_size, progress.file_count, progress.folder_count, progress.elapsed_seconds)
                self.current_path.set_path(progress.current_path)
            if self.job.done:
                try:
                    self.display_result(self.job.result(), self.job.snapshot)
                except Exception as error:
                    failure = msg("扫描失败：{0}", error_message(error))
                    if self.result_data is not None:
                        failure = msg("{0}。仍显示上次扫描结果。", failure)
                    else:
                        self.current_path.set_path("")
                        for table in (self.folder_table, self.type_table, self.large_table):
                            table.replace([], "请检查路径后重新扫描")
                    bind(self.status, "text", failure)
                    bind(self, "windowTitle", "DKSE — 扫描失败")
                self.job = None
                self.set_busy(False)
                if self.closing:
                    self.close()
        if self.drive_future is None and self.job is None:
            self.timer.stop()

    def display_result(self, result, snapshot=None, *, browsing=False):
        self.result_data = result
        self.snapshot = snapshot
        self.path.setText(result.root_path)
        self.update_parent_button(self.job is not None)
        self.set_metrics(result.total_size, result.file_count, result.folder_count, result.elapsed_seconds)
        self.folder_table.replace(
            [(x.name if x.path else msg(x.name), x.path or msg("所选路径下的文件"), size_text(x.size), f"{x.percentage:.1f}%") for x in result.folders],
            records=result.folders,
        )
        self.type_table.replace(
            [(x.extension or msg("（无扩展名）"), f"{x.file_count:,}", size_text(x.size), f"{x.percentage:.1f}%")
             for x in result.file_types], records=result.file_types,
        )
        self.large_table.replace(
            [(x.name, x.path, size_text(x.size), msg(modified_text(x.modified_at))) for x in result.large_files],
            records=result.large_files,
        )
        state = msg("上次扫描结果" if browsing else "扫描完成")
        if result.was_cancelled:
            state = msg("已取消 · 结果不完整")
        elif result.warning_count:
            state = msg("{0} · {1} 个跳过项，结果不完整", state, f"{result.warning_count:,}")
        bind(self.status, "text", state)
        self.current_path.set_path(result.root_path)
        bind(self.warning_button, "text", msg("跳过项详情 · {0}", f"{result.warning_count:,}"))
        self.warning_button.setEnabled(result.warning_count > 0)
        self.show_scan_tip(result)
        bind(self, "windowTitle", msg("DKSE — {} | {}", state, size_text(result.total_size)))

    def show_scan_tip(self, result):
        if result.was_cancelled:
            self.scan_tip.hide()
            return
        if any(item.path for item in result.folders):
            key = FOLDER_TIP
        elif result.large_files:
            key = FILE_TIP
        else:
            key = EMPTY_TIP
        if key in self.dismissed_scan_tips:
            self.scan_tip.hide()
            return
        bind(self.scan_tip_text, "text", SCAN_TIPS[key])
        self.scan_tip_button = self.scan_tip_buttons[key]
        for tip_key, dismiss in self.scan_tip_buttons.items():
            dismiss.setVisible(tip_key == key)
        self.scan_tip.show()

    def show_warnings(self):
        if self.result_data is None or self.job is not None:
            return
        dialog = QDialog(self)
        bind(dialog, "windowTitle", "跳过项详情")
        dialog.resize(850, 450)
        layout = QVBoxLayout(dialog)
        layout.addWidget(label(msg("共 {0} 项，显示前 {1} 项。", f"{self.result_data.warning_count:,}", f"{len(self.result_data.warnings):,}"), "warning"))
        table = ResultTable("无法统计的路径", ["路径", "类型", "原因"], widths=(350, 110, None))
        layout.insertWidget(1, label(
            "这些内容未计入统计。权限不足表示系统拒绝访问；链接跳过表示未跟随特殊入口。", "muted", True))
        table.replace(
            [(x.path, msg(warning_title(x.kind)), warning_reason(x.kind, x.message, language=language()))
             for x in self.result_data.warnings], records=self.result_data.warnings,
        )
        table.view.resizeColumnToContents(1)
        layout.addWidget(table)
        footer = QHBoxLayout()
        hint = "选中一行，按 Ctrl+C 复制完整路径。"
        feedback = label(hint, "muted")

        def copy_warning_path():
            rows = table.view.selectionModel().selectedRows(0)
            if rows:
                QApplication.clipboard().setText(rows[0].data())
                bind(feedback, "text", "已复制完整路径")

        table.bind_copy(copy_warning_path)
        table.view.selectionModel().selectionChanged.connect(lambda: bind(feedback, "text", hint))
        footer.addWidget(feedback, 1)
        footer.addWidget(button("关闭", dialog.accept))
        layout.addLayout(footer)
        dialog.exec()
        dialog.deleteLater()

    def export(self, kind):
        if self.result_data is None or self.job is not None:
            return
        path, _ = QFileDialog.getSaveFileName(self, translated(msg("保存扫描报告")),
            f"Dkse_{datetime.now():%Y%m%d_%H%M%S}.{kind}", translated(msg("{0} 文件 (*.{1})", kind.upper(), kind)))
        if not path:
            return
        try:
            export_report(self.result_data, path, kind, language=language())
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, translated(msg("导出失败")), translated(error_message(error, writing=True)))
        else:
            bind(self.status, "text", msg("报告已导出：{0}", path))

    def closeEvent(self, event):
        if self.job is not None and not self.job.done and not self.closing:
            self.closing = True
            self.cancel_scan()
            bind(self.status, "text", "正在停止扫描。再次关闭可立即退出。")
            self.statusBar().showMessage(self.status.text())
            event.ignore()
        else:
            self.timer.stop()
            event.accept()
