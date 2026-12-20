"""Ordered OCR initialization of pet names, client coordinates, and page numbers."""

from __future__ import annotations

import argparse
import logging
import math
import re
import sys
import time
import traceback
import uuid
from itertools import combinations
from pathlib import Path

import pydirectinput as pyinput
from PIL import Image, ImageOps

import log_retention
import ocr_region_check as calibration
from migration import initialize_user_data
from ocr_config import DEFAULT_PET_NAME_CONFIDENCE, load_pet_name_confidence
from pet_store import save_scan_draft
import select_pets
from user_data import INITIALIZATION_LOG, PET_DATA_PATH


INDEX_PATH = PET_DATA_PATH
LOG_PATH = INITIALIZATION_LOG
LOGGER = logging.getLogger('pet_initializer')


def configure_run(run_dir):
    global LOG_PATH
    LOG_PATH = Path(run_dir) / log_retention.log_name('warehouse')
    return LOG_PATH
PAGE_LIMIT = 200
DEFAULT_PAGES = 20
DEFAULT_RECOGNITION_DELAY = 0.8
DEFAULT_WINDOW_ACTIVATION_DELAY = 1.0


def read_page_number(image: Image.Image, box, ocr_engine, debug_dir: Path | None = None) -> int:
    x, y, right, bottom = box
    crop = image.crop((x, y, right, bottom)).convert('L')
    if debug_dir is not None:
        debug_dir.mkdir(parents=True, exist_ok=True)
        crop.save(debug_dir / 'page_number_raw.png')
        ImageOps.autocontrast(crop).save(debug_dir / 'page_number_autocontrast.png')
        enlarged = ImageOps.autocontrast(crop).resize(
            (max(1, crop.width * 4), max(1, crop.height * 4)), Image.Resampling.LANCZOS)
        ImageOps.expand(enlarged, border=8, fill=255).convert('RGB').save(
            debug_dir / 'page_number_ocr_input.png')
        LOGGER.info('宠物栏编号截图已保存：%s', debug_dir.resolve())
    results = []
    for candidate in (crop, ImageOps.autocontrast(crop)):
        result = select_pets.ocr_text(candidate, ocr_engine)
        text = result.get('text') or ''
        results.append(text)
        digits = re.findall(r'[0-9０-９]+', text)
        if len(digits) == 1:
            page = int(digits[0])
            if 1 <= page <= PAGE_LIMIT:
                return page
    raise RuntimeError(
        f'无法识别宠物栏编号，OCR结果={results!r}；请检查 {LOG_PATH}'
    )


def initialize(hwnd, title, size, regions, ocr_engine, recognition_delay=DEFAULT_RECOGNITION_DELAY,
               index_path=INDEX_PATH, emit=print, sleep=time.sleep,
               region_size=calibration.REFERENCE_SIZE, *,
               page_turn_interval=select_pets.DEFAULT_PAGE_TURN_INTERVAL, debug=False,
               pet_scroll_duration=select_pets.DEFAULT_PET_SCROLL_DURATION,
               min_confidence=DEFAULT_PET_NAME_CONFIDENCE, scan_id=None,
               max_pages=DEFAULT_PAGES):
    """Scan all configured slots, including empty pages; only publish a complete draft."""
    if type(max_pages) is not int or not 1 <= max_pages <= PAGE_LIMIT:
        raise ValueError(f'仓库栏数必须是 1～{PAGE_LIMIT} 的整数。')
    slice_dirs = ({'top': LOG_PATH.parent / 'top', 'bottom': LOG_PATH.parent / 'bottom'}
                  if debug else {})
    if debug:
        for directory in slice_dirs.values():
            directory.mkdir(parents=True, exist_ok=True)
            for old_slice in directory.glob('page_*_attempt_*_r*_c*.png'):
                old_slice.unlink()
    size = calibration.validate_resolution(tuple(size))
    regions = calibration.scale_regions(regions, region_size, size)
    missing = [key for key, _ in calibration.WAREHOUSE_REGIONS if key not in regions]
    if missing:
        raise ValueError('缺少仓库选区，请重新标定：' + '、'.join(missing))
    if not math.isfinite(recognition_delay) or recognition_delay < 0:
        raise ValueError('识别延迟必须为非负的有限秒数。')
    if not math.isfinite(page_turn_interval) or page_turn_interval < 0:
        raise ValueError('翻页间隔必须为非负的有限秒数。')
    if not math.isfinite(pet_scroll_duration) or not 0 <= pet_scroll_duration <= 10:
        raise ValueError('滚轮时间必须在 0 到 10 秒之间。')
    LOGGER.info('初始化翻页间隔（秒）=%s；统一识别延迟（秒）=%s',
                page_turn_interval, recognition_delay)
    LOGGER.info('宠物名称最低置信度=%s', min_confidence)

    def ensure_game():
        if calibration.foreground_window() != hwnd:
            raise RuntimeError('游戏窗口离开前台，初始化已停止。')
        if calibration.client_size(hwnd) != size:
            raise RuntimeError('游戏客户区尺寸改变，初始化已停止。')

    def click(region):
        ensure_game()
        client_point = select_pets.center(regions[region])
        screen_point = select_pets.client_to_screen(hwnd, client_point)
        pyinput.click(*screen_point, _pause=False)
        LOGGER.info('left click sent region=%s client=%s screen=%s', region, client_point, screen_point)

    def capture():
        ensure_game()
        image = calibration.capture_visible_client(hwnd)
        if image.size != size:
            raise RuntimeError(
                f'游戏截图尺寸 {image.width}×{image.height} 改变；'
                f'预期 {size[0]}×{size[1]}，初始化已停止。'
            )
        return image

    def recognize_rows(image, page, first_row, last_row, viewport):
        """Capture a viewport and recognize each separately calibrated name row."""
        all_pets = []
        for row_number in range(first_row, last_row + 1):
            region = f'pet_row_{row_number}'
            box = regions[region]
            on_label = None
            if debug:
                slice_dir = slice_dirs[viewport]
                LOGGER.info('page %s region=%s OCR start box=%s slices=%s',
                            page, region, box, slice_dir)

                def save_label(label, result, row=row_number, directory=slice_dir):
                    filename = f'page_{page:03d}_attempt_01_r{row:02d}_c{result["column"]:02d}.png'
                    label.save(directory / filename)
                    LOGGER.info('page %s region=%s row=%s column=%s raw_text=%r score=%.4f '
                                'accepted_name=%r rejection_reason=%s slice=%s',
                                page, region, row, result['column'], result['raw_text'],
                                result['score'], result['accepted_name'],
                                result['rejection_reason'], filename)
                on_label = save_label
            pets, _ = select_pets.read_pet_line(
                image, box, ocr_engine, on_label=on_label, row_number=row_number,
                min_confidence=min_confidence)
            all_pets.extend(pets)
        return all_pets

    def scroll_pet_list():
        """Scroll the pet list directly to its lower region."""
        import ctypes

        ensure_game()
        point = select_pets.client_to_screen(hwnd, select_pets.center(regions['pet_row_1']))
        target_x, target_y = int(point[0]), int(point[1])
        ctypes.set_last_error(0)
        moved = bool(calibration.user32.SetCursorPos(target_x, target_y))
        win32_error = ctypes.get_last_error() if not moved else 0
        sleep(0.05)
        actual = tuple(pyinput.position())
        if max(abs(actual[i] - point[i]) for i in range(2)) > 5:
            pyinput.moveTo(target_x, target_y, _pause=False)
            sleep(0.05)
            actual = tuple(pyinput.position())
        admin_flag = calibration.is_admin()
        LOGGER.info(
            'mouse move for scroll requested=%s actual=%s set_cursor_pos_ok=%s win32_error=%s is_admin=%s',
            point, actual, moved, win32_error, admin_flag,
        )
        if max(abs(actual[i] - point[i]) for i in range(2)) > 5:
            raise RuntimeError(
                calibration.build_cursor_move_error(
                    point, actual, is_admin_process=admin_flag, win32_error=win32_error,
                )
            )

        def scroll(amount):
            ensure_game()
            pyinput.scroll(amount)

        select_pets.scroll_pet_list(scroll, pet_scroll_duration, sleep=sleep)

    page_box = regions['pet_page_number']

    def checked_capture(expected=None):
        """Validate the actual label, never infer a page from changed pixels."""
        for attempt in range(3):
            if attempt:
                sleep(max(0.25, recognition_delay))
            image = capture()
            try:
                number = read_page_number(image, page_box, ocr_engine,
                                          debug_dir=LOG_PATH.parent if debug else None)
            except RuntimeError as error:
                message = str(error)
            else:
                if expected is None or number == expected:
                    return image, number
                message = f'应为 {expected} 号奇波小屋，实际识别为 {number} 号。'
            emit(f'栏号复核 {attempt + 1}/3：{message}')
        raise RuntimeError(f'{message} 连续复核失败，已停止；请检查栏数及标定。')

    def turn(current, direction):
        arrow = 'pet_page_arrow' if direction == 1 else 'pet_page_left_arrow'
        expected = current + direction
        click(arrow)
        sleep(page_turn_interval)
        return checked_capture(expected)[1]

    def scan_pet_rows(page, first_row, last_row, viewport):
        sleep(recognition_delay)
        image, _ = checked_capture(page)
        pets = recognize_rows(image, page, first_row, last_row, viewport)
        ensure_game()
        return pets

    emit('等待识别延迟后读取当前宠物栏编号…')
    # Read first: do not click left when already on page 1 (wrapping may jump to last).
    sleep(recognition_delay)
    _, page = checked_capture()
    emit(f'当前奇波小屋：{page}号；准备回到 1 号奇波小屋。')
    while page > 1:
        page = turn(page, -1)

    records = []

    def append_grid_records(page_number, pets, first_row, last_row, viewport):
        names = {(pet.row, pet.column): pet.name for pet in pets}
        for row in range(first_row, last_row + 1):
            for column in range(1, select_pets.COLUMNS + 1):
                records.append({
                    'id': uuid.uuid4().hex,
                    'name': names.get((row, column), ''),
                    'page': page_number,
                    'row': row,
                    'column': column,
                    'viewport': viewport,
                    'scan_order': len(records),
                })

    while True:
        emit(f'扫描第 {page}/{max_pages} 号奇波小屋，等待列表刷新后识别 1 至 4 行…')
        pets = scan_pet_rows(page, 1, 4, 'top')
        append_grid_records(page, pets, 1, 4, 'top')
        emit(f'{page}号奇波小屋上半区：识别 {len(pets)} 个宠物：' +
             '、'.join(pet.name for pet in pets))

        # Scroll down for rows 5-6. Changing pages resets the list to its top.
        scroll_pet_list()
        emit(f'{page}号奇波小屋已发出向下滚动，等待列表稳定后识别第 5 至 6 行…')
        bottom_pets = scan_pet_rows(page, 5, 6, 'bottom')
        append_grid_records(page, bottom_pets, 5, 6, 'bottom')
        emit(f'{page}号奇波小屋下方两行：识别 {len(bottom_pets)} 个宠物：' +
             '、'.join(pet.name for pet in bottom_pets))

        if page == max_pages:
            break
        page = turn(page, 1)

    if not any(record['name'] for record in records):
        raise RuntimeError('没有扫描到任何宠物记录；未保存初始化状态。')
    ensure_game()
    save_scan_draft(index_path, title, size, records, scan_id)
    emit(f'扫描完成：暂存 {len(records)} 格，等待确认导入仓库位置。')
    return records


def find_similar_names(records):
    """Keep related names together, starting with the closest pairs."""
    names = dict.fromkeys(
        name for record in records
        if (name := select_pets.normalize(record.get('name', '')))
    )
    matches = []
    for first, second in combinations(names, 2):
        distance = _similar_name_distance(first, second)
        if distance is not None:
            matches.append((distance, first, second))
    matches.sort(key=lambda match: match[0])

    return list(dict.fromkeys(name for _, first, second in matches for name in (first, second)))


def _similar_name_distance(first, second):
    if len(first) == len(second):
        if (len(first) == 3 and first[0] == second[0]
                and first[1] == first[2] and second[1] == second[2]
                and first[1] != second[1]
                and all(select_pets.CHINESE.fullmatch(char) for char in (first[0], first[1], second[1]))):
            return 2
        differences = [(a, b) for a, b in zip(first, second) if a != b]
        if len(differences) == 1 and all(select_pets.CHINESE.fullmatch(char) for char in differences[0]):
            return 1
        return None

    shorter, longer = sorted((first, second), key=len)
    if len(longer) == len(shorter) + 1 and any(
        select_pets.CHINESE.fullmatch(char) and longer[:index] + longer[index + 1:] == shorter
        for index, char in enumerate(longer)
    ):
        return 1
    return None


def main():
    calibration.enable_dpi_awareness()
    parser = argparse.ArgumentParser()
    parser.add_argument('--regions', type=Path, default=calibration.CONFIG_PATH)
    parser.add_argument('--page-turn-interval', type=float, default=select_pets.DEFAULT_PAGE_TURN_INTERVAL)
    parser.add_argument('--pet-scroll-duration', type=float,
                        default=select_pets.DEFAULT_PET_SCROLL_DURATION)
    parser.add_argument('--recognition-delay', type=float, default=DEFAULT_RECOGNITION_DELAY)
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
        configure_run(log_retention.resolve_run_dir('warehouse', args.run_dir))
    except (OSError, ValueError) as error:
        print(f'无法准备运行日志：{error}', file=sys.stderr)
        return 1
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=LOG_PATH, filemode='a', level=logging.INFO,
        format='%(asctime)s %(levelname)s %(message)s', encoding='utf-8',
        force=True,
    )
    logger = LOGGER
    logger.info('========== 初始化开始 =========')
    logger.info('python=%s args=%s', sys.executable, vars(args))

    def emit(message):
        logger.info('%s', message)
        print(message, flush=True)

    try:
        if any(not math.isfinite(value) or value < 0 for value in (
            args.window_activation_delay, args.page_turn_interval, args.recognition_delay,
        )):
            raise ValueError(select_pets.DELAY_VALIDATION_MESSAGE)
        title, calibration_size, raw_regions = select_pets.load_config(args.regions)
        logger.info('regions=%s calibration_size=%s', args.regions, calibration_size)
        target_title = args.window_title or title
        matches = [handle for handle, window_title in calibration.list_windows()
                   if window_title == target_title and (args.hwnd is None or handle == args.hwnd)]
        if len(matches) != 1 or target_title != title:
            raise RuntimeError(f'无法唯一确定与区域标定「{title}」匹配的游戏窗口，请刷新重选。')
        hwnd = matches[0]
        missing = [label for key, label in calibration.WAREHOUSE_REGIONS if key not in raw_regions]
        if missing:
            raise ValueError('请先标定仓库：' + '、'.join(missing))
        logger.info('selected hwnd=%s title=%s is_admin=%s', hwnd, target_title, calibration.is_admin())
        emit('正在激活游戏窗口…')
        calibration.activate_window(hwnd)
        if args.window_activation_delay:
            time.sleep(args.window_activation_delay)
        if calibration.foreground_window() != hwnd:
            raise RuntimeError('游戏窗口激活失败，请确认窗口未最小化且可置前。')
        emit('游戏窗口已激活，正在检查分辨率与 OCR 环境…')
        min_confidence = load_pet_name_confidence()
        ocr_engine = select_pets.get_ocr_engine()
        logger.info('ocr_engine=CnOCR')
        logger.info('initialized index currently exists=%s', INDEX_PATH.exists())
        size = calibration.validate_resolution(calibration.client_size(hwnd))
        logger.info(
            'game client resolution=%s; scaling calibration regions from %s',
            size, calibration_size,
        )
        emit(
            f'检测到游戏客户区分辨率 {size[0]}×{size[1]}，'
            f'正在按 {calibration_size[0]}×{calibration_size[1]} 标定尺寸比例调整扫描区域…'
        )
        index = initialize(
            hwnd, title, size, raw_regions, ocr_engine,
            emit=emit, region_size=calibration_size, scan_id=args.scan_id, max_pages=args.max_pages,
            recognition_delay=args.recognition_delay,
            min_confidence=min_confidence,
            page_turn_interval=args.page_turn_interval,
            pet_scroll_duration=args.pet_scroll_duration,
            debug=args.debug,
        )
        emit(f'已识别 {sum(bool(record["name"]) for record in index)} 个宠物，共扫描 {len(index)} 格。')
        logger.info('初始化成功 records=%s', len(index))
        return 0
    except (OSError, RuntimeError, ValueError, KeyError, TypeError,
            select_pets.subprocess.SubprocessError, pyinput.FailSafeException,
            KeyboardInterrupt) as error:
        logger.exception('初始化失败')
        print(f'初始化失败：{error or "用户中断"}', file=sys.stderr, flush=True)
        return 1
    except Exception:
        logger.exception('初始化遇到未处理异常')
        traceback_text = traceback.format_exc()
        print(f'初始化发生未处理异常：\n{traceback_text}', file=sys.stderr, flush=True)
        return 1


if __name__ == '__main__':
    sys.exit(main())