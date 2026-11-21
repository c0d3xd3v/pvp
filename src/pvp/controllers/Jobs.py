"""Long-running file work (loading, saving, exporting) off the GUI thread.

A job is split in two: `work` runs on a worker thread and must not touch the
project, the scene or Qt objects — it gets its inputs as arguments (a snapshot
taken on the GUI thread) and returns a result. `done(result)` then runs on the
GUI thread and applies it. One job at a time; while one runs, `busy` is true
and QML shows a modal overlay, so the user can't edit what the job reads.
"""
import threading
import time
import traceback
from typing import Any, Callable

from PySide6.QtCore import Property, QObject, Qt, Signal, Slot


class Jobs(QObject):
    busyChanged = Signal()
    failed = Signal(str, str)               # title, message (QML shows a dialog)
    __finished = Signal(object, object)     # worker -> GUI thread: result, exception

    def __init__(self, parent=None):
        super().__init__(parent)
        self.__busy = False
        self.__message = ""
        self.__current: tuple | None = None   # (done, title) of the running job
        self.__thread: threading.Thread | None = None
        self.__finished.connect(self.__on_finished, Qt.QueuedConnection)

    @Property(bool, notify=busyChanged)
    def busy(self) -> bool:
        return self.__busy

    @Property(str, notify=busyChanged)
    def message(self) -> str:
        return self.__message

    def run(self, message: str, work: Callable[[], Any], done: Callable[[Any], None],
            error_title: str = "Error") -> bool:
        """Start `work` in the background; returns False while another job runs.
        An exception from `work` or `done` is printed and reported through
        `failed(error_title, text)`."""
        if self.__busy:
            print(f"Jobs: busy with '{self.__message}', '{message}' not started")
            return False
        self.__set_busy(True, message)
        self.__current = (done, error_title)

        def target():
            started = time.perf_counter()
            try:
                result, error = work(), None
            except Exception as e:
                traceback.print_exc()
                result, error = None, e
            print(f"Jobs: '{message}' took {time.perf_counter() - started:.1f} s")
            try:
                self.__finished.emit(result, error)
            except RuntimeError:
                pass    # the app quit while the job ran: nobody left to tell

        self.__thread = threading.Thread(target=target, name=f"job: {message}", daemon=True)
        self.__thread.start()
        return True

    def wait(self, timeout: float | None = None):
        """Block until the worker returned (tests, shutdown). `done` still
        needs the event loop to run."""
        if self.__thread is not None:
            self.__thread.join(timeout)

    @Slot(object, object)
    def __on_finished(self, result, error):
        done, title = self.__current
        self.__current, self.__thread = None, None
        if error is None:
            try:
                done(result)
            except Exception as e:
                traceback.print_exc()
                error = e
        self.__set_busy(False, "")
        if error is not None:
            self.failed.emit(title, str(error) or type(error).__name__)

    def __set_busy(self, busy: bool, message: str):
        self.__busy, self.__message = busy, message
        self.busyChanged.emit()
