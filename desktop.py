"""Task manager entry point for the private Python, never imported by the EXE."""

import tkinter as tk
from tkinter import messagebox

from migration import initialize_user_data
import ocr_region_check as calibration
import pet_store
import user_data
from task_manager import TaskManager


def prepare_profiles(root, directory=user_data.USER_DIR):
    regions = directory / 'ocr_debug' / 'regions.json'
    if not regions.exists():
        template = user_data.RESOURCE_DIR / 'ocr_debug' / 'regions.json'
        user_data.write_bytes(regions, template.read_bytes(), replace=False)
    path = directory / 'pet_data.json'
    old = pet_store.load_pet_data(path)
    if old.get('catalog_version') != 1 and (old.get('progress') or old['records']):
        if not messagebox.askokcancel(
                '首次切换到固定图鉴',
                '载入内置图鉴后，将用 214 个零进度任务替换旧任务并清空仓库位置。'
                '之后重启不会重置。取消可保留旧数据并退出。', parent=root):
            return False
    pet_store.initialize_catalog(path)
    pet_store.cleanup_drafts(path)
    return True


def main():
    calibration.enable_dpi_awareness()
    root = tk.Tk()
    root.withdraw()
    try:
        initialize_user_data()
        if not prepare_profiles(root):
            root.destroy()
            return
    except (OSError, ValueError) as error:
        messagebox.showerror('初始化失败', str(error), parent=root)
        root.destroy()
        return
    TaskManager(root)
    root.deiconify()
    root.mainloop()


if __name__ == '__main__':
    main()
