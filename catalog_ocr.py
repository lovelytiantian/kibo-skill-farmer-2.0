"""Parse catalog card numbers and skill-task text into local progress."""

from __future__ import annotations

import re

from pet_catalog import SPECIES, TASK_IDS
from pet_store import GOAL, normalize

SKIP_NUMBERS = frozenset({'012A', '013A'})
GRID_COLUMNS = 7
GRID_ROWS = 3
# Measured on the 1920×1080 overview preview: cards are evenly pitched, with
# gaps between rows, so equal thirds of the outer grid miss later numbers.
REFERENCE_GRID_HEIGHT = 786
ROW_PITCH = 283
CARD_HEIGHT = 212
STAGE_TARGETS = frozenset({3, 10, 50})
NUMBER_RE = re.compile(r'N[O0]\.?\s*0*(\d{1,3})\s*([ABab])?', re.IGNORECASE)
PLAIN_NUMBER_RE = re.compile(r'^0*(\d{1,3})\s*([ABab])?$', re.IGNORECASE)
PROGRESS_RE = re.compile(r'^(\d+)\s*/\s*(3|10|50)$')
PROGRESS_FIND_RE = re.compile(r'(\d+)\s*/\s*(3|10|50)')
DONE_RE = re.compile(r'^50\s*次$')
DONE_FIND_RE = re.compile(r'50\s*次')
TITLE_STAGE_RE = re.compile(r'(3|10|50)\s*次\s*$')
TITLE_DONE_RE = re.compile(r'主动战斗技能\s*$')
SKILL_TITLE_RE = re.compile(r'累计释放|主动战斗技能')
OCR_DIGIT_FIXES = str.maketrans({'O': '0', 'o': '0', '〇': '0', 'l': '1', 'I': '1'})
# Locked cards are flat gray silhouettes. Dark pets such as 环影猴 and 夜猫鸮
# also have low chroma, but their fur contains near-black pixels.
LOCKED_CHROMA_MAX = 22
LOCKED_DARK_BRIGHTNESS = 80
LOCKED_DARK_RATIO_MIN = 0.40
LOCKED_NEAR_BLACK_BRIGHTNESS = 60
LOCKED_NEAR_BLACK_RATIO_MAX = 0.05


def catalog_number(text):
    """Return a SPECIES key such as 001, 011A or 083B from OCR text."""
    compact = ''.join(str(text or '').split()).replace('ＮＯ', 'NO').replace('ｎｏ', 'NO')
    match = NUMBER_RE.search(compact) or PLAIN_NUMBER_RE.fullmatch(compact)
    if match is None:
        return None
    suffix = (match.group(2) or '').upper()
    key = f'{int(match.group(1)):03d}{suffix}'
    return key if key in SPECIES else None


def task_name_for_number(number):
    name = SPECIES.get(number)
    if name is None or name not in TASK_IDS:
        return None
    return name


def _compact_ocr(text):
    return ''.join(str(text or '').split()).translate(OCR_DIGIT_FIXES)


def parse_progress_line(text, stage=None):
    """Return cumulative count from `x/3`, `x/10`, `x/50` or completed `50次`."""
    compact = _compact_ocr(text)
    # A wrapped title can leave the last character on the progress line,
    # so a finished task may be read as `能50次` instead of `50次`.
    if compact.endswith('50次') and '/' not in compact:
        return GOAL
    match = PROGRESS_RE.fullmatch(compact)
    if match is None and stage in STAGE_TARGETS:
        suffix = str(stage)
        if compact.endswith('1' + suffix) and compact[:-len(suffix) - 1].isdigit():
            match = PROGRESS_RE.fullmatch(f'{int(compact[:-len(suffix) - 1])}/{stage}')
        elif compact.endswith(suffix) and compact[:-len(suffix)].isdigit():
            match = PROGRESS_RE.fullmatch(f'{int(compact[:-len(suffix)])}/{stage}')
    if match is None:
        raise ValueError(f'无法识别任务进度：{text}')
    count, target = int(match.group(1)), int(match.group(2))
    if target not in STAGE_TARGETS or not 0 <= count <= target:
        raise ValueError(f'任务进度超出当前阶段：{text}')
    return count


def parse_title_stage(text):
    """Return the unfinished stage target, or None when the title is already complete."""
    compact = ''.join(str(text or '').split())
    if TITLE_DONE_RE.search(compact):
        return None
    match = TITLE_STAGE_RE.search(compact)
    if match:
        return int(match.group(1))
    if SKILL_TITLE_RE.search(compact) or '主动战斗技' in compact:
        return None
    raise ValueError(f'无法识别任务标题：{text}')


def parse_task_texts(title, progress=''):
    """Combine title and progress into one cumulative count.

    Short completed titles may keep `50次` on the same line as the skill name.
    """
    compact_title = ''.join(str(title or '').split())
    compact_progress = _compact_ocr(progress)
    fraction = (PROGRESS_FIND_RE.search(compact_progress)
                or PROGRESS_FIND_RE.search(compact_title))
    if fraction:
        count = parse_progress_line(f'{fraction.group(1)}/{fraction.group(2)}')
        stage = None
        try:
            stage = parse_title_stage(title)
        except ValueError:
            stage = None
        if stage is None:
            # A wrapped stage-50 title can lose its trailing `50次`, so the
            # title looks finished. The fraction still carries the real count.
            if not SKILL_TITLE_RE.search(compact_title):
                raise ValueError('标题阶段与进度分母不一致。')
            return count
        if int(fraction.group(2)) != stage:
            raise ValueError('标题阶段与进度分母不一致。')
        return count
    same_line_done = (
        '主动战斗技能' in compact_title
        and compact_title.endswith('50次')
        and not compact_title.endswith('技能50次次')
    )
    done_progress = compact_progress.endswith('50次') and '/' not in compact_progress
    if done_progress or (same_line_done and not compact_progress):
        if '主动战斗技' not in compact_title and '累计释放' not in compact_title:
            raise ValueError(f'无法识别任务标题：{title}')
        return GOAL
    stage = parse_title_stage(title)
    count = parse_progress_line(progress, stage=stage)
    if stage is None:
        raise ValueError('标题阶段与进度分母不一致。')
    match = PROGRESS_RE.fullmatch(compact_progress)
    if match is not None and int(match.group(2)) != stage:
        raise ValueError('标题阶段与进度分母不一致。')
    return count


def parse_task_panel(lines):
    """Read the first skill task from OCR lines on the detail card."""
    cleaned = [''.join(str(line or '').split()) for line in lines if str(line or '').strip()]
    start = next((index for index, line in enumerate(cleaned) if SKILL_TITLE_RE.search(line)), None)
    if start is None:
        raise ValueError('无法识别任务标题：' + ' '.join(cleaned))
    title = cleaned[start]
    fraction = ''
    done = ''
    for line in cleaned[start + 1:]:
        if SKILL_TITLE_RE.search(line):
            break
        compact = _compact_ocr(line)
        if PROGRESS_RE.fullmatch(compact):
            fraction = line
            break
        if not done and compact.endswith('50次') and '/' not in compact:
            done = line
    progress = fraction or done
    return parse_task_texts(title, progress), title, progress or title


def grid_cells(box, columns=GRID_COLUMNS, rows=GRID_ROWS):
    left, top, right, bottom = box
    width, height = right - left, bottom - top
    cells = []
    for row in range(rows):
        cell_top = top + height * ROW_PITCH * row // REFERENCE_GRID_HEIGHT
        cell_bottom = min(bottom, cell_top + max(1, height * CARD_HEIGHT // REFERENCE_GRID_HEIGHT))
        for column in range(columns):
            cell_left = left + width * column // columns
            cell_right = left + width * (column + 1) // columns
            cells.append((row, column, (cell_left, cell_top, cell_right, cell_bottom)))
    return cells


def cell_number_box(cell):
    left, top, right, bottom = cell
    width, height = right - left, bottom - top
    return (
        left + width * 4 // 100,
        top + height * 4 // 100,
        left + width * 54 // 100,
        top + max(height * 4 // 100 + 1, height * 16 // 100),
    )


def cell_portrait_box(cell):
    left, top, right, bottom = cell
    width, height = right - left, bottom - top
    return (left + width * 12 // 100, top + height * 28 // 100,
            right - width * 12 // 100, top + height * 88 // 100)


def is_locked_portrait(image):
    """Treat a dark, low-color silhouette as a locked catalog entry."""
    rgb = image.convert('RGB')
    width, height = rgb.size
    if width < 4 or height < 4:
        return True
    center = rgb.crop((width * 30 // 100, height * 25 // 100,
                       width * 70 // 100, height * 70 // 100))
    pixels = list(center.get_flattened_data()) if hasattr(center, 'get_flattened_data') else list(center.getdata())
    if not pixels:
        return True
    chroma = sum(max(pixel) - min(pixel) for pixel in pixels) / len(pixels)
    brightness = [sum(pixel) / 3 for pixel in pixels]
    dark_ratio = sum(value < LOCKED_DARK_BRIGHTNESS for value in brightness) / len(pixels)
    near_black_ratio = sum(value < LOCKED_NEAR_BLACK_BRIGHTNESS for value in brightness) / len(pixels)
    return (chroma < LOCKED_CHROMA_MAX
            and dark_ratio > LOCKED_DARK_RATIO_MIN
            and near_black_ratio < LOCKED_NEAR_BLACK_RATIO_MAX)


def normalize_task_name(name):
    return normalize(name)
