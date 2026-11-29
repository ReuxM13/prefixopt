"""Shared controls, busy/error state and shortcut hooks for operation tabs.

Horizontal workspaces and Intersect own their layouts and QThread lifetime.
The base does not launch pool tasks or impose obsolete vertical splitter ratios.
"""

import logging
from typing import Optional, Union

from PySide6.QtWidgets import (
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ..comparison_worker import ComparisonThread
from ..widgets.output_panel import OutputPanel
from ..widgets.progress_panel import ProgressPanel

logger = logging.getLogger("prefixopt.gui.tab")


class BaseOperationTab(QWidget):
    """Common scaffold and worker lifecycle for operation tabs."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        """Initialise the component."""
        super().__init__(parent)

        self.root_layout = QVBoxLayout(self)

        # Scrollable host for subclass-provided controls.
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QScrollArea.NoFrame)

        self.control_widget = QWidget()
        self.control_layout = QVBoxLayout(self.control_widget)
        self.control_layout.setContentsMargins(0, 0, 0, 0)
        self.scroll_area.setWidget(self.control_widget)

        self.progress_panel = ProgressPanel()
        # Default output; report-based tabs replace it in their own layouts.
        self.output_panel = OutputPanel()

        self.splitter: Optional[QSplitter] = None
        self._is_running = False
        self._current_worker: Optional[ComparisonThread] = None

        self.progress_panel.cancel_button.clicked.connect(
            self._cancel_current_worker
        )

    @property
    def _error_display_widget(self) -> Union[OutputPanel, QWidget]:
        """Widget used to display an error message.

        Tabs using a SplitOutputPanel override this to target the report pane.
        """
        return self.output_panel

    def _on_error_cleanup(self) -> None:
        """Hook for subclasses to reset state after an error."""
        pass

    def _set_running_state(self, status_text: str) -> bool:
        """Disable controls and show the busy indicator.

        Returns False if a task is already running (caller should abort).
        """
        if self._is_running:
            return False
        self._is_running = True
        self.control_widget.setEnabled(False)
        self.progress_panel.set_busy(True)
        self.progress_panel.set_status(status_text)
        return True

    def _restore_idle_state(self) -> None:
        """Re-enable controls and hide the busy indicator."""
        self._is_running = False
        self._current_worker = None
        self.control_widget.setEnabled(True)
        self.progress_panel.set_busy(False)

    def _on_worker_cancelled(self) -> None:
        """Update the status when the worker is cancelled."""
        self.progress_panel.set_state("Cancelled", "Cancelled")

    def _on_worker_finished(self) -> None:
        """Restore the idle state once the worker finishes, if still running."""
        if self._is_running:
            self._restore_idle_state()
        # Release the finished worker (and its captured result) so large
        # intermediate lists don't linger until the next run.
        self._current_worker = None

    def _on_error(self, error_msg: str) -> None:
        """Display a worker's error in the output panel.

        Expected user-facing exceptions (ValueError, OSError, ...) have their
        message shown directly; unexpected exceptions are logged and the user
        is pointed at the log file.
        """
        user_message = self._extract_user_message(error_msg)
        widget = self._error_display_widget

        if user_message:
            if hasattr(widget, "set_report_text"):
                widget.set_report_text(user_message)
            else:
                widget.set_text(user_message)
        else:
            logger.error(
                "Unhandled error in background task:\n%s", error_msg
            )
            from .. import LOG_DIR
            log_path = LOG_DIR / "prefixopt_gui.log"
            msg = (
                "An internal error occurred.\n"
                f"See the application log (if writable) or stderr:\n{log_path}"
            )
            if hasattr(widget, "set_report_text"):
                widget.set_report_text(msg)
            else:
                widget.set_text(msg)

        self._on_error_cleanup()
        self.progress_panel.set_state("Error", "Error")

    @staticmethod
    def _extract_user_message(traceback_text: str) -> str:
        """Pull a human-readable message from the last line of a traceback.

        Only a small set of exception types are treated as user errors;
        anything else returns "" so it is handled as an internal error.
        """
        user_exceptions = (
            "ValueError:",
            "FileNotFoundError:",
            "PermissionError:",
            "OSError:",
        )
        lines = traceback_text.strip().splitlines()
        if not lines:
            return ""
        last_line = lines[-1].strip()
        for prefix in user_exceptions:
            if last_line.startswith(prefix):
                return last_line[len(prefix):].strip()
        return ""

    # ---- Hooks for main-window shortcuts/menus; subclasses override. ----

    def save_settings(self) -> dict:
        """Serialise tab settings; overridden by subclasses."""
        return {}

    def load_settings(self, state: dict) -> None:
        """Restore tab settings; overridden by subclasses."""
        pass

    def trigger_open(self) -> None:
        """Open-file hook invoked by Ctrl+O; overridden by subclasses."""
        pass

    def trigger_run(self) -> None:
        """Run hook invoked by Ctrl+R; overridden by subclasses."""
        pass

    def trigger_save(self) -> None:
        """Click the output panel's Save button."""
        if hasattr(self.output_panel, "save_button"):
            self.output_panel.save_button.click()

    def trigger_copy(self) -> None:
        """Click the output panel's Copy button."""
        if hasattr(self.output_panel, "copy_button"):
            self.output_panel.copy_button.click()

    def get_split_output_panel(self):
        """Return a SplitOutputPanel if the tab uses one, else None."""
        return None
