"""Shared horizontal workspace for non-Intersect operations.

Services and operation-specific validation/rendering stay in their own tabs.
This class owns layout, versioned geometry, invalidation and task lifetime.
Intersect deliberately keeps its independent, already tested workspace.
"""

from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QRadioButton,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..typography import TITLE_PT, font_style
from ..widgets.input_panel import InputPanel
from ..widgets.workspace_options import WorkspaceOptions
from .base_operation_tab import BaseOperationTab


class WorkspaceOperationTab(BaseOperationTab):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._workspace_ready = False
        self._layout_pending = True
        self._has_result = False
        self._stale = False
        self._revision = 0
        self._run_revision = 0
        self._cancel_requested = False
        self._shutting_down = False
        self._sidebar_width = 400
        self._workspace_sizes = [400, 900]
        self._user_toggled_inputs = False
        self._auto_collapsed = False
        self._input_panels = []
        self._run_buttons = []

    def _setup_splitter(self, output_widget):
        self._workspace_output = output_widget
        self._export_panel = (
            output_widget.get_output_panel()
            if hasattr(output_widget, "get_output_panel") else output_widget
        )
        self._export_panel.set_compact(True)
        self._export_panel.set_export_allowed(False)
        self.control_layout.setSpacing(8)
        self.control_layout.addStretch()
        self._input_filler_index = self.control_layout.count() - 1
        self.scroll_area.setMinimumWidth(0)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.scroll_area.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)

        toolbar = QHBoxLayout()
        title = QLabel(type(self).__name__.removesuffix("Tab"))
        title.setStyleSheet(font_style(TITLE_PT, bold=True))
        toolbar.addWidget(title)
        self.inputs_toggle = QToolButton()
        self.inputs_toggle.setText("Inputs")
        self.inputs_toggle.setCheckable(True)
        self.inputs_toggle.setChecked(True)
        self.inputs_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.inputs_toggle.setArrowType(Qt.LeftArrow)
        self.inputs_toggle.setToolTip("Show/hide inputs without discarding values")
        self.inputs_toggle.toggled.connect(self._toggle_inputs)
        toolbar.addWidget(self.inputs_toggle)
        toolbar.addStretch()
        self.run_actions = QWidget()
        actions = QHBoxLayout(self.run_actions)
        actions.setContentsMargins(0, 0, 0, 0)
        for attr in ("run_button", "optimize_run_button", "add_run_button"):
            button = getattr(self, attr, None)
            if button is not None:
                # Reparenting automatically removes it from its old layout.
                button.setParent(self.run_actions)
                actions.addWidget(button)
                self._run_buttons.append(button)
        toolbar.addWidget(self.run_actions)
        self.cancel_run_button = QToolButton()
        self.cancel_run_button.setText("Cancel")
        self.cancel_run_button.clicked.connect(self._cancel_current_worker)
        self.cancel_run_button.hide()
        toolbar.addWidget(self.cancel_run_button)
        self.progress_panel.cancel_button.hide()
        self.root_layout.addLayout(toolbar)

        result_area = QWidget()
        result_area.setMinimumWidth(0)
        result_area.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        result_layout = QVBoxLayout(result_area)
        result_layout.setContentsMargins(0, 0, 0, 0)
        self.stale_banner = QLabel()
        self.stale_banner.setWordWrap(True)
        self.stale_banner.setStyleSheet(
            "background:#513b13;color:#ffd28c;padding:8px;border-radius:4px;"
        )
        self.stale_banner.hide()
        result_layout.addWidget(self.stale_banner)
        result_layout.addWidget(output_widget, 1)
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self.scroll_area)
        self.splitter.addWidget(result_area)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.splitterMoved.connect(self._remember_sidebar)
        self.root_layout.addWidget(self.splitter, 1)
        self.root_layout.addWidget(self.progress_panel)
        QTimer.singleShot(0, self._apply_initial_sizes)

    def _finish_workspace(self):
        """Call after operation-specific signals/defaults have been installed."""
        self._input_panels = self.control_widget.findChildren(InputPanel)
        # Put two independent sources in selected-editor tabs, keeping their
        # actual widgets/state and the existing swap action intact.
        direct_inputs = [p for p in self._input_panels
                         if self.control_layout.indexOf(p) >= 0]
        if len(direct_inputs) == 2:
            self.source_tabs = QTabWidget()
            position = min(self.control_layout.indexOf(p) for p in direct_inputs)
            self._tabbed_inputs = direct_inputs
            for panel in direct_inputs:
                self.control_layout.removeWidget(panel)
                page = QWidget()
                page_layout = QVBoxLayout(page)
                page_layout.setContentsMargins(0, 0, 0, 0)
                page_layout.addWidget(panel)
                title = panel.title()
                if len(title) > 24:
                    title = title.split(" (")[0]
                full_title = panel.title()
                panel.set_title(title)
                panel.setToolTip(full_title)
                tab_index = self.source_tabs.addTab(page, title)
                self.source_tabs.setTabToolTip(tab_index, full_title)
            self.control_layout.insertWidget(position, self.source_tabs)
            self.source_tabs.currentChanged.connect(self._update_editor_space)
        for panel in self._input_panels:
            # A real layout host preserves the selected page/label on Pop out
            # and Dock back; direct reparenting from QStackedWidget removes it.
            parent = panel.parentWidget()
            if isinstance(parent, QStackedWidget):
                index, selected = parent.indexOf(panel), parent.currentIndex()
                parent.removeWidget(panel)
                page = QWidget()
                page_layout = QVBoxLayout(page)
                page_layout.setContentsMargins(0, 0, 0, 0)
                page_layout.addWidget(panel)
                parent.insertWidget(index, page)
                parent.setCurrentIndex(selected)
                panel.show()  # removeWidget() explicitly hid the editor.
            panel.set_compact(True)
            panel.source_changed.connect(self._mark_workspace_changed)
            panel.source_changed.connect(self._update_editor_space)
            panel.layout_changed.connect(self._update_editor_space)
        # Watch options/targets, but not the editors inside InputPanel: each
        # already has a single aggregate source_changed signal.
        for cls, signal_name in (
            (QLineEdit, "textChanged"), (QCheckBox, "toggled"),
            (QRadioButton, "toggled"), (QComboBox, "currentIndexChanged"),
            (QSpinBox, "valueChanged"),
        ):
            for widget in self.control_widget.findChildren(cls):
                if any(panel.isAncestorOf(widget) for panel in self._input_panels):
                    continue
                getattr(widget, signal_name).connect(self._mark_workspace_changed)
        mode_tabs = getattr(self, "mode_tabs", None)
        if mode_tabs is not None:
            mode_tabs.currentChanged.connect(self._mode_changed)
        for form in self.control_widget.findChildren(QFormLayout):
            form.setRowWrapPolicy(QFormLayout.WrapLongRows)
            form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        for checkbox in self.control_widget.findChildren(QCheckBox):
            text = checkbox.text()
            if text in ("Keep existing comments and append to the end",
                        "Keep existing Source 1 comments and append to the end"):
                checkbox.setText("Keep existing Source 1 comments" if "Source 1" in text
                                 else "Keep existing comments")
                checkbox.setToolTip(text)
        # Capture once: QWidget child order may change when a stacked page is
        # raised. Saving expansion by a fresh findChildren order swaps modes.
        self._option_groups = self.control_widget.findChildren(WorkspaceOptions)
        # Insertion of selected-source tabs can change the spacer's index.
        self._input_filler_index = self.control_layout.count() - 1
        for label in self.control_widget.findChildren(QLabel):
            if label.property("role") == "description":
                label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        for group in self._option_groups:
            group.toggle.toggled.connect(self._update_editor_space)
        target_stack = getattr(self, "target_stack", None)
        if target_stack is not None:
            target_stack.currentChanged.connect(self._update_editor_space)
        self._workspace_ready = True
        self._update_editor_space()
        self._sync_run_actions()
        QApplication.instance().aboutToQuit.connect(self._graceful_shutdown)

    def _mode_changed(self, *_):
        self._sync_run_actions()
        self._mark_workspace_changed()
        self._update_editor_space()

    def _update_editor_space(self, *_):
        if not self._workspace_ready or self._shutting_down:
            return
        # Give spare height to visible text editors, not an expanding bottom
        # spacer or a single-line target. Reset both pages when modes change.
        paths = []
        for panel in self._input_panels:
            widget = panel
            while widget is not self.control_widget:
                parent = widget.parentWidget()
                if parent is None or not self.control_widget.isAncestorOf(widget):
                    break  # Detached editor: its popup owns its dimensions.
                layout = parent.layout()
                if isinstance(layout, QBoxLayout) and layout.indexOf(widget) >= 0:
                    path = (layout, layout.indexOf(widget))
                    paths.append((panel, path))
                    layout.setStretch(path[1], 0)
                widget = parent
        active = [p for p in self._input_panels
                  if self.control_widget.isAncestorOf(p) and p.text_mode_radio.isChecked()
                  and p.isVisibleTo(self.control_widget)]
        for panel, (layout, index) in paths:
            if panel in active:
                layout.setStretch(index, 1)
        self.control_layout.setStretch(self._input_filler_index, 0 if active else 1)
        for name in ("source_tabs", "mode_tabs", "target_stack"):
            container = getattr(self, name, None)
            if container is None:
                continue
            page = container.currentWidget()
            expanding = any(page is p or page.isAncestorOf(p) for p in active)
            container.setMinimumHeight(0)
            if expanding:
                container.setMaximumHeight(16777215)
                container.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
            else:
                if page.layout() is not None:
                    page.layout().activate()
                extra = container.tabBar().sizeHint().height() + 8 if isinstance(container, QTabWidget) else 0
                container.setMaximumHeight(page.sizeHint().height() + extra)
                container.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.control_layout.invalidate()

    def _sync_run_actions(self):
        if hasattr(self, "mode_tabs"):
            optimize = self.mode_tabs.currentIndex() == 0
            self.optimize_run_button.setVisible(optimize)
            self.add_run_button.setVisible(not optimize)
        self.run_actions.setEnabled(not self._is_running and not self._shutting_down)

    def _mark_workspace_changed(self, *_):
        if not self._workspace_ready:
            return
        self._revision += 1
        if self._has_result:
            self._stale = True
            self._refresh_export_state()
            self.progress_panel.set_state("Stale", "Inputs changed — run again.")
        self._sync_run_actions()

    def _refresh_export_state(self):
        allowed = self._has_result and not self._stale and not self._is_running
        self._export_panel.set_export_allowed(allowed)
        if (self._workspace_output is not self._export_panel
                and hasattr(self._workspace_output, "set_export_allowed")):
            self._workspace_output.set_export_allowed(allowed)
        message = "Inputs changed — run again. Copy and save are disabled."
        self.stale_banner.setText(message)
        self.stale_banner.setVisible(self._has_result and self._stale)

    def _remember_sidebar(self, *_):
        if (not self._layout_pending and self.inputs_toggle.isChecked()
                and self.splitter.sizes()[0] > 0):
            self._sidebar_width = self.splitter.sizes()[0]

    def _toggle_inputs(self, visible):
        self._set_inputs_visible(visible, manual=True)

    def _set_inputs_visible(self, visible, manual=False):
        if manual:
            self._user_toggled_inputs = True
            self._auto_collapsed = False
        if not visible and self.scroll_area.isVisible():
            width = self.splitter.sizes()[0]
            if width > 0:
                self._sidebar_width = width
        self.inputs_toggle.blockSignals(True)
        self.inputs_toggle.setChecked(visible)
        self.inputs_toggle.setArrowType(Qt.LeftArrow if visible else Qt.RightArrow)
        self.inputs_toggle.blockSignals(False)
        self.scroll_area.setVisible(visible)
        if visible:
            total = max(self.splitter.width(), 640)
            width = min(self._sidebar_width, max(280, total - 320))
            self.splitter.setSizes([width, max(1, total - width)])

    def showEvent(self, event):
        super().showEvent(event)
        if self._layout_pending:
            QTimer.singleShot(0, self._apply_initial_sizes)

    def _apply_initial_sizes(self):
        if not self.isVisible():
            self._layout_pending = True
            return
        self._layout_pending = False
        visible = self.inputs_toggle.isChecked()
        if not visible:
            # Do not overwrite a saved hidden sidebar width with a transient
            # pre-layout size, or normalize it against the full-width output.
            self.scroll_area.hide()
        else:
            self.splitter.setSizes(self._workspace_sizes)
        self._set_inputs_visible(visible)

    def _adapt_workspace(self):
        if not self._has_result or self._user_toggled_inputs:
            return
        if self.width() < 950 and self.inputs_toggle.isChecked():
            self._set_inputs_visible(False)
            self._auto_collapsed = True
        elif self.width() >= 1100 and self._auto_collapsed:
            self._set_inputs_visible(True)
            self._auto_collapsed = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._workspace_ready:
            self._adapt_workspace()

    def _expand_output(self):
        # Never change the user's divider when results arrive.
        self._result_received = True

    def _connect_result(self, worker, handler):
        worker._workspace_result_handler = handler
        worker.result.connect(self._on_task_result, Qt.QueuedConnection)

    def _start_worker(self, worker, status_text):
        if self._is_running or self._shutting_down:
            worker.dispose()
            return False
        self._cancel_requested = False
        self._run_revision = self._revision
        self._has_result = False
        self._stale = False
        self._set_running_state(status_text)
        for panel in self._input_panels:
            panel.setEnabled(False)  # Includes editors currently popped out.
        self._refresh_export_state()
        self._sync_run_actions()
        self.cancel_run_button.setEnabled(True)
        self.cancel_run_button.show()
        self._current_worker = worker
        worker.setParent(self)
        worker.cancelled.connect(self._on_worker_cancelled, Qt.QueuedConnection)
        worker.finished.connect(self._on_worker_finished, Qt.QueuedConnection)
        worker.start()
        return True

    @Slot(object)
    def _on_task_result(self, result):
        worker = self.sender()
        if (worker is not self._current_worker or self._cancel_requested
                or self._shutting_down):
            return
        worker._workspace_result_handler(result)
        self._has_result = True
        self._stale = self._revision != self._run_revision
        self.progress_panel.set_state("Stale" if self._stale else "Ready")
        self._refresh_export_state()
        self._adapt_workspace()

    def _cancel_current_worker(self):
        if self._current_worker is not None and self._is_running:
            self._cancel_requested = True
            self._current_worker.cancel()
            self.cancel_run_button.setEnabled(False)
            self.progress_panel.set_status("Cancelling… waiting for current operation.")

    @Slot()
    def _on_worker_cancelled(self):
        if not self._shutting_down:
            self.progress_panel.set_state("Cancelled", "Cancelled")

    @Slot()
    def _on_worker_finished(self):
        worker = self.sender()
        if worker is not self._current_worker:
            return
        self._restore_idle_state()
        for panel in self._input_panels:
            panel.setEnabled(True)
        self.cancel_run_button.hide()
        self._sync_run_actions()
        self._refresh_export_state()
        if self._has_result and self._stale:
            self.progress_panel.set_state("Stale", "Inputs changed — run again.")
        elif self._cancel_requested:
            self.progress_panel.set_state("Cancelled", "Cancelled")
        worker._workspace_result_handler = None
        worker.dispose()

    @Slot(str)
    def _on_error(self, error_msg):
        if self._cancel_requested or self._shutting_down:
            return
        sender = self.sender()
        if sender is not None and sender is not self._current_worker:
            return
        self._has_result = False
        super()._on_error(error_msg)
        self._refresh_export_state()

    def _graceful_shutdown(self):
        if self._shutting_down:
            return
        self._shutting_down = True
        self._export_panel.shutdown_export()
        if self._current_worker is not None:
            self._current_worker.cancel()
            # Core services are not preemptible: wait rather than destroy a
            # running QThread or pretend cancellation has already finished.
            self._current_worker.wait()
        # Do not leave independent top-level editor windows alive when the
        # main window closes. Docking retains state for normal persistence.
        for panel in [*self._input_panels, self._export_panel]:
            manager = panel._detach_manager
            if manager.popup_window is not None:
                manager.attach()

    def trigger_copy(self):
        if self._has_result and not self._stale and not self._is_running:
            self._export_panel.copy_button.click()

    def trigger_save(self):
        if self._has_result and not self._stale and not self._is_running:
            self._export_panel.save_button.click()

    def get_splitter_widget(self):
        # Legacy vertical percentages must not be applied horizontally.
        return None

    def _save_workspace_settings(self, state):
        self._remember_sidebar()
        sizes = (list(self._workspace_sizes) if self._layout_pending else
                 [self._sidebar_width, max(1, self.splitter.width() - self._sidebar_width)])
        state["workspace"] = {
            "version": 1,
            "sizes": sizes,
            "inputs_visible": self.inputs_toggle.isChecked(),
            "options_expanded": [g.toggle.isChecked() for g in self._option_groups],
            "active_source": self.source_tabs.currentIndex() if hasattr(self, "source_tabs") else 0,
        }
        return state

    def _load_workspace_settings(self, state):
        workspace = state.get("workspace")
        if not isinstance(workspace, dict) or workspace.get("version") != 1:
            return
        sizes = workspace.get("sizes")
        if isinstance(sizes, (list, tuple)) and len(sizes) == 2:
            try:
                values = [int(x) for x in sizes]
                if all(0 < x < 100000 for x in values):
                    self._workspace_sizes = values
                    self._sidebar_width = values[0]
            except (ValueError, TypeError, OverflowError):
                pass
        visible = workspace.get("inputs_visible") is not False
        self.inputs_toggle.blockSignals(True)
        self.inputs_toggle.setChecked(visible)
        self.inputs_toggle.blockSignals(False)
        self._user_toggled_inputs = not visible
        expanded = workspace.get("options_expanded")
        if isinstance(expanded, list):
            for group, value in zip(self._option_groups, expanded):
                group.set_expanded(value is not False)
        if hasattr(self, "source_tabs"):
            index = workspace.get("active_source", 0)
            if isinstance(index, int) and 0 <= index < self.source_tabs.count():
                self.source_tabs.setCurrentIndex(index)
        QTimer.singleShot(0, self._apply_initial_sizes)
