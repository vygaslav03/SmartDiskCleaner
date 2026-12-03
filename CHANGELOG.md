# Changelog

## [1.2.0] — release date is set when the v1.2.0 tag is pushed

### Changed — name, distribution and release
- **One name: Smart Disk Cleaner.** The program file is `SmartDiskCleaner.exe`; data lives in `%LOCALAPPDATA%\SmartDiskCleaner`. The old `%LOCALAPPDATA%\DiskCleaner` folder (settings, history, logs, quarantine) is moved there automatically on first start.
- **Installer and portable zip instead of a single exe.** Releases contain an Inno Setup installer (per-user without admin rights or for all users, Start-menu shortcut, uninstaller that asks whether to delete data and quarantine), a portable zip (`portable.txt` marker) and `SHA256SUMS.txt`. The program is built as a folder: faster start (nothing is unpacked to `%TEMP%`) and fewer antivirus false positives. The exe carries version information.
- **Version in one place** (`app/__init__.py`); CI refuses to publish a release whose tag does not match it. Release builds use pinned dependency versions (`requirements-build.txt`).
- **CI:** ruff, tests on Python 3.11 and 3.12 with coverage, fonts for offscreen screenshots, self-test of the built program, write permission only for the release job. Removed `update_github.bat` / `publish_to_github.bat` (they force-moved the published v1.0.0 tag).
- Python 3.11+ is supported (was declared 3.12+).

### Changed — interface
- **Language follows Windows on first start** (Russian, Ukrainian, otherwise English); missing translations fall back to English, not Russian; 16 untranslated strings added; a test keeps the three languages in sync. Error texts from memory actions are translated.
- Changing the language offers to restart right away; the "system" theme follows Windows light/dark changes live.
- "Refresh" on the dashboard re-reads the drive list (a USB drive plugged in later appears); the minimum window size fits small screens (1366×768 at 125 %).
- Duplicates warn about folders that are protected and won't be searched (before: silently "0 duplicates").
- Elevating with another administrator's password now warns that temp files and browser caches of *that* account will be cleaned.
- Error dialogs show the full path of the log; a burst of errors no longer opens a stream of dialogs; a start-up failure of the packaged program is shown instead of a silent exit; errors in background threads are logged.
- The GUI self-test no longer fails when the program is installed under `%LOCALAPPDATA%\Programs`.

### Fixed — data safety
- **Junction redirect on long paths.** For paths longer than 260 characters the "path goes through a link/junction" check silently passed, so a parent folder swapped for a junction after the scan could make the cleaner delete a file outside the cleaned folder. Path resolution now fails closed, and every delete or quarantine move is done on one open file handle whose real path is checked first (`app/core/fileops.py`), so swapping folders after the check has no effect.
- **"Recycle Bin" mode could delete permanently.** Windows silently deletes files that do not fit into the Recycle Bin (over its maximum size, network/removable drives, Recycle Bin disabled). Such files are now not deleted at all and are reported with a clear reason.
- **Quarantine and other drives.** Files on another volume cannot be quarantined; the confirmation dialog now says how many will be deleted permanently, and the result shows it. Volumes mounted into a folder are detected correctly.
- **Quarantine survives a crash.** Each move is journaled before it happens; an interrupted clean-up is recovered from the journal instead of leaving unrestorable files. The manifest is written atomically. Leftover unreadable session folders are removed after the retention period.
- **Quarantine unavailable no longer aborts the clean-up** — files are left untouched with a reason.
- **Restore never overwrites** (atomic rename instead of check-then-replace), refuses to restore through a junction and into protected folders (a tampered manifest can't plant files into system folders when the app runs elevated).
- **Corrupt `settings.json`** is backed up and the user is warned that exclusions are not active, instead of silently dropping them.
- **Data folder** no longer depends on whether the exe folder is writable (normal and "run as administrator" launches used different settings). The exe now uses `%LOCALAPPDATA%\DiskCleaner`; portable mode is enabled by a `portable.txt` file next to the exe. Existing settings next to the exe are copied over once.
- **The app no longer cleans its own files**: the unpacked onefile build in `%TEMP%\_MEI…`, its data folder and the quarantine are always excluded.
- **Duplicates:** the copy that is kept is re-checked (size, date and content samples) before the other copy is deleted.
- **Fresh temp files** are judged by the later of modification and creation date (installers extract files with old dates).
- **Winapp2:** an entry whose ExcludeKey can't be understood is skipped instead of being applied without the exclusion.

### Fixed — stability
- **No crash on exit.** Closing the window while a task could not stop in time (DISM, a hung network folder, an app being closed from the Memory page) destroyed a running thread — a fatal error in Qt 6 (0xC0000409). Tasks are now asked to stop all at once, the window waits up to 10 s, and a thread that is still busy is never destroyed. Finished task objects are released instead of piling up.
- **DISM / Disk Cleanup:** the timeout now works even when the tool prints nothing, and cancelling stops waiting without killing the tool (DISM must not be interrupted; it finishes on its own).
- **Single instance:** a second launch brings the open window to the front instead of starting a second copy that shares settings, history and quarantine. "Run as administrator" waits for the old instance to close.
- **Memory recommendations:** heavy programs are counted per application (all processes of one exe), and "Close" is offered only for a program that has a window — before, recommendations for windowless processes (browser helpers, tray apps) could never succeed. Those are now advice only. Standby purge is suggested only under real memory pressure.
- **Memory actions:** closing/terminating an app can be cancelled; standby purge shows real before/after numbers (fresh measurement instead of the monitor's cached sample).
- Startup entries of Squirrel apps (Discord, Slack, Teams classic) are matched to the real exe; undo of an HKLM change is disabled without admin rights and shows a translated reason; undo only writes to StartupApproved keys.
- `--memory-report` prints even on a non-UTF-8 console; the analyzer progress bar no longer freezes after the fast MFT mode falls back to the folder walk; expired quarantine is purged in the background after the window opens.

### Fixed — disk analyzer accuracy
- **OneDrive, compressed and deduplicated files are counted.** Both modes skipped every file with a reparse point, not only links: OneDrive files and folders (even fully downloaded ones), WOF/CompactOS-compressed system files and Data Deduplication files were missing from the totals — in MFT mode together with whole OneDrive folders. Now only name-surrogate reparse points (symlinks, junctions, mount points) are skipped.
- **Hard links are counted once in the folder walk too** (as in MFT mode): `C:\Windows` went from 38 GB to 28 GB here, the whole system drive from 166 GB to 152 GB. File ids come from reading the directory itself (`FileIdBothDirectoryInfo`), so the walk is as fast as before.
- **Size on disk** (compression, sparse files, cluster size) is shown next to the logical size, and for a whole drive the summary says how much of the used space was counted and what the rest is.
- **MFT mode fails loudly instead of showing an incomplete tree**: a non-resident attribute list, gaps between $MFT fragments, a short read or too many torn records now fall back to the folder walk. Building the tree can be cancelled.
- MFT tables use about 2.5× less memory (≈80 MB instead of ≈200 MB per million records).
- **Duplicates:** a copy that has other hard links is marked and not counted as freeable space; cancelling during full hashing keeps the groups already confirmed.

### Tests
- Junction-based tests run without admin rights, so link/redirect protection is actually tested on Windows and in CI (+33 tests).

## [1.1.0] — 2026-10-14

### Added
- **Memory** page: real-time RAM monitoring without admin rights (WinAPI + PDH + psutil), physical memory composition (in use / modified / standby / free), commit charge vs limit, disk page reads, per-process private bytes and working set, usage history chart with spike markers.
- Memory analysis that separates real problems (commit near limit, sustained paging under low available memory, steady private-bytes growth) from normal cache use, and says when no action is needed.
- Three modes: Monitoring, Recommendations (read-only), Manual optimization (selected actions after confirmation).
- Manual actions: graceful close, forced terminate (double confirmation), per-process working-set trim, Task-Manager-compatible startup disable with undo, low-priority standby purge (admin, gated). PID-reuse protection; system and other users' processes are refused.
- Action journal with before/after measurements; page-file configuration check (advice only).
- `--memory-report` diagnostic command.

## [1.0.0] — 2026-10-04

First public release.

### Added
- Junk cleaner with 20+ categories (Windows, temp, browser and app caches, logs, Recycle Bin) and Smart Clean.
- Whitelist-based safety model: path-traversal and link-escape protection, protected user/system folders, change-after-scan detection.
- Quarantine: cleaned junk is kept for 7 days (configurable) and can be restored; restoring never overwrites files.
- Per-file exclusion in the *Details* dialog.
- Disk analyzer: interactive squarified treemap with drill-down, synced with a folder tree by size (read-only); fast mode reads the NTFS MFT directly when run as administrator, with automatic fallback to the folder walk.
- Large files finder and duplicate finder (size → partial hash → BLAKE2b), deletion to Recycle Bin by default.
- `Windows.old` cleanup via Disk Cleanup and component store cleanup via DISM (admin only).
- Running-application check before cleaning (no process is ever killed).
- Optional Winapp2.ini import with the same safety checks; registry rules ignored.
- Clean-up history (no file paths stored).
- Dark / light / system themes; Russian, Ukrainian and English UI.
- 159 unit tests, read-only GUI self-test, GitHub Actions CI with automatic `.exe` build and releases.

### Fixed during testing
- Group checkbox no longer selects heavy Windows operations (DISM / Windows.old).
- Imported rules can no longer bypass the fresh-temp-file protection.
