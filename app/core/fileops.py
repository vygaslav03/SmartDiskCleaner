"""Удаление и перенос файла через ОДИН открытый дескриптор (Windows).

Зачем: проверка «путь не уводит через junction/symlink» и само удаление по имени —
это две разные операции. Между ними папку-родителя можно подменить на junction
(или путь длиннее 260 символов, где os.path.realpath молча сдаётся), и удаление
по имени уйдёт за пределы разрешённой папки.

Здесь файл открывается один раз (без перехода по reparse point в последнем
компоненте), по дескриптору выясняется его настоящий путь (GetFinalPathNameByHandleW),
и, только если он совпал с ожидаемым, удаление/переименование выполняется на том
же дескрипторе. Подмена папок после открытия уже ничего не меняет: дескриптор
указывает на конкретный файл, а не на имя.

Все функции возвращают None при успехе или код причины (как remover в Cleaner)
и никогда не бросают исключений наружу.
"""

from __future__ import annotations

import errno
import os
import stat

from app.utils.winpaths import (
    FILE_ATTRIBUTE_DIRECTORY,
    FILE_ATTRIBUTE_READONLY,
    FILE_ATTRIBUTE_REPARSE_POINT,
    IS_WINDOWS,
    is_reparse_or_link,
    long_path,
    normalize,
    real_normalized_strict,
    strip_long_prefix,
)

# Коды причин (совпадают с safety/cleaner, переводятся в UI как reason.<code>)
R_NOT_FOUND = "not_found"
R_REDIRECTED = "redirected"
R_DIRECTORY = "is_directory"
R_REPARSE = "reparse_point"
R_INACCESSIBLE = "inaccessible"
E_LOCKED = "locked"
E_ACCESS_DENIED = "access_denied"
E_PATH_TOO_LONG = "path_too_long"
E_OS_ERROR = "os_error"
E_EXISTS = "restore_conflict"
E_OTHER_VOLUME = "other_volume"

_ERR_NOT_FOUND = {2, 3}  # FILE_NOT_FOUND, PATH_NOT_FOUND
_ERR_ACCESS = {5}
_ERR_SHARING = {32, 33}
_ERR_TOO_LONG = {206}
_ERR_EXISTS = {80, 183}  # FILE_EXISTS, ALREADY_EXISTS
_ERR_NOT_SAME_DEVICE = {17}


def classify_winerror(code: int) -> str:
    if code in _ERR_NOT_FOUND:
        return R_NOT_FOUND
    if code in _ERR_SHARING:
        return E_LOCKED
    if code in _ERR_ACCESS:
        return E_ACCESS_DENIED
    if code in _ERR_TOO_LONG:
        return E_PATH_TOO_LONG
    if code in _ERR_EXISTS:
        return E_EXISTS
    if code in _ERR_NOT_SAME_DEVICE:
        return E_OTHER_VOLUME
    return E_OS_ERROR


def _classify_os_error(exc: OSError) -> str:
    winerr = getattr(exc, "winerror", None)
    if winerr:
        return classify_winerror(winerr)
    if isinstance(exc, FileNotFoundError):
        return R_NOT_FOUND
    if isinstance(exc, FileExistsError):
        return E_EXISTS
    if exc.errno == errno.EXDEV:
        return E_OTHER_VOLUME
    if exc.errno == errno.ENAMETOOLONG:
        return E_PATH_TOO_LONG
    if isinstance(exc, PermissionError):
        return E_ACCESS_DENIED
    return E_OS_ERROR


# ============================================================== Windows (ctypes)
if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _DELETE = 0x00010000
    _FILE_READ_ATTRIBUTES = 0x80
    _FILE_WRITE_ATTRIBUTES = 0x100
    _SHARE_ALL = 0x1 | 0x2 | 0x4
    _OPEN_EXISTING = 3
    _FLAG_BACKUP_SEMANTICS = 0x02000000
    _FLAG_OPEN_REPARSE_POINT = 0x00200000
    _INVALID_HANDLE = wintypes.HANDLE(-1).value

    # FILE_INFO_BY_HANDLE_CLASS
    _FileBasicInfo = 0
    _FileRenameInfo = 3
    _FileDispositionInfo = 4
    _FileAttributeTagInfo = 9
    _FileDispositionInfoEx = 21
    _FileRenameInfoEx = 22

    _DISP_DELETE = 0x1
    _DISP_POSIX = 0x2
    _DISP_IGNORE_READONLY = 0x10
    _RENAME_POSIX = 0x2

    class _AttrTagInfo(ctypes.Structure):
        _fields_ = [("FileAttributes", wintypes.DWORD), ("ReparseTag", wintypes.DWORD)]

    class _BasicInfo(ctypes.Structure):
        _fields_ = [
            ("CreationTime", ctypes.c_int64),
            ("LastAccessTime", ctypes.c_int64),
            ("LastWriteTime", ctypes.c_int64),
            ("ChangeTime", ctypes.c_int64),
            ("FileAttributes", wintypes.DWORD),
        ]

    _k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    _k32.CreateFileW.restype = wintypes.HANDLE
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.CloseHandle.restype = wintypes.BOOL
    _k32.GetFileInformationByHandleEx.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
    ]
    _k32.GetFileInformationByHandleEx.restype = wintypes.BOOL
    _k32.SetFileInformationByHandle.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
    ]
    _k32.SetFileInformationByHandle.restype = wintypes.BOOL
    _k32.GetFinalPathNameByHandleW.argtypes = [
        wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD,
    ]
    _k32.GetFinalPathNameByHandleW.restype = wintypes.DWORD

    class _Handle:
        """Открытый файл (без перехода по reparse point в последнем компоненте)."""

        def __init__(self, path: str, write_attrs: bool = True) -> None:
            access = _DELETE | _FILE_READ_ATTRIBUTES | (_FILE_WRITE_ATTRIBUTES if write_attrs else 0)
            self.h = _k32.CreateFileW(
                long_path(path), access, _SHARE_ALL, None, _OPEN_EXISTING,
                _FLAG_BACKUP_SEMANTICS | _FLAG_OPEN_REPARSE_POINT, None,
            )
            self.error = ctypes.get_last_error() if self.h in (None, _INVALID_HANDLE) else 0
            if self.error:
                self.h = None

        def close(self) -> None:
            if self.h:
                _k32.CloseHandle(self.h)
                self.h = None

        def attributes(self) -> int | None:
            info = _AttrTagInfo()
            if not _k32.GetFileInformationByHandleEx(
                self.h, _FileAttributeTagInfo, ctypes.byref(info), ctypes.sizeof(info)
            ):
                return None
            return int(info.FileAttributes)

        def final_path(self) -> str | None:
            size = 1024
            while True:
                buf = ctypes.create_unicode_buffer(size)
                n = _k32.GetFinalPathNameByHandleW(self.h, buf, size, 0)  # VOLUME_NAME_DOS
                if n == 0:
                    return None
                if n < size:
                    return strip_long_prefix(buf.value)
                size = n + 1

        def clear_readonly(self, attrs: int) -> bool:
            info = _BasicInfo(0, 0, 0, 0, (attrs & ~FILE_ATTRIBUTE_READONLY) or 0x80)
            return bool(
                _k32.SetFileInformationByHandle(
                    self.h, _FileBasicInfo, ctypes.byref(info), ctypes.sizeof(info)
                )
            )

        def delete(self, attrs: int) -> int:
            """0 — успех, иначе код ошибки Windows."""
            flags = wintypes.DWORD(_DISP_DELETE | _DISP_POSIX | _DISP_IGNORE_READONLY)
            if _k32.SetFileInformationByHandle(
                self.h, _FileDispositionInfoEx, ctypes.byref(flags), ctypes.sizeof(flags)
            ):
                return 0
            err = ctypes.get_last_error()
            if err not in (1, 87, 50):  # нет поддержки Ex (Windows < 10 1809 / FAT) — старый способ
                return err
            if attrs & FILE_ATTRIBUTE_READONLY and not self.clear_readonly(attrs):
                return ctypes.get_last_error() or 5
            flag = ctypes.c_ubyte(1)
            if _k32.SetFileInformationByHandle(
                self.h, _FileDispositionInfo, ctypes.byref(flag), ctypes.sizeof(flag)
            ):
                return 0
            return ctypes.get_last_error()

        def rename(self, dest: str) -> int:
            """Переименование без замены существующего файла. 0 — успех."""
            target = long_path(dest)
            name_bytes = (len(target)) * ctypes.sizeof(ctypes.c_wchar)

            class _RenameInfo(ctypes.Structure):
                _fields_ = [
                    ("Flags", wintypes.DWORD),  # union { BOOLEAN ReplaceIfExists; DWORD Flags; }
                    ("RootDirectory", wintypes.HANDLE),
                    ("FileNameLength", wintypes.DWORD),
                    ("FileName", ctypes.c_wchar * (len(target) + 1)),
                ]

            info = _RenameInfo(0, None, name_bytes, target)
            if _k32.SetFileInformationByHandle(
                self.h, _FileRenameInfo, ctypes.byref(info), ctypes.sizeof(info)
            ):
                return 0
            return ctypes.get_last_error()

    def _open_verified(path: str) -> tuple[_Handle | None, int, str | None]:
        """Открывает файл и проверяет, что это обычный файл ровно по этому пути.

        Возвращает (handle, attrs, reason). handle != None только при reason is None.
        """
        h = _Handle(path)
        if h.error in _ERR_ACCESS:
            h = _Handle(path, write_attrs=False)  # смена атрибутов может быть запрещена ACL
        if h.error:
            return None, 0, classify_winerror(h.error)
        attrs = h.attributes()
        reason = None
        if attrs is None:
            reason = R_INACCESSIBLE
        elif attrs & FILE_ATTRIBUTE_REPARSE_POINT:
            reason = R_REPARSE
        elif attrs & FILE_ATTRIBUTE_DIRECTORY:
            reason = R_DIRECTORY
        else:
            final = h.final_path()
            if final is None:
                reason = R_INACCESSIBLE
            elif normalize(final) != normalize(path):
                reason = R_REDIRECTED
        if reason is not None:
            h.close()
            return None, 0, reason
        return h, attrs or 0, None

    def remove_verified(path: str) -> str | None:
        h, attrs, reason = _open_verified(path)
        if reason is not None:
            return reason
        try:
            err = h.delete(attrs)
            return None if err == 0 else classify_winerror(err)
        finally:
            h.close()

    def move_verified(path: str, dest: str) -> str | None:
        """Переносит файл в dest на том же томе. Существующий dest не перезаписывается."""
        h, _attrs, reason = _open_verified(path)
        if reason is not None:
            return reason
        try:
            err = h.rename(dest)
            return None if err == 0 else classify_winerror(err)
        finally:
            h.close()


# ======================================================= прочие ОС (для тестов)
else:

    def _check_plain(path: str) -> str | None:
        real = real_normalized_strict(path)
        if real is None:
            return R_NOT_FOUND if not os.path.lexists(path) else R_INACCESSIBLE
        if real != normalize(path):
            return R_REDIRECTED
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            return R_NOT_FOUND
        except OSError as exc:
            return _classify_os_error(exc)
        if is_reparse_or_link(st):
            return R_REPARSE
        if stat.S_ISDIR(st.st_mode):
            return R_DIRECTORY
        return None

    def remove_verified(path: str) -> str | None:
        reason = _check_plain(path)
        if reason:
            return reason
        try:
            os.remove(path)
            return None
        except OSError as exc:
            return _classify_os_error(exc)

    def move_verified(path: str, dest: str) -> str | None:
        reason = _check_plain(path)
        if reason:
            return reason
        if os.path.lexists(dest):
            return E_EXISTS
        try:
            os.rename(path, dest)
            return None
        except OSError as exc:
            return _classify_os_error(exc)
