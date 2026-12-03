@echo off
REM Self-test of the BUILT exe (dist\SmartDiskCleaner\SmartDiskCleaner.exe). Read-only, deletes nothing.
cd /d "%~dp0"
if not exist "dist\SmartDiskCleaner\SmartDiskCleaner.exe" (
    echo dist\SmartDiskCleaner\SmartDiskCleaner.exe not found - run build.bat first.
    pause
    exit /b 1
)
echo Running self-test of the built exe, please wait...
start /wait "" "dist\SmartDiskCleaner\SmartDiskCleaner.exe" --selftest
echo.
echo Report: %CD%\dist\SmartDiskCleaner\selftest\report.txt
pause
