"""Parse catalog card numbers and skill-task text into local progress."""

from __future__ import annotations

import re

from pet_catalog import SPECIES, TASK_IDS
from pet_store import GOAL, normalize

SKIP_NUMBERS = frozenset({'012A', '013A'})
GRID_COLUMNS = 7
GRID_ROWS = 3
STAGE_TARGETS = frozenset({3, 10, 50})
NUMBER_RE = re.compile(r'(?:N[O0]\.?)?\s*0*(\d{1,3})\s*([A-Za-z]?)', re.IGNORECASE)
PROGRESS_RE = re.compile(r'^(\d+)\s*/\s*(3|10|50)$')
DONE_RE = re.compile(r'^50\s*次$')
TITLE_STAGE_RE = re.compile(r'(3|10|50)\s*次\s*$')
TITLE_DONE_RE = re.compile(r'主动战斗技能\s*$')


def catalog_number(text):
    """Return a SPECIES key such as 001 or 011A from OCR text."""
    compact = ''.join(str(text or '').split()).replace('ＮＯ', 'NO').replace('ｎｏ', 'NO')
    match = NUMBER_RE.search(compact)
    if match is None:
        return None
    key = f'{int(match.group(1)):03d}{match.group(2).upper()}'
    return key if key in SPECIES else None


def task_name_for_number(number):
    name = SPECIES.get(number)
    if name is None or name not in TASK_IDS:
        return None
    return name


def parse_progress_line(text):
    """Return cumulative count from `x/3`, `x/10`, `x/50` or completed `50次`."""
    compact = ''.join(str(text or '').split())
    done = DONE_RE.fullmatch(compact)
    if done:
        return GOAL
    match = PROGRESS_RE.fullmatch(compact)
    if match is None:
        raise ValueError(f'无法识别任务进度：{text}')
    count, target = int(match.group(1)), int(match.group(2))
    if target not in STAGE_TARGETS or not 0 <= count <= target:
        raise ValueError(f'任务进度超出当前阶段：{text}')
    return count


def parse_title_stage(text):
    """Return the unfinished stage target, or None when the title is already complete."""
    compact = ''.join(str(text or '').split())
    match = TITLE_STAGE_RE.search(compact)
    if match:
        return int(match.group(1))
    if TITLE_DONE_RE.search(compact):
        return None
    raise ValueError(f'无法识别任务标题：{text}')


def parse_task_texts(title, progress):
    """Combine the two calibrated lines into one cumulative count."""
    count = parse_progress_line(progress)
    stage = parse_title_stage(title)
    compact_progress = ''.join(str(progress or '').split())
    if DONE_RE.fullmatch(compact_progress):
        if stage is not None:
            raise ValueError('完成进度与未完成标题不一致。')
        return count
    match = PROGRESS_RE.fullmatch(compact_progress)
    if stage is None or match is None or int(match.group(2)) != stage:
        raise ValueError('标题阶段与进度分母不一致。')
    return count


def grid_cells(box, columns=GRID_COLUMNS, rows=GRID_ROWS):
    left, top, right, bottom = box
    width, height = right - left, bottom - top
    cells = []
    for row in range(rows):
        for column in range(columns):
            cell_left = left + width * column // columns
            cell_right = left + width * (column + 1) // columns
            cell_top = top + height * row // rows
            cell_bottom = top + height * (row + 1) // rows
            cells.append((row, column, (cell_left, cell_top, cell_right, cell_bottom)))
    return cells


def cell_number_box(cell):
    left, top, right, bottom = cell
    return left, top, right, top + max(1, (bottom - top) * 22 // 100)


def cell_portrait_box(cell):
    left, top, right, bottom = cell
    height = bottom - top
    return left, top + height * 22 // 100, right, top + height * 82 // 100


def is_locked_portrait(image):
    """Treat a mostly dark, low-contrast portrait as an ununlocked silhouette."""
    gray = image.convert('L')
    pixels = list(gray.getdata())
    if not pixels:
        return True
    mean = sum(pixels) / len(pixels)
    variance = sum((value - mean) ** 2 for value in pixels) / len(pixels)
    return mean < 70 and variance < 900


def normalize_task_name(name):
    return normalize(name)
