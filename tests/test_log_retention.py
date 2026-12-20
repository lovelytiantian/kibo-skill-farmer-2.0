import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import desktop
import log_retention
import user_data


class LogRetentionTests(unittest.TestCase):
    def setUp(self):
        self.debug = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'ocr_debug'
        self.debug.mkdir()
        user_data.write_json(self.debug / 'regions.json', {'regions': {}})
        user_data.write_json(self.debug / 'catalog_regions.json', {'regions': {}})

    def test_keeps_only_the_latest_three_runs_of_each_kind(self):
        created = []
        for index in range(4):
            created.append(log_retention.begin_run(
                'warehouse', self.debug, when=datetime(2026, 12, 20, 12, 0, index)))
            log_retention.begin_run(
                'catalog', self.debug, when=datetime(2026, 12, 20, 13, 0, index))
        warehouse_runs = log_retention.list_runs('warehouse', self.debug)
        catalog_runs = log_retention.list_runs('catalog', self.debug)
        self.assertEqual(len(warehouse_runs), 3)
        self.assertEqual(len(catalog_runs), 3)
        self.assertFalse(created[0].exists())
        self.assertTrue(created[-1].exists())
        self.assertEqual(log_retention.latest_log('warehouse', self.debug).name, 'initialization.log')
        self.assertTrue((self.debug / 'regions.json').is_file())
        self.assertTrue((self.debug / 'catalog_regions.json').is_file())

    def test_migrates_legacy_logs_and_screenshots_without_touching_calibration(self):
        (self.debug / 'initialization.log').write_text('old warehouse', encoding='utf-8')
        (self.debug / 'catalog_scan.log').write_text('old catalog', encoding='utf-8')
        (self.debug / 'challenge.log').write_text('old challenge', encoding='utf-8')
        (self.debug / 'page_number_raw.png').write_bytes(b'page')
        catalog = self.debug / 'catalog'
        catalog.mkdir()
        (catalog / 'page_01.png').write_bytes(b'catalog')
        top = self.debug / 'top'
        top.mkdir()
        (top / 'page_001_attempt_01_r01_c01.png').write_bytes(b'slice')

        log_retention.prepare(self.debug)

        self.assertFalse((self.debug / 'initialization.log').exists())
        self.assertFalse((self.debug / 'catalog').exists())
        self.assertFalse((self.debug / 'top').exists())
        warehouse = log_retention.latest_run('warehouse', self.debug)
        catalog_run = log_retention.latest_run('catalog', self.debug)
        challenge = log_retention.latest_run('challenge', self.debug)
        self.assertEqual((warehouse / 'initialization.log').read_text(encoding='utf-8'), 'old warehouse')
        self.assertTrue((warehouse / 'top' / 'page_001_attempt_01_r01_c01.png').is_file())
        self.assertTrue((warehouse / 'page_number_raw.png').is_file())
        self.assertTrue((catalog_run / 'catalog' / 'page_01.png').is_file())
        self.assertEqual((challenge / 'challenge.log').read_text(encoding='utf-8'), 'old challenge')
        self.assertTrue((self.debug / 'regions.json').is_file())
        self.assertTrue((self.debug / 'catalog_regions.json').is_file())

    def test_prepare_profiles_archives_legacy_debug_files(self):
        directory = self.debug.parent
        (self.debug / 'catalog_scan.log').write_text('legacy', encoding='utf-8')
        desktop.prepare_profiles(None, directory)
        self.assertFalse((self.debug / 'catalog_scan.log').exists())
        run = log_retention.latest_run('catalog', self.debug)
        self.assertEqual((run / 'catalog_scan.log').read_text(encoding='utf-8'), 'legacy')
        self.assertTrue((self.debug / 'regions.json').is_file())


if __name__ == '__main__':
    unittest.main()
