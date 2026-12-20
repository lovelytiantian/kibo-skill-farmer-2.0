import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import migration
import pet_catalog
import pet_store
import user_data


class UserDataTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.old = self.root / '旧版'
        self.old.mkdir()
        self.user = self.root / '用户数据'
        self.pet_path = self.user / 'pet_data.json'

    def migrate(self):
        migration.initialize_user_data(self.old, self.user)

    def seed(self):
        user_data.write_json(self.old / 'pet_data.json', {
            'schema_version': 1, 'initialized': True,
            'records': [{'name': '甲', 'id': 'a', 'page': 3, 'row': 1, 'column': 2,
                         'viewport': 'bottom', 'scan_order': 0}],
            'progress': {'甲': 49},
        })
        user_data.write_bytes(self.old / 'settings.json', '{"debug":false}'.encode('utf-8-sig'))
        user_data.write_bytes(self.old / 'config.yaml', b'# custom\r\ndevice: cpu\r\n')
        user_data.write_json(self.old / 'ocr_debug/regions.json', {'regions': {}})

    def assert_copies(self):
        backup, = (self.user / 'backups').iterdir()
        for name in migration.PROFILES:
            expected = (self.old / name).read_bytes()
            self.assertEqual((backup / name).read_bytes(), expected, name)
            self.assertEqual((self.user / name).read_bytes(), expected, name)

    def test_migrates_ocr_and_calibration_without_old_database_or_settings(self):
        self.seed()
        for name in ('challenge.log', 'capture.png'):
            (self.old / 'ocr_debug' / name).write_bytes(b'private')
        self.migrate()
        self.assert_copies()
        self.assertFalse(list(self.user.rglob('*.log')))
        self.assertFalse(list(self.user.rglob('*.png')))
        self.assertFalse(self.pet_path.exists())
        self.assertFalse((self.user / 'settings.json').exists())
        self.assertTrue((self.old / 'pet_data.json').is_file())
        self.assertTrue((self.old / 'settings.json').is_file())
        self.migrate()
        self.assertEqual(len(list((self.user / 'backups').iterdir())), 1)

    def test_existing_user_files_win_even_on_first_run(self):
        self.seed()
        user_data.write_bytes(self.user / 'config.yaml', b'device: gpu\n')
        self.migrate()
        self.assertEqual((self.user / 'config.yaml').read_bytes(), b'device: gpu\n')
        self.assertFalse((self.user / 'config-origin.json').exists())
        self.assertTrue((self.user / 'ocr_debug/regions.json').is_file())

    def test_backup_failure_publishes_nothing_and_can_retry(self):
        self.seed()
        with patch.object(migration, 'write_bytes', side_effect=OSError('磁盘已满')):
            with self.assertRaises(OSError):
                self.migrate()
        self.assertFalse((self.user / 'config.yaml').exists())
        self.migrate()
        self.assertTrue((self.user / 'config.yaml').is_file())

    def test_interrupted_publication_never_overwrites_newer_data(self):
        self.seed()

        def fail_on_regions(path, content, **kwargs):
            if path == self.user / 'ocr_debug' / 'regions.json':
                raise OSError('访问被拒绝')
            user_data.write_bytes(path, content, **kwargs)

        with patch.object(migration, 'write_bytes', side_effect=fail_on_regions):
            with self.assertRaises(OSError):
                self.migrate()
        self.assertTrue((self.user / 'config.yaml').is_file())
        user_data.write_bytes(self.user / 'config.yaml', b'device: gpu\n')
        self.migrate()
        self.assertEqual((self.user / 'config.yaml').read_bytes(), b'device: gpu\n')
        self.assertTrue((self.user / 'ocr_debug/regions.json').is_file())

    def test_empty_install_and_directory_override(self):
        with patch.dict(os.environ, {'KIBO_DATA_DIR': str(self.user)}):
            self.assertEqual(user_data.user_directory(), self.user)
        with patch.dict(os.environ, {'KIBO_DATA_DIR': '', 'LOCALAPPDATA': str(self.root)}):
            self.assertEqual(user_data.user_directory(), self.root / 'KiboSkillFarmer')
        with self.assertRaises(ValueError):
            migration.initialize_user_data(self.old, self.old)
        self.migrate()
        self.assertFalse(self.pet_path.exists())
        self.assertFalse((self.user / 'backups').exists())

    def test_atomic_save_failure_keeps_previous_document(self):
        pet_store.initialize_catalog(self.pet_path)
        progress = pet_store.load_progress(self.pet_path)
        progress['小芽狐'] = 10
        pet_store.save_progress(self.pet_path, progress)
        with patch.object(Path, 'replace', side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                failed = dict(progress)
                failed['小芽狐'] = 11
                pet_store.save_progress(self.pet_path, failed)
        self.assertEqual(pet_store.load_progress(self.pet_path)['小芽狐'], 10)
        self.assertEqual(set(pet_store.load_progress(self.pet_path)), set(pet_catalog.TASK_IDS))
        self.assertFalse(list(self.user.glob('*.tmp')))

    def test_settings_replace_previous_document_and_reject_invalid_file(self):
        settings = self.user / 'settings.json'
        user_data.save_settings({'debug': True, 'stop_hotkey': 'Ctrl+C'}, settings)
        user_data.save_settings({'debug': False, 'stop_hotkey': 'Ctrl+C'}, settings)
        self.assertEqual(user_data.read_json(settings), {'debug': False, 'stop_hotkey': 'Ctrl+C'})
        settings.write_bytes(b'{')
        with self.assertRaises(ValueError):
            user_data.save_settings({}, settings)
        self.assertEqual(settings.read_bytes(), b'{')
