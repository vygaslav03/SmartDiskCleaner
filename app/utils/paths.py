"""Пути приложения: ресурсы (в т.ч. внутри PyInstaller-сборки), данные, логи."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from app import LEGACY_APP_ID, __app_id__
from app.utils.logger import get_logger

log = get_logger("paths")


def is_frozen() -> bool:
    """True, если запущено из собранного PyInstaller'ом .exe."""
    return bool(getattr(sys, "frozen", False))


def project_root() -> Path:
    """Корень проекта (в dev-режиме) или папка с .exe (в собранном виде)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def resource_path(relative: str) -> Path:
    """Путь к ресурсу (assets/...). В onefile-сборке ресурсы лежат в sys._MEIPASS."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / relative
    return project_root() / relative


def _is_writable_dir(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write_test"
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        probe.unlink()
        return True
    except OSError:
        return False


_DATA_DIR: Path | None = None

# Файл-маркер портативного режима рядом с .exe: настройки и история хранятся рядом
# с программой. Без маркера — всегда %LOCALAPPDATA%\SmartDiskCleaner.
PORTABLE_MARKERS = ("portable.txt", "portable")

# Что переносится из старой «портативной» папки при первом запуске новой версии.
_MIGRATE_FILES = ("settings.json", "history.json", "winapp2.ini", "memory_actions.json")


def is_portable() -> bool:
    root = project_root()
    return any((root / m).is_file() for m in PORTABLE_MARKERS)


def _local_data_dir() -> Path | None:
    local = os.environ.get("LOCALAPPDATA")
    return Path(local) / __app_id__ if local else None


def _migrate_legacy(src: Path, dst: Path) -> None:
    """Раньше .exe хранил данные рядом с собой, если туда можно было писать.

    Переносим (копируем) их один раз, чтобы пользователь не потерял исключения
    и историю. Существующие файлы в новой папке не перезаписываются.
    """
    import shutil

    for name in _MIGRATE_FILES:
        old, new = src / name, dst / name
        try:
            if old.is_file() and not new.exists():
                dst.mkdir(parents=True, exist_ok=True)
                shutil.copy2(old, new)
        except OSError:
            continue


def data_dir() -> Path:
    """Папка для settings.json, history.json и logs/.

    * собранный .exe: %LOCALAPPDATA%\\SmartDiskCleaner; рядом с .exe — только если там
      лежит маркер portable.txt (явный портативный режим).
      Раньше выбор зависел от того, можно ли писать в папку программы, — и обычный
      запуск и запуск «от администратора» из Program Files читали РАЗНЫЕ настройки
      (исключения из одного сеанса не действовали в другом);
    * запуск из исходников: корень проекта (как и раньше).
    """
    global _DATA_DIR
    if _DATA_DIR is not None:
        return _DATA_DIR
    migrate_legacy_local_data()
    root = project_root()
    local = _local_data_dir()
    if not is_frozen() or is_portable():
        candidates = [root]
    else:
        candidates = []
    if local is not None:
        candidates.append(local)
    candidates.append(Path.home() / f".{__app_id__.lower()}")
    for cand in candidates:
        if _is_writable_dir(cand):
            _DATA_DIR = cand
            break
    else:
        _DATA_DIR = candidates[-1]
    if is_frozen() and _DATA_DIR != root:
        _migrate_legacy(root, _DATA_DIR)
    return _DATA_DIR


def own_private_dirs() -> list[str]:
    """Папки самой программы, которые нельзя чистить и сканировать как мусор:
    распакованная onefile-сборка (%TEMP%\\_MEIxxxx), данные и карантин."""
    out: list[str] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        out.append(str(meipass))
    if is_frozen():
        try:
            out.append(str(data_dir()))
        except OSError:
            pass
    try:
        out.append(str(quarantine_dir()))
    except OSError:
        pass
    return out


_MIGRATED = False


def migrate_legacy_local_data() -> None:
    """%LOCALAPPDATA%\\DiskCleaner -> %LOCALAPPDATA%\\SmartDiskCleaner (один раз).

    Переименование в пределах тома мгновенное и переносит всё сразу: настройки,
    историю, логи и карантин (файлы в нём можно будет восстановить, как раньше).
    Если новая папка уже есть — ничего не трогаем.
    """
    global _MIGRATED
    if _MIGRATED:
        return
    _MIGRATED = True
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return
    old, new = Path(local) / LEGACY_APP_ID, Path(local) / __app_id__
    try:
        if old.is_dir() and not old.is_symlink() and not new.exists():
            os.rename(old, new)
            log.info("Данные перенесены: %s -> %s", old, new)
    except OSError as exc:
        log.warning("Не удалось перенести данные из %s: %s", old, exc)


def quarantine_dir() -> Path:
    """Папка карантина: %LOCALAPPDATA%\\SmartDiskCleaner\\Quarantine (тот же диск, что и мусор)."""
    migrate_legacy_local_data()
    local = os.environ.get("LOCALAPPDATA")
    try:
        from app.utils.winpaths import known_folder

        local = known_folder("LocalAppData") or local
    except Exception:  # noqa: BLE001
        pass
    if local:
        return Path(local) / __app_id__ / "Quarantine"
    return data_dir() / "quarantine"


def logs_dir() -> Path:
    return data_dir() / "logs"
