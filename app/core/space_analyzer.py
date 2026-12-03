"""Анализ занятого места: дерево папок с размерами (только чтение, ничего не удаляет).

Обход итеративный, без перехода по symlink/junction/точкам монтирования. Для каждой
папки хранится суммарный размер, размер на диске, число файлов и N самых больших
файлов непосредственно в ней — этого хватает для «проваливания» в дерево без
хранения всех файлов диска в памяти.

* Пропускаются только ссылки (reparse point с тегом-«суррогатом имени»: symlink,
  junction, точка монтирования). Прочие reparse point — обычные файлы и папки:
  OneDrive (в т. ч. загруженные), сжатые WOF/CompactOS, дедупликация.
* Файлы OneDrive «только в облаке» не учитываются в размере: места на диске нет.
* Жёсткие ссылки (WinSxS ↔ System32) считаются один раз — как в режиме MFT.
  В Windows идентификатор файла берётся при чтении папки (win_dirlist), без
  отдельного запроса к каждому файлу.
"""

from __future__ import annotations

import heapq
import os
import stat
import threading
import time
from dataclasses import dataclass, field

from app.core.scanner import Throttle
from app.models.file_item import FileItem
from app.utils import winpaths
from app.utils.logger import get_logger
from app.utils.winpaths import (
    CLOUD_ONLY_MASK,
    FILE_ATTRIBUTE_DIRECTORY,
    FILE_ATTRIBUTE_REPARSE_POINT,
    IS_WINDOWS,
    is_cloud_only,
    is_name_surrogate,
    is_reparse_or_link,
    long_path,
)

log = get_logger("space_analyzer")

TOP_FILES_PER_DIR = 30


@dataclass(eq=False)
class DirNode:
    name: str
    path: str
    parent: "DirNode | None" = None
    children: list["DirNode"] = field(default_factory=list)
    own_size: int = 0  # файлы непосредственно в папке
    own_files: int = 0
    own_alloc: int = 0  # размер на диске (с учётом сжатия, разреженности, кластеров)
    size: int = 0  # с учётом подпапок
    alloc: int = 0
    files: int = 0
    dirs: int = 0
    mtime: float = 0.0
    errors: int = 0
    access_denied: bool = False
    # куча (size, counter, FileItem) — самые большие файлы в этой папке
    _top: list = field(default_factory=list, repr=False)

    @property
    def top_files(self) -> list[FileItem]:
        return [e[2] for e in sorted(self._top, key=lambda e: e[0], reverse=True)]

    def sorted_children(self) -> list["DirNode"]:
        return sorted(self.children, key=lambda n: n.size, reverse=True)


@dataclass
class SpaceResult:
    root: DirNode
    scanned_files: int = 0
    scanned_dirs: int = 0
    errors: int = 0
    skipped_links: int = 0
    cloud_only_files: int = 0
    # Жёсткие ссылки: дополнительные имена уже учтённых файлов (не прибавлены к размеру).
    hardlink_files: int = 0
    hardlink_bytes: int = 0
    duration: float = 0.0
    cancelled: bool = False
    method: str = "walk"  # "walk" — обход папок, "mft" — чтение таблицы NTFS
    fallback_reason: str = ""  # почему не MFT (если пробовали)


class SpaceAnalyzer:
    def __init__(self, top_files_per_dir: int = TOP_FILES_PER_DIR, prefer_mft: bool = False) -> None:
        self.top_n = max(1, top_files_per_dir)
        self.prefer_mft = prefer_mft

    def analyze(
        self,
        root: str,
        progress_cb=None,
        cancel_event: threading.Event | None = None,
    ) -> SpaceResult:
        """Быстрый путь через MFT (если разрешён и возможен), иначе — обычный обход папок."""
        reason = ""
        if self.prefer_mft:
            from app.core.mft_reader import MftAnalyzer, mft_unavailable_reason

            real_root = winpaths.strip_long_prefix(os.path.realpath(root))
            reason = mft_unavailable_reason(real_root) or ""
            if not reason:
                try:
                    return MftAnalyzer(self.top_n).analyze(real_root, progress_cb, cancel_event)
                except Exception as e:  # noqa: BLE001 — любая ошибка MFT -> безопасный обычный обход
                    log.warning("MFT недоступна для %s, обычный обход: %s", real_root, e)
                    reason = "error"
            else:
                log.info("MFT не используется (%s), обычный обход", reason)
        result = self._walk(root, progress_cb, cancel_event)
        result.fallback_reason = reason
        return result

    def _walk(
        self,
        root: str,
        progress_cb=None,
        cancel_event: threading.Event | None = None,
    ) -> SpaceResult:
        cancel = cancel_event or threading.Event()
        t0 = time.monotonic()
        root_path = winpaths.strip_long_prefix(os.path.realpath(root))
        root_node = DirNode(name=root_path, path=root_path)
        result = SpaceResult(root=root_node)
        progress = Throttle(progress_cb, 0.15)
        all_nodes: list[DirNode] = [root_node]
        stack: list[DirNode] = [root_node]
        state = _WalkState()
        log.info("Анализ места: %s", root_path)
        list_dir = self._list_windows if IS_WINDOWS else self._list_posix

        while stack:
            if cancel.is_set():
                result.cancelled = True
                break
            node = stack.pop()
            result.scanned_dirs += 1
            try:
                entries = list_dir(node.path, state)
            except PermissionError:
                node.access_denied = True
                node.errors += 1
                result.errors += 1
                continue
            except (FileNotFoundError, NotADirectoryError):
                continue
            except OSError:
                node.errors += 1
                result.errors += 1
                continue
            for name, attrs, is_dir, size, alloc, file_id, mtime, tag in entries:
                if attrs & FILE_ATTRIBUTE_REPARSE_POINT and (tag is None or is_name_surrogate(tag)):
                    result.skipped_links += 1  # symlink / junction / точка монтирования
                    continue
                full = os.path.join(node.path, name)
                if is_dir:
                    child = DirNode(name=name, path=full, parent=node, mtime=mtime)
                    node.children.append(child)
                    all_nodes.append(child)
                    stack.append(child)
                    continue
                result.scanned_files += 1
                if attrs & CLOUD_ONLY_MASK:
                    result.cloud_only_files += 1
                    continue
                if file_id:
                    if file_id in state.seen_ids:
                        result.hardlink_files += 1
                        result.hardlink_bytes += size
                        continue
                    state.seen_ids.add(file_id)
                node.own_size += size
                node.own_alloc += alloc
                node.own_files += 1
                state.total_bytes += size
                state.counter += 1
                if len(node._top) < self.top_n:
                    heapq.heappush(node._top, (size, state.counter, FileItem(full, size, mtime)))
                elif size > node._top[0][0]:
                    heapq.heapreplace(node._top, (size, state.counter, FileItem(full, size, mtime)))
            progress(
                {
                    "dirs": result.scanned_dirs,
                    "files": result.scanned_files,
                    "bytes": state.total_bytes,
                    "current": node.path,
                }
            )

        _sum_up(all_nodes)
        result.duration = time.monotonic() - t0
        progress(
            {"dirs": result.scanned_dirs, "files": result.scanned_files, "bytes": state.total_bytes,
             "current": ""},
            force=True,
        )
        log.info(
            "Анализ места завершён%s: %d папок, %d файлов, %d байт (на диске %d), "
            "жёстких ссылок %d (%d байт), ошибок %d, %.1f c",
            " (отменён)" if result.cancelled else "",
            result.scanned_dirs, result.scanned_files, root_node.size, root_node.alloc,
            result.hardlink_files, result.hardlink_bytes, result.errors, result.duration,
        )
        return result

    # ------------------------------------------------------------ чтение папки
    @staticmethod
    def _list_windows(path: str, state: "_WalkState") -> list[tuple]:
        from app.utils.win_dirlist import listdir, new_buffer

        if state.buf is None:
            state.buf = new_buffer()
        return [
            (e.name, e.attributes, bool(e.attributes & FILE_ATTRIBUTE_DIRECTORY), e.size, e.allocated,
             e.file_id, e.mtime, e.reparse_tag)
            for e in listdir(path, state.buf)
        ]

    @staticmethod
    def _list_posix(path: str, state: "_WalkState") -> list[tuple]:
        out = []
        with os.scandir(long_path(path)) as it:
            for entry in it:
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    state.stat_errors += 1
                    continue
                link = is_reparse_or_link(st)
                if not link and not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                    continue
                attrs = FILE_ATTRIBUTE_REPARSE_POINT if link else 0
                if is_cloud_only(st):
                    attrs |= CLOUD_ONLY_MASK
                blocks = getattr(st, "st_blocks", None)
                alloc = blocks * 512 if blocks is not None else int(st.st_size)
                file_id = st.st_ino if st.st_nlink > 1 else 0
                out.append((entry.name, attrs, stat.S_ISDIR(st.st_mode), int(st.st_size), alloc, file_id,
                            float(st.st_mtime), None if link else 0))
        return out


class _WalkState:
    __slots__ = ("seen_ids", "buf", "counter", "total_bytes", "stat_errors")

    def __init__(self) -> None:
        self.seen_ids: set[int] = set()
        self.buf = None
        self.counter = 0
        self.total_bytes = 0
        self.stat_errors = 0


def _sum_up(all_nodes: list[DirNode]) -> None:
    """Суммы снизу вверх: узлы добавлялись в all_nodes раньше своих детей,
    поэтому обратный порядок гарантирует, что дети посчитаны до родителя."""
    for node in reversed(all_nodes):
        node.size += node.own_size
        node.alloc += node.own_alloc
        node.files += node.own_files
        if node.parent is not None:
            node.parent.size += node.size
            node.parent.alloc += node.alloc
            node.parent.files += node.files
            node.parent.dirs += node.dirs + 1
