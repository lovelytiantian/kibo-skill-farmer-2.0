"""Catalog placeholder and region persistence for the original calibration window."""

from tkinter import messagebox

import ocr_region_check as calibration
import select_pets
import user_data


def initialize_catalog(parent, title='图鉴初始化'):
    """Reserved entry point. No capture, OCR, input, subprocess or data access."""
    messagebox.showinfo(title, '暂未开放', parent=parent)


def save_regions(path, title, size, selections):
    """Publish a complete scene at once, keeping other scenes for the same window."""
    reference = calibration.REFERENCE_SIZE
    report, regions = {}, {}
    if path.exists():
        old_title, _, existing = select_pets.load_config(path, target_size=reference)
        if old_title == title:
            report = user_data.read_json(path)
            regions = existing
    edges = {}
    for name, rect in selections.items():
        x, y = rect['left'], rect['top']
        edges[name] = (x, y, x + rect['width'], y + rect['height'])
    scaled = calibration.scale_regions(edges, size, reference)
    for key, (left, _, right, _) in scaled.items():
        if key.startswith('pet_row_') and right - left < select_pets.COLUMNS:
            raise ValueError('请框选完整一行的五个名字。')
    regions.update(scaled)
    for name in ('pet_list', 'pet_list_bottom_rows', *selections):
        report.setdefault('ocr', {}).pop(name, None)
        if name not in selections:
            regions.pop(name, None)
    width, height = reference
    report.update(
        window={'title': title, 'client_width': width, 'client_height': height},
        coordinate_space='window_client_pixels',
        reference_size={'width': width, 'height': height},
        regions={name: {'left': x, 'top': y, 'width': right - x, 'height': bottom - y}
                 for name, (x, y, right, bottom) in regions.items()},
    )
    user_data.write_json(path, report)
    return report['regions']

