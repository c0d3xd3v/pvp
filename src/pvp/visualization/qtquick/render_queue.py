"""Scene changes made by the GUI thread, applied by Qt Quick's render thread.

VTK renders on the render thread while the controllers live on the GUI
thread. Instead of locking the scene, the controllers never touch VTK
objects themselves: they post commands here, and the render thread runs them
in QQuickFramebufferObject.Renderer.synchronize(), where Qt keeps the GUI
thread blocked. So every VTK object is only ever used by the render thread,
and a command may read GUI-side state (the project, controller fields)
without races.
"""
import functools
import traceback
from collections import deque
from typing import Callable


class RenderQueue:
    def __init__(self):
        self.__pending: deque[Callable[[], None]] = deque()
        self.__running = False
        self.__request_frame: Callable[[], None] = lambda: None

    def set_frame_requester(self, request_frame: Callable[[], None]):
        """GUI-thread callable that schedules a frame (QQuickItem.update)."""
        self.__request_frame = request_frame
        if self.__pending:
            request_frame()

    def post(self, command: Callable[[], None]):
        """Run `command` on the render thread before the next frame. Called
        while the queue is being run (a command calling another), it runs
        right away so the order stays as written."""
        if self.__running:
            command()
            return
        self.__pending.append(command)
        self.__request_frame()

    def run_pending(self):
        """Render thread, from synchronize() — the GUI thread is blocked."""
        self.__running = True
        try:
            while self.__pending:
                command = self.__pending.popleft()
                try:
                    command()
                except Exception:
                    traceback.print_exc()   # one broken command must not drop the rest
        finally:
            self.__running = False

    def has_pending(self) -> bool:
        return bool(self.__pending)


def on_render_thread(method):
    """Method decorator: the call is posted to `self._render_queue` and runs
    on the render thread; the caller gets None back immediately."""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        self._render_queue.post(lambda: method(self, *args, **kwargs))
    return wrapper
