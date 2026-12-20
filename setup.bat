@echo off
cd /d "%~dp0"
if exist "第一次运行前请双击安装运行环境.exe" (
    start "" "第一次运行前请双击安装运行环境.exe"
    exit /b
)
rem Source checkout: only Python 3.11 + Tk are needed to launch the installer.
rem bootstrap.py verifies windows-lock.json (PyPI or Tsinghua), Python and models.
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" app.py
) else (
    py -3.11 app.py
)
if errorlevel 1 (
    echo Use 第一次运行前请双击安装运行环境.exe without Python, or install Python 3.11 with Tk.
    pause
)
