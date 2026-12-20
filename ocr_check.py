"""Offline smoke test, executed only inside the private interpreter."""

import json
import os
import sys
import tempfile
from pathlib import Path


def offline(event, args):
    if event in ('socket.connect', 'socket.getaddrinfo', 'urllib.Request'):
        raise RuntimeError('离线自检禁止联网，请检查本地模型路径。')


def profile_cuda(directory):
    # An installed CUDA provider can silently fall back to CPU. Record the
    # actual kernels from the sessions CnOCR constructs in this short-lived process.
    import onnxruntime as ort

    sessions = []

    class ProfiledSession(ort.InferenceSession):
        def __init__(self, path_or_bytes, sess_options=None, *args, **kwargs):
            options = sess_options or ort.SessionOptions()
            options.enable_profiling = True
            options.profile_file_prefix = str(Path(directory) / f'ocr-{len(sessions)}')
            super().__init__(path_or_bytes, options, *args, **kwargs)
            sessions.append(self)

    ort.InferenceSession = ProfiledSession
    return sessions


def verify_cuda(sessions):
    if not sessions:
        raise RuntimeError('未捕获 GPU 推理会话。')
    for session in sessions:
        events = json.loads(Path(session.end_profiling()).read_text(encoding='utf-8'))
        if not any(e.get('cat') == 'Node' and e.get('args', {}).get('provider') == 'CUDAExecutionProvider'
                   for e in events):
            raise RuntimeError('未检测到实际 CUDA 推理，请检查 NVIDIA 驱动或改用 CPU。')


def main():
    if sys.version_info[:2] != (3, 11) or sys.maxsize <= 2**32:
        raise RuntimeError('需要 Python 3.11 x64。')
    sys.addaudithook(offline)
    import tkinter
    import cv2
    import task_manager
    import ocr_config

    tkinter.Tcl()  # also check the private Tcl installation
    device = os.environ['KIBO_DEVICE']
    sample = Path(__file__).parent / 'src' / '开始挑战.png'
    with tempfile.TemporaryDirectory() as folder:
        sessions = profile_cuda(folder) if device == 'gpu' else []
        engine = ocr_config.create_cnocr_engine()
        if engine.det_model is not None:
            engine.ocr(str(sample))
        result = engine.ocr_for_single_line(str(sample))
        if result.get('text', '').strip() != '开始挑战':
            raise RuntimeError(f'OCR 样例识别不符：{result!r}')
        if device == 'gpu':
            verify_cuda(sessions)
    print(f'KIBO_OCR_OK:{device}')


if __name__ == '__main__':
    main()
