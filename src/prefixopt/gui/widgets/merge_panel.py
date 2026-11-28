"""Merge output + virtualized exact-duplicate provenance, kept separate."""

from html import escape
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableView,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..comparison_worker import ComparisonThread
from ..merge_audit import export_merge_audit, prepare_duplicate_clipboard


class MergeDuplicateModel(QAbstractTableModel):
    HEADERS = ("Reason", "Prefix", "Source / line", "Full original text", "Earlier match")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []

    def replace(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role != Qt.DisplayRole:
            return None
        return self.HEADERS[section] if orientation == Qt.Horizontal else section + 1

    @staticmethod
    def location(origin):
        return f"{origin.position} (JSON item)" if origin.is_json_item else str(origin.position)

    @staticmethod
    def source_label(origin):
        return "1 · NEW" if origin.source == 1 else "2 · OLD"

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or role not in (Qt.DisplayRole, Qt.ToolTipRole):
            return None
        row = self.rows[index.row()]
        return (row.reason, row.prefix,
                f"{self.source_label(row.origin)} · {self.location(row.origin)}", row.origin.text,
                f"{self.source_label(row.earlier)} · {self.location(row.earlier)}")[index.column()]


class MergePanel(QWidget):
    def __init__(self, output_panel, parent=None):
        super().__init__(parent)
        self.output_panel = output_panel
        self.audit = None
        self._allowed = False
        self._worker = None
        self._closing = False
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.summary = QLabel("Merge results will appear here.")
        self.summary.setWordWrap(True)
        root.addWidget(self.summary)
        self.tabs = QTabWidget()
        merged_page = QWidget()
        merged_layout = QVBoxLayout(merged_page)
        merged_layout.setContentsMargins(0, 0, 0, 0)
        merged_layout.addWidget(output_panel)
        self.tabs.addTab(merged_page, "Merged list")
        review = QWidget()
        review_layout = QVBoxLayout(review)
        self.explanation = QLabel(
            "Repeated prefix occurrences, including those with different comments. "
            "The text below is the full ORIGINAL input, before annotations. "
            "Comments in the merged list follow the existing Merge rules. "
            "One multi-prefix input line can be only partly redundant."
        )
        self.explanation.setWordWrap(True)
        review_layout.addWidget(self.explanation)
        self.model = MergeDuplicateModel(self)
        self.table = QTableView()
        from .matrix_delegate import MatrixItemDelegate
        self.table.setItemDelegate(MatrixItemDelegate(self.table))
        self.table.setMouseTracking(True)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setDefaultSectionSize(25)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        for index, width in enumerate((130, 145, 145, 400, 150)):
            self.table.setColumnWidth(index, width)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.selectionModel().currentRowChanged.connect(self._show_origin)
        review_layout.addWidget(self.table, 1)
        from .output_panel import ResultPlainTextEdit
        self.detail = ResultPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(135)
        self.detail.setPlaceholderText("Select a row to see both complete original lines.")
        review_layout.addWidget(self.detail)
        actions = QHBoxLayout()
        self.copy_duplicates = QPushButton("Copy duplicate lines")
        self.save_duplicates = QPushButton("Save duplicate lines…")
        self.save_audit = QPushButton("Save audit TSV…")
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self._cancel_export)
        self.cancel_button.hide()
        self.copy_duplicates.clicked.connect(self._copy_lines)
        self.save_duplicates.clicked.connect(lambda: self._save("lines"))
        self.save_audit.clicked.connect(lambda: self._save("tsv"))
        for button in (self.copy_duplicates, self.save_duplicates, self.save_audit, self.cancel_button):
            actions.addWidget(button)
        actions.addStretch()
        review_layout.addLayout(actions)
        self.status = QLabel()
        self.status.setWordWrap(True)
        review_layout.addWidget(self.status)
        self.tabs.addTab(review, "Duplicate lines · 0")
        root.addWidget(self.tabs, 1)
        self.set_export_allowed(False)

    def get_output_panel(self):
        return self.output_panel

    def set_export_allowed(self, allowed):
        self._allowed = allowed
        self.detail.set_copy_allowed(allowed)
        self.output_panel.set_export_allowed(allowed)
        if not allowed and self._worker is not None:
            self._worker.cancel()
        enabled = allowed and self.audit is not None and bool(self.audit.duplicates) and self._worker is None
        for button in (self.copy_duplicates, self.save_duplicates, self.save_audit):
            button.setEnabled(enabled)

    def set_result(self, result):
        self.clear_audit()
        self.audit = result.audit
        if self.audit is None:
            return
        audit = self.audit
        counts = audit.duplicate_counts
        names = " · ".join(f"{label}: {count:,}" for label, count in counts.items())
        equation = f"{audit.total_input:,} − {len(audit.duplicates):,}"
        if not result.keep_comments:
            equation += f" − {audit.nested_removed:,} − {audit.aggregation_reduction:,}"
        equation += f" = {result.total_count:,}."
        self.summary.setText(
            f"<b>Input prefixes: {audit.total_input:,}</b> "
            f"(NEW {audit.input_prefixes[0]:,} + OLD {audit.input_prefixes[1]:,}) "
            f"→ <b>Merged: {result.total_count:,}</b> "
            f"(vs OLD input: {result.total_count - audit.input_prefixes[1]:+,})<br>"
            f"Exact repeat occurrences: <b>{len(audit.duplicates):,}</b> · {escape(names)}<br>"
            + ("<b>Keep comments:</b> aggregation and nested removal are OFF. "
               if result.keep_comments else
               f"Nested prefixes removed: {audit.nested_removed:,} · "
               f"Aggregation reduction: {audit.aggregation_reduction:,}. ")
            + equation
        )
        self.summary.setToolTip("\n".join(f"{i + 1}: {name}" for i, name in enumerate(audit.source_names)))
        self.model.replace(audit.duplicates)
        self.tabs.setTabText(1, f"Duplicate lines · {audit.duplicate_line_count:,}")
        self.status.setText(
            f"{len(audit.duplicates):,} repeated prefix occurrences in "
            f"{audit.duplicate_line_count:,} input lines/items. Exports include all rows."
        )
        if audit.duplicates:
            self.table.selectRow(0)

    def clear_audit(self):
        if self._worker is not None:
            self._worker.cancel()
        self.audit = None
        self.model.replace([])
        self.detail.clear()
        self.summary.setText("Merge results will appear here.")
        self.tabs.setTabText(1, "Duplicate lines · 0")
        self.status.clear()
        self.set_export_allowed(self._allowed)

    @Slot(QModelIndex, QModelIndex)
    def _show_origin(self, current, _previous):
        if not current.isValid() or self.audit is None:
            self.detail.clear()
            return
        row = self.model.rows[current.row()]
        def title(origin):
            source = self.audit.source_names[origin.source - 1]
            name = "" if source in ("NEW", "OLD") else f" · {source}"
            suffix = "JSON item value (not a verbatim physical line)" if origin.is_json_item else "line"
            return f"{self.model.source_label(origin)}{name} · {suffix} {origin.position}"
        self.detail.setPlainText(
            f"Repeated: {title(row.origin)}\n{row.origin.text}\n\n"
            f"Earlier occurrence: {title(row.earlier)}\n{row.earlier.text}"
        )

    def _copy_lines(self):
        if (not self._allowed or self.audit is None or not self.audit.duplicates
                or self._worker is not None):
            return
        self._start_export("copy", prepare_duplicate_clipboard, self.audit)

    def _save(self, kind):
        if (not self._allowed or self.audit is None or not self.audit.duplicates
                or self._worker is not None):
            return
        audit = self.audit
        name, _ = QFileDialog.getSaveFileName(
            self, "Save full Merge audit" if kind == "tsv" else "Save original duplicate lines",
            "merge-audit.tsv" if kind == "tsv" else "merge-duplicates.txt",
            "TSV (*.tsv)" if kind == "tsv" else "Text (*.txt)",
        )
        if name and self._allowed and self.audit is audit:
            self._start_export("save", export_merge_audit, audit, Path(name), kind)

    def _start_export(self, action, function, *args):
        worker = ComparisonThread(function, *args, parent=self)
        worker.kwargs["cancelled"] = worker.is_cancelled
        worker._merge_action = action
        worker._merge_audit = self.audit
        self._worker = worker
        worker.result.connect(self._export_result, Qt.QueuedConnection)
        worker.error.connect(self._export_error, Qt.QueuedConnection)
        worker.finished.connect(self._export_finished, Qt.QueuedConnection)
        self.set_export_allowed(self._allowed)
        self.cancel_button.show()
        self.status.setText("Preparing complete duplicate export…")
        worker.start()

    @Slot(object)
    def _export_result(self, value):
        worker = self.sender()
        if (worker is not self._worker or self._closing or not self._allowed
                or worker.is_cancelled() or self.audit is not worker._merge_audit):
            return
        if worker._merge_action == "copy":
            if value.too_large:
                self.status.setText("Over 16 MiB — use Save duplicate lines… Clipboard unchanged.")
            elif value.text:
                QApplication.clipboard().setText(value.text)
                self.status.setText("Copied complete original duplicate lines.")
            else:
                self.status.setText("No duplicate lines. Clipboard unchanged.")
        else:
            self.status.setText("Saved complete Merge audit.")

    @Slot(str)
    def _export_error(self, message):
        worker = self.sender()
        if (not self._closing and self._allowed and worker is self._worker
                and self.audit is worker._merge_audit and not worker.is_cancelled()):
            self.status.setText("Export failed; see error message.")
            QMessageBox.warning(self, "Merge export", message.strip().splitlines()[-1])

    @Slot()
    def _export_finished(self):
        worker = self.sender()
        if worker is not self._worker:
            return
        self._worker = None
        self.cancel_button.hide()
        if worker.is_cancelled() and self.audit is worker._merge_audit and not self._closing:
            self.status.setText("Export cancelled; queued result ignored.")
        worker._merge_audit = None
        worker.dispose()
        self.set_export_allowed(self._allowed)

    def _cancel_export(self):
        if self._worker is not None:
            self._worker.cancel()
            self.status.setText("Cancelling export…")

    def shutdown(self):
        self._closing = True
        if self._worker is not None:
            self._worker.cancel()
            self._worker.wait()
