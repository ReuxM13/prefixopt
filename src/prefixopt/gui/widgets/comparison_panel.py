"""Compact summary and a bounded, asynchronous QTableView presence matrix."""

import csv
import io
import threading
import weakref
from html import escape
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, Qt, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QTableView,
    QTextBrowser,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..comparison import (
    ComparisonFilter,
    CoverageReport,
    export_csv,
    export_direction_prefixes,
    prepare_prefix_clipboard,
    read_page,
)
from ..comparison_worker import ComparisonThread
from ..typography import TITLE_PT, configure_text_document, font_style


class PresenceModel(QAbstractTableModel):
    """Only the current page is materialized; no per-cell widget objects."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.names = []
        self.rows = []

    def replace(self, names, rows):
        self.beginResetModel()
        self.names = list(names)
        self.rows = list(rows)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.names) + 2

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role != Qt.DisplayRole:
            return None
        if orientation == Qt.Vertical:
            return section + 1
        return (
            ["Fragment", "IPs"] + [f"{i + 1} · {n}" for i, n in enumerate(self.names)]
        )[section]

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or index.row() >= len(self.rows):
            return None
        row, column = self.rows[index.row()], index.column()
        if role == Qt.DisplayRole:
            if column == 0:
                return row.prefix
            if column == 1:
                return f"{row.addresses:,}"
            return "✓" if row.mask & (1 << (column - 2)) else "—"
        if role == Qt.ForegroundRole and column >= 2:
            from ..theme import MATRIX
            present = bool(row.mask & (1 << (column - 2)))
            return QColor(MATRIX['mask'] if present else MATRIX['warning'])
        if role == Qt.TextAlignmentRole:
            return int(
                Qt.AlignVCenter | (Qt.AlignLeft if column == 0 else Qt.AlignCenter)
            )
        if role == Qt.ToolTipRole and column < 2:
            return row.prefix if column == 0 else f"{row.addresses:,} addresses"
        if role == Qt.ToolTipRole and column >= 2:
            state = "Present" if row.mask & (1 << (column - 2)) else "Absent"
            return f"{state} in source {column - 1}: {self.names[column - 2]}"
        return None


class PresenceTable(QTableView):
    """Keep the fragment and size visible when scrolling many sources."""

    def __init__(self, model, parent=None):
        super().__init__(parent)
        self.setModel(model)
        self._columns_initialized = False
        self._column_names = ()
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QTableView.SelectRows)
        self.setEditTriggers(QTableView.NoEditTriggers)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(28)
        self.setHorizontalScrollMode(QTableView.ScrollPerPixel)
        self.frozen = QTableView(self)
        self.frozen.setModel(model)
        self.frozen.setSelectionModel(self.selectionModel())
        self.frozen.setFocusPolicy(Qt.NoFocus)
        self.frozen.setEditTriggers(QTableView.NoEditTriggers)
        self.frozen.setSelectionBehavior(QTableView.SelectRows)
        self.frozen.setAlternatingRowColors(True)
        self.frozen.verticalHeader().hide()
        self.frozen.verticalHeader().setDefaultSectionSize(28)
        self.frozen.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.frozen.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.frozen.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.frozen.horizontalHeader().sectionResized.connect(
            self._frozen_column_resized
        )
        self.horizontalHeader().sectionResized.connect(self._column_resized)
        self.verticalScrollBar().valueChanged.connect(
            self.frozen.verticalScrollBar().setValue
        )
        self.frozen.verticalScrollBar().valueChanged.connect(
            self.verticalScrollBar().setValue
        )
        model.modelReset.connect(self.configure_columns)
        self.configure_columns()

    def configure_columns(self):
        if not self._columns_initialized:
            self.setColumnWidth(0, 235)
            self.setColumnWidth(1, 100)
            self._columns_initialized = True
        same_layout = tuple(self.model().names) == self._column_names
        for column in range(self.model().columnCount()):
            self.frozen.setColumnHidden(column, column >= 2)
            if column < 2:
                self.frozen.setColumnWidth(column, self.columnWidth(column))
            elif not same_layout:
                self.setColumnWidth(column, 120)
        self._column_names = tuple(self.model().names)
        self.frozen.show()
        self._geometry()

    def _column_resized(self, column, old, width):
        if column < 2:
            self.frozen.setColumnWidth(column, width)
            self._geometry()

    def _frozen_column_resized(self, column, old, width):
        if column < 2 and self.columnWidth(column) != width:
            self.setColumnWidth(column, width)

    def _geometry(self):
        self.frozen.setGeometry(
            self.frameWidth(),
            self.frameWidth(),
            min(self.columnWidth(0) + self.columnWidth(1), self.viewport().width()),
            self.viewport().height() + self.horizontalHeader().height(),
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._geometry()

    def scrollTo(self, index, hint=QTableView.EnsureVisible):
        horizontal = self.horizontalScrollBar().value()
        super().scrollTo(index, hint)
        if index.column() < 2:
            # Frozen columns must still support vertical keyboard navigation.
            self.horizontalScrollBar().setValue(horizontal)


class _TaskReceiver(QObject):
    """GUI-thread receiver; generation checks also reject already queued signals."""

    def __init__(self, panel, generation):
        super().__init__(panel)
        self.panel = weakref.proxy(panel)
        self.generation = generation

    @Slot(object)
    def result(self, value):
        if self.generation == self.panel._generation:
            self.panel._result(value)

    @Slot(str)
    def error(self, value):
        if self.generation == self.panel._generation:
            self.panel._error(value)

    @Slot(str)
    def status(self, value):
        if self.generation == self.panel._generation:
            self.panel.status.setText(value)

    @Slot()
    def finished(self):
        if self.generation == self.panel._generation:
            self.panel._finished()
        self.deleteLater()


class PrefixCopyDialog(QDialog):
    """Choose a directed difference without encoding pair choices in a huge menu."""

    def __init__(self, names, direction=(0, 1), parent=None):
        super().__init__(parent)
        self.setWindowTitle("Copy prefixes")
        self.action = "copy"
        layout = QVBoxLayout(self)
        hint = QLabel(
            "Plain CIDR list: present in the first source, absent from the second.\n"
            "Includes ALL pages. Table filters and IP/CIDR search do not apply."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        form = QFormLayout()
        self.present = QComboBox()
        self.absent = QComboBox()
        for i, name in enumerate(names):
            for combo in (self.present, self.absent):
                combo.addItem(f"{i + 1} · {name}", i)
        self.present.setCurrentIndex(direction[0])
        self.absent.setCurrentIndex(direction[1])
        form.addRow("Present in:", self.present)
        form.addRow("Absent in:", self.absent)
        layout.addLayout(form)
        self.swap_button = QPushButton("⇄ Reverse direction")
        self.swap_button.clicked.connect(self.swap_sources)
        layout.addWidget(self.swap_button)
        self.explanation = QLabel()
        layout.addWidget(self.explanation)
        actions = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.copy_button = actions.addButton(
            "Copy prefixes", QDialogButtonBox.ActionRole
        )
        self.save_button = actions.addButton("Save TXT…", QDialogButtonBox.ActionRole)
        self.copy_button.clicked.connect(self._copy)
        self.save_button.clicked.connect(self._save)
        actions.rejected.connect(self.reject)
        layout.addWidget(actions)
        self.present.currentIndexChanged.connect(self._validate)
        self.absent.currentIndexChanged.connect(self._validate)
        self._validate()

    def _validate(self, *_):
        different = self.present.currentData() != self.absent.currentData()
        self.copy_button.setEnabled(different)
        self.save_button.setEnabled(different)
        self.explanation.setText(
            "One prefix per line. No headers or table columns."
            if different
            else "Choose two different sources."
        )

    def swap_sources(self):
        first, second = self.present.currentIndex(), self.absent.currentIndex()
        self.present.setCurrentIndex(second)
        self.absent.setCurrentIndex(first)

    def _copy(self):
        self.action = "copy"
        self.accept()

    def _save(self):
        self.action = "save"
        self.accept()


class ComparisonPanel(QWidget):
    """One background task at a time; old filter requests are cancelled safely."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.report: Optional[CoverageReport] = None
        self.model = PresenceModel(self)
        self._worker = None
        self._generation = 0
        self._cancel = None
        self._pending_reload = False
        self._closing = False
        self._stale = False
        self._task_kind = ""
        self._cursors = [(0, None)]
        self._page_index = 0
        self._displayed_index = 0
        self._next_cursor = None
        self._selection = ComparisonFilter()
        self._direction = (0, 1)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        title = QLabel("Intersection Report")
        title.setStyleSheet(font_style(TITLE_PT, bold=True) + " padding: 6px 0;")
        heading = QHBoxLayout()
        heading.addWidget(title)
        heading.addStretch()
        self.statistics_toggle = QToolButton()
        self.statistics_toggle.setText("Source statistics")
        self.statistics_toggle.setCheckable(True)
        self.statistics_toggle.setArrowType(Qt.RightArrow)
        self.statistics_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.statistics_toggle.toggled.connect(self._toggle_statistics)
        heading.addWidget(self.statistics_toggle)
        root.addLayout(heading)
        self.overview = QLabel()
        self.overview.setWordWrap(True)
        self.overview.setTextFormat(Qt.RichText)
        root.addWidget(self.overview)
        self.summary = QTextBrowser()
        configure_text_document(self.summary)
        self.summary.setMaximumHeight(140)
        self.summary.setMinimumHeight(110)
        self.summary.setOpenExternalLinks(False)
        root.addWidget(self.summary)
        self.summary.hide()
        filters = QHBoxLayout()
        self.view_mode = QComboBox()
        self.view_mode.addItems(["Differences", "Common to all"])
        self.missing = QComboBox()
        self.missing.addItem("Absent in: any source", None)
        for combo in (self.view_mode, self.missing):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(11)
            combo.setMaximumWidth(220)
        self.missing.setMinimumContentsLength(18)
        self.missing.currentTextChanged.connect(self.missing.setToolTip)
        self.missing.setToolTip(self.missing.currentText())
        self.search = QLineEdit()
        self.search.setMinimumWidth(80)
        self.search.setPlaceholderText("Search IP / CIDR…")
        self.search.setToolTip(
            "Show only addresses inside this IP/CIDR (results are clipped)."
        )
        self.apply_button = QPushButton("Apply")
        filters.addWidget(self.view_mode)
        filters.addWidget(self.missing)
        filters.addWidget(self.search, 1)
        filters.addWidget(self.apply_button)
        root.addLayout(filters)
        self.table = PresenceTable(self.model)
        root.addWidget(self.table, 1)
        legend = QLabel(
            "✓ Present   — Absent   ·   500 rows per page; copying prefixes includes all pages."
        )
        legend.setWordWrap(True)
        root.addWidget(legend)
        footer = QHBoxLayout()
        self.previous = QPushButton("←")
        self.previous.setToolTip("Previous page")
        self.previous.setFixedWidth(32)
        self.next = QPushButton("→")
        self.next.setToolTip("Next page")
        self.next.setFixedWidth(32)
        self.page_label = QLabel("No result")
        self.prefix_copy_button = QToolButton()
        self.prefix_copy_button.setText("Copy…")
        self.prefix_copy_button.setPopupMode(QToolButton.MenuButtonPopup)
        self.prefix_copy_button.setToolTip("Copy all prefixes in a selected direction")
        copy_menu = QMenu(self.prefix_copy_button)
        self.copy_prefixes_action = copy_menu.addAction("Prefixes in a direction…")
        self.copy_prefixes_action.triggered.connect(self.copy_prefixes)
        self.copy_button = copy_menu.addAction("Table page (TSV)")
        self.prefix_copy_button.setMenu(copy_menu)
        self.save_menu_button = QToolButton()
        self.save_menu_button.setText("Save…")
        self.save_menu_button.setPopupMode(QToolButton.MenuButtonPopup)
        self.save_menu_button.setToolTip(
            "Save directed prefixes as TXT, or table as CSV"
        )
        save_menu = QMenu(self.save_menu_button)
        self.save_prefixes_action = save_menu.addAction(
            "Prefixes in a direction (TXT)…"
        )
        self.save_prefixes_action.triggered.connect(self.save_prefixes)
        self.save_button = save_menu.addAction("Table, all matching rows (CSV)…")
        self.save_menu_button.setMenu(save_menu)
        for button in (self.prefix_copy_button, self.save_menu_button):
            button.setStyleSheet("QToolButton { padding: 5px 10px; }")
        self.cancel_button = QPushButton("Cancel")
        for widget in (self.previous, self.next, self.page_label):
            footer.addWidget(widget)
        footer.addStretch()
        for widget in (
            self.prefix_copy_button,
            self.save_menu_button,
            self.cancel_button,
        ):
            footer.addWidget(widget)
        root.addLayout(footer)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self.view_mode.currentIndexChanged.connect(self.reload)
        self.missing.currentIndexChanged.connect(self.reload)
        self.search.returnPressed.connect(self.reload)
        self.apply_button.clicked.connect(self.reload)
        self.previous.clicked.connect(self._previous)
        self.next.clicked.connect(self._next)
        self.copy_button.triggered.connect(self.copy_page)
        self.prefix_copy_button.clicked.connect(self.copy_prefixes)
        self.save_button.triggered.connect(self.save_all)
        self.save_menu_button.clicked.connect(self.save_prefixes)
        self.cancel_button.clicked.connect(self.cancel_task)
        self._controls()
        self.set_report_text("Run Intersect to compare address coverage.")

    def _toggle_statistics(self, checked):
        self.statistics_toggle.setArrowType(Qt.DownArrow if checked else Qt.RightArrow)
        self.summary.setVisible(checked and self.report is not None)

    def set_stale(self, stale):
        self._stale = stale
        if stale and self._worker is not None and self._task_kind != "page":
            self.cancel_task()
        self._controls()

    def set_report_text(self, text):
        self.overview.setText(escape(text))
        self.summary.setPlainText(text)
        self.summary.hide()
        self.statistics_toggle.setEnabled(False)

    def clear_report(self, message=""):
        self.release_report()
        self._closing = False
        self._stale = False
        self.page_label.setText("No result")
        self.status.clear()
        self.set_report_text(message)

    def set_report(self, report):
        self.clear_report()
        self.report = report
        self._direction = (0, 1)
        self.missing.blockSignals(True)
        self.missing.clear()
        self.missing.addItem("Absent in: any source", None)
        for i, name in enumerate(report.names):
            self.missing.addItem(f"Absent in {i + 1}: {name}", i)
        self.missing.blockSignals(False)
        self.view_mode.blockSignals(True)
        self.view_mode.setCurrentIndex(0)
        self.view_mode.blockSignals(False)
        self.search.clear()
        rows = "".join(
            f"<tr><td>{i + 1} · {escape(name)}</td><td>{volume[4]:,}</td><td>{volume[6]:,}</td></tr>"
            for i, (name, volume) in enumerate(zip(report.names, report.volumes))
        )
        equal = not any(report.different.values())
        has_ipv6 = any(volume[6] for volume in report.volumes)
        common_text = f"<b>{report.common[4]:,}</b> IPv4"
        different_text = f"<b>{report.different[4]:,}</b> IPv4"
        if has_ipv6:
            common_text += f" / <b>{report.common[6]:,}</b> IPv6"
            different_text += f" / <b>{report.different[6]:,}</b> IPv6"
        self.overview.setText(
            f"<b>{'✓ Address space is identical' if equal else 'Address-space differences found'}</b><br>"
            f"Common to all: {common_text} · Different presence: {different_text}"
        )
        self.summary.setHtml(
            "<style>td,th {padding:3px 12px;text-align:left;} table {border-collapse:collapse;}</style>"
            "<table><tr><th>Source</th><th>Unique IPv4</th><th>Unique IPv6</th></tr>"
            + rows
            + "</table>"
        )
        self.statistics_toggle.setEnabled(True)
        self._toggle_statistics(self.statistics_toggle.isChecked())
        self.reload()

    def _controls(self):
        busy = self._worker is not None
        available = self.report is not None and not self._closing
        exporting = busy and self._task_kind != "page"
        self.previous.setEnabled(available and not busy and self._page_index > 0)
        self.next.setEnabled(available and not busy and self._next_cursor is not None)
        can_export = available and not busy and not self._stale
        self.copy_button.setEnabled(can_export and bool(self.model.rows))
        self.save_button.setEnabled(can_export)
        self.prefix_copy_button.setEnabled(can_export)
        self.copy_prefixes_action.setEnabled(can_export)
        self.save_prefixes_action.setEnabled(can_export)
        self.save_menu_button.setEnabled(can_export)
        self.cancel_button.setEnabled(busy)
        self.cancel_button.setVisible(busy)
        for widget in (self.view_mode, self.search, self.apply_button):
            widget.setEnabled(available and not exporting)
        self.missing.setEnabled(
            available and not exporting and self.view_mode.currentIndex() == 0
        )

    def reload(self, *_):
        if self.report is None or self._closing:
            return
        if self._worker is not None:
            if self._task_kind != "page":
                return
            self._pending_reload = True
            self.cancel_task()
            return
        selection = ComparisonFilter(
            common=self.view_mode.currentIndex() == 1,
            missing_source=self.missing.currentData()
            if self.view_mode.currentIndex() == 0
            else None,
            query=self.search.text(),
        )
        # Validate before clearing a useful existing page.
        if selection.query.strip():
            import ipaddress

            try:
                ipaddress.ip_network(selection.query.strip(), strict=False)
            except ValueError:
                self.status.setText("Enter a valid IPv4/IPv6 address or CIDR.")
                return
        self._selection = selection
        self._cursors = [(0, None)]
        self._page_index = 0
        self._displayed_index = 0
        self._next_cursor = None
        self.model.replace(self.report.names, [])
        self._load_page()

    def _start(self, kind, fn, *args):
        if self._stale and kind != "page":
            self.status.setText(
                "Inputs changed — run Intersect again before copying or exporting."
            )
            return
        self._cancel = threading.Event()
        self._task_kind = kind
        self._task_succeeded = False
        self._worker = ComparisonThread(
            fn, *args, parent=self, cancelled=self._cancel.is_set
        )
        if kind != "page":
            self._worker.kwargs["status"] = self._worker.signals.status.emit
        self._generation += 1
        receiver = _TaskReceiver(self, self._generation)
        self._worker.signals.result.connect(receiver.result, Qt.QueuedConnection)
        self._worker.signals.error.connect(receiver.error, Qt.QueuedConnection)
        self._worker.signals.status.connect(receiver.status, Qt.QueuedConnection)
        self._worker.signals.finished.connect(receiver.finished, Qt.QueuedConnection)
        self.status.setText(
            "Loading page…"
            if kind == "page"
            else "Preparing prefixes…"
            if kind == "prefix_copy"
            else "Exporting…"
        )
        self._controls()
        self._worker.start()

    def _load_page(self):
        self._start(
            "page",
            read_page,
            self.report,
            self._selection,
            self._cursors[self._page_index],
        )

    def _result(self, result):
        if self._closing:
            return
        if self._task_kind == "page":
            if self._cancel.is_set():
                return
            self._task_succeeded = True
            self._displayed_index = self._page_index
            self.model.replace(self.report.names, result.rows)
            self._next_cursor = result.next_cursor
            self.page_label.setText(
                f"Page {self._page_index + 1} · {len(result.rows):,} rows"
            )
            self.status.setText("No matching fragments." if not result.rows else "")
        elif self._task_kind == "prefix_copy":
            if self._cancel.is_set() or self._stale:
                return
            self._task_succeeded = True
            if result.too_large:
                self.status.setText(
                    "List exceeds the 16 MiB clipboard limit. Use Save… and then Save TXT…; clipboard unchanged."
                )
            elif not result.count:
                self.status.setText(
                    "No prefixes in this direction; clipboard unchanged."
                )
            else:
                QApplication.clipboard().setText(result.text)
                self.status.setText(
                    f"Copied {result.count:,} prefixes (all pages, no table columns)."
                )
        else:
            self._task_succeeded = True
            unit = "prefixes" if self._task_kind == "prefix_export" else "rows"
            self.status.setText(f"Saved {result:,} {unit}.")

    def _error(self, error):
        if "ComparisonCancelled:" in error:
            self.status.setText("Cancelled")
        elif not self._closing:
            self.status.setText(error.strip().splitlines()[-1])

    def _finished(self):
        if not self._task_succeeded:
            self._page_index = self._displayed_index
            if self._cancel is not None and self._cancel.is_set():
                self.status.setText("Cancelled")
        self._worker.dispose()
        self._worker = None
        self._cancel = None
        self._controls()
        if self._pending_reload and not self._closing:
            self._pending_reload = False
            self.reload()

    def _previous(self):
        if self._worker is None and self._page_index > 0:
            self._page_index -= 1
            self._load_page()

    def _next(self):
        if self._worker is None and self._next_cursor is not None:
            self._page_index += 1
            self._cursors = self._cursors[: self._page_index] + [self._next_cursor]
            self._load_page()

    def cancel_task(self):
        if self._cancel is not None:
            self._cancel.set()
            self.status.setText("Cancelling…")

    def copy_prefixes(self):
        self._prefix_action("copy")

    def save_prefixes(self):
        self._prefix_action("save")

    def _prefix_action(self, default_action):
        if (
            self.report is None
            or self._worker is not None
            or self._closing
            or self._stale
        ):
            return
        dialog = PrefixCopyDialog(self.report.names, self._direction, self)
        dialog.action = default_action
        dialog.setWindowTitle("Copy / save prefixes")
        dialog.copy_button.setDefault(default_action == "copy")
        dialog.save_button.setDefault(default_action == "save")
        accepted = dialog.exec() == QDialog.Accepted
        if accepted:
            self._direction = (
                dialog.present.currentData(),
                dialog.absent.currentData(),
            )
            action = dialog.action
        dialog.deleteLater()
        if not accepted:
            return
        first, second = self._direction
        if action == "copy":
            self._start(
                "prefix_copy", prepare_prefix_clipboard, self.report, first, second
            )
        else:
            path, _ = QFileDialog.getSaveFileName(
                self,
                "Save directed difference",
                f"only-{first + 1}-not-{second + 1}.txt",
                "Text (*.txt)",
            )
            if path:
                self._start(
                    "prefix_export",
                    export_direction_prefixes,
                    self.report,
                    first,
                    second,
                    Path(path),
                )

    def copy_page(self):
        if self.report is None or self._stale:
            return
        text = io.StringIO(newline="")
        writer = csv.writer(text, delimiter="\t")
        writer.writerow(
            ["Fragment", "IPs"]
            + [f"{i + 1}: {n}" for i, n in enumerate(self.report.names)]
        )
        for row in self.model.rows:
            writer.writerow(
                [row.prefix, row.addresses]
                + [
                    "✓" if row.mask & (1 << i) else "—"
                    for i in range(len(self.report.names))
                ]
            )
        QApplication.clipboard().setText(text.getvalue())

    def save_all(self):
        if self.report is None or self._worker is not None or self._stale:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export all matching rows", "intersect.csv", "CSV (*.csv)"
        )
        if path:
            self._start("export", export_csv, self.report, self._selection, Path(path))

    def release_report(self):
        """Stop readers BEFORE unlinking a store (also works on Windows)."""
        self._closing = True
        self._pending_reload = False
        self.cancel_task()
        if self._worker is not None:
            self._worker.wait()
            self._worker.dispose()
        # Disconnecting alone would not reject signals already queued by Qt.
        self._generation += 1
        self._worker = None
        self._cancel = None
        self.model.replace([], [])
        if self.report is not None:
            self.report.store.close()
            self.report = None
        self._controls()
