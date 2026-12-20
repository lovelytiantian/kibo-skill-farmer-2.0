"""One-time, copy-only import of OCR and calibration files (standard library only)."""

from pathlib import Path
from tempfile import mkdtemp

from user_data import LEGACY_DIR, USER_DIR, read_json, write_bytes, write_json


PROFILES = ('config.yaml', 'ocr_debug/regions.json')


def _backup(legacy, destination):
    backup = None
    for name in PROFILES:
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
            if name.endswith('.json') and not isinstance(read_json(source), dict):
                raise ValueError('配置文件不是 JSON 对象。')
        except ValueError as error:
            raise ValueError(f'请检查 {name}：{error}\n备份：{backup}') from error
        pending[name] = source.read_bytes()
    return pending


def initialize_user_data(legacy_dir=LEGACY_DIR, user_dir=USER_DIR):
    """Back up first, then publish missing OCR and calibration files."""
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
        for name, content in pending.items():
            if name == 'config.yaml':
                # Keep YAML byte-identical, including comments and relative model paths.
                origin = destination / 'config-origin.json'
                if not origin.exists():
                    write_json(origin, str(legacy), replace=False)
            write_bytes(destination / name, content, replace=False)
    write_json(marker, {'backup': str(backup) if backup else None}, replace=False)
