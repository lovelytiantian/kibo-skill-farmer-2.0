"""Task manager entry point for the private Python, never imported by the EXE."""

import tkinter as tk
from tkinter import messagebox

from migration import initialize_user_data
import log_retention
import ocr_region_check as calibration
import pet_store
import user_data
from task_manager import TaskManager


def prepare_profiles(root, directory=user_data.USER_DIR):
    debug = directory / 'ocr_debug'
    for name in ('regions.json', 'catalog_regions.json'):
        target = debug / name
        if not target.exists():
            template = user_data.RESOURCE_DIR / 'ocr_debug' / name
            user_data.write_bytes(target, template.read_bytes(), replace=False)
    path = directory / 'pet_data.json'
    pet_store.initialize_catalog(path)
    pet_store.cleanup_drafts(path)
    log_retention.prepare(debug)


def main():
    calibration.enable_dpi_awareness()
    root = tk.Tk()
    root.withdraw()
    try:
        initialize_user_data()
        prepare_profiles(root)
    except (OSError, ValueError) as error:
        messagebox.showerror('初始化失败', str(error), parent=root)
        root.destroy()
        return
    TaskManager(root)
    root.deiconify()
    root.mainloop()


if __name__ == '__main__':
    main()
