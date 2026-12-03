"""Быстрое чтение содержимого папки с идентификаторами файлов (Windows).

os.scandir не сообщает ни идентификатор файла, ни число жёстких ссылок, ни размер
на диске; os.lstat для каждого файла узнаёт их, но в ~10 раз медленнее обхода.
GetFileInformationByHandleEx(FileIdBothDirectoryInfo) отдаёт всё это пачкой на одно
открытие папки — по скорости это почти как scandir (+10 %).

Используется только анализатором места (только чтение).
"""

from __future__ import annotations

import ctypes
import struct
from ctypes import wintypes
from typing import NamedTuple

from app.utils.winpaths import long_path

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateFileW.restype = wintypes.HANDLE
_k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                             wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
_k32.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
_k32.GetFileInformationByHandleEx.restype = wintypes.BOOL
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.CloseHandle.restype = wintypes.BOOL

_INVALID = wintypes.HANDLE(-1).value
_FILE_LIST_DIRECTORY = 0x1
_SHARE_ALL = 0x7
_OPEN_EXISTING = 3
_FLAG_BACKUP_SEMANTICS = 0x02000000
_FileIdBothDirectoryInfo = 10
_FileIdBothDirectoryRestartInfo = 11
_ERROR_NO_MORE_FILES = 18

# FILE_ID_BOTH_DIR_INFO: NextEntryOffset, FileIndex, CreationTime, LastAccessTime, LastWriteTime,
# ChangeTime, EndOfFile, AllocationSize, FileAttributes, FileNameLength, EaSize (= тег reparse
# point, если у файла атрибут REPARSE_POINT), ShortNameLength, ShortName[12], FileId, FileName
_HDR = struct.Struct("<IIqqqqqqIIIBx24s2xq")
_NAME_OFF = 104
_EPOCH_DIFF = 116444736000000000

_BUF_SIZE = 256 * 1024


class Entry(NamedTuple):
    name: str
    attributes: int
    size: int  # логический размер
    allocated: int  # размер на диске
    file_id: int
    mtime: float
    reparse_tag: int  # 0, если у файла нет reparse point


def listdir(path: str, buf: ctypes.Array | None = None) -> list[Entry]:
    """Содержимое папки без '.' и '..'. OSError(winerror) при ошибке открытия/чтения."""
    h = _k32.CreateFileW(long_path(path), _FILE_LIST_DIRECTORY, _SHARE_ALL, None, _OPEN_EXISTING,
                         _FLAG_BACKUP_SEMANTICS, None)
    if h in (None, _INVALID):
        err = ctypes.get_last_error()
        raise ctypes.WinError(err)
    buf = buf if buf is not None else ctypes.create_string_buffer(_BUF_SIZE)
    out: list[Entry] = []
    unpack = _HDR.unpack_from
    try:
        cls = _FileIdBothDirectoryRestartInfo
        while True:
            if not _k32.GetFileInformationByHandleEx(h, cls, buf, len(buf)):
                err = ctypes.get_last_error()
                if err == _ERROR_NO_MORE_FILES:
                    break
                if out:
                    break  # часть прочитана — отдаём, что есть
                raise ctypes.WinError(err)
            cls = _FileIdBothDirectoryInfo
            raw = buf.raw
            off = 0
            while True:
                (nxt, _idx, _ct, _at, wt, _cht, eof, alloc, attrs, nlen, ea, _snl, _sn, fid) = unpack(raw, off)
                name = raw[off + _NAME_OFF: off + _NAME_OFF + nlen].decode("utf-16-le", "replace")
                if name != "." and name != "..":
                    mtime = (wt - _EPOCH_DIFF) / 10_000_000 if wt > _EPOCH_DIFF else 0.0
                    tag = ea if attrs & 0x400 else 0
                    out.append(Entry(name, attrs, eof, alloc, fid, mtime, tag))
                if not nxt:
                    break
                off += nxt
    finally:
        _k32.CloseHandle(h)
    return out


def new_buffer() -> ctypes.Array:
    return ctypes.create_string_buffer(_BUF_SIZE)
