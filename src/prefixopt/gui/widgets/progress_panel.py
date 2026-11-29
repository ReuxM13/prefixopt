"""
Progress panel shown at the bottom of each operation tab.

Contains a status label, an indeterminate progress bar (busy indicator) and a
Cancel button. The progress bar uses a range of (0, 0) which Qt renders as a
continuous "marquee" animation suitable for tasks without percentage progress.
"""

from enum import Enum
from typing import Optional

from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QWidget,
)


class OperationState(str, Enum):
    READY = "Ready"
    RUNNING = "Running"
    STALE = "Stale"
    ERROR = "Error"
    CANCELLED = "Cancelled"


class ProgressPanel(QWidget):
    """Bottom status/progress/cancel bar shared by all operation tabs."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        """Initialise the component."""
        super().__init__(parent)
        self._init_ui()
        self.set_state(OperationState.READY)

    def _init_ui(self) -> None:
        """Construct and lay out the child widgets."""
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)

        self.state_label = QLabel("Ready")
        self.state_label.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        self.state_label.setAccessibleName("Operation state")
        self.state_label.setProperty("operationState", "Ready")
        self.status_label = QLabel("Ready")
        self.status_label.setWordWrap(True)
        self.status_label.setMinimumWidth(0)
        # 0..0 range = indeterminate/busy mode.
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(False)
        self.progress_bar.setFixedHeight(16)

        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setEnabled(False)

        layout.addWidget(self.state_label)
        layout.addWidget(self.status_label, 1)
        layout.addWidget(self.progress_bar, 1)
        layout.addWidget(self.cancel_button)

    def set_state(self, state: OperationState, text=None) -> None:
        """Explicit semantic state: never infer behavior from translated text."""
        self.state = OperationState(state)
        value = self.state.value
        self.state_label.setText(value)
        self.state_label.setProperty("operationState", value)
        self.state_label.style().unpolish(self.state_label)
        self.state_label.style().polish(self.state_label)
        tone = ("error" if self.state == OperationState.ERROR else
                "warning" if self.state in (OperationState.STALE, OperationState.CANCELLED) else "normal")
        self.status_label.setProperty("statusTone", tone)
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)
        if text is not None:
            self.set_status(text)

    def set_status(self, text: str) -> None:
        """Update stage description without changing semantic state."""
        self.status_label.setText(text)

    def set_busy(self, busy: bool) -> None:
        """Toggle the busy indicator and the Cancel button's enabled state."""
        self.progress_bar.setVisible(busy)
        self.cancel_button.setEnabled(busy)
        if busy:
            self.set_state(OperationState.RUNNING)
        elif self.state == OperationState.RUNNING:
            self.set_state(OperationState.READY)

    def reset(self) -> None:
        """Return the panel to its initial idle state."""
        self.set_state(OperationState.READY, "Ready")
        self.set_busy(False)
