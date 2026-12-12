"""Shared runtime context for AI assistant tool execution (cancel, UI pump, processing feedback)."""

from __future__ import annotations

import threading
import time
from typing import Any, Optional

_active_worker_lock = threading.Lock()
_active_worker: Any = None


def set_active_worker(worker: Any) -> None:
    """Register the current AiWorker so tools can honor user cancel."""
    global _active_worker
    with _active_worker_lock:
        _active_worker = worker


def clear_active_worker(worker=None) -> None:
    global _active_worker
    with _active_worker_lock:
        if worker is None or _active_worker is worker:
            _active_worker = None


def is_cancel_requested() -> bool:
    """True if the user cancelled the running assistant request."""
    with _active_worker_lock:
        worker = _active_worker
    if worker is None:
        return False
    cancelled = getattr(worker, "is_cancel_requested", None)
    if callable(cancelled):
        return bool(cancelled())
    return False


def pump_gui_events(max_iterations: int = 1) -> None:
    """Process pending Qt events so QGIS stays responsive during long tool work."""
    try:
        from qgis.PyQt.QtCore import QEventLoop
        from qgis.PyQt.QtWidgets import QApplication

        app = QApplication.instance()
        if app is None:
            return
        for _ in range(max(1, max_iterations)):
            app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 50)
    except Exception:
        pass


def wait_with_ui_pump(seconds: float, step: float = 0.05) -> bool:
    """Sleep up to *seconds*, pumping the GUI each step. Returns False if cancelled."""
    deadline = time.monotonic() + max(0.0, seconds)
    while time.monotonic() < deadline:
        if is_cancel_requested():
            return False
        pump_gui_events()
        time.sleep(min(step, deadline - time.monotonic()))
    return not is_cancel_requested()


class GaiaProcessingFeedback:
    """QgsProcessingFeedback that keeps the UI alive and respects assistant cancel."""

    def __init__(self):
        from qgis.core import QgsProcessingFeedback

        class _Feedback(QgsProcessingFeedback):
            def __init__(self, outer):
                super().__init__()
                self._outer = outer

            def isCanceled(self) -> bool:
                if is_cancel_requested():
                    return True
                return super().isCanceled()

            def setProgress(self, progress: float) -> None:
                super().setProgress(progress)
                pump_gui_events()

            def pushInfo(self, info: str) -> None:
                super().pushInfo(info)
                pump_gui_events()

        self._impl = _Feedback(self)

    @property
    def feedback(self):
        return self._impl


def run_processing(
    algorithm: Any,
    parameters: dict[str, Any],
    *,
    context: Optional[Any] = None,
) -> dict[str, Any]:
    """Run processing.run with UI pump and cancel-aware feedback."""
    import processing

    if is_cancel_requested():
        raise RuntimeError("Cancelled by user.")

    fb = GaiaProcessingFeedback()

    pump_gui_events()
    try:
        if is_cancel_requested():
            raise RuntimeError("Cancelled by user.")
        extra = {} if context is None else {"context": context}
        result = processing.run(algorithm, parameters, feedback=fb.feedback, **extra)
        if fb.feedback.isCanceled():
            raise RuntimeError("Cancelled by user.")
        return result
    finally:
        pump_gui_events()