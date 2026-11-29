"""
Top-level main window: tab bar, menus, global shortcuts and settings wiring.

Hosts one tab per operation (Optimize, Filter, Merge, Exclude, ...), manages
the recent-files menu, persists/restores window geometry and tab state through
:class:`SettingsManager`, and routes ``Ctrl+R``/``Ctrl+O``/``Ctrl+S`` to the
active tab.
"""


from __future__ import annotations

import logging
from importlib import import_module
from typing import Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut, QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QStatusBar,
    QTabWidget,
    QWidget,
)

from .settings_manager import SettingsManager
from .settings_migration import migrate_list_settings, restore_active_key
from .tabs.base_operation_tab import BaseOperationTab


class _TabRegistry(dict):
    """Stable tab keys; indexed access realizes a tab on demand.

    Explicit items()/values() access retains the ordinary widget-facing
    interface for embedding callers. Internal persistence/shutdown uses only
    created_items(), so merely closing the app never opens hidden tabs.
    """

    def __init__(self, keys, create):
        super().__init__((key, None) for key in keys)
        self._create = create

    def __getitem__(self, key):
        widget = super().__getitem__(key)
        if widget is None:
            widget = self._create(key)
            super().__setitem__(key, widget)
        return widget

    def get(self, key, default=None):
        return self[key] if key in self else default

    def items(self):
        return ((key, self[key]) for key in self)

    def values(self):
        return (self[key] for key in self)

    def created_items(self):
        return tuple((key, widget) for key, widget in super().items() if widget is not None)


class MainWindow(QMainWindow):

    """Top-level window hosting the operation tabs, menus and shortcuts."""

    def __init__(self) -> None:
        """Set up the widget, build its UI and wire up signals."""
        super().__init__()
        self.setWindowTitle("prefixopt")
        self.setMinimumSize(640, 480)

        self._settings = SettingsManager.instance()
        self._pending_tab_states = {}
        self._splitters_restored = False

        self._setup_default_geometry()
        self._init_ui()
        self._setup_statusbar()
        self._setup_shortcuts()
        self._restore_saved_state()

    def _setup_default_geometry(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is None:
            self.resize(1350, 900)
            return

        geometry = screen.availableGeometry()
        width = min(1350, int(geometry.width() * 0.9))
        height = min(900, int(geometry.height() * 0.9))
        self.resize(width, height)

    def _init_ui(self) -> None:
        """Construct and lay out all child widgets for this tab."""
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)

        self._tab_definitions = {
            "optimize": ("Optimize", ("optimize_tab", "OptimizeTab")),
            "filter": ("Filter", ("filter_tab", "FilterTab")),
            "merge": ("Merge", ("merge_tab", "MergeTab")),
            "intersect": ("Intersect", ("intersect_tab", "IntersectTab")),
            "exclude": ("Exclude", ("exclude_tab", "ExcludeTab")),
            "stats": ("Stats", ("stats_tab", "StatsTab")),
            "check": ("Check", ("check_tab", "CheckTab")),
        }
        self._tab_widgets = _TabRegistry(self._tab_definitions, self._create_tab)
        self._tab_slots = {}
        for key, (title, _) in self._tab_definitions.items():
            placeholder = QWidget()
            self._tab_slots[key] = placeholder
            self.tabs.addTab(placeholder, title)

        self.setCentralWidget(self.tabs)

    def _create_tab(self, key):
        title, definition = self._tab_definitions[key]
        module, class_name = definition
        factory = getattr(import_module(f".tabs.{module}", __package__), class_name)
        widget = factory()
        self._settings.register_tab(key, widget)
        state = self._pending_tab_states.get(key)
        if state is not None:
            try:
                widget.load_settings(state)
            except Exception:
                # Match SettingsManager's non-fatal restore policy, including
                # for tabs first opened long after startup.
                logging.getLogger(__name__).warning(
                    "Could not restore tab %s", key, exc_info=True
                )
        placeholder = self._tab_slots.pop(key)
        index = self.tabs.indexOf(placeholder)
        current = self.tabs.currentWidget()
        blocked = self.tabs.blockSignals(True)
        try:
            self.tabs.removeTab(index)
            self.tabs.insertTab(index, widget, title)
            self.tabs.setCurrentWidget(widget if current is placeholder else current)
        finally:
            self.tabs.blockSignals(blocked)
        placeholder.deleteLater()
        # Nested report panes also need their saved divider on a first visit
        # after startup. Main workspace geometry is restored by each tab.
        QTimer.singleShot(0, widget, lambda: self._restore_report_splitter(key, widget))
        return widget

    def _setup_statusbar(self) -> None:
        self._statusbar = QStatusBar()
        self.setStatusBar(self._statusbar)
        self._statusbar.showMessage("Ready - Ctrl+R to run, Ctrl+O to open file")

        self.tabs.currentChanged.connect(self._on_tab_changed)

    def _on_tab_changed(self, index: int) -> None:
        """Handle the tab changed event."""
        if 0 <= index < len(self._tab_widgets):
            key = tuple(self._tab_widgets)[index]
            self._tab_widgets[key]
        tab_name = self.tabs.tabText(index)
        self._statusbar.showMessage(
            f"{tab_name} - Ctrl+R to run, Ctrl+O to open, "
            f"Ctrl+S to save, Ctrl+Q to quit"
        )

    def _setup_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+O"), self).activated.connect(
            lambda: self._dispatch_tab_action("browse")
        )
        QShortcut(QKeySequence("Ctrl+R"), self).activated.connect(
            lambda: self._dispatch_tab_action("run")
        )
        QShortcut(QKeySequence("Ctrl+S"), self).activated.connect(
            lambda: self._dispatch_tab_action("save")
        )
        QShortcut(QKeySequence("Ctrl+Shift+C"), self).activated.connect(
            lambda: self._dispatch_tab_action("copy")
        )
        QShortcut(QKeySequence("Ctrl+Q"), self).activated.connect(self.close)

        QShortcut(QKeySequence("Ctrl+Tab"), self).activated.connect(
            self._next_tab
        )
        QShortcut(QKeySequence("Ctrl+Shift+Tab"), self).activated.connect(
            self._prev_tab
        )

    def _next_tab(self) -> None:
        current = self.tabs.currentIndex()
        total = self.tabs.count()
        self.tabs.setCurrentIndex((current + 1) % total)

    def _prev_tab(self) -> None:
        current = self.tabs.currentIndex()
        total = self.tabs.count()
        self.tabs.setCurrentIndex((current - 1) % total)

    def _restore_saved_state(self) -> None:
        geometry = self._settings.load_main_window_geometry()
        if geometry is not None:
            self.restoreGeometry(geometry)

        current_tab = self._settings.load_main_window_current_tab()
        active_key = restore_active_key(self._settings.settings, current_tab)
        optimize_state = migrate_list_settings(
            self._settings.settings.value("tabs/optimize"),
            self._settings.settings.value("tabs/split"), active_key,
        )
        self._pending_tab_states = {
            key: self._settings.settings.value(f"tabs/{key}") for key in self._tab_widgets
        }
        self._pending_tab_states["optimize"] = optimize_state
        if active_key == "split":
            active_key = "optimize"
        key = active_key if active_key in self._tab_widgets else "optimize"
        self.tabs.setCurrentWidget(self._tab_widgets[key])

        if self._settings.load_main_window_maximized():
            self.setWindowState(self.windowState() | Qt.WindowMaximized)

    def _save_state(self) -> None:
        self._settings.save_main_window(
            geometry=self.saveGeometry(),
            maximized=self.isMaximized(),
            current_tab=self.tabs.currentIndex(),
        )
        active_key = next((key for key, widget in self._tab_widgets.created_items()
                           if widget is self.tabs.currentWidget()), "optimize")
        self._settings.settings.setValue("main_window/current_tab_key", active_key)
        self._settings.settings.setValue("main_window/tab_layout_version", 9)
        self._save_splitters()
        for key, widget in self._tab_widgets.created_items():
            self._settings.register_tab(key, widget)
            self._settings.save_tab_settings(key)
        self._settings.settings.sync()

    def _save_splitters(self) -> None:
        for key, tab in self._tab_widgets.created_items():
            split_output = tab.get_split_output_panel()
            if split_output is not None:
                nested_splitter = split_output.get_nested_splitter()
                if nested_splitter is not None:
                    sizes = nested_splitter.sizes()
                    # A never-opened stacked tab reports [0, 0]. Do not
                    # overwrite a usable saved report/output ratio with it.
                    if len(sizes) >= 2 and any(size > 0 for size in sizes):
                        self._settings.save_splitter_sizes(f"{key}/nested", sizes)

    def _restore_splitters(self) -> None:
        for key, tab in self._tab_widgets.created_items():
            self._restore_report_splitter(key, tab)

    def _restore_report_splitter(self, key, tab):
        split_output = tab.get_split_output_panel()
        if split_output is not None:
            nested_splitter = split_output.get_nested_splitter()
            if nested_splitter is not None:
                sizes = self._settings.load_splitter_sizes(f"{key}/nested")
                if (len(sizes) >= 2 and all(size >= 0 for size in sizes)
                        and any(size > 0 for size in sizes)):
                    nested_splitter.setSizes(sizes)

    def _current_tab(self) -> Optional[BaseOperationTab]:
        widget = self.tabs.currentWidget()
        if isinstance(widget, BaseOperationTab):
            return widget
        return None

    def _dispatch_tab_action(self, action_type: str) -> None:
        tab = self._current_tab()
        if tab is None:
            return

        if action_type == "browse":
            tab.trigger_open()
            return

        if action_type == "run":
            tab.trigger_run()
            return

        if action_type == "save":
            tab.trigger_save()
            return

        if action_type == "copy":
            tab.trigger_copy()

    def showEvent(self, event: QShowEvent) -> None:
        """Perform showEvent."""
        super().showEvent(event)

        if self._splitters_restored:
            return

        self._splitters_restored = True
        QTimer.singleShot(0, self._restore_splitters)

    def closeEvent(self, event: QCloseEvent) -> None:
        """Perform closeEvent."""
        from .widgets.output_panel import OutputPanel
        for panel in self.findChildren(OutputPanel):
            panel.shutdown_export()
        for _, widget in self._tab_widgets.created_items():
            panel = getattr(widget, "output_panel", None)
            if isinstance(panel, OutputPanel):
                panel.shutdown_export()
            widget._graceful_shutdown()

        self._save_state()
        for key, widget in self._tab_widgets.created_items():
            self._settings.unregister_tab(key, widget=widget)
        super().closeEvent(event)