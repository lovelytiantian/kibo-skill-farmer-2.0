"""Select three unfinished pets using the calibrated game client regions."""

import argparse
import logging
import math
import random
import re
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

import pydirectinput as pyinput
import pyautogui as pag
import numpy as np
from PIL import Image, ImageOps

import log_retention
import ocr_region_check as calibration
import user_data
from migration import initialize_user_data
from ocr_config import DEFAULT_PET_NAME_CONFIDENCE, create_cnocr_engine
from pet_catalog import TASK_IDS
from pet_store import (COLUMNS, GOAL, load_index, load_pet_data, load_progress,
                       normalize, save_pet_data, save_progress)


DEFAULT_PAGE_TURN_INTERVAL = 0.1
DEFAULT_PET_SCROLL_DURATION = 0.5
DEFAULT_IMAGE_MATCH_CONFIDENCE = 0.8
IMAGE_ASSET_DIR = user_data.RESOURCE_DIR / 'src'
IMAGE_SEARCH_PADDING = 16
EMPTY_SLOT_TEMPLATE = '没有装备奇波.png'
EMPTY_SLOT_TEMPLATE_WIDTH = 1920


class ImageMatchTimeoutError(RuntimeError):
    """Raised when a reference image is not found before the matching timeout."""


def image_search_crop(screenshot, region, template_size, padding=IMAGE_SEARCH_PADDING):
    """Expand a calibrated crop so a full template can slide inside the search area."""
    left, top, right, bottom = region
    width = min(screenshot.width, max(right - left, template_size[0]) + padding * 2)
    height = min(screenshot.height, max(bottom - top, template_size[1]) + padding * 2)
    center_x, center_y = (left + right) // 2, (top + bottom) // 2
    x0 = max(0, min(screenshot.width - width, center_x - width // 2))
    y0 = max(0, min(screenshot.height - height, center_y - height // 2))
    return screenshot.crop((x0, y0, x0 + width, y0 + height))
DEFAULT_CHALLENGE_DELAYS = {
    'entry_delay': 0.2,
    'forward_duration': 1.0,
    'selection_delay': 0.2,
    'slot_switch_delay': 0.5,
    'interface_load_delay': 0.35,
    'esc_retry_interval': 0.2,
    'pet_scroll_down_delay': 0.5,
    'pet_scroll_duration': DEFAULT_PET_SCROLL_DURATION,
    'shift_tap_interval': 0.15,
    'q_repeat_interval': 0.01,
    'ocr_poll_interval': 0.2,
    'ocr_wait_timeout': 60.0,
    'window_activation_delay': calibration.DEFAULT_WINDOW_ACTIVATION_DELAY,
}
DEFAULT_ESC_RETRY_COUNT = 5
HUMANIZE_OFFSET_MIN = -0.1
HUMANIZE_OFFSET_MAX = 0.3
DELAY_VALIDATION_MESSAGE = '延迟须为 0 到 10 秒，超时须大于 0 且不超过 600 秒。翻页、画面检查和 Esc 重试间隔须大于 0。'


def humanize_enabled(game):
    """Mock games expose every attribute, so only an explicit True enables jitter."""
    return getattr(game, 'humanize', False) is True


def operation_wait(seconds, humanize=False):
    """Return one operation pause. Zero stays zero; jitter never goes below zero."""
    if not humanize or seconds <= 0:
        return seconds
    return max(0.0, round(seconds + random.uniform(HUMANIZE_OFFSET_MIN, HUMANIZE_OFFSET_MAX), 3))


def sleep_operation(seconds, *, humanize=False, skip_zero=False, debug=False, label=''):
    delay = operation_wait(seconds, humanize)
    if humanize and debug:
        logging.getLogger('select_pets').info(
            'humanize wait label=%s base=%.3f actual=%.3f', label, seconds, delay,
        )
    if skip_zero and not delay:
        return delay
    time.sleep(delay)
    return delay


def valid_delay(key, seconds):
    upper_limit = 600 if key.endswith('_timeout') else 10
    requires_positive = key.endswith('_timeout') or key in (
        'page_turn_interval', 'init_page_turn_interval', 'ocr_poll_interval', 'esc_retry_interval',
    )
    return 0 <= seconds <= upper_limit and (not requires_positive or seconds > 0)


def scroll_pet_list(scroll_function, duration=DEFAULT_PET_SCROLL_DURATION, *, sleep=time.sleep):
    """Send a total -10 wheel movement spread over the requested duration."""
    if not math.isfinite(duration) or duration < 0 or duration > 10:
        raise ValueError('滚轮时间必须在 0 到 10 秒之间。')
    if duration == 0:
        scroll_function(-10)
        return
    steps = 10
    interval = duration / (steps - 1)
    for step in range(steps):
        scroll_function(-1)
        if step + 1 < steps:
            sleep(interval)


CHINESE = re.compile(r'[\u3400-\u9fff]')
NAME = re.compile(r'[\u3400-\u9fff·・]+')
PROGRESS_PATH = user_data.PET_DATA_PATH
_OCR_ENGINE = None
DEBUG_LOG_PATH = user_data.CHALLENGE_LOG


def configure_run(run_dir):
    global DEBUG_LOG_PATH
    DEBUG_LOG_PATH = Path(run_dir) / log_retention.log_name('challenge')
    return DEBUG_LOG_PATH


def note(message):
    """Show a challenge progress line and keep the same line in the run log."""
    print(message, flush=True)
    logging.getLogger('select_pets').info('%s', message)
# Name strips are only ~16-19 px tall, so exact catalog hits can score below the
# user threshold. Unique catalog corrections use the same floor.
CATALOG_NAME_FLOOR = 0.70
# 鳐 is often dropped or scored low by the recognizer. An exact catalog name
# can still be trusted below the ordinary floor.
EXACT_CATALOG_FLOOR = 0.55
CLICK_CONFIRM_ATTEMPTS = 5
PREFIX_CATALOG_NAMES = frozenset(
    name for name in TASK_IDS
    if any(other != name and other.startswith(name) for other in TASK_IDS)
)

# Timing is controlled by the challenge and pet selection flows.
pyinput.PAUSE = None


@dataclass(frozen=True)
class Pet:
    name: str
    point: tuple[int, int]
    confidence: float
    row: int = 1
    column: int = 1


def get_ocr_engine():
    """Load the configured CnOCR engine once per process."""
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        _OCR_ENGINE = create_cnocr_engine()
    return _OCR_ENGINE


def read_pets(image, box, ocr_engine=None, rows=4, *, on_label=None):
    """Split the selected region evenly into a 4x5 or 2x5 grid and OCR every cell."""
    if rows not in (2, 4):
        raise ValueError('宠物栏 OCR 网格行数只能是 2 或 4。')
    x, y, right, bottom = box
    pets = []
    chinese_seen = False
    cells = []
    cell_width = right - x
    cell_height = bottom - y
    for row in range(rows):
        cell_top = y + cell_height * row // rows
        cell_bottom = y + cell_height * (row + 1) // rows
        for column in range(COLUMNS):
            cell_left = x + cell_width * column // COLUMNS
            cell_right = x + cell_width * (column + 1) // COLUMNS
            label_box = (cell_left, cell_top, cell_right, cell_bottom)
            label = image.crop(label_box)
            cells.append((row, column, label_box, label))

    engine = ocr_engine or get_ocr_engine()
    # Keep full-cell detection: nameplates are not at a consistent enough
    # vertical position to crop blindly. The detector filters text by position.
    results = [ocr_cell(label, engine) for _row, _column, _box, label in cells]

    for (row, column, label_box, label), result in zip(cells, results):
        raw_text = result.get('text') or ''
        has_chinese = bool(CHINESE.search(raw_text))
        chinese_seen |= has_chinese
        text = re.sub(r'[‐‑‒–—−-]', '·', raw_text.strip())
        name = normalize(text)
        if not text:
            rejection_reason = 'empty_text'
        elif not NAME.fullmatch(''.join(text.split())):
            rejection_reason = 'invalid_name_characters'
        elif len(CHINESE.findall(name)) < 2:
            rejection_reason = 'fewer_than_two_chinese_characters'
        else:
            rejection_reason = None
        if on_label is not None:
            on_label(label, {
                'row': row + 1,
                'column': column + 1,
                'box': label_box,
                'raw_text': raw_text,
                'score': float(result.get('score', 0.0)),
                'has_chinese': has_chinese,
                'accepted_name': name if rejection_reason is None else None,
                'rejection_reason': rejection_reason,
            })
        if rejection_reason is not None:
            continue
        cell_left, cell_top, cell_right, cell_bottom = label_box
        point = ((cell_left + cell_right) // 2, (cell_top + cell_bottom) // 2)
        pets.append(Pet(name, point, float(result.get('score', 0.0)) * 100,
                        row + 1, column + 1))
    return sorted(pets, key=lambda pet: (pet.point[1], pet.point[0])), chinese_seen


def clean_pet_name(text):
    """Keep catalog characters and strip OCR junk such as 「」 or 星彩 prefixes."""
    text = re.sub(r'[‐‑‒–—−-]', '·', ''.join((text or '').split()))
    text = ''.join(char for char in text if CHINESE.fullmatch(char) or char in '·・')
    return normalize(text)


def _edit_distance(first, second):
    if first == second:
        return 0
    if abs(len(first) - len(second)) > 1:
        return 99
    previous = list(range(len(second) + 1))
    for index, left in enumerate(first, 1):
        current = [index]
        for column, right in enumerate(second, 1):
            current.append(min(current[column - 1] + 1, previous[column] + 1,
                               previous[column - 1] + (left != right)))
        previous = current
    return previous[-1]


def resolve_catalog_name(text):
    """Map OCR text onto the closed catalog when the match is unique."""
    raw = ''.join((text or '').split())
    # Work-assignment labels such as 燃火85 must not collapse onto 燃喵.
    if re.search(r'[0-9A-Za-z]', raw):
        return None, None
    name = clean_pet_name(text)
    if name in TASK_IDS:
        return name, 'exact'
    if len(CHINESE.findall(name)) < 2:
        return None, None
    prefixes = [candidate for candidate in TASK_IDS if candidate.startswith(name)]
    if len(prefixes) == 1:
        return prefixes[0], 'prefix'
    neighbors = [candidate for candidate in TASK_IDS if _edit_distance(name, candidate) == 1]
    if len(neighbors) == 1:
        return neighbors[0], 'edit'
    return None, None


def _catalog_floor(min_confidence):
    return min(CATALOG_NAME_FLOOR, min_confidence)


def _prepare_name_image(image, *, invert=False, scale=4, pad=16):
    gray = ImageOps.grayscale(image)
    if invert:
        gray = ImageOps.invert(gray)
    gray = ImageOps.autocontrast(gray)
    enlarged = gray.resize(
        (max(1, gray.width * scale), max(1, gray.height * scale)),
        Image.Resampling.LANCZOS,
    )
    return ImageOps.expand(enlarged, border=pad, fill=255).convert('RGB')


def _detect_name_text(engine, image, *, invert=False, min_confidence=0.0):
    prepared = _prepare_name_image(image, invert=invert, scale=3, pad=8)
    result = engine.ocr(np.asarray(prepared, dtype=np.uint8))
    if isinstance(result, dict):
        result = result.get('res', result.get('results', []))
    if not isinstance(result, list):
        return '', 0.0
    candidates = []
    for item in result:
        if isinstance(item, dict):
            candidates.append((item.get('text') or '', float(item.get('score', 0.0))))
    if not candidates:
        return '', 0.0
    text, score = max(candidates, key=lambda item: (
        min_confidence <= item[1] <= 1, len(CHINESE.findall(item[0])), item[1]))
    return text, score


def _single_line_name_text(engine, image, *, invert=False):
    prepared = _prepare_name_image(image, invert=invert, scale=4, pad=16)
    result = engine.ocr_for_single_line(np.asarray(prepared, dtype=np.uint8))
    if isinstance(result, list):
        result = result[0] if result else {}
    if not isinstance(result, dict):
        return '', 0.0
    return result.get('text') or '', float(result.get('score', 0.0))


def _pick_catalog_reading(candidates, min_confidence):
    """Prefer exact catalog hits, then unique truncated or near-miss corrections."""
    floor = _catalog_floor(min_confidence)
    exact_floor = min(EXACT_CATALOG_FLOOR, min_confidence)
    exact = []
    fuzzy = []
    for text, score in candidates:
        name, how = resolve_catalog_name(text)
        required = exact_floor if how == 'exact' else floor
        if not name or not (required <= score <= 1):
            continue
        item = (score, len(name), name, how, text)
        if how == 'exact':
            exact.append(item)
        else:
            fuzzy.append(item)
    if exact:
        exact.sort(reverse=True)
        best = exact[0]
        longer = [item for item in exact if item[2] != best[2] and item[2].startswith(best[2])]
        if longer:
            longer.sort(reverse=True)
            if longer[0][0] >= max(floor, best[0] - 0.12):
                return longer[0]
        return best
    if not fuzzy:
        return None
    names = {item[2] for item in fuzzy}
    if len(names) == 1:
        return max(fuzzy)
    fuzzy.sort(reverse=True)
    if fuzzy[0][0] >= fuzzy[1][0] + 0.08:
        return fuzzy[0]
    return None


def recognize_pet_name(cell, ocr_engine=None, *, min_confidence=DEFAULT_PET_NAME_CONFIDENCE):
    """Recognize one warehouse name strip and correct it against the catalog."""
    engine = ocr_engine or get_ocr_engine()
    primary = ocr_cell(cell, engine, name_only=True, min_confidence=min_confidence)
    candidates = [(primary.get('text') or '', float(primary.get('score', 0.0)))]
    resolved, how = resolve_catalog_name(candidates[0][0])
    confident_exact = (
        how == 'exact'
        and min_confidence <= candidates[0][1] <= 1
        and resolved not in PREFIX_CATALOG_NAMES
    )
    can_retry = callable(getattr(engine, 'ocr_for_single_line', None))
    if can_retry and not confident_exact:
        candidates.extend((
            _single_line_name_text(engine, cell, invert=False),
            _detect_name_text(engine, cell, invert=True, min_confidence=min_confidence),
            _single_line_name_text(engine, cell, invert=True),
        ))
    picked = _pick_catalog_reading(candidates, min_confidence)
    raw_text = candidates[0][0]
    score = candidates[0][1]
    if picked is not None:
        score, _length, name, _how, raw_text = picked
        return {
            'text': raw_text,
            'score': score,
            'accepted_name': name,
            'rejection_reason': '',
        }
    cleaned = clean_pet_name(raw_text)
    if raw_text and score < min_confidence:
        reason = 'below_confidence_threshold'
    elif (not cleaned or len(CHINESE.findall(cleaned)) < 2
          or re.search(r'[0-9A-Za-z]', ''.join(raw_text.split()))):
        reason = 'invalid_or_short_name'
    else:
        reason = 'unresolved_catalog_name'
    return {
        'text': raw_text,
        'score': score,
        'accepted_name': None,
        'rejection_reason': reason,
    }


def read_pet_line(image, box, ocr_engine=None, *, on_label=None, row_number=1,
                  min_confidence=DEFAULT_PET_NAME_CONFIDENCE):
    """Detect and recognize text in each name cell of a calibrated row."""
    engine = ocr_engine or get_ocr_engine()
    x, y, right, bottom = box
    width = right - x
    pets = []
    chinese_seen = False
    for column in range(COLUMNS):
        left = x + width * column // COLUMNS
        cell_right = x + width * (column + 1) // COLUMNS
        cell_box = (left, y, cell_right, bottom)
        cell = image.crop(cell_box)
        result = recognize_pet_name(cell, engine, min_confidence=min_confidence)
        raw_text = result.get('text') or ''
        score = float(result.get('score', 0.0))
        name = result.get('accepted_name')
        reason = result.get('rejection_reason') or None
        has_chinese = bool(name) or (
            min_confidence <= score <= 1 and bool(CHINESE.search(raw_text))
        )
        chinese_seen |= has_chinese
        if on_label is not None:
            on_label(cell, {
                'row': row_number, 'column': column + 1, 'box': cell_box,
                'raw_text': raw_text, 'score': score,
                'has_chinese': has_chinese,
                'accepted_name': name,
                'rejection_reason': reason or '',
            })
        if name:
            point = ((cell_box[0] + cell_box[2]) // 2, (y + bottom) // 2)
            pets.append(Pet(name, point, score * 100, row_number, column + 1))
    return pets, chinese_seen


def ocr_cell(image, ocr_engine=None, *, name_only=False, min_confidence=0.0):
    """Detect and recognize text in a name crop or a full pet cell."""
    engine = ocr_engine or get_ocr_engine()
    gray = ImageOps.autocontrast(ImageOps.grayscale(image))
    enlarged = gray.resize((max(1, gray.width * 3), max(1, gray.height * 3)), Image.Resampling.LANCZOS)
    padded = ImageOps.expand(enlarged, border=8, fill=255).convert('RGB')
    result = engine.ocr(np.asarray(padded, dtype=np.uint8))
    if isinstance(result, dict):
        result = result.get('res', result.get('results', []))
    if not isinstance(result, list):
        return {}

    candidates = []
    nameplate_y = padded.height * 0.4
    for item in result:
        if not isinstance(item, dict):
            continue
        text = item.get('text') or ''
        score = float(item.get('score', 0.0))
        # CnOCR may return NumPy arrays for polygon coordinates; avoid boolean
        # evaluation of the array when selecting between alternate fields.
        box = item.get('position')
        if box is None:
            box = item.get('box')
        # CnOCR returns positions in the supplied (enlarged and padded) image
        # coordinate system. Nameplates are near the lower part of each cell.
        if not name_only and box is not None and len(box) > 0:
            try:
                center_y = sum(float(point[1]) for point in box) / len(box)
            except (TypeError, ValueError, IndexError):
                center_y = image.height / 2
            if center_y < nameplate_y:
                continue
        candidates.append((text, score))

    if not candidates:
        return {}
    text, score = max(candidates, key=lambda item: (
        min_confidence <= item[1] <= 1, len(CHINESE.findall(item[0])), item[1]))
    return {'text': text, 'score': score}


def ocr_text(image, ocr_engine=None):
    """Recognize one known single-line label with CnOCR and return text/score."""
    gray = ImageOps.autocontrast(ImageOps.grayscale(image))
    enlarged = gray.resize((max(1, gray.width * 4), max(1, gray.height * 4)), Image.Resampling.LANCZOS)
    padded = ImageOps.expand(enlarged, border=8, fill=255).convert('RGB')
    result = (ocr_engine or get_ocr_engine()).ocr_for_single_line(
        np.asarray(padded, dtype=np.uint8)
    )
    if isinstance(result, list):
        result = result[0] if result else {}
    return result if isinstance(result, dict) else {}


def center(rect):
    left, top, right, bottom = rect
    return (left + right) // 2, (top + bottom) // 2


def client_to_screen(hwnd, point):
    screen = wintypes.POINT(*point)
    if not calibration.client_to_screen(hwnd, calibration.ctypes.byref(screen)):
        raise RuntimeError('无法定位游戏客户区。')
    return screen.x, screen.y


def load_config(path, target_size=None):
    report = user_data.read_json(path)
    if report.get('coordinate_space') != 'window_client_pixels':
        raise ValueError('请用窗口版标定工具重新保存选区。')
    window = report['window']
    width, height = calibration.validate_resolution(
        (window['client_width'], window['client_height'])
    )
    regions = {}
    for name, rect in report.get('regions', {}).items():
        x, y, w, h = (rect[key] for key in ('left', 'top', 'width', 'height'))
        if not all(type(value) is int for value in (x, y, w, h)) or not (
            0 <= x < x + w <= width and 0 <= y < y + h <= height
        ) or (name.startswith('pet_row_') and w < COLUMNS):
            raise ValueError(f'选区 {name} 超出客户区或尺寸无效。')
        regions[name] = (x, y, x + w, y + h)
    if target_size is not None:
        target_size = calibration.validate_resolution(tuple(target_size))
        regions = calibration.scale_regions(regions, (width, height), target_size)
        if any(name.startswith('pet_row_') and rect[2] - rect[0] < COLUMNS
               for name, rect in regions.items()):
            raise ValueError('选区缩放后宠物列表宽度不足，无法执行 OCR。')
        width, height = target_size
    return window['title'], (width, height), regions


class Game:
    pet_scroll_down_delay = DEFAULT_CHALLENGE_DELAYS['pet_scroll_down_delay']
    shift_tap_interval = DEFAULT_CHALLENGE_DELAYS['shift_tap_interval']
    ocr_poll_interval = DEFAULT_CHALLENGE_DELAYS['ocr_poll_interval']
    ocr_wait_timeout = DEFAULT_CHALLENGE_DELAYS['ocr_wait_timeout']
    image_match_confidence = DEFAULT_IMAGE_MATCH_CONFIDENCE
    humanize = False

    def __init__(self, hwnd, size, regions, ocr_engine, progress_path, progress):
        self.hwnd = hwnd
        self.size = size
        self.regions = regions
        self.ocr_engine = ocr_engine
        self.progress_path = progress_path
        self.progress = progress
        self.debug = False
        self.humanize = False

    def ensure_ready(self):
        pyinput._failSafeCheck()
        if calibration.foreground_window() != self.hwnd:
            raise RuntimeError('游戏已离开前台，停止操作。')
        if calibration.client_size(self.hwnd) != self.size:
            raise RuntimeError('游戏客户区尺寸与标定不一致，停止操作。')

    def position(self, point):
        self.ensure_ready()
        screen = wintypes.POINT(*point)
        if not calibration.client_to_screen(self.hwnd, calibration.ctypes.byref(screen)):
            raise RuntimeError('无法定位游戏客户区。')
        return screen.x, screen.y

    def center(self, region):
        left, top, right, bottom = self.regions[region]
        return (left + right) // 2, (top + bottom) // 2

    def read_region_text(self, region):
        self.ensure_ready()
        image = calibration.capture_visible_client(self.hwnd)
        label = image.crop(self.regions[region])
        text = ocr_text(label, self.ocr_engine).get('text') or ''
        if self.debug:
            logging.getLogger('select_pets').info('OCR region=%s text=%r', region, text)
        return ''.join(text.split())

    def wait_for_text(self, region, expected):
        deadline = time.monotonic() + self.ocr_wait_timeout
        last_text = ''
        while time.monotonic() < deadline:
            last_text = self.read_region_text(region)
            if expected in last_text:
                return
            time.sleep(self.ocr_poll_interval)
        raise RuntimeError(f'等待「{expected}」超时（区域 {region}，最后识别为 {last_text!r}）。')

    def read_displayed_page(self):
        """Read the pet-hut page indicator, or None when it cannot be parsed."""
        from pet_initializer import read_page_number

        self.ensure_ready()
        image = calibration.capture_visible_client(self.hwnd)
        if image.size != self.size:
            raise RuntimeError('游戏客户区分辨率改变，请停止操作并重新运行。')
        try:
            displayed_page = read_page_number(
                image, self.regions['pet_page_number'], self.ocr_engine,
            )
        except (RuntimeError, ValueError, TypeError):
            return None
        return displayed_page if isinstance(displayed_page, int) and displayed_page >= 1 else None

    def wait_for_page(self, target_page):
        """Wait until the pet-hut page indicator shows the requested page."""
        deadline = time.monotonic() + self.ocr_wait_timeout
        displayed_page = None
        while time.monotonic() < deadline:
            displayed_page = self.read_displayed_page()
            if displayed_page == target_page:
                if getattr(self, 'debug', False):
                    logging.getLogger('select_pets').info(
                        'page confirmation target=%s displayed=%s', target_page, displayed_page,
                    )
                return
            time.sleep(self.ocr_poll_interval)
        raise RuntimeError(
            f'切换到 {target_page} 号小屋后，等待页面刷新超时'
            f'（最后识别为 {displayed_page!r}）。'
        )

    def confirm_page(self, target_page, delay, attempts=CLICK_CONFIRM_ATTEMPTS):
        """Wait for the target hut page, clicking the arrow again if a turn was missed."""
        last_error = None
        for attempt in range(1, attempts + 1):
            try:
                self.wait_for_page(target_page)
                return
            except RuntimeError as error:
                last_error = error
            if attempt == attempts:
                break
            displayed_page = self.read_displayed_page()
            if displayed_page == target_page:
                return
            note(
                f'第 {attempt}/{attempts} 次未确认到 {target_page} 号小屋'
                f'（当前识别为 {displayed_page!r}），将重新翻页。'
            )
            if isinstance(displayed_page, int) and displayed_page >= 1:
                self.switch_to_page(target_page, delay, current_page=displayed_page)
        raise RuntimeError(
            f'连续 {attempts} 次翻页后仍未到达 {target_page} 号小屋：{last_error}'
        )

    def wait_for_selection_screen(self):
        """Wait until the start-challenge reference image appears in its region."""
        note('正在等待「开始挑战」图片匹配…')
        self.wait_for_image('start_challenge', '开始挑战.png')
        note('「开始挑战」图片已匹配，已确认选宠界面。')

    def wait_for_image(self, region, filename, timeout=None):
        """Wait for a reference image to match inside a calibrated client region."""
        if not math.isfinite(self.image_match_confidence) or not 0 <= self.image_match_confidence <= 1:
            raise ValueError('图片匹配置信度必须在 0 到 1 之间。')
        template_path = IMAGE_ASSET_DIR / filename
        if not template_path.is_file():
            raise RuntimeError(f'找不到图片匹配素材：{template_path}')
        template = Image.open(template_path).convert('RGB')
        deadline = time.monotonic() + (self.ocr_wait_timeout if timeout is None else timeout)
        last_match = None
        while time.monotonic() < deadline:
            self.ensure_ready()
            screenshot = calibration.capture_visible_client(self.hwnd)
            if screenshot.size != self.size:
                raise RuntimeError('游戏客户区分辨率改变，请停止操作并重新运行。')
            crop = image_search_crop(screenshot, self.regions[region], template.size)
            try:
                last_match = pag.locate(
                    template, crop, confidence=self.image_match_confidence,
                )
            except pag.ImageNotFoundException:
                last_match = None
            if last_match is not None:
                if self.debug:
                    logging.getLogger('select_pets').info(
                        'image match region=%s file=%s confidence=%.3f match=%s',
                        region, filename, self.image_match_confidence, last_match,
                    )
                return last_match
            time.sleep(self.ocr_poll_interval)
        raise ImageMatchTimeoutError(
            f'等待图片「{filename}」在区域「{region}」匹配超时 '
            f'（置信度 {self.image_match_confidence:.2f}）。'
        )

    def click_region_center(self, region):
        """Click the calibrated center of a button after its image gate succeeds."""
        self.click(self.center(region))

    def click_until_image(self, click_region, image_region, filename,
                          attempts=CLICK_CONFIRM_ATTEMPTS, settle_delay=0.0):
        """Click a button and wait for the expected image, retrying the click on timeout."""
        last_error = None
        for attempt in range(1, attempts + 1):
            self.click_region_center(click_region)
            if settle_delay:
                sleep_operation(
                    settle_delay, humanize=humanize_enabled(self), skip_zero=True,
                    debug=getattr(self, 'debug', False) is True, label='interface_load_delay',
                )
            try:
                return self.wait_for_image(image_region, filename)
            except ImageMatchTimeoutError as error:
                last_error = error
                if attempt < attempts:
                    note(
                        f'点击后未匹配到「{filename}」，将重新点击'
                        f'（第 {attempt}/{attempts} 次）。'
                    )
        raise RuntimeError(
            f'连续点击 {attempts} 次后，仍未匹配到「{filename}」。'
        ) from last_error

    def press(self, key):
        self.ensure_ready()
        pyinput.press(key, _pause=False)

    def confirm_escape_menu(self, retry_count=DEFAULT_ESC_RETRY_COUNT,
                            retry_interval=DEFAULT_CHALLENGE_DELAYS['esc_retry_interval']):
        """Send Esc until the retry reference image appears, or fail safely."""
        if type(retry_count) is not int or retry_count < 1:
            raise ValueError('Esc 重试次数必须是大于 0 的整数。')
        if not math.isfinite(retry_interval) or retry_interval <= 0:
            raise ValueError('Esc 重试间隔必须是大于 0 的有限秒数。')
        for attempt in range(1, retry_count + 1):
            self.press('esc')
            sleep_operation(
                retry_interval, humanize=self.humanize is True,
                debug=getattr(self, 'debug', False) is True,
                label='esc_retry_interval',
            )
            try:
                self.wait_for_image('challenge_retry', '重新挑战本间.png', timeout=retry_interval)
            except ImageMatchTimeoutError:
                pass
            else:
                note(f'已确认 Esc 菜单（第 {attempt}/{retry_count} 次）。')
                return
            if attempt < retry_count:
                note(f'第 {attempt}/{retry_count} 次 Esc 后图片未匹配到「重新挑战本间」，将重试。')
        raise RuntimeError(
            f'连续发送 {retry_count} 次 Esc 后，仍未匹配到「重新挑战本间」图片；已停止，未更新本轮进度。'
        )

    def walk_forward(self, entry_delay, forward_duration):
        self.ensure_ready()
        pyinput.keyDown('w', _pause=False)
        try:
            deadline = time.monotonic() + forward_duration
            if entry_delay:
                sleep_operation(
                    entry_delay, humanize=self.humanize is True, skip_zero=True,
                    debug=getattr(self, 'debug', False) is True, label='entry_delay',
                )
            self.ensure_ready()
            pyinput.press('shift', _pause=False)
            sleep_operation(
                self.shift_tap_interval, humanize=self.humanize is True,
                debug=getattr(self, 'debug', False) is True, label='shift_tap_interval',
            )
            self.ensure_ready()
            pyinput.press('shift', _pause=False)
            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(remaining)
        finally:
            release_forward_key()

    def click(self, point, page_turn_interval=0.0):
        screen_point = self.position(point)
        pyinput.click(*screen_point, _pause=False)
        note(f'鼠标左键点击已发送：客户区={point}，屏幕={screen_point}')
        if page_turn_interval:
            sleep_operation(
                page_turn_interval, humanize=self.humanize is True, skip_zero=True,
                debug=getattr(self, 'debug', False) is True, label='page_turn_interval',
            )

    def click_challenge_button(self, region, expected_text):
        """Retry while the label is visible and confirm disappearance twice."""
        self.wait_for_text(region, expected_text)
        point = self.center(region)
        self.click(point)
        missing = False
        while True:
            time.sleep(self.ocr_poll_interval)
            if expected_text in self.read_region_text(region):
                missing = False
                self.click(point)
            elif missing:
                note(f'已确认「{expected_text}」消失。')
                return
            else:
                missing = True

    def scroll_down(self):
        # The game only routes wheel input to the pet list while the pointer is over it.
        import ctypes

        pet_list_center = self.position(self.center('pet_row_1'))
        target_x, target_y = int(pet_list_center[0]), int(pet_list_center[1])
        ctypes.set_last_error(0)
        moved = bool(calibration.user32.SetCursorPos(target_x, target_y))
        win32_error = ctypes.get_last_error() if not moved else 0
        time.sleep(0.05)
        actual = tuple(pyinput.position())
        if max(abs(actual[i] - pet_list_center[i]) for i in range(2)) > 5:
            pyinput.moveTo(target_x, target_y, _pause=False)
            time.sleep(0.05)
            actual = tuple(pyinput.position())
        if max(abs(actual[i] - pet_list_center[i]) for i in range(2)) > 5:
            raise RuntimeError(
                calibration.build_cursor_move_error(
                    pet_list_center, actual,
                    is_admin_process=calibration.is_admin(),
                    win32_error=win32_error,
                )
            )
        self.ensure_ready()
        scroll_pet_list(pyinput.scroll, self.pet_scroll_duration)
        sleep_operation(
            self.pet_scroll_down_delay, humanize=self.humanize is True,
            debug=getattr(self, 'debug', False) is True, label='pet_scroll_down_delay',
        )

    def switch_to_page(self, target_page, delay, current_page=None):
        if current_page is None:
            raise ValueError('切换宠物栏必须提供槽位操作时识别到的当前栏号。')
        if current_page == target_page:
            return
        arrow = 'pet_page_left_arrow' if current_page > target_page else 'pet_page_arrow'
        point = self.center(arrow)
        direction = -1 if current_page > target_page else 1
        for _ in range(abs(target_page - current_page)):
            self.click(point, page_turn_interval=delay)
            current_page += direction

    def slot_portrait(self, region):
        self.ensure_ready()
        left, top, right, bottom = self.regions[region]
        inset_x, inset_y = (right - left) // 5, (bottom - top) // 5
        image = calibration.capture_visible_client(self.hwnd)
        # Exclude the slot border, which can change when switching slots.
        box = (left + inset_x, top + inset_y, right - inset_x, bottom - inset_y)
        return np.asarray(image.crop(box).convert('RGB'), dtype=np.int16)

    def wait_for_slot_change(self, region, previous):
        deadline = time.monotonic() + self.ocr_wait_timeout
        while True:
            current = self.slot_portrait(region)
            difference = np.mean(np.abs(current - previous))
            if getattr(self, 'debug', False):
                logging.getLogger('select_pets').info(
                    'slot confirmation region=%s difference=%.2f threshold=12', region, difference,
                )
            if difference >= 12:
                if getattr(self, 'debug', False):
                    logging.getLogger('select_pets').info(
                        'slot confirmation region=%s changed difference=%.2f', region, difference,
                    )
                return
            if time.monotonic() >= deadline:
                raise RuntimeError('点击后未检测到槽位头像变化。')
            time.sleep(self.ocr_poll_interval)

    def slot_is_empty(self, region):
        """Return True when the slot portrait matches the unequipped reference image."""
        if not math.isfinite(self.image_match_confidence) or not 0 <= self.image_match_confidence <= 1:
            raise ValueError('图片匹配置信度必须在 0 到 1 之间。')
        template_path = IMAGE_ASSET_DIR / EMPTY_SLOT_TEMPLATE
        if not template_path.is_file():
            raise RuntimeError(f'找不到图片匹配素材：{template_path}')
        template = Image.open(template_path).convert('RGB')
        scale = self.size[0] / EMPTY_SLOT_TEMPLATE_WIDTH
        if scale != 1:
            template = template.resize(
                (max(1, round(template.width * scale)), max(1, round(template.height * scale))),
                Image.Resampling.LANCZOS,
            )
        self.ensure_ready()
        screenshot = calibration.capture_visible_client(self.hwnd)
        if screenshot.size != self.size:
            raise RuntimeError('游戏客户区分辨率改变，请停止操作并重新运行。')
        crop = image_search_crop(screenshot, self.regions[region], template.size)
        try:
            match = pag.locate(template, crop, confidence=self.image_match_confidence)
        except pag.ImageNotFoundException:
            match = None
        empty = match is not None
        crop_name = ''
        if getattr(self, 'debug', False):
            crop_name = self.save_slot_check_crop(region, crop, empty)
            logging.getLogger('select_pets').info(
                'empty slot check region=%s file=%s confidence=%.3f empty=%s match=%s crop=%s',
                region, EMPTY_SLOT_TEMPLATE, self.image_match_confidence, empty, match, crop_name,
            )
        return empty

    def save_slot_check_crop(self, region, crop, empty):
        """Save the slot image used by one empty-slot check beside the run log."""
        index = getattr(self, '_slot_check_index', 0) + 1
        self._slot_check_index = index
        state = 'empty' if empty else 'occupied'
        path = DEBUG_LOG_PATH.parent / f'empty_slot_{region}_{index:02d}_{state}.png'
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            crop.save(path)
        except OSError as error:
            logging.getLogger('select_pets').info(
                'empty slot crop save failed region=%s error=%s', region, error,
            )
            return ''
        return path.name


def ordered_task_names(records, progress, targets):
    result = []
    seen = set()
    for record in records:
        name = normalize(record['name'])
        if name in seen or name not in targets or progress.get(name, 0) >= GOAL:
            continue
        seen.add(name)
        result.append(name)
    return result


def choose_team_records(records, progress, targets, smart):
    """Pick up to three distinct tasks in scan order or by proximity to slot 1."""
    names = ordered_task_names(records, progress, targets)
    if not names:
        raise RuntimeError('初始化扫描顺序中没有未达标的宠物任务。')
    if not smart:
        return names[:3]
    anchor_count = progress.get(names[0], 0)
    remaining = sorted(names[1:], key=lambda name: abs(progress.get(name, 0) - anchor_count))
    return [names[0], *remaining[:2]]


def select_initialized_team(game, records, progress, chosen_names, delay, selection_delay,
                            coordinate_size=None):
    for slot, name in enumerate(chosen_names, start=1):
        record = next(record for record in records if normalize(record['name']) == name)
        # Enter slot replacement mode before changing pages. The slot may
        # already contain a pet (including one whose task has just completed);
        # selecting the new pet should replace it directly.
        slot_region = f'slot_{slot}'
        if getattr(game, 'debug', False):
            logging.getLogger('select_pets').info(
                'selection slot=%s name=%s target_page=%s row=%s column=%s',
                slot, name, record['page'], record['row'], record['column'],
            )
        game.click(game.center(slot_region))
        if selection_delay:
            sleep_operation(
                selection_delay, humanize=humanize_enabled(game), skip_zero=True,
                debug=getattr(game, 'debug', False) is True, label='selection_delay',
            )
        # The hut animation can lag behind the slot click, especially after
        # confirming a team change. Retry OCR instead of proceeding with an
        # empty/invalid page number and leaving the mouse idle.
        from pet_initializer import read_page_number
        deadline = time.monotonic() + game.ocr_wait_timeout
        current_page = None
        last_error = None
        while time.monotonic() < deadline:
            game.ensure_ready()
            image = calibration.capture_visible_client(game.hwnd)
            if image.size != game.size:
                raise RuntimeError('游戏客户区分辨率改变，请停止操作并重新运行。')
            try:
                current_page = read_page_number(image, game.regions['pet_page_number'], game.ocr_engine)
                if isinstance(current_page, int) and current_page >= 1:
                    break
            except (RuntimeError, ValueError, TypeError) as error:
                last_error = error
            current_page = None
            time.sleep(game.ocr_poll_interval)
        if current_page is None:
            detail = f'：{last_error}' if last_error else ''
            raise RuntimeError(f'点击 {slot} 号槽后，等待宠物小屋栏号识别超时{detail}。')
        if getattr(game, 'debug', False):
            logging.getLogger('select_pets').info('slot selection current page=%s', current_page)
        if getattr(game, 'debug', False):
            logging.getLogger('select_pets').info('selection slot=%s slot click sent', slot)
        if selection_delay:
            if getattr(game, 'debug', False):
                logging.getLogger('select_pets').info(
                    'selection slot=%s waiting %.3fs for pet hut to open', slot, selection_delay,
                )
            sleep_operation(
                selection_delay, humanize=humanize_enabled(game), skip_zero=True,
                debug=getattr(game, 'debug', False) is True, label='selection_delay',
            )
        game.switch_to_page(record['page'], delay, current_page=current_page)
        # Do not assume that the page-turn interval means the new page has
        # finished rendering. Confirm the target page before starting the
        # configured post-page refresh delay (especially before bottom scroll).
        game.confirm_page(record['page'], delay)
        if getattr(game, 'debug', False):
            logging.getLogger('select_pets').info(
                'selection slot=%s target page reached; waiting %.3fs before pet click',
                slot, selection_delay,
            )
        if selection_delay:
            sleep_operation(
                selection_delay, humanize=humanize_enabled(game), skip_zero=True,
                debug=getattr(game, 'debug', False) is True, label='selection_delay',
            )
        if record.get('viewport') == 'bottom':
            game.scroll_down()
        viewport = record.get('viewport', 'top')
        row, column = record.get('row'), record.get('column')
        if row is None or column is None:
            # Legacy schema-1 indices stored absolute client coordinates.
            point = (record['x'], record['y'])
            if coordinate_size is not None:
                point = calibration.scale_point(point, coordinate_size, game.size)
        else:
            region = f'pet_row_{row}'
            left, top, right, bottom = game.regions[region]
            if not (1 <= row <= 6 and 1 <= column <= COLUMNS):
                raise ValueError(f'宠物位置无效：{record}')
            point = (left + (2 * column - 1) * (right - left) // (2 * COLUMNS),
                     (top + bottom) // 2)
        try:
            previous = game.slot_portrait(slot_region)
            if getattr(game, 'debug', False):
                logging.getLogger('select_pets').info(
                    'selection slot=%s clicking pet client=%s coordinate_size=%s game_size=%s',
                    slot, point, coordinate_size, game.size,
                )
            game.click(point)
            game.wait_for_slot_change(slot_region, previous)
            if game.slot_is_empty(slot_region):
                note(f'{slot} 号槽仍是空槽，刚才点击卸下了「{name}」，正在重新装备')
                previous = game.slot_portrait(slot_region)
                game.click(point)
                game.wait_for_slot_change(slot_region, previous)
                if game.slot_is_empty(slot_region):
                    raise RuntimeError('再次点击后槽位仍是空槽。')
        except RuntimeError as error:
            raise RuntimeError(f'{slot} 号槽选择「{name}」失败（{record["page"]} 号小屋）：{error}') from error
        note(f'{slot} 号槽已装备「{name}」，任务进度 {progress.get(name, 0)}/{GOAL}')
    game.click_challenge_button('start_challenge', '开始挑战')
    note('挑战计时：开始挑战')


def release_forward_key():
    pyinput.keyUp('w', _pause=False)


def q_skill_loop(game, stop_event, repeat_interval=DEFAULT_CHALLENGE_DELAYS['q_repeat_interval']):
    while not stop_event.is_set():
        game.press('q')
        stop_event.wait(repeat_interval)


def run_challenges(game, records, chosen, targets, smart, page_turn_interval, coordinate_size,
                   *, entry_delay, forward_duration, selection_delay, slot_switch_delay,
                   interface_load_delay=DEFAULT_CHALLENGE_DELAYS['interface_load_delay'],
                   q_repeat_interval=DEFAULT_CHALLENGE_DELAYS['q_repeat_interval'],
                   esc_retry_count=DEFAULT_ESC_RETRY_COUNT,
                   esc_retry_interval=DEFAULT_CHALLENGE_DELAYS['esc_retry_interval']):
    game.wait_for_selection_screen()
    while True:
        select_initialized_team(
            game, records, game.progress, chosen, page_turn_interval, selection_delay, coordinate_size,
        )
        while True:
            note('等待「点击任意处关闭」…')
            game.click_challenge_button('challenge_dismiss', '点击任意处关闭')
            game.walk_forward(entry_delay, forward_duration)
            stop_q = threading.Event()
            q_errors = []

            def run_q_loop():
                try:
                    if not stop_q.wait(q_repeat_interval):
                        q_skill_loop(game, stop_q, q_repeat_interval)
                except BaseException as error:
                    q_errors.append(error)
                    stop_q.set()

            game.press('q')
            q_thread = threading.Thread(target=run_q_loop, name='q-skill-loop', daemon=True)
            q_thread.start()
            try:
                for slot in (2, 3):
                    sleep_operation(
                        slot_switch_delay, humanize=humanize_enabled(game),
                        debug=getattr(game, 'debug', False) is True, label='slot_switch_delay',
                    )
                    game.press(str(slot))
                sleep_operation(
                    slot_switch_delay, humanize=humanize_enabled(game),
                    debug=getattr(game, 'debug', False) is True, label='slot_switch_delay',
                )
            finally:
                stop_q.set()
                q_thread.join()
            if q_errors:
                raise q_errors[0]
            game.confirm_escape_menu(esc_retry_count, esc_retry_interval)
            if interface_load_delay:
                sleep_operation(
                    interface_load_delay, humanize=humanize_enabled(game), skip_zero=True,
                    debug=getattr(game, 'debug', False) is True, label='interface_load_delay',
                )

            updated = game.progress.copy()
            for name in chosen:
                updated[name] = min(GOAL, updated.get(name, 0) + 1)
            team_finished = all(updated[name] >= GOAL for name in chosen)
            save_progress(game.progress_path, updated)
            game.progress.update(updated)
            counts = '、'.join(f'{name} {updated[name]}/{GOAL}' for name in chosen)
            note(f'本轮进度已保存：{counts}')
            if team_finished:
                break
            game.click_region_center('challenge_retry')

        game.click_until_image(
            'challenge_edit_team', 'challenge_confirm_team', '确认.png',
            settle_delay=interface_load_delay,
        )
        game.click_until_image(
            'challenge_confirm_team', 'start_challenge', '开始挑战.png',
        )
        note('「开始挑战」图片已匹配，已确认选宠界面。')
        if not ordered_task_names(records, game.progress, targets):
            note('所有可匹配的宠物任务已完成。')
            return
        chosen = choose_team_records(records, game.progress, targets, smart)


def main():
    calibration.enable_dpi_awareness()

    parser = argparse.ArgumentParser(description='按宠物网格位置选宠并循环挑战，直到任务进度达标。')
    parser.add_argument('--regions', type=Path, default=calibration.CONFIG_PATH)
    parser.add_argument('--pet-data', '--progress', dest='pet_data', type=Path, default=PROGRESS_PATH)
    parser.add_argument('--target', action='append', default=[], help='保留的任务筛选选项。')
    parser.add_argument('--max-pages', type=int, default=20)
    parser.add_argument('--window-title', help='由 GUI 选择的游戏窗口标题。')
    parser.add_argument('--smart-match', action='store_true')
    parser.add_argument('--debug', action='store_true', help='在 ocr_debug 保存运行日志和 OCR 裁剪图。')
    parser.add_argument('--humanize', action='store_true', help='给操作等待加上随机偏移。')
    parser.add_argument('--page-turn-interval', '--delay', dest='page_turn_interval', type=float,
                        default=DEFAULT_PAGE_TURN_INTERVAL)
    parser.add_argument('--image-match-confidence', type=float,
                        default=DEFAULT_IMAGE_MATCH_CONFIDENCE)
    for key, default in DEFAULT_CHALLENGE_DELAYS.items():
        parser.add_argument('--' + key.replace('_', '-'), type=float, default=default)
    parser.add_argument('--esc-retry-count', type=int, default=DEFAULT_ESC_RETRY_COUNT)
    parser.add_argument('--run-dir', type=Path)
    args = parser.parse_args()
    try:
        initialize_user_data()
        configure_run(log_retention.resolve_run_dir('challenge', args.run_dir))
        DEBUG_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(
            filename=DEBUG_LOG_PATH, filemode='w', level=logging.INFO,
            format='%(asctime)s %(levelname)s %(message)s', encoding='utf-8',
            force=True,
        )
        logging.getLogger('select_pets').info('挑战脚本启动，参数=%s', vars(args))
        if args.max_pages < 1:
            raise ValueError('--max-pages 至少为 1。')
        if not math.isfinite(args.page_turn_interval) or args.page_turn_interval <= 0:
            raise ValueError('翻页时间必须为大于 0 的有限秒数。')
        challenge_delays = {key: getattr(args, key) for key in DEFAULT_CHALLENGE_DELAYS}
        if any(not valid_delay(key, seconds) for key, seconds in challenge_delays.items()):
            raise ValueError(DELAY_VALIDATION_MESSAGE)
        if args.esc_retry_count < 1:
            raise ValueError('--esc-retry-count 必须是大于 0 的整数。')
        if not math.isfinite(args.image_match_confidence) or not 0 <= args.image_match_confidence <= 1:
            raise ValueError('--image-match-confidence 必须在 0 到 1 之间。')
        title, _calibration_size, calibrated_regions = load_config(args.regions)
        missing = [label for name, label in calibration.CHALLENGE_REGIONS if name not in calibrated_regions]
        if missing:
            raise ValueError('请先在设置中标定挑战区域：' + '、'.join(missing))
        progress = load_progress(args.pet_data)
        note('正在加载 OCR 模型…')
        ocr_engine = get_ocr_engine()
        index = load_index(args.pet_data)
        if index['window']['title'] != title:
            raise ValueError('初始化索引与区域标定窗口不匹配，请重新初始化。')
        targets = {normalize(name) for name in args.target}
        valid_names = {normalize(record['name']) for record in index['records']}
        targets = targets.intersection(valid_names) if targets else valid_names
        target_order = {normalize(name): position for position, name in enumerate(args.target)}
        ordered_records = sorted(
            index['records'],
            key=lambda record: target_order.get(normalize(record['name']), len(target_order) + record['scan_order']),
        ) if target_order else index['records']
        chosen = choose_team_records(ordered_records, progress, targets, args.smart_match)
        selected_title = args.window_title or title
        selected = next(((candidate_hwnd, candidate_title)
                         for candidate_hwnd, candidate_title in calibration.list_windows()
                         if candidate_title == selected_title), None)
        if selected is None:
            raise RuntimeError(f'找不到所选游戏窗口「{selected_title}」。')
        hwnd = selected[0]
        if title != selected_title:
            raise RuntimeError(f'所选窗口「{selected_title}」与区域标定窗口「{title}」不一致。')
        note('正在将游戏窗口置于前台…')
        activation_base = challenge_delays.pop('window_activation_delay')
        activation_delay = operation_wait(activation_base, args.humanize)
        if args.humanize and args.debug:
            logging.getLogger('select_pets').info(
                'humanize wait label=window_activation_delay base=%.3f actual=%.3f',
                activation_base, activation_delay,
            )
        if not calibration.activate_window(hwnd, delay=activation_delay):
            raise RuntimeError('无法将游戏窗口置于前台；请检查窗口是否最小化、被覆盖或处于独占全屏。')
        try:
            size = calibration.validate_resolution(calibration.client_size(hwnd))
        except ValueError as error:
            raise RuntimeError(str(error)) from error
        if calibration.foreground_window() != hwnd:
            raise RuntimeError('游戏窗口置前后未能保持前台状态，已取消任务。')
        note('已确认游戏窗口在前台，正在读取客户区标定。')
        _title, _size, regions = load_config(args.regions, target_size=size)
        index_size = calibration.validate_resolution((
            index['window']['client_width'], index['window']['client_height']
        ))
        game = Game(hwnd, size, regions, ocr_engine, args.pet_data, progress)
        game.debug = args.debug
        game.humanize = args.humanize
        game.image_match_confidence = args.image_match_confidence
        game.pet_scroll_down_delay = challenge_delays.pop('pet_scroll_down_delay')
        game.pet_scroll_duration = challenge_delays.pop('pet_scroll_duration')
        game.shift_tap_interval = challenge_delays.pop('shift_tap_interval')
        game.ocr_poll_interval = challenge_delays.pop('ocr_poll_interval')
        game.ocr_wait_timeout = challenge_delays.pop('ocr_wait_timeout')
        run_challenges(
            game, ordered_records, chosen, targets, args.smart_match, args.page_turn_interval,
            index_size, esc_retry_count=args.esc_retry_count, **challenge_delays,
        )
        return 0
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError,
            pyinput.FailSafeException, KeyboardInterrupt) as error:
        message = f'已停止：{error or "用户中断"}'
        print(message, file=sys.stderr)
        logging.getLogger('select_pets').info('%s', message)
        return 1


if __name__ == '__main__':
    sys.exit(main())