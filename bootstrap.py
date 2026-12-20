"""Windows private runtime installer. Keep the launcher standard-library only."""

import hashlib
import http.client
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from user_data import RESOURCE_DIR, USER_DIR, read_json, write_json


SETTINGS = USER_DIR / 'launcher.json'
# Never put the launcher's _tkinter.pyd or Tcl DLLs on the private sys.path.
SCRIPTS = RESOURCE_DIR / 'scripts' if getattr(sys, 'frozen', False) else RESOURCE_DIR
LOCK = SCRIPTS / 'windows-lock.json'
SOURCES = {
    'PyPI': 'https://files.pythonhosted.org/packages/',
    '清华镜像': 'https://pypi.tuna.tsinghua.edu.cn/packages/',
}
PYTHON = (
    'https://github.com/astral-sh/python-build-standalone/releases/download/20261215/'
    'cpython-3.11.18%2B20261215-x86_64-pc-windows-msvc-install_only.tar.gz',
    '5a58e2f6b1dae96d8c6494b9d6452ef428498a6513a6097a157a6569f7aeb489',
    49197934,
)
MODEL_URL = 'https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/'
MODELS = {
    'rec': ('5825fc7ebf84ae7a412be049820b4d86d77620f204a041697b0494669b1742c5', 16631306),
    'det': ('4d97c44a20d30a81aad087d6a396b08f786c4635742afc391f6621f5c6ae78ae', 4819576),
}
MIN_GIB = {'cpu': 3, 'gpu': 12}


class Cancelled(Exception):
    """The user stopped the current install or check."""


class Job:
    """Pause, resume, or cancel a background install. Safe to call from the UI thread."""

    def __init__(self):
        self._cancel = threading.Event()
        self._resume = threading.Event()
        self._resume.set()
        self._lock = threading.Lock()
        self._process = None

    def paused(self):
        return not self._resume.is_set() and not self._cancel.is_set()

    def pause(self):
        if not self._cancel.is_set():
            self._resume.clear()

    def resume(self):
        self._resume.set()

    def cancel(self):
        self._cancel.set()
        self._resume.set()
        with self._lock:
            process = self._process
        if process and process.poll() is None:
            process.terminate()

    def check(self):
        while True:
            if self._cancel.is_set():
                raise Cancelled('已取消')
            if self._resume.wait(0.2):
                if self._cancel.is_set():
                    raise Cancelled('已取消')
                return

    def watch(self, process):
        with self._lock:
            self._process = process
        if self._cancel.is_set() and process.poll() is None:
            process.terminate()

    def unwatch(self):
        with self._lock:
            self._process = None


def hardware():
    cpu, adapters = platform.processor(), []
    if os.name == 'nt':
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'HARDWARE\DESCRIPTION\System\CentralProcessor\0') as key:
                cpu = winreg.QueryValueEx(key, 'ProcessorNameString')[0].strip()
        except OSError:
            pass
        display = r'SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}'
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, display) as key:
                for index in range(winreg.QueryInfoKey(key)[0]):
                    name = winreg.EnumKey(key, index)
                    if name.isdigit():
                        try:
                            with winreg.OpenKey(key, name) as adapter:
                                adapters.append(winreg.QueryValueEx(adapter, 'DriverDesc')[0])
                        except OSError:
                            continue
        except OSError:
            pass
    return cpu, adapters


def check_target(root, device):
    if platform.system() != 'Windows' or platform.machine().lower() not in ('amd64', 'x86_64'):
        raise RuntimeError('仅支持 Windows x64。')
    if not root.is_absolute() or device not in MIN_GIB:
        raise ValueError('请选择绝对安装路径和有效设备。')
    parent = root
    while not parent.exists() and parent.parent != parent:
        parent = parent.parent
    if not parent.is_dir():
        raise ValueError('安装盘或目录不可用。')
    return shutil.disk_usage(parent).free / 1024**3


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def download(url, expected, target, log, job=None, on_bytes=None, size=None):
    """Cache only complete, verified downloads. Recheck on every retry."""
    job = job or Job()
    if target.is_file() and digest(target) == expected:
        if on_bytes:
            on_bytes(size or target.stat().st_size)
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(1, 4):
        tmp = None
        received = 0
        try:
            job.check()
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
                tmp = Path(stream.name)
                with urllib.request.urlopen(url, timeout=60) as response:
                    if not response.geturl().startswith('https://'):
                        raise ValueError('下载源未使用 HTTPS。')
                    while True:
                        job.check()
                        chunk = response.read(256 * 1024)
                        if not chunk:
                            break
                        stream.write(chunk)
                        received += len(chunk)
                        if on_bytes:
                            on_bytes(len(chunk))
            if digest(tmp) != expected:
                raise ValueError('SHA-256 校验失败')
            tmp.replace(target)
            return target
        except Cancelled:
            if on_bytes and received:
                on_bytes(-received)
            raise
        except (OSError, http.client.HTTPException, ValueError) as error:
            if on_bytes and received:
                on_bytes(-received)
            if attempt == 3:
                raise RuntimeError(f'下载失败：{target.name}：{error}') from error
            log(f'{target.name}：{error}，正在重试 ({attempt}/2)…')
            deadline = time.time() + attempt
            while time.time() < deadline:
                job.check()
                time.sleep(0.1)
        finally:
            if tmp:
                tmp.unlink(missing_ok=True)


def packages(device):
    for name, (path, sha, size) in read_json(LOCK).items():
        gpu_only = name == 'onnxruntime-gpu' or (name.startswith('nvidia-') and name != 'nvidia-ml-py')
        if (device == 'cpu' and gpu_only) or (device == 'gpu' and name == 'onnxruntime'):
            continue
        yield name, path, sha, size


def download_total(device):
    return PYTHON[2] + sum(size for _, size in MODELS.values()) + sum(
        size for _, _, _, size in packages(device))


def fetch(root, device, source, log, job=None, progress=None):
    job = job or Job()
    cache = root / 'cache'
    total = download_total(device)
    done = 0
    lock = threading.Lock()

    def report(message):
        if progress:
            progress(min(80.0, 80.0 * done / total), message)

    def on_bytes(delta):
        nonlocal done
        with lock:
            done = max(0, done + delta)
            report(f'正在下载运行文件（{done / 1024**2:.0f} / {total / 1024**2:.0f} MB）')

    log('正在下载并校验 Python 3.11.18…')
    report('正在下载 Python…')
    archive = download(*PYTHON[:2], cache / 'python-3.11.18.tar.gz', log, job, on_bytes, PYTHON[2])
    for kind, (sha, size) in MODELS.items():
        log(f'正在校验 PP-OCRv5 {kind} 模型…')
        download(f'{MODEL_URL}{kind}/ch_PP-OCRv5_{kind}_mobile.onnx', sha,
                 cache / f'{kind}.onnx', log, job, on_bytes, size)
    files = {}
    items = list(packages(device))
    with ThreadPoolExecutor(max_workers=5) as pool:
        tasks = {pool.submit(download, SOURCES[source] + path, sha, cache / Path(path).name,
                             log, job, on_bytes, size): name
                 for name, path, sha, size in items}
        try:
            for task in as_completed(tasks):
                job.check()
                files[tasks[task]] = task.result()
                log(f'已校验 {len(files)}/{len(tasks)}：{task.result().name}')
        except Exception:
            for task in tasks:
                task.cancel()
            raise
    return archive, files


def interpreter(runtime):
    return runtime / 'python' / 'python.exe'


def run(runtime, device, args, *, timeout=None, cwd=SCRIPTS, job=None):
    """Never launch the frozen executable as Python or inherit its Tk paths."""
    env = os.environ.copy()
    for key in ('PYTHONPATH', 'PYTHONHOME', 'TCL_LIBRARY', 'TK_LIBRARY', 'VIRTUAL_ENV'):
        env.pop(key, None)
    env.update(PYTHONUTF8='1', PYTHONIOENCODING='utf-8', PYTHONNOUSERSITE='1',
               KIBO_MODEL_DIR=str(runtime / 'models'), KIBO_DEVICE=device,
               PIP_CONFIG_FILE=os.devnull, HF_HUB_OFFLINE='1')
    if getattr(sys, 'frozen', False) and os.name == 'nt':
        import ctypes
        # PyInstaller adds its extraction directory to the child DLL search path.
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    command = [str(interpreter(runtime)), *map(str, args)]
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    if job is None:
        result = subprocess.run(
            command, cwd=cwd, env=env, creationflags=flags, timeout=timeout,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding='utf-8', errors='replace',
        )
        if result.returncode:
            raise RuntimeError(f'子进程退出 ({result.returncode})：\n{result.stdout[-2000:]}')
        return result.stdout

    job.check()
    process = subprocess.Popen(
        command, cwd=cwd, env=env, creationflags=flags,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        encoding='utf-8', errors='replace',
    )
    job.watch(process)
    deadline = None if timeout is None else time.time() + timeout
    try:
        while True:
            if job._cancel.is_set():
                process.terminate()
                process.wait(timeout=10)
                raise Cancelled('已取消')
            if deadline and time.time() > deadline:
                process.terminate()
                process.wait(timeout=10)
                raise RuntimeError('子进程超时。')
            try:
                output, _ = process.communicate(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                continue
        if process.returncode:
            raise RuntimeError(f'子进程退出 ({process.returncode})：\n{output[-2000:]}')
        return output
    finally:
        job.unwatch()
        if process.poll() is None:
            process.terminate()


def check_ocr(runtime, device, log, job=None, progress=None):
    job = job or Job()
    job.check()
    for kind, (sha, _) in MODELS.items():
        if digest(runtime / 'models' / f'{kind}.onnx') != sha:
            raise ValueError(f'{kind} 模型损坏，请重新安装。')
    if progress:
        progress(92, f'正在用样例图片检查文字识别（{device.upper()}）…')
    log('正在检查文字识别，第一次可能需要稍等一会儿…')
    output = run(runtime, device, ['ocr_check.py'], timeout=180, job=job)
    if f'KIBO_OCR_OK:{device}' not in output.splitlines():
        raise RuntimeError('未收到 OCR 自检成功标记。')
    log('文字识别检查通过：样例图片中的“开始挑战”已正确识别。')
    if progress:
        progress(100, '检查完成')


def installed(root, device):
    try:
        record = read_json(root / f'{device}.json')
        if (not isinstance(record, dict) or record.get('lock') != digest(LOCK)
                or not re.fullmatch(r'env-[\w-]+', str(record.get('runtime')))):
            return None
        runtime = root / record['runtime']
        if digest(interpreter(runtime)) == record.get('python'):
            return runtime
    except (OSError, ValueError):
        pass
    return None


def prune_after_install(root, log):
    """Keep only runtimes still recorded as active. Drop leftover env folders and cache."""
    keep = set()
    for device in MIN_GIB:
        runtime = installed(root, device)
        if runtime:
            keep.add(runtime.resolve())
    leftovers = []
    for path in root.glob('env-*'):
        if path.resolve() in keep:
            continue
        try:
            shutil.rmtree(path)
        except OSError:
            leftovers.append(path.name)
    cache = root / 'cache'
    if cache.exists():
        try:
            shutil.rmtree(cache)
        except OSError:
            leftovers.append('cache')
    if leftovers:
        log('安装已完成，但这些旧文件没能删除：' + '、'.join(leftovers))
    else:
        log('已删除旧的运行环境和下载缓存。')


def saved_install_root():
    try:
        saved = read_json(SETTINGS)
    except (OSError, ValueError):
        saved = {}
    if isinstance(saved, dict) and saved.get('path'):
        return Path(saved['path'])
    return USER_DIR / 'runtime'


def uninstall_runtime(root):
    """Remove the private Python runtime, models, and pip packages. Keep user progress."""
    root = Path(root)
    if not root.is_absolute():
        raise ValueError('卸载路径必须是绝对路径。')
    removed = []
    failed = []
    targets = []
    if root.is_dir():
        targets.extend(sorted(root.glob('env-*')))
        targets.extend(root / name for name in ('cache', 'cpu.json', 'gpu.json') if (root / name).exists())
    for path in targets:
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
            removed.append(path.name)
        except OSError:
            failed.append(path.name)
    if root.is_dir() and not any(root.iterdir()):
        try:
            root.rmdir()
            removed.append(root.name)
        except OSError:
            failed.append(root.name)
    return removed, failed


def install(root, device, source, log, job=None, progress=None):
    job = job or Job()
    if check_target(root, device) < MIN_GIB[device]:
        raise RuntimeError(f'请预留至少 {MIN_GIB[device]} GiB 空间。')
    archive, files = fetch(root, device, source, log, job, progress)
    # Never modify a working interpreter in place; pip scripts contain absolute paths.
    runtime = Path(tempfile.mkdtemp(prefix='env-', dir=root))
    try:
        job.check()
        if progress:
            progress(82, '正在解压 Python…')
        log('解压私有 Python…')
        with tarfile.open(archive) as bundle:
            bundle.extractall(runtime, filter='data')
        (runtime / 'models').mkdir()
        for kind in MODELS:
            shutil.copyfile(root / 'cache' / f'{kind}.onnx', runtime / 'models' / f'{kind}.onnx')
        job.check()
        if progress:
            progress(86, '正在安装运行组件…')
        log('离线安装已校验的依赖，请稍候…')
        pip = ['-I', '-m', 'pip', '--isolated', 'install', '--no-index', '--no-cache-dir',
               '--no-deps', '--no-build-isolation', '--disable-pip-version-check', '--no-compile']
        tools = [files.pop(name) for name in ('setuptools', 'wheel', 'packaging')]
        run(runtime, device, [*pip, *tools], cwd=runtime, timeout=180, job=job)
        job.check()
        if progress:
            progress(90, '正在安装其余组件…')
        run(runtime, device, [*pip, *sorted(files.values())], cwd=runtime, timeout=1200, job=job)
        run(runtime, device, ['-I', '-m', 'pip', 'check'], cwd=runtime, timeout=120, job=job)
        check_ocr(runtime, device, log, job, progress)
        write_json(root / f'{device}.json', {
            'runtime': runtime.name, 'lock': digest(LOCK), 'python': digest(interpreter(runtime)),
        })
        prune_after_install(root, log)
        return runtime
    except Exception:
        shutil.rmtree(runtime, ignore_errors=True)
        raise
