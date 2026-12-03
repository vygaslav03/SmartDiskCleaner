"""Фоновые задачи: QObject-worker в отдельном QThread.

Сигналы worker'а проходят через _Relay — объект, живущий в GUI-потоке, поэтому
колбэки (в т.ч. lambda) гарантированно выполняются в главном потоке
(queued connection), и интерфейс не блокируется.

Жизненный цикл потока:
* после завершения поток и worker удаляются (deleteLater) — объекты не копятся
  от запуска к запуску;
* пока поток работает, на него держится сильная ссылка в _LIVE. Если задача не
  успела остановиться к закрытию окна (DISM, зависший сетевой диск), QThread не
  будет уничтожен на ходу — в Qt 6 это аварийное завершение процесса (0xC0000409).
  main() в таком случае завершает процесс через os._exit.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QCoreApplication, QObject, QThread, Signal, Slot

from app.utils.logger import get_logger

log = get_logger("workers")

# Работающие потоки (сильные ссылки): поток не должен уничтожаться, пока работает.
_LIVE: set[QThread] = set()


class _Worker(QObject):
    progress = Signal(object)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, fn: Callable[..., Any], args: tuple, kwargs: dict, cancel: threading.Event) -> None:
        super().__init__()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs
        self._cancel = cancel

    @Slot()
    def run(self) -> None:
        try:
            result = self._fn(
                *self._args, progress_cb=self.progress.emit, cancel_event=self._cancel, **self._kwargs
            )
        except Exception as exc:  # noqa: BLE001 - любая ошибка задачи показывается пользователю
            log.exception("Ошибка фоновой задачи")
            self.failed.emit(f"{type(exc).__name__}: {exc}")
            return
        self.finished.emit(result)


class _Relay(QObject):
    progress = Signal(object)
    finished = Signal(object)
    failed = Signal(str)


class Task(QObject):
    """Дескриптор запущенной задачи. Храните ссылку на него, пока задача выполняется."""

    def __init__(
        self,
        parent: QObject,
        fn: Callable[..., Any],
        *args: Any,
        on_progress: Callable[[Any], None] | None = None,
        on_finished: Callable[[Any], None] | None = None,
        on_failed: Callable[[str], None] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(parent)
        self.cancel_event = threading.Event()
        self._running = True
        self._relay = _Relay(self)
        thread = QThread()
        self._thread: QThread | None = thread
        self._worker = _Worker(fn, args, kwargs, self.cancel_event)
        self._worker.moveToThread(thread)

        # worker (фоновый поток) -> relay (GUI-поток): queued connection
        self._worker.progress.connect(self._relay.progress)
        self._worker.finished.connect(self._relay.finished)
        self._worker.failed.connect(self._relay.failed)
        if on_progress:
            self._relay.progress.connect(on_progress)
        self._relay.finished.connect(self._mark_done)
        self._relay.failed.connect(self._mark_done)
        if on_finished:
            self._relay.finished.connect(on_finished)
        if on_failed:
            self._relay.failed.connect(on_failed)

        thread.started.connect(self._worker.run)
        self._worker.finished.connect(thread.quit)
        self._worker.failed.connect(thread.quit)
        thread.finished.connect(self._worker.deleteLater)
        thread.finished.connect(self._on_thread_finished)
        _LIVE.add(thread)
        thread.start()

    def _mark_done(self, *_: Any) -> None:
        self._running = False

    @Slot()
    def _on_thread_finished(self) -> None:
        thread, self._thread = self._thread, None
        if thread is not None:
            _LIVE.discard(thread)
            thread.deleteLater()
        # Сам дескриптор тоже больше не нужен Qt (страница держит лишь Python-ссылку;
        # running/cancel/shutdown работают и после удаления C++-объекта).
        self.deleteLater()

    @property
    def running(self) -> bool:
        return self._running

    def cancel(self) -> None:
        self.cancel_event.set()

    def shutdown(self, timeout_ms: int = 0) -> bool:
        """Отмена и (необязательно) ожидание. True — поток уже остановлен.

        По умолчанию только просит задачу остановиться: окно ждёт все задачи разом
        (wait_all), а не по очереди по несколько секунд на страницу.
        """
        self.cancel_event.set()
        thread = self._thread
        if thread is None or not thread.isRunning():
            return True
        if timeout_ms > 0:
            return thread.wait(timeout_ms)
        return False


def any_running() -> bool:
    return any(t.isRunning() for t in list(_LIVE))


def wait_all(timeout_ms: int, process_events: bool = True) -> bool:
    """Ждёт завершения всех фоновых потоков. True — все остановились.

    process_events=True — окно продолжает перерисовываться, а результаты задач
    (queued-сигналы) доставляются, пока идёт ожидание.
    """
    deadline = time.monotonic() + timeout_ms / 1000
    while True:
        alive = [t for t in list(_LIVE) if t.isRunning()]
        if not alive:
            return True
        if time.monotonic() >= deadline:
            return False
        if process_events and QCoreApplication.instance() is not None:
            QCoreApplication.processEvents()
        alive[0].wait(50)
