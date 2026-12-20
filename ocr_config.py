"""Load shared CnOCR settings and construct a configured OCR engine."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

import yaml

import user_data


CONFIG_PATH = user_data.OCR_CONFIG_PATH
DEFAULT_PET_NAME_CONFIDENCE = 0.80

_CN_OCR_DEFAULTS: dict[str, Any] = {
    'rec_model_name': 'ch_PP-OCRv5',
    'det_model_name': 'naive_det',
    'rec_model_backend': 'onnx',
    'det_model_backend': 'onnx',
    'device': 'cpu',
}
_CN_OCR_ALLOWED = {
    'rec_model_name',
    'det_model_name',
    'cand_alphabet',
    'rec_model_fp',
    'rec_model_backend',
    'rec_vocab_fp',
    'rec_lang_type',
    'rec_more_configs',
    'rec_root',
    'det_model_fp',
    'det_model_backend',
    'det_more_configs',
    'det_root',
}
_PATH_OPTIONS = {'rec_model_fp', 'rec_vocab_fp', 'rec_root', 'det_model_fp', 'det_root'}
_DLL_DIRECTORY_HANDLES = []
_PET_RECOGNITION_MODELS = (
    # CnOCR's freely downloadable models. Exclude the documented member-only
    # 246/GRU-base and paid 666/GRU-large model families.
    'densenet_lite_136-gru',
    'scene-densenet_lite_136-gru',
    'doc-densenet_lite_136-gru',
    'number-densenet_lite_136-fc',
    # Free PP-OCR recognizers distributed as ONNX models.
    'ch_PP-OCRv5',
    'ch_PP-OCRv5_server',
    'ch_PP-OCRv4',
    'ch_PP-OCRv4_server',
    'ch_PP-OCRv3',
    'ch_ppocr_mobile_v2.0',
    'multi_PP-OCRv6_tiny',
    'multi_PP-OCRv6_small',
    'multi_PP-OCRv6_medium',
    'en_PP-OCRv3',
    'en_PP-OCRv4',
    'en_number_mobile_v2.0',
    'chinese_cht_PP-OCRv3',
    'japan_PP-OCRv3',
    'korean_PP-OCRv3',
    'latin_PP-OCRv3',
    'arabic_PP-OCRv3',
)
_FREE_DETECTION_MODELS = (
    'multi_PP-OCRv6_det_tiny',
    'multi_PP-OCRv6_det_small',
    'multi_PP-OCRv6_det_medium',
    'ch_PP-OCRv5_det',
    'ch_PP-OCRv5_det_server',
    'ch_PP-OCRv4_det',
    'ch_PP-OCRv4_det_server',
    'ch_PP-OCRv3_det',
    'en_PP-OCRv3_det',
)


def _read_config(path: Path) -> dict[str, Any]:
    try:
        with path.open('r', encoding='utf-8') as stream:
            config = yaml.safe_load(stream)
    except FileNotFoundError:
        if path == CONFIG_PATH.resolve():
            return {}
        raise
    except yaml.YAMLError as error:
        raise ValueError(f'无法解析 OCR 配置文件 {path}：{error}') from error

    if config is None:
        config = {}
    if not isinstance(config, dict):
        raise ValueError(f'OCR 配置文件顶层必须是 YAML 映射：{path}')

    options = config.get('cnocr', {})
    if not isinstance(options, dict):
        raise ValueError(f'配置项 cnocr 必须是 YAML 映射：{path}')

    unknown = sorted(set(options) - _CN_OCR_ALLOWED)
    if unknown:
        raise ValueError(f'配置文件中存在不支持的 CnOCR 参数：{", ".join(unknown)}')
    return config


def load_cnocr_config(config_path: str | Path = CONFIG_PATH) -> dict[str, Any]:
    """Read CnOCR kwargs from YAML, preserving existing defaults if omitted."""
    path = Path(config_path).expanduser().resolve()
    config = _read_config(path)
    result = dict(_CN_OCR_DEFAULTS)
    result.update(config.get('cnocr', {}))
    result['rec_model_backend'] = 'onnx'
    result['det_model_backend'] = 'onnx'
    result.pop('context', None)
    raw_device = str(config.get('device', _CN_OCR_DEFAULTS['device'])).strip().lower()
    result['device'] = raw_device if raw_device in ('cpu', 'gpu') else _CN_OCR_DEFAULTS['device']
    for key in _PATH_OPTIONS:
        value = result.get(key)
        if value is None or value == '':
            result.pop(key, None)
            continue
        model_path = Path(value).expanduser()
        if not model_path.is_absolute():
            base = path.parent
            origin = base / 'config-origin.json'
            if path == CONFIG_PATH.resolve() and origin.is_file() and not (base / model_path).exists():
                base = Path(user_data.read_json(origin))
            model_path = base / model_path
        result[key] = str(model_path.resolve())
    return result


def validate_pet_name_confidence(value) -> float:
    try:
        if isinstance(value, bool):
            raise ValueError
        threshold = float(value)
        if 0 <= threshold <= 1:
            return threshold
    except (TypeError, ValueError, OverflowError):
        pass
    raise ValueError('宠物名称置信度阈值必须是 0 到 1 之间的数值。')


def load_pet_name_confidence(config_path: str | Path = CONFIG_PATH) -> float:
    config = _read_config(Path(config_path).expanduser().resolve())
    return validate_pet_name_confidence(config.get('pet_name_confidence', DEFAULT_PET_NAME_CONFIDENCE))


def save_pet_name_confidence(value, config_path: str | Path = CONFIG_PATH) -> None:
    threshold = validate_pet_name_confidence(value)
    path = Path(config_path).expanduser().resolve()
    config = _read_config(path)
    if 'cnocr' not in config:
        template = user_data.RESOURCE_DIR / 'config.yaml'
        if template.is_file():
            seeded = yaml.safe_load(template.read_text(encoding='utf-8')) or {}
            if isinstance(seeded, dict):
                for key, item in seeded.items():
                    config.setdefault(key, item)
        config.setdefault('device', _CN_OCR_DEFAULTS['device'])
        config.setdefault('cnocr', {
            key: value for key, value in _CN_OCR_DEFAULTS.items() if key != 'device'
        })
    config['pet_name_confidence'] = threshold
    _write_config(path, config)


def cuda_provider_available() -> bool:
    """Return whether the active Python environment can load ONNX CUDA provider."""
    try:
        import onnxruntime
        return 'CUDAExecutionProvider' in onnxruntime.get_available_providers()
    except (ImportError, OSError, RuntimeError):
        return False


def save_cnocr_device(device: str = 'cpu', config_path: str | Path = CONFIG_PATH) -> str:
    """Persist the OCR inference device ('cpu' or 'gpu')."""
    normalized = str(device).strip().lower()
    if normalized not in ('cpu', 'gpu'):
        raise ValueError('OCR 推理设备仅支持 cpu 或 gpu。')
    if normalized == 'gpu' and not cuda_provider_available():
        raise RuntimeError(
            'GPU OCR 不可用：当前 Python 环境未能加载 CUDAExecutionProvider。'
            '无 NVIDIA 显卡请使用 cpu 模式，或安装匹配的 CUDA/cuDNN 运行库。'
        )
    path = Path(config_path).expanduser().resolve()
    config = _read_config(path)
    config['device'] = normalized
    _write_config(path, config)
    return normalized


def _prepare_rapidocr():
    # CnOCR 2.3.3 / CnSTD 1.2.8 still import the pre-3.10.1 name.
    try:
        import rapidocr.utils.model_resolver as resolver
    except ImportError:
        return
    if not hasattr(resolver, 'resolve_model_key') and hasattr(resolver, 'route_to_model_key'):
        resolver.resolve_model_key = resolver.route_to_model_key


def available_pet_recognition_models(backend: str) -> tuple[str, ...]:
    """Return freely available recognition models supported by ONNX only."""
    if backend != 'onnx':
        return ()
    _prepare_rapidocr()
    from cnocr import REC_AVAILABLE_MODELS

    registered = REC_AVAILABLE_MODELS.all_models()
    return tuple(name for name in _PET_RECOGNITION_MODELS if (name, backend) in registered)


def available_detection_models(backend: str) -> tuple[str, ...]:
    """Return CnOCR's built-in option and supported CnSTD detectors."""
    if backend != 'onnx':
        return ()
    _prepare_rapidocr()
    from cnocr import DET_AVAILABLE_MODELS

    registered = DET_AVAILABLE_MODELS.all_models()
    return ('naive_det',) + tuple(
        name for name in _FREE_DETECTION_MODELS if (name, backend) in registered
    )


def save_cnocr_recognition_model(model_name: str, config_path: str | Path = CONFIG_PATH) -> None:
    """Update the model name in the shared YAML file using atomic replacement."""
    path = Path(config_path).expanduser().resolve()
    config = _read_config(path)
    options = config.setdefault('cnocr', {})
    if options.get('rec_model_fp') or options.get('rec_vocab_fp'):
        raise ValueError('配置指定了自定义识别权重或词表，请在 YAML 中切换模型。')
    backend = options.get('rec_model_backend', _CN_OCR_DEFAULTS['rec_model_backend'])
    if model_name not in available_pet_recognition_models(backend):
        raise ValueError(f'当前 CnOCR 和 {backend} 后端不支持选择模型 {model_name}。')
    options['rec_model_name'] = model_name
    _write_config(path, config)


def save_cnocr_detection_model(model_name: str, config_path: str | Path = CONFIG_PATH) -> None:
    """Update the detector name in the shared YAML file using atomic replacement."""
    path = Path(config_path).expanduser().resolve()
    config = _read_config(path)
    options = config.setdefault('cnocr', {})
    if options.get('det_model_fp'):
        raise ValueError('配置指定了自定义检测权重，请在 YAML 中切换模型。')
    backend = options.get('det_model_backend', _CN_OCR_DEFAULTS['det_model_backend'])
    if model_name not in available_detection_models(backend):
        raise ValueError(f'当前 CnOCR 和 {backend} 后端不支持选择检测模型 {model_name}。')
    options['det_model_name'] = model_name
    _write_config(path, config)


def _write_config(path, config):
    content = yaml.safe_dump(config, allow_unicode=True, sort_keys=False)
    user_data.write_bytes(path, content.encode('utf-8'))


def create_cnocr_engine():
    """Create a CnOcr instance with the shared YAML configuration.

    Uses CUDA when device is set to 'gpu' and CUDAExecutionProvider is available;
    otherwise falls back cleanly to CPU inference (for AMD/Intel GPUs or CPU-only setups).
    """
    options = load_cnocr_config()
    options['rec_model_backend'] = 'onnx'
    options['det_model_backend'] = 'onnx'
    device = str(options.pop('device', 'cpu')).strip().lower()
    # The launcher selects a verified environment without overwriting migrated YAML.
    if model_dir := os.environ.get('KIBO_MODEL_DIR'):
        device = os.environ.get('KIBO_DEVICE', device)
        for kind in ('rec', 'det'):
            key = f'{kind}_model_name'
            if options[key] == _CN_OCR_DEFAULTS[key] and not options.get(f'{kind}_root'):
                options.setdefault(f'{kind}_model_fp', str(Path(model_dir) / f'{kind}.onnx'))

    try:
        if device == 'gpu' and sys.platform == 'win32' and hasattr(os, 'add_dll_directory'):
            site_packages = Path(sys.prefix) / 'Lib' / 'site-packages'
            dll_dirs = (
                site_packages / 'nvidia' / 'cublas' / 'bin',
                site_packages / 'nvidia' / 'cuda_nvrtc' / 'bin',
                site_packages / 'nvidia' / 'cuda_runtime' / 'bin',
                site_packages / 'nvidia' / 'cufft' / 'bin',
                site_packages / 'nvidia' / 'curand' / 'bin',
                site_packages / 'nvidia' / 'nvjitlink' / 'bin',
                site_packages / 'nvidia' / 'cu13' / 'bin',
                site_packages / 'nvidia' / 'cu13' / 'bin' / 'x86_64',
                site_packages / 'nvidia' / 'cudnn' / 'bin',
            )
            for dll_dir in dll_dirs:
                if dll_dir.is_dir():
                    _DLL_DIRECTORY_HANDLES.append(os.add_dll_directory(str(dll_dir)))

        _prepare_rapidocr()
        from cnocr import CnOcr, REC_AVAILABLE_MODELS
    except ImportError as error:
        raise RuntimeError(f'CnOCR 导入失败：{error}') from error

    use_cuda = device == 'gpu' and cuda_provider_available()
    if not use_cuda and os.environ.get('KIBO_DEVICE') == 'gpu':
        raise RuntimeError('当前运行环境无法使用 CUDA，请切换到 CPU。')
    if use_cuda:
        import onnxruntime

        if sys.platform == 'win32' and hasattr(onnxruntime, 'preload_dlls'):
            onnxruntime.preload_dlls(directory='')

    rec_options = options.setdefault('rec_more_configs', {})
    rec_space = REC_AVAILABLE_MODELS.get_space(options['rec_model_name'], 'onnx')
    native_recognizer = rec_space == REC_AVAILABLE_MODELS.CNOCR_SPACE
    if use_cuda:
        # Native CnOCR uses PyTorch for preprocessing and ONNX Runtime for inference.
        options['context'] = 'cpu' if native_recognizer else 'gpu'
        if native_recognizer:
            rec_options['ort_providers'] = ['CUDAExecutionProvider']
        else:
            rec_options.setdefault('engine_cfg', {})['use_cuda'] = True
        options.setdefault('det_more_configs', {}).setdefault('engine_cfg', {})['use_cuda'] = True
    else:
        options['context'] = 'cpu'
        if native_recognizer:
            rec_options['ort_providers'] = ['CPUExecutionProvider']
        else:
            rec_options.setdefault('engine_cfg', {})['use_cuda'] = False
        options.setdefault('det_more_configs', {}).setdefault('engine_cfg', {})['use_cuda'] = False
    return CnOcr(**options)
