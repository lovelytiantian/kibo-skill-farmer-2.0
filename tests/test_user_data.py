import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import migration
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
        data = {
            'schema_version': 1, 'initialized': True, 'original_field': [1, 2],
            'records': [{'name': '甲', 'id': 'a', 'page': 3, 'row': 1, 'column': 2,
                         'viewport': 'bottom', 'scan_order': 0}],
            'progress': {'甲': 49, '无位置': 50, '未开始': 0},
        }
        user_data.write_json(self.old / 'pet_data.json', data)
        user_data.write_bytes(self.old / 'settings.json', '{"debug":false}'.encode('utf-8-sig'))
        user_data.write_bytes(self.old / 'config.yaml', b'# custom\r\ndevice: cpu\r\n')
        user_data.write_json(self.old / 'ocr_debug/regions.json', {'regions': {}})
        return data

    def assert_copies(self):
        backup, = (self.user / 'backups').iterdir()
        for name in migration.PROFILES:
            expected = (self.old / name).read_bytes()
            self.assertEqual((backup / name).read_bytes(), expected, name)
            self.assertEqual((self.user / name).read_bytes(), expected, name)

    def test_migrates_only_profiles_and_keeps_unlocated_progress(self):
        data = self.seed()
        for name in ('challenge.log', 'capture.png'):
            (self.old / 'ocr_debug' / name).write_bytes(b'private')
        self.migrate()
        self.assert_copies()
        self.assertFalse(list(self.user.rglob('*.log')))
        self.assertFalse(list(self.user.rglob('*.png')))
        self.assertEqual(pet_store.load_index(self.pet_path)['records'][0]['row'], 5)
        self.assertEqual(pet_store.load_progress(self.pet_path), data['progress'])
        pet_store.save_progress(self.pet_path, {**data['progress'], '甲': 50})
        self.migrate()
        self.assertEqual(pet_store.load_pet_data(self.pet_path),
                         {**data, 'progress': {**data['progress'], '甲': 50}})
        self.assertEqual(user_data.read_json(self.old / 'pet_data.json'), data)
        self.assertEqual(len(list((self.user / 'backups').iterdir())), 1)
        self.pet_path.unlink()
        self.migrate()
        self.assertFalse(self.pet_path.exists(), '重启不应复活已删除的数据')

    def test_existing_user_files_win_even_on_first_run(self):
        self.seed()
        pet_store.save_progress(self.pet_path, {'新进度': 16})
        user_data.write_bytes(self.user / 'config.yaml', b'device: gpu\n')
        self.migrate()
        self.assertEqual(pet_store.load_progress(self.pet_path), {'新进度': 16})
        self.assertEqual((self.user / 'config.yaml').read_bytes(), b'device: gpu\n')
        self.assertFalse((self.user / 'config-origin.json').exists())
        self.assertTrue((self.user / 'settings.json').is_file())

    def test_backup_failure_publishes_nothing_and_can_retry(self):
        data = self.seed()
        with patch.object(migration, 'write_bytes', side_effect=OSError('磁盘已满')):
            with self.assertRaises(OSError):
                self.migrate()
        self.assertFalse(self.pet_path.exists())
        self.assertEqual(pet_store.load_pet_data(self.old / 'pet_data.json'), data)
        self.migrate()
        self.assertEqual(pet_store.load_pet_data(self.pet_path), data)

    def test_interrupted_publication_never_overwrites_newer_data(self):
        self.seed()

        def fail_on_settings(path, content, **kwargs):
            if path == self.user / 'settings.json':
                raise OSError('访问被拒绝')
            user_data.write_bytes(path, content, **kwargs)

        with patch.object(migration, 'write_bytes', side_effect=fail_on_settings):
            with self.assertRaises(OSError):
                self.migrate()
        self.assertTrue(self.pet_path.is_file())
        pet_store.save_progress(self.pet_path, {'新进度': 12})
        self.migrate()
        self.assertEqual(pet_store.load_progress(self.pet_path), {'新进度': 12})
        self.assertTrue((self.user / 'settings.json').is_file())

    def test_invalid_progress_is_backed_up_but_not_published(self):
        data = self.seed()
        data['progress']['甲'] = True
        user_data.write_json(self.old / 'pet_data.json', data)
        with self.assertRaises(ValueError):
            self.migrate()
        self.assertFalse(any((self.user / name).exists() for name in migration.PROFILES))
        backup, = (self.user / 'backups').iterdir()
        self.assertEqual(user_data.read_json(backup / 'pet_data.json'), data)
        self.seed()
        self.migrate()
        self.assertTrue(self.pet_path.exists())

    def test_separate_legacy_files_are_merged_only_when_combined_file_absent(self):
        data = self.seed()
        user_data.write_json(self.old / migration.OLD_INDEX, data)
        user_data.write_json(self.old / migration.OLD_PROGRESS, {'乙': 23})
        (self.old / 'pet_data.json').unlink()
        self.migrate()
        self.assertEqual(pet_store.load_pet_data(self.pet_path), {**data, 'progress': {'乙': 23}})
        other = self.root / '另一个用户'
        self.seed()
        migration.initialize_user_data(self.old, other)
        self.assertEqual(pet_store.load_pet_data(other / 'pet_data.json'), data)

    def test_empty_install_and_directory_override(self):
        with patch.dict(os.environ, {'KIBO_DATA_DIR': str(self.user)}):
            self.assertEqual(user_data.user_directory(), self.user)
        with patch.dict(os.environ, {'KIBO_DATA_DIR': '', 'LOCALAPPDATA': str(self.root)}):
            self.assertEqual(user_data.user_directory(), self.root / 'KiboSkillFarmer')
        with self.assertRaises(ValueError):
            migration.initialize_user_data(self.old, self.old)
        self.migrate()
        self.assertEqual(pet_store.load_progress(self.pet_path), {})
        self.assertFalse(self.pet_path.exists())
        self.assertFalse((self.user / 'backups').exists())

    def test_atomic_save_failure_keeps_previous_document(self):
        pet_store.save_progress(self.pet_path, {'甲': 10})
        with patch.object(Path, 'replace', side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                pet_store.save_progress(self.pet_path, {'甲': 11})
        self.assertEqual(pet_store.load_progress(self.pet_path), {'甲': 10})
        self.assertFalse(list(self.user.glob('*.tmp')))

    def test_settings_preserve_unknown_keys_and_reject_invalid_document(self):
        settings = self.user / 'settings.json'
        user_data.save_settings({'custom': 42}, settings)
        user_data.save_settings({'debug': False}, settings)
        self.assertEqual(user_data.read_json(settings), {'custom': 42, 'debug': False})
        settings.write_bytes(b'{')
        with self.assertRaises(ValueError):
            user_data.save_settings({}, settings)
        self.assertEqual(settings.read_bytes(), b'{')

    @unittest.skipUnless(os.environ.get('KIBO_VERIFY_LEGACY'), '可选：指定待验证的旧安装目录')
    def test_real_installation_copy(self):
        source = Path(os.environ['KIBO_VERIFY_LEGACY'])
        for name in migration.PROFILES:
            target = self.old / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / name, target)
        before = user_data.read_json(self.old / 'pet_data.json')
        self.migrate()
        self.assert_copies()
        self.assertEqual(pet_store.load_pet_data(self.pet_path), before)
        counts = pet_store.load_progress(self.pet_path)
        self.assertEqual(counts, before['progress'])
        records = pet_store.load_index(self.pet_path)['records']
        unlocated = set(counts) - {pet_store.normalize(record['name']) for record in records}
        pet_store.save_progress(self.pet_path, counts)
        self.assertEqual(pet_store.load_pet_data(self.pet_path), before)
        print(f'已逐项验证：{len(counts)} 条进度，{len(records)} 条位置记录，'
              f'{len(unlocated)} 个无位置任务。')
