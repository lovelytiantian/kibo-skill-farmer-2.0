"""Keep the latest scan and challenge runs under the user debug directory."""

from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path

import user_data

KEEP_RUNS = 3
RUNS_DIR_NAME = 'runs'
KINDS = ('warehouse', 'catalog', 'challenge')
LOG_NAMES = {
    'warehouse': 'initialization.log',
    'catalog': 'catalog_scan.log',
    'challenge': 'challenge.log',
}
LEGACY_FILES = {
    'warehouse': (
        'initialization.log',
        'page_number_raw.png',
        'page_number_autocontrast.png',
        'page_number_ocr_input.png',
    ),
    'catalog': ('catalog_scan.log',),
    'challenge': ('challenge.log',),
}
LEGACY_DIRS = {
    'warehouse': ('top', 'bottom'),
    'catalog': ('catalog',),
    'challenge': (),
}


def debug_directory(path=None):
    return Path(path) if path is not None else user_data.DEBUG_DIR


def runs_root(debug_dir=None):
    return debug_directory(debug_dir) / RUNS_DIR_NAME


def kind_root(kind, debug_dir=None):
    if kind not in KINDS:
        raise ValueError(f'未知的日志类型：{kind}')
    return runs_root(debug_dir) / kind


def log_name(kind):
    if kind not in LOG_NAMES:
        raise ValueError(f'未知的日志类型：{kind}')
    return LOG_NAMES[kind]


def list_runs(kind, debug_dir=None):
    root = kind_root(kind, debug_dir)
    if not root.is_dir():
        return []
    return sorted(path for path in root.iterdir() if path.is_dir())


def latest_run(kind, debug_dir=None):
    runs = list_runs(kind, debug_dir)
    return runs[-1] if runs else None


def latest_log(kind, debug_dir=None):
    run = latest_run(kind, debug_dir)
    if run is not None:
        return run / log_name(kind)
    return debug_directory(debug_dir) / log_name(kind)


def prune(kind, debug_dir=None, keep=KEEP_RUNS):
    runs = list_runs(kind, debug_dir)
    extra = runs[:-keep] if keep else runs
    for path in extra:
        shutil.rmtree(path)


def _unique_run_dir(kind, debug_dir=None, when=None):
    root = kind_root(kind, debug_dir)
    root.mkdir(parents=True, exist_ok=True)
    stamp = (when or datetime.now()).strftime('%Y%m%d-%H%M%S-%f')
    candidate = root / stamp
    suffix = 2
    while candidate.exists():
        candidate = root / f'{stamp}-{suffix}'
        suffix += 1
    candidate.mkdir()
    return candidate


def _move_into(source, destination_dir):
    if not source.exists():
        return
    destination_dir.mkdir(parents=True, exist_ok=True)
    target = destination_dir / source.name
    if target.exists():
        if source.is_dir():
            shutil.rmtree(source)
        else:
            source.unlink()
        return
    shutil.move(str(source), str(target))


def migrate_legacy(debug_dir=None):
    """Move leftover flat logs and screenshots into one archived run per kind."""
    debug_dir = debug_directory(debug_dir)
    if not debug_dir.is_dir():
        return
    for kind in KINDS:
        files = [debug_dir / name for name in LEGACY_FILES[kind] if (debug_dir / name).exists()]
        dirs = [debug_dir / name for name in LEGACY_DIRS[kind] if (debug_dir / name).exists()]
        if not files and not dirs:
            continue
        run_dir = _unique_run_dir(kind, debug_dir)
        for path in files + dirs:
            _move_into(path, run_dir)


def begin_run(kind, debug_dir=None, when=None):
    migrate_legacy(debug_dir)
    run_dir = _unique_run_dir(kind, debug_dir, when=when)
    prune(kind, debug_dir)
    return run_dir


def resolve_run_dir(kind, run_dir=None, debug_dir=None):
    if run_dir is None:
        return begin_run(kind, debug_dir)
    run_dir = Path(run_dir)
    expected_parent = kind_root(kind, debug_dir).resolve()
    if run_dir.parent.resolve() != expected_parent:
        raise ValueError(f'日志目录必须位于 {expected_parent}')
    run_dir.mkdir(parents=True, exist_ok=True)
    prune(kind, debug_dir)
    return run_dir


def prepare(debug_dir=None):
    migrate_legacy(debug_dir)
    for kind in KINDS:
        prune(kind, debug_dir)
