"""Schema-1 pet positions and local counts, independent of Tk, OCR and game input."""

import re
import time
from pathlib import Path

from pet_catalog import SPECIES, TASK_IDS
from user_data import PET_DATA_PATH, read_json, write_json


COLUMNS = 5
GOAL = 50
PREFIXES = re.compile(r'^(?:(?:异色|星彩))+')


def normalize(text):
    return PREFIXES.sub('', ''.join(text.split()).replace('・', '·'))


def normalize_progress(raw):
    if not isinstance(raw, dict):
        raise ValueError('进度文件应为宠物名称到已释放次数的 JSON 对象。')
    progress = {}
    for name, count in raw.items():
        if not isinstance(name, str) or type(count) is not int or count < 0 or not normalize(name):
            raise ValueError(f'进度记录无效：{name}')
        key = normalize(name)
        progress[key] = max(progress.get(key, 0), count)
    return progress


def validate_pet_data(data):
    if (not isinstance(data, dict) or data.get('schema_version') != 1
            or not isinstance(data.get('records'), list)
            or not all(isinstance(record, dict) for record in data['records'])):
        raise ValueError('宠物数据格式无效。')
    # Validate without rewriting keys, dropping unlocated tasks or capping counts.
    normalize_progress(data.get('progress', {}))
    unlocked = data.get('catalog_unlocked')
    if unlocked is not None:
        if not isinstance(unlocked, dict) or set(unlocked) - set(TASK_IDS) or not all(
                isinstance(value, bool) for value in unlocked.values()):
            raise ValueError('图鉴解锁状态无效。')


def load_pet_data(path=PET_DATA_PATH):
    try:
        data = read_json(path)
    except FileNotFoundError:
        return {'schema_version': 1, 'initialized': False, 'records': [], 'progress': {}}
    validate_pet_data(data)
    return data


def save_pet_data(path, data):
    validate_pet_data(data)
    write_json(path, data)


def initialize_catalog(path=PET_DATA_PATH):
    """Install the complete fixed roster once. Never reset it on a normal restart."""
    data = load_pet_data(path)
    if data.get('catalog_version') == 1:
        if set(data['progress']) != set(TASK_IDS):
            raise ValueError('本地图鉴名单不完整，请检查任务文件。')
        return
    if len(SPECIES) != 216 or len(TASK_IDS) != 214:
        raise ValueError('内置图鉴不完整，未替换旧数据。')
    # Publish the whole new roster before retiring obsolete split-format files.
    save_pet_data(path, {
        'schema_version': 1, 'catalog_version': 1, 'initialized': False,
        'records': [], 'progress': dict.fromkeys(TASK_IDS, 0),
    })
    for old in (path.parent / 'pet_progress.json', path.parent / 'ocr_debug' / 'pet_index.json'):
        old.unlink(missing_ok=True)


def load_progress(path=PET_DATA_PATH):
    return normalize_progress(load_pet_data(path).get('progress', {}))


def save_progress(path, progress):
    data = load_pet_data(path)
    data['progress'] = progress
    save_pet_data(path, data)


def _index_fields(title, size, records):
    return {
        'schema_version': 1,
        'initialized': True,
        'window': {'title': title, 'client_width': size[0], 'client_height': size[1]},
        'scan_order': True,
        'scan_includes_empty_slots': True,
        'records': records,
    }


def save_index(path: Path, title: str, size, records):
    payload = load_pet_data(path)
    payload.update(_index_fields(title, size, records))
    save_pet_data(path, payload)


def scan_draft_path(path, scan_id=None):
    path = Path(path)
    suffix = f'.{scan_id.hex}' if scan_id else ''
    return path.with_name(f'{path.stem}{suffix}.draft.json')


def catalog_draft_path(path, scan_id=None):
    path = Path(path)
    suffix = f'.{scan_id.hex}' if scan_id else ''
    return path.with_name(f'{path.stem}{suffix}.catalog.draft.json')


def cleanup_drafts(path):
    """Clean abandoned scan files, leaving other active instances alone."""
    cutoff = time.time() - 86400
    pattern = re.compile(re.escape(path.stem) + r'(?:\.[0-9a-f]{32})?\.draft\.json(?:\.\w+\.tmp)?')
    for item in path.parent.glob(f'{path.stem}*.draft.json*'):
        if pattern.fullmatch(item.name) and item.is_file() and item.stat().st_mtime < cutoff:
            item.unlink(missing_ok=True)


def save_scan_draft(path, title, size, records, scan_id=None):
    draft = _index_fields(title, size, records)
    _validate_index(draft)
    save_pet_data(scan_draft_path(path, scan_id), draft)


def save_catalog_draft(path, title, size, entries, scan_id=None):
    draft = {
        'schema_version': 1,
        'window': {'title': title, 'client_width': size[0], 'client_height': size[1]},
        'entries': entries,
    }
    _validate_catalog_entries(entries)
    write_json(catalog_draft_path(path, scan_id), draft)


def load_catalog_draft(path):
    data = read_json(path)
    if not isinstance(data, dict) or data.get('schema_version') != 1:
        raise ValueError('图鉴扫描草稿格式无效。')
    _validate_catalog_entries(data.get('entries'))
    return data


def commit_catalog_scan(path, entries):
    """Catalog OCR updates counts and unlock flags, never warehouse positions."""
    data = load_pet_data(path)
    if data.get('catalog_version') != 1 or set(data.get('progress', {})) != set(TASK_IDS):
        raise ValueError('请先完成图鉴初始化。')
    _validate_catalog_entries(entries)
    progress = dict(data['progress'])
    unlocked = dict(data.get('catalog_unlocked') or {})
    updated = 0
    for entry in entries:
        if entry.get('status') == 'skipped':
            continue
        name = entry['name']
        if entry['status'] == 'locked':
            progress[name] = 0
            unlocked[name] = False
            updated += 1
        elif entry['status'] == 'ok':
            progress[name] = entry['progress']
            unlocked[name] = True
            updated += 1
    if not updated:
        raise ValueError('草稿没有可写入的图鉴进度。')
    data['progress'] = progress
    data['catalog_unlocked'] = unlocked
    save_pet_data(path, data)
    return progress


def _validate_catalog_entries(entries):
    if not isinstance(entries, list) or not entries:
        raise ValueError('图鉴扫描草稿没有记录。')
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError('图鉴扫描记录无效。')
        number = entry.get('number')
        status = entry.get('status')
        if not isinstance(number, str) or number in seen:
            raise ValueError('图鉴扫描编号无效或重复。')
        seen.add(number)
        if status not in {'ok', 'locked', 'skipped', 'error'}:
            raise ValueError('图鉴扫描状态无效。')
        if status == 'skipped':
            continue
        name = entry.get('name')
        if name not in TASK_IDS:
            raise ValueError('图鉴扫描任务名无效。')
        if status == 'ok' and (type(entry.get('progress')) is not int or not 0 <= entry['progress'] <= GOAL):
            raise ValueError('图鉴扫描进度无效。')
        if status == 'locked' and entry.get('progress') != 0:
            raise ValueError('未解锁图鉴的进度必须为 0。')


def commit_scan(path, window, records):
    """Warehouse OCR can assign positions, never define tasks or edit counts."""
    data = load_pet_data(path)
    if data.get('catalog_version') != 1 or set(data.get('progress', {})) != set(TASK_IDS):
        raise ValueError('请先完成图鉴初始化。')
    ordered = []
    names, locations = set(), set()
    for record in records:
        name = normalize(record['name'])
        location = record['page'], record['row'], record['column']
        if not name or name not in TASK_IDS:
            continue
        if location in locations or name in names:
            raise ValueError('草稿中有重复位置或名称，请重新核对。')
        locations.add(location)
        names.add(name)
        ordered.append(dict(record, name=name, scan_order=len(ordered)))
    if not names:
        raise ValueError('草稿没有有效名称，不能清空仓库。')
    data.update(_index_fields(window['title'], (window['client_width'], window['client_height']), ordered))
    _validate_index(data)
    save_pet_data(path, data)
    return data['progress']


def load_index(path=PET_DATA_PATH):
    data = load_pet_data(path)
    _validate_index(data)
    return data


def _validate_index(data):
    if data.get('initialized') is not True:
        raise ValueError('宠物索引格式无效或尚未初始化。')
    records = data['records']
    if not records:
        raise ValueError('宠物索引没有扫描记录。')
    allowed_rows = {'top': range(1, 5), 'bottom': range(5, 7)}
    for order, record in enumerate(records):
        if record.get('scan_order') != order or not isinstance(record.get('name'), str):
            raise ValueError('宠物索引扫描顺序或名称无效。')
        if type(record.get('page')) is not int or record['page'] < 1:
            raise ValueError('宠物栏号无效。')
        if ('row' not in record and 'column' not in record
                and type(record.get('x')) is int and type(record.get('y')) is int):
            continue  # Older versions stored absolute client coordinates.
        if any(type(record.get(field)) is not int for field in ('row', 'column')):
            raise ValueError('宠物行号或列号无效。')
        viewport = record.get('viewport', 'top')
        row = record['row']
        if viewport == 'bottom' and row in (1, 2):
            row += 4  # Legacy rows relative to the scrolled viewport.
        if (not isinstance(viewport, str) or row not in allowed_rows.get(viewport, ())
                or not 1 <= record['column'] <= COLUMNS):
            raise ValueError('宠物行号或列号超出有效范围。')
        record['row'] = row


def rename_index_task(old_name: str, new_name: str, path=PET_DATA_PATH):
    data = load_index(path)
    old_key = normalize(old_name)
    new_key = normalize(new_name)
    for record in data['records']:
        if normalize(record['name']) == old_key:
            record['name'] = new_key
    save_pet_data(path, data)
