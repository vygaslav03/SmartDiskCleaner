<div align="center">

<img src="assets/icon.png" width="96" alt="Smart Disk Cleaner icon">

# Smart Disk Cleaner

**A safe, fully offline disk cleaner for Windows 10/11 — built with Python and PySide6.**

It never deletes anything without your explicit confirmation, and every file passes a whitelist-based safety check before removal.

[![CI](https://github.com/vygaslav03/SmartDiskCleaner/actions/workflows/ci.yml/badge.svg)](https://github.com/vygaslav03/SmartDiskCleaner/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/vygaslav03/SmartDiskCleaner?label=download)](https://github.com/vygaslav03/SmartDiskCleaner/releases/latest)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12-3776AB?logo=python&logoColor=white)
![PySide6](https://img.shields.io/badge/GUI-PySide6%20(Qt%206)-41CD52?logo=qt&logoColor=white)
![Platform](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D6?logo=windows&logoColor=white)
![Tests](https://img.shields.io/badge/tests-277%20unit%20%2B%20GUI%20self--test-brightgreen)
![License](https://img.shields.io/badge/license-MIT-blue)

[**Download**](https://github.com/vygaslav03/SmartDiskCleaner/releases/latest) ·
[Features](#features) ·
[Safety model](#safety-model) ·
[Build from source](#build-from-source) ·
[Русская версия](README.ru.md)

<img src="docs/screenshots/cleaner.png" width="860" alt="Cleaner page with categories">

</div>

---

## Features

| | |
|---|---|
| **Junk cleaner** | Windows & user temp files, Windows/shader caches, thumbnail cache, crash dumps, Windows Update cache, Delivery Optimization, error reports, old logs, Recycle Bin |
| **Browser & app caches** | Chrome, Edge, Brave, Opera/Opera GX, Firefox, Discord, Telegram, Steam, VS Code, Spotify, pip/npm/NuGet/Yarn — **cache folders only**: cookies, passwords, history and sessions are never touched |
| **Smart Clean** | Pre-selects only safe categories and always shows the full list before anything is deleted |
| **Quarantine & undo** | Cleaned junk is first moved to a quarantine folder (same drive, instant) and kept for 7 days — restore it with one click; restoring never overwrites existing files |
| **Per-file control** | Open *Details* and uncheck individual files you want to keep |
| **Disk analyzer** | Interactive treemap (click to select, double-click to drill down) synced with a folder tree sorted by size, share bars and the biggest files in each folder. For a whole drive, when run as administrator, it reads the NTFS file table (MFT) directly — several times faster than opening every folder (read-only) |
| **Large files** | Finds files over 100 MB … 10 GB; deletion requires a separate confirmation with a checkbox |
| **Duplicates** | Size → partial hash → full BLAKE2b; at least one copy in every group is always kept |
| **Windows tools** | `Windows.old` via built-in Disk Cleanup and component store cleanup via `DISM /StartComponentCleanup` (admin only, never auto-selected) |
| **Running apps check** | Warns if Chrome, Discord, Steam etc. are open — never kills processes for you |
| **Winapp2.ini import** | Optional: hundreds of community rules, filtered through the same safety checks; registry rules are ignored |
| **Memory (RAM)** | Real-time RAM monitor built on Windows APIs (no admin needed): in use / modified / standby cache / free, commit charge vs limit, disk page reads, per-process private bytes and working set, usage history chart, spike and leak detection. Three modes — *Monitoring*, *Recommendations* (no changes), *Manual optimization* (only the actions you tick, after confirmation). Says plainly when no action is needed; never kills processes or "cleans" RAM on its own |
| **History** | Local log of every clean-up (no file paths stored) with total space freed |
| **UI** | Dark / light / system theme, Russian / Ukrainian / English; all heavy work runs in background threads |

## Screenshots

| Dashboard | Disk analyzer |
|---|---|
| <img src="docs/screenshots/dashboard.png" alt="Dashboard"> | <img src="docs/screenshots/analyzer.png" alt="Disk analyzer"> |
| **Duplicates** | **History** |
| <img src="docs/screenshots/duplicates.png" alt="Duplicates"> | <img src="docs/screenshots/history.png" alt="History"> |
| **Large files** | **Light theme** |
| <img src="docs/screenshots/large-files.png" alt="Large files"> | <img src="docs/screenshots/cleaner-light.png" alt="Light theme"> |

## Safety model

The core principle: **whitelist, not blacklist.** A file is deleted only if *every* check passes:

```mermaid
flowchart LR
    A[File found by<br/>THIS scan] --> B{Absolute path,<br/>no '..' or NUL?}
    B -->|yes| C{Same path after<br/>resolving links<br/>and 8.3 names?}
    C -->|yes| D{Regular file,<br/>not SYSTEM,<br/>not a reparse point?}
    D -->|yes| E{Matches a rule<br/>of its category?}
    E -->|yes| F{Outside<br/>protected zones?}
    F -->|yes| G{Size and mtime<br/>unchanged?}
    G -->|yes| H([Delete])
    B -->|no| X([Skip + report reason])
    C -->|no| X
    D -->|no| X
    E -->|no| X
    F -->|no| X
    G -->|no| X
```

- **Protected zones:** Desktop, Documents, Downloads, Pictures, Videos, Music, OneDrive, Public folders, `System32`, `SysWOW64`, `WinSxS`, `Program Files` (opt-in, known caches only), `System Volume Information` and your own exclusions. Real locations are resolved via `SHGetKnownFolderPath`, so redirected folders are protected too.
- **Rules are validated too:** a rule root can never be a drive root, your profile, AppData as a whole or the Windows folder.
- **Fresh temp files** (younger than 24 h by default) are never touched — installers may be using them — and no other category can pick them up either.
- **Locked, access-denied and too-long paths** are skipped and reported; one failure never stops the operation.
- **Recycle Bin** is emptied via `SHEmptyRecycleBinW`; `Windows.old` and WinSxS are handled by Windows' own tools, not by deleting files.
- **Quarantine:** junk clean-ups are reversible for 7 days by default; the quarantine folder itself is a protected zone that scanners never see.
- **Large files and duplicates** go to the Recycle Bin by default. Files that Windows would delete permanently instead (larger than the Recycle Bin, network or removable drives) are not deleted at all.
- **Privacy:** no telemetry, no network access, no accounts. Logs and history stay on your PC.

## Download

From the [latest release](https://github.com/vygaslav03/SmartDiskCleaner/releases/latest) (no Python required):

| File | What it is |
|---|---|
| `SmartDiskCleaner-<version>-setup.exe` | Installer. Installs for the current user without admin rights (or for all users), adds a Start-menu shortcut and an uninstaller. On uninstall it asks whether to delete your data and quarantine too. |
| `SmartDiskCleaner-<version>-portable.zip` | Portable folder: unzip anywhere and run `SmartDiskCleaner.exe`. Settings, logs and history stay next to it (`portable.txt`). |
| `SHA256SUMS.txt` | Checksums — compare with `Get-FileHash <file>` in PowerShell. |

Settings, logs, history and the quarantine are stored in `%LOCALAPPDATA%\SmartDiskCleaner` (data of versions before 1.2 in `%LOCALAPPDATA%\DiskCleaner` is moved there automatically). On first start the interface language follows Windows (Russian, Ukrainian, otherwise English).

> The app is not code-signed yet, so Windows SmartScreen may warn about an unknown publisher: click *More info → Run anyway*, check the checksum, or build it yourself from source.

## Build from source

```bat
git clone https://github.com/vygaslav03/SmartDiskCleaner.git
cd SmartDiskCleaner
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt

python run.py                     &:: run the app
python -m pytest                  &:: unit tests
python -m ruff check app tests    &:: lint
selftest.bat                      &:: GUI self-test (read-only) -> selftest\report.txt + screenshots
build.bat                         &:: tests + build -> dist\SmartDiskCleaner\, portable zip,
                                  &::   installer (if Inno Setup 6 is installed), SHA256SUMS.txt
```

Releasing: bump `__version__` in `app/__init__.py` (the only place the version lives), update `CHANGELOG.md`, then push a tag `v<version>` — CI checks that the tag matches the version, builds the installer and the portable zip and publishes them.
```

## Testing

| Layer | What it covers |
|---|---|
| **Unit tests** — `tests/`, 277 | safety policy, path traversal, symlink/junction escapes, files changed after scan, scanner rules, cleaner, duplicates, analyzer, Windows tools (mocked), history, Winapp2 import, quarantine, treemap layout, NTFS MFT parser (synthetic disk images), memory analysis (synthetic series), startup flags & undo, action guards, monitor |
| **GUI self-test** — `--selftest` | opens every page in both themes, runs real **read-only** scans, checks UI invariants, saves screenshots; all delete functions are blocked |
| **CI** — GitHub Actions, `windows-latest` | ruff → unit tests on Python 3.11 and 3.12 with coverage → GUI self-test (offscreen) → build program, installer and portable zip → self-test of the built program; a `v*` tag checks the version and publishes a release |

Destructive tests run only inside temporary folders — never on real system directories.

## Project structure

```
app/
  memory/    models · winapi · collector · history · analysis · startup · actions · journal · monitor · report
  core/      safety · categories · scanner · cleaner · recycle_bin
             disk_analyzer · space_analyzer · duplicate_finder
             system_cleanup · processes · history · winapp2 · quarantine · treemap · mft_reader
  ui/        main_window · dashboard · cleaner · analyzer · large_files
             duplicates · history · quarantine · settings · treemap · widgets · workers · theme
             memory · memory_widgets
  models/    file_item · scan_result
  utils/     winpaths · win_dirlist · permissions · settings_store · single_instance · i18n · logger · paths
installer/   Inno Setup script
tools/       build_release.py (program, installer, portable zip, checksums)
tests/       unit tests
.github/     CI workflow
```

## Memory module — what it does and doesn't do

- **Diagnoses, doesn't "free RAM for show".** High "used" memory is normal: most of it is usually the standby cache, which Windows hands back instantly. A real problem is commit charge near its limit, sustained page reads from disk with little available memory, or a process whose private bytes grow steadily (leak). Otherwise the app says *no action needed*.
- **Exact sources:** `GlobalMemoryStatusEx`, `GetPerformanceInfo`, PDH counters via English names (`PdhAddEnglishCounterW`, works on localized Windows), `NtQuerySystemInformation` for page files, psutil for processes.
- **Actions** (manual mode only, each confirmed and logged with before/after): close a program gracefully (`WM_CLOSE`, it can ask to save), force terminate (double confirmation), trim one process's working set, disable a startup entry the same way Task Manager does (**undoable**), purge the low-priority standby list (admin, only offered when free memory is near zero). System/critical processes, other users' processes and reused PIDs are refused.
- **Never:** registry tweaks, page-file changes (advice only), disabling services, Defender or Windows Update, automatic cleaning.
- `SmartDiskCleaner.exe --memory-report` writes `memory_report.txt` with all readings, consistency checks and the cost of data collection — use it to compare with Task Manager / RAMMap.

## Known limitations

- Files locked by running programs are skipped — close them first (the app tells you which).
- System categories (`C:\Windows\Temp`, Windows Update, DISM) need administrator rights.
- Fast MFT analysis is used for whole NTFS drives and needs administrator rights; otherwise the analyzer walks folders (about 20–60 s for 500k files). Files written in the last few seconds may not be in the on-disk MFT yet.
- The space freed by DISM is known only after it finishes.
- Leak detection needs the app running for 10+ minutes (background monitoring is on by default; it costs well under 1% CPU). History lives in memory only and starts over on restart.
- Private Working Set is measured on demand for one process (it's expensive to compute for all).

## License

[MIT](LICENSE) © 2026 Vladyslav Vygovskiy. Winapp2.ini is **not** bundled — it is a separate community project with its own license.
