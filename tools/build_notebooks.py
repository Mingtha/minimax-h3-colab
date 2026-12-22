# -*- coding: utf-8 -*-
"""生成 H3 Colab 笔记本。修改本文件后运行 python tools/build_notebooks.py。"""
from __future__ import annotations

import json
from pathlib import Path
from pprint import pformat

ROOT = Path(__file__).resolve().parents[1]

NOTEBOOK_VERSION = "v2026.12.22-12"
NOTEBOOK_RELEASE_NOTE = "跨运行时唯一文件名防覆盖、云同步严格先文件后索引落盘、A100-40GB 内存缓存适配、Google Drive 本地 SSD 加速 + 云同步状态、aria2c 下载、默认 G4 GPU"

API_PATH = ROOT / "workflows/H3_digital_human_api.json"
SKILL_API_PATH = ROOT / "skills/h3-colab-digital-human/assets/workflow_api.json"
UI_WORKFLOW = (ROOT / "workflows/H3_digital_human.json").read_text(encoding="utf-8")
API_WORKFLOW = json.loads(API_PATH.read_text(encoding="utf-8"))
SAMPLE_PROMPT = API_WORKFLOW["7"]["inputs"].get("prompt", "")
API_WORKFLOW["7"]["inputs"]["prompt"] = ""
FIX_SRC = (ROOT / "tools/userdata_slash_fix.py").read_text(encoding="utf-8")

MODEL_PRESETS = {
    "Sulphur-3 融合加速版 (TurboFusion，推荐)": {
        "repo": "OliviaRossi/Minimax-H3-Sulphur3-10Erosmax-SingularityV2-TriPrism-TurboFusion",
        "file": "Sulphur3_10ErosMax_SingularityV2_TriPRISM_TurboFusion_realism_int8_convrot.safetensors",
        "size_gb": 19.6,
        "accelerated": True,
        "steps": 6,
    },
    "Sulphur-3 官方轻量版 (W4A8)": {
        "repo": "SulphurAI/Sulphur-3", "file": "quantized/s3_w4a8.safetensors",
        "size_gb": 10.7, "accelerated": False, "steps": 20,
    },
    "Sulphur-3 官方标准版 (Raw INT8)": {
        "repo": "SulphurAI/Sulphur-3", "file": "quantized/s3_raw_int8.safetensors",
        "size_gb": 19.5, "accelerated": False, "steps": 20,
    },
    "原版 PRISM (INT8)": {
        "repo": "OliviaRossi/Minimax-h3_Singularity-x-10Eros-Max_PRISM",
        "file": "Minimax-h3_Singularity_x_10Eros-Max_PRISM_int8.safetensors",
        "size_gb": 19.0, "accelerated": True, "steps": 6,
    },
}


def md(source: str) -> dict:
    return {"cell_type": "markdown", "metadata": {}, "source": source}


def code(source: str) -> dict:
    return {
        "cell_type": "code", "metadata": {"cellView": "form"},
        "execution_count": None, "outputs": [], "source": source,
    }


def banner(name: str) -> str:
    return f"https://raw.githubusercontent.com/Mingtha/minimax-h3-colab/main/docs/banners/{name}.svg"


COMMON_UI = r'''# 片场监视器
from html import escape as _h3_html_escape
from IPython.display import HTML as _H3HTML, display as _h3_display, update_display as _h3_update

_H3_COLORS = {'ready': '#12A594', 'amber': '#F5A623', 'red': '#E5484D'}

def _h3_escape(value):
    return _h3_html_escape(str(value))

def _h3_grid(fields):
    cells = [
        f'<div style="padding:8px 10px;background:#20232A;border:1px solid #2E333D;min-width:0">'
        f'<div style="color:#98A1B3">{_h3_escape(label)}</div>'
        f'<div style="overflow-wrap:anywhere">{_h3_escape(value)}</div></div>'
        for label, value in fields
    ]
    return ('<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(155px,1fr));gap:4px">'
            + ''.join(cells) + '</div>')

def _h3_monitor_card(title, body='', state='ready', detail='', progress=None):
    color = _H3_COLORS[state]
    bar = ''
    if progress is not None:
        percent = max(0, min(100, progress))
        bar = (f'<div role="progressbar" aria-valuenow="{percent:.0f}" aria-valuemin="0" aria-valuemax="100" '
               'style="height:6px;background:#2E333D;border-radius:3px;margin:10px 0;overflow:hidden">'
               f'<div style="width:{percent:.1f}%;height:100%;background:{color}"></div></div>')
    return (f'<section style="font-family:system-ui,sans-serif;background:#181A1F;color:#F2F4F8;'
            f'border:1px solid #2E333D;border-top:2px solid {color};border-radius:10px;'
            'padding:14px 16px;margin:8px 0;line-height:1.5;font-variant-numeric:tabular-nums">'
            f'<div style="font-size:17px;font-weight:700">{_h3_escape(title)}</div>'
            f'<div style="color:#98A1B3;margin:4px 0">{detail}</div>{bar}'
            f'<div style="overflow-wrap:anywhere">{body}</div></section>')

def _h3_render(*args, display_id=None, update=False, **kwargs):
    card = _H3HTML(_h3_monitor_card(*args, **kwargs))
    if update:
        _h3_update(card, display_id=display_id)
    else:
        _h3_display(card, display_id=display_id)
'''

FALLBACK_UI = "if '_h3_render' not in globals():\n" + ''.join(
    '    ' + line if line.strip() else line for line in COMMON_UI.splitlines(keepends=True)
)

ONLINE_HELPER = r'''
def _h3_online(url):
    try:
        with urllib.request.urlopen(url, timeout=2):
            return True
    except OSError:
        return False
'''

SERVICE_HELPERS = r'''
import subprocess
import time
import urllib.request
from pathlib import Path

def _h3_tail(log, chars=3000):
    try:
        with Path(log).open('rb') as handle:
            handle.seek(max(0, handle.seek(0, 2) - chars))
            return handle.read().decode('utf-8', errors='replace')
    except OSError:
        return '日志文件不存在'
''' + ONLINE_HELPER + r'''
def wait_http(url, name, log, proc=None, tries=180):
    for attempt in range(tries):
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f'{name} 提前退出（{proc.returncode}）\n{_h3_tail(log)}')
        if _h3_online(url):
            return True
        if attempt + 1 < tries:
            time.sleep(2)
    raise RuntimeError(f'{name} 未在限定时间内启动\n{_h3_tail(log)}')

def _h3_popen(args, *, cwd=None, env=None, log_path):
    with open(log_path, 'w', encoding='utf-8') as handle:
        return subprocess.Popen(args, cwd=cwd, env=env, stdout=handle, stderr=subprocess.STDOUT)

def _h3_stop(proc):
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
'''

FALLBACK_SERVICE = "if 'wait_http' not in globals():\n" + ''.join(
    '    ' + line if line.strip() else line for line in SERVICE_HELPERS.splitlines(keepends=True)
)

COMFY_ACCELERATION = r'''
import re
import sys

def _h3_hw_profile():
    gpu_name, vram_gib, ram_gib = '', 0.0, 0.0
    try:
        output = subprocess.check_output(
            ['nvidia-smi', '--query-gpu=name,memory.total', '--format=csv,noheader,nounits'],
            text=True, stderr=subprocess.DEVNULL,
        )
        name, memory_mib = output.partition('\n')[0].rsplit(',', 1)
        gpu_name, vram_gib = name.strip(), int(memory_mib) / 1024
    except (OSError, subprocess.CalledProcessError, ValueError):
        pass
    try:
        with Path('/proc/meminfo').open(encoding='utf-8') as meminfo:
            for line in meminfo:
                if line.startswith('MemTotal:'):
                    ram_gib = int(line.split()[1]) / 2**20
                    break
    except (OSError, ValueError, IndexError):
        pass
    capability = globals().get('CAPABILITY')
    try:
        import torch
        if not gpu_name:
            gpu_name = torch.cuda.get_device_name(0)
        if capability is None:
            capability = torch.cuda.get_device_capability(0)
        # CUDA 可见设备可能受 MIG 或 CUDA_VISIBLE_DEVICES 限制。
        cuda_vram = torch.cuda.get_device_properties(0).total_memory / 2**30
        vram_gib = min(vram_gib, cuda_vram) if vram_gib > 0 else cuda_vram
    except Exception:
        pass
    return {'gpu_name': gpu_name, 'vram_gib': vram_gib, 'ram_gib': ram_gib,
            'cc_major': capability[0] if capability else 0}

def _h3_comfy_flags(comfy_dir, hw):
    base_flags = ['--listen', '127.0.0.1', '--port', '8188']
    accel_flags, labels = [], []
    if hw['vram_gib'] >= 64:
        base_flags.append('--highvram')
        labels.append('--highvram')
    # --cache-ram <active> <inactive> 是剩余可用内存下限（headroom），数值越小保留缓存越多。
    # A100（≥100 GiB RAM）留 6/10 GiB 充分缓存；L4（~53 GiB RAM）留 10/16 GiB 防 OOM。
    cache = ['6', '10'] if hw['ram_gib'] >= 100 else ['10', '16']
    base_flags.extend(['--cache-ram', *cache])
    labels.append(f"--cache-ram {' '.join(cache)}")
    if hw['cc_major'] >= 8:
        try:
            cli_args = (comfy_dir / 'comfy/cli_args.py').read_text(errors='ignore')
        except OSError:
            cli_args = ''
        if re.search(r'--fast(?![\w-])', cli_args):
            accel_flags.append('--fast')
            labels.append('--fast')
        if '--use-sage-attention' in cli_args:
            try:
                import sageattention
                if hasattr(sageattention, 'sageattn'):
                    accel_flags.append('--use-sage-attention')
                    labels.append('SageAttention')
            except Exception:
                pass
    return base_flags, accel_flags, labels

def _h3_start_comfy(comfy_dir, extra_args, hw):
    base_flags, accel_flags, labels = _h3_comfy_flags(comfy_dir, hw)
    log = '/content/comfyui.log'

    def start(flags):
        proc = _h3_popen(
            [sys.executable, 'main.py', *base_flags, *flags, *extra_args],
            cwd=comfy_dir, log_path=log,
        )
        try:
            wait_http('http://127.0.0.1:8188/system_stats', 'ComfyUI', log, proc=proc)
        except BaseException:
            _h3_stop(proc)
            raise
        return proc

    try:
        return start(accel_flags), labels
    except Exception as exc:
        if not accel_flags:
            raise
        print(f'ComfyUI 加速启动失败，使用基础参数重试：{exc}')
    return start([]), labels[:-len(accel_flags)]
'''

MODEL_FORM = """MODEL_PRESET = %s  #@param %s
MODEL_PRESETS = %s
MODEL_INFO = MODEL_PRESETS[MODEL_PRESET]
model_repo, model_file = MODEL_INFO['repo'], MODEL_INFO['file']
DEFAULT_STEPS = MODEL_INFO['steps']
""" % (
    json.dumps(next(iter(MODEL_PRESETS)), ensure_ascii=False),
    json.dumps(list(MODEL_PRESETS), ensure_ascii=False),
    pformat(MODEL_PRESETS, sort_dicts=False),
)

MODEL_TABLE = """<details><summary>展开查看支持模型与体积对照</summary>

| 模型 | 估算体积 | 加速 | 推荐步数 |
|---|---:|:---:|---:|
| Sulphur-3 融合加速版 | 19.6 GiB | 是 | 6 |
| Sulphur-3 官方轻量版 W4A8 | 10.7 GiB | 否 | 20 |
| Sulphur-3 官方标准版 Raw INT8 | 19.5 GiB | 否 | 20 |
| 原版 PRISM INT8 | 19.0 GiB | 是 | 6 |

</details>"""


def intro(title: str, banner_name: str, rows: str, extra: str = "") -> dict:
    version_bar = f"> **当前版本**：`{NOTEBOOK_VERSION}` · {NOTEBOOK_RELEASE_NOTE}"
    return md(f"{version_bar}\n\n![{title}]({banner(banner_name)})\n\n{rows}\n\n{extra}\n\n{MODEL_TABLE}")


ENV_TEMPLATE = r'''import importlib.util, json, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
''' + COMMON_UI + SERVICE_HELPERS + r'''

def _h3_ensure_drive():
    drive_root = Path('/content/drive/MyDrive')
    if drive_root.is_dir():
        return drive_root
    from google.colab import drive
    drive.mount('/content/drive')
    return drive_root

def _h3_resolve_data_dir():
    data_dir = Path('/content/h3toybox_data')
    if not globals().get('SAVE_TO_DRIVE'):
        return data_dir, False
    try:
        return _h3_ensure_drive() / 'H3Toybox', True
    except Exception as exc:
        _h3_render('云端硬盘未挂载', _h3_grid([('本次保存目录', data_dir), ('挂载错误', exc)]), 'amber')
        return data_dir, False

def _h3_read_secrets(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError, ValueError):
        return None

def _h3_write_secrets(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix='.secrets-', suffix='.tmp', mode='w', encoding='utf-8', delete=False,
        ) as handle:
            tmp = Path(handle.name)
            handle.write(json.dumps(data, ensure_ascii=False, indent=1))
        os.replace(tmp, path)
        return True
    except OSError:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
        return False

def _h3_token_state(manual_token='', token_store=None, allow_drive_read=True):
    token = (manual_token or '').strip()
    if token.upper() == '__CLEAR__':
        os.environ.pop('HF_TOKEN', None)
        globals().pop('_h3_token_managed', None)
        if token_store is not None and token_store.is_file():
            stored = _h3_read_secrets(token_store)
            if isinstance(stored, dict) and 'hf_token' in stored:
                stored.pop('hf_token', None)
                _h3_write_secrets(token_store, stored)
        return '已清除'
    if token:
        os.environ['HF_TOKEN'] = token
        globals()['_h3_token_managed'] = True
        if token_store is not None:
            stored = _h3_read_secrets(token_store)
            if isinstance(stored, dict):
                if stored.get('hf_token') == token or _h3_write_secrets(token_store, {**stored, 'hf_token': token}):
                    return '已读取（表单，已存云端硬盘）'
        return '已读取（表单）'
    secret_state = '未配置'
    try:
        from google.colab import userdata
        token = (userdata.get('HF_TOKEN') or '').strip()
    except Exception as exc:
        if type(exc).__name__ == 'NotebookAccessError':
            secret_state = '已配置但未开启笔记本访问权限'
    if token:
        os.environ['HF_TOKEN'] = token
        globals()['_h3_token_managed'] = True
        return '已读取（密钥）'
    if allow_drive_read:
        drive_store = token_store
        if drive_store is None:
            default_store = Path('/content/drive/MyDrive/H3Toybox/secrets.json')
            if default_store.is_file():
                drive_store = default_store
        if drive_store is not None:
            stored = _h3_read_secrets(drive_store)
            raw = stored.get('hf_token') if isinstance(stored, dict) else None
            saved_token = raw.strip() if isinstance(raw, str) else ''
            if saved_token:
                os.environ['HF_TOKEN'] = saved_token
                globals()['_h3_token_managed'] = True
                return '已读取（云端硬盘）'
    if globals().pop('_h3_token_managed', False):
        os.environ.pop('HF_TOKEN', None)
    if os.environ.get('HF_TOKEN', '').strip():
        return '已读取（环境变量）'
    return secret_state

def _h3_require_gpu():
    import torch
    steps = ('<ol style="margin:6px 0"><li>打开「运行时 → 断开连接并删除运行时」</li>'
             '<li>打开「运行时 → 更改运行时类型」，选择 G4 / A100 / L4 GPU 并保存</li>'
             '<li>等待 1–3 分钟重新连接，再执行 ①</li></ol>')
    reason = '没有可用 GPU'
    if torch.cuda.is_available():
        cap = torch.cuda.get_device_capability(0)
        driver = ''
        if shutil.which('nvidia-smi'):
            result = subprocess.run(['nvidia-smi', '--query-gpu=driver_version', '--format=csv,noheader'],
                                    capture_output=True, text=True)
            driver = result.stdout.strip().splitlines()[0] if result.stdout.strip() else ''
        major = driver.partition('.')[0]
        if cap >= (8, 0) and major.isdigit() and int(major) >= 580:
            return torch, cap, driver
        reason = f'需要算力 8.0 及以上、驱动 580 及以上。当前算力 {cap}，驱动 {driver or "未知"}'
    _h3_render('运行时不符合要求', _h3_escape(reason) + steps, 'red')
    raise RuntimeError(reason)

def _h3_ensure_uv():
    uv = shutil.which('uv')
    if not uv:
        try:
            subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'uv'], check=True)
        except subprocess.CalledProcessError:
            print('uv 安装失败，使用 pip 安装依赖')
        uv = shutil.which('uv')
    return uv

def _h3_install(requirements, uv=None):
    args = ['install', '-q']
    for req in requirements:
        args.extend(['-r', str(req)])
    args.extend(['huggingface_hub', 'hf_xet'])
    cmd = [uv, 'pip', *args, '--python', sys.executable] if uv else [sys.executable, '-m', 'pip', *args]
    subprocess.run(cmd, check=True)

def _h3_merge_tree(src, dst):
    dst.mkdir(parents=True, exist_ok=True)
    for child in src.iterdir():
        target = dst / child.name
        if not target.exists() and not target.is_symlink():
            child.rename(target)
        elif child.is_dir() and not child.is_symlink() and target.is_dir():
            _h3_merge_tree(child, target)

def _h3_clone_many(repos, comfy, update=False):
    # 所有仓库先克隆到旁路目录，再按路径深度落位或合并，兼容先下载模型后补装环境的场景。
    with tempfile.TemporaryDirectory(prefix='h3-repos-', dir=comfy.parent) as staging:
        def clone(indexed):
            index, (url, dest) = indexed
            if (dest / '.git').is_dir():
                if update:
                    subprocess.run(['git', '-C', str(dest), 'pull', '--ff-only'], check=True)
                return None
            checkout = Path(staging) / f'repo-{index}'
            subprocess.run(['git', 'clone', '--depth', '1', url, str(checkout)], check=True)
            return checkout, dest

        with ThreadPoolExecutor(max_workers=6) as pool:
            staged = list(pool.map(clone, enumerate(repos)))
        for checkout, dest in sorted(filter(None, staged), key=lambda pair: len(pair[1].parts)):
            if dest.exists():
                _h3_merge_tree(checkout, dest)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                checkout.rename(dest)

t0 = time.monotonic()
torch, CAPABILITY, DRIVER = _h3_require_gpu()
DATA, _h3_drive_ok = _h3_resolve_data_dir()
_h3_token_store = (DATA / 'secrets.json') if (_h3_drive_ok and globals().get('SAVE_API_KEYS')) else None
TOKEN_STATE = _h3_token_state(
    globals().get('HF_TOKEN', ''),
    token_store=_h3_token_store,
    allow_drive_read=globals().get('SAVE_API_KEYS', True),
)
os.environ.setdefault('HF_XET_HIGH_PERFORMANCE', '1')
os.environ.setdefault('HF_XET_CACHE', '/content/hf/xet')
COMFY = Path('/content/ComfyUI')
GPU_NAME = torch.cuda.get_device_name(0)
COMFY_REPO = ('https://github.com/Comfy-Org/ComfyUI.git', COMFY)
'''

ENV_INSTALL = r'''
_h3_clone_many(REPOS, COMFY, update=UPDATE_REPOS)
required_files = requirements()
env_key = (sys.executable, tuple((path, path.read_bytes()) for path in required_files))
cuda_query = [sys.executable, '-c', 'import torch; print(torch.version.cuda or "")']
cuda_version = subprocess.check_output(cuda_query, text=True).strip()
if not REUSE_ENV or globals().get('_h3_installed_env') != env_key or not cuda_version.startswith('13'):
    uv_bin = _h3_ensure_uv()
    if not cuda_version.startswith('13'):
        torch_args = ['install', '-q', '--upgrade', 'torch', 'torchvision', 'torchaudio',
                      '--index-url', 'https://download.pytorch.org/whl/cu130']
        torch_cmd = [uv_bin, 'pip', *torch_args, '--python', sys.executable] if uv_bin else [sys.executable, '-m', 'pip', *torch_args]
        subprocess.run(torch_cmd, check=True)
    _h3_install(required_files, uv=uv_bin)
    cuda_version = subprocess.check_output(cuda_query, text=True).strip()
if not cuda_version.startswith('13'):
    _h3_render('PyTorch 安装校验失败', _h3_grid([('PyTorch CUDA', cuda_version or '无')]), 'red')
    raise RuntimeError('ComfyUI 需要 CUDA 13 版 PyTorch')
if REUSE_ENV:
    _h3_installed_env = env_key
if CAPABILITY[0] >= 8:
    try:
        if importlib.util.find_spec('sageattention') is None:
            sage_args = ['install', '-q', '--no-deps', 'sageattention==1.0.6']
            uv_bin = shutil.which('uv')
            sage_cmd = ([uv_bin, 'pip', *sage_args, '--python', sys.executable]
                        if uv_bin else [sys.executable, '-m', 'pip', *sage_args])
            subprocess.run(sage_cmd, check=True, capture_output=True)
    except Exception as exc:
        print(f'SageAttention 安装失败，继续部署（{type(exc).__name__}）')
_h3_render('环境就绪', _h3_grid([
    ('显卡与算力', f'{GPU_NAME} / {CAPABILITY[0]}.{CAPABILITY[1]}'),
    ('显存与驱动', f'{torch.cuda.get_device_properties(0).total_memory / 2**30:.1f} GiB / {DRIVER}'),
    ('可用磁盘', f'{shutil.disk_usage("/content").free / 2**30:.1f} GiB'),
    ('HF 令牌状态', TOKEN_STATE),
    ('安装耗时', f'{time.monotonic() - t0:.1f} 秒'),
]))
'''


def env_cell(kind: str) -> str:
    if kind == 'toybox':
        return ENV_TEMPLATE + r'''
REPOS = [COMFY_REPO,
    ('https://github.com/T8mars/comfyui-minimax-h3-audio-T8', COMFY / 'custom_nodes/minimax-h3-audio-t8'),
    ('https://github.com/facok/comfyui-SelfLift', COMFY / 'custom_nodes/comfyui-SelfLift'),
    ('https://github.com/NikoDemon80/ComfyUI-H3-Motion-Context', COMFY / 'custom_nodes/ComfyUI-H3-Motion-Context'),
    ('https://github.com/T8mars/comfyui-minimax-h3-prompt-enhancer-T8', Path('/content/t8-enhancer')),
    ('https://github.com/Mingtha/minimax-h3-colab.git', Path('/content/minimax-h3-colab')),
]
APP = Path('/content/minimax-h3-colab/toybox')
UPDATE_REPOS = True
REUSE_ENV = True

def requirements():
    paths = [dest / 'requirements.txt' for _, dest in REPOS[1:4]]
    return [COMFY / 'requirements.txt', *(p for p in paths if p.is_file())]
''' + ENV_INSTALL
    return ('#@title ① 检查环境与安装依赖\n'
            '#@markdown 可选：直接填入 Hugging Face 只读令牌（`hf_...`）；留空时自动读取左侧 Colab 密钥中的 `HF_TOKEN`（公开分享副本前请清空）。\n'
            'HF_TOKEN = ""  #@param {type:"string"}\n'
            + ENV_TEMPLATE + r'''
LH = COMFY / 'custom_nodes/ComfyUI-ListHelper'
REPOS = [COMFY_REPO, ('https://github.com/dseditor/ComfyUI-ListHelper.git', LH)]
UPDATE_REPOS = False
REUSE_ENV = False

def requirements():
    paths = [COMFY / 'requirements.txt', LH / 'requirements.txt']
    manager = COMFY / 'manager_requirements.txt'
    if manager.is_file():
        paths.append(manager)
    return paths
''' + ENV_INSTALL + r'''
FIX = COMFY / 'custom_nodes/colab_userdata_slash_fix'
FIX.mkdir(parents=True, exist_ok=True)
(FIX / '__init__.py').write_text(''' + repr(FIX_SRC) + ", encoding='utf-8')\n")

DOWNLOAD_HELPERS = r'''
from collections import deque
from concurrent.futures import ThreadPoolExecutor, wait
import importlib.util, inspect, logging, os, re, shutil, subprocess, sys, tempfile, threading, time, urllib.error, urllib.parse, urllib.request, warnings
from pathlib import Path
from uuid import uuid4

_H3_ARIA2_PROGRESS = re.compile(r'\[#[0-9a-f]+\s+(\d+)B?/(\d+)B\(')

def _h3_ensure_aria2():
    aria2 = shutil.which('aria2c')
    if aria2:
        return aria2
    apt = shutil.which('apt-get')
    if not apt:
        return None
    try:
        subprocess.run([apt, 'update', '-qq'], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run([apt, 'install', '-qq', '-y', 'aria2'], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError):
        return None
    return shutil.which('aria2c')

def _h3_resolve_hf_url(repo, name, token=''):
    quoted = '/'.join(urllib.parse.quote(part, safe='') for part in name.split('/'))
    url = f'https://huggingface.co/{repo}/resolve/main/{quoted}'
    base_host = urllib.parse.urlparse(url).netloc

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, hdrs, newurl):
            return None

    opener = urllib.request.build_opener(_NoRedirect)
    size = 0
    for _ in range(4):
        headers = {'User-Agent': 'h3-toybox/1.0'}
        if token and urllib.parse.urlparse(url).netloc == base_host:
            headers['Authorization'] = f'Bearer {token}'
        req = urllib.request.Request(url, headers=headers, method='HEAD')
        try:
            with opener.open(req, timeout=20) as resp:
                raw_size = resp.headers.get('Content-Length') or '0'
                if raw_size.isdigit() and int(raw_size) > 0:
                    size = int(raw_size)
                return url, headers, size
        except urllib.error.HTTPError as exc:
            if exc.code in (301, 302, 303, 307, 308) and exc.headers.get('Location'):
                raw_size = exc.headers.get('X-Linked-Size') or '0'
                if raw_size.isdigit() and int(raw_size) > 0:
                    size = int(raw_size)
                loc = urllib.parse.urljoin(url, exc.headers['Location'])
                if urllib.parse.urlparse(loc).netloc != base_host:
                    return loc, {'User-Agent': 'h3-toybox/1.0'}, size
                url = loc
                continue
            raise
    return url, {'User-Agent': 'h3-toybox/1.0'}, size

def _h3_aria2_download(aria2_bin, repo, name, target, *, connections=16, on_progress=None):
    token = os.environ.get('HF_TOKEN', '').strip()
    dl_url, dl_headers, expected_size = _h3_resolve_hf_url(repo, name, token=token)
    if expected_size > 0 and on_progress is not None:
        on_progress(0, expected_size)
    part = target.parent / f'.h3-dl-{target.name}'
    ctrl = target.parent / f'{part.name}.aria2'
    cmd = [
        aria2_bin,
        '--allow-overwrite=true', '--auto-file-renaming=false',
        '--file-allocation=none', '--continue=true',
        f'--max-connection-per-server={connections}', f'--split={connections}',
        '--min-split-size=8M', '--max-tries=3', '--retry-wait=2',
        '--connect-timeout=15', '--timeout=30',
        '--summary-interval=1', '--show-console-readout=false',
        '--human-readable=false', '--enable-color=false',
        '--download-result=hide', '--console-log-level=notice',
        '-d', str(target.parent), '-o', part.name,
    ]
    for key, value in dl_headers.items():
        cmd.extend(['--header', f'{key}: {value}'])
    cmd.append(dl_url)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            match = _H3_ARIA2_PROGRESS.search(line)
            if match and on_progress is not None:
                on_progress(int(match.group(1)), int(match.group(2)))
        code = proc.wait()
    except BaseException:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        raise
    if code != 0 or not part.is_file():
        raise RuntimeError(f'aria2c exited with code {code}')
    actual_size = part.stat().st_size
    if expected_size > 0 and actual_size != expected_size:
        part.unlink(missing_ok=True)
        ctrl.unlink(missing_ok=True)
        raise RuntimeError(f'size mismatch ({actual_size} != {expected_size})')
    part.replace(target)
    ctrl.unlink(missing_ok=True)
    return actual_size

def _h3_disk_check(downloads, selected, clean=False):
    if clean:
        for old in selected.parent.glob('*.safetensors'):
            if old != selected and (old.is_file() or old.is_symlink()):
                old.unlink()
    missing = [item for item in downloads if not item[2].is_file()]
    estimate = sum(item[3] for item in missing)
    free = shutil.disk_usage('/content').free / 2**30
    if missing and free < estimate + 6:
        _h3_render('磁盘空间不足', _h3_grid([
            ('缺失文件', f'{len(missing)} 个，约 {estimate:.1f} GiB'),
            ('所需空间（含 6 GiB 余量）', f'{estimate + 6:.1f} GiB'), ('当前可用', f'{free:.1f} GiB'),
        ]), 'red', detail='可以勾选清理其他主模型、关闭可选模型下载，或更换运行时后重试。')
        raise RuntimeError(f'磁盘空间不足，至少需要 {estimate + 6:.1f} GiB，当前 {free:.1f} GiB')
    return missing

def _h3_copy(source, target, on_progress=None):
    total = source.stat().st_size
    copied = 0
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.h3-copy-', delete=False) as handle:
        staging = Path(handle.name)
    try:
        with source.open('rb') as src, staging.open('wb') as dst:
            while True:
                chunk = src.read(8 * 1024 * 1024)
                if not chunk:
                    break
                dst.write(chunk)
                copied += len(chunk)
                if on_progress is not None:
                    on_progress(copied, total)
        staging.replace(target)
    finally:
        staging.unlink(missing_ok=True)

def _h3_fmt_bytes(num):
    if num >= 2**30:
        return f'{num / 2**30:.2f} GiB'
    if num >= 2**20:
        return f'{num / 2**20:.1f} MiB'
    if num >= 2**10:
        return f'{num / 2**10:.0f} KiB'
    return f'{int(num)} B'

def _h3_download(downloads, missing, cache):
    os.environ.setdefault('HF_XET_HIGH_PERFORMANCE', '1')
    os.environ.setdefault('HF_XET_CACHE', '/content/hf/xet')
    os.environ['HF_HUB_DISABLE_PROGRESS_BARS'] = '1'
    aria2_bin = _h3_ensure_aria2() if any(item[3] >= 0.1 for item in missing) else None
    if missing and importlib.util.find_spec('hf_xet') is None:
        subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'hf_xet'], check=False)
        importlib.invalidate_caches()
    from huggingface_hub import hf_hub_download
    try:
        from huggingface_hub.utils import disable_progress_bars
        disable_progress_bars()
    except ImportError:
        pass
    try:
        from huggingface_hub.utils import is_xet_available
    except ImportError:
        pass
    else:
        if hasattr(is_xet_available, 'cache_clear'):
            is_xet_available.cache_clear()
    supports_tqdm = 'tqdm_class' in inspect.signature(hf_hub_download).parameters

    class _UnauthFilter(logging.Filter):
        def filter(self, record):
            return 'unauthenticated requests' not in record.getMessage().lower()

    hf_logger = logging.getLogger('huggingface_hub')
    unauth_filter = _UnauthFilter()
    http_logger = logging.getLogger('huggingface_hub.utils._http')

    started = time.monotonic()
    display_id = uuid4().hex
    lock = threading.Lock()
    large_sem = threading.Semaphore(1)
    widget = None
    try:
        import ipywidgets as _h3_w
        widget = _h3_w.HTML(layout=_h3_w.Layout(width='100%'))
    except Exception:
        widget = None
    missing_targets = {item[2] for item in missing}
    backfills = [item for item in downloads
                 if cache is not None and item[2] not in missing_targets and not (cache / item[2].name).is_file()]
    pending_targets = missing_targets | {item[2] for item in backfills}
    complete = ('已存在', '已下载', 'Drive 缓存', '已写回 Drive')
    active_states = ('从 HF 下载', '从 Drive 复制', '写回 Drive')

    rows = {}
    for _, _, target, estimate in downloads:
        est_bytes = int(estimate * 2**30)
        exists = target not in pending_targets
        actual = target.stat().st_size if target not in missing_targets and target.is_file() else 0
        total = actual or est_bytes
        rows[target] = {
            'status': '已存在' if exists else '等待',
            'done': total if exists else 0,
            'total': total,
            'exact_total': bool(actual),
            'bars': {},
        }
    samples = deque([(started, sum(info['done'] for info in rows.values()))])

    def set_progress(target, done, total=0):
        with lock:
            rec = rows[target]
            if total:
                rec['total'] = max(rec['total'], total) if rec['exact_total'] else total
                rec['exact_total'] = True
            if rec['total']:
                done = min(done, rec['total'])
            rec['done'] = max(0, done)

    def make_bar_class(target):
        class _SilentBar:
            def __init__(self, total=None, initial=0, desc='', **kwargs):
                self._id = id(self)
                self._is_transfer_only = 'downloading bytes' in str(desc).lower()
                self._last_sync = 0.0
                self.disable = False
                self.total = int(total) if total else 0
                self.n = int(initial) if initial else 0
                self._transfer_n = 0
                self.format_dict = {'rate': None}
                self._sync(force=True)

            def _sync(self, force=False):
                now = time.monotonic()
                if not force and now - self._last_sync < 0.15:
                    return
                self._last_sync = now
                current = max(self.n, self._transfer_n)
                with lock:
                    rec = rows[target]
                    if self.total and not self._is_transfer_only:
                        rec['total'] = max(rec['total'], self.total) if rec['exact_total'] else self.total
                        rec['exact_total'] = True
                    rec['bars'][self._id] = current
                    done = max(rec['bars'].values(), default=current)
                    if rec['total']:
                        done = min(done, rec['total'])
                    rec['done'] = done

            def update(self, n=1):
                if n:
                    self.n = max(0, self.n + int(n))
                    self._sync()

            def update_transfer(self, n=1):
                if n:
                    self._transfer_n = max(0, self._transfer_n + int(n))
                    self._sync()

            def set_postfix_str(self, s='', refresh=True):
                pass

            def set_transfer_postfix_str(self, s='', refresh=True):
                pass

            def set_description(self, *args, **kwargs):
                pass

            def set_description_str(self, *args, **kwargs):
                pass

            def reset(self, total=None):
                self.n = 0
                self._transfer_n = 0
                if total is not None:
                    self.total = int(total)
                self._sync(force=True)

            def clear(self, *args, **kwargs):
                pass

            def refresh(self):
                self._sync(force=True)

            def close(self):
                self._sync(force=True)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.close()
        return _SilentBar

    def render(state='amber', update=True):
        now = time.monotonic()
        with lock:
            snapshot = {target: dict(info) for target, info in rows.items()}
        done_count = sum(info['status'] in complete for info in snapshot.values())
        total_bytes = sum(max(info['total'], info['done']) for info in snapshot.values())
        done_bytes = sum(info['done'] for info in snapshot.values())
        overall_pct = 100 * done_bytes / total_bytes if total_bytes else (100 if state == 'ready' else 0)
        active = [(target, info) for target, info in snapshot.items()
                  if info['status'].startswith(active_states)]
        summary = (f'已完成 {done_count} / {len(rows)} · '
                   f'{_h3_fmt_bytes(done_bytes)} / {_h3_fmt_bytes(total_bytes)}')
        if state == 'amber':
            title = '下载模型（aria2c 加速）' if aria2_bin else '下载模型'
            if not samples or now - samples[-1][0] >= 0.25:
                samples.append((now, done_bytes))
            while len(samples) > 2 and now - samples[1][0] >= 5.0:
                samples.popleft()
            old_t, old_bytes = samples[0]
            dt = now - old_t
            rate = max(0, done_bytes - old_bytes) / dt if dt >= 0.2 else 0
            summary += f' · {_h3_fmt_bytes(rate)}/s'
            names = '、'.join(_h3_escape(target.name) for target, _ in active)
            body = f'正在处理：{names}' if active else ''
        elif state == 'red':
            title = '模型下载失败'
            body = '<ul>' + ''.join(f'<li>{_h3_escape(error)}</li>' for error in errors) + '</ul>'
            body += '重跑本格可补下失败文件。'
        else:
            title = '模型就绪'
            skipped = sum(info['status'] == '已存在' for info in snapshot.values())
            body = f'全部模型已就绪，已跳过 {skipped} 个已有文件。'
            if not (Path('/content/ComfyUI') / 'main.py').is_file():
                body += ' 尚未检测到 ComfyUI，请先运行 ① 安装环境，已下载的模型会保留。'
        summary += f' · 已用 {now - started:.1f} 秒'
        if widget is not None:
            widget.value = _h3_monitor_card(title, body, state, detail=summary, progress=overall_pct)
            if not update:
                _h3_display(widget)
        else:
            _h3_render(title, body, state, detail=summary, progress=overall_pct,
                       display_id=display_id, update=update)

    def download_with_hf(repo, name, target, stage):
        kwargs = {'repo_id': repo, 'filename': name, 'local_dir': '/content/hf'}
        if supports_tqdm:
            kwargs['tqdm_class'] = make_bar_class(target)
        for attempt in range(1, 4):
            if attempt > 1:
                with lock:
                    rows[target].update(status=f'{stage}（重试 {attempt - 1}/2）', done=0, bars={})
                time.sleep(2 * attempt)
            try:
                got = Path(hf_hub_download(**kwargs))
                break
            except Exception as exc:
                status_code = getattr(getattr(exc, 'response', None), 'status_code', None)
                if status_code in (401, 403, 404) or attempt == 3:
                    raise
        shutil.move(str(got), str(target))

    def acquire(item):
        repo, name, target, estimate = item
        cached = cache / target.name if cache is not None else None
        backfill = target not in missing_targets
        using_cache = cached is not None and cached.is_file()
        is_large = estimate >= 1.0 and not backfill
        if backfill:
            stage, result = '写回 Drive', '已写回 Drive'
        elif using_cache:
            stage, result = '从 Drive 复制', 'Drive 缓存'
        else:
            stage, result = '从 HF 下载', '已下载'

        def on_progress(done, total):
            set_progress(target, done, total)

        acquired_sem = False
        try:
            if is_large:
                large_sem.acquire()
                acquired_sem = True
            with lock:
                rows[target].update(status=stage, done=0, bars={})
            target.parent.mkdir(parents=True, exist_ok=True)
            if backfill:
                _h3_copy(target, cached, on_progress=on_progress)
            elif using_cache:
                _h3_copy(cached, target, on_progress=on_progress)
            else:
                downloaded = False
                if aria2_bin and estimate >= 0.1:
                    try:
                        _h3_aria2_download(
                            aria2_bin, repo, name, target,
                            connections=16 if estimate >= 1.0 else 8,
                            on_progress=on_progress,
                        )
                        downloaded = True
                    except urllib.error.HTTPError as exc:
                        if exc.code == 401:
                            raise RuntimeError('HF_TOKEN 无效或已过期，请在表单填入新的只读令牌（或填 __CLEAR__ 清除已记忆的旧令牌）') from exc
                        if exc.code in (403, 404):
                            raise
                    except Exception:
                        with lock:
                            rows[target].update(done=0, bars={})
                if not downloaded:
                    download_with_hf(repo, name, target, stage)
                    (target.parent / f'.h3-dl-{target.name}').unlink(missing_ok=True)
                    (target.parent / f'.h3-dl-{target.name}.aria2').unlink(missing_ok=True)
                if cached is not None and not cached.is_file():
                    actual = target.stat().st_size
                    with lock:
                        rows[target].update(status='写回 Drive', done=actual, total=actual)
                    _h3_copy(target, cached)
            actual = target.stat().st_size
        except Exception as exc:
            with lock:
                rows[target]['status'] = '失败'
            raise RuntimeError(f'{target.name} 下载失败：{exc}') from exc
        finally:
            if acquired_sem:
                large_sem.release()
        with lock:
            rows[target].update(status=result, done=actual, total=actual)

    errors = []
    render(update=False)
    hf_logger.addFilter(unauth_filter)
    http_logger.addFilter(unauth_filter)
    work = [*missing, *backfills]
    large_work = [item for item in work if item[3] >= 1.0 and item[2] in missing_targets]
    small_work = [item for item in work if item not in large_work]
    ordered_work = [large_work[0], *small_work, *large_work[1:]] if large_work else small_work
    try:
        with warnings.catch_warnings():
            warnings.filterwarnings('ignore', message='.*unauthenticated requests.*')
            with ThreadPoolExecutor(max_workers=3) as pool:
                pending = {pool.submit(acquire, item) for item in ordered_work}
                while pending:
                    finished, pending = wait(pending, timeout=0.35, return_when='FIRST_COMPLETED')
                    for future in finished:
                        try:
                            future.result()
                        except Exception as exc:
                            errors.append(exc)
                    render()
        if errors:
            render('red')
            raise RuntimeError('；'.join(str(err) for err in errors))
    finally:
        hf_logger.removeFilter(unauth_filter)
        http_logger.removeFilter(unauth_filter)
        if missing:
            shutil.rmtree('/content/hf', ignore_errors=True)
    render('ready')
'''

DOWNLOAD_FORM = r'''#@markdown ### 主模型
''' + MODEL_FORM + r'''
#@markdown ### 存储
'''

DOWNLOAD_STORAGE = r'''
#@markdown 启用 Drive 缓存后优先复制已有文件，并将新下载写回「我的云端硬盘/H3_models」。
USE_DRIVE_CACHE = False  #@param {type:"boolean"}
#@markdown 勾选后删除 `diffusion_models` 目录里的其他 `.safetensors` 主模型。
CLEAN_OTHER_MODELS = False  #@param {type:"boolean"}
'''

BASE_ASSETS = r'''
COMFY = Path('/content/ComfyUI')
model_dir = COMFY / 'models'
common_repo = 'Comfy-Org/MiniMax-H3'
selected = model_dir / 'diffusion_models' / Path(model_file).name
assets = [(model_repo, model_file, selected, MODEL_INFO['size_gb'])]
assets += [(common_repo, name, model_dir / name, size) for name, size in [
    ('text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors', 14.62),
    ('vae/minimax_h3_video_vae_int8_convrot.safetensors', 2.63),
    ('vae/minimax_h3_audio_vae_fp32.safetensors', 0.57),
]]
'''

PH3_ASSETS = (
    ('loras/p-h3-image_lora_bf16.safetensors', 1.83),
    ('text_encoders/p-h3-image_text_encoder_int8_convrot.safetensors', 4.78),
    ('vae/p-h3-image_vae_int8_convrot.safetensors', 2.94),
)
REWRITER = 'text_encoders/minimax_h3_rewriter_ref2va_qwen3.5_9b_w4a8.safetensors'

TOY_EXTRA = r'''
mirror = 'dseditor/minimax-h3-studio-assets'
assets.append((common_repo, 'loras/pika_h3_flex_ref2va_v1_bf16.safetensors',
               model_dir / 'loras/pika_h3_flex_ref2va_v1_bf16.safetensors', 1.83))
filename = Path(model_file).name.lower()
if 'prism' in filename and 'turbo' not in filename:
    name = 'loras/minimax_h3_turbo_v4_step600_ema_DasiwaREF2VAHybridV1_0_curveproj1025_compat_v001.safetensors'
    assets.append((mirror, name, model_dir / name, 0.75))
assets += [(mirror, name, model_dir / name, size) for name, size in [
    ('loras/MysticXXX_MMH3-V2.safetensors', 0.17),
    ('loras/H3_Combat_V2.safetensors', 0.15),
    ('loras/Motion_Repair.safetensors', 0.15),
    ('loras/H3_SPEED_slider.safetensors', 0.15),
    ('semantic_bridge/t8_compat/BUNNY_H3_ActionLogic_Bridge_V1_T8_Compat.safetensors', 0.03),
    ('latent_upscale_models/minimax_h3_latent_upscaler_3d_fp16_V2.safetensors', 0.65),
]]
if INCLUDE_REWRITER:
    name = ''' + repr(REWRITER) + r'''
    assets.append((mirror, name, model_dir / name, 6.85))
if INSTALL_IMAGE:
    assets += [('PrunaAI/P-H3-Image-Comfy', name, model_dir / name, size) for name, size in ''' + repr(PH3_ASSETS) + r''']
for name in ('VIDEO_PROMPT_WRITING_GUIDE_ref_en.md', 'VIDEO_PROMPT_WRITING_GUIDE_base_en.md'):
    assets.append(('MiniMaxAI/MiniMax-H3', 'docs/' + name, Path('/content/minimax-h3-colab/toybox/guides') / name, 0.0))
'''

WORKFLOW_SYNC = r'''
import json
wf_path = COMFY / 'user/default/workflows/H3_digital_human.json'
if wf_path.is_file() and 'SELECTED_UNET' in globals():
    workflow = json.loads(wf_path.read_text(encoding='utf-8'))
    nodes = {node['id']: node for node in workflow['nodes']}
    for node_id, index, name, value in [(1, 0, 'unet_name', SELECTED_UNET), (54, 2, 'steps', SELECTED_STEPS)]:
        node = nodes[node_id]
        node['widgets_values'][index] = value
        if 'widgets_values_named' in node:
            node['widgets_values_named'][name] = value
    text = json.dumps(workflow, ensure_ascii=False, indent=2)
    wf_path.write_text(text, encoding='utf-8')
    Path('/content/H3_digital_human.json').write_text(text, encoding='utf-8')
'''


DOWNLOAD_MODELS = r'''
missing = _h3_disk_check(assets, selected, CLEAN_OTHER_MODELS)
cache = None
if USE_DRIVE_CACHE:
    drive_root = Path('/content/drive/MyDrive')
    if not drive_root.is_dir():
        from google.colab import drive
        drive.mount('/content/drive')
    cache = drive_root / 'H3_models'
    cache.mkdir(parents=True, exist_ok=True)
_h3_download(assets, missing, cache)
SELECTED_UNET, SELECTED_STEPS = selected.name, DEFAULT_STEPS
'''


def download_cell(kind: str) -> str:
    result = ('#@title ④ 下载模型\n' + DOWNLOAD_FORM + DOWNLOAD_STORAGE
              + FALLBACK_UI + DOWNLOAD_HELPERS + BASE_ASSETS + DOWNLOAD_MODELS)
    if kind == 'digital':
        result += WORKFLOW_SYNC
    return result

COMFY_LAUNCH = r'''
COMFY = Path('/content/ComfyUI')
if not (COMFY / 'main.py').is_file():
    _h3_render('尚未安装 ComfyUI', '请先运行 ① 检查环境与安装依赖（已下载的模型会被保留），再运行 ② 启动服务。', 'red')
    raise RuntimeError('未找到 /content/ComfyUI/main.py，请先运行 ①')
_h3_stop(globals().get('server'))
cfg = COMFY / 'user/__manager/config.ini'
cfg.parent.mkdir(parents=True, exist_ok=True)
if not cfg.exists():
    cfg.write_text('[default]\nsecurity_level = normal-\n', encoding='utf-8')
'''
COMFY_PROCESS = r'''
server, accel_labels = _h3_start_comfy(COMFY, [
    '--enable-cors-header', '--enable-manager', '--enable-compress-response-body',
], _h3_hw_profile())
_h3_render('ComfyUI 已启动', _h3_grid([
    ('本地端口', 8188), ('硬件加速', ' / '.join(accel_labels) or '标准模式'),
]))
'''


def comfy_launch(digital: bool) -> str:
    result = '#@title ② 启动 ComfyUI' + (' 与数字人工作流' if digital else '') + '\n'
    result += FALLBACK_UI + FALLBACK_SERVICE + COMFY_ACCELERATION + COMFY_LAUNCH
    if digital:
        result += '\nUI_WORKFLOW = ' + repr(UI_WORKFLOW) + r'''
wf_dir = COMFY / 'user/default/workflows'
wf_dir.mkdir(parents=True, exist_ok=True)
(wf_dir / 'H3_digital_human.json').write_text(UI_WORKFLOW, encoding='utf-8')
Path('/content/H3_digital_human.json').write_text(UI_WORKFLOW, encoding='utf-8')
'''
        result += WORKFLOW_SYNC
    return result + COMFY_PROCESS


def comfy_interface(digital: bool) -> str:
    result = '#@title ③ 开启 ComfyUI 界面\n'
    if digital:
        result += r'''#@markdown 可选下载数字人工作流 JSON，下载后可拖入 ComfyUI。
DOWNLOAD_WORKFLOW_JSON = False  #@param {type:"boolean"}
'''
    result += FALLBACK_UI + FALLBACK_SERVICE + r'''
from google.colab import output
if not _h3_online('http://127.0.0.1:8188/system_stats'):
    _h3_render('ComfyUI 尚未启动', '请先运行 ②。', 'red')
    raise RuntimeError('ComfyUI 端口 8188 不可达')
_h3_render('服务就绪', _h3_grid([('服务', 'ComfyUI'), ('本地端口', 8188)]))
output.serve_kernel_port_as_window(8188, anchor_text='打开 ComfyUI')
'''
    if digital:
        result += r'''if DOWNLOAD_WORKFLOW_JSON:
    from google.colab import files
    files.download('/content/H3_digital_human.json')
'''
    return result


def cloudflare(port: int, endpoint: str, name: str, step: str, label: str = '③-b') -> str:
    return (f'#@title {label} Cloudflare 备用隧道\n' + FALLBACK_UI + FALLBACK_SERVICE
            + f'PORT, HEALTH_PATH, SERVICE_NAME, START_STEP = {port}, {endpoint!r}, {name!r}, {step!r}\n'
            + r'''
import re
import tempfile
target_url = f'http://127.0.0.1:{PORT}'
if not _h3_online(target_url + HEALTH_PATH):
    _h3_render('备用隧道未启动', f'{SERVICE_NAME} 端口 {PORT} 不可达，请先运行 {START_STEP}。', 'red')
    raise RuntimeError(f'{SERVICE_NAME} 端口 {PORT} 不可达')
cloudflared = Path('/content/cloudflared')
if not cloudflared.is_file():
    with tempfile.TemporaryDirectory(dir=cloudflared.parent) as temp:
        binary = Path(temp) / cloudflared.name
        subprocess.run(['wget', '-q', '-O', str(binary),
                        'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64'], check=True)
        binary.chmod(0o755)
        binary.replace(cloudflared)
_h3_stop(globals().get('tun'))
tunnel_log = '/content/cloudflared.log'
tun = _h3_popen([str(cloudflared), 'tunnel', '--no-autoupdate', '--url', target_url], log_path=tunnel_log)
match = None
for _ in range(60):
    if tun.poll() is not None:
        break
    match = re.search(r'https://[a-z0-9-]+\.trycloudflare\.com', _h3_tail(tunnel_log))
    if match:
        break
    time.sleep(1)
if not match:
    _h3_stop(tun)
    _h3_render('未取得隧道网址', f'<pre>{_h3_escape(_h3_tail(tunnel_log, 1600))}</pre>', 'red')
    raise RuntimeError('Cloudflare 隧道未返回网址')
url = match.group(0)
_h3_render('备用隧道已就绪',
           f'<a href="{url}" target="_blank" rel="noopener noreferrer" '
           f'style="display:inline-block;background:#12A594;color:#181A1F;padding:7px 12px;'
           f'border-radius:5px;font-weight:700;text-decoration:none">打开 {SERVICE_NAME}</a>',
           detail='网址无密码，请勿外传。')
''')

DIGITAL_UPLOAD = '#@title ⑤ 上传人物照片\n' + FALLBACK_UI + r'''
from pathlib import Path
from io import BytesIO
from google.colab import files
from IPython.display import Image as _H3Image, display
from PIL import Image, UnidentifiedImageError

uploads = files.upload()
if not uploads:
    _h3_render('已取消上传', '重新运行 ⑤ 可选择一张人物照片。', 'amber')
else:
    filename, data = next(iter(uploads.items()))
    try:
        with Image.open(BytesIO(data)) as image:
            width, height = image.size
            image.thumbnail((320, 320))
            thumb = BytesIO()
            image.convert('RGB').save(thumb, format='PNG')
    except (UnidentifiedImageError, OSError) as exc:
        _h3_render('无法读取照片', '请选择可用的图片文件，再运行 ⑤。', 'red')
        raise RuntimeError('无法读取照片') from exc
    COMFY = Path('/content/ComfyUI')
    target = COMFY / 'input' / Path(filename).name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    IMAGE_NAME = target.name
    IMAGE_INFO = {'name': IMAGE_NAME, 'width': width, 'height': height, 'ratio': width / height}
    _h3_render('照片已上传', _h3_grid([
        ('文件名', IMAGE_NAME), ('分辨率', f'{width} × {height}'), ('宽高比', f'{width / height:.2f}:1'),
    ]))
    display(_H3Image(data=thumb.getvalue(), format='png'))
'''

DIGITAL_PROMPT = '#@title ⑥ 导演台提示词与参数\n' + FALLBACK_UI + r'''
import re
import ipywidgets as W
from IPython.display import display
SAMPLE_PROMPT = ''' + repr(SAMPLE_PROMPT) + r'''
previous_prompt = prompt_box.value if 'prompt_box' in globals() else SAMPLE_PROMPT
prompt_box = W.Textarea(value=previous_prompt, placeholder='粘贴英文提示词，台词保留原文',
                        layout=W.Layout(width='100%', height='280px'))
control_layout = W.Layout(width='auto')
dur_box = W.IntSlider(value=10, min=5, max=15, description='时长（秒）', layout=control_layout)
mp_box = W.FloatText(value=0.4, description='百万像素', layout=control_layout)
seed_box = W.IntText(value=-1, description='随机种子', layout=control_layout, tooltip='-1 表示随机')
steps_box = W.IntSlider(value=globals().get('SELECTED_STEPS', 6), min=4, max=30, description='采样步数', layout=control_layout)
count = W.HTML()
resolution = W.HTML()
header = W.HTML()
picture = globals().get('IMAGE_INFO')

def _update_director(_=None):
    model = globals().get('SELECTED_UNET', ''' + repr(Path(next(iter(MODEL_PRESETS.values()))['file']).name) + r''')
    steps = globals().get('SELECTED_STEPS', 6)
    photo = f"{picture['name']} / {picture['width']} × {picture['height']}" if picture else '等待上传照片'
    header.value = ('<div style="background:#F6F5F0;border:1px solid #DDD9CE;color:#1B1D22;'
                    'padding:12px 14px;border-radius:6px;overflow-wrap:anywhere">'
                    '<strong>导演台提示词与参数</strong>'
                    f'<div>{_h3_escape(model)} / 推荐 {steps} 步</div><div>{_h3_escape(photo)}</div></div>')
    words = len(re.findall(r"(?<![\w])[A-Za-z]+(?:['’-][A-Za-z]+)*(?![\w])", prompt_box.value))
    reached = 350 <= words <= 500
    color, message = ('#12A594', '已达建议范围') if reached else ('#F5A623', '建议 350–500 词')
    count.value = (f'<span style="background:#20232A;color:{color};padding:4px 8px;'
                   f'font-variant-numeric:tabular-nums">{words} 个英文词 / {message}</span>')
    if 0 < mp_box.value < float('inf'):
        ratio = picture['ratio'] if picture else 2 / 3
        area = mp_box.value * 1_000_000
        if area < float('inf'):
            width = max(32, 32 * round((area * ratio) ** 0.5 / 32))
            height = max(32, 32 * round((area / ratio) ** 0.5 / 32))
            resolution.value = f'{mp_box.value:g} MP 约 {width} × {height}'
            return
    resolution.value = '请输入大于 0 的有限数值'

def _sync_steps(_):
    steps_box.value = globals().get('SELECTED_STEPS', 6)
    _update_director()

restore = W.Button(description='恢复示例')
clear = W.Button(description='清空')
sync = W.Button(description='同步模型推荐步数', layout=W.Layout(width='auto'))
restore.on_click(lambda _: setattr(prompt_box, 'value', SAMPLE_PROMPT))
clear.on_click(lambda _: setattr(prompt_box, 'value', ''))
sync.on_click(_sync_steps)
prompt_box.observe(_update_director, names='value')
mp_box.observe(_update_director, names='value')
_update_director()
controls = W.GridBox([dur_box, W.VBox([mp_box, resolution]), seed_box, steps_box],
                     layout=W.Layout(grid_template_columns='repeat(auto-fit,minmax(260px,1fr))', grid_gap='6px'))
display(W.VBox([header, W.HBox([restore, clear, sync], layout=W.Layout(flex_flow='row wrap')),
                prompt_box, count, controls]))
'''

DIGITAL_GENERATE = r'''#@title ⑦ 生成视频
#@markdown 视频生成后在本格播放。可关闭自动下载，或点击「停止生成」取消本次任务。
AUTO_DOWNLOAD = True  #@param {type:"boolean"}
''' + FALLBACK_UI + r'''
import asyncio, json, math, random, time, urllib.error, urllib.request
from pathlib import Path
from uuid import uuid4
import ipywidgets as W
from IPython.display import HTML, Video, display, update_display

def _h3_comfy_json(endpoint, body=None):
    args = {} if body is None else {'data': json.dumps(body).encode(), 'headers': {'Content-Type': 'application/json'}}
    req = urllib.request.Request('http://127.0.0.1:8188' + endpoint, **args)
    try:
        with urllib.request.urlopen(req, timeout=8) as response:
            data = response.read()
            return json.loads(data) if data else None
    except urllib.error.HTTPError as exc:
        with exc:
            message = exc.read(2400).decode(errors='replace')
        raise RuntimeError(f'{endpoint} 返回 HTTP {exc.code}\n{message}') from exc

def _h3_start_video(auto_download):
    if not globals().get('IMAGE_NAME') or 'prompt_box' not in globals():
        raise RuntimeError('请先运行 ⑤ 上传照片，并运行 ⑥ 设置提示词')
    prompt = prompt_box.value.strip()
    if not prompt or not 0 < mp_box.value < math.inf:
        raise RuntimeError('请输入提示词，并设置有效的百万像素')

    workflow = json.loads(''' + repr(json.dumps(API_WORKFLOW, ensure_ascii=False)) + r''')
    seed = seed_box.value if seed_box.value >= 0 else random.randint(0, 2**50)
    workflow['7']['inputs']['prompt'] = prompt
    workflow['5']['inputs']['image'] = IMAGE_NAME
    workflow['56']['inputs']['value'] = dur_box.value
    workflow['61']['inputs']['megapixels'] = mp_box.value
    workflow['54']['inputs'].update(seed=seed, steps=steps_box.value)
    if 'SELECTED_UNET' in globals():
        workflow['1']['inputs']['unet_name'] = SELECTED_UNET

    loop = asyncio.get_running_loop()
    monitor = W.HTML()
    stop = W.Button(description='停止生成', button_style='danger', disabled=True)
    playback_id = uuid4().hex
    started = time.monotonic()
    cancel_requested = asyncio.Event()

    def render(title, stage, state='amber', detail=''):
        monitor.value = _h3_monitor_card(title, _h3_grid([
            ('阶段', stage), ('已用时间', f'{time.monotonic() - started:.1f} 秒'), ('随机种子', seed),
        ]), state, detail=_h3_escape(detail))

    async def request(endpoint, body=None):
        return await asyncio.to_thread(_h3_comfy_json, endpoint, body)

    async def watch():
        try:
            pid = (await request('/prompt', {'prompt': workflow}))['prompt_id']
            stop.disabled = False
            while True:
                if cancel_requested.is_set():
                    # 同时处理排队和运行两种状态，避免影响其他任务。
                    await request('/queue', {'delete': [pid]})
                    await request('/interrupt', {'prompt_id': pid})
                    render('已请求停止生成', '已结束等待')
                    return
                entry = (await request('/history/' + pid)).get(pid)
                if entry is not None:
                    break
                queue = await request('/queue')
                pending = [item[1] for item in queue.get('queue_pending', [])]
                running = [item[1] for item in queue.get('queue_running', [])]
                if pid in pending:
                    stage = f'排队中 / 第 {pending.index(pid) + 1} 位'
                elif pid in running:
                    stage = '执行工作流'
                else:
                    stage = '等待 ComfyUI 回报结果'
                render('拍片监视器', stage)
                try:
                    await asyncio.wait_for(cancel_requested.wait(), timeout=2)
                except asyncio.TimeoutError:
                    pass

            status = entry.get('status', {})
            messages = dict(status.get('messages', []))
            if 'execution_interrupted' in messages:
                render('生成已停止', 'ComfyUI 已中断任务')
                return
            if status.get('status_str') == 'error' or 'execution_error' in messages:
                info = messages.get('execution_error', {})
                node = f"{info.get('node_id', '未知')} {info.get('node_type', '')}".strip()
                error = info.get('exception_message') or info.get('exception_type') or '请查看排错诊断格'
                render('生成失败', f'节点 {node}', 'red', error)
                return

            videos = [file for output in entry.get('outputs', {}).values()
                      for key in ('images', 'videos', 'gifs') for file in output.get(key, [])
                      if file.get('type', 'output') == 'output' and file.get('filename', '').lower().endswith('.mp4')]
            if not videos:
                raise RuntimeError('ComfyUI 没有返回 MP4 文件')
            video = videos[0]
            root = Path('/content/ComfyUI/output').resolve()
            path = (root / video.get('subfolder', '') / video['filename']).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                raise RuntimeError('找不到 ComfyUI 输出的视频文件')
            render('拍摄完成', '视频已生成', 'ready', path.name)
            update_display(Video(str(path), embed=True, width=640), display_id=playback_id)
            if auto_download:
                from google.colab import files
                files.download(str(path))
        except Exception as exc:
            render('生成失败', '无法完成任务', 'red', str(exc))
        finally:
            stop.disabled = True

    def on_stop(_):
        stop.disabled = True
        stop.description = '正在停止'
        loop.call_soon_threadsafe(cancel_requested.set)

    stop.on_click(on_stop)
    render('拍片监视器', '提交任务')
    display(W.VBox([monitor, stop]))
    display(HTML(''), display_id=playback_id)
    # 让单元格立即结束，Colab 才能派发停止按钮的消息。
    return loop.create_task(watch())

if 'VIDEO_TASK' in globals() and not VIDEO_TASK.done():
    _h3_render('已有生成任务', '请等待当前任务结束，或点击原监视器中的「停止生成」。', 'amber')
else:
    VIDEO_TASK = _h3_start_video(AUTO_DOWNLOAD)
'''

def diagnostic_cell(toybox: bool) -> str:
    return ('#@title 🔍 片场排错诊断\n' + FALLBACK_UI + FALLBACK_SERVICE
            + f'CHECK_TOYBOX = {toybox!r}\n' + r'''
import shutil

services = [('ComfyUI', 8188, '/system_stats', 'server', '/content/comfyui.log')]
if CHECK_TOYBOX:
    services.append(('H3 Toybox', 8190, '/api/config', 'toybox', '/content/toybox.log'))
fields = []
for name, port, endpoint, variable, log in services:
    proc = globals().get(variable)
    process = ('未记录' if proc is None else '运行中' if proc.poll() is None
               else f'退出（{proc.returncode}）')
    online = '在线' if _h3_online(f'http://127.0.0.1:{port}{endpoint}') else '离线'
    fields.append((name, f'进程 {process} / 端口 {port} {online}'))
gpu = '未检测到 GPU'
if shutil.which('nvidia-smi'):
    result = subprocess.run(['nvidia-smi', '--query-gpu=name,memory.used,memory.total',
                             '--format=csv,noheader'], capture_output=True, text=True)
    gpu = result.stdout.strip() or gpu
mem = dict(line.split(':', 1) for line in Path('/proc/meminfo').read_text().splitlines() if ':' in line)
fields.extend([
    ('GPU 显存（已用 / 总量）', gpu),
    ('内存可用', f"{int(mem['MemAvailable'].split()[0]) / 2**20:.1f} GiB"),
    ('磁盘剩余', f"{shutil.disk_usage('/content').free / 2**30:.1f} GiB"),
])
_h3_render('片场诊断', _h3_grid(fields), 'amber')
keys = ('error', 'traceback', 'out of memory', 'import failed', 'prompt executed', 'fallback')
for name, _, _, _, log in services:
    tail = _h3_tail(log, 12000)
    lines = [line for line in tail.splitlines() if any(key in line.lower() for key in keys)]
    print(f'\n{name} 日志\n' + ('\n'.join(lines) or tail)[-2200:])
''')


def toy_launch() -> str:
    presets = {Path(model['file']).name: model['accelerated'] for model in MODEL_PRESETS.values()}
    return (f'\nPH3_FILES = {tuple(name for name, _ in PH3_ASSETS)!r}\nREWRITER_FILE = {REWRITER!r}\n'
            + f'ACCELERATED_MODELS = {pformat(presets, sort_dicts=False)}\n'
            + r'''
import json, os, shutil, sys, tempfile
COMFY = Path('/content/ComfyUI')
APP = Path('/content/minimax-h3-colab/toybox')
missing_env = [name for name, path in [('ComfyUI', COMFY / 'main.py'), ('H3 Toybox', APP / 'server.py')]
               if not path.is_file()]
if missing_env:
    _h3_render('环境尚未安装',
               f'未检测到 {"、".join(missing_env)}，请重跑 ① 一键部署并启动 H3 Toybox。',
               'red')
    raise RuntimeError(f'缺少 {"、".join(missing_env)}，请重跑 ①')
_h3_stop(globals().get('toybox'))
_h3_stop(globals().get('server'))

# ComfyUI 输出先落本地 SSD（避免 Google Drive FUSE 阻塞生图/出片与播放），Toybox 后台自动异步同步到 DATA/output。
output_root = COMFY / 'output'
(output_root / 'H3Toybox').mkdir(parents=True, exist_ok=True)
if str(DATA).startswith('/content/drive/'):
    (DATA / 'output' / 'H3Toybox').mkdir(parents=True, exist_ok=True)

hw = _h3_hw_profile()
server, accel_labels = _h3_start_comfy(COMFY, ['--output-directory', str(output_root)], hw)
large_vram = hw['vram_gib'] >= 64
large_ram = hw['ram_gib'] >= 72
if large_vram:
    accel_labels.append('模型常驻')
elif large_ram:
    accel_labels.append('内存常驻缓存')

(COMFY / 'input').mkdir(exist_ok=True)
cfg_path = DATA / 'config.json'
cfg = json.loads(cfg_path.read_text(encoding='utf-8')) if cfg_path.is_file() else {}
cfg.update({
    'comfy_url': 'http://127.0.0.1:8188', 'comfy_input_dir': str(COMFY / 'input'),
    'comfy_output_dir': str(output_root),
    'skills_dir': '/content/t8-enhancer/directional_skills',
    'free_after_rewrite': not large_ram, 'keep_upscaler_loaded': large_vram,
})
cfg.pop('guides', None)
models = COMFY / 'models'
model_dir = models / 'diffusion_models'
installed = {path.name for path in model_dir.glob('*.safetensors') if path.is_file()}
preferred = (globals().get('SELECTED_UNET'), cfg.get('unet'), *ACCELERATED_MODELS, *sorted(installed))
active = next((name for name in preferred if name in installed), None)
if active is None:
    _h3_render('主模型未安装', '请重跑 ① 一键部署并启动 H3 Toybox。', 'red')
    raise RuntimeError('未找到扩散模型')
accelerated = ACCELERATED_MODELS.get(active, any(word in active.lower() for word in ('turbo', 'prism')))
step_key = 'steps' if accelerated else 'steps_unaccelerated'
defaults = {'fast': [8, 4], 'normal': [12, 6]} if accelerated else {'fast': [20, 10], 'normal': [24, 12]}
step_settings = {**defaults, **(cfg.get(step_key) or {})}
fast, normal = step_settings['fast'][0], step_settings['normal'][0]
cfg['unet'] = active
image_installed = all((models / name).is_file() for name in PH3_FILES)
rewriter_installed = (models / REWRITER_FILE).is_file()
agent = cfg.get('agent') or {}
cfg['agent'] = dict(agent, provider=agent.get('provider', 'gemini'))
cfg['image'] = dict(cfg.get('image') or {}, engine='ph3', installed=image_installed)
ph3 = cfg['image'].get('ph3') or {}
if ph3.get('unet'):
    ph3_model = Path(ph3['unet'].replace('\\', '/'))
    if ph3_model.is_absolute() or '..' in ph3_model.parts or not (model_dir / ph3_model).is_file():
        ph3['unet'] = ''
cfg['image']['ph3'] = ph3
with tempfile.TemporaryDirectory(dir=DATA, prefix='.config-') as staging:
    staged_config = Path(staging) / cfg_path.name
    staged_config.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding='utf-8')
    staged_config.replace(cfg_path)
secrets = DATA / 'secrets.json' if SAVE_API_KEYS else Path('/content/h3toybox_secrets.json')
env = dict(os.environ, H3TOYBOX_PORT='8190', H3TOYBOX_DATA=str(DATA), H3TOYBOX_SECRETS=str(secrets))
gpu = hw['gpu_name'].upper()
if re.search(r'\bL4\b', gpu):
    env['H3TOYBOX_GPU_PROFILE'] = 'l4'
elif 'A100' in gpu or 'H100' in gpu or hw['vram_gib'] >= 64:
    env['H3TOYBOX_GPU_PROFILE'] = 'a100'
toybox = _h3_popen([sys.executable, 'server.py'], cwd=APP, env=env, log_path='/content/toybox.log')
wait_http('http://127.0.0.1:8190/api/config', 'H3 Toybox', '/content/toybox.log', proc=toybox, tries=60)
rewriter_enabled = rewriter_installed and (cfg.get('rewriter') or {}).get('provider', 'local') == 'local'
_h3_render('启动就绪台', _h3_grid([
    ('笔记版本', ''' + repr(NOTEBOOK_VERSION) + r'''),
    ('当前主模型', active), ('默认步数', f'{fast} 步（快速）/ {normal} 步'),
    ('P-H3 生图', '已启用' if image_installed else '未安装'),
    ('9B 本地改写', '已启用' if rewriter_enabled else '未启用'), ('数据保存目录', DATA),
    ('硬件加速', ' / '.join(accel_labels) or '标准模式'),
]))
from google.colab import output
output.serve_kernel_port_as_window(8190, anchor_text='打开 H3 Toybox')
''')


def toy_oneclick() -> str:
    return (r'''#@title ① 一键部署并启动 H3 Toybox
#@markdown ### 主模型
''' + MODEL_FORM + r'''
#@markdown ### Toybox 可选模型
#@markdown 9B 本地改写约 7 GiB，P-H3 生图约 10 GiB。
INCLUDE_REWRITER = True  #@param {type:"boolean"}
INSTALL_IMAGE = True  #@param {type:"boolean"}

#@markdown ### 存储与密钥
#@markdown 可选：直接填入 Hugging Face 只读令牌（`hf_...`）；开启云端硬盘与密钥保存时会自动记忆到 `H3Toybox/secrets.json`，下次留空也能自动读取（填 `__CLEAR__` 可清除；公开分享副本前请清空）。
HF_TOKEN = ""  #@param {type:"string"}
#@markdown 素材库、作品与生成记录默认保存在「我的云端硬盘/H3Toybox」。
SAVE_TO_DRIVE = True  #@param {type:"boolean"}
#@markdown 勾选后密钥随数据目录保存（默认开启）。
SAVE_API_KEYS = True  #@param {type:"boolean"}
''' + DOWNLOAD_STORAGE + '\n' + env_cell('toybox')
            + DOWNLOAD_HELPERS + BASE_ASSETS + TOY_EXTRA + DOWNLOAD_MODELS
            + COMFY_ACCELERATION + toy_launch())


def toy_reopen() -> str:
    return ('#@title ②-a 重新打开 H3 Toybox 窗口（不重启服务）\n'
            '#@markdown Colab 代理报 404 时点此格重新打开链接，不会中断正在运行的任务。\n'
            + FALLBACK_UI + 'import urllib.request\n' + ONLINE_HELPER + r'''
if not _h3_online('http://127.0.0.1:8190/api/config'):
    _h3_render('H3 Toybox 尚未启动', '端口 8190 不可达，请先运行 ① 一键部署并启动 H3 Toybox。', 'red')
    raise RuntimeError('H3 Toybox 端口 8190 不可达')
_h3_render('服务运行中', _h3_grid([('服务', 'H3 Toybox'), ('本地端口', 8190), ('状态', '未重启，正在运行的任务不受影响')]))
from google.colab import output
output.serve_kernel_port_as_window(8190, anchor_text='重新打开 H3 Toybox')
''')


COMFY_STEPS = '''| 步骤 | 操作 |
|---|---|
| ① | 检查 GPU 与驱动，安装 ComfyUI 和节点 |
| ② | 启动后台服务 |
| ③ | 用 Colab 代理打开 ComfyUI，或用 ③-b 开备用隧道 |
| ④ | 选择主模型并下载所需文件 |'''
TOKEN_HINT = '默认配置 G4 GPU（同时兼容 A100 / L4 自动分档加速）。可在 ① 表单中直接填入只读 `HF_TOKEN`（Toybox 开启云端硬盘保存时会自动记忆），或在左侧「密钥」中添加并开启笔记本访问权限。'


def build_notebooks() -> dict[str, list[dict]]:
    basic_intro = intro('MiniMax H3 ComfyUI 基础版', 'basic', COMFY_STEPS,
                        TOKEN_HINT + ' 打开 ComfyUI 后可自行搭建或导入工作流。')
    digital_intro = intro('MiniMax H3 数字人片场', 'digital_human', COMFY_STEPS + '''
| ⑤ | 上传一张人物照片 |
| ⑥ | 粘贴提示词并设置时长、分辨率和步数 |
| ⑦ | 生成并播放视频，可停止任务或关闭自动下载 |''',
        TOKEN_HINT + ' 用 ⑤–⑦ 生成时可以跳过 ③。使用桌面 AI skill 时，执行 ①②③-b④ 并将隧道网址交给 AI。')
    toy_intro = intro('H3 Toybox 影视片场工作台', 'toybox', '''| 步骤 | 操作 |
|---|---|
| ① 一键部署并启动 | 检查环境、下载所选模型并打开 Toybox，作品默认保存到云端硬盘 |
| ②-a 重新打开窗口 | Colab 代理报 404 时重新打开，无需重启服务 |
| ②-b Cloudflare 备用隧道 | Colab 代理无法打开时获取备用链接 |
| 🔍 片场排错诊断 | 查看服务状态、资源余量和日志 |''',
        TOKEN_HINT + ' 网页可使用参考生成、首尾帧、视频延伸和短片 Agent。')
    comfy_tunnel = cloudflare(8188, '/system_stats', 'ComfyUI', '②')
    basic = [basic_intro, code(env_cell('basic')), code(comfy_launch(False)), code(comfy_interface(False)),
             code(comfy_tunnel), code(download_cell('basic')), code(diagnostic_cell(False))]
    digital = [digital_intro, code(env_cell('digital')), code(comfy_launch(True)), code(comfy_interface(True)),
               code(comfy_tunnel), code(download_cell('digital')), code(DIGITAL_UPLOAD), code(DIGITAL_PROMPT),
               code(DIGITAL_GENERATE), code(diagnostic_cell(False))]
    toy = [toy_intro, code(toy_oneclick()), code(toy_reopen()),
           code(cloudflare(8190, '/api/config', 'H3 Toybox', '①', label='②-b')), code(diagnostic_cell(True))]
    return {'H3_Basic_ComfyUI.ipynb': basic, 'H3_Digital_Human.ipynb': digital, 'H3_Toybox.ipynb': toy}


def validate_workflows() -> None:
    reference = json.loads(API_PATH.read_text(encoding='utf-8'))
    skill = json.loads(SKILL_API_PATH.read_text(encoding='utf-8'))
    required = {'1', '5', '7', '16', '54', '56', '61'}
    for name, workflow in [('笔记本', reference), ('skill', skill)]:
        missing = required - workflow.keys()
        if missing:
            raise ValueError(f'{name} 工作流缺少核心节点 {sorted(missing)}')
        for node_id, key in [('1', 'unet_name'), ('54', 'steps')]:
            if key not in workflow[node_id]['inputs']:
                raise ValueError(f'{name} 工作流节点 {node_id} 缺少默认值 {key}')

    ignored = {'filename_prefix', 'prompt', 'image'}
    for workflow in (reference, skill):
        for node in workflow.values():
            for field in ignored:
                node.get('inputs', {}).pop(field, None)
    if reference != skill:
        changed = sorted(key for key in reference.keys() | skill.keys() if reference.get(key) != skill.get(key))
        raise ValueError(f'API 工作流不一致，差异节点 {changed}，请核对默认模型、步数及其他字段')


def main() -> None:
    validate_workflows()
    print('ok API 工作流一致性')
    notebooks = build_notebooks()
    for name, cells in notebooks.items():
        for index, cell in enumerate(cells):
            if cell['cell_type'] == 'code':
                compile(cell['source'], f'{name}:cell{index}', 'exec')
    for name, cells in notebooks.items():
        notebook = {'cells': cells, 'metadata': {'accelerator': 'GPU',
                    'colab': {'provenance': [], 'gpuType': 'G4'},
                    'kernelspec': {'name': 'python3', 'display_name': 'Python 3'}},
                    'nbformat': 4, 'nbformat_minor': 0}
        (ROOT / name).write_text(json.dumps(notebook, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        print('ok', name, 'cells =', len(cells))


if __name__ == '__main__':
    main()
