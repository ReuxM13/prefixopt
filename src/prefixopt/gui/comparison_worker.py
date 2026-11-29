"""Owned QThread tasks for GUI operations and exports; lifetime extends past run() completion.

Unlike an auto-deleting QRunnable, the object is deleted on the GUI thread
only after QThread.finished. This is important for rapid page replacement,
cancellation and shutdown with queued results.
"""

import threading
import traceback

from PySide6.QtCore import QThread, Signal

from ..core.operations.coverage import ComparisonCancelled, cancellation_scope


class ComparisonThread(QThread):
    result = Signal(object)
    error = Signal(str)
    status = Signal(str)
    cancelled = Signal()

    def __init__(self, fn, *args, parent=None, **kwargs):
        super().__init__(parent)
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self._cancelled = threading.Event()

    def cancel(self):
        self._cancelled.set()

    def is_cancelled(self):
        return self._cancelled.is_set()

    def run(self):
        if self.is_cancelled():
            self.cancelled.emit()
            return
        try:
            with cancellation_scope(self.is_cancelled):
                from .isolated_task import can_isolate, execute
                if can_isolate(self.fn):
                    value = execute(self.fn, self.args, self.kwargs, self.is_cancelled, self.status.emit)
                else:
                    value = self.fn(*self.args, **self.kwargs)
            if self.is_cancelled():
                store = getattr(value, "store", None)
                if store is not None:
                    store.close()
                self.cancelled.emit()
            else:
                self.result.emit(value)
        except ComparisonCancelled:
            self.cancelled.emit()
        except Exception:
            if self.is_cancelled():
                self.cancelled.emit()
            else:
                self.error.emit(traceback.format_exc())

    def dispose(self):
        """Join before releasing Python callbacks / Qt signal wrappers."""
        self.wait()
        self.fn = None
        self.args = ()
        self.kwargs.clear()
        self.deleteLater()
