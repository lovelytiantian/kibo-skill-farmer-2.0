import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import pet_initializer
import pet_store
import select_pets


class PetIndexTests(unittest.TestCase):
    def test_scan_saves_unrecognized_cells_including_end_of_row(self):
        hwnd = 123
        size = (1920, 1080)
        regions = {f'pet_row_{row}': (0, row * 40, 500, row * 40 + 30)
                   for row in range(1, 7)}
        regions['pet_page_number'] = (600, 0, 700, 40)
        regions['pet_page_arrow'] = (710, 0, 750, 40)
        regions['pet_page_left_arrow'] = (550, 0, 590, 40)
        image = Image.new('RGB', size)

        def recognize_row(_image, _box, _engine, *, row_number, on_label, min_confidence):
            self.assertEqual(min_confidence, 0.72)
            if row_number == 1:
                return [select_pets.Pet('测试宠物', (50, 55), 95)], True
            return [], False

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(pet_initializer.calibration, 'foreground_window', return_value=hwnd),
            patch.object(pet_initializer.calibration, 'client_size', return_value=size),
            patch.object(pet_initializer.calibration, 'capture_visible_client', return_value=image),
            patch.object(pet_initializer, 'read_page_number', return_value=1),
            patch.object(select_pets, 'read_pet_line', side_effect=recognize_row),
            patch.object(select_pets, 'client_to_screen', side_effect=lambda _hwnd, point: point),
            patch.object(pet_initializer.calibration.user32, 'SetCursorPos', return_value=True),
            patch.object(pet_initializer.pyinput, 'moveTo'),
            patch.object(pet_initializer.pyinput, 'position', return_value=(250, 55)),
            patch.object(pet_initializer.pyinput, 'scroll'),
        ):
            path = Path(directory) / 'pet_index.json'
            pet_initializer.initialize(hwnd, 'Test game', size, regions, object(), 0,
                                       index_path=path, emit=lambda _: None, min_confidence=0.72,
                                       sleep=lambda _: None, max_pages=1)
            self.assertFalse(path.exists())
            index = pet_store.load_index(pet_store.scan_draft_path(path))
        self.assertTrue(index['scan_includes_empty_slots'])
        self.assertEqual(len(index['records']), 30)
        self.assertEqual(index['records'][0]['name'], '测试宠物')
        self.assertEqual([(r['row'], r['column'], r['name']) for r in index['records'][-2:]],
                         [(6, 4, ''), (6, 5, '')])

    def load_saved_records(self, locations):
        names = ('小芽狐', '蓬尾狐', '萝冠灵狐', '焰哞哞', '焰牛牛', '烈焰角牛')
        records = [
            {'name': names[order], 'page': 1, 'scan_order': order,
             'viewport': viewport, 'row': row, 'column': column}
            for order, (viewport, row, column) in enumerate(locations)
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'pet_data.json'
            pet_store.initialize_catalog(path)
            pet_store.save_index(path, 'Test game', (1920, 1080), records)
            return pet_store.load_index(path)['records']

    def test_loads_global_warehouse_rows(self):
        records = self.load_saved_records([
            ('top', 1, 1), ('top', 4, 5), ('bottom', 5, 1), ('bottom', 6, 5),
        ])
        self.assertEqual([(record['row'], record['column']) for record in records],
                         [(1, 1), (4, 5), (5, 1), (6, 5)])

    def test_rejects_out_of_range_rows_and_columns(self):
        for location in (('top', 5, 1), ('bottom', 4, 1), ('bottom', 7, 1),
                         ('bottom', 6, 0), ('bottom', 6, 6)):
            with self.subTest(location=location), self.assertRaisesRegex(ValueError, '超出有效范围'):
                self.load_saved_records([location])


class PetInitializerFlowTests(unittest.TestCase):
    def test_name_row_uses_detection_and_requires_minimum_confidence(self):
        image = Image.new('RGB', (500, 30), 'white')
        labels = []

        class FakeEngine:
            def __init__(self):
                self.results = iter([
                    [{'text': '模糊宠物', 'score': 0.79}],
                    [{'text': '模糊宠物', 'score': 0.79}, {'text': '水岩卫', 'score': 0.80}],
                    [], [], [],
                ])

            def ocr(self, _image):
                return next(self.results)

        engine = FakeEngine()
        pets, chinese_seen = select_pets.read_pet_line(
            image, (0, 0, 500, 30), engine, row_number=6, min_confidence=0.80,
            on_label=lambda _crop, result: labels.append(result),
        )
        self.assertTrue(chinese_seen)
        self.assertEqual([(pet.name, pet.row, pet.column) for pet in pets], [('水岩卫', 6, 2)])
        self.assertFalse(labels[0]['has_chinese'])
        self.assertIsNone(labels[0]['accepted_name'])
        self.assertEqual(labels[0]['rejection_reason'], 'below_confidence_threshold')
        self.assertEqual(len(labels), 5)

    def test_catalog_name_resolution_corrects_unique_ocr_misses(self):
        self.assertEqual(select_pets.resolve_catalog_name('星彩辣鸡「'), ('辣鸡', 'exact'))
        self.assertEqual(select_pets.resolve_catalog_name('兔耳'), ('兔耳鳐', 'prefix'))
        self.assertEqual(select_pets.resolve_catalog_name('夜猫'), ('夜猫鸮', 'prefix'))
        self.assertEqual(select_pets.resolve_catalog_name('小蓉鸮'), ('小暮鸮', 'edit'))
        self.assertEqual(select_pets.resolve_catalog_name('瞬啪丁'), ('噼啪丁', 'edit'))
        self.assertEqual(select_pets.resolve_catalog_name('咩仔'), ('咩嗷仔', 'edit'))
        self.assertEqual(select_pets.resolve_catalog_name('乌尔'), ('乌尔', 'exact'))
        self.assertIsNone(select_pets.resolve_catalog_name('火岩')[0])
        self.assertIsNone(select_pets.resolve_catalog_name('星')[0])
        self.assertIsNone(select_pets.resolve_catalog_name('焰')[0])
        self.assertIsNone(select_pets.resolve_catalog_name('燃火85')[0])

    def test_name_row_retries_and_accepts_unique_catalog_matches(self):
        image = Image.new('RGB', (500, 30), 'white')
        labels = []

        class FakeEngine:
            def ocr(self, _image):
                return [{'text': '兔耳', 'score': 0.86}]

            def ocr_for_single_line(self, _image):
                return {'text': '兔耳鳐', 'score': 0.81}

        pets, chinese_seen = select_pets.read_pet_line(
            image, (0, 0, 500, 30), FakeEngine(), row_number=6, min_confidence=0.80,
            on_label=lambda _crop, result: labels.append(result),
        )
        self.assertTrue(chinese_seen)
        self.assertEqual({pet.name for pet in pets}, {'兔耳鳐'})
        self.assertEqual(labels[0]['accepted_name'], '兔耳鳐')
        self.assertEqual(labels[0]['raw_text'], '兔耳鳐')

        class LowScoreEngine:
            def ocr(self, _image):
                return [{'text': '菇噜噜', 'score': 0.78}]

        pets, _chinese_seen = select_pets.read_pet_line(
            image, (0, 0, 500, 30), LowScoreEngine(), min_confidence=0.80,
        )
        self.assertEqual({pet.name for pet in pets}, {'菇噜噜'})

    def test_exact_ray_names_are_accepted_below_the_ordinary_floor(self):
        image = Image.new('RGB', (500, 30), 'white')

        class RayEngine:
            def __init__(self, short_name, full_name, score):
                self.short_name = short_name
                self.full_name = full_name
                self.score = score

            def ocr(self, _image):
                return [{'text': self.short_name, 'score': 0.98}]

            def ocr_for_single_line(self, _image):
                return {'text': self.full_name, 'score': self.score}

        for short_name, full_name, score in (('飞', '飞鳐', 0.61), ('星', '星鳐', 0.67)):
            with self.subTest(full_name=full_name):
                pets, _chinese_seen = select_pets.read_pet_line(
                    image, (0, 0, 500, 30), RayEngine(short_name, full_name, score),
                    min_confidence=0.80,
                )
                self.assertEqual({pet.name for pet in pets}, {full_name})

        pets, _chinese_seen = select_pets.read_pet_line(
            image, (0, 0, 500, 30), RayEngine('飞', '飞鳐', 0.50), min_confidence=0.80,
        )
        self.assertEqual(pets, [])

    def setUp(self):
        self.hwnd = 123
        self.size = (1920, 1080)
        self.regions = {
            'pet_page_left_arrow': (300, 190, 360, 250),
            'pet_page_arrow': (520, 190, 580, 250),
            'pet_page_number': (380, 190, 500, 240),
            **{f'pet_row_{row}': (60, y, 830, y + 30)
               for row, y in enumerate((240, 390, 540, 690, 590, 740), start=1)},
        }
        self.image = Image.new('RGB', self.size, 'white')

    def test_page_number_uses_digits_even_when_chinese_is_present_or_changed(self):
        for recognized_text in ('奇波小屋 12 号', '用户自定义中文 7', '１２号奇波小屋'):
            with self.subTest(recognized_text=recognized_text), patch.object(
                    select_pets, 'ocr_text', return_value={'text': recognized_text}):
                self.assertEqual(
                    pet_initializer.read_page_number(self.image, (0, 0, 100, 40), object()),
                    int(''.join(ch for ch in recognized_text if ch.isdigit())),
                )

    def test_page_number_debug_saves_raw_contrast_and_ocr_input_images(self):
        with tempfile.TemporaryDirectory() as directory:
            debug_dir = Path(directory)
            with patch.object(select_pets, 'ocr_text', return_value={'text': '12'}):
                result = pet_initializer.read_page_number(
                    self.image, (10, 20, 110, 60), object(), debug_dir=debug_dir)

            self.assertEqual(result, 12)
            for name in ('page_number_raw.png', 'page_number_autocontrast.png',
                         'page_number_ocr_input.png'):
                with self.subTest(name=name):
                    self.assertTrue((debug_dir / name).is_file())
                    with Image.open(debug_dir / name) as saved:
                        self.assertGreater(saved.width, 0)
                        self.assertGreater(saved.height, 0)

    def test_read_pets_stops_on_chinese_not_arbitrary_ocr_text(self):
        box = (0, 0, 500, 400)
        with patch.object(select_pets, 'ocr_cell', return_value={'text': 'English label', 'score': 0.9}):
            _pets, chinese_seen = select_pets.read_pets(self.image, box, object(), rows=4)
        self.assertFalse(chinese_seen)

        results = iter([{'text': 'English label', 'score': 0.9}] * 19 +
                       [{'text': '中文宠物', 'score': 0.9}])
        with patch.object(select_pets, 'ocr_cell', side_effect=lambda *_: next(results)):
            _pets, chinese_seen = select_pets.read_pets(self.image, box, object(), rows=4)
        self.assertTrue(chinese_seen)

    def test_ocr_cell_uses_detection_and_prefers_lower_nameplate_text(self):
        class FakeEngine:
            def ocr(self, _image):
                return [
                    {'text': '宠物图案', 'score': 0.99,
                     'position': [[10, 10], [80, 10], [80, 30], [10, 30]]},
                    {'text': '蓝羽西格尼', 'score': 0.91,
                     'position': [[30, 240], [240, 240], [240, 294], [30, 294]]},
                ]

        result = select_pets.ocr_cell(Image.new('RGB', (100, 100), 'white'), FakeEngine())
        self.assertEqual(result, {'text': '蓝羽西格尼', 'score': 0.91})

    def test_ocr_cell_accepts_numpy_array_position(self):
        import numpy as np

        class FakeEngine:
            def ocr(self, _image):
                return [{
                    'text': '蓝羽西格尼', 'score': 0.91,
                    'position': np.array([[30, 240], [240, 240], [240, 294], [30, 294]]),
                }]

        result = select_pets.ocr_cell(Image.new('RGB', (100, 100), 'white'), FakeEngine())
        self.assertEqual(result, {'text': '蓝羽西格尼', 'score': 0.91})

    def test_bottom_viewport_ocr_receives_each_full_grid_cell(self):
        image = Image.new('RGB', (500, 400), 'white')
        boxes = []

        def record_crop(box):
            boxes.append(box)
            return Image.new('RGB', (max(1, box[2] - box[0]), max(1, box[3] - box[1])))

        with (
            patch.object(image, 'crop', side_effect=record_crop),
            patch.object(select_pets, 'ocr_cell', return_value={'text': '', 'score': 0.0}),
        ):
            select_pets.read_pets(image, (0, 0, 500, 400), object(), rows=2)

        self.assertEqual(len(boxes), 10)
        self.assertEqual(boxes[0], (0, 0, 100, 200))
        self.assertEqual(boxes[5], (0, 200, 100, 400))

    def test_top_viewport_ocr_receives_each_full_grid_cell(self):
        image = Image.new('RGB', (500, 400), 'white')
        boxes = []

        def record_crop(box):
            boxes.append(box)
            return Image.new('RGB', (max(1, box[2] - box[0]), max(1, box[3] - box[1])))

        with (
            patch.object(image, 'crop', side_effect=record_crop),
            patch.object(select_pets, 'ocr_cell', return_value={'text': '', 'score': 0.0}),
        ):
            select_pets.read_pets(image, (0, 0, 500, 400), object(), rows=4)

        self.assertEqual(len(boxes), 20)
        self.assertEqual(boxes[0], (0, 0, 100, 100))
        self.assertEqual(boxes[15], (0, 300, 100, 400))

    def test_top_grid_slices_cover_four_full_rows_from_configured_region(self):
        image = Image.new('RGB', (1920, 1080), 'white')
        boxes = []

        with patch.object(select_pets, 'ocr_cell', return_value={'text': '', 'score': 0.0}):
            select_pets.read_pets(
                image, (79, 251, 790, 831), object(), rows=4,
                on_label=lambda _crop, result: boxes.append(result['box']),
            )

        self.assertEqual(len(boxes), 20)
        self.assertEqual(boxes[0], (79, 251, 221, 396))
        self.assertEqual(boxes[15], (79, 686, 221, 831))

    def run_scan(self, rows, *, page_changes=True, cursor_moves=True, page_error=None,
                 max_pages=1, start_page=1):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.index_path = directory / 'pet_index.json'
        self.log_path = directory / 'ocr_debug' / 'initialization.log'
        self.waits = []
        page = start_page

        def turn(*args, **kwargs):
            nonlocal page
            if page_changes:
                page += -1 if args == select_pets.center(self.regions['pet_page_left_arrow']) else 1
                self.image.paste('black', self.regions['pet_page_number'])

        def read_row(image, box, engine, *, row_number, **kwargs):
            self.assertEqual(box, self.regions[f'pet_row_{row_number}'])
            return rows.get((page, row_number), ([], False))

        calibration = pet_initializer.calibration
        self.enterContext(patch.object(calibration, 'foreground_window', return_value=self.hwnd))
        self.enterContext(patch.object(calibration, 'client_size', return_value=self.size))
        self.enterContext(patch.object(calibration, 'capture_visible_client', return_value=self.image))
        self.enterContext(patch.object(calibration, 'is_admin', return_value=True))
        self.move = self.enterContext(patch.object(calibration.user32, 'SetCursorPos', return_value=cursor_moves))
        self.enterContext(patch.object(pet_initializer, 'LOG_PATH', self.log_path))
        self.page_ocr = self.enterContext(patch.object(
            pet_initializer, 'read_page_number', side_effect=page_error or (lambda *a, **kw: page)))
        self.read_row = self.enterContext(patch.object(select_pets, 'read_pet_line', side_effect=read_row))
        self.enterContext(patch.object(select_pets, 'client_to_screen', side_effect=lambda _, point: point))
        self.mouse = self.enterContext(patch.object(pet_initializer, 'pyinput'))
        self.mouse.click.side_effect = turn
        self.mouse.position.return_value = select_pets.center(self.regions['pet_row_1']) if cursor_moves else (0, 0)
        return pet_initializer.initialize(
            self.hwnd, 'Test game', self.size, self.regions, object(), 0.2,
            index_path=self.index_path, emit=lambda _: None, sleep=self.waits.append,
            page_turn_interval=0.3, pet_scroll_duration=0, max_pages=max_pages,
        )

    def test_scans_every_slot_through_empty_pages_without_clicking_past_end(self):
        top = select_pets.Pet('上方宠物', (100, 300), 95)
        bottom = select_pets.Pet('下方宠物', (100, 700), 90, row=5)
        records = self.run_scan({(1, 1): ([top], True), (3, 5): ([bottom], True)}, max_pages=3)

        self.assertEqual(len(records), 90)
        named = [r for r in records if r['name']]
        self.assertEqual([(r['page'], r['viewport'], r['name']) for r in named], [
            (1, 'top', '上方宠物'), (3, 'bottom', '下方宠物'),
        ])
        self.assertEqual([(r['row'], r['column']) for r in named], [(1, 1), (5, 1)])
        self.assertTrue(all('x' not in record and 'y' not in record for record in records))
        self.assertEqual(self.mouse.scroll.call_count, 3)
        self.assertEqual(self.mouse.click.call_count, 2)
        self.assertEqual(self.move.call_count, 3)
        self.mouse.moveTo.assert_not_called()
        self.assertEqual([c.kwargs['row_number'] for c in self.read_row.call_args_list],
                         [1, 2, 3, 4, 5, 6] * 3)

    def test_stalled_page_is_not_a_successful_endpoint(self):
        top_one = select_pets.Pet('一号上方宠物', (100, 300), 95)
        bottom_one = select_pets.Pet('一号下方宠物', (100, 700), 90, row=5)
        with self.assertRaisesRegex(RuntimeError, '连续复核失败'):
            self.run_scan({(1, 1): ([top_one], True), (1, 5): ([bottom_one], True)},
                          page_changes=False, max_pages=2)
        self.assertFalse(pet_store.scan_draft_path(self.index_path).exists())
        self.assertEqual(self.read_row.call_count, 6)
        self.mouse.click.assert_called_once()
        self.mouse.scroll.assert_called_once_with(-10)

    def test_default_twenty_pages_preserve_last_cell(self):
        last = select_pets.Pet('丝绒', (100, 700), 95, row=6, column=5)
        records = self.run_scan({(20, 6): ([last], True)}, max_pages=pet_initializer.DEFAULT_PAGES)
        self.assertEqual(len(records), 600)
        self.assertEqual(records[-1]['name'], '丝绒')
        self.assertEqual(self.mouse.click.call_count, 19)
        self.assertEqual(self.mouse.scroll.call_count, 20)

    def test_last_configured_page_does_not_click_next(self):
        top = select_pets.Pet('上方宠物', (100, 300), 95)
        records = self.run_scan({(1, 1): ([top], True)})
        self.assertEqual(len(records), 30)
        self.assertEqual(records[0]['viewport'], 'top')
        self.mouse.scroll.assert_called_once_with(-10)
        self.mouse.click.assert_not_called()
        self.assertEqual(self.waits, [0.2, 0.2, 0.05, 0.2])

    def test_completely_empty_warehouse_cannot_replace_index(self):
        with self.assertRaisesRegex(RuntimeError, '没有扫描到任何宠物记录'):
            self.run_scan({})
        self.mouse.scroll.assert_called_once_with(-10)
        self.mouse.click.assert_not_called()
        self.assertFalse(self.index_path.exists())

    def test_invalid_names_do_not_skip_lower_rows(self):
        with self.assertRaisesRegex(RuntimeError, '没有扫描到任何宠物记录'):
            self.run_scan({(1, 1): ([], True)})
        self.mouse.scroll.assert_called_once_with(-10)
        self.mouse.click.assert_not_called()
        self.assertFalse(self.index_path.exists())

    def test_stops_before_next_page_when_bottom_has_chinese_but_no_valid_pets(self):
        top = select_pets.Pet('上方宠物', (100, 300), 95)
        records = self.run_scan({(1, 1): ([top], True), (1, 5): ([], True)})
        self.assertEqual([record['name'] for record in records if record['name']], ['上方宠物'])
        self.mouse.scroll.assert_called_once_with(-10)
        self.mouse.click.assert_not_called()

    def test_valid_names_are_saved_at_their_grid_positions_with_blank_gaps(self):
        pet = select_pets.Pet('有效宠物', (100, 300), 95, row=2, column=3)
        records = self.run_scan({(1, 2): ([pet], True)})
        self.assertEqual(len(records), 30)
        self.assertEqual([r['name'] for r in records if r['name']], ['有效宠物'])
        self.assertEqual(records[7]['name'], '有效宠物')
        self.assertEqual((records[7]['row'], records[7]['column']), (2, 3))

    def test_unreadable_initial_page_does_not_save_or_click(self):
        with self.assertRaisesRegex(RuntimeError, '无法识别宠物栏编号'):
            self.run_scan({}, page_error=RuntimeError('无法识别宠物栏编号'))
        self.mouse.click.assert_not_called()
        self.mouse.scroll.assert_not_called()
        self.read_row.assert_not_called()
        self.assertFalse(self.index_path.exists())
        self.assertEqual(self.page_ocr.call_count, 3)

    def test_unreadable_page_after_turn_retries_without_double_click(self):
        top = select_pets.Pet('小芽狐', (100, 300), 95)
        records = self.run_scan({(1, 1): ([top], True)}, max_pages=2,
                                page_error=[1, 1, 1, RuntimeError('短暂漏识别'), 2, 2, 2])
        self.assertEqual(len(records), 60)
        self.mouse.click.assert_called_once()

    def test_wrong_page_after_turn_never_publishes(self):
        with self.assertRaisesRegex(RuntimeError, '应为 2 号奇波小屋'):
            self.run_scan({}, max_pages=2, page_error=[1, 1, 1, 3, 3, 3])
        self.assertFalse(pet_store.scan_draft_path(self.index_path).exists())

    def test_returns_to_one_before_scanning(self):
        top = select_pets.Pet('小芽狐', (100, 300), 95)
        records = self.run_scan({(1, 1): ([top], True)}, start_page=3)
        self.assertEqual(records[0]['name'], '小芽狐')
        self.assertEqual(self.mouse.click.call_count, 2)

    def test_stops_before_scroll_when_move_to_does_not_reach_pet_list(self):
        top = select_pets.Pet('上方宠物', (100, 300), 95)
        with self.assertRaisesRegex(RuntimeError, '鼠标移动失败'):
            self.run_scan({(1, 1): ([top], True)}, cursor_moves=False)
        self.mouse.moveTo.assert_called_once_with(*select_pets.center(self.regions['pet_row_1']), _pause=False)
        self.mouse.scroll.assert_not_called()
        self.mouse.click.assert_not_called()

    def test_scan_does_not_register_tasks_before_name_review(self):
        top = select_pets.Pet('待确认宠物', (100, 300), 95)
        records = self.run_scan({(1, 1): ([top], True)})
        self.assertEqual(records[0]['name'], '待确认宠物')
        self.assertFalse(self.index_path.exists())
        self.assertTrue(pet_store.scan_draft_path(self.index_path).exists())

    def test_debug_disabled_does_not_create_crop_directories(self):
        top = select_pets.Pet('普通宠物', (100, 300), 95)
        self.run_scan({(1, 1): ([top], True)})
        self.assertFalse(self.log_path.parent.exists())
        self.assertEqual([entry.kwargs['on_label'] for entry in self.read_row.call_args_list], [None] * 6)


if __name__ == '__main__':
    unittest.main()