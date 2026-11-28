"""
Check tab: determine whether a given IP or prefix is covered by any network in
a source list, listing the containing networks.
"""


import logging
from html import escape
from typing import Any

from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
)

from ...core.ip_utils import normalize_prefix
from ..comparison_worker import ComparisonThread as Worker
from ..models import CheckResult
from ..services import run_check
from ..typography import SECTION_PT, font_style
from ..widgets.input_panel import InputPanel
from ..widgets.prefix_input_widget import PrefixInputWidget
from ..widgets.split_output_panel import SplitOutputPanel
from .workspace_operation_tab import WorkspaceOperationTab

logger = logging.getLogger("prefixopt.gui.tab.check")


class CheckTab(WorkspaceOperationTab):

    """Look up whether a target IP/prefix is covered by a source list."""

    def __init__(self) -> None:
        """Set up the widget, build its UI and wire up signals."""
        super().__init__()
        self._init_ui()
        self._finish_workspace()

    @property
    def _error_display_widget(self) -> SplitOutputPanel:
        return self.split_output

    def _on_error_cleanup(self) -> None:
        """Handle the error cleanup event."""
        self.split_output.set_output_text("")

    def get_split_output_panel(self):
        """Return the SplitOutputPanel used for errors/reports."""
        return self.split_output

    def _init_ui(self) -> None:
        """Construct and lay out all child widgets for this tab."""
        desc = QLabel(
            "Check whether an IP address or subnet is contained "
            "in the source list."
        )
        desc.setProperty("role", "description")
        desc.setWordWrap(True)
        self.control_layout.addWidget(desc)

        self.target_input = PrefixInputWidget(
            title="Target",
            label="IP address or prefix",
            placeholder="e.g. 10.1.1.1 or 10.0.0.0/24",
        )
        self.control_layout.addWidget(self.target_input)

        self.source_input = InputPanel(
            title="Source",
            file_label="Input file",
            text_placeholder="Paste prefixes here...",
        )
        self.control_layout.addWidget(self.source_input)

        run_row = QHBoxLayout()
        self.run_button = QPushButton("Run Check")
        self.run_button.setProperty("primary", True)
        self.run_button.setToolTip("Ctrl+R")
        run_row.addStretch()
        run_row.addWidget(self.run_button)
        self.control_layout.addLayout(run_row)

        self.split_output = SplitOutputPanel(
            report_title="Check result",
            output_title="Output (containing networks)",
        )
        self._setup_splitter(self.split_output)

        self.target_input.value_changed.connect(self._update_state)
        self.source_input.source_changed.connect(self._update_state)
        self.run_button.clicked.connect(self._run_check)

        self._update_state()

    def _is_dark_theme(self) -> bool:
        bg = self.palette().color(QPalette.ColorRole.Window)
        luminance = (
            0.299 * bg.redF()
            + 0.587 * bg.greenF()
            + 0.114 * bg.blueF()
        )
        return luminance < 0.5

    def _build_found_html(self, result: CheckResult) -> str:
        from ..theme import MATRIX
        color_found, color_net = MATRIX['mask'], MATRIX['mask']
        color_bg, color_text = MATRIX['bg'], MATRIX['text']

        parts = [
            f'<html><body style="{font_style()} color: {color_text}; '
            f'background-color: {color_bg}; margin: 6px;">'
        ]

        parts.append(
            f'<p style="font-size: {SECTION_PT}pt; color: {color_found}; '
            f'font-weight: bold;">'
            f"✔ '{escape(result.target)}' is contained in the source list</p>"
        )
        parts.append(
            f"<p>Found in "
            f'<b style="color: {color_found};">'
            f"{len(result.containing_networks)}</b> network(s):</p>"
        )

        parts.append("<ul style='margin: 4px 0;'>")
        for net in result.containing_networks[:500]:
            parts.append(
                f'<li style="color: {color_net};">{net}</li>'
            )
        parts.append("</ul>")
        if len(result.containing_networks) > 500:
            parts.append("<p>Showing the first 500 containing networks. Copy/Save exports the full output.</p>")

        parts.append("</body></html>")
        return "".join(parts)

    def _build_not_found_html(self, result: CheckResult) -> str:
        from ..theme import MATRIX
        color_not = MATRIX['warning']
        color_bg, color_text = MATRIX['bg'], MATRIX['text']

        return (
            f'<html><body style="{font_style()} color: {color_text}; '
            f'background-color: {color_bg}; margin: 6px;">'
            f'<p style="font-size: {SECTION_PT}pt; color: {color_not}; '
            f'font-weight: bold;">'
            f"✘ '{escape(result.target)}' is NOT contained in any network "
            f"from the source.</p>"
            f"</body></html>"
        )

    def _update_state(self, _: Any = None) -> None:
        """Enable/disable the Run button based on current input validity."""
        self.run_button.setEnabled(
            self.target_input.get_value() is not None
            and self.source_input.get_data_source() is not None
        )

    def _run_check(self) -> None:
        """Collect options and launch the background worker."""
        target = self.target_input.get_value()
        source = self.source_input.get_data_source()
        if target is None or source is None:
            return

        try:
            normalize_prefix(target)
        except ValueError as exc:
            self._on_error(f"ValueError: {exc}")
            return
        worker = Worker(run_check, target, source)
        self._connect_result(worker, self._on_check_result)
        worker.signals.error.connect(self._on_error)
        self._start_worker(worker, "Checking...")

    def _on_check_result(self, result: CheckResult) -> None:
        """Handle the check result event."""
        self._expand_output()

        if result.found:
            self.split_output.set_report_html(
                self._build_found_html(result)
            )
            self.split_output.set_output_text(result.formatted_text)
            self.progress_panel.set_status(
                f"Found in {len(result.containing_networks)} network(s)"
            )
        else:
            self.split_output.set_report_html(
                self._build_not_found_html(result)
            )
            self.split_output.set_output_text("")
            self.progress_panel.set_status("Not found")

    def trigger_open(self) -> None:
        """Programmatically open a file for this tab (used by Ctrl+O)."""
        self._set_inputs_visible(True, manual=True)
        self.source_input.browse_button.click()

    def trigger_run(self) -> None:
        """Programmatically run this tab's operation (used by Ctrl+R)."""
        if self.run_button.isEnabled():
            self.run_button.click()

    def save_settings(self) -> dict:
        """Serialise this tab's widget state for persistence."""
        return self._save_workspace_settings({})

    def load_settings(self, state: dict) -> None:
        """Restore widget state previously saved by save_settings."""
        if not isinstance(state, dict) or self._is_running:
            return
        self._load_workspace_settings(state)
        pass