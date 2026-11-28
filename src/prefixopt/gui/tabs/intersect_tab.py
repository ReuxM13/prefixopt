"""Intersection GUI: address-space differences for 2+ sources; legacy self-check."""

import weakref
from html import escape
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, Slot
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..comparison import run_coverage
from ..comparison_worker import ComparisonThread
from ..output_formatter import format_prefixes
from ..services import run_intersect
from ..typography import TITLE_PT, font_style
from ..widgets.comparison_panel import ComparisonPanel
from ..widgets.input_panel import InputPanel
from ..widgets.split_output_panel import SplitOutputPanel
from .base_operation_tab import BaseOperationTab


class IntersectTab(BaseOperationTab):
    """Find precise missing address fragments, regardless of source count."""

    def __init__(self):
        super().__init__()
        self._shutting_down = False
        self._cancel_requested = False
        self._source_panels = []
        self._ready = {}
        self._source_names = {}
        self._sources = []
        self._names = []
        self._ui_ready = False
        self._has_result = False
        self._inputs_revision = 0
        self._run_revision = 0
        self._stale = False
        self._sidebar_width = 340
        self._workspace_sizes = [340, 960]
        self._source_sizes = [180, 440]
        self._source_layout_custom = False
        self._user_toggled_sources = False
        self._auto_collapsed = False

        # Keep the shared lifecycle, but replace its vertical/scrolling layout.
        self.scroll_area.takeWidget()
        self.scroll_area.setParent(self)
        self.scroll_area.hide()
        self.output_panel.setParent(self)
        self.output_panel.hide()
        self.control_widget.setMinimumWidth(280)
        self.control_layout.setSpacing(8)

        toolbar = QHBoxLayout()
        title = QLabel("Intersect")
        title.setStyleSheet(font_style(TITLE_PT, bold=True))
        toolbar.addWidget(title)
        self.sources_toggle = QToolButton()
        self.sources_toggle.setText("Sources")
        self.sources_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.sources_toggle.setCheckable(True)
        self.sources_toggle.setChecked(True)
        self.sources_toggle.setArrowType(Qt.LeftArrow)
        self.sources_toggle.setToolTip("Show or hide sources without discarding input")
        self.sources_toggle.toggled.connect(self._toggle_sources)
        toolbar.addWidget(self.sources_toggle)
        toolbar.addStretch()
        self.run_button = QPushButton("Run Intersect")
        self.run_button.setProperty("primary", True)
        self.run_button.setToolTip("Ctrl+R")
        self.cancel_run_button = QPushButton("Cancel")
        self.cancel_run_button.setEnabled(False)
        self.cancel_run_button.hide()
        self.cancel_run_button.clicked.connect(self._cancel_current_worker)
        toolbar.addWidget(self.run_button)
        toolbar.addWidget(self.cancel_run_button)
        self.root_layout.addLayout(toolbar)

        navigation = QWidget()
        nav_layout = QVBoxLayout(navigation)
        nav_layout.setContentsMargins(0, 0, 0, 0)
        self.sources_label = QLabel("Sources")
        nav_layout.addWidget(self.sources_label)
        self.source_list = QListWidget()
        self.source_list.setTextElideMode(Qt.ElideMiddle)
        self.source_list.setMinimumHeight(85)
        self.source_list.currentRowChanged.connect(self._select_source)
        self.source_list.itemDoubleClicked.connect(lambda _item: self._rename_source())
        self.source_list.setToolTip("Double-click or press F2 to rename a source")
        self.rename_shortcut = QShortcut(QKeySequence("F2"), self.source_list)
        self.rename_shortcut.setContext(Qt.WidgetShortcut)
        self.rename_shortcut.activated.connect(self._rename_source)
        nav_layout.addWidget(self.source_list, 1)
        buttons = QHBoxLayout()
        self.add_btn = QPushButton("+ Add")
        self.remove_btn = QPushButton("Remove")
        self.rename_btn = QPushButton("Rename…")
        self.rename_btn.setToolTip("Rename the selected source (F2 or double-click)")
        self.rename_btn.clicked.connect(self._rename_source)
        self.add_btn.clicked.connect(self._add_source_panel)
        self.remove_btn.clicked.connect(self._remove_source_panel)
        buttons.addWidget(self.add_btn)
        buttons.addWidget(self.remove_btn)
        buttons.addWidget(self.rename_btn)
        buttons.addStretch()
        nav_layout.addLayout(buttons)
        self.source_stack = QStackedWidget()
        self.source_stack.setMinimumWidth(0)
        self.source_splitter = QSplitter(Qt.Vertical)
        self.source_splitter.setChildrenCollapsible(False)
        self.source_splitter.addWidget(navigation)
        self.source_splitter.addWidget(self.source_stack)
        self.source_splitter.setStretchFactor(0, 0)
        self.source_splitter.setStretchFactor(1, 1)
        self.source_splitter.splitterMoved.connect(self._source_splitter_moved)
        self.control_layout.addWidget(self.source_splitter, 1)
        self.strict = QCheckBox("Strict mode")
        self.strict.setToolTip("Reject network prefixes with host bits set")
        self.strict.toggled.connect(self._mark_inputs_changed)
        self.control_layout.addWidget(self.strict)

        self.comparison = ComparisonPanel()
        self.split_output = SplitOutputPanel(
            report_title="Internal overlap report",
            output_title="Participating prefixes",
        )
        self.result_stack = QStackedWidget()
        self.result_stack.addWidget(self.comparison)
        self.result_stack.addWidget(self.split_output)
        result_area = QWidget()
        result_area.setMinimumWidth(0)
        result_area.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        result_layout = QVBoxLayout(result_area)
        result_layout.setContentsMargins(0, 0, 0, 0)
        self.stale_banner = QLabel(
            "Inputs changed — run Intersect again. Copy and export are disabled."
        )
        self.stale_banner.setWordWrap(True)
        self.stale_banner.setStyleSheet(
            "background:#513b13;color:#ffd28c;padding:8px;border-radius:4px;"
        )
        self.stale_banner.hide()
        result_layout.addWidget(self.stale_banner)
        result_layout.addWidget(self.result_stack, 1)
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self.control_widget)
        self.splitter.addWidget(result_area)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.splitterMoved.connect(self._remember_sidebar_width)
        self.root_layout.addWidget(self.splitter, 1)
        self.progress_panel.cancel_button.hide()
        self.root_layout.addWidget(self.progress_panel)
        self._add_source_panel()
        self._add_source_panel()
        self.source_list.setCurrentRow(0)
        self._ui_ready = True
        self.run_button.clicked.connect(self._run_intersect)
        QApplication.instance().aboutToQuit.connect(self._graceful_shutdown)
        QTimer.singleShot(0, self._apply_initial_sizes)

    @property
    def _error_display_widget(self):
        return self.result_stack.currentWidget()

    def get_split_output_panel(self):
        # Hidden stacked widgets can report zero sizes; never persist those.
        return (
            self.split_output
            if self.result_stack.currentWidget() is self.split_output
            else None
        )

    def get_splitter_widget(self):
        # Own versioned settings avoid applying legacy vertical splitter sizes.
        return None

    def _apply_initial_sizes(self):
        self.splitter.setSizes(self._workspace_sizes)
        self._resize_source_navigation()
        self._set_sources_visible(self.sources_toggle.isChecked(), manual=False)

    def _source_splitter_moved(self, *_):
        self._source_layout_custom = True

    def _resize_source_navigation(self):
        if self._source_layout_custom:
            self.source_splitter.setSizes(self._source_sizes)
        else:
            height = min(330, 65 + 48 * len(self._source_panels))
            self.source_splitter.setSizes(
                [height, max(200, self.source_splitter.height() - height)]
            )

    def _remember_sidebar_width(self, *_):
        if self.sources_toggle.isChecked() and self.splitter.sizes()[0] > 0:
            self._sidebar_width = self.splitter.sizes()[0]

    def _toggle_sources(self, visible):
        self._set_sources_visible(visible)

    def _set_sources_visible(self, visible, manual=True):
        if manual:
            self._user_toggled_sources = True
            self._auto_collapsed = False
        if not visible and self.control_widget.isVisible():
            width = self.splitter.sizes()[0]
            if width > 0:
                self._sidebar_width = width
        self.sources_toggle.blockSignals(True)
        self.sources_toggle.setChecked(visible)
        self.sources_toggle.setArrowType(Qt.LeftArrow if visible else Qt.RightArrow)
        self.sources_toggle.blockSignals(False)
        self.control_widget.setVisible(visible)
        if visible:
            total = max(self.splitter.width(), 640)
            width = min(self._sidebar_width, max(280, total - 400))
            self.splitter.setSizes([width, max(1, total - width)])

    def _adapt_width(self):
        if not self._has_result or self._user_toggled_sources:
            return
        if self.width() < 950 and self.sources_toggle.isChecked():
            self._set_sources_visible(False, manual=False)
            self._auto_collapsed = True
        elif self.width() >= 1100 and self._auto_collapsed:
            self._set_sources_visible(True, manual=False)
            self._auto_collapsed = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._adapt_width()

    def _expand_output(self):
        # Results never jump or change the user's manually chosen split ratio.
        self._result_received = True
        self._adapt_width()

    def _select_source(self, index):
        if 0 <= index < len(self._source_panels):
            self.source_stack.setCurrentIndex(index)

    @staticmethod
    def _clean_source_name(value):
        # Keep labels/TSV single-line; empty means automatic Source N/file name.
        return " ".join(value.split())[:120] if isinstance(value, str) else ""

    def _source_name(self, panel):
        custom = self._source_names.get(panel, "")
        if custom:
            return custom
        # Naming must not copy/scan a 100k-line pasted document again.
        source = panel.get_data_source() if panel.file_mode_radio.isChecked() else None
        return (
            source.name if isinstance(source, Path)
            else f"Source {self._source_panels.index(panel) + 1}"
        )

    def _set_source_name(self, panel, value):
        if panel not in self._source_panels:
            return
        name = self._clean_source_name(value)
        if name == self._source_names.get(panel, ""):
            return
        if name:
            self._source_names[panel] = name
        else:
            self._source_names.pop(panel, None)
        self._refresh_source(panel)
        # Old report/copy dialogs must not silently use obsolete names, even
        # when a rename happens while a comparison is still in flight.
        self._mark_inputs_changed()

    def _rename_source(self):
        index = self.source_list.currentRow()
        if not 0 <= index < len(self._source_panels):
            return
        panel = self._source_panels[index]
        name, accepted = QInputDialog.getText(
            self, "Rename source", "Source name (empty = automatic):",
            QLineEdit.Normal, self._source_names.get(panel, self._source_name(panel)),
        )
        if accepted:
            self._set_source_name(panel, name)

    def _add_source_panel(self):
        panel = InputPanel(
            title=f"Source {len(self._source_panels) + 1}",
            file_label="Source file",
            text_placeholder="Paste prefixes here…",
        )
        panel.set_detachable(False)
        tab_ref, panel_ref = weakref.ref(self), weakref.ref(panel)

        def source_changed():
            tab, source_panel = tab_ref(), panel_ref()
            if tab is not None and source_panel in tab._source_panels:
                tab._on_panel_source_changed(source_panel)

        panel.source_changed.connect(source_changed)
        self._source_panels.append(panel)
        self.source_stack.addWidget(panel)
        self.source_list.addItem(QListWidgetItem())
        self._refresh_source(panel)
        self.source_list.setCurrentRow(len(self._source_panels) - 1)
        if not self._source_layout_custom:
            self._resize_source_navigation()
        self._update_remove_button_state()
        self._update_run_state()
        self._mark_inputs_changed()

    def _refresh_source(self, panel):
        index = self._source_panels.index(panel)
        source = panel.get_data_source()
        self._ready[panel] = source is not None
        panel.set_title(self._source_names.get(panel) or f"Source {index + 1}")
        if isinstance(source, Path):
            name, detail, tooltip = source.name, "File", str(source)
        elif panel.text_mode_radio.isChecked():
            name = "Pasted text"
            lines = panel.text_edit.blockCount()
            detail = (
                f"Text · {lines:,} {'line' if lines == 1 else 'lines'}"
                if source
                else "Text · empty"
            )
            tooltip = f"Source {index + 1}: pasted text"
        else:
            name, detail, tooltip = "Choose a file", "File · empty", "No file selected"
        custom = self._source_names.get(panel)
        if custom:
            # Keep the underlying file/text identity visible as a tooltip.
            tooltip = f"{custom}\n{tooltip}"
            name = custom
        item = self.source_list.item(index)
        item.setText(f"{index + 1} · {name}\n{detail}")
        item.setToolTip(tooltip)
        item.setSizeHint(QSize(120, 48))
        self.sources_label.setText(f"Sources · {len(self._source_panels)}")

    def _on_panel_source_changed(self, panel):
        self._refresh_source(panel)
        self._update_run_state()
        self._mark_inputs_changed()

    def _remove_source_panel(self):
        if len(self._source_panels) <= 1:
            return
        index = max(0, self.source_list.currentRow())
        panel = self._source_panels.pop(index)
        self._ready.pop(panel, None)
        self._source_names.pop(panel, None)
        self.source_stack.removeWidget(panel)
        self.source_list.takeItem(index)
        panel.deleteLater()
        for remaining in self._source_panels:
            self._refresh_source(remaining)
        self.source_list.setCurrentRow(min(index, len(self._source_panels) - 1))
        if not self._source_layout_custom:
            self._resize_source_navigation()
        self._update_remove_button_state()
        self._update_run_state()
        self._mark_inputs_changed()

    def _update_remove_button_state(self):
        self.remove_btn.setEnabled(len(self._source_panels) > 1)

    def _update_run_state(self, *_):
        self.run_button.setEnabled(
            not self._is_running
            and bool(self._source_panels)
            and all(self._ready.get(panel, False) for panel in self._source_panels)
        )

    def _mark_inputs_changed(self, *_):
        if not self._ui_ready:
            return
        self._inputs_revision += 1
        if self._has_result:
            self._set_stale(True)
            self.progress_panel.set_state("Stale", "Inputs changed — run Intersect again.")

    def _set_stale(self, stale):
        self._stale = stale
        self.stale_banner.setVisible(stale)
        self.comparison.set_stale(stale)
        output = self.split_output.get_output_panel()
        output.set_export_allowed(self._has_result and not stale and not self._is_running)

    def _accept_result(self):
        self._has_result = True
        self._set_stale(self._inputs_revision != self._run_revision)
        self.progress_panel.set_state("Stale" if self._stale else "Ready")

    def _set_running_state(self, status_text):
        if not super()._set_running_state(status_text):
            return False
        self.run_button.setEnabled(False)
        self.cancel_run_button.setEnabled(True)
        self.cancel_run_button.show()
        return True

    def _restore_idle_state(self):
        super()._restore_idle_state()
        self._set_stale(self._stale)
        self.cancel_run_button.setEnabled(False)
        self.cancel_run_button.hide()
        self._update_run_state()

    def _run_intersect(self):
        if self._is_running or self._shutting_down:
            return
        self._sources = [panel.get_data_source() for panel in self._source_panels]
        if not self._sources or any(source is None for source in self._sources):
            return
        self._names = [self._source_name(panel) for panel in self._source_panels]
        self._cancel_requested = False
        self._run_revision = self._inputs_revision
        self._has_result = False
        self._set_stale(False)
        self.comparison.clear_report()
        self.split_output.clear_output()
        if len(self._sources) == 1:
            self.result_stack.setCurrentWidget(self.split_output)
            worker = ComparisonThread(
                run_intersect,
                self._sources[0],
                strict=self.strict.isChecked(),
                name1=self._names[0],
            )
            worker.kwargs["cancelled"] = worker.is_cancelled
            worker.signals.result.connect(self._on_self_result)
        else:
            self.result_stack.setCurrentWidget(self.comparison)
            self.comparison.set_report_text("Comparing address space…")
            worker = ComparisonThread(
                run_coverage, self._sources, self._names, strict=self.strict.isChecked()
            )
            worker.kwargs["cancelled"] = worker.is_cancelled
            worker.kwargs["status"] = worker.signals.status.emit
            worker.signals.result.connect(self._on_coverage_result)
        worker.setParent(self)
        worker.signals.status.connect(
            self.progress_panel.set_status, Qt.QueuedConnection
        )
        worker.signals.error.connect(self._on_error, Qt.QueuedConnection)
        self._start_worker(worker, "Reading sources…")

    @Slot(object)
    def _on_coverage_result(self, report):
        if self._shutting_down or self._cancel_requested:
            report.store.close()
            return
        self.comparison.set_report(report)
        self._accept_result()
        self._expand_output()
        self.progress_panel.set_status(
            "Inputs changed — run Intersect again."
            if self._stale
            else "Done. Address space compared."
        )

    @Slot(object)
    def _on_self_result(self, report):
        if self._shutting_down or self._cancel_requested:
            return
        self._accept_result()
        self._expand_output()
        pairs = report.partial_overlaps
        rows = "".join(
            f"<tr><td>{sub}</td><td>{parent}</td></tr>"
            for sub, parent, _, _ in pairs[:500]
        )
        self.split_output.set_report_html(
            f"<h3>Internal overlaps · {escape(report.name1)}</h3>"
            f"<p>{report.overlap_count:,} overlaps. Showing up to 500.</p>"
            "<table cellpadding='5'><tr><th>Subnet</th><th>Parent</th></tr>"
            + rows
            + "</table>"
        )
        self.split_output.set_output_text(format_prefixes(report.all_results, "list"))
        self.progress_panel.set_status(f"Done. {report.overlap_count:,} internal overlaps.")

    def _cancel_current_worker(self):
        # Do not unlock and start another run while the old worker is finishing.
        if self._current_worker is not None and self._is_running:
            self._cancel_requested = True
            self._current_worker.cancel()
            self.progress_panel.set_status("Cancelling…")

    def _start_worker(self, worker, status_text):
        if not self._set_running_state(status_text):
            worker.dispose()
            return False
        self._current_worker = worker
        worker.signals.cancelled.connect(self._on_worker_cancelled, Qt.QueuedConnection)
        worker.signals.finished.connect(self._on_worker_finished, Qt.QueuedConnection)
        worker.start()
        return True

    @Slot()
    def _on_worker_finished(self):
        worker = self._current_worker
        super()._on_worker_finished()
        self._sources = []
        if worker is not None:
            worker.dispose()
        if self._cancel_requested:
            self.progress_panel.set_state("Cancelled", "Cancelled")
            if self.comparison.report is None:
                self.comparison.set_report_text("Comparison cancelled.")

    def _on_error_cleanup(self):
        self.split_output.set_output_text("")

    def _graceful_shutdown(self):
        self._shutting_down = True
        if self._current_worker is not None:
            self._current_worker.cancel()
        # Wait until cancellation is acknowledged before unlinking result files.
        if self._current_worker is not None:
            self._current_worker.wait()
        self.comparison.release_report()

    def trigger_open(self):
        self._set_sources_visible(True)
        index = max(0, self.source_list.currentRow())
        self._source_panels[index].browse_button.click()

    def trigger_run(self):
        if self.run_button.isEnabled():
            self.run_button.click()

    def trigger_save(self):
        if self._stale:
            return
        if self.result_stack.currentWidget() is self.comparison:
            self.comparison.save_prefixes()
        else:
            self.split_output.get_output_panel().save_button.click()

    def trigger_copy(self):
        if self._stale:
            return
        if self.result_stack.currentWidget() is self.comparison:
            self.comparison.copy_prefixes()
        else:
            self.split_output.get_output_panel().copy_button.click()

    def save_settings(self):
        self._remember_sidebar_width()
        sizes = self.splitter.sizes()
        if not self.sources_toggle.isChecked():
            sizes = [
                self._sidebar_width,
                max(1, self.splitter.width() - self._sidebar_width),
            ]
        return {
            "strict": self.strict.isChecked(),
            "layout_version": 2,
            "workspace_sizes": sizes,
            "source_sizes": self.source_splitter.sizes(),
            "sources_visible": self.sources_toggle.isChecked(),
            "active_source": self.source_list.currentRow(),
            # Names and paths only; pasted text is never persisted.
            "sources": [
                {
                    "mode": "file" if panel.file_mode_radio.isChecked() else "text",
                    "path": panel.file_path_edit.text(),
                    "name": self._source_names.get(panel, ""),
                }
                for panel in self._source_panels
            ],
        }

    @staticmethod
    def _valid_sizes(value, fallback):
        if isinstance(value, (list, tuple)) and len(value) == 2:
            try:
                sizes = [int(part) for part in value]
                if all(part > 0 for part in sizes):
                    return sizes
            except (TypeError, ValueError, OverflowError):
                pass
        return fallback

    def load_settings(self, state):
        if not isinstance(state, dict) or self._is_running:
            return
        self.strict.setChecked(bool(state.get("strict", False)))
        configs = state.get("sources")
        if isinstance(configs, list) and configs:
            configs = configs[:128]
            while len(self._source_panels) > len(configs):
                self.source_list.setCurrentRow(len(self._source_panels) - 1)
                self._remove_source_panel()
            while len(self._source_panels) < len(configs):
                self._add_source_panel()
            for panel, config in zip(self._source_panels, configs):
                if not isinstance(config, dict):
                    continue
                self._set_source_name(panel, config.get("name", ""))
                panel.clear()
                if isinstance(config.get("path"), str) and config["path"]:
                    panel.set_file(Path(config["path"]))
                if config.get("mode") == "text":
                    panel.text_mode_radio.setChecked(True)
                else:
                    panel.file_mode_radio.setChecked(True)
        try:
            selected = int(state.get("active_source", 0))
        except (TypeError, ValueError, OverflowError):
            selected = 0
        self.source_list.setCurrentRow(
            max(0, min(selected, len(self._source_panels) - 1))
        )
        if state.get("layout_version") == 2:
            self._workspace_sizes = self._valid_sizes(
                state.get("workspace_sizes"), [340, 960]
            )
            self._source_sizes = self._valid_sizes(
                state.get("source_sizes"), [180, 440]
            )
            self._source_layout_custom = True
            self._sidebar_width = self._workspace_sizes[0]
            visible = state.get("sources_visible", True)
            self.sources_toggle.blockSignals(True)
            self.sources_toggle.setChecked(visible is not False)
            self.sources_toggle.blockSignals(False)
            self._user_toggled_sources = visible is False
        if not self._has_result:
            self.result_stack.setCurrentWidget(
                self.split_output if len(self._source_panels) == 1 else self.comparison
            )
        QTimer.singleShot(0, self._apply_initial_sizes)
