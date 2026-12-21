"""Desktop task manager for pet skill-count tasks."""

from __future__ import annotations

import ctypes
import json
import math
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import uuid
from pathlib import Path
from tkinter import messagebox, ttk

import select_pets
import ocr_config
import ocr_region_check as calibration
import catalog_scan
import log_retention
import pet_initializer
import pet_store
import user_data
import warehouse_ui
from pet_catalog import TASK_IDS


PROGRESS_PATH = user_data.PET_DATA_PATH
RUNNER_PATH = Path(__file__).resolve().with_name('select_pets.py')
INITIALIZATION_LOG_PATH = user_data.INITIALIZATION_LOG
DEFAULT_STOP_HOTKEY = 'Ctrl+C'
PREVIEW_TITLE = '预览界面，请确保您的游戏界面与预览界面一致，然后点击截图按钮！'
EMPTY_NAME = '(空)'
GRID_ROWS = 6
GRID_COLUMNS = pet_store.COLUMNS
MASCOT_NAMES = ('mascot.png', 'mascot_smile.png', 'mascot_fairy.png', 'mascot_laugh.png')
MASCOT_WIDTH = 360
MAIN_CONTENT_WIDTH = 880


def mascot_paths():
    folder = user_data.RESOURCE_DIR / 'src'
    return [folder / name for name in MASCOT_NAMES if (folder / name).is_file()]


def choose_mascot_path():
    paths = mascot_paths()
    return random.choice(paths) if paths else None


def _record_location(record):
    if record is None:
        return None
    row = record.get('row')
    if row is None:
        return None
    return record.get('page'), row, record.get('column')


def _location_text(location):
    if location is None:
        return ''
    return f'{location[0]}号{location[1]}行{location[2]}列'


def _task_status(name, location, catalog_unlocked):
    return pet_store.task_status({
        'unlocked': catalog_unlocked.get(name),
        'page': None if location is None else location[0],
        'row': None if location is None else location[1],
        'column': None if location is None else location[2],
    })


def _matches_search(name, search):
    if not search:
        return True
    if search in select_pets.normalize(name):
        return True
    needle = search.upper()
    return any(needle in number.upper() for number in TASK_IDS[name])


def _select_all_tree_rows(tree):
    rows = tree.get_children()
    if rows:
        tree.selection_set(rows)
        tree.focus(rows[0])
        tree.see(rows[0])
    return 'break'


def _format_location_input(location):
    return ','.join(str(value) for value in location)


def _preview_records(data):
    records = [dict(record) for record in data['records']]
    if data.get('scan_includes_empty_slots'):
        return records
    positions = _position_map(records)
    for house in sorted({location[0] for location in positions}):
        for row in range(1, GRID_ROWS + 1):
            for column in range(1, GRID_COLUMNS + 1):
                if (house, row, column) in positions:
                    continue
                records.append({'id': uuid.uuid4().hex, 'name': '', 'page': house,
                                'row': row, 'column': column,
                                'viewport': 'top' if row <= 4 else 'bottom',
                                'scan_order': len(records)})
    return records


def _first_named_records(records):
    seen_names = set()
    unique = []
    for record in records:
        name = select_pets.normalize(record['name'])
        if name and name in seen_names:
            continue
        if name:
            seen_names.add(name)
        unique.append(dict(record, name=name))
    return unique


def _position_map(records):
    return {_record_location(record): record for record in records if _record_location(record)}
_HOTKEY_MODIFIERS = {
    'ctrl': (0x11,),
    'alt': (0x12,),
    'shift': (0x10,),
    'win': (0x5B, 0x5C),
}
_HOTKEY_KEYS = {
    'escape': 0x1B, 'esc': 0x1B, 'space': 0x20, 'tab': 0x09,
    'enter': 0x0D, 'backspace': 0x08, 'delete': 0x2E, 'insert': 0x2D,
    'home': 0x24, 'end': 0x23, 'pageup': 0x21, 'pagedown': 0x22,
    'up': 0x26, 'down': 0x28, 'left': 0x25, 'right': 0x27,
}


def _parse_hotkey(shortcut):
    """Parse a global shortcut such as Ctrl+Alt+F12 into modifiers and a VK."""
    if not isinstance(shortcut, str):
        raise ValueError('快捷键必须是 Ctrl+Alt+F12 这样的组合键。')
    parts = [part.strip().casefold() for part in shortcut.split('+')]
    if len(parts) < 2 or any(not part for part in parts):
        raise ValueError('快捷键必须包含至少一个修饰键和一个主键，例如 Ctrl+Alt+F12。')
    aliases = {'control': 'ctrl', 'windows': 'win', 'cmd': 'win'}
    parts = [aliases.get(part, part) for part in parts]
    modifiers = parts[:-1]
    if any(modifier not in _HOTKEY_MODIFIERS for modifier in modifiers):
        raise ValueError('修饰键仅支持 Ctrl、Alt、Shift 和 Win。')
    if len(set(modifiers)) != len(modifiers):
        raise ValueError('快捷键中不能重复填写修饰键。')

    key = parts[-1]
    if len(key) == 1 and key.isascii() and key.isalnum():
        key_code = ord(key.upper())
    elif key.startswith('f') and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        key_code = 0x6F + int(key[1:])
    else:
        key_code = _HOTKEY_KEYS.get(key)
    if key_code is None:
        raise ValueError('主键请使用字母、数字、F1-F24、Esc、Space、方向键等常用按键。')
    return tuple(modifiers), key_code


def _hotkey_is_pressed(shortcut, key_state):
    """Return whether all modifiers and the main key are currently held."""
    modifiers, key_code = _parse_hotkey(shortcut)
    for modifier in modifiers:
        codes = _HOTKEY_MODIFIERS[modifier]
        if not any(key_state(code) & 0x8000 for code in codes):
            return False
    return bool(key_state(key_code) & 0x8000)


def _preview_rect_edges(rect):
    """Return integer (left, top, right, bottom) from supported config formats."""
    if isinstance(rect, dict):
        left, top = rect['left'], rect['top']
        if 'width' in rect and 'height' in rect:
            right = float(left) + float(rect['width'])
            bottom = float(top) + float(rect['height'])
        else:
            right, bottom = rect['right'], rect['bottom']
        values = (left, top, right, bottom)
    elif isinstance(rect, (tuple, list)) and len(rect) == 4:
        values = rect
    else:
        raise ValueError('区域坐标不是有效的四边矩形')
    edges = tuple(int(round(float(value))) for value in values)
    left, top, right, bottom = edges
    if right <= left or bottom <= top:
        raise ValueError('区域宽高必须大于零')
    return edges


def _scale_rect(rect, source_size, target_size):
    """Scale a preview-format or client-space rectangle between 16:9 sizes."""
    edges = _preview_rect_edges(rect)
    return calibration.scale_regions({'region': edges}, source_size, target_size)['region']


def _rect_dict(edges):
    left, top, right, bottom = _preview_rect_edges(edges)
    return {'left': left, 'top': top, 'width': right - left, 'height': bottom - top}


class TaskManager:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title('kibo-skill-farmer 2.0')
        self.root.geometry(f'{MAIN_CONTENT_WIDTH + MASCOT_WIDTH + 40}x1200')
        self.root.minsize(MAIN_CONTENT_WIDTH + MASCOT_WIDTH, 1100)
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.progress: dict[str, int] = {}
        self.editing_name: str | None = None
        self.editing_names: list[str] = []
        self.editing_location = None
        self.editing_slot = False
        self._suspend_editor_events = False
        self.loaded_ok = False
        self.processes: list[tuple[int, str]] = []
        self.process: subprocess.Popen | None = None
        self.current_log_path: Path | None = None
        self._stop_hotkey_was_pressed = False
        self._stop_requested = False
        self._forced_stop_requested = False
        self.messages: queue.Queue = queue.Queue()
        self.name_var = tk.StringVar()
        self.count_var = tk.StringVar(value='0')
        self.house_var = tk.StringVar(value='')
        self.row_var = tk.StringVar(value='')
        self.column_var = tk.StringVar(value='')
        self.editor_status_var = tk.StringVar(value='')
        self.search_var = tk.StringVar()
        self.sort_var = tk.StringVar(value='图鉴顺序')
        self.descending_var = tk.BooleanVar(value=False)
        self.hide_completed_var = tk.BooleanVar(value=False)
        self.hide_unowned_var = tk.BooleanVar(value=False)
        self.status_var = tk.StringVar(value='就绪')
        self.smart_match_var = tk.BooleanVar(value=False)
        self.settings = self.load_settings()
        self.scan_id = None
        self.preview = None
        self.has_warehouse = False
        self.index_valid = False
        self._build_ui()
        self._load_tasks()
        self.refresh_processes()
        self.root.after(300, self.poll_messages)
        self.root.after(50, self.poll_stop_hotkey)

    def _build_ui(self):
        outer = ttk.Frame(self.root, padding=14)
        self.outer = outer
        outer.pack(fill='both', expand=True)
        outer.columnconfigure(0, weight=0)
        outer.columnconfigure(1, weight=1)
        outer.rowconfigure(2, weight=1)
        self._build_mascot(outer)

        # 自上而下按玩家的操作顺序排列：选窗口 -> 图鉴标定 -> 任务列表 -> 仓库标定 -> 手动编辑 -> 脚本运行。
        section_font = tkfont.nametofont('TkDefaultFont').copy()
        section_font.configure(weight='bold')
        self._section_title_font = section_font
        ttk.Style(self.root).configure('MainSection.TLabelframe.Label', font=section_font)
        hint_font = tkfont.nametofont('TkDefaultFont').copy()
        hint_font.configure(size=max(8, int(hint_font.cget('size')) - 1))
        self._hint_font = hint_font
        game_frame = ttk.LabelFrame(outer, text='1. 游戏进程/窗口选择', padding=10,
                                    style='MainSection.TLabelframe')
        self.game_frame = game_frame
        game_frame.grid(row=0, column=1, sticky='ew', pady=(0, 8))
        game_frame.columnconfigure(0, weight=1)
        self.window_combo = ttk.Combobox(game_frame, state='readonly')
        self.window_combo.grid(row=0, column=0, sticky='ew', padx=(0, 8))
        self.window_combo.bind('<<ComboboxSelected>>', lambda _event: self.check_initialized())
        ttk.Button(game_frame, text='刷新', command=self.refresh_processes).grid(row=0, column=1)

        catalog_frame = ttk.LabelFrame(outer, text='2. 图鉴标定与数据扫描', padding=(10, 6),
                                       style='MainSection.TLabelframe')
        self.catalog_frame = catalog_frame
        catalog_frame.grid(row=1, column=1, sticky='ew', pady=(0, 8))
        self.catalog_calibrate_button = ttk.Button(
            catalog_frame, text='图鉴区域标定', command=lambda: self.open_catalog_calibration())
        self.catalog_calibrate_button.grid(row=0, column=0, padx=(0, 6))
        self.catalog_scan_settings_button = ttk.Button(
            catalog_frame, text='图鉴数据扫描设置', command=lambda: self.open_catalog_scan_settings())
        self.catalog_scan_settings_button.grid(row=0, column=1, padx=6)
        self.catalog_scan_button = ttk.Button(
            catalog_frame, text='图鉴数据扫描', command=lambda: self.scan_catalog())
        self.catalog_scan_button.grid(row=0, column=2, padx=6)
        self.catalog_status_var = tk.StringVar(value='图鉴进度为本地累计次数，扫描时即时写入列表。')
        ttk.Label(catalog_frame, textvariable=self.catalog_status_var).grid(
            row=0, column=3, padx=(12, 0), sticky='w')

        list_frame = ttk.LabelFrame(outer, text='3. 图鉴-仓库-任务 数据列表', padding=8,
                                    style='MainSection.TLabelframe')
        self.list_frame = list_frame
        list_frame.grid(row=2, column=1, sticky='nsew', pady=(0, 8))
        list_frame.columnconfigure(0, weight=1)
        list_frame.rowconfigure(1, weight=1)

        create_frame = ttk.LabelFrame(outer, text='图鉴数据手动编辑', padding=10)
        self.create_frame = create_frame
        create_frame.grid(row=4, column=1, sticky='ew', pady=(0, 8))
        create_frame.columnconfigure(1, weight=1)
        ttk.Label(create_frame, text='宠物名称').grid(row=0, column=0, sticky='w', padx=(0, 8), pady=4)
        name_entry = ttk.Entry(create_frame, textvariable=self.name_var, state='readonly')
        self.name_entry = name_entry
        name_entry.grid(row=0, column=1, sticky='ew', pady=4)
        ttk.Label(create_frame, text='任务进度').grid(row=1, column=0, sticky='w', padx=(0, 8), pady=4)
        count_entry = ttk.Entry(create_frame, textvariable=self.count_var, width=8)
        self.count_entry = count_entry
        count_entry.grid(row=1, column=1, sticky='w', pady=4)
        self.count_suffix_label = ttk.Label(create_frame, text='次')
        self.count_suffix_label.grid(row=1, column=1, sticky='w', padx=(76, 0), pady=4)
        self.multi_edit_hint = ttk.Label(create_frame, text='')
        self.multi_edit_hint.grid(row=1, column=1, sticky='w', padx=(104, 0), pady=4)
        ttk.Label(create_frame, text='状态').grid(row=2, column=0, sticky='w', padx=(0, 8), pady=4)
        self.status_combo = ttk.Combobox(
            create_frame, textvariable=self.editor_status_var, state='disabled',
            values=pet_store.STATUSES, width=12)
        self.status_combo.grid(row=2, column=1, sticky='w', pady=4)
        self.status_combo.bind('<<ComboboxSelected>>', lambda _event: self.on_editor_status_changed())
        ttk.Label(create_frame, text='位置').grid(row=3, column=0, sticky='w', padx=(0, 8), pady=4)
        self.position_controls = ttk.Frame(create_frame)
        self.position_controls.grid(row=3, column=1, sticky='w', pady=4)
        self.house_combo = ttk.Combobox(self.position_controls, textvariable=self.house_var,
                                        values=('无', *range(1, self.settings['max_pages'] + 1)), width=4)
        self.house_combo.pack(side='left')
        ttk.Label(self.position_controls, text='号').pack(side='left')
        self.row_combo = ttk.Combobox(self.position_controls, textvariable=self.row_var,
                                      values=('无', *range(1, GRID_ROWS + 1)), width=3)
        self.row_combo.pack(side='left')
        ttk.Label(self.position_controls, text='行').pack(side='left')
        self.column_combo = ttk.Combobox(self.position_controls, textvariable=self.column_var,
                                         values=('无', *range(1, GRID_COLUMNS + 1)), width=3)
        self.column_combo.pack(side='left')
        ttk.Label(self.position_controls, text='列').pack(side='left')
        self.new_task_button = ttk.Button(
            create_frame, text='保存', command=self.create_task, state='disabled', width=9)
        self.new_task_button.grid(row=0, column=2, rowspan=4, padx=(12, 0), sticky='ns')
        name_entry.bind('<Return>', lambda _event: self.create_task())
        count_entry.bind('<Return>', lambda _event: self.create_task())
        self.name_var.trace_add('write', self.on_editor_changed)
        self.count_var.trace_add('write', self.on_editor_changed)
        for variable in (self.house_var, self.row_var, self.column_var):
            variable.trace_add('write', lambda *_args: self._update_new_task_button())

        controls = ttk.Frame(list_frame)
        controls.grid(row=0, column=0, columnspan=2, sticky='ew', pady=(0, 6))
        ttk.Label(controls, text='搜索').grid(row=0, column=0, padx=(0, 6))
        self.search_entry = ttk.Entry(controls, textvariable=self.search_var, width=10)
        self.search_entry.grid(row=0, column=1, padx=(0, 6))
        self.search_var.trace_add('write', lambda *_args: self.refresh_tasks())
        ttk.Label(controls, text='排序').grid(row=0, column=2, padx=(0, 6))
        sort_combo = ttk.Combobox(controls, textvariable=self.sort_var, state='readonly',
                                  values=('图鉴顺序', '宠物名称', '任务进度', '状态', '位置'), width=10)
        sort_combo.grid(row=0, column=3, padx=(0, 4))
        sort_combo.bind('<<ComboboxSelected>>', lambda _event: self.set_sort(self.sort_var.get()))
        self.hide_completed_check = ttk.Checkbutton(
            controls, text='隐藏完成', variable=self.hide_completed_var,
            command=self.refresh_tasks)
        self.hide_completed_check.grid(row=0, column=4, padx=(0, 4))
        self.hide_unowned_check = ttk.Checkbutton(
            controls, text='隐藏未拥有', variable=self.hide_unowned_var,
            command=self.refresh_tasks)
        self.hide_unowned_check.grid(row=0, column=5, padx=(0, 4))
        self.descending_check = ttk.Checkbutton(controls, text='降序', variable=self.descending_var,
                                                command=self.refresh_tasks)
        self.descending_check.grid(row=0, column=6)

        self.tree = ttk.Treeview(list_frame, columns=('name', 'number', 'status', 'position', 'count'),
                                 show='headings',
                                 displaycolumns=('number', 'name', 'status', 'position', 'count'),
                                 selectmode='extended', height=20)
        self.tree.heading('number', text='图鉴编号', command=lambda: self.set_sort('图鉴顺序'))
        self.tree.column('number', anchor='center', width=100)
        self.tree.heading('name', text='宠物名称', command=lambda: self.set_sort('宠物名称'))
        self.tree.heading('status', text='状态', command=lambda: self.set_sort('状态'))
        self.tree.heading('position', text='位置', command=lambda: self.set_sort('位置'))
        self.tree.heading('count', text='本地累计次数', command=lambda: self.set_sort('任务进度'))
        self.tree.column('name', anchor='w', width=220)
        self.tree.column('status', anchor='center', width=100)
        self.tree.column('position', anchor='center', width=120)
        self.tree.column('count', anchor='center', width=100)
        scrollbar = ttk.Scrollbar(list_frame, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.grid(row=1, column=0, sticky='nsew')
        scrollbar.grid(row=1, column=1, sticky='ns')
        unowned_font = tkfont.nametofont('TkDefaultFont').copy()
        unowned_font.configure(weight='bold')
        self._unowned_font = unowned_font
        self.tree.tag_configure('unowned', font=unowned_font)
        self.tree.tag_configure('locked', font=unowned_font)
        self.tree.bind('<<TreeviewSelect>>', self.on_task_selected)
        self.tree.bind('<Control-a>', lambda _event: _select_all_tree_rows(self.tree))
        self.tree.bind('<Control-A>', lambda _event: _select_all_tree_rows(self.tree))
        self.tree.bind('<Button-1>', self.on_tree_click, add='+')
        self.root.bind_all('<Button-1>', self.on_global_click, add='+')
        self.tree.bind('<MouseWheel>', self.on_mousewheel)
        self.tree.bind('<Button-4>', lambda _event: self.tree.yview_scroll(-1, 'units'))
        self.tree.bind('<Button-5>', lambda _event: self.tree.yview_scroll(1, 'units'))

        warehouse_frame = ttk.LabelFrame(outer, text='4. 仓库标定与数据扫描', padding=(10, 6),
                                         style='MainSection.TLabelframe')
        self.warehouse_frame = warehouse_frame
        warehouse_frame.grid(row=3, column=1, sticky='ew', pady=(0, 8))
        warehouse_frame.columnconfigure(3, weight=1)
        self.warehouse_hint = ttk.Label(
            warehouse_frame,
            text='第一次使用请点击“仓库区域标定”，以示意图为准，作为脚本开始运行的界面！',
            foreground='#808080', font=self._hint_font)
        self.warehouse_hint.grid(row=0, column=0, columnspan=4, sticky='w', pady=(0, 4))
        self.warehouse_calibrate_button = ttk.Button(
            warehouse_frame, text='仓库区域标定', command=self.open_warehouse_calibration)
        self.warehouse_calibrate_button.grid(row=1, column=0, padx=(0, 6))
        self.warehouse_scan_settings_button = ttk.Button(
            warehouse_frame, text='仓库数据扫描设置', command=self.open_warehouse_scan_settings)
        self.warehouse_scan_settings_button.grid(row=1, column=1, padx=6)
        self.warehouse_scan_button = ttk.Button(
            warehouse_frame, text='仓库数据扫描', command=lambda: self.initialize())
        self.warehouse_scan_button.grid(row=1, column=2, padx=6)
        self.init_status_var = tk.StringVar(value='仓库未初始化')
        ttk.Label(warehouse_frame, textvariable=self.init_status_var).grid(row=1, column=3, sticky='e')

        script_frame = ttk.LabelFrame(outer, text='5. 脚本运行', padding=(10, 6),
                                      style='MainSection.TLabelframe')
        self.script_frame = script_frame
        script_frame.grid(row=5, column=1, sticky='ew', pady=(0, 8))
        script_frame.columnconfigure(3, weight=1)
        self.script_hint = ttk.Label(
            script_frame,
            text='第一次使用请根据本机性能，设置脚本的延迟时间。默认时间做了低性能机型适配，所以效率可能较低',
            foreground='#808080', font=self._hint_font)
        self.script_hint.grid(row=0, column=0, columnspan=5, sticky='w', pady=(0, 4))
        self.script_settings_button = ttk.Button(
            script_frame, text='设置脚本', command=self.open_script_settings)
        self.script_settings_button.grid(row=1, column=0, padx=(0, 6))
        self.start_button = ttk.Button(script_frame, text='开始脚本', command=self.start_task)
        self.start_button.grid(row=1, column=1, padx=6)
        self.start_button.configure(state='disabled')
        self.exit_button = ttk.Button(script_frame, text='停止脚本', command=self.stop_task, state='disabled')
        self.exit_button.grid(row=1, column=2, padx=6)
        self.smart_button = ttk.Checkbutton(script_frame, text='智能匹配', variable=self.smart_match_var)
        self.smart_button.grid(row=1, column=4, sticky='e')
        self.eta_var = tk.StringVar(value='预计完成所有任务时间: 正在计算')
        self.eta_label = ttk.Label(script_frame, textvariable=self.eta_var)
        self.eta_label.grid(row=2, column=0, columnspan=5, sticky='w', pady=(4, 0))
        self._challenge_started_at = None
        self._challenge_cycle_seconds = None
        self._eta_deadline = None
        self.root.after(1000, self._tick_eta)

        bottom = ttk.Frame(outer)
        bottom.grid(row=6, column=1, sticky='ew')
        bottom.columnconfigure(0, weight=1)
        status_bg = ttk.Style(self.root).lookup('TFrame', 'background') or self.root.cget('bg')
        self.status_label = tk.Label(
            bottom, textvariable=self.status_var, wraplength=560, justify='left',
            anchor='nw', height=6, bg=status_bg)
        self._status_fg = self.status_label.cget('foreground')
        self.status_label.grid(row=0, column=0, sticky='ew')
        self.status_label.bind('<Configure>', self._fit_status_wrap)
        self.set_sort(self.sort_var.get())
        self.check_initialized()
        self.root.update_idletasks()
        fitted_height = min(self.root.winfo_reqheight(), self.root.winfo_screenheight() - 90)
        fitted_width = MAIN_CONTENT_WIDTH + (MASCOT_WIDTH + 24 if self._mascot_image is not None else 0)
        self.root.geometry(f'{fitted_width}x{fitted_height}')
        self.root.minsize(fitted_width - 120, fitted_height)
        self._fit_mascot()

    def _build_mascot(self, outer):
        self._mascot_image = None
        self._mascot_photo = None
        self.mascot_frame = ttk.Frame(outer, width=MASCOT_WIDTH)
        self.mascot_label = tk.Label(self.mascot_frame, bd=0, highlightthickness=0)
        path = choose_mascot_path()
        if path is None:
            return
        try:
            self._mascot_image = calibration.Image.open(path).convert('RGBA')
        except OSError:
            return
        self.mascot_frame.grid(row=0, column=0, rowspan=7, sticky='nsw', padx=(0, 12))
        self.mascot_frame.grid_propagate(False)
        self.mascot_label.pack(expand=True)
        self.mascot_frame.bind('<Configure>', self._fit_mascot)

    def _fit_mascot(self, _event=None):
        if self._mascot_image is None:
            return
        height = max(self.mascot_frame.winfo_height(), 1)
        image = self._mascot_image.copy()
        image.thumbnail((MASCOT_WIDTH, height), calibration.Image.Resampling.LANCZOS)
        photo = calibration.ImageTk.PhotoImage(image)
        if self._mascot_photo is not None and photo.width() == self._mascot_photo.width() and photo.height() == self._mascot_photo.height():
            return
        self._mascot_photo = photo
        self.mascot_label.configure(image=photo, bg=self.root.cget('bg'))

    def _fit_status_wrap(self, event):
        wraplength = max(event.width - 8, 200)
        if int(self.status_label.cget('wraplength')) != wraplength:
            self.status_label.configure(wraplength=wraplength)

    def factory_settings(self):
        return {
            'recognition_delay': pet_initializer.DEFAULT_RECOGNITION_DELAY,
            'max_pages': pet_initializer.DEFAULT_PAGES,
            'catalog_max_pages': catalog_scan.DEFAULT_PAGES,
            'catalog_recognition_delay': catalog_scan.DEFAULT_RECOGNITION_DELAY,
            'catalog_page_turn_interval': catalog_scan.DEFAULT_PAGE_TURN_INTERVAL,
            'catalog_detect_retries': catalog_scan.DEFAULT_DETECT_RETRIES,
            'catalog_min_confidence': catalog_scan.DEFAULT_MIN_CONFIDENCE,
            'init_page_turn_interval': select_pets.DEFAULT_PAGE_TURN_INTERVAL,
            'page_turn_interval': select_pets.DEFAULT_PAGE_TURN_INTERVAL,
            'window_activation_delay': pet_initializer.DEFAULT_WINDOW_ACTIVATION_DELAY,
            'capture_settle_delay': calibration.DEFAULT_CAPTURE_SETTLE_DELAY,
            **select_pets.DEFAULT_CHALLENGE_DELAYS,
            'esc_retry_count': select_pets.DEFAULT_ESC_RETRY_COUNT,
            'image_match_confidence': select_pets.DEFAULT_IMAGE_MATCH_CONFIDENCE,
            'debug': True,
            'humanize': False,
            'stop_hotkey': DEFAULT_STOP_HOTKEY,
        }

    def load_settings(self):
        defaults = self.factory_settings()
        try:
            data = user_data.read_json(user_data.SETTINGS_PATH)
            if not isinstance(data, dict):
                raise ValueError
            data.setdefault('init_page_turn_interval', data.get(
                'page_turn_interval', defaults['init_page_turn_interval']))
            data.setdefault('catalog_recognition_delay', defaults['catalog_recognition_delay'])
            data.setdefault('catalog_page_turn_interval', defaults['catalog_page_turn_interval'])
            data.setdefault('catalog_detect_retries', defaults['catalog_detect_retries'])
            data.setdefault('catalog_min_confidence', defaults['catalog_min_confidence'])
            image_match_confidence = float(data.get(
                'image_match_confidence', defaults['image_match_confidence']))
            if (not math.isfinite(image_match_confidence)
                    or not 0 <= image_match_confidence <= 1):
                raise ValueError
            delays = {
                key: float(data.get(key, defaults[key]))
                for key in defaults if key not in (
                    'stop_hotkey', 'debug', 'humanize', 'esc_retry_count', 'image_match_confidence',
                    'max_pages', 'catalog_max_pages', 'catalog_detect_retries',
                    'catalog_recognition_delay', 'catalog_page_turn_interval',
                    'catalog_min_confidence')
            }
            if any(not select_pets.valid_delay(key, delay) for key, delay in delays.items()):
                raise ValueError
            catalog_delays = {
                key: float(data.get(key, defaults[key]))
                for key in ('catalog_recognition_delay', 'catalog_page_turn_interval')
            }
            if any(not math.isfinite(delay) or delay < 0 for delay in catalog_delays.values()):
                raise ValueError
            delays.update(catalog_delays)
            esc_retry_count = data.get('esc_retry_count', defaults['esc_retry_count'])
            max_pages = data.get('max_pages', defaults['max_pages'])
            if type(max_pages) is not int or not 1 <= max_pages <= pet_initializer.PAGE_LIMIT:
                max_pages = defaults['max_pages']
            catalog_max_pages = data.get('catalog_max_pages', defaults['catalog_max_pages'])
            if (type(catalog_max_pages) is not int
                    or not 1 <= catalog_max_pages <= catalog_scan.PAGE_LIMIT):
                catalog_max_pages = defaults['catalog_max_pages']
            catalog_detect_retries = data.get(
                'catalog_detect_retries', defaults['catalog_detect_retries'])
            if type(catalog_detect_retries) is not int or catalog_detect_retries < 1:
                catalog_detect_retries = defaults['catalog_detect_retries']
            catalog_min_confidence = float(data.get(
                'catalog_min_confidence', defaults['catalog_min_confidence']))
            if (not math.isfinite(catalog_min_confidence)
                    or not 0 <= catalog_min_confidence <= 1):
                catalog_min_confidence = defaults['catalog_min_confidence']
            if type(esc_retry_count) is not int or esc_retry_count < 1:
                raise ValueError
            stop_hotkey = data.get('stop_hotkey', defaults['stop_hotkey'])
            _parse_hotkey(stop_hotkey)
            debug = data.get('debug', defaults['debug'])
            if not isinstance(debug, bool):
                raise ValueError
            humanize = data.get('humanize', defaults['humanize'])
            if not isinstance(humanize, bool):
                raise ValueError
            return {
                **defaults, **delays, 'esc_retry_count': esc_retry_count, 'max_pages': max_pages,
                'catalog_max_pages': catalog_max_pages,
                'catalog_detect_retries': catalog_detect_retries,
                'catalog_min_confidence': catalog_min_confidence,
                'debug': debug, 'humanize': humanize, 'stop_hotkey': stop_hotkey,
                'image_match_confidence': image_match_confidence,
            }
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return defaults

    def check_initialized(self):
        self.has_warehouse = False
        try:
            data = pet_store.load_index(PROGRESS_PATH)
            self.has_warehouse = True
            selected = self.selected_window()
            located = sum(bool(record['name']) for record in data['records'])
            matches = selected is not None and data['window']['title'] == selected[1]
            self.index_valid = matches and located > 0
            self.init_status_var.set(f'已定位 {located}/{len(TASK_IDS)} 个任务' if matches else '当前窗口与仓库不匹配')
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            self.index_valid = False
            self.init_status_var.set('仓库未初始化')
        self.start_button.configure(state='normal' if self.index_valid and self.process is None else 'disabled')

    def open_region_editor(self, *, dialog_title='仓库区域标定', config_path=None,
                           region_definitions=None, preview_path=None, save_callback=None,
                           preview_groups=None):
        """Original calibration window: saved regions on the left, game screenshot on the right."""
        if self.process is not None or self.preview is not None:
            return
        self.ensure_game_window()
        config_path = Path(config_path or calibration.CONFIG_PATH)
        region_definitions = region_definitions or (calibration.REGIONS + calibration.CHALLENGE_REGIONS)
        preview_path = Path(preview_path or (user_data.RESOURCE_DIR / 'src' / 'calibration_preview.png'))
        save_callback = save_callback or warehouse_ui.save_regions
        region_dialog = tk.Toplevel(self.root)
        region_dialog.withdraw()
        region_dialog.title(dialog_title)
        region_dialog.transient(self.root)
        screen_width = region_dialog.winfo_screenwidth()
        screen_height = region_dialog.winfo_screenheight()
        region_dialog.geometry(f'{min(screen_width - 40, 2480)}x{min(screen_height - 80, 1200)}')
        region_dialog.minsize(min(1200, screen_width - 40), min(800, screen_height - 80))
        editor_shell = ttk.Frame(region_dialog)
        editor_shell.pack(fill='both', expand=True)
        editor_scroll = ttk.Scrollbar(editor_shell, orient='vertical')
        editor_scroll.pack(side='right', fill='y')
        editor_canvas = tk.Canvas(editor_shell, highlightthickness=0, yscrollcommand=editor_scroll.set)
        editor_canvas.pack(side='left', fill='both', expand=True)
        editor_scroll.configure(command=editor_canvas.yview)
        editor_content = ttk.Frame(editor_canvas, padding=10)
        editor_content_id = editor_canvas.create_window((0, 0), window=editor_content, anchor='nw')
        editor_content.bind(
            '<Configure>',
            lambda _event: editor_canvas.configure(scrollregion=editor_canvas.bbox('all')),
        )
        editor_canvas.bind(
            '<Configure>',
            lambda event: editor_canvas.itemconfigure(
                editor_content_id, width=event.width,
                height=max(event.height, editor_content.winfo_reqheight()),
            ),
        )
        region_frame = ttk.LabelFrame(editor_content, text='游戏截图区域', padding=8)
        region_frame.grid(row=0, column=0, sticky='nsew')
        editor_content.columnconfigure(0, weight=1)
        editor_content.rowconfigure(0, weight=1)
        region_frame.columnconfigure(0, weight=0)
        region_frame.columnconfigure(1, weight=1)
        region_frame.rowconfigure(0, weight=1)
        region_frame.columnconfigure(0, weight=0)
        region_frame.columnconfigure(1, weight=1)
        region_frame.rowconfigure(0, weight=1)
        left_frame = ttk.Frame(region_frame)
        left_frame.grid(row=0, column=0, sticky='nsew')
        left_frame.columnconfigure(0, weight=1)
        screenshot_frame = ttk.Frame(region_frame)
        screenshot_frame.grid(row=0, column=1, sticky='nsew')
        screenshot_frame.columnconfigure(0, weight=1)
        screenshot_frame.rowconfigure(1, weight=1)
        preview_title = tk.Label(screenshot_frame, text=PREVIEW_TITLE, fg='red', anchor='w')
        preview_title.grid(row=0, column=0, columnspan=3, sticky='ew', pady=(0, 6))
        screenshot = tk.Canvas(screenshot_frame, background='#55585e', highlightthickness=0,
                               width=1920, height=1080)
        screenshot.grid(row=1, column=0, sticky='nsew')
        preview_prompt = ttk.Label(
            screenshot_frame,
            text='这是默认预览。点击“截取游戏画面”后，右侧会换成你的游戏截图。',
            anchor='w',
        )
        preview_prompt.grid(row=2, column=0, columnspan=3, sticky='ew', pady=(6, 0))
        preview_scroll = ttk.Scrollbar(screenshot_frame, orient='vertical', command=screenshot.yview)
        preview_scroll.grid(row=1, column=2, sticky='ns')
        screenshot.configure(yscrollcommand=preview_scroll.set)
        screenshot_image = {'photo': None, 'image': None, 'zoom': 1.0,
                            'display_size': (1, 1), 'start': None, 'live': False}
        preview_choice = {'path': preview_path}
        operation_frame = ttk.Frame(screenshot_frame)
        operation_frame.grid(row=1, column=1, sticky='ns', padx=8)
        active_edit = {'key': None, 'original': None, 'rect': None}
        operation_buttons = {}
        for i, caption in enumerate(('保存', '取消', '撤回', '退出')):
            operation_buttons[caption] = ttk.Button(
                operation_frame, text=caption, state='normal' if caption == '退出' else 'disabled')
            operation_buttons[caption].grid(row=i, column=0, sticky='ew', pady=4)
        obsolete_region_names = ('pet_list', 'pet_list_bottom_rows')
        idle_preview_prompt = '点击左侧区域对应的“截取”开始框选。滚轮缩放，中键拖动。'
        rows = []
        zero_rect = (0, 0, 0, 0)

        region_space = {'size': calibration.REFERENCE_SIZE}

        def calibration_display_size():
            selected = self.selected_window()
            if selected is not None:
                try:
                    size = calibration.client_size(selected[0])
                except (OSError, RuntimeError):
                    size = None
                else:
                    try:
                        return calibration.validate_resolution(size)
                    except ValueError:
                        return None
            image = screenshot_image['image']
            if image is not None:
                try:
                    return calibration.validate_resolution(image.size)
                except ValueError:
                    return None
            return calibration.REFERENCE_SIZE

        def saved_regions():
            size = calibration_display_size()
            if size is None:
                return None
            try:
                _title, _size, regions = select_pets.load_config(
                    config_path, target_size=size,
                )
            except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
                regions = {}
            for name in obsolete_region_names:
                regions.pop(name, None)
            region_space['size'] = size
            return regions

        def regions_for_window():
            saved = saved_regions()
            if saved is not None:
                return saved
            return {name: zero_rect for name, _ in region_definitions}

        current_regions = regions_for_window()

        def region_label(name, rect):
            if tuple(rect) == zero_rect:
                return f'{name} [0,0,0,0]'
            normalized = _rect_dict(rect)
            x, y, width, height = (normalized[key] for key in ('left', 'top', 'width', 'height'))
            return f'{name} [{x},{y},{width},{height}]'

        region_display_names = {
            name: label.removeprefix('框选：').strip()
            for name, label in region_definitions
        }

        def refresh_region_rows():
            for child in left_frame.winfo_children():
                child.destroy()
            rows.clear()
            latest = regions_for_window()
            current_regions.clear()
            current_regions.update(latest)
            ttk.Button(left_frame, text='截取游戏画面', command=capture_game).grid(
                row=0, column=0, columnspan=2, sticky='ew', pady=(6, 2))
            tk.Label(left_frame, text='若游戏分辨率为16 : 9 则不需要重新标定！',
                     fg='red', anchor='w', justify='left').grid(
                row=1, column=0, columnspan=2, sticky='ew', pady=(0, 6))
            row_offset = 2
            if preview_groups:
                preview_bar = ttk.Frame(left_frame)
                preview_bar.grid(row=2, column=0, columnspan=2, sticky='ew', pady=(0, 6))
                for label, path, _keys in preview_groups:
                    ttk.Button(
                        preview_bar, text=label,
                        command=lambda chosen=path: switch_preview(chosen),
                    ).pack(side='left', padx=(0, 6))
                row_offset = 3
            for row, (name, label) in enumerate(region_definitions, start=row_offset):
                rect = latest.get(name)
                display = region_display_names[name]
                text = region_label(display, rect) if rect else f'{display}（未截取）'
                ttk.Label(left_frame, text=text).grid(row=row, column=0, sticky='w', padx=(0, 12), pady=3)
                button = ttk.Button(left_frame, text='截取', state='normal' if screenshot_image['live'] else 'disabled',
                                    command=lambda key=name, display=region_display_names[name]: recapture(key, display))
                button.grid(row=row, column=1, sticky='e', pady=3)
                rows.append((name, rect))

        def recapture(key, display):
            if not screenshot_image['live']:
                messagebox.showinfo('请先截取游戏画面', '当前显示的是预览界面。请先点击“截取游戏画面”。',
                                    parent=region_dialog)
                return
            if active_edit['key'] is not None:
                messagebox.showinfo('编辑中', '请先保存或取消当前区域编辑。', parent=region_dialog)
                return
            original = _rect_dict(current_regions[key]) if key in current_regions and tuple(current_regions[key]) != zero_rect else None
            initial_rect = None
            if original is not None:
                initial_rect = _rect_dict(_scale_rect(
                    original, region_space['size'], screenshot_image['image'].size,
                ))
            active_edit.update(key=key, original=original, rect=initial_rect)
            for button in operation_buttons.values(): button.configure(state='normal')
            restore_button.configure(state='disabled')
            prompt = f'正在编辑：{display}。在截图上拖动框选，之后使用右侧操作按钮。'
            if original is None:
                prompt = f'正在新建：{display}。在截图上拖动框选区域。'
            preview_prompt.configure(text=prompt)
            draw_preview()

        def capture_game():
            selected = self.selected_window()
            if selected is None:
                messagebox.showwarning('未选择游戏', '请先在主窗口选择游戏窗口。', parent=region_dialog)
                return
            hwnd, title = selected
            try:
                image = calibration.capture_for_region_picker(
                    hwnd, region_dialog, activation_delay=self.settings['window_activation_delay'],
                    settle_delay=self.settings['capture_settle_delay'],
                )
            except (OSError, RuntimeError, ValueError) as error:
                messagebox.showerror('截图失败', str(error), parent=region_dialog)
                return
            calibration.OUT_DIR.mkdir(parents=True, exist_ok=True)
            image.save(calibration.OUT_DIR / 'region_capture_latest.png')
            screenshot_image.update(image=image, title=title, size=image.size, zoom=1.0, start=None, live=True)
            preview_title.configure(text='游戏画面', fg='#202020')
            if active_edit['key'] is None:
                preview_prompt.configure(text=idle_preview_prompt)
            draw_preview()
            screenshot.xview_moveto(0)
            screenshot.yview_moveto(0)
            refresh_region_rows()

        def draw_preview():
            image = screenshot_image['image']
            if image is None: return
            preview = image.copy()
            from PIL import ImageDraw
            painter = ImageDraw.Draw(preview)

            def draw_region_label(rect, name, color):
                from PIL import ImageFont

                try:
                    font = ImageFont.truetype('C:/Windows/Fonts/msyh.ttc', 42)
                except OSError:
                    font = ImageFont.load_default(size=42)
                left, top, _, _ = rect
                label = region_display_names.get(name, name)
                text_box = painter.textbbox((0, 0), label, font=font, stroke_width=2)
                text_width = text_box[2] - text_box[0]
                text_height = text_box[3] - text_box[1]
                label_x = max(0, min(left, image.width - text_width - 12))
                label_y = max(0, top - text_height - 12)
                painter.rectangle(
                    (label_x, label_y, label_x + text_width + 12, label_y + text_height + 10),
                    fill='#101820', outline=color, width=2,
                )
                painter.text(
                    (label_x + 6, label_y + 3), label, font=font, fill='#ffff00',
                    stroke_width=2, stroke_fill='#000000',
                )
            key, rect = active_edit['key'], active_edit['rect']
            visible_keys = None
            if preview_groups and not screenshot_image['live']:
                for _label, path, keys in preview_groups:
                    if Path(path) == Path(preview_choice['path']):
                        visible_keys = set(keys)
                        break
            for name, saved_rect in current_regions.items():
                if name == key:
                    continue
                if visible_keys is not None and name not in visible_keys:
                    continue
                try:
                    left, top, right, bottom = _scale_rect(
                        saved_rect, region_space['size'], image.size,
                    )
                except (KeyError, TypeError, ValueError, OverflowError):
                    continue
                left = max(0, min(image.width - 1, left))
                top = max(0, min(image.height - 1, top))
                right = max(left + 1, min(image.width - 1, right))
                bottom = max(top + 1, min(image.height - 1, bottom))
                painter.rectangle((left, top, right, bottom), outline='#00e676', width=2)
            if key and rect:
                try:
                    x, y, right, bottom = _preview_rect_edges(rect)
                    x = max(0, min(image.width - 1, x))
                    y = max(0, min(image.height - 1, y))
                    right = max(x + 1, min(image.width - 1, right))
                    bottom = max(y + 1, min(image.height - 1, bottom))
                    painter.rectangle((x, y, right, bottom), outline='#ff3030', width=3)
                    draw_region_label((x, y, right, bottom), key, '#ff3030')
                except (KeyError, TypeError, ValueError, OverflowError):
                    pass
            viewport_width = max(1, screenshot.winfo_width() - 4)
            viewport_height = max(1, screenshot.winfo_height() - 4)
            fit = min(viewport_width / preview.width, viewport_height / preview.height)
            scale = fit * screenshot_image['zoom']
            display_size = (max(1, round(preview.width * scale)), max(1, round(preview.height * scale)))
            screenshot_image['display_size'] = display_size
            if display_size != preview.size:
                preview = preview.resize(display_size, calibration.Image.Resampling.LANCZOS)
            screenshot_image['photo'] = calibration.ImageTk.PhotoImage(preview)
            screenshot.delete('all')
            screenshot.create_image(0, 0, anchor='nw', image=screenshot_image['photo'])
            screenshot.configure(scrollregion=(0, 0, preview.width, preview.height))

        def zoom_preview(event):
            if screenshot_image['image'] is None or screenshot_image['start'] is not None or not event.delta:
                return 'break'
            old_zoom = screenshot_image['zoom']
            zoom = min(4.0, max(0.5, old_zoom * 1.2 ** (event.delta / 120)))
            if zoom == old_zoom:
                return 'break'
            old_width, old_height = screenshot_image['display_size']
            anchor_x = screenshot.canvasx(event.x) / old_width
            anchor_y = screenshot.canvasy(event.y) / old_height
            screenshot_image['zoom'] = zoom
            draw_preview()
            width, height = screenshot_image['display_size']
            screenshot.xview_moveto(anchor_x - event.x / width)
            screenshot.yview_moveto(anchor_y - event.y / height)
            return 'break'

        def preview_source_point(event):
            image = screenshot_image['image']
            width, height = screenshot_image['display_size']
            x = round(screenshot.canvasx(event.x) * image.width / width)
            y = round(screenshot.canvasy(event.y) * image.height / height)
            return max(0, min(image.width, x)), max(0, min(image.height, y))

        def preview_down(event):
            if active_edit['key'] is None or screenshot_image['image'] is None: return
            screenshot_image['start'] = preview_source_point(event)
            active_edit['rect'] = None

        def preview_drag(event):
            start = screenshot_image['start']
            if start is None: return
            x, y = preview_source_point(event)
            left, right = sorted((start[0], x)); top, bottom = sorted((start[1], y))
            if right-left >= 5 and bottom-top >= 5:
                active_edit['rect'] = {'left':left, 'top':top, 'width':right-left, 'height':bottom-top}
            draw_preview()

        screenshot.bind('<ButtonPress-1>', preview_down)
        screenshot.bind('<B1-Motion>', preview_drag)
        screenshot.bind('<ButtonRelease-1>', lambda _event: screenshot_image.update(start=None))
        screenshot.bind('<MouseWheel>', zoom_preview)
        screenshot.bind('<ButtonPress-2>', lambda event: screenshot.scan_mark(event.x, event.y))
        screenshot.bind('<B2-Motion>', lambda event: screenshot.scan_dragto(event.x, event.y, gain=1))
        screenshot.bind(
            '<Configure>',
            lambda _event: screenshot.after_idle(draw_preview)
            if screenshot_image['image'] is not None else None,
        )

        def finish_region_edit():
            key = active_edit['key']
            original = active_edit['original']
            if key is not None:
                if original is None:
                    current_regions.pop(key, None)
                else:
                    current_regions[key] = dict(original)
            active_edit.update(key=None, original=None, rect=None)
            preview_prompt.configure(text=idle_preview_prompt)
            for caption, button in operation_buttons.items():
                button.configure(state='normal' if caption == '退出' else 'disabled')
            restore_button.configure(state='normal')
            refresh_region_rows()
            draw_preview()

        def save_edit():
            key = active_edit['key']
            rect = active_edit['rect']
            if key is None or rect is None:
                messagebox.showwarning('没有选区', '请先在截图上拖动框选区域。', parent=region_dialog)
                return
            try:
                saved_rect = save_callback(
                    config_path, screenshot_image['title'], screenshot_image['size'], {key: rect},
                )[key]
                current_regions[key] = saved_rect
                self.check_initialized()
                self.status_var.set(f'已更新截图区域：{region_display_names[key]}。')
            except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
                messagebox.showerror('保存区域失败', str(error), parent=region_dialog)
                return
            active_edit['original'] = dict(saved_rect)
            finish_region_edit()

        def cancel_edit():
            finish_region_edit()

        def undo_edit():
            key = active_edit['key']
            if key is None: return
            previous = active_edit['original']
            if previous is None:
                current_regions.pop(key, None)
                active_edit['rect'] = None
            else:
                current_regions[key] = dict(previous)
                active_edit['rect'] = _rect_dict(_scale_rect(
                    previous, region_space['size'], screenshot_image['image'].size,
                ))
            draw_preview()
            refresh_region_rows()

        def restore_default_regions():
            if active_edit['key'] is not None:
                messagebox.showinfo('编辑中', '请先保存或取消当前区域编辑。', parent=region_dialog)
                return
            template = user_data.RESOURCE_DIR / 'ocr_debug' / config_path.name
            if not template.is_file():
                messagebox.showerror('无法恢复默认值', f'找不到内置标定：\n{template}', parent=region_dialog)
                return
            if not messagebox.askyesno(
                    '恢复默认值', '将用程序内置的标定覆盖当前已保存选区。', parent=region_dialog):
                return
            try:
                user_data.write_bytes(config_path, template.read_bytes())
            except OSError as error:
                messagebox.showerror('无法恢复默认值', str(error), parent=region_dialog)
                return
            refresh_region_rows()
            if screenshot_image['image'] is not None:
                draw_preview()
            self.check_initialized()
            self.status_var.set('已恢复内置区域标定。')

        restore_button = ttk.Button(operation_frame, text='恢复默认值', command=restore_default_regions)
        restore_button.grid(row=4, column=0, sticky='ew', pady=4)
        operation_buttons['保存'].configure(command=save_edit)
        operation_buttons['取消'].configure(command=cancel_edit)
        operation_buttons['撤回'].configure(command=undo_edit)
        operation_buttons['退出'].configure(command=region_dialog.destroy)

        def switch_preview(path):
            preview_choice['path'] = Path(path)
            screenshot_image['live'] = False
            show_default_preview()
            refresh_region_rows()

        def show_default_preview():
            try:
                image = calibration.Image.open(preview_choice['path']).convert('RGB')
            except OSError as error:
                preview_title.configure(text=PREVIEW_TITLE, fg='red')
                preview_prompt.configure(text=f'无法加载预览图：{error}')
                return
            screenshot_image.update(image=image, title='', size=image.size, zoom=1.0, start=None, live=False)
            preview_title.configure(text=PREVIEW_TITLE, fg='red')
            preview_prompt.configure(text='这是默认预览。点击“截取游戏画面”后，右侧会换成你的游戏截图。')
            draw_preview()
            screenshot.xview_moveto(0)
            screenshot.yview_moveto(0)

        refresh_region_rows()
        show_default_preview()
        refresh_region_rows()
        if screenshot_image['image'] is not None:
            draw_preview()
        region_dialog.deiconify()
        calibration.place_over_parent(region_dialog, self.root)
        region_dialog.lift()
        region_dialog.update_idletasks()

    def open_script_settings(self):
        if self.process is not None:
            return
        defaults = self.load_settings()
        for key, value in defaults.items():
            self.settings.setdefault(key, value)
        dialog = tk.Toplevel(self.root)
        dialog.withdraw()
        dialog.title('设置脚本')
        dialog.transient(self.root)
        shell = ttk.Frame(dialog)
        shell.pack(fill='both', expand=True)
        shell.rowconfigure(0, weight=1)
        shell.columnconfigure(0, weight=1)
        canvas = tk.Canvas(shell, highlightthickness=0)
        scrollbar = ttk.Scrollbar(shell, orient='vertical', command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.grid(row=0, column=0, sticky='nsew')
        scrollbar.grid(row=0, column=1, sticky='ns')
        footer = ttk.Frame(shell, padding=(16, 8))
        footer.grid(row=1, column=0, columnspan=2, sticky='ew')
        footer.columnconfigure(0, weight=1)
        frame = ttk.Frame(canvas, padding=16)
        frame.columnconfigure(3, weight=1)
        frame_id = canvas.create_window((0, 0), window=frame, anchor='nw')
        frame.bind('<Configure>', lambda _event: canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>', lambda event: canvas.itemconfigure(frame_id, width=event.width))
        selection_fields = (
            ('window_activation_delay', '窗口激活等待'),
            ('page_turn_interval', '翻页等待'),
            ('pet_scroll_duration', '滚轮时间'),
            ('selection_delay', '到页刷新等待'),
            ('pet_scroll_down_delay', '下滚刷新等待'),
        )
        challenge_fields = (
            ('entry_delay', '入场等待'),
            ('forward_duration', '前进时长'),
            ('shift_tap_interval', 'Shift 双按间隔'),
            ('slot_switch_delay', '切换等待'),
            ('q_repeat_interval', 'Q 连按间隔'),
            ('interface_load_delay', '界面加载延迟'),
            ('esc_retry_interval', 'Esc 重试间隔'),
            ('esc_retry_count', 'Esc 最大尝试次数'),
            ('ocr_poll_interval', '画面检查间隔'),
            ('ocr_wait_timeout', '画面等待超时'),
        )
        timing_frame = ttk.Frame(frame)
        timing_frame.grid(row=0, column=0, columnspan=4, sticky='ew')
        delay_vars = {}
        for column, (title, fields) in enumerate((
            ('选择奇波相关延迟', selection_fields),
            ('游戏中延迟', challenge_fields),
        )):
            timing_frame.columnconfigure(column, weight=1, uniform='timing')
            fields_frame = ttk.LabelFrame(timing_frame, text=f'{title}（秒）', padding=8)
            fields_frame.grid(row=0, column=column, sticky='nsew', padx=4)
            for row, (key, label) in enumerate(fields):
                delay_vars[key] = tk.StringVar(value=str(self.settings[key]))
                ttk.Label(fields_frame, text=label).grid(row=row, column=0, sticky='w', padx=(0, 8), pady=3)
                ttk.Entry(fields_frame, textvariable=delay_vars[key], width=7).grid(row=row, column=1, sticky='w')
        image_confidence_frame = ttk.Frame(frame)
        image_confidence_frame.grid(row=1, column=0, columnspan=4, sticky='w', pady=(8, 4))
        ttk.Label(image_confidence_frame, text='界面图片匹配置信度（0～1）').pack(side='left', padx=(0, 8))
        image_confidence_var = tk.StringVar(value=str(self.settings['image_match_confidence']))
        ttk.Entry(image_confidence_frame, textvariable=image_confidence_var, width=8).pack(side='left')
        hotkey_frame = ttk.Frame(frame)
        hotkey_frame.grid(row=2, column=0, columnspan=4, sticky='w', pady=(4, 10))
        ttk.Label(hotkey_frame, text='强制停止快捷键').pack(side='left', padx=(0, 8))
        hotkey_var = tk.StringVar(value=self.settings['stop_hotkey'])
        ttk.Entry(hotkey_frame, textvariable=hotkey_var, width=18).pack(side='left')
        debug_var = tk.BooleanVar(value=self.settings['debug'])
        ttk.Checkbutton(hotkey_frame, text='debug（生成 OCR 日志和裁剪图片）',
                        variable=debug_var).pack(side='left', padx=(14, 0))
        humanize_var = tk.BooleanVar(value=self.settings['humanize'])
        ttk.Checkbutton(
            frame, text='模拟真人行为（操作等待随机减少 0.1 秒或增加最多 0.3 秒）',
            variable=humanize_var,
        ).grid(row=3, column=0, columnspan=4, sticky='w', pady=(0, 10))

        def save():
            try:
                delays = {
                    key: int(var.get()) if key == 'esc_retry_count' else float(var.get())
                    for key, var in delay_vars.items()
                }
                if any(
                    (not select_pets.valid_delay(key, delay) if key != 'esc_retry_count'
                     else delay < 1)
                    for key, delay in delays.items()
                ):
                    raise ValueError
            except ValueError:
                messagebox.showwarning(
                    '设置无效', select_pets.DELAY_VALIDATION_MESSAGE, parent=dialog)
                return
            try:
                stop_hotkey = hotkey_var.get().strip()
                _parse_hotkey(stop_hotkey)
                image_match_confidence = float(image_confidence_var.get())
                if not math.isfinite(image_match_confidence) or not 0 <= image_match_confidence <= 1:
                    raise ValueError('界面图片匹配置信度必须在 0 到 1 之间。')
            except ValueError as error:
                messagebox.showwarning('设置无效', str(error), parent=dialog)
                return
            settings = {
                **self.settings, **delays, 'stop_hotkey': stop_hotkey,
                'debug': debug_var.get(), 'humanize': humanize_var.get(),
                'image_match_confidence': image_match_confidence,
            }
            try:
                user_data.save_settings(settings, user_data.SETTINGS_PATH)
            except (OSError, ValueError) as error:
                messagebox.showerror('无法保存设置', str(error), parent=dialog)
                return
            self.settings = settings
            dialog.destroy()

        def restore_defaults():
            defaults = self.factory_settings()
            for key, var in delay_vars.items():
                var.set(str(defaults[key]))
            image_confidence_var.set(str(defaults['image_match_confidence']))
            hotkey_var.set(defaults['stop_hotkey'])
            debug_var.set(defaults['debug'])
            humanize_var.set(defaults['humanize'])

        ttk.Button(footer, text='恢复默认值', command=restore_defaults).grid(row=0, column=0, sticky='w')
        ttk.Button(footer, text='取消', command=dialog.destroy).grid(row=0, column=1, padx=(0, 8))
        ttk.Button(footer, text='保存并退出', command=save).grid(row=0, column=2)
        dialog.update_idletasks()
        screen_width = dialog.winfo_screenwidth()
        screen_height = dialog.winfo_screenheight()
        width = min(frame.winfo_reqwidth() + scrollbar.winfo_reqwidth() + 16, screen_width - 40)
        height = min(frame.winfo_reqheight() + footer.winfo_reqheight() + 28, screen_height - 90)
        dialog.minsize(width, height)
        dialog.geometry(f'{width}x{height}')
        dialog.deiconify()
        calibration.place_over_parent(dialog, self.root)
        dialog.lift()

    def open_warehouse_scan_settings(self):
        defaults = self.load_settings()
        for key, value in defaults.items():
            self.settings.setdefault(key, value)
        dialog = tk.Toplevel(self.root)
        dialog.withdraw()
        dialog.title('仓库数据扫描设置')
        dialog.transient(self.root)
        shell = ttk.Frame(dialog)
        shell.pack(fill='both', expand=True)
        shell.rowconfigure(0, weight=1)
        shell.columnconfigure(0, weight=1)
        canvas = tk.Canvas(shell, highlightthickness=0)
        scrollbar = ttk.Scrollbar(shell, orient='vertical', command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.grid(row=0, column=0, sticky='nsew')
        scrollbar.grid(row=0, column=1, sticky='ns')
        footer = ttk.Frame(shell, padding=(16, 8))
        footer.grid(row=1, column=0, columnspan=2, sticky='ew')
        footer.columnconfigure(0, weight=1)
        frame = ttk.Frame(canvas, padding=16)
        frame.columnconfigure(3, weight=1)
        frame.rowconfigure(3, weight=1)
        frame_id = canvas.create_window((0, 0), window=frame, anchor='nw')
        frame.bind('<Configure>', lambda _event: canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>', lambda event: canvas.itemconfigure(frame_id, width=event.width))
        initialization_fields = (
            ('window_activation_delay', '窗口激活等待', '请求置前后等待，初始化、挑战和截图共用'),
            ('init_page_turn_interval', '翻页间隔', '初始化时点击翻页箭头后等待此时间'),
            ('recognition_delay', '识别延迟', '每次识别前等待；上半区、滚动后的下半区共用'),
        )
        selection_fields = (
            ('page_turn_interval', '翻页等待', '任务选宠切换栏位时每次点击箭头后的等待'),
            ('pet_scroll_duration', '滚轮时间', '将 -10 的滚动量分散到此时长内完成，初始化和选宠共用'),
            ('selection_delay', '到页刷新等待', '确认目标小屋栏后，滚动或点击奇波前等待'),
            ('pet_scroll_down_delay', '下滚刷新等待', '滚到下半区后，点击奇波前等待'),
        )
        timing_frame = ttk.Frame(frame)
        timing_frame.grid(row=0, column=0, columnspan=4, sticky='ew')
        delay_vars = {}
        for column, (title, fields) in enumerate((
            ('初始化相关延迟', initialization_fields),
            ('选择奇波相关延迟', selection_fields),
        )):
            timing_frame.columnconfigure(column, weight=1, uniform='timing')
            fields_frame = ttk.LabelFrame(timing_frame, text=f'{title}（秒）', padding=8)
            fields_frame.grid(row=0, column=column, sticky='nsew', padx=4)
            for row, (key, label, hint) in enumerate(fields):
                delay_vars[key] = tk.StringVar(value=str(self.settings[key]))
                ttk.Label(fields_frame, text=label).grid(row=row, column=0, sticky='w', padx=(0, 8), pady=3)
                ttk.Entry(fields_frame, textvariable=delay_vars[key], width=7).grid(row=row, column=1, sticky='w')
        hotkey_frame = ttk.Frame(frame)
        image_confidence_frame = ttk.Frame(frame)
        image_confidence_frame.grid(row=1, column=0, columnspan=4, sticky='w', pady=(4, 4))
        ttk.Label(image_confidence_frame, text='界面图片匹配置信度（0～1）').pack(side='left', padx=(0, 8))
        image_confidence_var = tk.StringVar(value=str(self.settings['image_match_confidence']))
        ttk.Entry(image_confidence_frame, textvariable=image_confidence_var, width=8).pack(side='left')
        ttk.Label(image_confidence_frame, text='仓库总栏数').pack(side='left', padx=(24, 8))
        pages_var = tk.StringVar(value=str(self.settings['max_pages']))
        ttk.Spinbox(image_confidence_frame, from_=1, to=pet_initializer.PAGE_LIMIT,
                    textvariable=pages_var, width=6).pack(side='left')

        hotkey_frame.grid(row=2, column=0, columnspan=4, sticky='w', pady=(4, 10))
        ttk.Label(hotkey_frame, text='强制停止快捷键').pack(side='left', padx=(0, 8))
        hotkey_var = tk.StringVar(value=self.settings['stop_hotkey'])
        ttk.Entry(hotkey_frame, textvariable=hotkey_var, width=18).pack(side='left')
        debug_var = tk.BooleanVar(value=self.settings['debug'])
        ttk.Checkbutton(hotkey_frame, text='debug（生成 OCR 日志和裁剪图片）',
                        variable=debug_var).pack(side='left', padx=(14, 0))

        confidence_var = self._build_ocr_settings(frame)

        def save():
            try:
                pages = int(pages_var.get())
                if not 1 <= pages <= pet_initializer.PAGE_LIMIT:
                    raise ValueError
            except ValueError:
                messagebox.showwarning('设置无效', f'仓库总栏数应为 1～{pet_initializer.PAGE_LIMIT} 的整数。',
                                       parent=dialog)
                return
            try:
                delays = {
                    key: int(var.get()) if key == 'esc_retry_count' else float(var.get())
                    for key, var in delay_vars.items()
                }
                if any(
                    (not select_pets.valid_delay(key, delay) if key != 'esc_retry_count'
                     else delay < 1)
                    for key, delay in delays.items()
                ):
                    raise ValueError
            except ValueError:
                messagebox.showwarning(
                    '设置无效', select_pets.DELAY_VALIDATION_MESSAGE,
                    parent=dialog)
                return
            try:
                stop_hotkey = hotkey_var.get().strip()
                _parse_hotkey(stop_hotkey)
                threshold = ocr_config.validate_pet_name_confidence(confidence_var.get())
                image_match_confidence = float(image_confidence_var.get())
                if not math.isfinite(image_match_confidence) or not 0 <= image_match_confidence <= 1:
                    raise ValueError('界面图片匹配置信度必须在 0 到 1 之间。')
            except ValueError as error:
                messagebox.showwarning('设置无效', str(error), parent=dialog)
                return
            try:
                ocr_config.save_pet_name_confidence(threshold)
            except (OSError, ValueError) as error:
                messagebox.showerror('无法保存 OCR 设置', str(error), parent=dialog)
                return
            settings = {**self.settings, **delays, 'stop_hotkey': stop_hotkey, 'max_pages': pages,
                        'debug': debug_var.get(), 'image_match_confidence': image_match_confidence}
            try:
                user_data.save_settings(settings)
            except (OSError, ValueError) as error:
                messagebox.showerror('无法保存设置', str(error), parent=dialog)
                return
            self.settings = settings
            self.house_combo.configure(values=('无', *range(1, pages + 1)))
            dialog.destroy()

        def restore_defaults():
            defaults = self.factory_settings()
            for key, var in delay_vars.items():
                var.set(str(defaults[key]))
            image_confidence_var.set(str(defaults['image_match_confidence']))
            pages_var.set(str(defaults['max_pages']))
            hotkey_var.set(defaults['stop_hotkey'])
            debug_var.set(defaults['debug'])
            confidence_var.set(str(ocr_config.DEFAULT_PET_NAME_CONFIDENCE))

        ttk.Button(footer, text='恢复默认值', command=restore_defaults).grid(row=0, column=0, sticky='w')
        ttk.Button(footer, text='取消', command=dialog.destroy).grid(row=0, column=1, padx=(0, 8))
        ttk.Button(footer, text='保存并退出', command=save).grid(row=0, column=2)
        dialog.update_idletasks()
        screen_width = dialog.winfo_screenwidth()
        screen_height = dialog.winfo_screenheight()
        width = min(frame.winfo_reqwidth() + scrollbar.winfo_reqwidth() + 16, screen_width - 40)
        height = min(frame.winfo_reqheight() + footer.winfo_reqheight() + 28, screen_height - 90)
        dialog.minsize(width, height)
        dialog.geometry(f'{width}x{height}')
        dialog.deiconify()
        calibration.place_over_parent(dialog, self.root)
        dialog.lift()

    def _build_ocr_settings(self, frame):
        model_frame = ttk.Frame(frame)
        model_frame.grid(row=3, column=0, columnspan=4, sticky='ew', pady=(0, 10))
        ttk.Label(model_frame, text='宠物名称最低置信度（0～1）').grid(
            row=0, column=0, padx=(0, 10), sticky='w')
        confidence_var = tk.StringVar(value=str(ocr_config.DEFAULT_PET_NAME_CONFIDENCE))
        ttk.Entry(model_frame, textvariable=confidence_var, width=8).grid(row=0, column=1, sticky='w')
        status = ttk.Label(model_frame, wraplength=650)
        status.grid(row=1, column=0, columnspan=3, sticky='w', pady=(4, 0))

        try:
            options = ocr_config.load_cnocr_config()
            confidence_var.set(str(ocr_config.load_pet_name_confidence()))
        except (OSError, TypeError, ValueError) as error:
            status.configure(text=f'无法读取 OCR 设置：{error}')
            return confidence_var
        device = str(options.get('device', 'cpu')).strip().lower()
        if os.environ.get('KIBO_DEVICE'):
            device = os.environ['KIBO_DEVICE'].strip().lower()
        if device == 'gpu':
            note = '当前使用 GPU 推理；若环境无法使用 CUDA，请在启动器中改回 CPU。'
        else:
            note = '当前使用 CPU 推理。需要 NVIDIA 显卡时可在启动器中改选 GPU。'
        status.configure(text=f'{note} 宠物名称低于阈值的结果按空位处理。')
        return confidence_var

    def initialize(self):
        if getattr(self, 'process', None) is not None or getattr(self, 'preview', None) is not None:
            return
        selected = self.ensure_game_window()
        if selected is None:
            messagebox.showwarning('未选择游戏', '请先选择游戏窗口。', parent=self.root)
            return
        run_dir = None
        try:
            title, size, regions = select_pets.load_config(calibration.CONFIG_PATH)
            if title != selected[1]:
                raise ValueError(f'区域标定窗口「{title}」与当前选择「{selected[1]}」不一致。')
            missing = [label for key, label in calibration.WAREHOUSE_REGIONS if key not in regions]
            if missing:
                self._set_status('请先点击「仓库区域标定」补全选区后再扫描。', is_error=True)
                return
            self.messages = queue.Queue()
            run_dir = self._begin_run('warehouse')
            if self.settings['debug']:
                with (run_dir / log_retention.log_name('warehouse')).open('a', encoding='utf-8') as log:
                    log.write(f'\n===== GUI 启动初始化 {__import__("datetime").datetime.now().isoformat()} =====\n')
                    log.write(f'window={selected[1]!r} size={size!r} python={sys.executable!r}\n')
                    log.flush()
            scan_id = uuid.uuid4()
            command = [sys.executable, str(pet_initializer.__file__), '--regions', str(calibration.CONFIG_PATH),
                       '--hwnd', str(selected[0]), '--scan-id', scan_id.hex,
                       '--max-pages', str(self.settings['max_pages']),
                       '--page-turn-interval', str(self.settings['init_page_turn_interval']),
                       '--pet-scroll-duration', str(self.settings['pet_scroll_duration']),
                       '--recognition-delay', str(self.settings['recognition_delay']),
                       '--window-activation-delay', str(self.settings['window_activation_delay']),
                       '--window-title', selected[1], '--run-dir', str(run_dir)]
            if self.settings['debug']:
                command.append('--debug')
            self.process = subprocess.Popen(
                command,
                cwd=str(RUNNER_PATH.parent), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                env={**os.environ, 'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8'},
                text=True, encoding='utf-8', errors='replace', bufsize=1,
                creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
            self._discard_run(run_dir)
            messagebox.showerror('初始化无法启动', str(error), parent=self.root)
            return
        self.scan_id = scan_id
        self.initialization_log_path = self.current_log_path if self.settings['debug'] else None
        self.is_initializing = True
        self._stop_requested = False
        self._forced_stop_requested = False
        self._set_running(True, f'初始化运行中… 日志：{self.current_log_path}')
        threading.Thread(target=self.read_output, args=(self.process,), daemon=True).start()

    def open_warehouse_calibration(self):
        if self.process is not None or self.preview is not None:
            return
        self.open_region_editor()

    def open_catalog_calibration(self):
        if self.process is not None or self.preview is not None:
            return
        overview = user_data.RESOURCE_DIR / 'src' / 'catalog_overview_preview.png'
        detail = user_data.RESOURCE_DIR / 'src' / 'catalog_detail_preview.png'
        self.open_region_editor(
            dialog_title='图鉴区域标定',
            config_path=user_data.CATALOG_REGIONS_PATH,
            region_definitions=catalog_scan.CATALOG_REGIONS,
            preview_path=overview,
            save_callback=warehouse_ui.save_catalog_regions,
            preview_groups=(
                ('总览预览', overview, catalog_scan.OVERVIEW_REGION_KEYS),
                ('详情预览', detail, catalog_scan.DETAIL_REGION_KEYS),
            ),
        )

    def open_catalog_scan_settings(self):
        dialog = tk.Toplevel(self.root)
        dialog.withdraw()
        dialog.title('图鉴数据扫描设置')
        dialog.transient(self.root)
        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill='both', expand=True)
        delay_var = tk.StringVar(value=str(self.settings['catalog_recognition_delay']))
        interval_var = tk.StringVar(value=str(self.settings['catalog_page_turn_interval']))
        retries_var = tk.StringVar(value=str(self.settings['catalog_detect_retries']))
        pages_var = tk.StringVar(value=str(self.settings['catalog_max_pages']))
        confidence_var = tk.StringVar(value=str(self.settings['catalog_min_confidence']))
        debug_var = tk.BooleanVar(value=self.settings['debug'])
        hotkey_var = tk.StringVar(value=self.settings['stop_hotkey'])
        rows = (
            ('识别延迟（秒）', delay_var),
            ('翻页间隔（秒）', interval_var),
            ('重试次数', retries_var),
            ('图鉴最多页数', pages_var),
            ('强制停止快捷键', hotkey_var),
            ('文字识别最低置信度（0～1）', confidence_var),
        )
        for row, (label, variable) in enumerate(rows):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky='w', padx=(0, 8), pady=4)
            ttk.Entry(frame, textvariable=variable, width=12).grid(row=row, column=1, sticky='w', pady=4)
        ttk.Checkbutton(frame, text='debug（生成 OCR 日志和裁剪图片）',
                        variable=debug_var).grid(row=6, column=0, columnspan=2, sticky='w', pady=4)

        def save():
            try:
                delay = float(delay_var.get())
                interval = float(interval_var.get())
                retries = int(retries_var.get())
                pages = int(pages_var.get())
                confidence = float(confidence_var.get())
                if (not math.isfinite(delay) or delay < 0 or not math.isfinite(interval) or interval < 0
                        or retries < 1 or not 1 <= pages <= catalog_scan.PAGE_LIMIT
                        or not math.isfinite(confidence) or not 0 <= confidence <= 1):
                    raise ValueError
                stop_hotkey = hotkey_var.get().strip()
                _parse_hotkey(stop_hotkey)
            except ValueError:
                messagebox.showwarning(
                    '设置无效', '请填写有效的延迟、重试次数、页数、置信度和快捷键。', parent=dialog)
                return
            self.settings.update(
                catalog_recognition_delay=delay, catalog_page_turn_interval=interval,
                catalog_detect_retries=retries, catalog_max_pages=pages,
                catalog_min_confidence=confidence,
                debug=bool(debug_var.get()), stop_hotkey=stop_hotkey,
            )
            user_data.save_settings(self.settings)
            dialog.destroy()

        def restore_defaults():
            defaults = self.factory_settings()
            delay_var.set(str(defaults['catalog_recognition_delay']))
            interval_var.set(str(defaults['catalog_page_turn_interval']))
            retries_var.set(str(defaults['catalog_detect_retries']))
            pages_var.set(str(defaults['catalog_max_pages']))
            confidence_var.set(str(defaults['catalog_min_confidence']))
            debug_var.set(defaults['debug'])
            hotkey_var.set(defaults['stop_hotkey'])

        ttk.Button(frame, text='恢复默认值', command=restore_defaults).grid(
            row=7, column=0, sticky='w', pady=(8, 0))
        ttk.Button(frame, text='保存并退出', command=save).grid(
            row=7, column=1, sticky='e', pady=(8, 0))
        dialog.deiconify()
        calibration.place_over_parent(dialog, self.root)
        dialog.lift()

    def scan_catalog(self):
        if getattr(self, 'process', None) is not None or getattr(self, 'preview', None) is not None:
            return
        selected = self.ensure_game_window()
        if selected is None:
            messagebox.showwarning('未选择游戏', '请先选择游戏窗口。', parent=self.root)
            return
        run_dir = None
        try:
            title, size, regions = catalog_scan.load_catalog_config(user_data.CATALOG_REGIONS_PATH)
            if title != selected[1]:
                raise ValueError(f'区域标定窗口「{title}」与当前选择「{selected[1]}」不一致。')
            missing = catalog_scan.missing_regions(regions)
            if missing:
                self._set_status('请先点击「图鉴区域标定」补全选区后再扫描。', is_error=True)
                return
            self.messages = queue.Queue()
            run_dir = self._begin_run('catalog')
            scan_id = uuid.uuid4()
            command = [
                sys.executable, str(Path(catalog_scan.__file__)),
                '--regions', str(user_data.CATALOG_REGIONS_PATH),
                '--hwnd', str(selected[0]), '--scan-id', scan_id.hex,
                '--max-pages', str(self.settings['catalog_max_pages']),
                '--page-turn-interval', str(self.settings['catalog_page_turn_interval']),
                '--recognition-delay', str(self.settings['catalog_recognition_delay']),
                '--detect-retries', str(self.settings['catalog_detect_retries']),
                '--min-confidence', str(self.settings['catalog_min_confidence']),
                '--window-activation-delay', str(self.settings['window_activation_delay']),
                '--window-title', selected[1],
                '--run-dir', str(run_dir),
            ]
            if self.settings['debug']:
                command.append('--debug')
            self.process = subprocess.Popen(
                command,
                cwd=str(RUNNER_PATH.parent), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                env={**os.environ, 'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8'},
                text=True, encoding='utf-8', errors='replace', bufsize=1,
                creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
            self._discard_run(run_dir)
            messagebox.showerror('图鉴扫描无法启动', str(error), parent=self.root)
            return
        self.scan_id = scan_id
        self.is_initializing = False
        self.is_catalog_scan = True
        self._stop_requested = False
        self._forced_stop_requested = False
        self._set_running(True, f'图鉴扫描运行中… 日志：{self.current_log_path}')
        threading.Thread(target=self.read_output, args=(self.process,), daemon=True).start()

    def _set_status(self, status, *, is_error=False):
        self.status_var.set(status)
        if hasattr(self, 'status_label'):
            self.status_label.configure(foreground='#c62828' if is_error else self._status_fg)

    def _begin_run(self, kind):
        run_dir = log_retention.begin_run(kind)
        self.current_run_dir = run_dir
        self.current_log_path = run_dir / log_retention.log_name(kind)
        return run_dir

    def _discard_run(self, run_dir):
        if run_dir is not None:
            shutil.rmtree(run_dir, ignore_errors=True)
        if getattr(self, 'current_run_dir', None) == run_dir:
            self.current_run_dir = None
            self.current_log_path = None

    def _format_failure_status(self, is_initializing, exit_code, last_line):
        prefix = '初始化失败' if is_initializing else '任务失败'
        log_hint = self.current_log_path or (
            INITIALIZATION_LOG_PATH if is_initializing else user_data.CHALLENGE_LOG
        )
        detail = (last_line or '').strip()
        if detail.startswith('['):
            return f'{prefix}（退出码 {exit_code}）{detail}（日志：{log_hint}）'
        lower = detail.lower()
        if any(k in detail for k in ('权限不足', '鼠标未移动', '输入被拦截')) or 'failsafe' in lower:
            return (
                f'{prefix}（退出码 {exit_code}）[权限不足/输入被拦截] {detail} '
                f'建议：请允许程序使用管理员权限，操作期间松开鼠标。（日志：{log_hint}）'
            )
        if any(k in detail for k in ('找不到', '激活失败', '前台', '独占全屏')):
            return (
                f'{prefix}（退出码 {exit_code}）[窗口状态异常] {detail} '
                f'建议：确认游戏未最小化且为窗口/无边框模式，点击「刷新」重选窗口。（日志：{log_hint}）'
            )
        if any(k in detail for k in ('16:9', '分辨率')):
            return (
                f'{prefix}（退出码 {exit_code}）[分辨率不匹配] {detail} '
                f'建议：将游戏调整为 16:9 窗口模式后重试。（日志：{log_hint}）'
            )
        if '标定' in detail or 'regions' in lower:
            return (
                f'{prefix}（退出码 {exit_code}）[识别区未标定] {detail} '
                f'建议：打开「仓库区域标定」补全缺失区域。（日志：{log_hint}）'
            )
        if any(k in lower for k in ('ocr', 'onnx', 'cnocr', 'importerror', 'modulenotfounderror')):
            return (
                f'{prefix}（退出码 {exit_code}）[环境/OCR 异常] {detail} '
                f'建议：请确认当前界面为奇波小屋。（日志：{log_hint}）'
            )
        if detail:
            return f'{prefix}（退出码 {exit_code}）[运行异常] {detail[:140]}（日志：{log_hint}）'
        return f'{prefix}（退出码 {exit_code}）[运行异常] 请查看日志：{log_hint}'

    def _set_running(self, running, status, *, is_error=False):
        self._set_status(status, is_error=is_error)
        self.start_button.configure(state='disabled' if running or not self.index_valid else 'normal')
        for button in (self.catalog_calibrate_button, self.catalog_scan_settings_button,
                       self.catalog_scan_button, self.warehouse_calibrate_button,
                       self.warehouse_scan_settings_button, self.warehouse_scan_button,
                       self.script_settings_button):
            button.configure(state='disabled' if running else 'normal')
        self.window_combo.configure(state='disabled' if running else 'readonly')
        self._update_new_task_button()
        self.exit_button.configure(state='normal' if running else 'disabled')

    def _load_tasks(self):
        try:
            self.progress = pet_store.load_progress(PROGRESS_PATH)
        except (OSError, ValueError, json.JSONDecodeError) as error:
            messagebox.showerror('读取任务失败', str(error), parent=self.root)
            self.progress = {}
            self.loaded_ok = False
        else:
            self.loaded_ok = True
        self.refresh_tasks()

    def save_tasks(self, *, parent=None, data=None):
        if self.process is not None:
            self.status_var.set('脚本运行期间无法编辑任务进度。')
            return False
        if not self.loaded_ok:
            messagebox.showerror('无法保存', '任务文件未能成功读取，避免覆盖现有数据，本次不保存。',
                                 parent=parent or self.root)
            return False
        try:
            if data is None:
                pet_store.save_progress(PROGRESS_PATH, self.progress)
            else:
                data['progress'] = self.progress
                pet_store.save_pet_data(PROGRESS_PATH, data)
        except (OSError, ValueError, TypeError) as error:
            messagebox.showerror('保存任务失败', str(error), parent=parent or self.root)
            return False
        return True

    def finish_scan(self, review):
        """Consume only this child's output. The preview owns an in-memory copy."""
        path = pet_store.scan_draft_path(PROGRESS_PATH, self.scan_id)
        self.scan_id = None
        try:
            if review:
                data = pet_store.load_index(path)
                if len(data['records']) != self.settings['max_pages'] * GRID_ROWS * GRID_COLUMNS:
                    raise ValueError('本次仓库扫描不完整。')
                self.open_import_preview(data)
        except (OSError, ValueError, KeyError, TypeError) as error:
            self._set_status(f'无法读取扫描草稿：{error}', is_error=True)
        finally:
            try:
                path.unlink(missing_ok=True)
                for temp in path.parent.glob(path.name + '.*.tmp'):
                    temp.unlink(missing_ok=True)
            except OSError as error:
                self._set_status(f'无法清理扫描草稿：{error}', is_error=True)

    def refresh_catalog_progress(self):
        self.progress = pet_store.load_progress(PROGRESS_PATH)
        self.refresh_tasks()
        self.root.update_idletasks()

    def finish_catalog_scan(self, completed, *, failed=False, message=''):
        self.scan_id = None
        try:
            self.refresh_catalog_progress()
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
            self._set_status(f'无法刷新图鉴进度：{error}', is_error=True)
            if failed:
                messagebox.showwarning('图鉴扫描失败', message or str(error), parent=self.root)
            return
        if completed:
            self.catalog_status_var.set('图鉴进度已即时写入列表。')
            messagebox.showinfo(
                '图鉴录入完成',
                '图鉴数据录入完成，可以开始录入仓库信息。',
                parent=self.root,
            )
        elif failed:
            messagebox.showwarning(
                '图鉴扫描失败',
                message or '图鉴扫描失败。',
                parent=self.root,
            )

    def open_import_preview(self, data):
        """Show the original two-column editor inside the manager, without a popup."""
        original = _first_named_records(_preview_records(data))
        if not original:
            messagebox.showinfo('没有扫描记录', '初始化索引中没有可预览的位置记录。', parent=self.root)
            return
        draft = [dict(record) for record in original]
        dialog = self.root
        frame = ttk.Frame(dialog, padding=12)
        self.preview = frame
        self.outer.pack_forget()
        frame.pack(fill='both', expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(2, weight=1)
        filter_row = ttk.Frame(frame)
        filter_row.grid(row=0, column=0, sticky='ew', pady=(0, 8))
        similar_var = tk.BooleanVar(value=False)
        hide_empty_var = tk.BooleanVar(value=False)
        descending_var = tk.BooleanVar(value=False)
        sort_var = tk.StringVar(value='位置')
        ttk.Checkbutton(filter_row, text='疑似相似', variable=similar_var,
                        command=lambda: refresh_preview(recompute_similarity=True)).pack(side='left', padx=(0, 8))
        ttk.Checkbutton(filter_row, text='隐藏(空)', variable=hide_empty_var,
                        command=lambda: refresh_preview()).pack(side='left', padx=8)
        ttk.Label(filter_row, text='排序').pack(side='left', padx=(12, 4))
        sort_combo = ttk.Combobox(filter_row, textvariable=sort_var, state='readonly',
                                  values=('位置', '宠物名称'), width=9)
        sort_combo.pack(side='left')
        descending_button = ttk.Checkbutton(filter_row, text='降序', variable=descending_var,
                                            command=lambda: refresh_preview())
        descending_button.pack(side='left', padx=8)
        ttk.Label(frame, text='导入预览 · 橙色表示图鉴外名称。导入时会跳过空位、图鉴外名称和未确认数据，只写入图鉴内名称的位置，不改变任务进度。').grid(
            row=1, column=0, sticky='w', pady=(0, 6))
        tree = ttk.Treeview(frame, columns=('name', 'position'), show='headings', selectmode='extended')
        tree.heading('name', text='宠物名称')
        tree.heading('position', text='位置')
        tree.column('name', anchor='w', width=240)
        tree.column('position', anchor='center', width=140)
        tree.grid(row=2, column=0, sticky='nsew')
        tree.tag_configure('empty', background='#ff4d4d')
        tree.tag_configure('unknown', background='#ffd39c')
        scroll = ttk.Scrollbar(frame, orient='vertical', command=tree.yview)
        scroll.grid(row=2, column=1, sticky='ns')
        tree.configure(yscrollcommand=scroll.set)
        editor = ttk.Frame(frame)
        editor.grid(row=3, column=0, sticky='ew', pady=(8, 0))
        ttk.Label(editor, text='宠物名称').pack(side='left', padx=(0, 8))
        edit_name_var = tk.StringVar()
        ttk.Combobox(editor, textvariable=edit_name_var, values=tuple(TASK_IDS), width=28).pack(side='left')
        button_row = ttk.Frame(frame)
        button_row.grid(row=4, column=0, sticky='e', pady=(10, 0))
        draft_selection = {'id': None, 'name': '', 'dirty': False}
        similar_ranks = None

        def find_record(record_id):
            return next(record for record in draft if record['id'] == record_id)

        def refresh_preview(*, recompute_similarity=False):
            nonlocal similar_ranks
            selected_ids = tree.selection()
            unique_records = _first_named_records(draft)
            similar = None
            if similar_var.get():
                if recompute_similarity or similar_ranks is None:
                    similar_ranks = {name: rank for rank, name in enumerate(
                        pet_initializer.find_similar_names(unique_records))}
                similar = similar_ranks
                sort_combo.configure(state='disabled')
                sort_combo.set('相似度')
                descending_button.configure(state='disabled')
            else:
                sort_combo.configure(state='readonly')
                if sort_var.get() == '相似度':
                    sort_var.set('位置')
                descending_button.configure(state='normal')
            visible = []
            for record in unique_records:
                location = _record_location(record)
                if location is None:
                    continue
                name = select_pets.normalize(record.get('name', ''))
                is_empty = not name
                if is_empty and hide_empty_var.get():
                    continue
                if similar is not None and name not in similar:
                    continue
                visible.append(record)
            if similar is not None:
                visible.sort(key=lambda record: (
                    similar.get(select_pets.normalize(record['name']), len(similar)), _record_location(record)))
            elif sort_var.get() == '宠物名称':
                visible.sort(key=lambda record: (
                    not bool(select_pets.normalize(record.get('name', ''))),
                    select_pets.normalize(record.get('name', '')) or '', _record_location(record)))
            else:
                visible.sort(key=lambda record: _record_location(record))
            if similar is None and descending_var.get():
                visible.reverse()
            tree.delete(*tree.get_children())
            for record in visible:
                location = _record_location(record)
                name = select_pets.normalize(record.get('name', '')) or EMPTY_NAME
                tree.insert('', 'end', iid=record['id'], values=(name, _location_text(location)),
                            tags=('empty',) if name == EMPTY_NAME else ('unknown',) if name not in TASK_IDS else ())
            remaining = [record_id for record_id in selected_ids if tree.exists(record_id)]
            if remaining:
                tree.selection_set(remaining)

        def select_preview(_event=None):
            selection = tree.selection()
            if not selection:
                draft_selection.update(id=None, name='', dirty=False)
                edit_name_var.set('')
                return
            record = find_record(selection[0])
            current_name = select_pets.normalize(record.get('name', ''))
            draft_selection.update(id=record['id'], name=current_name, dirty=False)
            edit_name_var.set(current_name)

        def save_preview_edit():
            record_id = draft_selection['id']
            if not record_id:
                return
            new_name = select_pets.normalize(edit_name_var.get().strip())
            if not set_preview_name(record_id, new_name):
                return
            draft_selection.update(name=new_name, dirty=False)
            refresh_preview(recompute_similarity=True)
            if tree.exists(record_id):
                tree.selection_set(record_id)

        def set_preview_name(record_id, name):
            conflict = next((record for record in draft
                             if name and record['id'] != record_id and record['name'] == name), None)
            if conflict is not None:
                position = _location_text(_record_location(conflict))
                if not messagebox.askyesno('确认覆盖宠物名称', f'「{name}」已在{position}。是否移除那条记录并保留当前选中的位置？',
                                           parent=dialog):
                    return False
                draft.remove(conflict)
            find_record(record_id)['name'] = name
            return True

        def reset_preview_edit():
            record_id = draft_selection['id']
            if not record_id:
                return
            baseline = next((record for record in original if record['id'] == record_id), None)
            if baseline and set_preview_name(record_id, baseline.get('name', '')):
                select_preview()
                refresh_preview(recompute_similarity=True)

        def delete_preview_selected():
            selection = tree.selection()
            if not selection:
                return
            selected = set(selection)
            draft[:] = [record for record in draft if record['id'] not in selected]
            draft_selection.update(id=None, name='', dirty=False)
            edit_name_var.set('')
            refresh_preview()

        def finish():
            frame.destroy()
            self.preview = None
            self.outer.pack(fill='both', expand=True)

        def cancel_preview():
            finish()
            self._set_status('已取消导入，旧位置和进度未改动。')

        def import_preview():
            records = _first_named_records(draft)
            try:
                self.progress = pet_store.commit_scan(PROGRESS_PATH, data['window'], records)
            except (OSError, ValueError, KeyError, TypeError) as error:
                messagebox.showerror('导入失败', str(error), parent=dialog)
                return
            finish()
            self.loaded_ok = True
            self.clear_task_editor()
            self.refresh_tasks()
            self.check_initialized()
            imported = pet_store.load_index(PROGRESS_PATH)['records']
            self._set_status(f'已导入 {sum(bool(r["name"]) for r in imported)} 个奇波的位置。')

        ttk.Button(button_row, text='保存', command=save_preview_edit).pack(side='left', padx=4)
        ttk.Button(button_row, text='重置', command=reset_preview_edit).pack(side='left', padx=4)
        ttk.Button(button_row, text='删除所选', command=delete_preview_selected).pack(side='left', padx=4)
        ttk.Button(button_row, text='导入', command=import_preview).pack(side='left', padx=4)
        ttk.Button(button_row, text='取消', command=cancel_preview).pack(side='left', padx=4)
        tree.bind('<<TreeviewSelect>>', select_preview)
        tree.bind('<Control-a>', lambda _event: _select_all_tree_rows(tree))
        tree.bind('<Control-A>', lambda _event: _select_all_tree_rows(tree))
        sort_combo.bind('<<ComboboxSelected>>', lambda _event: refresh_preview())
        refresh_preview()

    def refresh_processes(self):
        previous = self.selected_window()
        # Do not offer this manager (including its settings dialogs) as a game window.
        self.processes = [(hwnd, title) for hwnd, title in calibration.list_windows()
                          if self._pid_for(hwnd) != os.getpid()]
        self.window_combo['values'] = [f'{title}  [PID {self._pid_for(hwnd)}]' for hwnd, title in self.processes]
        if self.processes:
            index = next((i for i, item in enumerate(self.processes) if item == previous), None)
            if index is None:
                index = next((i for i, (_, title) in enumerate(self.processes)
                              if 'azurpromilia' in title.lower()), 0)
            self.window_combo.current(index)
        else:
            self.window_combo.set('')
        self.status_var.set(f'找到 {len(self.processes)} 个可见窗口')
        self.check_initialized()

    @staticmethod
    def _pid_for(hwnd):
        process_id = calibration.wintypes.DWORD()
        calibration.user32.GetWindowThreadProcessId(hwnd, calibration.ctypes.byref(process_id))
        return process_id.value

    def selected_window(self):
        index = self.window_combo.current()
        return self.processes[index] if 0 <= index < len(self.processes) else None

    def _game_window_alive(self, selected):
        if selected is None:
            return False
        hwnd, title = selected
        try:
            windows = calibration.list_windows()
        except OSError:
            return True
        return any(handle == hwnd and window_title == title for handle, window_title in windows)

    def ensure_game_window(self):
        selected = self.selected_window()
        if self._game_window_alive(selected):
            return selected
        if hasattr(self, 'refresh_processes') and hasattr(self, 'window_combo'):
            self.refresh_processes()
            rebound = self.selected_window()
            if rebound is not None:
                return rebound
        return selected

    def create_task(self):
        if not self.loaded_ok or self.process is not None or self.preview is not None:
            return
        if len(getattr(self, 'editing_names', [])) > 1:
            self._save_bulk_progress()
            return
        if not self.editing_slot or self.editing_name not in TASK_IDS:
            return
        count = self._read_editor_count()
        if count is not None:
            self._save_slot_edit(self.editing_name, count)

    def _read_editor_count(self):
        try:
            count = int(self.count_var.get().strip())
        except ValueError:
            messagebox.showwarning('任务进度无效', f'请输入 0 到 {select_pets.GOAL} 之间的整数。', parent=self.root)
            return None
        if not 0 <= count <= select_pets.GOAL:
            messagebox.showwarning('任务进度无效', f'请输入 0 到 {select_pets.GOAL} 之间的整数。', parent=self.root)
            return None
        return count

    def _save_bulk_progress(self):
        names = list(self.editing_names)
        count = self._read_editor_count()
        if count is None:
            return
        old_progress = self.progress.copy()
        for name in names:
            self.progress[name] = count
        if not self.save_tasks():
            self.progress = old_progress
            return
        self.editing_names = list(names)
        self.refresh_tasks()
        selected = [iid for iid, name in self._slot_names.items() if name in names]
        self.tree.selection_set(selected)
        self.status_var.set(f'已保存 {len(names)} 个任务的进度：{count}/{select_pets.GOAL}。')
        if len(selected) > 1:
            self.on_task_selected()

    def _read_editor_location(self):
        values = tuple(var.get().strip() for var in (self.house_var, self.row_var, self.column_var))
        unset = [value in ('', '无') for value in values]
        if all(unset):
            return None
        if any(unset):
            raise ValueError('位置请全部留空或选择“无”，也可以填写完整的栏、行、列。')
        try:
            house, row, column = map(int, values)
        except ValueError:
            raise ValueError('位置只能填写整数栏号、行号和列号。') from None
        pages = self.settings['max_pages']
        if not (1 <= house <= pages and 1 <= row <= GRID_ROWS and 1 <= column <= GRID_COLUMNS):
            raise ValueError(f'位置范围为栏号 1～{pages}、行号 1～{GRID_ROWS}、列号 1～{GRID_COLUMNS}。')
        return house, row, column

    def _save_slot_edit(self, name, count):
        """Update one fixed task; position changes cannot create or rename tasks."""
        if self.process is not None or not self.loaded_ok or name not in TASK_IDS:
            return
        old_location = self.editing_location
        status = self.editor_status_var.get().strip()
        if status not in pet_store.STATUSES:
            messagebox.showwarning('状态无效', '请从三种状态中选择一个。', parent=self.root)
            return
        try:
            location = self._read_editor_location() if status == pet_store.STATUS_OWNED else None
        except ValueError as error:
            messagebox.showwarning('位置无效', str(error), parent=self.root)
            return
        if status == pet_store.STATUS_OWNED and location is None:
            messagebox.showwarning('位置无效', '状态为已拥有时，请填写完整的栏、行、列。', parent=self.root)
            return
        if status == pet_store.STATUS_LOCKED:
            count = 0
        old_progress = self.progress.copy()
        try:
            data = pet_store.load_pet_data(PROGRESS_PATH)
            if data.get('initialized') or location is not None or old_location is not None:
                data = pet_store.load_index(PROGRESS_PATH)
            records = data['records']
            positions = _position_map(records)
            previous = positions.get(old_location)
            target = positions.get(location)
            conflicts = []
            if target is not None and target is not previous:
                occupant = select_pets.normalize(target['name'])
                if occupant and occupant != name:
                    conflicts.append(f'{_location_text(location)}已有「{occupant}」，覆盖后会保留该任务的进度并清除其位置。')
            if conflicts and not messagebox.askyesno(
                    '确认覆盖任务', '\n'.join(conflicts) + '\n\n是否继续覆盖？', parent=self.root):
                return
            if previous is not None or location is not None:
                if previous is not None and previous is not target:
                    previous['name'] = ''
                if location is not None:
                    if target is None:
                        house, row, column = location
                        target = {'id': uuid.uuid4().hex, 'page': house, 'row': row, 'column': column,
                                  'viewport': 'bottom' if row > 4 else 'top'}
                        records.append(target)
                    target['name'] = name
                for order, record in enumerate(records):
                    record['scan_order'] = order
            unlocked = dict(data.get('catalog_unlocked') or {})
            unlocked[name] = status != pet_store.STATUS_LOCKED
            data['catalog_unlocked'] = unlocked
            self.progress[name] = count
            if not self.save_tasks(data=data):
                self.progress = old_progress
                return
        except (OSError, ValueError, KeyError, TypeError) as error:
            messagebox.showerror('保存任务失败', str(error), parent=self.root)
            return
        self.clear_task_editor()
        self.refresh_tasks()
        saved_location = _location_text(location) or '空'
        self.status_var.set(f'已保存任务，状态为{status}，位置为{saved_location}。')

    def apply_task_edit(self):
        self.create_task()

    def clear_task_editor(self):
        self.editing_slot = False
        self.editing_name = None
        self.editing_names = []
        self.editing_location = None
        self._set_editor_values('', '0')
        self.editor_status_var.set('')
        self._clear_position_vars()
        self.tree.selection_remove(self.tree.selection())
        self._update_new_task_button()

    def _set_position_vars(self, location):
        self.house_var.set(str(location[0])); self.row_var.set(str(location[1])); self.column_var.set(str(location[2]))

    def _clear_position_vars(self):
        self.house_var.set(''); self.row_var.set(''); self.column_var.set('')

    def _set_position_state(self, state):
        for widget in (self.house_combo, self.row_combo, self.column_combo): widget.configure(state=state)

    def _set_editor_values(self, name, count):
        self._suspend_editor_events = True
        try:
            self.name_var.set(name)
            self.count_var.set(count)
        finally:
            self._suspend_editor_events = False

    def on_editor_changed(self, *_args):
        if self._suspend_editor_events:
            return
        self._update_new_task_button()

    def on_editor_status_changed(self):
        status = self.editor_status_var.get()
        if status == pet_store.STATUS_LOCKED:
            self.count_var.set('0')
        if status != pet_store.STATUS_OWNED:
            self._clear_position_vars()
        elif self.editing_location is not None:
            self._set_position_vars(self.editing_location)
        self._update_new_task_button()

    def _update_new_task_button(self):
        bulk_edit = len(getattr(self, 'editing_names', [])) > 1
        editing = self.editing_slot or bulk_edit
        enabled = self.loaded_ok and editing and self.process is None
        self.new_task_button.configure(state='normal' if enabled else 'disabled')
        self.name_entry.configure(state='readonly')
        locked = (not bulk_edit) and self.editor_status_var.get() == pet_store.STATUS_LOCKED
        self.count_entry.configure(state='normal' if enabled and not locked else 'disabled')
        self.status_combo.configure(state='readonly' if enabled and not bulk_edit else 'disabled')
        owned = self.editor_status_var.get() == pet_store.STATUS_OWNED
        self._set_position_state(
            'normal' if enabled and not bulk_edit and self.has_warehouse and owned else 'disabled')
        if bulk_edit:
            self.multi_edit_hint.configure(text='正在编辑多个任务进度')
        else:
            self.count_suffix_label.configure(state='normal')
            self.multi_edit_hint.configure(text='')

    def refresh_tasks(self):
        selected_names = set(getattr(self, 'editing_names', []))
        indexed_by_name = {}
        try:
            for record in pet_store.load_index(PROGRESS_PATH)['records']:
                record_name = select_pets.normalize(record.get('name', ''))
                if record_name:
                    indexed_by_name[record_name] = record
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            pass
        try:
            catalog_unlocked = pet_store.load_pet_data(PROGRESS_PATH).get('catalog_unlocked') or {}
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            catalog_unlocked = {}
        names = [name for name in TASK_IDS if name in self.progress]
        search = select_pets.normalize(self.search_var.get().strip())
        if search:
            names = [name for name in names if _matches_search(name, search)]
        if self.hide_completed_var.get():
            names = [name for name in names if self.progress.get(name, 0) < select_pets.GOAL]
        if self.hide_unowned_var.get():
            names = [
                name for name in names
                if _task_status(name, _record_location(indexed_by_name.get(name)), catalog_unlocked)
                == pet_store.STATUS_OWNED
            ]
        if self.sort_var.get() == '宠物名称':
            names.sort(reverse=self.descending_var.get())
        elif self.sort_var.get() == '任务进度':
            names.sort(key=lambda name: (self.progress.get(name, 0), name),
                       reverse=self.descending_var.get())
        elif self.sort_var.get() == '状态':
            order = {pet_store.STATUS_LOCKED: 0, pet_store.STATUS_UNOWNED: 1, pet_store.STATUS_OWNED: 2}
            names.sort(key=lambda name: (
                order[_task_status(name, _record_location(indexed_by_name.get(name)), catalog_unlocked)],
                name,
            ), reverse=self.descending_var.get())
        elif self.sort_var.get() == '位置':
            names.sort(key=lambda name: (
                (_record_location(indexed_by_name.get(name))
                 if _task_status(name, _record_location(indexed_by_name.get(name)), catalog_unlocked)
                 == pet_store.STATUS_OWNED else None)
                or (pet_initializer.PAGE_LIMIT + 1, GRID_ROWS + 1, GRID_COLUMNS + 1), name,
            ), reverse=self.descending_var.get())
        scroll = self.tree.yview()
        self.tree.delete(*self.tree.get_children())
        self._slot_names = {}
        self._slot_records = {}
        for index, name in enumerate(names):
            iid = f'task-{index}'
            self._slot_names[iid] = name
            self._slot_records[iid] = indexed_by_name.get(name)
            location = _record_location(self._slot_records[iid])
            status = _task_status(name, location, catalog_unlocked)
            position = _location_text(location) if status == pet_store.STATUS_OWNED else ''
            tags = ('locked',) if status == pet_store.STATUS_LOCKED else (
                ('unowned',) if status == pet_store.STATUS_UNOWNED else ())
            self.tree.insert('', 'end', iid=iid,
                             values=(
                                 name,
                                 '/'.join(TASK_IDS[name]),
                                 status,
                                 position,
                                 f'{self.progress.get(name, 0)}/{select_pets.GOAL}',
                             ),
                             tags=tags)
        selected = [iid for iid, name in self._slot_names.items() if name in selected_names]
        if selected:
            self.tree.selection_set(selected)
            self.root.after_idle(self.on_task_selected)
        if scroll and scroll[0]:
            self.tree.yview_moveto(scroll[0])
        self._refresh_eta_display()

    def set_sort(self, field):
        self.sort_var.set(field)
        if field == '图鉴顺序':
            self.descending_var.set(False)
            self.descending_check.configure(state='disabled')
        else:
            self.descending_check.configure(state='normal')
        self.refresh_tasks()

    def on_tree_click(self, event):
        row = self.tree.identify_row(event.y)
        if row and row in self.tree.selection():
            self.tree.selection_remove(row)
            self.root.after_idle(self.on_task_selected)
            return 'break'
        return None

    def on_global_click(self, event):
        widget = event.widget
        if widget is self.tree or str(widget).startswith(str(self.tree)):
            return
        # Keep the selected task active while interacting with its editor or other UI.
        # Clearing selection here fires <<TreeviewSelect>> and resets the editor to create mode.

    def on_task_selected(self, _event=None):
        selection = self.tree.selection()
        self.editing_names = [self._slot_names.get(iid, '') for iid in selection
                              if self._slot_names.get(iid)]
        if len(selection) > 1:
            self.editing_name = None
            self.editing_location = None
            self.editing_slot = False
            self.create_frame.configure(text='图鉴数据手动编辑')
            self._set_editor_values('*', '*')
            self.editor_status_var.set('')
            self.name_entry.configure(state='disabled')
            self._set_position_state('disabled')
            self.count_entry.configure(state='normal')
            self.multi_edit_hint.configure(text='正在编辑多个任务进度')
            self.new_task_button.configure(text='保存')
            self._update_new_task_button()
            return
        if len(selection) == 1:
            iid = selection[0]
            name = getattr(self, '_slot_names', {}).get(iid, '')
            indexed_record = self._slot_records.get(iid)
            location = _record_location(indexed_record) if indexed_record else None
            try:
                catalog_unlocked = pet_store.load_pet_data(PROGRESS_PATH).get('catalog_unlocked') or {}
            except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
                catalog_unlocked = {}
            status = _task_status(name, location, catalog_unlocked)
            self.editing_name = name or None
            self.editing_location = location if status == pet_store.STATUS_OWNED else None
            self.editing_slot = True
            self.create_frame.configure(text='图鉴数据手动编辑')
            self._set_editor_values(name, str(self.progress.get(name, 0)))
            self.editor_status_var.set(status)
            self.name_entry.configure(state='normal')
            self.count_entry.configure(state='normal')
            self.count_suffix_label.configure(state='normal')
            self.multi_edit_hint.configure(text='')
            if self.editing_location is None:
                self._clear_position_vars()
            else:
                self._set_position_vars(self.editing_location)
            self._set_position_state('normal')
            self.new_task_button.configure(text='保存')
            self._update_new_task_button()
        else:
            self.editing_name = None
            self.editing_names = []
            self.editing_slot = False
            self.create_frame.configure(text='图鉴数据手动编辑')
            self._set_position_state('normal')
            self._set_editor_values('', '0')
            self.editor_status_var.set('')
            self.name_entry.configure(state='normal')
            self.count_entry.configure(state='normal')
            self.count_suffix_label.configure(state='normal')
            self.multi_edit_hint.configure(text='')
            self._clear_position_vars()
            self._set_position_state('normal')
            self._update_new_task_button()

    def on_mousewheel(self, event):
        self.tree.yview_scroll(-1 if event.delta > 0 else 1, 'units')
        return 'break'

    def start_task(self):
        if self.process is not None or self.preview is not None:
            return
        selected = self.ensure_game_window()
        if selected is None:
            messagebox.showwarning('未选择游戏', '请先选择游戏窗口并刷新窗口列表。', parent=self.root)
            return
        config_path = calibration.CONFIG_PATH
        if not config_path.exists():
            messagebox.showerror('缺少区域标定', f'找不到区域配置：\n{config_path}\n\n请先运行 ocr_region_check.py 完成游戏窗口截图标定。', parent=self.root)
            return
        try:
            title, _, regions = select_pets.load_config(config_path)
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
            messagebox.showerror('区域配置无效', str(error), parent=self.root)
            return
        if title != selected[1]:
            messagebox.showerror('窗口不匹配', f'选中的游戏窗口是「{selected[1]}」，但区域标定保存的是「{title}」。', parent=self.root)
            return
        missing = [label for name, label in calibration.RUN_REGIONS if name not in regions]
        if missing:
            messagebox.showwarning('缺少挑战区域', '请先点击「仓库区域标定」补全以下区域：\n' + '\n'.join(missing), parent=self.root)
            return
        try:
            index = pet_store.load_index(PROGRESS_PATH)
            if index['window']['title'] != title:
                raise ValueError('宠物位置索引与当前游戏窗口不匹配。')
            visible_order = [self.tree.item(iid, 'values')[0] for iid in self.tree.get_children()]
            indexed_names = {select_pets.normalize(record['name']) for record in index['records']
                             if record['page'] <= self.settings['max_pages']}
            catalog_unlocked = pet_store.load_pet_data(PROGRESS_PATH).get('catalog_unlocked') or {}
            targets = [select_pets.normalize(name) for name in visible_order
                       if select_pets.normalize(name) in indexed_names
                       and catalog_unlocked.get(select_pets.normalize(name)) is not False
                       and self.progress.get(select_pets.normalize(name), 0) < select_pets.GOAL]
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
            messagebox.showerror('初始化数据无效', str(error), parent=self.root)
            self.check_initialized()
            return
        if not targets:
            messagebox.showwarning('任务不足', '当前显示的列表中没有同时具备位置且进度未满的宠物任务。', parent=self.root)
            return
        command = [sys.executable, str(RUNNER_PATH), '--regions', str(config_path),
                   '--pet-data', str(PROGRESS_PATH), '--window-title', selected[1],
                   '--max-pages', str(self.settings['max_pages']),
                   '--page-turn-interval', str(self.settings['page_turn_interval']),
                   '--image-match-confidence', str(self.settings['image_match_confidence'])]
        for key in select_pets.DEFAULT_CHALLENGE_DELAYS:
            command.extend(('--' + key.replace('_', '-'), str(self.settings[key])))
        command.extend(('--esc-retry-count', str(self.settings['esc_retry_count'])))
        if self.smart_match_var.get():
            command.append('--smart-match')
        for name in targets:
            command.extend(('--target', name))
        if self.settings['debug']:
            command.append('--debug')
        if self.settings['humanize']:
            command.append('--humanize')
        run_dir = None
        try:
            run_dir = self._begin_run('challenge')
            command.extend(('--run-dir', str(run_dir)))
            self.process = subprocess.Popen(command, cwd=str(RUNNER_PATH.parent),
                                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                            text=True, encoding='utf-8', errors='replace',
                                            bufsize=1,
                                            env={**os.environ, 'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8'},
                                            creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError, ValueError) as error:
            self._discard_run(run_dir)
            messagebox.showerror('启动失败', str(error), parent=self.root)
            self.process = None
            return
        self._stop_requested = False
        self._forced_stop_requested = False
        self._set_running(True, f'任务运行中… 日志：{self.current_log_path}')
        self._reset_eta()
        threading.Thread(target=self.read_output, args=(self.process,), daemon=True).start()

    def read_output(self, process):
        log_path = getattr(self, 'initialization_log_path', None)
        assert process.stdout is not None
        last_line = ''
        try:
            for line in process.stdout:
                line = line.rstrip()
                if line:
                    last_line = line
                if log_path:
                    with log_path.open('a', encoding='utf-8') as log:
                        log.write(f'[child] {line}\n')
                self.messages.put(('log', line))
        except Exception as error:
            last_line = f'读取子进程输出失败：{error!r}'
            self.messages.put(('log', last_line))
        finally:
            code = process.wait()
            try:
                if log_path:
                    with log_path.open('a', encoding='utf-8') as log:
                        log.write(f'===== 子进程退出码：{code} =====\n')
                elif self._stop_requested:
                    select_pets.release_forward_key()
            finally:
                self.messages.put(('finished', (code, last_line)))

    def poll_messages(self):
        try:
            while True:
                kind, value = self.messages.get_nowait()
                try:
                    self._dispatch_child_message(kind, value)
                except Exception as error:
                    self._set_status(f'界面更新失败：{error}', is_error=True)
        except queue.Empty:
            pass
        if (self.process is not None and not getattr(self, 'is_initializing', False)
                and not getattr(self, 'is_catalog_scan', False)):
            try:
                self._sync_live_task_progress()
            except Exception as error:
                self._set_status(f'界面更新失败：{error}', is_error=True)
        self.root.after(300, self.poll_messages)

    def _dispatch_child_message(self, kind, value):
        if kind == 'log' and value:
            self._set_status(value[:180], is_error=False)
            self._handle_challenge_timing(value)
            if getattr(self, 'is_catalog_scan', False):
                try:
                    self.refresh_catalog_progress()
                except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
                    pass
            return
        if kind != 'finished':
            return
        value, last_line = value
        self.process = None
        is_initializing = bool(getattr(self, 'is_initializing', False))
        is_catalog_scan = bool(getattr(self, 'is_catalog_scan', False))
        failed = (not self._forced_stop_requested and not self._stop_requested and value != 0)
        review_names = (is_initializing and value == 0
                        and not self._stop_requested and not self._forced_stop_requested)
        catalog_completed = (is_catalog_scan and value == 0
                             and not self._stop_requested and not self._forced_stop_requested)
        if is_initializing:
            self.initialization_log_path = None
            self.is_initializing = False
            end_status = ('脚本已强制停止（管理器仍在运行）' if self._forced_stop_requested else
                          '初始化已停止' if self._stop_requested else
                          '扫描完成，等待确认导入' if value == 0 else
                          self._format_failure_status(True, value, last_line))
        elif is_catalog_scan:
            self.is_catalog_scan = False
            end_status = ('脚本已强制停止（管理器仍在运行）' if self._forced_stop_requested else
                          '图鉴扫描已停止' if self._stop_requested else
                          '图鉴扫描完成，进度已写入列表' if value == 0 else
                          f'图鉴扫描失败（退出码 {value}）{(last_line or "")[:140]}')
        else:
            end_status = ('脚本已强制停止（管理器仍在运行）' if self._forced_stop_requested else
                          '任务已停止' if self._stop_requested else
                          '任务已结束' if value == 0 else
                          self._format_failure_status(False, value, last_line))
        self._stop_requested = False
        self._forced_stop_requested = False
        self._set_running(False, end_status, is_error=failed)
        self.check_initialized()
        if is_initializing:
            self.finish_scan(review_names)
            return
        if is_catalog_scan:
            self.finish_catalog_scan(
                catalog_completed, failed=failed, message=last_line or end_status)
            return
        try:
            self.progress = pet_store.load_progress(PROGRESS_PATH)
            self.refresh_tasks()
        except (OSError, ValueError, json.JSONDecodeError) as error:
            self._set_status(
                f'[数据读取失败] 重新读取任务进度失败：{error}（建议检查 pet_data.json 格式）',
                is_error=True,
            )
        else:
            self.loaded_ok = True

    def stop_task(self):
        if not self.process or self.process.poll() is not None:
            self.exit_button.configure(state='disabled')
            return
        if messagebox.askyesno('停止脚本', '确定停止当前自动操作吗？', parent=self.root):
            self._terminate_current_script(forced=False)

    def _terminate_current_script(self, forced):
        """Terminate only the current script child; leave the manager window alive."""
        process = self.process
        if process is None or process.poll() is not None:
            return False
        self._stop_requested = True
        self._forced_stop_requested = forced
        process.terminate()
        self.status_var.set(
            '快捷键已触发，正在强制停止脚本…' if forced else '正在停止任务…')
        return True

    def force_stop_task(self):
        """Stop the running child process immediately without closing the manager."""
        if self._terminate_current_script(forced=True):
            return True
        return False

    def _reset_eta(self):
        self._challenge_started_at = None
        self._challenge_cycle_seconds = None
        self._eta_deadline = None
        self._refresh_eta_display()

    def _eta_target_names(self, data, progress):
        records = data.get('records') or []
        max_pages = int(self.settings.get('max_pages', 20) or 20)
        indexed_names = {
            select_pets.normalize(record.get('name', ''))
            for record in records
            if record.get('page') is not None and int(record['page']) <= max_pages
        }
        unlocked = data.get('catalog_unlocked') or {}
        if hasattr(self, 'tree') and self.tree.get_children():
            visible_order = [
                select_pets.normalize(self.tree.item(iid, 'values')[0])
                for iid in self.tree.get_children()
            ]
        else:
            visible_order = [
                select_pets.normalize(task.get('name', ''))
                for task in data.get('tasks') or []
            ]
        names = []
        seen = set()
        for name in visible_order:
            if (not name or name in seen or name not in indexed_names
                    or unlocked.get(name) is False):
                continue
            if int(progress.get(name, 0) or 0) >= select_pets.GOAL:
                continue
            seen.add(name)
            names.append(name)
        return names

    def _remaining_challenge_rounds(self):
        try:
            data = pet_store.load_pet_data(PROGRESS_PATH)
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            return 0
        progress = dict(data.get('progress') or self.progress or {})
        names = self._eta_target_names(data, progress)
        if not names:
            return 0
        records = [{'name': name} for name in names]
        targets = set(names)
        smart = bool(getattr(self, 'smart_match_var', None) and self.smart_match_var.get())
        rounds = 0
        while True:
            unfinished = select_pets.ordered_task_names(records, progress, targets)
            if not unfinished:
                break
            team = select_pets.choose_team_records(records, progress, targets, smart)
            need = max(select_pets.GOAL - int(progress.get(name, 0) or 0) for name in team)
            if need <= 0:
                break
            rounds += need
            for name in team:
                progress[name] = select_pets.GOAL
        return rounds

    @staticmethod
    def _format_eta(seconds):
        total = max(0, int(round(seconds)))
        hours, remainder = divmod(total, 3600)
        minutes, secs = divmod(remainder, 60)
        return f'{hours:02d}:{minutes:02d}:{secs:02d}'

    def _refresh_eta_display(self):
        if not hasattr(self, 'eta_var'):
            return
        if self._challenge_cycle_seconds is None or self._eta_deadline is None:
            self.eta_var.set('预计完成所有任务时间: 正在计算')
            return
        self.eta_var.set(
            f'预计完成所有任务时间: {self._format_eta(self._eta_deadline - time.time())}')

    def _recompute_eta_deadline(self):
        if self._challenge_cycle_seconds is None or self._challenge_started_at is None:
            self._eta_deadline = None
            return
        self._eta_deadline = (
            self._challenge_started_at
            + self._challenge_cycle_seconds * self._remaining_challenge_rounds()
        )

    def _handle_challenge_timing(self, line):
        if line == '挑战计时：开始挑战':
            self._challenge_started_at = time.time()
            self._refresh_eta_display()
            return
        if line.startswith('本轮进度已保存'):
            now = time.time()
            if self._challenge_started_at is not None:
                self._challenge_cycle_seconds = max(0.0, now - self._challenge_started_at)
            self._challenge_started_at = now
            self._sync_live_task_progress(line)
            self._recompute_eta_deadline()
            self._refresh_eta_display()

    @staticmethod
    def _saved_round_counts(line):
        counts = {}
        body = line.split('：', 1)[-1]
        for part in body.split('、'):
            name, separator, count_text = part.rpartition(' ')
            count_text = count_text.split('/', 1)[0]
            name = select_pets.normalize(name)
            if separator and name in TASK_IDS and count_text.isdigit():
                counts[name] = int(count_text)
        return counts

    def _sync_live_task_progress(self, line=None):
        progress = None
        try:
            progress = pet_store.load_progress(PROGRESS_PATH)
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            progress = None
        if progress is None and line:
            progress = dict(self.progress)
            progress.update(self._saved_round_counts(line))
        if progress is None or progress == self.progress:
            return
        self._apply_live_progress(progress)

    def _apply_live_progress(self, progress):
        previous = self.progress
        self.progress = progress
        needs_rebuild = self.sort_var.get() == '任务进度' or (
            self.hide_completed_var.get() and any(
                previous.get(name, 0) < select_pets.GOAL <= progress.get(name, 0)
                for name in progress
            )
        )
        if needs_rebuild or not self.tree.get_children():
            self.refresh_tasks()
        else:
            for iid in self.tree.get_children():
                values = self.tree.item(iid, 'values')
                if not values:
                    continue
                name = values[0]
                text = f'{int(progress.get(name, 0) or 0)}/{select_pets.GOAL}'
                if values[4] != text:
                    self.tree.set(iid, 'count', text)
        if len(getattr(self, 'editing_names', [])) == 1 and self.editing_name in progress:
            self._set_editor_values(self.editing_name, str(progress[self.editing_name]))

    def _tick_eta(self):
        self._refresh_eta_display()
        self.root.after(1000, self._tick_eta)

    def poll_stop_hotkey(self):
        """Poll the configured global chord so it works while the game is focused."""
        try:
            is_pressed = _hotkey_is_pressed(
                self.settings['stop_hotkey'], ctypes.windll.user32.GetAsyncKeyState,
            )
        except (AttributeError, OSError, ValueError):
            is_pressed = False
        if is_pressed and not self._stop_hotkey_was_pressed:
            self.force_stop_task()
        self._stop_hotkey_was_pressed = is_pressed
        self.root.after(50, self.poll_stop_hotkey)

    def close(self):
        if self.process and self.process.poll() is None:
            messagebox.showwarning('脚本运行中', '请先点击「停止脚本」停止运行，再关闭窗口。', parent=self.root)
            return
        self.root.destroy()

