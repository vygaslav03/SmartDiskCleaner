"""Права администратора: проверка и перезапуск с повышением (UAC)."""

from __future__ import annotations

import os
import subprocess
import sys

from app.utils.logger import get_logger
from app.utils.paths import is_frozen, project_root
from app.utils.winpaths import IS_WINDOWS

log = get_logger("permissions")


def is_admin() -> bool:
    """True, если процесс запущен с правами администратора."""
    if IS_WINDOWS:
        try:
            import ctypes

            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except (OSError, AttributeError):
            return False
    geteuid = getattr(os, "geteuid", None)
    return bool(geteuid and geteuid() == 0)


ORIGIN_USER_PREFIX = "--origin-user="


def elevated_as_other_user(argv: list[str] | None = None) -> tuple[str, str] | None:
    """(кто запускал, под кем работаем), если права повышены под другой учётной записью."""
    import getpass

    for arg in argv if argv is not None else sys.argv:
        if arg.startswith(ORIGIN_USER_PREFIX):
            origin = arg[len(ORIGIN_USER_PREFIX):]
            try:
                current = getpass.getuser()
            except Exception:  # noqa: BLE001
                return None
            if origin and origin.lower() != current.lower():
                return origin, current
    return None


def relaunch(extra_args: list[str] | None = None) -> bool:
    """Перезапуск программы (например, после смены языка) с теми же правами."""
    from PySide6.QtCore import QProcess

    from app.utils.single_instance import AFTER_ELEVATION_FLAG

    args = [a for a in sys.argv[1:] if a != AFTER_ELEVATION_FLAG] + [AFTER_ELEVATION_FLAG, *(extra_args or [])]
    if is_frozen():
        ok = QProcess.startDetached(sys.executable, args, str(project_root()))
    else:
        ok = QProcess.startDetached(sys.executable, [str(project_root() / "run.py"), *args], str(project_root()))
    return bool(ok[0] if isinstance(ok, tuple) else ok)


def relaunch_as_admin() -> bool:
    """Запускает копию программы через UAC ('runas').

    Возвращает True, если запрос UAC принят и новый процесс запущен —
    тогда текущий экземпляр должен завершиться. False — пользователь отказал
    или ОС не Windows.
    """
    if not IS_WINDOWS:
        return False
    import ctypes
    import getpass

    from app.utils.single_instance import AFTER_ELEVATION_FLAG

    # Флаг AFTER_ELEVATION_FLAG: новый процесс подождёт, пока этот освободит блокировку
    # единственного экземпляра.
    # Если в окне UAC введут пароль ДРУГОГО администратора, новый процесс будет чистить
    # его профиль (%TEMP%, кэши браузеров), а не ваш — передаём, кто просил, чтобы предупредить.
    try:
        origin = getpass.getuser()
    except Exception:  # noqa: BLE001
        origin = ""
    args = [a for a in sys.argv[1:] if a != AFTER_ELEVATION_FLAG and not a.startswith(ORIGIN_USER_PREFIX)]
    args += [AFTER_ELEVATION_FLAG] + ([ORIGIN_USER_PREFIX + origin] if origin else [])
    if is_frozen():
        executable = sys.executable
        params = subprocess.list2cmdline(args)
    else:
        # pythonw.exe, чтобы не появлялось консольное окно
        exe_dir = os.path.dirname(sys.executable)
        pythonw = os.path.join(exe_dir, "pythonw.exe")
        executable = pythonw if os.path.exists(pythonw) else sys.executable
        params = subprocess.list2cmdline([str(project_root() / "run.py"), *args])

    shell32 = ctypes.windll.shell32
    shell32.ShellExecuteW.restype = ctypes.c_void_p
    result = shell32.ShellExecuteW(None, "runas", executable, params, str(project_root()), 1)
    ok = (result or 0) > 32
    log.info("Запрос повышения прав: %s", "принят" if ok else "отклонён")
    return ok
