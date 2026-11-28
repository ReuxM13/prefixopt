"""
Diff tab: semantic comparison of two prefix lists showing added, removed and
unchanged networks in an HTML report.
"""


from typing import Any

from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
)

from ..comparison_worker import ComparisonThread as Worker
from ..models import DiffReport
from ..services import run_diff
from ..widgets.input_panel import InputPanel
from ..widgets.workspace_options import WorkspaceOptions as OptionsGroup
from .workspace_operation_tab import WorkspaceOperationTab


class DiffTab(WorkspaceOperationTab):

    """Semantically compare two prefix lists (added/removed/unchanged)."""

    def __init__(self) -> None:
        """Set up the widget, build its UI and wire up signals."""
        super().__init__()
        self._init_ui()
        self._finish_workspace()

    def _init_ui(self) -> None:
        """Construct and lay out all child widgets for this tab."""
        desc = QLabel(
            "Compare two sources and show added, removed "
            "and unchanged prefixes."
        )
        desc.setProperty("role", "description")
        desc.setWordWrap(True)
        self.control_layout.addWidget(desc)

        self.new_input = InputPanel(
            title="New source",
            file_label="New file",
            text_placeholder="Paste new source prefixes here...",
        )
        self.old_input = InputPanel(
            title="Old source",
            file_label="Old file",
            text_placeholder="Paste old source prefixes here...",
        )

        self.control_layout.addWidget(self.new_input)
        swap_row = QHBoxLayout()
        swap_row.addStretch()
        self.swap_button = QPushButton("⇄ Swap")
        self.swap_button.setToolTip("Swap sources (New ↔ Old)")
        self.swap_button.clicked.connect(self._swap_sources)
        swap_row.addWidget(self.swap_button)
        swap_row.addStretch()
        self.control_layout.addLayout(swap_row)
        self.control_layout.addWidget(self.old_input)

        options = OptionsGroup("Diff options")

        self.mode = QComboBox()
        self.mode.addItems(["changes", "added", "removed", "unchanged", "all"])
        self.mode.setToolTip("Select which categories of changes to display")

        self.summary_only = QCheckBox("Summary only")
        self.summary_only.setToolTip("Show only counts, not individual prefixes")

        self.ipv4_only = QCheckBox("IPv4 only")
        self.ipv4_only.setToolTip("Process only IPv4 prefixes, skip IPv6")

        self.ipv6_only = QCheckBox("IPv6 only")
        self.ipv6_only.setToolTip("Process only IPv6 prefixes, skip IPv4")

        self.strict = QCheckBox("Strict mode")
        self.strict.setToolTip(
            "Reject prefixes with incorrect subnet masks"
        )

        form = QFormLayout()
        form.addRow("Mode:", self.mode)
        form.addRow(self.summary_only)
        form.addRow(self.ipv4_only)
        form.addRow(self.ipv6_only)
        form.addRow(self.strict)

        options.add_layout(form)
        self.control_layout.addWidget(options)

        run_row = QHBoxLayout()
        self.run_button = QPushButton("Run Diff")
        self.run_button.setProperty("primary", True)
        self.run_button.setToolTip("Ctrl+R")
        run_row.addStretch()
        run_row.addWidget(self.run_button)

        self.control_layout.addLayout(run_row)

        self._setup_splitter(self.output_panel)

        self.new_input.source_changed.connect(self._update_state)
        self.old_input.source_changed.connect(self._update_state)
        self.run_button.clicked.connect(self._run_diff)

        self._update_state()

    def _is_dark_theme(self) -> bool:
        bg = self.palette().color(QPalette.ColorRole.Window)
        luminance = 0.299 * bg.redF() + 0.587 * bg.greenF() + 0.114 * bg.blueF()
        return luminance < 0.5

    def _get_diff_colors(self) -> dict:
        from ..theme import MATRIX
        return {"added": MATRIX["mask"], "removed": MATRIX["error"], "unchanged": MATRIX["text_muted"]}

    def _update_state(self, _: Any = None) -> None:
        """Enable/disable the Run button based on current input validity."""
        self.run_button.setEnabled(
            self.new_input.get_data_source() is not None
            and self.old_input.get_data_source() is not None
        )

    def _run_diff(self) -> None:
        """Collect options and launch the background worker."""
        new_source = self.new_input.get_data_source()
        old_source = self.old_input.get_data_source()

        if new_source is None or old_source is None:
            return

        worker = Worker(
            run_diff,
            new_source,
            old_source,
            ipv4_only=self.ipv4_only.isChecked(),
            ipv6_only=self.ipv6_only.isChecked(),
            strict=self.strict.isChecked(),
        )
        self._connect_result(worker, self._on_diff_result)
        worker.signals.error.connect(self._on_error)
        self._start_worker(worker, "Calculating diff...")

    def _on_diff_result(self, result: DiffReport) -> None:
        """Handle the diff result event."""
        self._expand_output()

        mode = self.mode.currentText()
        summary_only = self.summary_only.isChecked()
        colors = self._get_diff_colors()

        show_added = mode in ("changes", "added", "all")
        show_removed = mode in ("changes", "removed", "all")
        show_unchanged = mode in ("unchanged", "all")

        if summary_only:
            html_parts = []

            if show_added:
                html_parts.append(
                    f'<b style="color:{colors["added"]}">Added:</b> '
                    f"{len(result.added)}<br>"
                )
            if show_removed:
                html_parts.append(
                    f'<b style="color:{colors["removed"]}">Removed:</b> '
                    f"{len(result.removed)}<br>"
                )
            if show_unchanged:
                html_parts.append(
                    f'<b style="color:{colors["unchanged"]}">Unchanged:</b> '
                    f"{len(result.unchanged)}<br>"
                )

            if not html_parts:
                html_parts.append("No differences in selected mode.")

            self.output_panel.set_html("".join(html_parts))
        else:
            body_parts = []

            if show_added and result.added:
                body_parts.append(
                    f'<p><b style="color:{colors["added"]};">'
                    f"+++ Added ({len(result.added)}):</b></p>"
                )
                for net in result.added:
                    body_parts.append(
                        f'<span style="color:{colors["added"]};">'
                        f"+ {net}</span><br>"
                    )
                body_parts.append("<br>")

            if show_removed and result.removed:
                body_parts.append(
                    f'<p><b style="color:{colors["removed"]};">'
                    f"--- Removed ({len(result.removed)}):</b></p>"
                )
                for net in result.removed:
                    body_parts.append(
                        f'<span style="color:{colors["removed"]};">'
                        f"- {net}</span><br>"
                    )
                body_parts.append("<br>")

            if show_unchanged and result.unchanged:
                body_parts.append(
                    f'<p><b style="color:{colors["unchanged"]};">'
                    f"=== Unchanged ({len(result.unchanged)}):</b></p>"
                )
                for net in result.unchanged:
                    body_parts.append(
                        f'<span style="color:{colors["unchanged"]};">'
                        f"= {net}</span><br>"
                    )
                body_parts.append("<br>")

            if not body_parts:
                body_parts.append("<p>No differences in selected mode.</p>")

            html = (
                '<html><body style="font-family: Consolas, '
                "'Courier New', monospace;\">"
                f'{"".join(body_parts)}'
                "</body></html>"
            )
            self.output_panel.set_html(html)

        self.progress_panel.set_status(
            f"Done. Added: {len(result.added)}, "
            f"Removed: {len(result.removed)}, "
            f"Unchanged: {len(result.unchanged)}"
        )

    def _swap_sources(self) -> None:
        state_new = self.new_input.save_state()
        state_old = self.old_input.save_state()
        self.new_input.restore_state(state_old)
        self.old_input.restore_state(state_new)
        self._update_state()

    def trigger_open(self) -> None:
        """Programmatically open a file for this tab (used by Ctrl+O)."""
        self._set_inputs_visible(True, manual=True)
        self._tabbed_inputs[self.source_tabs.currentIndex()].browse_button.click()

    def trigger_run(self) -> None:
        """Programmatically run this tab's operation (used by Ctrl+R)."""
        if self.run_button.isEnabled():
            self.run_button.click()

    def save_settings(self) -> dict:
        """Serialise this tab's widget state for persistence."""
        return self._save_workspace_settings({
            "mode": self.mode.currentText(),
            "summary_only": self.summary_only.isChecked(),
            "ipv4_only": self.ipv4_only.isChecked(),
            "ipv6_only": self.ipv6_only.isChecked(),
            "strict": self.strict.isChecked(),
        })

    def load_settings(self, state: dict) -> None:
        """Restore widget state previously saved by save_settings."""
        if not isinstance(state, dict) or self._is_running:
            return
        self._load_workspace_settings(state)
        if not state:
            return

        mode = state.get("mode", "changes")
        index = self.mode.findText(mode)
        if index >= 0:
            self.mode.setCurrentIndex(index)

        self.summary_only.setChecked(state.get("summary_only", False))
        self.ipv4_only.setChecked(state.get("ipv4_only", False))
        self.ipv6_only.setChecked(state.get("ipv6_only", False))
        self.strict.setChecked(state.get("strict", False))