import os
import tempfile
import tkinter as tk
import tkinter.font as tkfont
import unittest
import uuid
from pathlib import Path
from tkinter import ttk
from unittest.mock import Mock, patch

import desktop
import pet_catalog
import pet_store
import select_pets
import task_manager
import user_data
import warehouse_ui


def grid(name):
    return [
        {'name': name if i == 0 else '', 'id': str(i), 'page': 1, 'row': i // 5 + 1,
         'column': i % 5 + 1, 'viewport': 'top' if i < 20 else 'bottom', 'scan_order': i}
        for i in range(30)
    ]


class WarehouseTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.directory / 'pet_data.json'
        self.window = {'title': 'Test', 'client_width': 1920, 'client_height': 1080}

    def test_catalog_keeps_numbered_species_but_combines_only_two_ocr_collisions(self):
        self.assertEqual(len(pet_catalog.SPECIES), 216)
        self.assertEqual(len(pet_catalog.TASK_IDS), 214)
        self.assertEqual({k: v for k, v in pet_catalog.TASK_IDS.items() if len(v) > 1},
                         {'苗鸡': ['012', '012A'], '菜鸡': ['013', '013A']})
        self.assertEqual(pet_catalog.TASK_IDS['乌尔'], ['083A'])
        self.assertEqual(pet_catalog.TASK_IDS['乌尔·狼神降临'], ['083B'])
        self.assertEqual(list(pet_catalog.TASK_IDS)[-2:], ['绒心布里尼', '丝绒'])
        self.assertEqual(pet_store.normalize('星彩异色乌尔・狼神降临'), '乌尔·狼神降临')

    def test_prepares_defaults_without_overwriting_custom_calibration(self):
        desktop.prepare_profiles(None, self.directory)
        path = self.directory / 'ocr_debug' / 'regions.json'
        title, size, regions = select_pets.load_config(path)
        self.assertEqual(size, (1920, 1080))
        self.assertEqual(len(regions), 17)
        catalog_path = self.directory / 'ocr_debug' / 'catalog_regions.json'
        self.assertTrue(catalog_path.is_file())
        _, catalog_size, catalog_regions = select_pets.load_config(catalog_path)
        self.assertEqual(catalog_size, (1920, 1080))
        self.assertEqual(len(catalog_regions), 6)
        warehouse_ui.save_regions(path, title, (1280, 720), {
            'pet_page_number': {'left': 20, 'top': 30, 'width': 20, 'height': 20}})
        desktop.prepare_profiles(None, self.directory)
        _, _, changed = select_pets.load_config(path)
        self.assertEqual(changed.pop('pet_page_number'), (30, 45, 60, 75))
        regions.pop('pet_page_number')
        self.assertEqual(changed, regions)

    def test_old_database_is_replaced_by_the_fixed_catalog(self):
        user_data.write_json(self.path, {
            'schema_version': 1, 'initialized': True, 'records': [],
            'progress': {'旧记录': 47},
        })
        legacy = self.directory / 'pet_progress.json'
        user_data.write_json(legacy, {'旧记录': 47})
        desktop.prepare_profiles(None, self.directory)
        self.assertFalse(legacy.exists())
        self.assertEqual(pet_store.load_progress(self.path), dict.fromkeys(pet_catalog.TASK_IDS, 0))
        stored = pet_store.read_json(self.path)
        self.assertEqual(stored['catalog_version'], 1)
        self.assertEqual([task['name'] for task in stored['tasks']], list(pet_catalog.TASK_IDS))
        self.assertEqual({task['status'] for task in stored['tasks']}, {'未拥有'})

    def test_import_replaces_locations_not_counts_or_task_names(self):
        pet_store.initialize_catalog(self.path)
        progress = pet_store.load_progress(self.path)
        progress.update({'苗鸡': 17, '乌尔': 50, '乌尔·狼神降临': 34})
        pet_store.save_progress(self.path, progress)
        pet_store.commit_scan(self.path, self.window, grid('异色苗鸡'))
        self.assertEqual(pet_store.load_index(self.path)['records'][0]['name'], '苗鸡')
        pet_store.commit_scan(self.path, self.window, grid('星彩乌尔·狼神降临'))
        pet_store.initialize_catalog(self.path)
        self.assertEqual(pet_store.load_progress(self.path), progress)
        self.assertEqual([r['name'] for r in pet_store.load_index(self.path)['records'] if r['name']],
                         ['乌尔·狼神降临'])
        for name in ('识别错名', ''):
            with self.assertRaises(ValueError):
                pet_store.commit_scan(self.path, self.window, grid(name))
        mixed = grid('菜鸡')
        mixed[1]['name'] = '识别错名'
        pet_store.commit_scan(self.path, self.window, mixed)
        self.assertEqual([record['name'] for record in pet_store.load_index(self.path)['records']], ['菜鸡'])
        with patch.object(Path, 'replace', side_effect=PermissionError), self.assertRaises(PermissionError):
            pet_store.commit_scan(self.path, self.window, grid('菜鸡'))
        self.assertEqual(pet_store.load_index(self.path)['records'][0]['name'], '菜鸡')

    def test_forced_stop_and_abandoned_draft_cleanup(self):
        pet_store.initialize_catalog(self.path)
        old = self.path.read_bytes()
        manager = object.__new__(task_manager.TaskManager)
        manager.scan_id = uuid.uuid4()
        abandoned = pet_store.scan_draft_path(self.path, uuid.uuid4())
        current = pet_store.scan_draft_path(self.path, manager.scan_id)
        for path in (abandoned, current):
            user_data.write_json(path, {})
        os.utime(abandoned, (100000, 100000))
        pet_store.cleanup_drafts(self.path)
        self.assertFalse(abandoned.exists())
        self.assertTrue(current.exists())
        with patch.object(task_manager, 'PROGRESS_PATH', self.path):
            manager.finish_scan(False)
        self.assertFalse(current.exists())
        self.assertEqual(self.path.read_bytes(), old)

    def test_catalog_placeholder_entry_is_removed(self):
        self.assertFalse(hasattr(warehouse_ui, 'initialize_catalog'))

    def make_manager(self):
        pet_store.initialize_catalog(self.path)
        self.enterContext(patch.object(task_manager, 'PROGRESS_PATH', self.path))
        self.enterContext(patch.object(user_data, 'SETTINGS_PATH', self.directory / 'settings.json'))
        self.enterContext(patch.object(task_manager.calibration, 'list_windows', return_value=[]))
        self.enterContext(patch.object(task_manager.messagebox, 'showerror', side_effect=AssertionError))
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        return task_manager.TaskManager(root)

    def assert_dialog_over_parent(self, parent, dialog):
        dialog.update_idletasks()
        parent.update_idletasks()
        dialog_cx = dialog.winfo_rootx() + dialog.winfo_width() // 2
        dialog_cy = dialog.winfo_rooty() + dialog.winfo_height() // 2
        if parent.winfo_viewable():
            target_cx = parent.winfo_rootx() + parent.winfo_width() // 2
            target_cy = parent.winfo_rooty() + parent.winfo_height() // 2
        else:
            target_cx = dialog.winfo_screenwidth() // 2
            target_cy = dialog.winfo_screenheight() // 2
        self.assertGreaterEqual(target_cx, dialog.winfo_rootx())
        self.assertLessEqual(target_cx, dialog.winfo_rootx() + dialog.winfo_width())
        self.assertGreaterEqual(target_cy, dialog.winfo_rooty())
        self.assertLessEqual(target_cy, dialog.winfo_rooty() + dialog.winfo_height())
        if (dialog.winfo_width() < parent.winfo_width()
                and dialog.winfo_height() < parent.winfo_height()):
            self.assertLess(abs(dialog_cx - target_cx), 120)
            self.assertLess(abs(dialog_cy - target_cy), 120)
        if (parent.winfo_viewable() and dialog.winfo_width() < dialog.winfo_screenwidth() - 80
                and (parent.winfo_rootx() > 40 or parent.winfo_rooty() > 40)):
            self.assertFalse(dialog.winfo_rootx() <= 8 and dialog.winfo_rooty() <= 8)

    def test_main_window_follows_player_workflow_order(self):
        manager = self.make_manager()
        manager.root.deiconify()
        manager.root.update()
        y = lambda widget: widget.winfo_rooty()
        order = [manager.window_combo, manager.catalog_calibrate_button, manager.tree,
                 manager.warehouse_calibrate_button, manager.create_frame, manager.script_frame,
                 manager.start_button]
        self.assertEqual([y(w) for w in order], sorted(y(w) for w in order))
        self.assertEqual(manager.root.title(), 'kibo-skill-farmer 2.0')
        self.assertEqual(manager.script_frame.cget('text'), '5. 脚本运行')
        self.assertEqual(manager.script_settings_button.cget('text'), '设置脚本')
        self.assertEqual(manager.start_button.cget('text'), '开始脚本')
        self.assertEqual(manager.exit_button.cget('text'), '停止脚本')
        self.assertEqual(manager.eta_var.get(), '预计完成所有任务时间: 正在计算')
        self.assertGreater(manager.eta_label.winfo_rooty(), manager.start_button.winfo_rooty())
        self.assertLess(abs(manager.start_button.winfo_rooty() - manager.smart_button.winfo_rooty()), 8)
        self.assertLess(manager.script_settings_button.winfo_rootx(), manager.start_button.winfo_rootx())
        self.assertLess(manager.start_button.winfo_rootx(), manager.exit_button.winfo_rootx())
        self.assertLess(manager.exit_button.winfo_rootx(), manager.smart_button.winfo_rootx())
        self.assertLess(manager.mascot_label.winfo_rootx(), manager.window_combo.winfo_rootx())
        self.assertTrue(manager.mascot_label.cget('image'))
        self.assertEqual(
            {path.name for path in task_manager.mascot_paths()},
            set(task_manager.MASCOT_NAMES),
        )
        self.assertEqual(manager.game_frame.cget('text'), '1. 游戏进程/窗口选择')
        self.assertEqual(manager.catalog_frame.cget('text'), '2. 图鉴标定与数据扫描')
        self.assertEqual(manager.list_frame.cget('text'), '3. 图鉴-仓库-任务 数据列表')
        self.assertEqual(manager.warehouse_frame.cget('text'), '4. 仓库标定与数据扫描')
        title_font = ttk.Style(manager.root).lookup('MainSection.TLabelframe.Label', 'font')
        self.assertEqual(tkfont.Font(root=manager.root, font=title_font).cget('weight'), 'bold')
        for frame in (manager.game_frame, manager.catalog_frame, manager.list_frame,
                      manager.warehouse_frame, manager.script_frame):
            self.assertEqual(str(frame.cget('style')), 'MainSection.TLabelframe')
        self.assertEqual(manager.catalog_calibrate_button.cget('text'), '图鉴区域标定')
        self.assertEqual(manager.catalog_scan_settings_button.cget('text'), '图鉴数据扫描设置')
        self.assertEqual(manager.catalog_scan_button.cget('text'), '图鉴数据扫描')
        self.assertEqual(manager.warehouse_calibrate_button.cget('text'), '仓库区域标定')
        self.assertEqual(manager.warehouse_scan_settings_button.cget('text'), '仓库数据扫描设置')
        self.assertEqual(manager.warehouse_scan_button.cget('text'), '仓库数据扫描')
        self.assertEqual(manager.create_frame.cget('text'), '图鉴数据手动编辑')
        self.assertEqual(int(manager.tree.cget('height')), 20)
        self.assertEqual(int(manager.status_label.cget('height')), 6)
        status_height = manager.status_label.winfo_height()
        manager.status_var.set('短提示')
        manager.root.update()
        self.assertEqual(manager.status_label.winfo_height(), status_height)
        manager.status_var.set('这是一段很长的底部提示，用来确认高度不会跟着文字变化。' * 8)
        manager.root.update()
        self.assertEqual(manager.status_label.winfo_height(), status_height)
        visible_rows = 0
        for item in manager.tree.get_children():
            if manager.tree.bbox(item):
                visible_rows += 1
        self.assertGreaterEqual(visible_rows, 20)
        first = manager.tree.item('task-0')
        self.assertEqual(first['values'][2], '未拥有')
        self.assertEqual(first['values'][3], '')
        self.assertEqual(tuple(first['tags']), ('unowned',))
        self.assertEqual(tkfont.Font(root=manager.root, font=manager.tree.tag_configure('unowned', 'font')).cget('weight'),
                         'bold')
        manager.tree.focus_set()
        manager.tree.event_generate('<Control-a>')
        manager.root.update()
        self.assertEqual(len(manager.tree.selection()), 214)
        self.assertFalse(hasattr(manager, 'settings_button'))
        self.assertFalse(hasattr(manager, 'delete_tasks_button'))
        self.assertLess(manager.warehouse_scan_settings_button.winfo_rootx(),
                        manager.warehouse_scan_button.winfo_rootx())
        with (patch.object(manager, 'open_catalog_calibration') as catalog_editor,
              patch.object(manager, 'scan_catalog') as catalog_scan_start,
              patch.object(manager, 'open_region_editor') as editor):
            manager.catalog_calibrate_button.invoke()
            catalog_editor.assert_called_once()
            manager.catalog_scan_button.invoke()
            catalog_scan_start.assert_called_once()
            manager.warehouse_calibrate_button.invoke()
            editor.assert_called_once()
        for running in (True, False):
            manager._set_running(running, '')
            for button in (manager.catalog_calibrate_button, manager.catalog_scan_settings_button,
                           manager.catalog_scan_button, manager.warehouse_calibrate_button,
                           manager.warehouse_scan_settings_button, manager.warehouse_scan_button,
                           manager.script_settings_button):
                self.assertEqual(button.instate(['disabled']), running)

    def test_mascot_choice_comes_from_the_available_portraits(self):
        with patch.object(task_manager.random, 'choice', side_effect=lambda items: items[2]) as choice:
            chosen = task_manager.choose_mascot_path()
        choice.assert_called_once()
        self.assertEqual(chosen.name, 'mascot_fairy.png')

    def test_warehouse_scan_settings_replaces_old_settings_dialog(self):
        manager = self.make_manager()
        manager.root.deiconify()
        manager.root.update()
        manager.warehouse_scan_settings_button.invoke()
        dialog = next(window for window in manager.root.winfo_children()
                      if isinstance(window, tk.Toplevel) and window.winfo_exists())
        self.assertEqual(dialog.title(), '仓库数据扫描设置')

        def texts(widget):
            found = []
            try:
                found.append(str(widget.cget('text')))
            except tk.TclError:
                pass
            for child in widget.winfo_children():
                found += texts(child)
            return found

        labels = texts(dialog)
        self.assertIn('初始化相关延迟（秒）', labels)
        self.assertIn('选择奇波相关延迟（秒）', labels)
        self.assertNotIn('游戏中延迟（秒）', labels)
        self.assertNotIn('编辑识别区…', labels)
        self.assertIn('强制停止快捷键', labels)
        self.assertIn('保存并退出', labels)
        self.assertNotIn('保存设置', labels)
        self.assertNotIn('CnOCR 识别模型', labels)
        self.assertNotIn('CnOCR 检测模型', labels)
        self.assertIn('宠物名称最低置信度（0～1）', labels)
        self.assertTrue(manager.settings['debug'])
        self.assertEqual(manager.settings['stop_hotkey'], 'Ctrl+C')
        self.assertTrue(any('CPU 推理' in text or 'GPU 推理' in text for text in labels))
        dialog.update()
        self.assertLess(dialog.winfo_width(), 1000)
        self.assertLess(dialog.winfo_height(), 750)
        self.assert_dialog_over_parent(manager.root, dialog)
        dialog.destroy()

    def test_script_settings_edits_challenge_delays(self):
        manager = self.make_manager()
        manager.root.deiconify()
        manager.root.update()
        manager.script_settings_button.invoke()
        dialog = next(window for window in manager.root.winfo_children()
                      if isinstance(window, tk.Toplevel) and window.winfo_exists())
        self.assertEqual(dialog.title(), '设置脚本')

        def texts(widget):
            found = []
            try:
                found.append(str(widget.cget('text')))
            except tk.TclError:
                pass
            for child in widget.winfo_children():
                found += texts(child)
            return found

        labels = texts(dialog)
        self.assertIn('选择奇波相关延迟（秒）', labels)
        self.assertIn('游戏中延迟（秒）', labels)
        self.assertIn('入场等待', labels)
        self.assertIn('前进时长', labels)
        self.assertIn('Esc 最大尝试次数', labels)
        self.assertIn('界面图片匹配置信度（0～1）', labels)
        self.assertIn('模拟真人行为（操作等待随机减少 0.1 秒或增加最多 0.3 秒）', labels)
        self.assertFalse(manager.settings['humanize'])
        entry_delay = None
        save_button = None
        humanize_box = None

        def collect(widget):
            nonlocal entry_delay, save_button, humanize_box
            try:
                if str(widget.cget('text')) == '入场等待':
                    row = widget.grid_info()['row']
                    parent = widget.master
                    entry_delay = next(
                        child for child in parent.winfo_children()
                        if isinstance(child, ttk.Entry) and child.grid_info().get('row') == row)
                if isinstance(widget, ttk.Button) and widget.cget('text') == '保存并退出':
                    save_button = widget
                if (isinstance(widget, ttk.Checkbutton)
                        and str(widget.cget('text')).startswith('模拟真人行为')):
                    humanize_box = widget
            except tk.TclError:
                pass
            for child in widget.winfo_children():
                collect(child)

        collect(dialog)
        entry_delay.delete(0, 'end')
        entry_delay.insert(0, '0.45')
        humanize_box.invoke()
        save_button.invoke()
        self.assertEqual(manager.settings['entry_delay'], 0.45)
        self.assertTrue(manager.settings['humanize'])
        saved = user_data.read_json(self.directory / 'settings.json')
        self.assertEqual(saved['entry_delay'], 0.45)
        self.assertTrue(saved['humanize'])
        self.assertFalse(dialog.winfo_exists())

    def test_restore_default_buttons_reset_the_five_setting_dialogs(self):
        manager = self.make_manager()
        manager.root.deiconify()
        manager.root.update()
        defaults = manager.factory_settings()
        manager.settings['entry_delay'] = 0.45
        manager.settings['humanize'] = True
        manager.settings['catalog_recognition_delay'] = 3.5
        manager.settings['recognition_delay'] = 1.6
        user_data.save_settings(manager.settings, self.directory / 'settings.json')

        def buttons(dialog):
            found = []

            def collect(widget):
                try:
                    if isinstance(widget, ttk.Button):
                        found.append(widget)
                except tk.TclError:
                    pass
                for child in widget.winfo_children():
                    collect(child)

            collect(dialog)
            return found

        def open_dialog(button, title):
            button.invoke()
            manager.root.update()
            return next(window for window in manager.root.winfo_children()
                        if isinstance(window, tk.Toplevel) and window.winfo_exists()
                        and window.title() == title)

        script = open_dialog(manager.script_settings_button, '设置脚本')
        restore = next(button for button in buttons(script) if button.cget('text') == '恢复默认值')
        restore.invoke()
        entry_delay = None

        def find_entry(widget):
            nonlocal entry_delay
            try:
                if str(widget.cget('text')) == '入场等待':
                    row = widget.grid_info()['row']
                    entry_delay = next(
                        child for child in widget.master.winfo_children()
                        if isinstance(child, ttk.Entry) and child.grid_info().get('row') == row)
            except tk.TclError:
                pass
            for child in widget.winfo_children():
                find_entry(child)

        find_entry(script)
        self.assertEqual(entry_delay.get(), str(defaults['entry_delay']))
        self.assertEqual(manager.settings['entry_delay'], 0.45)
        script.destroy()

        catalog_settings = open_dialog(manager.catalog_scan_settings_button, '图鉴数据扫描设置')
        next(button for button in buttons(catalog_settings) if button.cget('text') == '恢复默认值').invoke()
        delay_entry = next(
            child for child in catalog_settings.winfo_children()[0].winfo_children()
            if isinstance(child, ttk.Entry) and child.grid_info().get('row') == 0)
        self.assertEqual(delay_entry.get(), str(defaults['catalog_recognition_delay']))
        catalog_settings.destroy()

        warehouse_settings = open_dialog(manager.warehouse_scan_settings_button, '仓库数据扫描设置')
        self.assertTrue(any(button.cget('text') == '恢复默认值' for button in buttons(warehouse_settings)))
        warehouse_settings.destroy()

        regions_path = self.directory / 'regions.json'
        catalog_path = self.directory / 'catalog_regions.json'
        custom = Path('ocr_debug/regions.json').read_text(encoding='utf-8').replace(
            '"left": 459', '"left": 400')
        regions_path.write_text(custom, encoding='utf-8')
        catalog_custom = Path('ocr_debug/catalog_regions.json').read_text(encoding='utf-8').replace(
            '"left": 136', '"left": 100')
        catalog_path.write_text(catalog_custom, encoding='utf-8')
        with (patch.object(manager, 'selected_window', return_value=(123, 'AzurPromilia')),
              patch.object(task_manager.calibration, 'CONFIG_PATH', regions_path),
              patch.object(task_manager.user_data, 'CATALOG_REGIONS_PATH', catalog_path),
              patch.object(task_manager.calibration, 'client_size', return_value=(1920, 1080)),
              patch.object(task_manager.messagebox, 'askyesno', return_value=True)):
            warehouse = open_dialog(manager.warehouse_calibrate_button, '仓库区域标定')
            next(button for button in buttons(warehouse) if button.cget('text') == '恢复默认值').invoke()
            warehouse.destroy()
            catalog = open_dialog(manager.catalog_calibrate_button, '图鉴区域标定')
            next(button for button in buttons(catalog) if button.cget('text') == '恢复默认值').invoke()
            catalog.destroy()
        self.assertEqual(regions_path.read_bytes(), Path('ocr_debug/regions.json').read_bytes())
        self.assertEqual(catalog_path.read_bytes(), Path('ocr_debug/catalog_regions.json').read_bytes())
        self.assertEqual(user_data.read_json(self.directory / 'settings.json')['entry_delay'], 0.45)

    def test_eta_uses_start_challenge_interval_and_owned_unfinished_tasks(self):
        manager = self.make_manager()
        pet_store.commit_scan(self.path, self.window, [
            {'name': name, 'id': str(index), 'page': 1, 'row': 1, 'column': index + 1,
             'viewport': 'top', 'scan_order': index}
            for index, name in enumerate(('小芽狐', '蓬尾狐', '萝冠灵狐'))
        ])
        manager._load_tasks()
        self.assertEqual(manager.eta_var.get(), '预计完成所有任务时间: 正在计算')
        self.assertEqual(manager._remaining_challenge_rounds(), 50)

        def save_team_progress(count):
            progress = pet_store.load_progress(self.path)
            for name in ('小芽狐', '蓬尾狐', '萝冠灵狐'):
                progress[name] = count
            pet_store.save_progress(self.path, progress)

        with patch.object(task_manager.time, 'time', return_value=1000.0):
            manager._handle_challenge_timing('挑战计时：开始挑战')
            self.assertEqual(manager.eta_var.get(), '预计完成所有任务时间: 正在计算')
        with patch.object(task_manager.time, 'time', return_value=1017.0):
            save_team_progress(1)
            manager._handle_challenge_timing('本轮进度已保存：小芽狐 1/50')
            self.assertEqual(manager._challenge_cycle_seconds, 17.0)
            self.assertEqual(manager._remaining_challenge_rounds(), 49)
            self.assertEqual(manager.eta_var.get(), '预计完成所有任务时间: 00:13:53')
        with patch.object(task_manager.time, 'time', return_value=1028.0):
            save_team_progress(2)
            manager._handle_challenge_timing('本轮进度已保存：小芽狐 2/50')
            self.assertEqual(manager._challenge_cycle_seconds, 11.0)
            self.assertEqual(manager._remaining_challenge_rounds(), 48)
            self.assertEqual(manager.eta_var.get(), '预计完成所有任务时间: 00:08:48')
        with patch.object(task_manager.time, 'time', return_value=1033.0):
            manager._refresh_eta_display()
            self.assertEqual(manager.eta_var.get(), '预计完成所有任务时间: 00:08:43')

    def test_eta_counts_remaining_runs_across_teams(self):
        manager = self.make_manager()
        names = ('小芽狐', '蓬尾狐', '萝冠灵狐', '焰哞哞')
        pet_store.commit_scan(self.path, self.window, [
            {'name': name, 'id': str(index), 'page': 1, 'row': 1, 'column': index + 1,
             'viewport': 'top', 'scan_order': index}
            for index, name in enumerate(names)
        ])
        progress = pet_store.load_progress(self.path)
        for name in names[:3]:
            progress[name] = 30
        pet_store.save_progress(self.path, progress)
        manager._load_tasks()
        self.assertEqual(manager._remaining_challenge_rounds(), 70)
        with patch.object(task_manager.time, 'time', return_value=2000.0):
            manager._handle_challenge_timing('挑战计时：开始挑战')
        with patch.object(task_manager.time, 'time', return_value=2010.0):
            progress = pet_store.load_progress(self.path)
            for name in names[:3]:
                progress[name] = 31
            pet_store.save_progress(self.path, progress)
            manager._handle_challenge_timing('本轮进度已保存：小芽狐 31/50')
            self.assertEqual(manager._remaining_challenge_rounds(), 69)
            self.assertEqual(manager.eta_var.get(), '预计完成所有任务时间: 00:11:30')

    def test_task_list_updates_each_saved_round_while_script_runs(self):
        manager = self.make_manager()
        pet_store.commit_scan(self.path, self.window, [
            {'name': name, 'id': str(index), 'page': 1, 'row': 1, 'column': index + 1,
             'viewport': 'top', 'scan_order': index}
            for index, name in enumerate(('小芽狐', '蓬尾狐', '萝冠灵狐'))
        ])
        manager._load_tasks()

        def row_count(name):
            for iid in manager.tree.get_children():
                values = manager.tree.item(iid, 'values')
                if values[0] == name:
                    return values[4]
            self.fail(f'列表里没有 {name}')

        self.assertEqual(row_count('小芽狐'), '0/50')
        progress = pet_store.load_progress(self.path)
        for name in ('小芽狐', '蓬尾狐', '萝冠灵狐'):
            progress[name] = 8
        pet_store.save_progress(self.path, progress)
        manager.process = Mock(poll=Mock(return_value=None))
        manager.messages.put(('log', '本轮进度已保存：小芽狐 8/50、蓬尾狐 8/50、萝冠灵狐 8/50'))
        manager.poll_messages()
        self.assertEqual(row_count('小芽狐'), '8/50')
        self.assertEqual(row_count('蓬尾狐'), '8/50')
        self.assertEqual(row_count('萝冠灵狐'), '8/50')

        with patch.object(pet_store, 'load_progress', side_effect=OSError('locked')):
            manager.messages.put(('log', '本轮进度已保存：小芽狐 9/50、蓬尾狐 9/50、萝冠灵狐 9/50'))
            manager.poll_messages()
        self.assertEqual(row_count('小芽狐'), '9/50')
        self.assertEqual(manager.progress['萝冠灵狐'], 9)

    def test_warehouse_scan_button_starts_without_dialog_and_calibration_uses_screenshot_editor(self):
        manager = self.make_manager()
        manager.root.deiconify()
        manager.root.update()
        with patch.object(manager, 'initialize') as start:
            manager.warehouse_scan_button.invoke()
            start.assert_called_once_with()
        self.assertEqual(
            manager.warehouse_hint.cget('text'),
            '第一次使用请点击“仓库区域标定”，以示意图为准，作为脚本开始运行的界面！')
        self.assertEqual(str(manager.warehouse_hint.cget('foreground')), '#808080')
        self.assertEqual(
            manager.script_hint.cget('text'),
            '第一次使用请根据本机性能，设置脚本的延迟时间。默认时间做了低性能机型适配，所以效率可能较低')
        self.assertEqual(str(manager.script_hint.cget('foreground')), '#808080')
        self.assertLess(manager.warehouse_hint.winfo_rooty(), manager.warehouse_calibrate_button.winfo_rooty())
        self.assertLess(manager.script_hint.winfo_rooty(), manager.script_settings_button.winfo_rooty())
        hint_texts = []

        def collect_hints(widget):
            try:
                hint_texts.append(str(widget.cget('text')))
            except tk.TclError:
                pass
            for child in widget.winfo_children():
                collect_hints(child)

        collect_hints(manager.root)
        self.assertFalse(any(text.startswith('扫描前请打开奇波小屋') for text in hint_texts))
        regions_path = self.directory / 'regions.json'
        regions_path.write_text(Path('ocr_debug/regions.json').read_text(encoding='utf-8'), encoding='utf-8')
        from PIL import Image
        image = Image.new('RGB', (1920, 1080), 'black')

        def texts(widget):
            found = []
            try:
                found.append(str(widget.cget('text')))
            except tk.TclError:
                pass
            for child in widget.winfo_children():
                found += texts(child)
            return found

        with (patch.object(manager, 'selected_window', return_value=(123, 'AzurPromilia')),
              patch.object(task_manager.calibration, 'CONFIG_PATH', regions_path),
              patch.object(task_manager.calibration, 'OUT_DIR', self.directory),
              patch.object(task_manager.calibration, 'client_size', return_value=(1920, 1080)),
              patch.object(task_manager.calibration, 'capture_for_region_picker', return_value=image) as capture):
            manager.warehouse_calibrate_button.invoke()
            dialogs = [window for window in manager.root.winfo_children()
                       if isinstance(window, tk.Toplevel) and window.winfo_exists()]
            self.assertEqual([dialog.title() for dialog in dialogs], ['仓库区域标定'])
            dialog = dialogs[0]
            self.assert_dialog_over_parent(manager.root, dialog)
            labels = texts(dialog)
            self.assertIn('截取游戏画面', labels)
            self.assertIn('预览界面，请确保您的游戏界面与预览界面一致，然后点击截图按钮！', labels)
            self.assertIn('若游戏分辨率为16 : 9 则不需要重新标定！', labels)
            self.assertIn('保存', labels)
            self.assertIn('退出', labels)
            self.assertTrue(any('宠物栏编号' in text and '[459,204,28,26]' in text for text in labels))
            self.assertNotIn('扫描仓库', labels)
            self.assertNotIn('检查栏号', labels)
            capture.assert_not_called()
            next(button for button in self._buttons(dialog) if button.cget('text') == '截取游戏画面').invoke()
            capture.assert_called_once()
            self.assertIn('游戏画面', texts(dialog))
            canvases = []

            def collect(widget):
                if isinstance(widget, tk.Canvas):
                    canvases.append(widget)
                for child in widget.winfo_children():
                    collect(child)
            collect(dialog)
            preview = next(canvas for canvas in canvases if int(canvas.cget('width')) == 1920)
            self.assertEqual(int(preview.cget('height')), 1080)
            self.assertTrue(any(canvas.find_all() for canvas in canvases))
            dialog.destroy()

    def _buttons(self, widget):
        found = [widget] if isinstance(widget, ttk.Button) else []
        for child in widget.winfo_children():
            found += self._buttons(child)
        return found

    def test_calibration_window_stays_visible_after_immediate_capture(self):
        manager = self.make_manager()
        manager.root.deiconify()
        manager.root.update()
        regions_path = self.directory / 'regions.json'
        regions_path.write_text(Path('ocr_debug/regions.json').read_text(encoding='utf-8'), encoding='utf-8')
        from PIL import Image
        image = Image.new('RGB', (1920, 1080), 'black')
        with (patch.object(manager, 'selected_window', return_value=(123, 'AzurPromilia')),
              patch.object(task_manager.calibration, 'CONFIG_PATH', regions_path),
              patch.object(task_manager.calibration, 'OUT_DIR', self.directory),
              patch.object(task_manager.calibration, 'activate_window'),
              patch.object(task_manager.calibration, 'foreground_window', return_value=123),
              patch.object(task_manager.calibration, 'client_size', return_value=(1920, 1080)),
              patch.object(task_manager.calibration, 'client_to_screen', return_value=1),
              patch.object(task_manager.calibration.ImageGrab, 'grab', return_value=image)):
            manager.warehouse_calibrate_button.invoke()
            dialog = next(window for window in manager.root.winfo_children()
                          if isinstance(window, tk.Toplevel) and window.title() == '仓库区域标定')
            self.assertTrue(dialog.winfo_viewable())
            self.assertEqual(dialog.state(), 'normal')
            next(button for button in self._buttons(dialog) if button.cget('text') == '截取游戏画面').invoke()
            self.assertTrue(dialog.winfo_viewable())
            dialog.destroy()

    def test_non_16_by_9_window_zeros_displayed_calibration_without_deleting_defaults(self):
        manager = self.make_manager()
        regions_path = self.directory / 'regions.json'
        original = Path('ocr_debug/regions.json').read_bytes()
        regions_path.write_bytes(original)
        from PIL import Image
        image = Image.new('RGB', (1600, 1000), 'black')

        def texts(widget):
            found = []
            try:
                found.append(str(widget.cget('text')))
            except tk.TclError:
                pass
            for child in widget.winfo_children():
                found += texts(child)
            return found

        with (patch.object(manager, 'selected_window', return_value=(123, 'AzurPromilia')),
              patch.object(task_manager.calibration, 'CONFIG_PATH', regions_path),
              patch.object(task_manager.calibration, 'OUT_DIR', self.directory),
              patch.object(task_manager.calibration, 'client_size', return_value=(1600, 1000)),
              patch.object(task_manager.calibration, 'capture_for_region_picker', return_value=image)):
            manager.warehouse_calibrate_button.invoke()
            dialog = next(window for window in manager.root.winfo_children()
                          if isinstance(window, tk.Toplevel) and window.title() == '仓库区域标定')
            labels = texts(dialog)
            self.assertTrue(any(text.endswith('[0,0,0,0]') for text in labels))
            self.assertFalse(any('[459,204,28,26]' in text for text in labels))
            dialog.destroy()
        self.assertEqual(regions_path.read_bytes(), original)

    def test_closed_game_window_keeps_saved_calibration_instead_of_zeros(self):
        manager = self.make_manager()
        regions_path = self.directory / 'regions.json'
        catalog_path = self.directory / 'catalog_regions.json'
        regions_path.write_text(Path('ocr_debug/regions.json').read_text(encoding='utf-8'), encoding='utf-8')
        catalog_path.write_text(Path('ocr_debug/catalog_regions.json').read_text(encoding='utf-8'), encoding='utf-8')

        def texts(widget):
            found = []
            try:
                found.append(str(widget.cget('text')))
            except tk.TclError:
                pass
            for child in widget.winfo_children():
                found += texts(child)
            return found

        with (patch.object(manager, 'selected_window', return_value=(262358, 'AzurPromilia')),
              patch.object(task_manager.calibration, 'CONFIG_PATH', regions_path),
              patch.object(task_manager.user_data, 'CATALOG_REGIONS_PATH', catalog_path),
              patch.object(task_manager.calibration, 'list_windows', return_value=[]),
              patch.object(task_manager.calibration, 'client_size',
                           side_effect=RuntimeError('所选窗口已关闭或隐藏，请重新选择。'))):
            manager.warehouse_calibrate_button.invoke()
            warehouse = next(window for window in manager.root.winfo_children()
                             if isinstance(window, tk.Toplevel) and window.title() == '仓库区域标定')
            warehouse_labels = texts(warehouse)
            self.assertTrue(any('[459,204,28,26]' in text for text in warehouse_labels))
            self.assertFalse(any(text.endswith('[0,0,0,0]') for text in warehouse_labels))
            warehouse.destroy()
            manager.catalog_calibrate_button.invoke()
            catalog = next(window for window in manager.root.winfo_children()
                           if isinstance(window, tk.Toplevel) and window.title() == '图鉴区域标定')
            catalog_labels = texts(catalog)
            self.assertTrue(any('[136,144,1642,786]' in text for text in catalog_labels))
            self.assertFalse(any(text.endswith('[0,0,0,0]') for text in catalog_labels))
            catalog.destroy()
        self.assertEqual(regions_path.read_text(encoding='utf-8'),
                         Path('ocr_debug/regions.json').read_text(encoding='utf-8'))
        self.assertEqual(catalog_path.read_text(encoding='utf-8'),
                         Path('ocr_debug/catalog_regions.json').read_text(encoding='utf-8'))

    def test_warehouse_scan_rebinds_after_the_game_window_is_recreated(self):
        manager = self.make_manager()
        manager.processes = [(262358, 'AzurPromilia')]
        manager.window_combo['values'] = ['AzurPromilia  [PID 1]']
        manager.window_combo.current(0)
        launched = {}

        def fake_popen(command, **_kwargs):
            launched['command'] = command
            process = Mock()
            process.stdout = []
            process.poll.return_value = 0
            return process

        with (patch.object(task_manager.calibration, 'list_windows',
                           return_value=[(1114670, 'AzurPromilia')]),
              patch.object(manager, '_pid_for', return_value=11080),
              patch.object(task_manager.select_pets, 'load_config',
                           return_value=('AzurPromilia', (1920, 1080),
                                         {key: (1, 2, 3, 4) for key, _ in task_manager.calibration.WAREHOUSE_REGIONS})),
              patch.object(task_manager.subprocess, 'Popen', side_effect=fake_popen),
              patch.object(task_manager.threading, 'Thread'),
              patch.object(task_manager.log_retention, 'begin_run', return_value=self.directory / 'run')):
            (self.directory / 'run').mkdir()
            manager.initialize()

        self.assertEqual(manager.selected_window(), (1114670, 'AzurPromilia'))
        self.assertIn('--hwnd', launched['command'])
        self.assertEqual(launched['command'][launched['command'].index('--hwnd') + 1], '1114670')

    def test_calibration_scales_saved_regions_to_current_16_by_9_window(self):
        manager = self.make_manager()
        regions_path = self.directory / 'regions.json'
        original = Path('ocr_debug/regions.json').read_bytes()
        regions_path.write_bytes(original)
        from PIL import Image
        image = Image.new('RGB', (1280, 720), 'black')

        def texts(widget):
            found = []
            try:
                found.append(str(widget.cget('text')))
            except tk.TclError:
                pass
            for child in widget.winfo_children():
                found += texts(child)
            return found

        with (patch.object(manager, 'selected_window', return_value=(123, 'AzurPromilia')),
              patch.object(task_manager.calibration, 'CONFIG_PATH', regions_path),
              patch.object(task_manager.calibration, 'OUT_DIR', self.directory),
              patch.object(task_manager.calibration, 'client_size', return_value=(1280, 720)),
              patch.object(task_manager.calibration, 'capture_for_region_picker', return_value=image)):
            manager.warehouse_calibrate_button.invoke()
            dialog = next(window for window in manager.root.winfo_children()
                          if isinstance(window, tk.Toplevel) and window.title() == '仓库区域标定')
            labels = texts(dialog)
            self.assertTrue(any('宠物栏编号' in text and '[306,136,19,17]' in text for text in labels))
            self.assertFalse(any('[459,204,28,26]' in text for text in labels))
            dialog.destroy()
        self.assertEqual(regions_path.read_bytes(), original)

    def test_tk_preview_cancel_then_import_and_bulk_edit(self):
        manager = self.make_manager()
        manager.root.deiconify()
        pet_store.commit_scan(self.path, self.window, grid('苗鸡'))
        manager.refresh_tasks()
        before = self.path.read_bytes()
        self.assertEqual(len(manager.tree.get_children()), 214)
        self.assertEqual(manager.tree.item('task-11', 'values')[:2], ('苗鸡', '012/012A'))
        manager.settings['max_pages'] = 1
        for action in ('取消', '导入'):
            manager.scan_id = uuid.uuid4()
            draft = grid('星彩菜鸡')
            draft[1]['name'] = '识别错名'
            pet_store.save_scan_draft(self.path, 'Test', (1920, 1080), draft, manager.scan_id)
            manager.finish_scan(True)
            manager.root.update()
            preview_tree = next(child for child in manager.preview.winfo_children()
                                if isinstance(child, ttk.Treeview))
            preview_tree.focus_set()
            preview_tree.event_generate('<Control-a>')
            manager.root.update()
            self.assertEqual(len(preview_tree.selection()), len(preview_tree.get_children()))
            buttons = {button.cget('text'): button for row in manager.preview.winfo_children()
                       for button in row.winfo_children() if isinstance(button, ttk.Button)}
            buttons[action].invoke()
            self.assertIsNone(manager.preview)
            if action == '取消':
                self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual([record['name'] for record in pet_store.load_index(self.path)['records']], ['菜鸡'])
        manager.refresh_tasks()
        owned = next(iid for iid, name in manager._slot_names.items() if name == '菜鸡')
        missing = next(iid for iid, name in manager._slot_names.items() if name == '苗鸡')
        self.assertEqual(manager.tree.item(owned, 'values')[2], '已拥有')
        self.assertEqual(manager.tree.item(owned, 'values')[3], '1号1行1列')
        self.assertEqual(manager.tree.item(missing, 'values')[2], '未拥有')
        self.assertEqual(manager.tree.item(missing, 'values')[3], '')
        self.assertEqual(tuple(manager.tree.item(missing, 'tags')), ('unowned',))
        self.assertFalse(list(self.directory.glob('*.draft.json')))
        manager.tree.selection_set('task-11', 'task-12')
        manager.on_task_selected()
        manager.count_var.set('27')
        manager.create_task()
        counts = pet_store.load_progress(self.path)
        self.assertEqual((counts['苗鸡'], counts['菜鸡']), (27, 27))
