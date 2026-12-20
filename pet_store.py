"""Schema-1 pet positions and local counts, independent of Tk, OCR and game input."""

import re
import time
from pathlib import Path

from pet_catalog import SPECIES, TASK_IDS
from user_data import PET_DATA_PATH, read_json, write_json


COLUMNS = 5
GOAL = 50
PREFIXES = re.compile(r'^(?:(?:异色|星彩))+')
STATUS_LOCKED = '未解锁图鉴'
STATUS_UNOWNED = '未拥有'
STATUS_OWNED = '已拥有'
STATUSES = (STATUS_LOCKED, STATUS_UNOWNED, STATUS_OWNED)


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
        if key not in TASK_IDS:
            raise ValueError(f'进度记录无效：{name}')
        progress[key] = max(progress.get(key, 0), count)
    return progress


def _is_catalog_store(data):
    return isinstance(data, dict) and (data.get('catalog_version') == 1 or isinstance(data.get('tasks'), list))


def _task_location(task):
    if task.get('page') is None or task.get('row') is None or task.get('column') is None:
        return None
    return task['page'], task['row'], task['column']


def task_status(task):
    """Classify one catalog task as locked, unowned, or owned."""
    if task.get('unlocked') is False:
        return STATUS_LOCKED
    if _task_location(task) is not None:
        return STATUS_OWNED
    return STATUS_UNOWNED


def _stamp_status(tasks):
    for task in tasks:
        task['status'] = task_status(task)
    return tasks


def _tasks_from_views(data):
    """Merge list fields into one catalog task row per fixed name."""
    progress = normalize_progress(data.get('progress', {}))
    unlocked = data.get('catalog_unlocked') or {}
    located = {}
    for record in data.get('records') or []:
        name = normalize(record.get('name', ''))
        if name in TASK_IDS and name not in located and _task_location(record) is not None:
            located[name] = record
    tasks = []
    for name, ids in TASK_IDS.items():
        task = {'name': name, 'ids': list(ids), 'progress': int(progress.get(name, 0))}
        if name in unlocked:
            task['unlocked'] = bool(unlocked[name])
        record = located.get(name)
        if record is not None:
            task.update({
                'id': record.get('id'),
                'page': record['page'],
                'row': record['row'],
                'column': record['column'],
                'viewport': record.get('viewport', 'top' if record['row'] <= 4 else 'bottom'),
                'scan_order': record.get('scan_order', len(located)),
            })
        tasks.append(task)
    return _stamp_status(tasks)


def _views_from_tasks(tasks):
    progress = {}
    unlocked = {}
    located = []
    for task in tasks:
        name = task['name']
        progress[name] = task['progress']
        if 'unlocked' in task:
            unlocked[name] = task['unlocked']
        if _task_location(task) is not None:
            located.append(task)
    located.sort(key=lambda task: (task.get('scan_order', 0), task['name']))
    records = []
    for order, task in enumerate(located):
        records.append({
            'id': task.get('id'),
            'name': task['name'],
            'page': task['page'],
            'row': task['row'],
            'column': task['column'],
            'viewport': task.get('viewport', 'top' if task['row'] <= 4 else 'bottom'),
            'scan_order': order,
        })
    views = {'progress': progress, 'records': records}
    if unlocked:
        views['catalog_unlocked'] = unlocked
    return views


def _catalog_disk_payload(data):
    if any(key in data for key in ('progress', 'records', 'catalog_unlocked')):
        tasks = _tasks_from_views(data)
    else:
        tasks = [dict(task) for task in data['tasks']]
    _stamp_status(tasks)
    payload = {
        'schema_version': 1,
        'catalog_version': 1,
        'initialized': bool(data.get('initialized')),
        'tasks': tasks,
    }
    for key in ('window', 'scan_order', 'scan_includes_empty_slots'):
        if key in data:
            payload[key] = data[key]
    return payload


def validate_pet_data(data):
    if not isinstance(data, dict) or data.get('schema_version') != 1:
        raise ValueError('宠物数据格式无效。')
    if isinstance(data.get('tasks'), list):
        names = []
        for task in data['tasks']:
            if not isinstance(task, dict) or task.get('name') not in TASK_IDS:
                raise ValueError('宠物数据格式无效。')
            if type(task.get('progress')) is not int or task['progress'] < 0:
                raise ValueError(f'进度记录无效：{task.get("name")}')
            if 'unlocked' in task and not isinstance(task['unlocked'], bool):
                raise ValueError('图鉴解锁状态无效。')
            if 'status' in task and task['status'] not in STATUSES:
                raise ValueError('图鉴任务状态无效。')
            if 'status' in task and task['status'] != task_status(task):
                raise ValueError('图鉴任务状态与解锁或位置不一致。')
            if _task_location(task) is not None and any(
                    type(task.get(field)) is not int for field in ('page', 'row', 'column')):
                raise ValueError('宠物位置无效。')
            names.append(task['name'])
        if len(names) != len(set(names)) or set(names) != set(TASK_IDS):
            raise ValueError('本地图鉴名单不完整，请检查任务文件。')
        return
    if data.get('catalog_version') == 1:
        if (not isinstance(data.get('records'), list)
                or not all(isinstance(record, dict) for record in data['records'])):
            raise ValueError('宠物数据格式无效。')
        normalize_progress(data.get('progress', {}))
        unlocked = data.get('catalog_unlocked')
        if unlocked is not None:
            if not isinstance(unlocked, dict) or set(unlocked) - set(TASK_IDS) or not all(
                    isinstance(value, bool) for value in unlocked.values()):
                raise ValueError('图鉴解锁状态无效。')
        return
    if (not isinstance(data.get('records'), list)
            or not all(isinstance(record, dict) for record in data['records'])):
        raise ValueError('宠物数据格式无效。')


def load_pet_data(path=PET_DATA_PATH):
    try:
        data = read_json(path)
    except FileNotFoundError:
        return {
            'schema_version': 1, 'catalog_version': 1, 'initialized': False,
            'records': [], 'progress': dict.fromkeys(TASK_IDS, 0),
        }
    validate_pet_data(data)
    if _is_catalog_store(data):
        if not isinstance(data.get('tasks'), list):
            data['tasks'] = _tasks_from_views(data)
        data.update(_views_from_tasks(data['tasks']))
    return data


def save_pet_data(path, data):
    validate_pet_data(data)
    if _is_catalog_store(data):
        payload = _catalog_disk_payload(data)
        validate_pet_data(payload)
        write_json(path, payload)
        return
    write_json(path, data)


def _fresh_catalog():
    return {
        'schema_version': 1, 'catalog_version': 1, 'initialized': False,
        'records': [], 'progress': dict.fromkeys(TASK_IDS, 0),
    }


def initialize_catalog(path=PET_DATA_PATH):
    """Install the complete fixed roster once. Never reset it on a normal restart."""
    if len(SPECIES) != 216 or len(TASK_IDS) != 214:
        raise ValueError('内置图鉴不完整。')
    try:
        raw = read_json(path)
    except FileNotFoundError:
        raw = None
    if raw is None or not _is_catalog_store(raw):
        save_pet_data(path, _fresh_catalog())
        for old in (path.parent / 'pet_progress.json', path.parent / 'ocr_debug' / 'pet_index.json'):
            old.unlink(missing_ok=True)
        return
    data = load_pet_data(path)
    if set(data['progress']) != set(TASK_IDS):
        raise ValueError('本地图鉴名单不完整，请检查任务文件。')
    missing_status = isinstance(raw.get('tasks'), list) and any(
        not isinstance(task, dict) or task.get('status') not in STATUSES for task in raw['tasks'])
    if (not isinstance(raw.get('tasks'), list)
            or any(key in raw for key in ('progress', 'records', 'catalog_unlocked'))
            or missing_status):
        save_pet_data(path, data)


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


def cleanup_drafts(path):
    """Clean abandoned scan files, leaving other active instances alone."""
    cutoff = time.time() - 86400
    pattern = re.compile(
        re.escape(path.stem) + r'(?:\.[0-9a-f]{32})?(?:\.catalog)?\.draft\.json(?:\.\w+\.tmp)?'
    )
    for item in path.parent.glob(f'{path.stem}*.draft.json*'):
        if pattern.fullmatch(item.name) and item.is_file() and item.stat().st_mtime < cutoff:
            item.unlink(missing_ok=True)


def save_scan_draft(path, title, size, records, scan_id=None):
    draft = _index_fields(title, size, records)
    _validate_index(draft)
    save_pet_data(scan_draft_path(path, scan_id), draft)


def apply_catalog_entry(path, entry):
    """Write one scanned catalog result immediately. Skip and error leave the row unchanged."""
    if entry.get('status') in {'skipped', 'error'}:
        return False
    commit_catalog_scan(path, [entry])
    return True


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
        if entry.get('status') in {'skipped', 'error'}:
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
        raise ValueError('没有可写入的图鉴进度。')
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
    unlocked = dict(data.get('catalog_unlocked') or {})
    for name in names:
        unlocked[name] = True
    data['catalog_unlocked'] = unlocked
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
    allowed_rows = {'top': range(1, 5), 'bottom': range(5, 7)}
    for order, record in enumerate(records):
        if record.get('scan_order') != order or not isinstance(record.get('name'), str):
            raise ValueError('宠物索引扫描顺序或名称无效。')
        if type(record.get('page')) is not int or record['page'] < 1:
            raise ValueError('宠物栏号无效。')
        if any(type(record.get(field)) is not int for field in ('row', 'column')):
            raise ValueError('宠物行号或列号无效。')
        viewport = record.get('viewport', 'top')
        row = record['row']
        if (not isinstance(viewport, str) or row not in allowed_rows.get(viewport, ())
                or not 1 <= record['column'] <= COLUMNS):
            raise ValueError('宠物行号或列号超出有效范围。')
