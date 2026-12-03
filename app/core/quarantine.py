"""Карантин: очищенный мусор не удаляется сразу, а переносится в папку карантина.

* Перенос — переименование в пределах одного тома (мгновенно, без копирования),
  через открытый дескриптор с проверкой настоящего пути (см. fileops).
  Файлы с другого тома удаляются как без карантина (копировать гигабайты кэша нет
  смысла) — интерфейс заранее предупреждает об этом и показывает их число.
* Каждая очистка — отдельная «сессия»: папка с файлами и manifest.json
  (исходный путь, размер, дата изменения). Перед каждым переносом запись
  дописывается в journal.jsonl — после сбоя посреди очистки сессия
  восстанавливается из журнала, файлы не теряются.
* Восстановление — только по исходному пути и только если там сейчас ничего нет:
  программа никогда не перезаписывает файлы при восстановлении (атомарно, без
  «проверить, потом сделать») и не восстанавливает в защищённые папки.
* Сессии старше N дней удаляются автоматически при запуске программы.

Место на диске освобождается только при удалении сессии (по сроку или вручную).
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app.core.fileops import E_EXISTS, E_OTHER_VOLUME, move_verified
from app.core.safety import R_NOT_FOUND, R_REDIRECTED, name_is_denied, validate_raw_path
from app.utils.logger import get_logger
from app.utils.winpaths import (
    is_reparse_or_link,
    is_within,
    long_path,
    normalize,
    real_normalized_strict,
)

log = get_logger("quarantine")

MANIFEST = "manifest.json"
JOURNAL = "journal.jsonl"
FILES_DIR = "files"

# Коды результата для отчётов
Q_OTHER_DRIVE = "other_drive"
Q_CONFLICT = "restore_conflict"
Q_MISSING = "quarantine_missing"
Q_BAD_ENTRY = "bad_entry"
Q_UNAVAILABLE = "quarantine_unavailable"


@dataclass
class QEntry:
    original: str
    stored: str  # имя файла внутри files/
    size: int
    mtime: float
    category: str = ""


@dataclass
class QSession:
    id: str
    created: float
    path: Path
    categories: list[str] = field(default_factory=list)
    entries: list[QEntry] = field(default_factory=list)

    @property
    def size(self) -> int:
        return sum(e.size for e in self.entries)

    @property
    def count(self) -> int:
        return len(self.entries)


@dataclass
class RestoreReport:
    restored: int = 0
    restored_bytes: int = 0
    failed: list[tuple[str, str]] = field(default_factory=list)

    @property
    def failed_count(self) -> int:
        return len(self.failed)


def default_root() -> Path:
    from app.utils.paths import quarantine_dir

    return quarantine_dir()


def _classify(exc: OSError) -> str:
    from app.core.cleaner import _classify_os_error

    return _classify_os_error(exc)


class SessionWriter:
    """Пишет одну сессию карантина во время очистки. Используется как remover в Cleaner."""

    def __init__(self, root: Path, categories: list[str] | None = None) -> None:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.session_id = f"{stamp}-{uuid.uuid4().hex[:6]}"
        self.root = Path(root)
        self.path = self.root / self.session_id
        self.files = self.path / FILES_DIR
        self.created = time.time()
        self.categories = list(categories or [])
        self.entries: list[QEntry] = []
        self.other_drive = 0
        self.other_drive_bytes = 0
        self._counter = 0
        self._lock = threading.Lock()
        self._ready = False
        self._failed = False
        self._root_dev: int | None = None
        self._dev_cache: dict[str, int | None] = {}
        self._journal = None

    # ------------------------------------------------------------ том
    def _root_device(self) -> int | None:
        if self._root_dev is None:
            try:
                self.root.mkdir(parents=True, exist_ok=True)
                self._root_dev = os.stat(self.root).st_dev
            except OSError:
                return None
        return self._root_dev

    def _device_of(self, path: str) -> int | None:
        """Том папки файла (кэш по папке: у файлов одной папки один том)."""
        d = os.path.normcase(os.path.dirname(path))
        if d not in self._dev_cache:
            try:
                self._dev_cache[d] = os.stat(long_path(os.path.dirname(path))).st_dev
            except (OSError, ValueError):
                self._dev_cache[d] = None
        return self._dev_cache[d]

    def available(self) -> bool:
        """Папку карантина удалось создать."""
        return self._root_device() is not None

    def same_volume(self, path: str) -> bool:
        """True — файл можно перенести в карантин переименованием.

        Сравниваются тома (serial number), а не буквы дисков: том, смонтированный
        в папку на C:, — другой том, хотя буква та же.
        """
        root = self._root_device()
        return root is not None and self._device_of(path) == root

    # ------------------------------------------------------------ запись
    def _ensure(self) -> bool:
        if self._ready:
            return True
        if self._failed:
            return False
        try:
            self.files.mkdir(parents=True, exist_ok=True)
            self._journal = open(self.path / JOURNAL, "a", encoding="utf-8")
            header = {"session": self.session_id, "created": self.created, "categories": self.categories}
            self._journal.write(json.dumps(header, ensure_ascii=False) + "\n")
            self._journal.flush()
            self._ready = True
        except OSError as exc:
            log.error("Карантин недоступен (%s): %s", self.path, exc)
            self._failed = True
        return self._ready

    def _journal_entry(self, entry: QEntry) -> bool:
        try:
            self._journal.write(json.dumps(asdict(entry), ensure_ascii=False) + "\n")
            self._journal.flush()
            return True
        except (OSError, ValueError) as exc:
            log.error("Не удалось записать журнал карантина: %s", exc)
            return False

    def _delete_other_volume(self, path: str, size: int) -> str | None:
        from app.core.cleaner import remove_file_permanently

        reason = remove_file_permanently(path)
        if reason is None:
            with self._lock:
                self.other_drive += 1
                self.other_drive_bytes += size
        return reason

    def move(self, path: str, category: str = "") -> str | None:
        """Переносит файл в карантин. None — успех, иначе код причины (как у remover)."""
        try:
            st = os.lstat(long_path(path))
        except FileNotFoundError:
            return R_NOT_FOUND
        except OSError as exc:
            return _classify(exc)
        except ValueError:
            return Q_BAD_ENTRY
        if not self.available():
            return Q_UNAVAILABLE  # карантин включён, но недоступен — ничего не удаляем
        if not self.same_volume(path):
            # С другого тома переименованием не перенести — удаляем как без карантина
            # (пользователь предупреждён в диалоге подтверждения).
            return self._delete_other_volume(path, int(st.st_size))
        with self._lock:
            if not self._ensure():
                return Q_UNAVAILABLE
            self._counter += 1
            entry = QEntry(path, f"{self._counter:07d}", int(st.st_size), float(st.st_mtime), category)
            # Сначала журнал, потом перенос: после сбоя ни один файл не останется без записи.
            if not self._journal_entry(entry):
                return Q_UNAVAILABLE
        reason = move_verified(path, str(self.files / entry.stored))
        if reason == E_OTHER_VOLUME:
            return self._delete_other_volume(path, entry.size)
        if reason is None:
            with self._lock:
                self.entries.append(entry)
        return reason

    def save(self) -> None:
        """Сохраняет manifest (вызывается после каждой категории и в конце)."""
        if not self.entries or not self._ready:
            return
        _write_manifest(self.path, self.session_id, self.created, self.categories, self.entries)

    def close(self) -> None:
        """Завершает сессию: финальный manifest и удаление журнала (он нужен только
        для восстановления после сбоя)."""
        if self._journal is not None:
            try:
                self._journal.close()
            except OSError:
                pass
            self._journal = None
        if not self._ready:
            return
        try:
            if self.entries:
                self.save()
            (self.path / JOURNAL).unlink(missing_ok=True)
            if not self.entries:
                # Ничего не перенесено — пустая папка сессии не нужна.
                for sub in (self.files, self.path):
                    try:
                        sub.rmdir()
                    except OSError:
                        pass
        except OSError as exc:
            log.error("Не удалось завершить сессию карантина %s: %s", self.session_id, exc)


def _write_manifest(path: Path, sid: str, created: float, categories: list[str], entries: list[QEntry]) -> None:
    """Атомарная запись manifest.json (tmp + replace) — сбой не оставит битый файл."""
    data = {
        "version": 1,
        "id": sid,
        "created": created,
        "categories": categories,
        "entries": [asdict(e) for e in entries],
    }
    tmp = path / (MANIFEST + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path / MANIFEST)


def _entry_from(e) -> QEntry | None:
    try:
        return QEntry(str(e["original"]), str(e["stored"]), int(e["size"]), float(e["mtime"]),
                      str(e.get("category", "")))
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


class QuarantineStore:
    def __init__(self, root: Path | None = None, restore_policy=None) -> None:
        self.root = Path(root) if root else default_root()
        # Куда восстанавливать нельзя (System32, документы пользователя, ...): manifest
        # лежит в папке, доступной пользователю без прав администратора, и его можно
        # подделать — запущенная от администратора программа не должна «восстановить»
        # файл в системную папку.
        self._restore_policy = restore_policy

    @property
    def restore_policy(self):
        if self._restore_policy is None:
            from app.core.safety import SafetyPolicy

            self._restore_policy = SafetyPolicy.for_junk(allow_program_files=True)
        return self._restore_policy

    def new_session(self, categories: list[str] | None = None) -> SessionWriter:
        return SessionWriter(self.root, categories)

    # ------------------------------------------------------------ reading
    def sessions(self) -> list[QSession]:
        out: list[QSession] = []
        try:
            dirs = [p for p in self.root.iterdir() if p.is_dir() and not p.is_symlink()]
        except OSError:
            return []
        for d in dirs:
            s = self._load(d)
            if s is not None:
                out.append(s)
        out.sort(key=lambda s: s.created, reverse=True)
        return out

    def _load(self, d: Path) -> QSession | None:
        """Читает сессию. Если очистка прервалась (есть journal.jsonl), сессия собирается
        из журнала: в неё попадают записи, чьи файлы действительно лежат в files/."""
        raw = None
        try:
            with open(d / MANIFEST, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError, UnicodeDecodeError):
            raw = None
        if not isinstance(raw, dict):
            raw = None
        journal = d / JOURNAL
        has_journal = journal.exists()
        if raw is None and not has_journal:
            return None
        created = 0.0
        cats: object = []
        entries: list[QEntry] = []
        if raw is not None:
            for e in raw.get("entries", []):
                entry = _entry_from(e)
                if entry is not None:
                    entries.append(entry)
            try:
                created = float(raw.get("created", 0))
            except (TypeError, ValueError):
                created = 0.0
            cats = raw.get("categories", [])
        if has_journal:
            header, recovered = self._read_journal(journal)
            if raw is None:
                try:
                    created = float(header.get("created", 0))
                except (TypeError, ValueError):
                    created = 0.0
                cats = header.get("categories", [])
            try:
                stored_files = set(os.listdir(long_path(str(d / FILES_DIR))))
            except OSError:
                stored_files = set()
            # Журнал пишется ДО переноса: запись без файла — перенос не состоялся.
            known = {e.stored for e in entries}
            for entry in recovered:
                if entry.stored in stored_files and entry.stored not in known:
                    entries.append(entry)
                    known.add(entry.stored)
            entries = [e for e in entries if e.stored in stored_files]
        if not created:
            try:
                created = d.stat().st_mtime
            except OSError:
                created = 0.0
        return QSession(
            id=d.name,
            created=created,
            path=d,
            categories=[str(c) for c in cats] if isinstance(cats, list) else [],
            entries=entries,
        )

    @staticmethod
    def _read_journal(path: Path) -> tuple[dict, list[QEntry]]:
        header: dict = {}
        out: list[QEntry] = []
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                for n, line in enumerate(fh):
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue  # обрезанная последняя строка после сбоя
                    if not isinstance(obj, dict):
                        continue
                    if n == 0 and "session" in obj:
                        header = obj
                        continue
                    entry = _entry_from(obj)
                    if entry is not None:
                        out.append(entry)
        except OSError:
            pass
        return header, out

    def total_size(self) -> int:
        return sum(s.size for s in self.sessions())

    # ------------------------------------------------------------ restore
    def _stored_path(self, session: QSession, entry: QEntry) -> Path | None:
        if "/" in entry.stored or "\\" in entry.stored or entry.stored in ("", ".", ".."):
            return None
        p = session.path / FILES_DIR / entry.stored
        if not is_within(normalize(str(p)), normalize(str(session.path)), strict=True):
            return None
        return p

    def restore(self, session: QSession, progress_cb=None, cancel_event: threading.Event | None = None) -> RestoreReport:
        report = RestoreReport()
        remaining: list[QEntry] = []
        for n, entry in enumerate(session.entries, start=1):
            if cancel_event is not None and cancel_event.is_set():
                remaining.extend(session.entries[n - 1 :])
                break
            reason = self._restore_one(session, entry)
            if reason is None:
                report.restored += 1
                report.restored_bytes += entry.size
            else:
                report.failed.append((entry.original, reason))
                if reason != Q_MISSING:
                    remaining.append(entry)
            if progress_cb:
                progress_cb({"processed": n, "total": session.count, "restored": report.restored})
        # Сессию оставляем только с тем, что не удалось вернуть.
        session.entries = remaining
        if remaining:
            self._rewrite(session)
        else:
            self._delete_dir(session.path)
        log.info("Восстановлено из карантина %s: %d файлов, ошибок %d", session.id, report.restored,
                 report.failed_count)
        return report

    def _restore_one(self, session: QSession, entry: QEntry) -> str | None:
        if validate_raw_path(entry.original):
            return Q_BAD_ENTRY
        target = normalize(entry.original)
        if name_is_denied(target) or self.restore_policy.location_forbidden(target):
            return Q_BAD_ENTRY
        src = self._stored_path(session, entry)
        if src is None:
            return Q_BAD_ENTRY
        if not src.exists():
            return Q_MISSING
        # Файл в карантине открываем по его настоящему пути (папка AppData может быть
        # перенесена через junction — это не подмена).
        real_src = real_normalized_strict(str(src))
        if real_src is None:
            return Q_MISSING
        parent = os.path.dirname(entry.original)
        try:
            os.makedirs(long_path(parent), exist_ok=True)
        except OSError as exc:
            return _classify(exc)
        # Папка назначения не должна уводить через junction/symlink в другое место.
        real_parent = real_normalized_strict(parent)
        if real_parent != normalize(parent):
            return R_REDIRECTED
        if self.restore_policy.location_forbidden(real_parent):
            return Q_BAD_ENTRY
        reason = move_verified(real_src, entry.original)  # никогда не перезаписывает
        if reason == E_EXISTS:
            return Q_CONFLICT
        return reason

    def _rewrite(self, session: QSession) -> None:
        try:
            _write_manifest(session.path, session.id, session.created, session.categories, session.entries)
            # После восстановления актуален только manifest.
            (session.path / JOURNAL).unlink(missing_ok=True)
        except OSError as exc:
            log.error("Не удалось обновить manifest %s: %s", session.id, exc)

    # ------------------------------------------------------------ delete
    def _delete_dir(self, d: Path) -> bool:
        """Удаляет папку сессии. Только внутри корня карантина и без перехода по ссылкам."""
        try:
            nd, nr = normalize(str(d)), normalize(str(self.root))
            if not is_within(nd, nr, strict=True):
                log.error("Отказ удалять папку вне карантина: %s", d)
                return False
            st = os.lstat(long_path(str(d)))
            if is_reparse_or_link(st) or not stat.S_ISDIR(st.st_mode):
                return False

            def onerror(func, path, _exc):
                try:
                    os.chmod(path, stat.S_IWRITE)
                    func(path)
                except OSError:
                    pass

            shutil.rmtree(long_path(str(d)), onerror=onerror)
            return not d.exists()
        except OSError as exc:
            log.error("Не удалось удалить сессию карантина %s: %s", d, exc)
            return False

    def delete(self, session: QSession) -> int:
        """Окончательно удаляет сессию. Возвращает освобождённые байты."""
        size = session.size
        return size if self._delete_dir(session.path) else 0

    def purge_expired(self, days: int, now: float | None = None) -> int:
        now = now or time.time()
        freed = 0
        for s in self.sessions():
            if s.created and now - s.created > days * 86400:
                freed += self.delete(s)
        # Папки, которые нельзя прочитать как сессию (нет ни manifest, ни журнала), —
        # восстановить из них ничего нельзя; удаляем по тому же сроку хранения.
        try:
            for d in self.root.iterdir():
                if not d.is_dir() or d.is_symlink():
                    continue
                if (d / MANIFEST).exists() or (d / JOURNAL).exists():
                    continue
                try:
                    if now - d.stat().st_mtime > max(days, 1) * 86400:
                        self._delete_dir(d)
                except OSError:
                    continue
        except OSError:
            pass
        if freed:
            log.info("Карантин: удалены просроченные сессии, освобождено %d байт", freed)
        return freed

    def expires_at(self, session: QSession, days: int) -> float:
        return session.created + days * 86400


_store: QuarantineStore | None = None


def get_quarantine() -> QuarantineStore:
    global _store
    if _store is None:
        _store = QuarantineStore()
    return _store


def set_quarantine(store: QuarantineStore) -> None:
    global _store
    _store = store
