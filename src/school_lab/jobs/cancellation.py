"""Cooperative cancellation primitives for managed analysis jobs."""

import threading
from collections.abc import Callable


class CancellationToken:
    """Thread-safe cancellation flag with callbacks for cooperative adapters."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._callbacks: list[Callable[[], None]] = []
        self._cancelled = False

    @property
    def is_cancelled(self) -> bool:
        return self._cancelled

    def cancel(self) -> None:
        callbacks: list[Callable[[], None]]
        with self._lock:
            if self._cancelled:
                return
            self._cancelled = True
            self._event.set()
            callbacks = list(self._callbacks)
            self._callbacks.clear()
        for callback in callbacks:
            callback()

    def add_callback(self, callback: Callable[[], None]) -> None:
        call_now = False
        with self._lock:
            if self._cancelled:
                call_now = True
            else:
                self._callbacks.append(callback)
        if call_now:
            callback()

    def wait(self, timeout: float | None = None) -> bool:
        return self._event.wait(timeout)
