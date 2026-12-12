"""Wait for pure I/O without blocking Qt or giving worker threads live layers."""

from concurrent.futures import ThreadPoolExecutor
from functools import wraps

from .run_context import is_cancel_requested

_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="gaia-io")


def run_io(fn, *args, deadline=180, on_cancel=None, **kwargs):
    """Only submit functions operating on data snapshots, files or network clients."""
    from qgis.PyQt.QtCore import QCoreApplication, QEventLoop, QThread, QTimer

    if is_cancel_requested():
        raise RuntimeError("Cancelled by user.")
    app = QCoreApplication.instance()
    if app is None or QThread.currentThread() != app.thread():
        return fn(*args, **kwargs)

    future = _POOL.submit(fn, *args, **kwargs)
    loop = QEventLoop()
    tick = QTimer()
    expired = QTimer()
    expired.setSingleShot(True)
    expired.timeout.connect(loop.quit)

    def poll():
        if future.done() or is_cancel_requested():
            loop.quit()

    tick.timeout.connect(poll)
    tick.start(25)
    expired.start(int(deadline * 1000))
    try:
        if not future.done():
            (getattr(loop, "exec", None) or loop.exec_)()
        if is_cancel_requested() or not future.done():
            future.cancel()
            if on_cancel:
                on_cancel()
            if is_cancel_requested():
                raise RuntimeError("Cancelled by user.")
            raise TimeoutError("Background operation timed out")
        return future.result()
    finally:
        tick.stop()
        expired.stop()


def background_io(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        return run_io(fn, *args, **kwargs)

    return wrapper
