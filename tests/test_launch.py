import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import bootstrap
import elevate
import launch
import user_data


class ElevateTests(unittest.TestCase):
    def test_already_admin_does_not_relaunch(self):
        with patch.object(elevate, 'is_admin', return_value=True), \
                patch.object(elevate.ctypes.windll.shell32, 'ShellExecuteW') as launch_admin:
            self.assertTrue(elevate.ensure_admin())
        launch_admin.assert_not_called()

    def test_declined_uac_returns_false(self):
        with patch.object(elevate, 'is_admin', return_value=False), \
                patch.object(elevate.ctypes.windll.shell32, 'ShellExecuteW', return_value=5):
            self.assertFalse(elevate.ensure_admin())

    def test_accepted_uac_exits_the_unelevated_process(self):
        with patch.object(elevate, 'is_admin', return_value=False), \
                patch.object(elevate.ctypes.windll.shell32, 'ShellExecuteW', return_value=42), \
                patch.object(elevate.sys, 'exit', side_effect=SystemExit(0)) as exit_process:
            with self.assertRaises(SystemExit):
                elevate.ensure_admin()
        exit_process.assert_called_once_with(0)


class LaunchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = self.root / 'launcher.json'

    def test_saved_runtime_prefers_recorded_device(self):
        runtime = self.root / 'env-cpu'
        python = bootstrap.interpreter(runtime)
        python.parent.mkdir(parents=True)
        python.write_bytes(b'cpu')
        user_data.write_json(self.root / 'cpu.json', {
            'lock': bootstrap.digest(bootstrap.LOCK),
            'python': bootstrap.digest(python),
            'runtime': runtime.name,
        })
        user_data.write_json(self.settings, {'path': str(self.root), 'device': 'cpu'})
        with patch.object(bootstrap, 'SETTINGS', self.settings):
            found, device = launch.saved_runtime()
        self.assertEqual(found, runtime)
        self.assertEqual(device, 'cpu')

    def test_missing_runtime_returns_none(self):
        user_data.write_json(self.settings, {'path': str(self.root), 'device': 'cpu'})
        with patch.object(bootstrap, 'SETTINGS', self.settings):
            found, device = launch.saved_runtime()
        self.assertIsNone(found)
        self.assertEqual(device, 'cpu')


if __name__ == '__main__':
    unittest.main()
