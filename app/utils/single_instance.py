"""Один запущенный экземпляр программы на пользователя.

Два окна одновременно делили бы settings.json, history.json и карантин: одно
могло удалить просроченную сессию карантина, пока другое из неё восстанавливает,
а история теряла записи. Поэтому:

* QLockFile в папке данных — кто держит блокировку, тот и работает (зависшая
  блокировка после сбоя снимается автоматически: Qt проверяет PID владельца);
* QLocalServer — второй запуск просит первый показать окно и сразу выходит.

После «Перезапустить от имени администратора» новый процесс стартует, пока
старый ещё закрывается, поэтому с флагом --after-elevation блокировка ждётся дольше.
"""

from __future__ import annotations

import getpass
import hashlib
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QLockFile, QObject
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from app import __app_id__
from app.utils.logger import get_logger

log = get_logger("single_instance")

AFTER_ELEVATION_FLAG = "--after-elevation"
_ACTIVATE = b"activate"


def _server_name() -> str:
    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001
        user = "user"
    digest = hashlib.sha1(user.lower().encode("utf-8")).hexdigest()[:12]
    return f"{__app_id__}-{digest}"


class SingleInstance(QObject):
    def __init__(self, lock_dir: Path) -> None:
        super().__init__()
        lock_dir.mkdir(parents=True, exist_ok=True)
        self._lock = QLockFile(str(lock_dir / "app.lock"))
        self._lock.setStaleLockTime(0)  # устаревшей считается только блокировка умершего процесса
        self._server: QLocalServer | None = None
        self._on_activate: Callable[[], None] | None = None

    def acquire(self, wait_ms: int = 0) -> bool:
        """True — этот процесс единственный (блокировка получена)."""
        if self._lock.tryLock(wait_ms):
            return True
        # Проверка «владелец умер» (например, после сбоя) — и ещё одна попытка.
        if self._lock.removeStaleLockFile() and self._lock.tryLock(0):
            return True
        return False

    def notify_running(self, timeout_ms: int = 1000) -> bool:
        """Просит уже запущенный экземпляр показать окно. True — получилось."""
        sock = QLocalSocket()
        sock.connectToServer(_server_name())
        if not sock.waitForConnected(timeout_ms):
            return False
        sock.write(_ACTIVATE)
        ok = sock.waitForBytesWritten(timeout_ms)
        sock.disconnectFromServer()
        return ok

    def listen(self, on_activate: Callable[[], None]) -> None:
        self._on_activate = on_activate
        server = QLocalServer(self)
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        QLocalServer.removeServer(_server_name())
        if not server.listen(_server_name()):
            log.warning("Не удалось открыть канал активации окна: %s", server.errorString())
            return
        server.newConnection.connect(self._on_connection)
        self._server = server

    def _on_connection(self) -> None:
        assert self._server is not None
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            if sock is None:
                break
            sock.readyRead.connect(lambda s=sock: self._read(s))
            sock.disconnected.connect(sock.deleteLater)

    def _read(self, sock: QLocalSocket) -> None:
        data = bytes(sock.readAll().data())
        if _ACTIVATE in data and self._on_activate is not None:
            log.info("Повторный запуск: показываю окно")
            self._on_activate()

    def release(self) -> None:
        if self._server is not None:
            self._server.close()
        self._lock.unlock()
