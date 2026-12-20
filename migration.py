"""One-time, copy-only import from the old installation (standard library only)."""

from pathlib import Path
from tempfile import mkdtemp

import pet_store
from user_data import LEGACY_DIR, USER_DIR, read_json, write_bytes, write_json


PROFILES = ('pet_data.json', 'settings.json', 'config.yaml', 'ocr_debug/regions.json')
OLD_INDEX = 'ocr_debug/pet_index.json'
OLD_PROGRESS = 'pet_progress.json'


def _backup(legacy, destination):
    names = list(PROFILES)
    if not (legacy / 'pet_data.json').exists():
        names.extend((OLD_INDEX, OLD_PROGRESS))
    backup = None
    for name in names:
        try:
            content = (legacy / name).read_bytes()
        except FileNotFoundError:
            continue
        if backup is None:
            parent = destination / 'backups'
            parent.mkdir(parents=True, exist_ok=True)
            backup = Path(mkdtemp(dir=parent, prefix='legacy-'))
        copy = backup / name
        write_bytes(copy, content, replace=False)
        if copy.read_bytes() != content:
            raise OSError(f'备份校验失败：{copy}')
    return backup


def _prepare(backup, destination):
    """Validate the snapshot before publishing any file. Never merge over user data."""
    pending = {}
    for name in PROFILES:
        source = backup / name
        if not source.exists() or (destination / name).exists():
            continue
        try:
            if name == 'pet_data.json':
                pet_store.load_pet_data(source)
            elif name.endswith('.json') and not isinstance(read_json(source), dict):
                raise ValueError('配置文件不是 JSON 对象。')
        except ValueError as error:
            raise ValueError(f'请检查旧版 {name}：{error}\n备份：{backup}') from error
        pending[name] = source.read_bytes()
    return pending


def initialize_user_data(legacy_dir=LEGACY_DIR, user_dir=USER_DIR):
    """Back up first, then publish missing files. Interrupted runs are safe to retry."""
    legacy = Path(legacy_dir).resolve()
    destination = Path(user_dir).resolve()
    if destination == legacy:
        raise ValueError('用户数据目录不能与原安装目录相同。')
    marker = destination / 'migration-v1.json'
    if marker.is_file():
        return
    backup = _backup(legacy, destination)
    if backup:
        pending = _prepare(backup, destination)
        pet_path = destination / 'pet_data.json'
        if not pet_path.exists() and ((backup / OLD_INDEX).exists() or (backup / OLD_PROGRESS).exists()):
            data = pet_store.load_pet_data(backup / OLD_INDEX)
            if (backup / OLD_PROGRESS).exists():
                data['progress'] = read_json(backup / OLD_PROGRESS)
            pet_store.validate_pet_data(data)
            write_json(pet_path, data, replace=False)
        for name, content in pending.items():
            if name == 'config.yaml':
                # Keep YAML byte-identical, including comments and relative model paths.
                origin = destination / 'config-origin.json'
                if not origin.exists():
                    write_json(origin, str(legacy), replace=False)
            write_bytes(destination / name, content, replace=False)
    write_json(marker, {'backup': str(backup) if backup else None}, replace=False)
