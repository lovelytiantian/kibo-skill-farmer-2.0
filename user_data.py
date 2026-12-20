"""Shared paths and atomic file I/O. Importing this module never writes files."""

import json
import os
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile


RESOURCE_DIR = Path(__file__).resolve().parent
# A frozen app may unpack resources into a temporary directory. Old installations
# live beside the executable, never in that temporary directory or the cwd.
LEGACY_DIR = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else RESOURCE_DIR


def user_directory():
    override = os.environ.get('KIBO_DATA_DIR')
    if override:
        path = Path(override).expanduser()
        if not path.is_absolute():
            raise ValueError('KIBO_DATA_DIR 必须是绝对路径。')
        return path.resolve()
    local = os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local'
    return Path(local) / 'KiboSkillFarmer'


USER_DIR = user_directory()
PET_DATA_PATH = USER_DIR / 'pet_data.json'
SETTINGS_PATH = USER_DIR / 'settings.json'
OCR_CONFIG_PATH = USER_DIR / 'config.yaml'
DEBUG_DIR = USER_DIR / 'ocr_debug'
REGIONS_PATH = DEBUG_DIR / 'regions.json'
CATALOG_REGIONS_PATH = DEBUG_DIR / 'catalog_regions.json'
INITIALIZATION_LOG = DEBUG_DIR / 'initialization.log'
CATALOG_SCAN_LOG = DEBUG_DIR / 'catalog_scan.log'
CHALLENGE_LOG = DEBUG_DIR / 'challenge.log'


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def write_bytes(path, content, *, replace=True):
    """Publish a complete file in the destination directory, or leave it intact."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = NamedTemporaryFile(dir=path.parent, prefix=path.name + '.', suffix='.tmp',
                                delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            temp.replace(path)
        elif os.name == 'nt':
            temp.rename(path)  # Windows rename fails if the destination exists.
        else:
            os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def write_json(path, data, *, replace=True):
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    write_bytes(path, text.encode('utf-8'), replace=replace)


def save_settings(settings, path=SETTINGS_PATH):
    """Write the current settings document; never overwrite unreadable settings."""
    try:
        existing = read_json(path)
    except FileNotFoundError:
        existing = None
    if existing is not None and not isinstance(existing, dict):
        raise ValueError(f'设置文件不是 JSON 对象：{path}')
    write_json(path, settings)
