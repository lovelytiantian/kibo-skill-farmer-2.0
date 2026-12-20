import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import task_manager


class TaskManagerHotkeyTests(unittest.TestCase):
    def test_task_position_text_shows_unset_when_location_missing(self):
        self.assertIsNone(task_manager._record_location(None))
        self.assertEqual(task_manager._location_text(None), '')
        self.assertEqual(task_manager._location_text((2, 5, 3)), '2号5行3列')

    def test_settings_keep_all_existing_groups_and_initialization_delays(self):
        manager = object.__new__(task_manager.TaskManager)
        with tempfile.TemporaryDirectory() as directory, patch.object(
                task_manager.user_data, 'SETTINGS_PATH', Path(directory) / 'settings.json'):
            settings = manager.load_settings()

        for key in (
            'window_activation_delay', 'init_page_turn_interval', 'recognition_delay',
            'page_turn_interval', 'selection_delay', 'entry_delay', 'stop_hotkey',
            'catalog_recognition_delay', 'catalog_page_turn_interval', 'catalog_detect_retries',
        ):
            self.assertIn(key, settings)
        self.assertTrue(settings['debug'])
        self.assertFalse(settings['humanize'])
        self.assertEqual(settings['stop_hotkey'], 'Ctrl+C')
        self.assertEqual(settings['catalog_recognition_delay'], 2.0)
        self.assertEqual(settings['catalog_page_turn_interval'], 2.0)
        self.assertEqual(settings['catalog_detect_retries'], 5)

    def test_load_settings_keeps_catalog_delays_above_ten_seconds(self):
        manager = object.__new__(task_manager.TaskManager)
        with tempfile.TemporaryDirectory() as directory, patch.object(
                task_manager.user_data, 'SETTINGS_PATH', Path(directory) / 'settings.json'):
            task_manager.user_data.write_json(task_manager.user_data.SETTINGS_PATH, {
                'catalog_recognition_delay': 15,
                'catalog_page_turn_interval': 12,
                'recognition_delay': 1.5,
                'stop_hotkey': 'Ctrl+Alt+F12',
            })
            settings = manager.load_settings()

        self.assertEqual(settings['catalog_recognition_delay'], 15.0)
        self.assertEqual(settings['catalog_page_turn_interval'], 12.0)
        self.assertEqual(settings['recognition_delay'], 1.5)
        self.assertEqual(settings['stop_hotkey'], 'Ctrl+Alt+F12')

    def test_parses_ctrl_c_stop_hotkey(self):
        self.assertEqual(task_manager._parse_hotkey('Ctrl+C'), (('ctrl',), ord('C')))

    def test_parses_default_hotkey(self):
        self.assertEqual(
            task_manager._parse_hotkey('Ctrl+Alt+F12'),
            (('ctrl', 'alt'), 0x7B),
        )

    def test_rejects_hotkey_without_modifier_or_with_duplicate_modifier(self):
        for shortcut in ('F12', 'Ctrl++F12', 'Ctrl+Ctrl+F12'):
            with self.subTest(shortcut=shortcut), self.assertRaises(ValueError):
                task_manager._parse_hotkey(shortcut)

    def test_detects_chord_only_when_all_keys_are_down(self):
        pressed = {0x11, 0x12, 0x7B}
        key_state = lambda key: 0x8000 if key in pressed else 0
        self.assertTrue(task_manager._hotkey_is_pressed('Ctrl+Alt+F12', key_state))
        pressed.remove(0x12)
        self.assertFalse(task_manager._hotkey_is_pressed('Ctrl+Alt+F12', key_state))

    def test_force_stop_terminates_child_without_closing_manager(self):
        calls = []
        manager = object.__new__(task_manager.TaskManager)
        manager.process = SimpleNamespace(poll=lambda: None, terminate=lambda: calls.append('stop'))
        manager.status_var = SimpleNamespace(set=lambda status: calls.append(status))
        manager._stop_requested = False
        manager._forced_stop_requested = False

        self.assertTrue(manager.force_stop_task())
        self.assertEqual(calls[0], 'stop')
        self.assertIn('强制停止', calls[1])
        self.assertTrue(manager._forced_stop_requested)

    def initialization_manager(self):
        manager = object.__new__(task_manager.TaskManager)
        manager.root = object()
        manager.selected_window = lambda: (123, 'Test game')
        with patch.object(task_manager.user_data, 'read_json', side_effect=FileNotFoundError):
            manager.settings = manager.load_settings()
        manager.progress = {'旧奇波': 50}
        manager._set_running = lambda *_args: None
        return manager

    @staticmethod
    def warehouse_regions():
        return {key: (1, 2, 3, 4) for key, _ in task_manager.calibration.WAREHOUSE_REGIONS}

    def test_starting_scan_does_not_reset_progress(self):
        manager = self.initialization_manager()
        with tempfile.TemporaryDirectory() as directory:
            run_dir = Path(directory) / 'run'
            run_dir.mkdir()
            with (
                patch.object(task_manager.select_pets, 'load_config',
                             return_value=('Test game', (1920, 1080), self.warehouse_regions())),
                patch.object(task_manager.pet_store, 'save_progress') as save_progress,
                patch.object(task_manager.log_retention, 'begin_run', return_value=run_dir),
                patch.object(task_manager.subprocess, 'Popen') as launch,
                patch.object(task_manager.threading, 'Thread'),
            ):
                manager.initialize()

            launch.assert_called_once()
            self.assertIn(str(task_manager.user_data.REGIONS_PATH), launch.call_args.args[0])
            self.assertIn(str(run_dir), launch.call_args.args[0])
            self.assertEqual(manager.progress, {'旧奇波': 50})
            save_progress.assert_not_called()

    def test_initialize_keeps_progress_when_launch_fails(self):
        manager = self.initialization_manager()

        with tempfile.TemporaryDirectory() as directory:
            run_dir = Path(directory) / 'run'
            run_dir.mkdir()
            with (
                patch.object(task_manager.select_pets, 'load_config',
                             return_value=('Test game', (1920, 1080), self.warehouse_regions())),
                patch.object(task_manager.log_retention, 'begin_run', return_value=run_dir),
                patch.object(task_manager.subprocess, 'Popen', side_effect=OSError('启动被拒绝')),
                patch.object(task_manager.messagebox, 'showerror') as showerror,
            ):
                manager.initialize()

        self.assertEqual(manager.progress, {'旧奇波': 50})
        showerror.assert_called_once()
        self.assertIn('启动被拒绝', showerror.call_args.args[1])

    def test_gui_and_scripts_share_user_files_but_not_templates(self):
        paths = task_manager.user_data
        self.assertEqual(task_manager.PROGRESS_PATH, paths.PET_DATA_PATH)
        self.assertEqual(task_manager.pet_initializer.INDEX_PATH, paths.PET_DATA_PATH)
        self.assertEqual(task_manager.select_pets.PROGRESS_PATH, paths.PET_DATA_PATH)
        self.assertEqual(task_manager.calibration.CONFIG_PATH, paths.REGIONS_PATH)
        self.assertEqual(task_manager.ocr_config.CONFIG_PATH, paths.OCR_CONFIG_PATH)
        self.assertEqual(task_manager.pet_initializer.LOG_PATH, paths.INITIALIZATION_LOG)
        self.assertEqual(task_manager.select_pets.DEBUG_LOG_PATH, paths.CHALLENGE_LOG)
        self.assertEqual(task_manager.select_pets.IMAGE_ASSET_DIR, paths.RESOURCE_DIR / 'src')


if __name__ == '__main__':
    unittest.main()