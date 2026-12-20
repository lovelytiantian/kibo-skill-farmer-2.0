"""Open the main assistant window with the private runtime. Standard library only."""

import platform
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

import bootstrap
import elevate
import user_data
from migration import initialize_user_data


INSTALLER_NAME = '第一次运行前请双击安装运行环境.exe'


def saved_runtime():
    try:
        saved = user_data.read_json(bootstrap.SETTINGS)
    except (OSError, ValueError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    path = Path(saved.get('path') or (user_data.USER_DIR / 'runtime'))
    preferred = saved.get('device') if saved.get('device') in bootstrap.MIN_GIB else 'cpu'
    devices = (preferred, 'gpu' if preferred == 'cpu' else 'cpu')
    for device in devices:
        runtime = bootstrap.installed(path, device)
        if runtime:
            return runtime, device
    return None, preferred


def main():
    if platform.system() == 'Windows':
        import ctypes
        ctypes.windll.user32.SetProcessDPIAware()
    if not elevate.ensure_admin():
        return 1
    root = tk.Tk()
    root.withdraw()
    try:
        initialize_user_data()
        runtime, device = saved_runtime()
        if runtime is None:
            messagebox.showerror(
                '还没有安装运行环境',
                f'请先运行「{INSTALLER_NAME}」安装 Python 环境和文字识别模型，然后再打开奇波助手。',
                parent=root,
            )
            return 1
        bootstrap.run(runtime, device, ['desktop.py'])
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        messagebox.showerror('无法打开奇波助手', str(error), parent=root)
        return 1
    finally:
        root.destroy()


if __name__ == '__main__':
    sys.exit(main())
