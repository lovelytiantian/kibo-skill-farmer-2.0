@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
)
".venv\Scripts\python.exe" -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple Pillow pyautogui opencv-python pydirectinput_rgx pyyaml onnxruntime cnocr cnstd
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install Pillow pyautogui opencv-python pydirectinput_rgx pyyaml onnxruntime cnocr cnstd
)
pause
