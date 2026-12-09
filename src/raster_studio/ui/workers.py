"""Run blocking work off the GUI thread."""

from __future__ import annotations

import logging
import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

log = logging.getLogger("raster_studio.ui.workers")


class _Signals(QObject):
    done = Signal(object)
    failed = Signal(object)


class _Task(QRunnable):
    def __init__(self, fn: Callable[[], Any]) -> None:
        super().__init__()
        self.fn = fn
        self.signals = _Signals()

    def run(self) -> None:
        try:
            result = self.fn()
        except Exception as exc:  # reported to the GUI, never swallowed
            log.warning("background task failed", extra={"data": {"trace": traceback.format_exc()}})
            self.signals.failed.emit(exc)
        else:
            self.signals.done.emit(result)


_active: set[_Task] = set()


def run_in_background(fn: Callable[[], Any], on_done: Callable[[Any], None], on_error: Callable[[Exception], None]) -> None:
    """Run ``fn`` on the global thread pool; callbacks run on the GUI thread.

    Only pure functions that do not touch an open document's state may be
    passed here (decoding files, compositing a snapshot, encoding PNGs).
    """
    task = _Task(fn)
    _active.add(task)

    def finish(cb, value):
        _active.discard(task)
        cb(value)

    task.signals.done.connect(lambda r: finish(on_done, r))
    task.signals.failed.connect(lambda e: finish(on_error, e))
    task.setAutoDelete(False)
    QThreadPool.globalInstance().start(task)
