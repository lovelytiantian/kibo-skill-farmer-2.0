import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import bootstrap
import ocr_check
import user_data


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_launcher_loads_without_site_packages(self):
        code = ('import app, sys; assert not {"task_manager", "ocr_config", "cnocr", '
                '"select_pets", "yaml", "PIL", "torch"} & sys.modules.keys()')
        subprocess.run([sys.executable, '-S', '-c', code], cwd=bootstrap.RESOURCE_DIR, check=True)
        launch_code = ('import launch, sys; assert not {"task_manager", "ocr_config", "cnocr", '
                       '"select_pets", "yaml", "PIL", "torch"} & sys.modules.keys()')
        subprocess.run([sys.executable, '-S', '-c', launch_code], cwd=bootstrap.RESOURCE_DIR, check=True)

    def test_private_process_does_not_inherit_frozen_tk_or_python(self):
        with patch.dict(os.environ, {'PYTHONHOME': 'old', 'TCL_LIBRARY': 'old', 'TK_LIBRARY': 'old'}), \
                patch.object(subprocess, 'run', return_value=Mock(returncode=0, stdout='ok')) as run:
            bootstrap.run(self.root, 'cpu', ['desktop.py'])
        args = run.call_args
        self.assertEqual(args.args[0], [str(self.root / 'python/python.exe'), 'desktop.py'])
        env = args.kwargs['env']
        self.assertFalse({'PYTHONHOME', 'TCL_LIBRARY', 'TK_LIBRARY', 'PYTHONPATH'} & env.keys())
        self.assertEqual(env['KIBO_DEVICE'], 'cpu')
        self.assertEqual(env['KIBO_MODEL_DIR'], str(self.root / 'models'))

    def test_lock_has_separate_runtimes_and_pinned_hashes(self):
        cpu = {name for name, *_ in bootstrap.packages('cpu')}
        gpu = {name for name, *_ in bootstrap.packages('gpu')}
        self.assertEqual(cpu - gpu, {'onnxruntime'})
        self.assertTrue({'onnxruntime-gpu', 'nvidia-cudnn-cu13', 'nvidia-cuda-runtime'} <= gpu - cpu)
        for path, sha, size in user_data.read_json(bootstrap.LOCK).values():
            self.assertRegex(sha, r'^[0-9a-f]{64}$')
            self.assertNotIn('..', path)
            self.assertRegex(path, r'\.(whl|tar.gz)$')
            self.assertGreater(size, 0)
        self.assertGreater(bootstrap.download_total('cpu'), bootstrap.PYTHON[2])

    @staticmethod
    def response(data):
        stream = io.BytesIO(data)
        stream.geturl = lambda: 'https://example.org/test'
        return stream

    @patch('bootstrap.time.sleep')
    @patch('bootstrap.urllib.request.urlopen')
    def test_network_and_hash_errors_retry_then_reuse_verified_cache(self, get, sleep):
        target = self.root / 'download'
        sha = hashlib.sha256(b'correct').hexdigest()
        get.side_effect = [TimeoutError(), self.response(b'wrong'), self.response(b'correct')]
        for _ in range(2):
            bootstrap.download('https://example.org/test', sha, target, Mock())
        self.assertEqual(get.call_count, 3)
        self.assertEqual(target.read_bytes(), b'correct')
        self.assertEqual(list(self.root.iterdir()), [target])

    @patch('bootstrap.time.sleep')
    @patch('bootstrap.urllib.request.urlopen')
    def test_bad_download_is_never_published(self, get, sleep):
        get.side_effect = [self.response(b'bad') for _ in range(3)]
        with self.assertRaisesRegex(RuntimeError, 'SHA-256'):
            bootstrap.download('https://example.org/test', '0' * 64, self.root / 'test', Mock())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_failed_reinstall_preserves_active_environment(self):
        active = self.root / 'env-old'
        python = bootstrap.interpreter(active)
        python.parent.mkdir(parents=True)
        python.write_bytes(b'original')
        user_data.write_json(self.root / 'cpu.json', {
            'lock': bootstrap.digest(bootstrap.LOCK), 'python': bootstrap.digest(python), 'runtime': active.name,
        })
        cache = self.root / 'cache'
        cache.mkdir()
        (cache / 'keep.bin').write_bytes(b'cache')
        with patch.object(bootstrap, 'check_target', return_value=100), \
                patch.object(bootstrap, 'fetch', return_value=(self.root / 'missing.tar.gz', {})):
            with self.assertRaises(OSError):
                bootstrap.install(self.root, 'cpu', 'PyPI', Mock())
        self.assertEqual(bootstrap.installed(self.root, 'cpu'), active)
        self.assertEqual(list(self.root.glob('env-*')), [active])
        self.assertTrue((cache / 'keep.bin').is_file())
        python.write_bytes(b'changed')
        self.assertIsNone(bootstrap.installed(self.root, 'cpu'))

    def test_uninstall_removes_runtime_but_keeps_user_progress(self):
        runtime = self.root / 'runtime'
        env = runtime / 'env-old'
        python = bootstrap.interpreter(env)
        python.parent.mkdir(parents=True)
        python.write_bytes(b'cpu')
        (runtime / 'cpu.json').write_text('{}', encoding='utf-8')
        (runtime / 'cache').mkdir()
        progress = self.root / 'pet_data.json'
        progress.write_text('{"keep": true}', encoding='utf-8')
        removed, failed = bootstrap.uninstall_runtime(runtime)
        self.assertFalse(failed)
        self.assertFalse(runtime.exists())
        self.assertTrue(progress.is_file())
        self.assertIn('env-old', removed)

    def test_successful_install_removes_unused_runtimes_and_cache(self):
        active = self.root / 'env-old'
        gpu = self.root / 'env-gpu'
        stale = self.root / 'env-stale'
        for runtime, marker in ((active, b'cpu'), (gpu, b'gpu'), (stale, b'stale')):
            python = bootstrap.interpreter(runtime)
            python.parent.mkdir(parents=True)
            python.write_bytes(marker)
        cache = self.root / 'cache'
        cache.mkdir()
        (cache / 'python-3.11.18.tar.gz').write_bytes(b'cached')
        user_data.write_json(self.root / 'cpu.json', {
            'lock': bootstrap.digest(bootstrap.LOCK),
            'python': bootstrap.digest(bootstrap.interpreter(active)),
            'runtime': active.name,
        })
        user_data.write_json(self.root / 'gpu.json', {
            'lock': bootstrap.digest(bootstrap.LOCK),
            'python': bootstrap.digest(bootstrap.interpreter(gpu)),
            'runtime': gpu.name,
        })
        bootstrap.prune_after_install(self.root, Mock())
        self.assertTrue(active.is_dir())
        self.assertTrue(gpu.is_dir())
        self.assertFalse(stale.exists())
        self.assertFalse(cache.exists())

    def test_ocr_requires_matching_success_marker_without_download(self):
        hashes = [sha for sha, _ in bootstrap.MODELS.values()]
        with patch.object(bootstrap, 'digest', side_effect=hashes), \
                patch.object(bootstrap, 'run', return_value='KIBO_OCR_OK:cpu\n'), \
                patch('bootstrap.urllib.request.urlopen') as network:
            with self.assertRaisesRegex(RuntimeError, '自检'):
                bootstrap.check_ocr(self.root, 'gpu', Mock())
        network.assert_not_called()
        with self.assertRaisesRegex(RuntimeError, '禁止联网'):
            ocr_check.offline('socket.connect', ())

    @patch('bootstrap.urllib.request.urlopen')
    def test_cancel_stops_download_without_publishing(self, get):
        job = bootstrap.Job()
        payload = b'correct-bytes'
        sha = hashlib.sha256(payload).hexdigest()

        class SlowResponse:
            def geturl(self):
                return 'https://example.org/test'

            def read(self, _size):
                job.cancel()
                return payload

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        get.return_value = SlowResponse()
        with self.assertRaises(bootstrap.Cancelled):
            bootstrap.download('https://example.org/test', sha, self.root / 'file', Mock(), job)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_pause_blocks_until_resume_or_cancel(self):
        job = bootstrap.Job()
        job.pause()
        finished = []

        def waiter():
            job.check()
            finished.append(True)

        thread = __import__('threading').Thread(target=waiter)
        thread.start()
        thread.join(0.3)
        self.assertTrue(thread.is_alive())
        job.resume()
        thread.join(1)
        self.assertEqual(finished, [True])

    def test_gpu_requires_cuda_kernel_in_each_real_session(self):
        def session(provider):
            trace = self.root / provider
            trace.write_text(json.dumps([{'cat': 'Node', 'args': {'provider': provider}}]))
            return Mock(end_profiling=Mock(return_value=trace))

        cuda = session('CUDAExecutionProvider')
        cpu = session('CPUExecutionProvider')
        ocr_check.verify_cuda([cuda])
        for sessions in ([], [cpu], [cuda, cpu]):
            with self.assertRaises(RuntimeError):
                ocr_check.verify_cuda(sessions)


if __name__ == '__main__':
    unittest.main()
