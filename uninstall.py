"""Remove the private Python runtime installed for the assistant."""

import platform
import sys
import tkinter as tk
from tkinter import messagebox

import bootstrap
import elevate


def main():
    if platform.system() == 'Windows':
        import ctypes
        ctypes.windll.user32.SetProcessDPIAware()
    if not elevate.ensure_admin():
        return 1
    root = tk.Tk()
    root.withdraw()
    install_root = bootstrap.saved_install_root()
    if not messagebox.askyesno(
        '卸载运行环境',
        '将删除本程序安装的 Python 3.11、识别模型和 pip 依赖。\n'
        f'安装位置：{install_root}\n\n'
        '任务进度、界面设置和区域标定会保留。\n'
        '请先关闭奇波助手主窗口。要继续卸载吗？',
        parent=root,
    ):
        root.destroy()
        return 0
    try:
        removed, failed = bootstrap.uninstall_runtime(install_root)
    except (OSError, ValueError) as error:
        messagebox.showerror('卸载失败', str(error), parent=root)
        root.destroy()
        return 1
    if failed:
        messagebox.showerror(
            '卸载未完成',
            '这些文件没能删除，请先关闭奇波助手后再试：\n' + '、'.join(failed),
            parent=root,
        )
        root.destroy()
        return 1
    if removed:
        messagebox.showinfo(
            '卸载完成',
            '运行环境已删除。任务进度和设置还在。\n'
            '如果不再使用，可以自行删除安装包、主程序和本卸载程序。',
            parent=root,
        )
    else:
        messagebox.showinfo('没有可卸载的运行环境', f'在 {install_root} 没有找到已安装的运行环境。', parent=root)
    root.destroy()
    return 0


if __name__ == '__main__':
    sys.exit(main())
