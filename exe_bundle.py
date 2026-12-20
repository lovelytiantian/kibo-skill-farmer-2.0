"""Shared PyInstaller inputs for the installer and main-window launchers."""

SCRIPTS = [
    'desktop.py', 'task_manager.py', 'ocr_region_check.py', 'pet_initializer.py',
    'select_pets.py', 'ocr_config.py', 'ocr_check.py', 'user_data.py', 'migration.py',
    'pet_store.py', 'pet_catalog.py', 'warehouse_ui.py', 'catalog_ocr.py', 'catalog_scan.py',
    'log_retention.py', 'elevate.py', 'bootstrap.py', 'launch.py', 'app.py', 'uninstall.py',
    'windows-lock.json',
]
TEMPLATES = [
    '开始挑战.png', '确认.png', '重新挑战本间.png', 'calibration_preview.png',
    'catalog_overview_preview.png', 'catalog_detail_preview.png',
    'catalog_task_incomplete.png', 'catalog_task_complete.png', 'mascot.png',
]


def datas():
    return (
        [(name, 'scripts') for name in SCRIPTS]
        + [('src/' + name, 'scripts/src') for name in TEMPLATES]
        + [('ocr_debug/regions.json', 'scripts/ocr_debug'),
           ('ocr_debug/catalog_regions.json', 'scripts/ocr_debug')]
    )
