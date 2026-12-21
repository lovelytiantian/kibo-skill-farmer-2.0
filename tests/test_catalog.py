import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import catalog_ocr
import catalog_scan
import pet_catalog
import pet_store
import task_manager
import user_data


class CatalogParserTests(unittest.TestCase):
    def test_progress_formats_are_cumulative(self):
        self.assertEqual(catalog_ocr.parse_progress_line('0/3'), 0)
        self.assertEqual(catalog_ocr.parse_progress_line('5/10'), 5)
        self.assertEqual(catalog_ocr.parse_progress_line('50次'), 50)
        self.assertEqual(catalog_ocr.parse_progress_line('03', stage=3), 0)
        self.assertEqual(catalog_ocr.parse_progress_line('013', stage=3), 0)
        self.assertEqual(
            catalog_ocr.parse_task_texts('累计释放蓬尾狐主动战斗技能3次', '013'), 0)
        self.assertEqual(catalog_ocr.catalog_number('1NO.5'), '005')
        self.assertEqual(catalog_ocr.catalog_number('NO.1R'), '001')
        self.assertEqual(
            catalog_ocr.parse_task_texts('累计释放蓬尾狐主动战斗技能3次', '0/3'), 0)
        self.assertEqual(
            catalog_ocr.parse_task_texts('累计释放萝冠灵狐主动战斗技能', '50次'), 50)
        self.assertEqual(
            catalog_ocr.parse_task_texts('累计释放嘟噜主动战斗技能50次'), 50)
        self.assertEqual(
            catalog_ocr.parse_task_panel(['累计释放小芽狐主动战斗技能3次', '0/3'])[0], 0)
        self.assertEqual(
            catalog_ocr.parse_task_panel(['累计释放嘟噜主动战斗技能50次'])[0], 50)
        self.assertEqual(
            catalog_ocr.parse_task_texts('累计释放旋风鹰主动战斗技能', '49/50'), 49)
        self.assertEqual(
            catalog_ocr.parse_task_panel([
                '累计释放旋风鹰主动战斗技能', '50次', '49/50',
            ])[0],
            49,
        )
        self.assertEqual(
            catalog_ocr.parse_task_panel([
                '累计释放旋风鹰主动战斗技能', '0次', '49/50', '将旋风鹰的等级提升至60级',
            ])[0],
            49,
        )
        self.assertEqual(catalog_ocr.parse_progress_line('能50次'), 50)
        self.assertEqual(
            catalog_ocr.parse_task_texts('累计释放跳跳稻草人主动战斗技', '能50次'), 50)
        self.assertEqual(
            catalog_ocr.parse_task_panel([
                '累计释放跳跳稻草人主动战斗技', '能50次', '将跳跳稻草人的等级提升至80级',
            ])[0],
            50,
        )
        self.assertEqual(
            catalog_ocr.parse_task_panel([
                '累计释放跳跳稻草人主动战斗技', '能50次', '12/50',
            ])[0],
            12,
        )

    def test_invalid_progress_or_mismatched_title_fails(self):
        with self.assertRaises(ValueError):
            catalog_ocr.parse_progress_line('5/20')
        with self.assertRaises(ValueError):
            catalog_ocr.parse_task_texts('累计释放蓬尾狐主动战斗技能3次', '1/10')
        self.assertEqual(
            catalog_ocr.parse_task_texts('累计释放萝冠灵狐主动战斗技能', '0/3'), 0)
        self.assertEqual(
            catalog_ocr.parse_task_texts('累计释放旋风鹰主动战斗技能50次', '49/50'), 49)

    def test_numbers_skip_only_shared_ocr_collisions(self):
        self.assertEqual(catalog_ocr.catalog_number('NO.1'), '001')
        self.assertEqual(catalog_ocr.catalog_number('NO.11A'), '011A')
        self.assertEqual(catalog_ocr.catalog_number('NO.12A'), '012A')
        self.assertEqual(catalog_ocr.catalog_number('NO.083B'), '083B')
        self.assertEqual(catalog_ocr.catalog_number('083B'), '083B')
        self.assertEqual(catalog_ocr.catalog_number('NO.83b'), '083B')
        self.assertEqual(catalog_ocr.task_name_for_number('083B'), '乌尔·狼神降临')
        self.assertEqual(catalog_ocr.catalog_number('NO.083'), '083')
        self.assertEqual(catalog_ocr.task_name_for_number('083'), '霜刃狼')
        self.assertIn('012A', catalog_ocr.SKIP_NUMBERS)
        self.assertIn('013A', catalog_ocr.SKIP_NUMBERS)
        self.assertNotIn('011A', catalog_ocr.SKIP_NUMBERS)
        self.assertEqual(catalog_ocr.task_name_for_number('011A'), '糖啾啾')
        self.assertEqual(catalog_ocr.task_name_for_number('012'), '苗鸡')
        self.assertEqual(catalog_ocr.task_name_for_number('013'), '菜鸡')

    def test_overview_preview_marks_only_silhouettes_locked(self):
        image = Image.open(Path('src/catalog_overview_preview.png')).convert('RGB')
        _, _, regions = catalog_scan.load_catalog_config(Path('ocr_debug/catalog_regions.json'))
        locked = []
        for row, column, cell in catalog_ocr.grid_cells(regions['catalog_grid']):
            portrait = image.crop(catalog_ocr.cell_portrait_box(cell))
            if catalog_ocr.is_locked_portrait(portrait):
                locked.append((row, column))
        self.assertEqual(locked, [(1, 3), (2, 0)])

    def test_dark_unlocked_portraits_are_not_silhouettes(self):
        silhouette = Image.new('RGB', (80, 80), (210, 220, 200))
        silhouette.paste((70, 72, 68), (24, 20, 56, 56))
        dark_pet = Image.new('RGB', (80, 80), (210, 220, 200))
        dark_pet.paste((28, 24, 30), (24, 20, 56, 56))
        self.assertTrue(catalog_ocr.is_locked_portrait(silhouette))
        self.assertFalse(catalog_ocr.is_locked_portrait(dark_pet))

    def test_default_regions_ocr_preview_numbers_and_first_task(self):
        overview = Image.open('src/catalog_overview_preview.png').convert('RGB')
        detail = Image.open('src/catalog_detail_preview.png').convert('RGB')
        _, _, regions = catalog_scan.load_catalog_config(Path('ocr_debug/catalog_regions.json'))
        engine = catalog_scan.select_pets.get_ocr_engine()
        expected = [
            '001', '002', '003', '004', '005', '006', '007',
            '008', '009', '010', '011A', '012', '012A', '013',
            '013A', '014', '015', '016', '017', '018', '019',
        ]
        found = []
        for _row, _column, cell in catalog_ocr.grid_cells(regions['catalog_grid']):
            raw, _score = catalog_scan._ocr_line(
                overview, catalog_ocr.cell_number_box(cell), engine, 0.5,
                accept=lambda text: catalog_ocr.catalog_number(text) is not None,
            )
            found.append(catalog_ocr.catalog_number(raw))
        self.assertEqual(found, expected)
        _title, _progress, count = catalog_scan.read_first_skill_task(
            detail, regions, engine, 0.5)
        self.assertEqual(count, 50)


class CatalogStoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.directory / 'pet_data.json'
        pet_store.initialize_catalog(self.path)

    def test_commit_updates_progress_and_unlock_without_touching_warehouse(self):
        pet_store.commit_scan(self.path, {'title': 'Test', 'client_width': 1920, 'client_height': 1080}, [
            {'name': '小芽狐', 'id': 'a', 'page': 1, 'row': 1, 'column': 1,
             'viewport': 'top', 'scan_order': 0},
        ])
        before = pet_store.load_index(self.path)['records']
        pet_store.commit_catalog_scan(self.path, [
            {'number': '001', 'name': '小芽狐', 'status': 'ok', 'progress': 7},
            {'number': '011A', 'name': '糖啾啾', 'status': 'locked', 'progress': 0},
            {'number': '012A', 'name': '苗鸡', 'status': 'skipped'},
            {'number': '002', 'name': '蓬尾狐', 'status': 'error', 'error': 'bad'},
        ])
        data = pet_store.load_pet_data(self.path)
        self.assertEqual(data['progress']['小芽狐'], 7)
        self.assertEqual(data['progress']['糖啾啾'], 0)
        self.assertEqual(data['progress']['蓬尾狐'], 0)
        self.assertEqual(data['catalog_unlocked'], {'小芽狐': True, '糖啾啾': False})
        self.assertEqual(data['records'], before)
        stored = pet_store.read_json(self.path)
        self.assertEqual([task['name'] for task in stored['tasks']], list(pet_catalog.TASK_IDS))
        self.assertNotIn('progress', stored)
        self.assertNotIn('records', stored)
        self.assertNotIn('catalog_unlocked', stored)
        by_name = {task['name']: task for task in stored['tasks']}
        self.assertEqual(by_name['小芽狐']['progress'], 7)
        self.assertEqual(by_name['小芽狐']['page'], 1)
        self.assertTrue(by_name['小芽狐']['unlocked'])
        self.assertEqual(by_name['小芽狐']['status'], '已拥有')
        self.assertFalse(by_name['糖啾啾']['unlocked'])
        self.assertEqual(by_name['糖啾啾']['status'], '未解锁图鉴')
        self.assertEqual(by_name['蓬尾狐']['status'], '未拥有')
        self.assertNotIn('page', by_name['糖啾啾'])

    def test_warehouse_sync_marks_found_locked_or_unowned_pets_owned(self):
        pet_store.commit_catalog_scan(self.path, [
            {'number': '011A', 'name': '糖啾啾', 'status': 'locked', 'progress': 0},
        ])
        before = {task['name']: task for task in pet_store.read_json(self.path)['tasks']}
        self.assertEqual(before['糖啾啾']['status'], '未解锁图鉴')
        self.assertEqual(before['小芽狐']['status'], '未拥有')
        pet_store.commit_scan(self.path, {'title': 'Test', 'client_width': 1920, 'client_height': 1080}, [
            {'name': '糖啾啾', 'id': 'locked', 'page': 2, 'row': 3, 'column': 4,
             'viewport': 'top', 'scan_order': 0},
            {'name': '小芽狐', 'id': 'unowned', 'page': 1, 'row': 1, 'column': 1,
             'viewport': 'top', 'scan_order': 1},
        ])
        stored = {task['name']: task for task in pet_store.read_json(self.path)['tasks']}
        self.assertEqual(stored['糖啾啾']['status'], '已拥有')
        self.assertTrue(stored['糖啾啾']['unlocked'])
        self.assertEqual(
            (stored['糖啾啾']['page'], stored['糖啾啾']['row'], stored['糖啾啾']['column']),
            (2, 3, 4),
        )
        self.assertEqual(stored['小芽狐']['status'], '已拥有')
        self.assertEqual(
            (stored['小芽狐']['page'], stored['小芽狐']['row'], stored['小芽狐']['column']),
            (1, 1, 1),
        )
        self.assertEqual(stored['蓬尾狐']['status'], '未拥有')
        self.assertNotIn('page', stored['蓬尾狐'])

    def test_initialize_rewrites_split_catalog_without_changing_loaded_views(self):
        pet_store.commit_scan(self.path, {'title': 'Test', 'client_width': 1920, 'client_height': 1080}, [
            {'name': '小芽狐', 'id': 'a', 'page': 1, 'row': 1, 'column': 1,
             'viewport': 'top', 'scan_order': 0},
        ])
        pet_store.commit_catalog_scan(self.path, [
            {'number': '001', 'name': '小芽狐', 'status': 'ok', 'progress': 7},
            {'number': '011A', 'name': '糖啾啾', 'status': 'locked', 'progress': 0},
        ])
        loaded = pet_store.load_pet_data(self.path)
        split = {
            'schema_version': 1,
            'catalog_version': 1,
            'initialized': True,
            'window': loaded['window'],
            'scan_order': True,
            'scan_includes_empty_slots': True,
            'records': loaded['records'],
            'progress': loaded['progress'],
            'catalog_unlocked': loaded['catalog_unlocked'],
        }
        user_data.write_json(self.path, split)
        pet_store.initialize_catalog(self.path)
        stored = pet_store.read_json(self.path)
        self.assertEqual([task['name'] for task in stored['tasks']], list(pet_catalog.TASK_IDS))
        self.assertNotIn('progress', stored)
        self.assertNotIn('records', stored)
        self.assertNotIn('catalog_unlocked', stored)
        rewritten = pet_store.load_pet_data(self.path)
        self.assertEqual(rewritten['progress'], loaded['progress'])
        self.assertEqual(rewritten['records'], loaded['records'])
        self.assertEqual(rewritten['catalog_unlocked'], loaded['catalog_unlocked'])
        self.assertEqual(pet_store.load_index(self.path)['records'][0]['name'], '小芽狐')

    def test_warehouse_draft_keeps_full_grid_records(self):
        draft = [
            {'name': '小芽狐' if index == 0 else '', 'id': str(index), 'page': 1,
             'row': index // 5 + 1, 'column': index % 5 + 1,
             'viewport': 'top' if index < 20 else 'bottom', 'scan_order': index}
            for index in range(30)
        ]
        pet_store.save_scan_draft(self.path, 'Test', (1920, 1080), draft)
        stored = pet_store.read_json(pet_store.scan_draft_path(self.path))
        self.assertEqual(len(stored['records']), 30)
        self.assertNotIn('tasks', stored)
        self.assertEqual(pet_store.load_index(pet_store.scan_draft_path(self.path))['records'][1]['name'], '')

    def test_initialize_writes_status_for_the_fixed_catalog(self):
        stored = pet_store.read_json(self.path)
        self.assertEqual({task['status'] for task in stored['tasks']}, {'未拥有'})
        self.assertFalse(hasattr(pet_store, 'save_catalog_draft'))
        self.assertFalse(hasattr(pet_store, 'load_catalog_draft'))


class CatalogUiTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.directory / 'pet_data.json'
        pet_store.initialize_catalog(self.path)
        self.enterContext(patch.object(task_manager, 'PROGRESS_PATH', self.path))
        self.enterContext(patch.object(user_data, 'SETTINGS_PATH', self.directory / 'settings.json'))
        self.enterContext(patch.object(task_manager.calibration, 'list_windows', return_value=[]))
        self.enterContext(patch.object(task_manager.messagebox, 'showerror', side_effect=AssertionError))
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        self.manager = task_manager.TaskManager(root)

    def test_manual_edit_saves_one_of_the_three_statuses(self):
        pet_store.commit_scan(self.path, {'title': 'Test', 'client_width': 1920, 'client_height': 1080}, [
            {'name': '小芽狐', 'id': 'a', 'page': 1, 'row': 1, 'column': 1,
             'viewport': 'top', 'scan_order': 0},
        ])
        self.manager.has_warehouse = True
        self.manager.refresh_tasks()
        row = next(iid for iid, name in self.manager._slot_names.items() if name == '小芽狐')
        self.manager.tree.selection_set(row)
        self.manager.on_task_selected()
        self.assertEqual(self.manager.editor_status_var.get(), '已拥有')
        self.manager.editor_status_var.set('未解锁图鉴')
        self.manager.on_editor_status_changed()
        self.manager.create_task()
        stored = {task['name']: task for task in pet_store.read_json(self.path)['tasks']}
        self.assertEqual(stored['小芽狐']['status'], '未解锁图鉴')
        self.assertEqual(stored['小芽狐']['progress'], 0)
        self.assertNotIn('page', stored['小芽狐'])
        self.manager.tree.selection_set(row)
        self.manager.on_task_selected()
        self.manager.editor_status_var.set('未拥有')
        self.manager.on_editor_status_changed()
        self.manager.create_task()
        stored = {task['name']: task for task in pet_store.read_json(self.path)['tasks']}
        self.assertEqual(stored['小芽狐']['status'], '未拥有')
        self.assertNotIn('page', stored['小芽狐'])

    def test_hide_unowned_keeps_only_owned_rows(self):
        pet_store.commit_scan(self.path, {'title': 'Test', 'client_width': 1920, 'client_height': 1080}, [
            {'name': '小芽狐', 'id': 'a', 'page': 1, 'row': 1, 'column': 1,
             'viewport': 'top', 'scan_order': 0},
        ])
        data = pet_store.load_pet_data(self.path)
        data['catalog_unlocked'] = {'糖啾啾': False}
        pet_store.save_pet_data(self.path, data)
        self.manager.refresh_tasks()
        self.assertEqual(int(self.manager.search_entry.cget('width')), 10)
        self.assertEqual(self.manager.hide_unowned_check.cget('text'), '隐藏未拥有')
        self.manager.hide_unowned_var.set(True)
        self.manager.refresh_tasks()
        names = [self.manager._slot_names[iid] for iid in self.manager.tree.get_children()]
        statuses = {self.manager.tree.item(iid, 'values')[2] for iid in self.manager.tree.get_children()}
        self.assertEqual(names, ['小芽狐'])
        self.assertEqual(statuses, {'已拥有'})
        self.manager.search_var.set('小芽')
        self.manager.refresh_tasks()
        names = [self.manager._slot_names[iid] for iid in self.manager.tree.get_children()]
        self.assertEqual(names, ['小芽狐'])
        self.manager.hide_unowned_var.set(False)
        self.manager.search_var.set('')
        self.manager.refresh_tasks()
        self.assertEqual(len(self.manager.tree.get_children()), 214)

    def test_search_matches_catalog_number(self):
        self.manager.search_var.set('011A')
        self.manager.refresh_tasks()
        names = [self.manager._slot_names[iid] for iid in self.manager.tree.get_children()]
        self.assertEqual(names, ['糖啾啾'])
        self.manager.search_var.set('012')
        self.manager.refresh_tasks()
        names = [self.manager._slot_names[iid] for iid in self.manager.tree.get_children()]
        self.assertEqual(names, ['苗鸡'])

    def test_locked_catalog_outranks_unowned_location(self):
        data = pet_store.load_pet_data(self.path)
        data['catalog_unlocked'] = {'糖啾啾': False}
        pet_store.save_pet_data(self.path, data)
        self.manager.refresh_tasks()
        row = next(iid for iid, name in self.manager._slot_names.items() if name == '糖啾啾')
        self.assertEqual(self.manager.tree.item(row, 'values')[2], '未解锁图鉴')
        self.assertEqual(self.manager.tree.item(row, 'values')[3], '')
        self.assertEqual(tuple(self.manager.tree.item(row, 'tags')), ('locked',))
        other = next(iid for iid, name in self.manager._slot_names.items() if name == '小芽狐')
        self.assertEqual(self.manager.tree.item(other, 'values')[2], '未拥有')
        self.assertEqual(self.manager.tree.item(other, 'values')[3], '')

    def test_warehouse_sync_shows_owned_location_for_previously_locked_pet(self):
        data = pet_store.load_pet_data(self.path)
        data['catalog_unlocked'] = {'糖啾啾': False}
        pet_store.save_pet_data(self.path, data)
        pet_store.commit_scan(self.path, {'title': 'Test', 'client_width': 1920, 'client_height': 1080}, [
            {'name': '糖啾啾', 'id': 'a', 'page': 2, 'row': 3, 'column': 4,
             'viewport': 'top', 'scan_order': 0},
        ])
        self.manager.refresh_tasks()
        row = next(iid for iid, name in self.manager._slot_names.items() if name == '糖啾啾')
        self.assertEqual(self.manager.tree.item(row, 'values')[2], '已拥有')
        self.assertEqual(self.manager.tree.item(row, 'values')[3], '2号3行4列')

    def test_catalog_calibration_window_uses_saved_preview_and_regions(self):
        regions_path = self.directory / 'catalog_regions.json'
        regions_path.write_text(Path('ocr_debug/catalog_regions.json').read_text(encoding='utf-8'), encoding='utf-8')
        with (patch.object(user_data, 'CATALOG_REGIONS_PATH', regions_path),
              patch.object(self.manager, 'selected_window', return_value=(123, 'AzurPromilia')),
              patch.object(task_manager.calibration, 'client_size', return_value=(1920, 1080))):
            self.manager.catalog_calibrate_button.invoke()
            dialog = next(window for window in self.manager.root.winfo_children()
                          if isinstance(window, tk.Toplevel) and window.winfo_exists())
            self.assertEqual(dialog.title(), '图鉴区域标定')
            labels = []

            def collect(widget):
                try:
                    labels.append(str(widget.cget('text')))
                except tk.TclError:
                    pass
                for child in widget.winfo_children():
                    collect(child)
            collect(dialog)
            self.assertIn('总览预览', labels)
            self.assertIn('详情预览', labels)
            self.assertTrue(any('图鉴卡片网格' in text for text in labels))
            dialog.destroy()

    def test_catalog_scan_writes_progress_into_the_list_immediately(self):
        pet_store.apply_catalog_entry(self.path, {
            'number': '001', 'name': '小芽狐', 'status': 'ok', 'progress': 4,
        })
        pet_store.apply_catalog_entry(self.path, {
            'number': '011A', 'name': '糖啾啾', 'status': 'locked', 'progress': 0,
        })
        self.manager.refresh_catalog_progress()
        data = pet_store.load_pet_data(self.path)
        self.assertEqual(data['progress']['小芽狐'], 4)
        self.assertFalse(data['catalog_unlocked']['糖啾啾'])
        fox = next(iid for iid, name in self.manager._slot_names.items() if name == '小芽狐')
        self.assertEqual(self.manager.tree.item(fox, 'values')[4], '4/50')
        row = next(iid for iid, name in self.manager._slot_names.items() if name == '糖啾啾')
        self.assertEqual(self.manager.tree.item(row, 'values')[2], '未解锁图鉴')
        self.assertEqual(self.manager.tree.item(row, 'values')[3], '')
        self.assertIsNone(self.manager.preview)

    def test_import_preview_keeps_catalog_names_without_hide_existing_filter(self):
        self.manager.root.deiconify()
        self.manager.root.update()
        self.manager.open_import_preview({
            'records': [
                {'id': 'a', 'name': '小芽狐', 'page': 1, 'row': 1, 'column': 1,
                 'viewport': 'top', 'scan_order': 0},
                {'id': 'b', 'name': '', 'page': 1, 'row': 1, 'column': 2,
                 'viewport': 'top', 'scan_order': 1},
            ],
            'scan_includes_empty_slots': True,
        })
        labels = []

        def collect(widget):
            try:
                labels.append(str(widget.cget('text')))
            except tk.TclError:
                pass
            for child in widget.winfo_children():
                collect(child)

        collect(self.manager.preview)
        self.assertIn('隐藏(空)', labels)
        self.assertNotIn('隐藏已有', labels)
        tree = next(widget for widget in self.manager.preview.winfo_children()
                    if isinstance(widget, task_manager.ttk.Treeview))
        names = [tree.item(iid, 'values')[0] for iid in tree.get_children()]
        self.assertIn('小芽狐', names)

    def test_catalog_scan_settings_default_to_current_intervals_and_retries(self):
        self.assertEqual(self.manager.settings['catalog_recognition_delay'], 2.0)
        self.assertEqual(self.manager.settings['catalog_page_turn_interval'], 2.0)
        self.assertEqual(self.manager.settings['catalog_detect_retries'], 5)
        self.assertEqual(self.manager.settings['catalog_min_confidence'], 0.5)
        self.manager.root.deiconify()
        self.manager.root.update()
        self.manager.catalog_scan_settings_button.invoke()
        dialog = next(window for window in self.manager.root.winfo_children()
                      if isinstance(window, tk.Toplevel) and window.winfo_exists())
        labels = []

        def collect(widget):
            try:
                labels.append(str(widget.cget('text')))
            except tk.TclError:
                pass
            for child in widget.winfo_children():
                collect(child)
        collect(dialog)
        self.assertIn('重试次数', labels)
        self.assertIn('文字识别最低置信度（0～1）', labels)
        dialog.update_idletasks()
        parent = self.manager.root
        dialog_cx = dialog.winfo_rootx() + dialog.winfo_width() // 2
        dialog_cy = dialog.winfo_rooty() + dialog.winfo_height() // 2
        parent_cx = parent.winfo_rootx() + parent.winfo_width() // 2
        parent_cy = parent.winfo_rooty() + parent.winfo_height() // 2
        self.assertLess(abs(dialog_cx - parent_cx), 120)
        self.assertLess(abs(dialog_cy - parent_cy), 120)
        dialog.destroy()

    def test_catalog_scan_complete_prompts_warehouse_entry(self):
        with patch.object(task_manager.messagebox, 'showinfo') as showinfo:
            self.manager.finish_catalog_scan(True)
        showinfo.assert_called_once()
        self.assertEqual(showinfo.call_args.args[0], '图鉴录入完成')
        self.assertIn('可以开始录入仓库信息', showinfo.call_args.args[1])

    def test_catalog_scan_failure_shows_warning(self):
        with patch.object(task_manager.messagebox, 'showwarning') as showwarning:
            self.manager.finish_catalog_scan(
                False, failed=True, message='图鉴扫描失败：详情页连续 5 次未检测到')
        showwarning.assert_called_once()
        self.assertEqual(showwarning.call_args.args[0], '图鉴扫描失败')
        self.assertIn('连续 5 次未检测到', showwarning.call_args.args[1])

class CatalogScanTests(unittest.TestCase):
    def scan_fixture(self):
        overview = Image.open('src/catalog_overview_preview.png').convert('RGB')
        detail = Image.open('src/catalog_detail_preview.png').convert('RGB')
        _, _, regions = catalog_scan.load_catalog_config(Path('ocr_debug/catalog_regions.json'))
        captures = {'image': overview}
        clicks = []

        def capture():
            return captures['image']

        def click(region, _point):
            clicks.append(region)
            captures['image'] = detail if region == 'card' else overview

        texts = {
            regions['catalog_task_title']: '累计释放风灵朵主动战斗技能',
            regions['catalog_task_progress']: '50次',
        }
        page_numbers = [
            'NO.1', 'NO.2', 'NO.3', 'NO.4', 'NO.5', 'NO.6', 'NO.7',
            'NO.8', 'NO.9', 'NO.10', 'NO.11A', 'NO.12', 'NO.12A', 'NO.13',
            'NO.13A', 'NO.14', 'NO.15', 'NO.16', 'NO.17', 'NO.18', 'NO.19',
        ]
        numbers = {
            catalog_ocr.cell_number_box(cell): page_numbers[index]
            for index, (_row, _column, cell) in enumerate(catalog_ocr.grid_cells(regions['catalog_grid']))
        }

        class Engine:
            def ocr_for_single_line(self, _image):
                return {'text': '', 'score': 0.0}

        def fake_ocr(image, _engine):
            return {'text': fake_ocr.table.get(image.tobytes(), ''), 'score': 0.99}

        fake_ocr.table = {}
        for box, text in list(numbers.items()) + list(texts.items()):
            crop = (overview if box in numbers else detail).crop(box)
            fake_ocr.table[crop.tobytes()] = text

        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = directory / 'pet_data.json'
        pet_store.initialize_catalog(path)
        return {
            'overview': overview, 'detail': detail, 'regions': regions,
            'captures': captures, 'clicks': clicks, 'capture': capture, 'click': click,
            'engine': Engine(), 'fake_ocr': fake_ocr, 'path': path,
        }

    def run_scan(self, fixture, **kwargs):
        fake_ocr = fixture['fake_ocr']
        options = {
            'recognition_delay': 0, 'page_turn_interval': 0, 'min_confidence': 0.5,
            'max_pages': 1, 'index_path': fixture['path'], 'capture': fixture['capture'],
            'click': fixture['click'], 'sleep': lambda _delay: None,
        }
        options.update(kwargs)
        with (patch.object(catalog_scan.select_pets, 'ocr_text', side_effect=fake_ocr),
              patch.object(catalog_scan.select_pets, 'ocr_cell', return_value={})):
            return catalog_scan.scan_catalog(
                1, 'AzurPromilia', (1920, 1080), fixture['regions'], fixture['engine'],
                **options,
            )

    def test_scan_skips_shared_cards_and_reads_first_skill_task(self):
        fixture = self.scan_fixture()
        with patch.object(catalog_scan, 'read_first_skill_task',
                          return_value=('累计释放风灵朵主动战斗技能', '50次', 50)):
            entries = self.run_scan(fixture)
        by_number = {entry['number']: entry for entry in entries}
        self.assertEqual(by_number['012A']['status'], 'skipped')
        self.assertEqual(by_number['013A']['status'], 'skipped')
        self.assertEqual(by_number['011A']['status'], 'locked')
        self.assertEqual(by_number['001']['status'], 'ok')
        self.assertEqual(by_number['001']['progress'], 50)
        self.assertEqual(fixture['clicks'].count('card'), 18)
        self.assertFalse(list(fixture['path'].parent.glob('*.catalog.draft.json')))
        data = pet_store.load_pet_data(fixture['path'])
        self.assertEqual(data['progress']['小芽狐'], 50)
        self.assertEqual(data['progress']['糖啾啾'], 0)
        self.assertFalse(data['catalog_unlocked']['糖啾啾'])
        self.assertTrue(data['catalog_unlocked']['小芽狐'])

    def test_scan_retries_detail_until_the_page_is_ready(self):
        fixture = self.scan_fixture()
        reads = {'count': 0}

        def read_task(*_args, **_kwargs):
            reads['count'] += 1
            if reads['count'] == 1:
                raise ValueError('文字识别置信度不足')
            return ('累计释放风灵朵主动战斗技能', '50次', 50)

        with patch.object(catalog_scan, 'read_first_skill_task', side_effect=read_task):
            entries = self.run_scan(fixture, detect_retries=5)
        self.assertEqual(entries[0]['status'], 'ok')
        self.assertGreaterEqual(reads['count'], 2)
        self.assertEqual(pet_store.load_pet_data(fixture['path'])['progress']['小芽狐'], 50)

    def test_failed_scan_keeps_progress_written_before_the_error(self):
        fixture = self.scan_fixture()
        reads = {'count': 0}

        def read_task(*_args, **_kwargs):
            reads['count'] += 1
            if reads['count'] == 1:
                return ('累计释放风灵朵主动战斗技能', '50次', 50)
            raise ValueError('文字识别置信度不足')

        with patch.object(catalog_scan, 'read_first_skill_task', side_effect=read_task):
            with self.assertRaises(RuntimeError):
                self.run_scan(fixture, detect_retries=2)
        self.assertEqual(pet_store.load_pet_data(fixture['path'])['progress']['小芽狐'], 50)

    def test_scan_stops_after_retry_limit(self):
        fixture = self.scan_fixture()
        reads = {'count': 0}

        def read_task(*_args, **_kwargs):
            reads['count'] += 1
            raise ValueError('文字识别置信度不足')

        with patch.object(catalog_scan, 'read_first_skill_task', side_effect=read_task):
            with self.assertRaises(RuntimeError) as raised:
                self.run_scan(fixture, detect_retries=5)
        self.assertIn('连续 5 次未检测到', str(raised.exception))
        self.assertEqual(reads['count'], 5)
        self.assertIn('catalog_detail_close', fixture['clicks'])
        self.assertEqual(pet_store.load_pet_data(fixture['path'])['progress']['小芽狐'], 0)

    def test_scan_retries_overview_when_numbers_are_late(self):
        fixture = self.scan_fixture()
        blank = Image.new('RGB', fixture['overview'].size)
        captures = {'count': 0}
        original_capture = fixture['capture']

        def capture():
            captures['count'] += 1
            if captures['count'] == 1:
                return blank
            return original_capture()

        fixture['capture'] = capture
        with patch.object(catalog_scan, 'read_first_skill_task',
                          return_value=('累计释放风灵朵主动战斗技能', '50次', 50)):
            entries = self.run_scan(fixture, detect_retries=5)
        self.assertEqual(entries[0]['number'], '001')
        self.assertGreaterEqual(captures['count'], 2)
