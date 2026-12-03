"""Сборка релиза: папка с программой, установщик (Inno Setup), портативный zip, SHA256.

    python tools/build_release.py            # всё, что возможно на этой машине
    python tools/build_release.py --check-tag v1.2.0   # только сверить тег с версией

Версия берётся из app/__init__.py — это единственное место, где она задана.
Результат в dist/:
    SmartDiskCleaner/                         — программа (папка, без распаковки в %TEMP%)
    SmartDiskCleaner-<версия>-setup.exe       — установщик (если найден Inno Setup 6)
    SmartDiskCleaner-<версия>-portable.zip    — портативная версия (с portable.txt)
    SHA256SUMS.txt                            — контрольные суммы
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import __app_id__, __app_name__, __version__  # noqa: E402

DIST = ROOT / "dist"
BUILD = ROOT / "build"
APP_DIR = DIST / __app_id__

VERSION_INFO = """# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(filevers={t}, prodvers={t}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'vygaslav03'),
      StringStruct('FileDescription', '{name}'),
      StringStruct('FileVersion', '{v}'),
      StringStruct('InternalName', '{id}'),
      StringStruct('LegalCopyright', 'MIT License'),
      StringStruct('OriginalFilename', '{id}.exe'),
      StringStruct('ProductName', '{name}'),
      StringStruct('ProductVersion', '{v}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def version_tuple(v: str) -> tuple[int, int, int, int]:
    parts = [int(p) for p in v.split(".")[:4] if p.isdigit()]
    return tuple((parts + [0, 0, 0, 0])[:4])  # type: ignore[return-value]


def write_version_file() -> Path:
    BUILD.mkdir(exist_ok=True)
    path = BUILD / "version_info.txt"
    path.write_text(
        VERSION_INFO.format(t=version_tuple(__version__), v=__version__, name=__app_name__, id=__app_id__),
        encoding="utf-8",
    )
    return path


def pyinstaller() -> None:
    version_file = write_version_file()
    cmd = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        # Папка вместо одного exe: быстрый запуск (ничего не распаковывается в %TEMP%)
        # и заметно меньше ложных срабатываний антивирусов.
        "--onedir", "--windowed",
        "--name", __app_id__,
        "--icon", str(ROOT / "assets" / "icon.ico"),
        "--version-file", str(version_file),
        "--add-data", f"{ROOT / 'assets'};assets",
        "--hidden-import", "send2trash",
        "--exclude-module", "tkinter",
        "--exclude-module", "pytest",
        str(ROOT / "run.py"),
    ]
    subprocess.run(cmd, check=True, cwd=ROOT)


def find_iscc() -> str | None:
    for cand in (
        shutil.which("iscc"),
        r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        r"C:\Program Files\Inno Setup 6\ISCC.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"),
    ):
        if cand and os.path.isfile(cand):
            return cand
    return None


def installer() -> Path | None:
    iscc = find_iscc()
    if iscc is None:
        print("Inno Setup 6 not found - installer skipped (https://jrsoftware.org/isdl.php)")
        return None
    subprocess.run(
        [iscc, f"/DAppVersion={__version__}", f"/DSourceDir={APP_DIR}", f"/DOutputDir={DIST}",
         str(ROOT / "installer" / "SmartDiskCleaner.iss")],
        check=True, cwd=ROOT,
    )
    out = DIST / f"{__app_id__}-{__version__}-setup.exe"
    return out if out.exists() else None


def portable_zip() -> Path:
    out = DIST / f"{__app_id__}-{__version__}-portable.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in APP_DIR.rglob("*"):
            if path.is_file():
                zf.write(path, Path(__app_id__) / path.relative_to(APP_DIR))
        # Маркер портативного режима: настройки и история — рядом с программой.
        zf.writestr(f"{__app_id__}/portable.txt",
                    "Portable mode: settings, history and logs are stored next to the program.\r\n")
    return out


def checksums(files: list[Path]) -> Path:
    out = DIST / "SHA256SUMS.txt"
    lines = []
    for f in files:
        digest = hashlib.sha256(f.read_bytes()).hexdigest()
        lines.append(f"{digest}  {f.name}")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def check_tag(tag: str) -> int:
    expected = f"v{__version__}"
    if tag != expected:
        print(f"Tag {tag} does not match the app version {expected} (app/__init__.py)")
        return 1
    print(f"Tag {tag} matches the app version")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check-tag")
    parser.add_argument("--skip-pyinstaller", action="store_true")
    args = parser.parse_args()
    if args.check_tag:
        return check_tag(args.check_tag)
    if not args.skip_pyinstaller:
        pyinstaller()
    files = [portable_zip()]
    setup = installer()
    if setup is not None:
        files.insert(0, setup)
    print("Done:\n  " +"\n  ".join(str(p) for p in [*files, checksums(files)]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
