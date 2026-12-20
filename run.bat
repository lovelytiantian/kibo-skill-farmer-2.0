@echo off
cd /d "%~dp0"
if exist "奇波助手.exe" (
    start "" "奇波助手.exe"
    exit /b
)
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" launch.py
) else (
    py -3.11 launch.py
)
if errorlevel 1 (
    echo Use 奇波助手.exe without Python, or install Python 3.11 with Tk.
    pause
)
