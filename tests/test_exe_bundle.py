import unittest

import exe_bundle


class ExeBundleTests(unittest.TestCase):
    def test_each_launcher_packs_only_its_own_files(self):
        assistant = {source for source, _dest in exe_bundle.assistant_datas()}
        installer = {source for source, _dest in exe_bundle.installer_datas()}
        uninstaller = exe_bundle.uninstall_datas()

        self.assertIn('src/calibration_preview.png', assistant)
        self.assertIn('src/没有装备奇波.png', assistant)
        self.assertIn('src/mascot.png', assistant)
        self.assertIn('src/mascot_smile.png', assistant)
        self.assertIn('src/mascot_fairy.png', assistant)
        self.assertIn('src/mascot_laugh.png', assistant)
        self.assertIn('ocr_debug/regions.json', assistant)
        self.assertIn('src/开始挑战.png', installer)
        self.assertNotIn('src/没有装备奇波.png', installer)
        self.assertNotIn('src/calibration_preview.png', installer)
        self.assertNotIn('src/mascot.png', installer)
        self.assertNotIn('ocr_debug/regions.json', installer)
        self.assertEqual(uninstaller, [])
        self.assertTrue(installer < assistant)
