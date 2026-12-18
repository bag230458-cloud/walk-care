from __future__ import annotations

import logging
import threading
from typing import Callable, Iterable

logger = logging.getLogger(__name__)


class JobScheduler:
    """Single-process periodic jobs: run immediately, isolate errors, never overlap."""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._started = False

    def start(self, jobs: Iterable[tuple[float, Callable[[], None]]]) -> None:
        if self._started:
            raise RuntimeError("job scheduler is already started")
        validated: list[tuple[float, Callable[[], None]]] = []
        for interval, func in jobs:
            seconds = float(interval)
            if seconds <= 0:
                raise ValueError("job interval must be positive")
            if not callable(func):
                raise TypeError("job function must be callable")
            validated.append((seconds, func))
        self._started = True
        for seconds, func in validated:
            thread = threading.Thread(
                target=self._run_loop,
                args=(seconds, func),
                name=f"job-{getattr(func, '__name__', 'anonymous')}",
                daemon=True,
            )
            self._threads.append(thread)
            thread.start()

    def _run_loop(self, interval: float, func: Callable[[], None]) -> None:
        while not self._stop.is_set():
            try:
                func()
            except Exception:
                logger.exception("background job failed: %s", getattr(func, "__name__", repr(func)))
            if self._stop.wait(interval):
                break

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        for thread in list(self._threads):
            thread.join(timeout=timeout)
        self._threads.clear()
        self._started = False
