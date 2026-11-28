"""
Filter tab: remove special-use networks (private, loopback, bogons, ...) from a
source list, with optional comment annotation of the surviving prefixes.
"""


from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
)

from ..comparison_worker import ComparisonThread as Worker
from ..models import FilterResult
from ..services import run_filter
from ..widgets.comment_options import CommentAnnotationMixin
from ..widgets.input_panel import InputPanel
from ..widgets.workspace_options import WorkspaceOptions as OptionsGroup
from .workspace_operation_tab import WorkspaceOperationTab


class FilterTab(WorkspaceOperationTab, CommentAnnotationMixin):

    """Remove special-use networks (bogons, private, loopback, ...)."""

    def __init__(self) -> None:
        """Set up the widget, build its UI and wire up signals."""
        super().__init__()
        self._init_ui()
        self._finish_workspace()

    def _init_ui(self) -> None:
        """Construct and lay out all child widgets for this tab."""
        desc = QLabel(
            "Filter out private, loopback, multicast, reserved "
            "and bogon prefixes. Mixed allowed/excluded networks cause an error; use Exclude for hole punching."
        )
        desc.setProperty("role", "description")
        desc.setWordWrap(True)
        self.control_layout.addWidget(desc)

        self.input_panel = InputPanel(
            title="Source",
            file_label="Input file",
            text_placeholder="Paste prefixes here...",
        )
        self.control_layout.addWidget(self.input_panel)

        options = OptionsGroup("Filter options")
        self.no_private = QCheckBox("Exclude private (RFC 1918, ULA)")
        self.no_private.setToolTip(
            "Remove RFC 1918 (IPv4) and ULA (IPv6) addresses"
        )

        self.no_loopback = QCheckBox("Exclude loopback (127.0.0.0/8, ::1)")
        self.no_loopback.setToolTip("Remove 127.0.0.0/8 and ::1/128")

        self.no_link_local = QCheckBox(
            "Exclude link-local (169.254.0.0/16, fe80::/10)"
        )
        self.no_link_local.setToolTip("Remove 169.254.0.0/16 and fe80::/10")

        self.no_multicast = QCheckBox(
            "Exclude multicast (224.0.0.0/4, ff00::/8)"
        )
        self.no_multicast.setToolTip("Remove 224.0.0.0/4 and ff00::/8")

        self.no_reserved = QCheckBox("Exclude reserved (IETF special use)")
        self.no_reserved.setToolTip("Fixed special-use policy, including CGNAT and documentation ranges; not a live routing feed")

        self.bogons = QCheckBox("Bogons (all of the above)")
        self.bogons.setToolTip("Apply all fixed special-use categories. Mixed networks are rejected, not split.")

        self.keep_comments = QCheckBox("Keep comments")
        self.keep_comments.setToolTip("Preserve line comments for prefixes that remain")
        self.append_comment = QLineEdit()
        self.append_comment.setPlaceholderText("Optional comment for all remaining prefixes")
        self.keep_existing_comments = QCheckBox("Keep existing comments and append to the end")

        self.output_format = QComboBox()
        self.output_format.addItems(["list", "csv"])
        self.output_format.setToolTip(
            "Output format: one prefix per line or comma-separated"
        )

        self.strict = QCheckBox("Strict mode")
        self.strict.setToolTip(
            "Reject prefixes with incorrect subnet masks"
        )

        form = QFormLayout()
        form.addRow(self.no_private)
        form.addRow(self.no_loopback)
        form.addRow(self.no_link_local)
        form.addRow(self.no_multicast)
        form.addRow(self.no_reserved)
        form.addRow(self.bogons)
        form.addRow(self.keep_comments)
        form.addRow("Append comment:", self.append_comment)
        form.addRow(self.keep_existing_comments)
        form.addRow("Output format:", self.output_format)
        form.addRow(self.strict)
        options.add_layout(form)
        self.control_layout.addWidget(options)

        run_row = QHBoxLayout()
        self.run_button = QPushButton("Run Filter")
        self.run_button.setProperty("primary", True)
        self.run_button.setToolTip("Ctrl+R")
        run_row.addStretch()
        run_row.addWidget(self.run_button)
        self.control_layout.addLayout(run_row)

        self._setup_splitter(self.output_panel)

        self.run_button.clicked.connect(self._run_filter)
        self.input_panel.source_changed.connect(self._update_state)
        self.keep_comments.toggled.connect(self._update_comment_options)
        self.append_comment.textChanged.connect(self._update_comment_options)
        self.bogons.toggled.connect(self._on_bogons_toggled)
        self._update_state()

    def _update_state(self, _: Any = None) -> None:
        """Enable/disable the Run button based on current input validity."""
        self.run_button.setEnabled(
            self.input_panel.get_data_source() is not None
        )

    def _update_comment_options(self, _: Any = None) -> None:
        self.update_comment_options_state(
            self.keep_comments.isChecked(), append_requires_keep=False
        )
        if (self.keep_comments.isChecked() or self.append_comment.text().strip()) and self.output_format.currentText() == "csv":
            self.output_format.setCurrentText("list")
        idx = self.output_format.findText("csv")
        if idx >= 0:
            model = self.output_format.model()
            if model:
                item = model.item(idx)
                if item:
                    item.setEnabled(not (self.keep_comments.isChecked() or bool(self.append_comment.text().strip())))

    def _on_bogons_toggled(self, checked: bool) -> None:
        """Handle the bogons toggled event."""
        self.no_private.setEnabled(not checked)
        self.no_loopback.setEnabled(not checked)
        self.no_link_local.setEnabled(not checked)
        self.no_multicast.setEnabled(not checked)
        self.no_reserved.setEnabled(not checked)

    def _run_filter(self) -> None:
        """Collect options and launch the background worker."""
        source = self.input_panel.get_data_source()
        if source is None:
            return

        fmt = self.output_format.currentText()
        keep_comments = self.keep_comments.isChecked()
        append_comment = self.get_append_comment()
        keep_existing = self.keep_existing_comments.isChecked()
        if (keep_comments or append_comment) and fmt == "csv":
            self.output_panel.set_text("Error: Cannot use comments with CSV format.")
            self.progress_panel.set_state("Error", "Error")
            return

        worker = Worker(
            run_filter,
            source,
            fmt,
            self.no_private.isChecked() or self.bogons.isChecked(),
            self.no_loopback.isChecked() or self.bogons.isChecked(),
            self.no_link_local.isChecked() or self.bogons.isChecked(),
            self.no_multicast.isChecked() or self.bogons.isChecked(),
            self.no_reserved.isChecked() or self.bogons.isChecked(),
            self.bogons.isChecked(),
            keep_comments,
            append_comment,
            keep_existing,
            self.strict.isChecked(),
        )
        self._connect_result(worker, self._on_filter_result)
        worker.signals.error.connect(self._on_error)
        self._start_worker(worker, "Running filter...")

    def _on_filter_result(self, result: FilterResult) -> None:
        """Handle the filter result event."""
        self._expand_output()
        self.output_panel.set_text(result.formatted_text, preserve_markup=True)
        remaining = result.original_count - result.removed_count
        self.progress_panel.set_status(
            f"Done. Removed: {result.removed_count}, "
            f"Remaining: {remaining}"
        )
        # Free the intermediate list after rendering.
        result.prefixes.clear()

    def trigger_open(self) -> None:
        """Programmatically open a file for this tab (used by Ctrl+O)."""
        self._set_inputs_visible(True, manual=True)
        self.input_panel.browse_button.click()

    def trigger_run(self) -> None:
        """Programmatically run this tab's operation (used by Ctrl+R)."""
        if self.run_button.isEnabled():
            self.run_button.click()

    def save_settings(self) -> dict:
        """Serialise this tab's widget state for persistence."""
        return self._save_workspace_settings({
            "no_private": self.no_private.isChecked(),
            "no_loopback": self.no_loopback.isChecked(),
            "no_link_local": self.no_link_local.isChecked(),
            "no_multicast": self.no_multicast.isChecked(),
            "no_reserved": self.no_reserved.isChecked(),
            "bogons": self.bogons.isChecked(),
            "keep_comments": self.keep_comments.isChecked(),
            "append_comment": self.append_comment.text(),
            "keep_existing_comments": self.keep_existing_comments.isChecked(),
            "output_format": self.output_format.currentText(),
            "strict": self.strict.isChecked(),
        })

    def load_settings(self, state: dict) -> None:
        """Restore widget state previously saved by save_settings."""
        if not isinstance(state, dict) or self._is_running:
            return
        self._load_workspace_settings(state)
        if not state:
            return
        self.no_private.setChecked(state.get("no_private", False))
        self.no_loopback.setChecked(state.get("no_loopback", False))
        self.no_link_local.setChecked(state.get("no_link_local", False))
        self.no_multicast.setChecked(state.get("no_multicast", False))
        self.no_reserved.setChecked(state.get("no_reserved", False))
        self.bogons.setChecked(state.get("bogons", False))
        self.keep_comments.setChecked(state.get("keep_comments", False))
        self.append_comment.setText(state.get("append_comment", ""))
        self.keep_existing_comments.setChecked(state.get("keep_existing_comments", False))
        fmt = state.get("output_format", "list")
        idx = self.output_format.findText(fmt)
        if idx >= 0:
            self.output_format.setCurrentIndex(idx)
        self.strict.setChecked(state.get("strict", False))