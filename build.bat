@echo off
REM ===========================================================
REM  Smart Disk Cleaner - build SmartDiskCleaner.exe
REM  Result: dist\SmartDiskCleaner\SmartDiskCleaner.exe (folder build, no Python needed)
REM  and, if Inno Setup 6 is installed, dist\SmartDiskCleaner-<version>-setup.exe
REM ===========================================================
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python 3.11+ not found in PATH. Install it from https://www.python.org/downloads/
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/4] Creating virtual environment .venv ...
    python -m venv .venv
    if errorlevel 1 exit /b 1
)
set "PY=.venv\Scripts\python.exe"

echo [2/4] Installing dependencies ...
"%PY%" -m pip install --upgrade pip >nul
"%PY%" -m pip install -r requirements-build.txt -r requirements-dev.txt
if errorlevel 1 exit /b 1

echo [3/4] Running tests ...
"%PY%" -m pytest
if errorlevel 1 (
    echo [ERROR] Tests failed - build aborted.
    exit /b 1
)

echo [4/4] Building Smart Disk Cleaner ...
"%PY%" tools\build_release.py
if errorlevel 1 (
    echo [ERROR] Build failed.
    exit /b 1
)

echo.
echo Done: %CD%\dist
endlocal
