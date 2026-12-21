"""Scan catalog pages and write each recognized task immediately."""

from __future__ import annotations

import argparse
import logging
import math
import sys
import time
import traceback
import uuid
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

import log_retention
import ocr_region_check as calibration
import select_pets
import user_data
from catalog_ocr import (
    SKIP_NUMBERS, catalog_number, cell_number_box, cell_portrait_box, grid_cells,
    is_locked_portrait, parse_progress_line, parse_task_panel, parse_task_texts,
    parse_title_stage, task_name_for_number,
)
from migration import initialize_user_data
from pet_store import PET_DATA_PATH, apply_catalog_entry

LOGGER = logging.getLogger('catalog_scan')
LOG_PATH = user_data.CATALOG_SCAN_LOG


def configure_run(run_dir):
    global LOG_PATH
    LOG_PATH = Path(run_dir) / log_retention.log_name('catalog')
    return LOG_PATH
DEFAULT_PAGES = 12
PAGE_LIMIT = 20
DEFAULT_RECOGNITION_DELAY = 2.0
DEFAULT_PAGE_TURN_INTERVAL = 2.0
DEFAULT_DETECT_RETRIES = 5
DEFAULT_MIN_CONFIDENCE = 0.5
DEFAULT_WINDOW_ACTIVATION_DELAY = 0.4
CATALOG_REGIONS = (
    ('catalog_grid', '框选：图鉴卡片网格（含 7×3 全部卡片）'),
    ('catalog_next_page', '框选：图鉴右翻页箭头'),
    ('catalog_overview_close', '框选：图鉴总览关闭按钮'),
    ('catalog_task_title', '框选：详情页第一条技能任务标题'),
    ('catalog_task_progress', '框选：详情页第一条技能任务进度'),
    ('catalog_detail_close', '框选：详情页关闭按钮'),
)
OVERVIEW_REGION_KEYS = frozenset({
    'catalog_grid', 'catalog_next_page', 'catalog_overview_close',
})
DETAIL_REGION_KEYS = frozenset({
    'catalog_task_title', 'catalog_task_progress', 'catalog_detail_close',
})


def load_catalog_config(path, target_size=None):
    return select_pets.load_config(path, target_size=target_size)


def missing_regions(regions):
    return [label for key, label in CATALOG_REGIONS if key not in regions]


def _title_ok(text):
    try:
        parse_title_stage(text)
    except ValueError:
        return False
    return True


def _progress_ok(text, title):
    try:
        parse_task_texts(title, text)
        parse_progress_line(text, stage=parse_title_stage(title))
    except ValueError:
        return False
    return True


def _progress_readable(text):
    try:
        parse_progress_line(text)
    except ValueError:
        return False
    return True


def _ocr_candidates(image, box, ocr_engine):
    crop = image.crop(box)
    candidates = []
    for reader in (select_pets.ocr_text, select_pets.ocr_cell):
        result = reader(crop, ocr_engine)
        text = str(result.get('text') or '').strip()
        score = float(result.get('score') or 0.0)
        if text:
            candidates.append((text, score))
    return candidates


def first_task_box(regions, size):
    """Search the first skill card, allowing the live detail page to sit lower than the preview."""
    title = regions['catalog_task_title']
    progress = regions['catalog_task_progress']
    pad_x = max(8, size[0] * 16 // 1920)
    pad_top = max(12, size[1] * 24 // 1080)
    pad_bottom = max(24, size[1] * 64 // 1080)
    left = max(0, min(title[0], progress[0]) - pad_x)
    top = max(0, min(title[1], progress[1]) - pad_top)
    right = min(size[0], max(title[2], progress[2]) + pad_x)
    bottom = min(size[1], max(title[3], progress[3]) + pad_bottom)
    return left, top, right, bottom


def _ocr_panel_lines(image, box, ocr_engine):
    crop = image.crop(box)
    gray = ImageOps.autocontrast(ImageOps.grayscale(crop))
    enlarged = gray.resize((max(1, gray.width * 2), max(1, gray.height * 2)), Image.Resampling.LANCZOS)
    padded = ImageOps.expand(enlarged, border=8, fill=255).convert('RGB')
    result = ocr_engine.ocr(np.asarray(padded, dtype=np.uint8))
    if isinstance(result, dict):
        result = result.get('res', result.get('results', []))
    lines = []
    if not isinstance(result, list):
        return lines
    for item in result:
        if not isinstance(item, dict):
            continue
        text = str(item.get('text') or '').strip()
        score = float(item.get('score') or 0.0)
        if not text:
            continue
        box_points = item.get('position')
        if box_points is None:
            box_points = item.get('box')
        center_y = 0.0
        if box_points is not None and len(box_points) > 0:
            try:
                center_y = sum(float(point[1]) for point in box_points) / len(box_points)
            except (TypeError, ValueError, IndexError):
                center_y = 0.0
        lines.append((center_y, text, score))
    lines.sort(key=lambda item: item[0])
    return lines


def read_first_skill_task(image, regions, ocr_engine, min_confidence):
    box = first_task_box(regions, image.size)
    lines = _ocr_panel_lines(image, box, ocr_engine)
    usable = [text for _y, text, score in lines if score >= min_confidence]
    if usable:
        try:
            progress, title, progress_text = parse_task_panel(usable)
            return title, progress_text, progress
        except ValueError:
            pass
    title = ''
    try:
        title, _ = _ocr_line(
            image, regions['catalog_task_title'], ocr_engine, min_confidence,
            accept=_title_ok,
        )
    except ValueError:
        title = ''
    if title:
        progress_text, _ = _ocr_line(
            image, regions['catalog_task_progress'], ocr_engine, min_confidence,
            accept=lambda text: _progress_ok(text, title),
        )
        return title, progress_text, parse_task_texts(title, progress_text)
    # The overview number already identifies the pet. A clear progress line is
    # enough when the detail title crop is misread.
    progress_text, _ = _ocr_line(
        image, regions['catalog_task_progress'], ocr_engine, min_confidence,
        accept=_progress_readable,
    )
    return title, progress_text, parse_progress_line(progress_text)


def _ocr_line(image, box, ocr_engine, min_confidence, accept=None):
    candidates = _ocr_candidates(image, box, ocr_engine)
    usable = [
        (text, score) for text, score in candidates
        if score >= min_confidence and (accept is None or accept(text))
    ]
    if usable:
        return max(usable, key=lambda item: item[1])
    readable = [
        (text, score) for text, score in candidates
        if score >= min_confidence
    ]
    if readable and accept is not None:
        preview, score = max(readable, key=lambda item: item[1])
        raise ValueError(f'文字识别结果无法解析：{preview} ({score:.2f})')
    preview = candidates[0][0] if candidates else '空'
    score = candidates[0][1] if candidates else 0.0
    raise ValueError(f'文字识别置信度不足：{preview} ({score:.2f})')


def scan_catalog(hwnd, title, size, regions, ocr_engine, *,
                 recognition_delay=DEFAULT_RECOGNITION_DELAY,
                 page_turn_interval=DEFAULT_PAGE_TURN_INTERVAL,
                 detect_retries=DEFAULT_DETECT_RETRIES,
                 min_confidence=DEFAULT_MIN_CONFIDENCE, max_pages=DEFAULT_PAGES, debug=False,
                 index_path=PET_DATA_PATH, scan_id=None, emit=print, sleep=time.sleep,
                 region_size=calibration.REFERENCE_SIZE,
                 capture=None, click=None):
    """Read every visible catalog card. Locked silhouettes stay closed."""
    if type(max_pages) is not int or not 1 <= max_pages <= PAGE_LIMIT:
        raise ValueError(f'图鉴页数必须是 1～{PAGE_LIMIT} 的整数。')
    if type(detect_retries) is not int or detect_retries < 1:
        raise ValueError('重试次数必须是大于等于 1 的整数。')
    size = calibration.validate_resolution(tuple(size))
    regions = calibration.scale_regions(regions, region_size, size)
    missing = missing_regions(regions)
    if missing:
        raise ValueError('缺少图鉴选区，请重新标定：' + '、'.join(missing))
    if not math.isfinite(recognition_delay) or recognition_delay < 0:
        raise ValueError('识别延迟必须为非负的有限秒数。')
    if not math.isfinite(page_turn_interval) or page_turn_interval < 0:
        raise ValueError('翻页间隔必须为非负的有限秒数。')

    debug_dir = LOG_PATH.parent / 'catalog' if debug else None
    if debug_dir is not None:
        debug_dir.mkdir(parents=True, exist_ok=True)

    def ensure_game():
        if capture is None and calibration.foreground_window() != hwnd:
            raise RuntimeError('游戏窗口离开前台，图鉴扫描已停止。')
        if capture is None and calibration.client_size(hwnd) != size:
            raise RuntimeError('游戏客户区尺寸改变，图鉴扫描已停止。')

    def grab():
        ensure_game()
        if capture is not None:
            return capture()
        image = calibration.capture_visible_client(hwnd)
        if image.size != size:
            raise RuntimeError(
                f'游戏截图尺寸 {image.width}×{image.height} 改变；'
                f'预期 {size[0]}×{size[1]}，图鉴扫描已停止。'
            )
        return image

    def tap(region):
        ensure_game()
        point = select_pets.center(regions[region])
        if click is not None:
            click(region, point)
            return
        screen_point = select_pets.client_to_screen(hwnd, point)
        select_pets.pyinput.click(*screen_point, _pause=False)
        LOGGER.info('left click sent region=%s client=%s screen=%s', region, point, screen_point)

    def tap_box(box):
        ensure_game()
        point = select_pets.center(box)
        if click is not None:
            click('card', point)
            return
        screen_point = select_pets.client_to_screen(hwnd, point)
        select_pets.pyinput.click(*screen_point, _pause=False)

    def read_overview(image, page):
        page_numbers = []
        cards = []
        for row, column, cell in grid_cells(regions['catalog_grid']):
            number_box = cell_number_box(cell)
            portrait_box = cell_portrait_box(cell)
            try:
                raw, score = _ocr_line(
                    image, number_box, ocr_engine, min_confidence,
                    accept=lambda text: catalog_number(text) is not None,
                )
                number = catalog_number(raw)
            except ValueError as error:
                LOGGER.info('page %s cell %s,%s number failed: %s', page, row, column, error)
                continue
            if number is None:
                LOGGER.info('page %s cell %s,%s invalid number %r', page, row, column, raw)
                continue
            page_numbers.append(number)
            cards.append((number, cell, portrait_box))
        return page_numbers, cards

    def retry_detect(label, detect):
        last_error = '未检测到'
        for attempt in range(1, detect_retries + 1):
            sleep(recognition_delay)
            try:
                result = detect(attempt)
            except ValueError as error:
                last_error = str(error)
                result = None
            if result is not None:
                return result
            if attempt < detect_retries:
                emit(f'{label}第 {attempt}/{detect_retries} 次未检测到，等待后重试…')
        raise RuntimeError(f'{label}连续 {detect_retries} 次未检测到：{last_error}')

    entries = []
    seen = set()
    previous_first = None
    for page in range(1, max_pages + 1):
        emit(f'扫描图鉴第 {page}/{max_pages} 页…')

        def detect_overview(attempt, page=page):
            image = grab()
            if debug_dir is not None:
                suffix = '' if attempt == 1 else f'_retry{attempt}'
                image.save(debug_dir / f'page_{page:02d}{suffix}.png')
            page_numbers, cards = read_overview(image, page)
            if not page_numbers:
                raise ValueError('当前画面没有识别到图鉴编号')
            return image, page_numbers, cards

        image, page_numbers, cards = retry_detect(f'图鉴第 {page} 页', detect_overview)
        for number, cell, portrait_box in cards:
            if number in seen:
                continue
            seen.add(number)
            name = task_name_for_number(number)
            if number in SKIP_NUMBERS:
                entries.append({'number': number, 'name': name, 'status': 'skipped'})
                emit(f'{number} 跳过')
                continue
            portrait = image.crop(portrait_box)
            if debug_dir is not None:
                portrait.save(debug_dir / f'page_{page:02d}_{number}.png')
            if is_locked_portrait(portrait):
                entry = {
                    'number': number, 'name': name, 'status': 'locked', 'progress': 0,
                }
                entries.append(entry)
                apply_catalog_entry(index_path, entry)
                emit(f'{number} {name} 未解锁')
                continue
            tap_box(cell)

            def detect_detail(attempt, number=number, name=name, page=page):
                detail = grab()
                if debug_dir is not None:
                    suffix = '' if attempt == 1 else f'_retry{attempt}'
                    detail.save(debug_dir / f'page_{page:02d}_{number}_detail{suffix}.png')
                return read_first_skill_task(detail, regions, ocr_engine, min_confidence)

            try:
                title, progress_text, progress = retry_detect(
                    f'{number} {name} 详情页', detect_detail)
            except RuntimeError:
                try:
                    tap('catalog_detail_close')
                except Exception:
                    LOGGER.exception('关闭图鉴详情页失败')
                raise
            entry = {
                'number': number, 'name': name, 'status': 'ok', 'progress': progress,
                'title': title, 'progress_text': progress_text,
            }
            entries.append(entry)
            apply_catalog_entry(index_path, entry)
            emit(f'{number} {name} {progress}')
            tap('catalog_detail_close')
            sleep(page_turn_interval)
        first = page_numbers[0]
        if previous_first is not None and first == previous_first:
            break
        previous_first = first
        if page == max_pages:
            break
        tap('catalog_next_page')
        sleep(page_turn_interval)

    written = sum(entry['status'] in {'ok', 'locked'} for entry in entries)
    if not written:
        raise RuntimeError('没有扫描到可写入的图鉴进度。')
    emit(f'图鉴扫描完成：已更新 {written} 条。')
    return entries


def main():
    calibration.enable_dpi_awareness()
    parser = argparse.ArgumentParser()
    parser.add_argument('--regions', type=Path, default=user_data.CATALOG_REGIONS_PATH)
    parser.add_argument('--page-turn-interval', type=float, default=DEFAULT_PAGE_TURN_INTERVAL)
    parser.add_argument('--recognition-delay', type=float, default=DEFAULT_RECOGNITION_DELAY)
    parser.add_argument('--detect-retries', type=int, default=DEFAULT_DETECT_RETRIES)
    parser.add_argument('--min-confidence', type=float, default=DEFAULT_MIN_CONFIDENCE)
    parser.add_argument('--window-activation-delay', type=float, default=DEFAULT_WINDOW_ACTIVATION_DELAY)
    parser.add_argument('--window-title')
    parser.add_argument('--hwnd', type=int)
    parser.add_argument('--scan-id', type=uuid.UUID)
    parser.add_argument('--max-pages', type=int, default=DEFAULT_PAGES)
    parser.add_argument('--debug', action='store_true')
    parser.add_argument('--run-dir', type=Path)
    args = parser.parse_args()
    try:
        initialize_user_data()
    except (OSError, ValueError) as error:
        print(f'无法迁移用户数据：{error}', file=sys.stderr)
        return 1
    try:
        configure_run(log_retention.resolve_run_dir('catalog', args.run_dir))
    except (OSError, ValueError) as error:
        print(f'无法准备运行日志：{error}', file=sys.stderr)
        return 1
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=LOG_PATH, filemode='a', level=logging.INFO,
        format='%(asctime)s %(levelname)s %(message)s', encoding='utf-8',
        force=True,
    )
    LOGGER.info('========== 图鉴扫描开始 ==========')
    LOGGER.info('python=%s args=%s', sys.executable, vars(args))

    def emit(message):
        LOGGER.info('%s', message)
        print(message, flush=True)

    try:
        if any(not math.isfinite(value) or value < 0 for value in (
            args.window_activation_delay, args.page_turn_interval, args.recognition_delay,
        )):
            raise ValueError(select_pets.DELAY_VALIDATION_MESSAGE)
        if args.detect_retries < 1:
            raise ValueError('重试次数必须是大于等于 1 的整数。')
        title, calibration_size, raw_regions = load_catalog_config(args.regions)
        target_title = args.window_title or title
        matches = [handle for handle, window_title in calibration.list_windows()
                   if window_title == target_title and (args.hwnd is None or handle == args.hwnd)]
        if len(matches) != 1 or target_title != title:
            raise RuntimeError(f'无法唯一确定与区域标定「{title}」匹配的游戏窗口，请刷新重选。')
        hwnd = matches[0]
        missing = missing_regions(raw_regions)
        if missing:
            raise ValueError('请先标定图鉴：' + '、'.join(missing))
        emit('正在激活游戏窗口…')
        calibration.activate_window(hwnd)
        if args.window_activation_delay:
            time.sleep(args.window_activation_delay)
        if calibration.foreground_window() != hwnd:
            raise RuntimeError('游戏窗口激活失败，请确认窗口未最小化且可置前。')
        min_confidence = float(args.min_confidence)
        if not math.isfinite(min_confidence) or not 0 <= min_confidence <= 1:
            raise ValueError('文字识别最低置信度必须在 0 到 1 之间。')
        ocr_engine = select_pets.get_ocr_engine()
        size = calibration.validate_resolution(calibration.client_size(hwnd))
        emit(
            f'检测到游戏客户区分辨率 {size[0]}×{size[1]}，'
            f'正在按 {calibration_size[0]}×{calibration_size[1]} 标定尺寸比例调整扫描区域…'
        )
        scan_catalog(
            hwnd, title, size, raw_regions, ocr_engine,
            recognition_delay=args.recognition_delay,
            page_turn_interval=args.page_turn_interval,
            detect_retries=args.detect_retries,
            min_confidence=min_confidence,
            max_pages=args.max_pages,
            debug=args.debug,
            scan_id=args.scan_id,
            emit=emit,
            region_size=calibration_size,
        )
        return 0
    except (OSError, RuntimeError, ValueError, KeyError, TypeError,
            select_pets.subprocess.SubprocessError, select_pets.pyinput.FailSafeException,
            KeyboardInterrupt) as error:
        LOGGER.exception('图鉴扫描失败')
        print(f'图鉴扫描失败：{error or "用户中断"}', file=sys.stderr, flush=True)
        return 1
    except Exception:
        LOGGER.exception('图鉴扫描遇到未处理异常')
        print(f'图鉴扫描发生未处理异常：\n{traceback.format_exc()}', file=sys.stderr, flush=True)
        return 1


if __name__ == '__main__':
    sys.exit(main())
