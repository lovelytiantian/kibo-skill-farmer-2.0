"""PyInstaller inputs. Each launcher packs only the files it actually runs."""

SCRIPTS = [
    'desktop.py', 'task_manager.py', 'ocr_region_check.py', 'pet_initializer.py',
    'select_pets.py', 'ocr_config.py', 'ocr_check.py', 'user_data.py', 'migration.py',
    'pet_store.py', 'pet_catalog.py', 'warehouse_ui.py', 'catalog_ocr.py', 'catalog_scan.py',
    'log_retention.py', 'elevate.py', 'bootstrap.py', 'launch.py', 'app.py', 'uninstall.py',
    'windows-lock.json',
]
TEMPLATES = [
    '开始挑战.png', '确认.png', '重新挑战本间.png', '没有装备奇波.png', 'calibration_preview.png',
    'catalog_overview_preview.png', 'catalog_detail_preview.png',
    'catalog_task_incomplete.png', 'catalog_task_complete.png',
    'mascot.png', 'mascot_smile.png', 'mascot_fairy.png', 'mascot_laugh.png',
]


def _script_datas(names=SCRIPTS):
    return [(name, 'scripts') for name in names]


def assistant_datas():
    """The assistant extracts these files and runs them with the private Python."""
    return (
        _script_datas()
        + [('src/' + name, 'scripts/src') for name in TEMPLATES]
        + [('ocr_debug/regions.json', 'scripts/ocr_debug'),
           ('ocr_debug/catalog_regions.json', 'scripts/ocr_debug')]
    )


def installer_datas():
    """Install and OCR check run from extracted scripts; preview art stays out."""
    return _script_datas() + [('src/开始挑战.png', 'scripts/src')]


def uninstall_datas():
    """The uninstaller runs inside its own frozen process and needs no extracted scripts."""
    return []


def datas():
    return assistant_datas()
