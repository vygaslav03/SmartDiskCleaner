"""Общие помощники для тестов. Все файлы создаются ТОЛЬКО во временных папках."""

from __future__ import annotations

import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path


def set_file_age(path: Path, age_seconds: float) -> None:
    """Делает файл «старым»: дата изменения и (на Windows) дата создания в прошлом.

    Сканер считает свежесть по самой поздней из дат, поэтому одного os.utime мало.
    """
    t = time.time() - age_seconds
    os.utime(path, (t, t))
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k32.SetFileTime.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    ft = ctypes.c_uint64(int((t + 11644473600) * 10_000_000))
    # FILE_WRITE_ATTRIBUTES, share all, OPEN_EXISTING, BACKUP_SEMANTICS (и для папок)
    h = k32.CreateFileW(str(path), 0x100, 7, None, 3, 0x02000000, None)
    if h in (None, wintypes.HANDLE(-1).value):
        raise OSError(ctypes.get_last_error(), "CreateFileW", str(path))
    try:
        if not k32.SetFileTime(h, ctypes.byref(ft), None, None):
            raise OSError(ctypes.get_last_error(), "SetFileTime", str(path))
    finally:
        k32.CloseHandle(h)


class TempDirTestCase(unittest.TestCase):
    """Создаёт изолированную временную папку для каждого теста и удаляет её после."""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="diskcleaner_test_")
        # realpath: на macOS /var -> /private/var, на Windows — раскрытие 8.3-имён
        self.tmp = Path(os.path.realpath(self._tmp))

    def tearDown(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    # -------------------------------------------------------------- helpers
    def make_file(self, rel: str, size: int = 100, age_seconds: float = 0, content: bytes | None = None) -> Path:
        path = self.tmp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        data = content if content is not None else os.urandom(size)
        path.write_bytes(data)
        if age_seconds:
            set_file_age(path, age_seconds)
        return path

    def make_dir(self, rel: str) -> Path:
        path = self.tmp / rel
        path.mkdir(parents=True, exist_ok=True)
        return path

    def try_symlink(self, target: Path, link: Path, is_dir: bool = False) -> bool:
        """Создаёт symlink; на Windows без прав разработчика это невозможно — тест пропускается."""
        link.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(target, link, target_is_directory=is_dir)
            return True
        except (OSError, NotImplementedError):
            pass
        if is_dir and os.name == "nt":
            # Для папок на Windows есть junction: он создаётся без прав администратора
            # и для программы так же опасен, как symlink, — тест не пропускается.
            try:
                import _winapi

                _winapi.CreateJunction(str(target), str(link))
                return True
            except OSError:
                return False
        return False
