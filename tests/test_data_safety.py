"""Регрессионные тесты безопасности данных (фаза 1).

Junction в Windows создаётся без прав администратора, поэтому, в отличие от
symlink-тестов, эти тесты реально выполняются на обычной машине и в CI.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
import unittest
from unittest import mock

from app.core import fileops, recycle_bin, safety
from app.core import quarantine as q
from app.core.categories import AGE_TEMP, CategoryDef, RuleSpec
from app.core.cleaner import MODE_PERMANENT, MODE_RECYCLE, Cleaner, remove_file_permanently
from app.core.safety import ResolvedRule, SafetyPolicy
from app.core.scanner import JunkScanner
from app.models.file_item import DuplicateGroup, FileItem
from app.utils import settings_store
from app.utils.winpaths import long_path, normalize
from tests.helpers import TempDirTestCase
from tests.test_scanner import FakeRecycle

IS_WINDOWS = sys.platform == "win32"
LONG = "d" * 40


def make_junction(target, link) -> None:
    import _winapi

    _winapi.CreateJunction(str(target), str(link))


def write_long(path: str, data: bytes = b"x") -> None:
    os.makedirs(long_path(os.path.dirname(path)), exist_ok=True)
    with open(long_path(path), "wb") as fh:
        fh.write(data)


def item_for(path: str) -> FileItem:
    st = os.stat(long_path(path))
    return FileItem(path=path, size=st.st_size, mtime=st.st_mtime, category_id="c")


@unittest.skipUnless(IS_WINDOWS, "junction есть только в Windows")
class TestJunctionSwap(TempDirTestCase):
    """Папку-родителя подменили на junction ПОСЛЕ сканирования."""

    def setUp(self):
        super().setUp()
        self.allowed = self.make_dir("allowed")
        self.victim = self.make_dir("victim")
        self.rule = ResolvedRule("c", normalize(str(self.allowed)), ("*",), True)
        self.policy = SafetyPolicy([], [str(self.tmp)])

    def _swap(self, depth: int) -> tuple[str, str]:
        """Файл на глубине depth в allowed; затем первая папка → junction на victim."""
        parts = [LONG] * depth
        path = os.path.join(str(self.allowed), *parts, "junk.tmp")
        write_long(path, b"junk")
        item = item_for(path)
        victim_file = os.path.join(str(self.victim), *parts[1:], "junk.tmp")
        write_long(victim_file, b"junk")  # тот же размер — подмену по размеру не заметить
        os.utime(long_path(victim_file), (item.mtime, item.mtime))
        shutil.rmtree(long_path(os.path.join(str(self.allowed), LONG)))
        make_junction(self.victim, os.path.join(str(self.allowed), LONG))
        return path, victim_file

    def test_long_path_redirect_detected(self):
        path, victim_file = self._swap(depth=7)
        self.assertGreater(len(path), 260)
        reason = self.policy.check_before_delete(item_for(path), [self.rule])
        self.assertEqual(reason, safety.R_REDIRECTED)
        self.assertTrue(os.path.exists(long_path(victim_file)))

    def test_short_path_redirect_detected(self):
        path, _ = self._swap(depth=2)
        self.assertEqual(self.policy.check_before_delete(item_for(path), [self.rule]), safety.R_REDIRECTED)

    def test_remover_refuses_redirected_file(self):
        """Даже если проверка прошла раньше (гонка), само удаление не уйдёт за junction."""
        for depth in (2, 7):
            with self.subTest(depth=depth):
                path, victim_file = self._swap(depth)
                self.assertEqual(remove_file_permanently(path), fileops.R_REDIRECTED)
                self.assertTrue(os.path.exists(long_path(victim_file)))
                os.rmdir(os.path.join(str(self.allowed), LONG))  # снять junction
                shutil.rmtree(long_path(str(self.victim)))
                os.makedirs(str(self.victim))

    def test_quarantine_move_refuses_redirected_file(self):
        path, victim_file = self._swap(depth=2)
        writer = q.QuarantineStore(self.tmp / "Q").new_session(["c"])
        self.assertEqual(writer.move(path, "c"), fileops.R_REDIRECTED)
        self.assertTrue(os.path.exists(victim_file))


class TestFileOps(TempDirTestCase):
    def test_remove_long_readonly_file(self):
        path = os.path.join(str(self.tmp), *([LONG] * 7), "ro.tmp")
        write_long(path)
        os.chmod(long_path(path), 0o444)
        self.assertIsNone(fileops.remove_verified(path))
        self.assertFalse(os.path.exists(long_path(path)))

    def test_directory_refused(self):
        d = self.make_dir("folder")
        self.assertEqual(fileops.remove_verified(str(d)), fileops.R_DIRECTORY)
        self.assertTrue(d.exists())

    def test_missing(self):
        self.assertEqual(fileops.remove_verified(str(self.tmp / "nope")), fileops.R_NOT_FOUND)

    def test_move_never_overwrites(self):
        a = self.make_file("a.txt", content=b"a")
        b = self.make_file("b.txt", content=b"b")
        self.assertEqual(fileops.move_verified(str(a), str(b)), fileops.E_EXISTS)
        self.assertEqual(b.read_bytes(), b"b")
        self.assertTrue(a.exists())

    def test_move(self):
        a = self.make_file("a.txt", content=b"a")
        dest = self.tmp / "c.txt"
        self.assertIsNone(fileops.move_verified(str(a), str(dest)))
        self.assertEqual(dest.read_bytes(), b"a")


class TestRecycleBinNeverDeletesPermanently(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.policy = SafetyPolicy([], [], broad_roots_allowed=True)

    def test_file_that_does_not_fit_is_not_trashed(self):
        a = self.make_file("big.bin", 100)
        it = item_for(str(a))
        trashed = []
        cleaner = Cleaner(
            self.policy,
            trasher=lambda p: trashed.append(p) or None,
            trash_check=lambda p, s, c: recycle_bin.TRASH_TOO_LARGE,
        )
        report = cleaner.delete_user_files([it], found=[it], roots=[str(self.tmp)], mode=MODE_RECYCLE)
        self.assertEqual(trashed, [])
        self.assertTrue(a.exists())
        self.assertEqual(report.failed, [(str(a), recycle_bin.TRASH_TOO_LARGE)])

    def test_permanent_mode_skips_trash_check(self):
        a = self.make_file("big.bin", 100)
        it = item_for(str(a))
        check = mock.Mock(return_value=recycle_bin.TRASH_TOO_LARGE)
        Cleaner(self.policy, trash_check=check).delete_user_files(
            [it], found=[it], roots=[str(self.tmp)], mode=MODE_PERMANENT
        )
        check.assert_not_called()
        self.assertFalse(a.exists())

    @unittest.skipUnless(IS_WINDOWS, "Windows")
    def test_network_path_has_no_recycle_bin(self):
        self.assertEqual(recycle_bin.trash_refusal(r"\\server\share\file.bin", 1), recycle_bin.TRASH_NOT_SUPPORTED)

    @unittest.skipUnless(IS_WINDOWS, "Windows")
    def test_size_over_capacity(self):
        info = recycle_bin.VolumeTrashInfo(True, 1000)
        with mock.patch.object(recycle_bin, "volume_trash_info", return_value=info):
            self.assertIsNone(recycle_bin.trash_refusal(r"C:\x\a.bin", 999))
            self.assertEqual(recycle_bin.trash_refusal(r"C:\x\b.bin", 1001), recycle_bin.TRASH_TOO_LARGE)


class QuarantineBase(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.local = self.make_dir("Local")
        # Восстанавливать нельзя только в папку Protected.
        self.store = q.QuarantineStore(self.tmp / "Q", restore_policy=SafetyPolicy([str(self.tmp / "Protected")]))
        self.policy = SafetyPolicy([str(self.tmp / "Q")], [str(self.tmp), str(self.local)])
        self.cat = CategoryDef(id="app", group="apps", rules=(RuleSpec("{LOCALAPPDATA}\\App\\Cache"),))

    def scan(self):
        return JunkScanner(self.policy, tokens={"LOCALAPPDATA": str(self.local)}, categories=[self.cat],
                           recycle_api=FakeRecycle()).scan(None)


class TestQuarantineCrashSafety(QuarantineBase):
    def test_session_recovered_from_journal_after_crash(self):
        a = self.make_file("Local/App/Cache/a.bin", content=b"hello")
        b = self.make_file("Local/App/Cache/b.bin", content=b"world")
        writer = self.store.new_session(["app"])
        for p in (a, b):
            self.assertIsNone(writer.move(str(p), "app"))
        # «Сбой»: ни save(), ни close() не вызваны — manifest не записан.
        writer._journal.close()
        self.assertFalse((writer.path / q.MANIFEST).exists())
        sessions = self.store.sessions()
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0].count, 2)
        rep = self.store.restore(sessions[0])
        self.assertEqual(rep.restored, 2)
        self.assertEqual(a.read_bytes(), b"hello")

    def test_stale_manifest_plus_journal(self):
        """Сбой после сохранения manifest первой категории: файлы второй — из журнала."""
        a = self.make_file("Local/App/Cache/a.bin", 5)
        b = self.make_file("Local/App/Cache/b.bin", 7)
        writer = self.store.new_session(["app"])
        writer.move(str(a), "app")
        writer.save()
        writer.move(str(b), "app")
        writer._journal.close()
        session = self.store.sessions()[0]
        self.assertEqual(sorted(e.size for e in session.entries), [5, 7])

    def test_corrupt_manifest_with_journal(self):
        a = self.make_file("Local/App/Cache/a.bin", 5)
        writer = self.store.new_session(["app"])
        writer.move(str(a), "app")
        writer._journal.close()
        (writer.path / q.MANIFEST).write_text("{broken", encoding="utf-8")
        self.assertEqual(self.store.sessions()[0].count, 1)

    def test_failed_move_not_listed(self):
        a = self.make_file("Local/App/Cache/a.bin", 5)
        writer = self.store.new_session(["app"])
        with mock.patch.object(q, "move_verified", return_value="locked"):
            self.assertEqual(writer.move(str(a), "app"), "locked")
        writer._journal.close()
        self.assertEqual(self.store.sessions()[0].count, 0)
        self.assertTrue(a.exists())

    def test_clean_finalizes_session(self):
        self.make_file("Local/App/Cache/a.bin", 5)
        writer = self.store.new_session(["app"])
        Cleaner(self.policy, recycle_api=FakeRecycle()).clean_junk(self.scan(), ["app"], quarantine=writer)
        self.assertTrue((writer.path / q.MANIFEST).exists())
        self.assertFalse((writer.path / q.JOURNAL).exists())

    def test_orphan_folder_purged_after_retention(self):
        orphan = self.make_dir("Q/20200101-000000-abcdef/files")
        (orphan / "0000001").write_bytes(b"x" * 10)
        old = time.time() - 30 * 86400
        os.utime(orphan.parent, (old, old))
        self.store.purge_expired(7)
        self.assertFalse(orphan.parent.exists())

    def test_unavailable_quarantine_deletes_nothing(self):
        a = self.make_file("Local/App/Cache/a.bin", 5)
        (self.tmp / "Qfile").write_text("not a dir", encoding="utf-8")
        writer = q.QuarantineStore(self.tmp / "Qfile" / "sub").new_session(["app"])
        report = Cleaner(self.policy, recycle_api=FakeRecycle()).clean_junk(self.scan(), ["app"], quarantine=writer)
        self.assertTrue(a.exists())
        self.assertEqual(report.failed, [(str(a), q.Q_UNAVAILABLE)])

    def test_other_volume_reported(self):
        self.make_file("Local/App/Cache/a.bin", 10)
        writer = self.store.new_session(["app"])
        with mock.patch.object(writer, "same_volume", return_value=False):
            report = Cleaner(self.policy, recycle_api=FakeRecycle()).clean_junk(
                self.scan(), ["app"], quarantine=writer
            )
        self.assertEqual((report.other_drive_files, report.other_drive_bytes), (1, 10))


class TestQuarantineRestoreSafety(QuarantineBase):
    def _quarantined_session(self):
        a = self.make_file("Local/App/Cache/a.bin", content=b"data")
        writer = self.store.new_session(["app"])
        writer.move(str(a), "app")
        writer.close()
        return a, self.store.sessions()[0]

    def test_tampered_original_into_protected_folder(self):
        _, session = self._quarantined_session()
        target = self.tmp / "Protected" / "evil.dll"
        session.entries[0].original = str(target)
        rep = self.store.restore(session)
        self.assertEqual([r for _, r in rep.failed], [q.Q_BAD_ENTRY])
        self.assertFalse(target.exists())

    @unittest.skipUnless(IS_WINDOWS, "junction")
    def test_restore_through_junction_refused(self):
        a, session = self._quarantined_session()
        elsewhere = self.make_dir("Elsewhere")
        shutil.rmtree(a.parent)
        make_junction(elsewhere, a.parent)
        rep = self.store.restore(session)
        self.assertEqual([r for _, r in rep.failed], [safety.R_REDIRECTED])
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_restore_conflict_keeps_both(self):
        a, session = self._quarantined_session()
        a.write_bytes(b"new")
        rep = self.store.restore(session)
        self.assertEqual([r for _, r in rep.failed], [q.Q_CONFLICT])
        self.assertEqual(a.read_bytes(), b"new")
        self.assertEqual(self.store.sessions()[0].count, 1)  # осталась в карантине


class TestDuplicateKeeperChanged(TempDirTestCase):
    def test_keeper_modified_with_same_size(self):
        content = os.urandom(500)
        keep = self.make_file("Files/keep.bin", content=content)
        copy = self.make_file("Files/copy.bin", content=content)
        group = DuplicateGroup(size=500, digest="x", items=[item_for(str(keep)), item_for(str(copy))])
        keep.write_bytes(os.urandom(500))  # та же длина, другое содержимое
        report = Cleaner(SafetyPolicy([], [], broad_roots_allowed=True)).delete_user_files(
            [group.items[1]], found=group.items, roots=[str(self.tmp)], mode=MODE_PERMANENT,
            duplicate_groups=[group],
        )
        self.assertTrue(copy.exists())
        self.assertEqual({r for _, r in report.failed}, {safety.R_LAST_COPY})


class TestFreshTempByCreationTime(TempDirTestCase):
    @unittest.skipUnless(IS_WINDOWS, "дата создания есть только в Windows")
    def test_old_mtime_but_just_created_is_fresh(self):
        local = self.make_dir("Local")
        f = self.make_file("Local/Temp/setup/data.cab", 10)
        old = time.time() - 30 * 86400
        os.utime(f, (old, old))  # как после распаковки архива: mtime старый, файл новый
        cat = CategoryDef(id="t", group="sys", rules=(RuleSpec("{TEMP}", age=AGE_TEMP),))
        policy = SafetyPolicy([], [str(self.tmp), str(local)])
        cres = JunkScanner(policy, tokens={"TEMP": str(local / "Temp")}, categories=[cat],
                           recycle_api=FakeRecycle(), temp_min_age_hours=24).scan(None).get("t")
        self.assertEqual(cres.items, [])
        self.assertEqual(cres.skipped_recent, 1)


class TestSettingsCorruption(TempDirTestCase):
    def test_corrupt_file_backed_up_and_flagged(self):
        path = self.tmp / "settings.json"
        path.write_text('{"exclusions": ["D:\\\\Keep"', encoding="utf-8")
        s = settings_store.load_settings(path)
        self.assertEqual(s.exclusions, [])
        backup = settings_store.LOAD_ERROR_BACKUP
        self.assertIsNotNone(backup)
        self.assertTrue(backup.exists())
        self.assertEqual(backup.read_text(encoding="utf-8"), path.read_text(encoding="utf-8"))

    def test_exclusions_of_wrong_type_is_corruption(self):
        path = self.tmp / "settings.json"
        path.write_text(json.dumps({"exclusions": "D:\\Keep"}), encoding="utf-8")
        settings_store.load_settings(path)
        self.assertIsNotNone(settings_store.LOAD_ERROR_BACKUP)

    def test_good_file_clears_flag(self):
        path = self.tmp / "settings.json"
        path.write_text(json.dumps({"exclusions": ["D:\\Keep"]}), encoding="utf-8")
        s = settings_store.load_settings(path)
        self.assertEqual(s.exclusions, ["D:\\Keep"])
        self.assertIsNone(settings_store.LOAD_ERROR_BACKUP)


class TestOwnFilesProtected(TempDirTestCase):
    def test_meipass_is_forbidden_for_junk(self):
        from app.utils import paths

        fake = self.make_dir("Temp/_MEI12345")
        with mock.patch.object(sys, "_MEIPASS", str(fake), create=True):
            self.assertIn(str(fake), paths.own_private_dirs())
            policy = SafetyPolicy.for_junk()
        self.assertTrue(policy.location_forbidden(normalize(str(fake / "PySide6" / "Qt6Core.dll"))))


class TestPortableMarker(TempDirTestCase):
    def test_frozen_uses_localappdata_without_marker(self):
        from app.utils import paths

        exe_dir = self.make_dir("Program")
        (exe_dir / "settings.json").write_text("{}", encoding="utf-8")  # данные старой версии
        local = self.make_dir("LocalAppData")
        with mock.patch.object(paths, "_DATA_DIR", None), \
                mock.patch.object(paths, "is_frozen", return_value=True), \
                mock.patch.object(paths, "project_root", return_value=exe_dir), \
                mock.patch.dict(os.environ, {"LOCALAPPDATA": str(local)}):
            d = paths.data_dir()
            self.assertEqual(d, local / paths.__app_id__)
            self.assertTrue((d / "settings.json").exists())  # перенесено
            paths._DATA_DIR = None
            (exe_dir / "portable.txt").write_text("", encoding="utf-8")
            self.assertEqual(paths.data_dir(), exe_dir)


class TestWinapp2ExcludeFailClosed(unittest.TestCase):
    def test_entry_with_unparseable_exclude_is_skipped(self):
        from app.core import winapp2

        text = (
            "[App *]\n"
            "FileKey1=%LocalAppData%\\App|*.*|RECURSE\n"
            "ExcludeKey1=FILE|%LocalAppData%\\App\\|profiles\\keep.db\n"
        )
        res = winapp2.parse_text(text)
        self.assertEqual(res.categories, [])
        self.assertEqual(res.unsupported_keys, 1)

    def test_registry_exclude_does_not_block(self):
        from app.core import winapp2

        text = (
            "[App *]\n"
            "FileKey1=%LocalAppData%\\App|*.tmp\n"
            "ExcludeKey1=REG|HKCU\\Software\\App\n"
        )
        self.assertEqual(len(winapp2.parse_text(text).categories), 1)


if __name__ == "__main__":
    unittest.main()


class TestLegacyDataMigration(TempDirTestCase):
    def test_old_folder_renamed_with_quarantine(self):
        from app.utils import paths

        local = self.make_dir("LocalAppData")
        self.make_file("LocalAppData/DiskCleaner/settings.json", content=b"{}")
        self.make_file("LocalAppData/DiskCleaner/Quarantine/s1/files/0000001", content=b"x")
        with mock.patch.object(paths, "_MIGRATED", False), mock.patch.dict(os.environ, {"LOCALAPPDATA": str(local)}):
            paths.migrate_legacy_local_data()
        new = local / "SmartDiskCleaner"
        self.assertTrue((new / "settings.json").exists())
        self.assertTrue((new / "Quarantine" / "s1" / "files" / "0000001").exists())
        self.assertFalse((local / "DiskCleaner").exists())

    def test_existing_new_folder_left_alone(self):
        from app.utils import paths

        local = self.make_dir("LocalAppData")
        self.make_file("LocalAppData/DiskCleaner/settings.json", content=b"old")
        self.make_file("LocalAppData/SmartDiskCleaner/settings.json", content=b"new")
        with mock.patch.object(paths, "_MIGRATED", False), mock.patch.dict(os.environ, {"LOCALAPPDATA": str(local)}):
            paths.migrate_legacy_local_data()
        self.assertEqual((local / "SmartDiskCleaner" / "settings.json").read_bytes(), b"new")
        self.assertTrue((local / "DiskCleaner").exists())
