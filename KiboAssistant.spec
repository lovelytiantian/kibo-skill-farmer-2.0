# PyInstaller one-file launcher. Scripts are data for the private interpreter:
# do not analyze/bundle their imports or include the working directory wholesale.
scripts = [
    'desktop.py', 'task_manager.py', 'ocr_region_check.py', 'pet_initializer.py',
    'select_pets.py', 'ocr_config.py', 'ocr_check.py', 'user_data.py', 'migration.py',
    'pet_store.py', 'pet_catalog.py', 'warehouse_ui.py', 'catalog_ocr.py', 'catalog_scan.py',
    'log_retention.py',
    'windows-lock.json',
]
templates = [
    '开始挑战.png', '确认.png', '重新挑战本间.png', 'calibration_preview.png',
    'catalog_overview_preview.png', 'catalog_detail_preview.png',
    'catalog_task_incomplete.png', 'catalog_task_complete.png', 'mascot.png',
]
analysis = Analysis(
    ['app.py'],
    datas=[(name, 'scripts') for name in scripts] + [('src/' + name, 'scripts/src') for name in templates]
          + [('ocr_debug/regions.json', 'scripts/ocr_debug'),
             ('ocr_debug/catalog_regions.json', 'scripts/ocr_debug')],
)
exe = EXE(
    PYZ(analysis.pure), analysis.scripts, analysis.binaries, analysis.datas, [],
    name='KiboAssistant', console=False, upx=False,
)
