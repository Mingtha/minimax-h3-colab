# -*- coding: utf-8 -*-
"""H3 Colab 运行时脚本：供精简版笔记本调用，逻辑集中在仓库内以便直接拉取更新。"""
from __future__ import annotations

import asyncio
import importlib.util
import inspect
import json
import logging
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.error
import urllib.parse
import urllib.request
import warnings
from collections import deque
from concurrent.futures import ThreadPoolExecutor, wait
from io import BytesIO
from pathlib import Path
from uuid import uuid4

REPO_DIR = Path(__file__).resolve().parents[1]
COMFY_DIR = Path("/content/ComfyUI")
TOYBOX_DIR = REPO_DIR / "toybox"
REPO_URL = "https://github.com/Mingtha/minimax-h3-colab.git"

NOTEBOOK_VERSION = "v2026.12.26-1"

MODEL_PRESETS = {
    "Sulphur-3 融合加速版 (TurboFusion，推荐)": {
        "repo": "OliviaRossi/Minimax-H3-Sulphur3-10Erosmax-SingularityV2-TriPrism-TurboFusion",
        "file": "Sulphur3_10ErosMax_SingularityV2_TriPRISM_TurboFusion_realism_int8_convrot.safetensors",
        "size_gb": 19.6,
        "accelerated": True,
        "steps": 6,
    },
    "Sulphur-3 官方轻量版 (W4A8)": {
        "repo": "SulphurAI/Sulphur-3",
        "file": "quantized/s3_w4a8.safetensors",
        "size_gb": 10.7,
        "accelerated": False,
        "steps": 20,
    },
    "Sulphur-3 官方标准版 (Raw INT8)": {
        "repo": "SulphurAI/Sulphur-3",
        "file": "quantized/s3_raw_int8.safetensors",
        "size_gb": 19.5,
        "accelerated": False,
        "steps": 20,
    },
}

PH3_ASSETS = (
    ("loras/p-h3-image_lora_bf16.safetensors", 1.83),
    ("text_encoders/p-h3-image_text_encoder_int8_convrot.safetensors", 4.78),
    ("vae/p-h3-image_vae_int8_convrot.safetensors", 2.94),
)
REWRITER_FILE = "text_encoders/minimax_h3_rewriter_ref2va_qwen3.5_9b_w4a8.safetensors"
_ARIA2_PROGRESS = re.compile(r"\[#[0-9a-f]+\s+(\d+)B?/(\d+)B\(")

# 跨 importlib.reload 持久保存进程句柄与会话状态，重跑 ① 时不丢失已启动服务。
STATE = sys.modules.setdefault(
    "_h3_colab_state",
    types.SimpleNamespace(
        procs={},
        env_key=None,
        token_managed=False,
        capability=None,
        selected_unet=None,
        selected_steps=6,
        image_info=None,
        prompt_widgets=None,
        video_task=None,
    ),
)


# ------------------------------------------------------------------ helpers

def _online(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=2):
            return True
    except OSError:
        return False


def _tail(log: str | Path, chars: int = 3000) -> str:
    try:
        with Path(log).open("rb") as handle:
            handle.seek(max(0, handle.seek(0, 2) - chars))
            return handle.read().decode("utf-8", errors="replace")
    except OSError:
        return "日志文件不存在"


def _wait_http(url: str, name: str, log: str, proc=None, tries: int = 180) -> bool:
    for attempt in range(tries):
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f"{name} 提前退出（{proc.returncode}）\n{_tail(log)}")
        if _online(url):
            return True
        if attempt + 1 < tries:
            time.sleep(2)
    raise RuntimeError(f"{name} 启动超时\n{_tail(log)}")


def _popen(args, *, cwd=None, env=None, log_path: str):
    with open(log_path, "w", encoding="utf-8") as handle:
        return subprocess.Popen(args, cwd=cwd, env=env, stdout=handle, stderr=subprocess.STDOUT)


def _stop_proc(name: str, timeout: int = 20) -> None:
    proc = STATE.procs.pop(name, None)
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def _fmt_bytes(num: float) -> str:
    if num >= 2**30:
        return f"{num / 2**30:.2f} GiB"
    if num >= 2**20:
        return f"{num / 2**20:.1f} MiB"
    if num >= 2**10:
        return f"{num / 2**10:.0f} KiB"
    return f"{int(num)} B"


def _ensure_drive() -> Path:
    drive_root = Path("/content/drive/MyDrive")
    if drive_root.is_dir():
        return drive_root
    from google.colab import drive
    drive.mount("/content/drive")
    return drive_root


def _resolve_data_dir(save_to_drive: bool) -> tuple[Path, bool]:
    local_dir = Path("/content/h3toybox_data")
    if not save_to_drive:
        return local_dir, False
    try:
        return _ensure_drive() / "H3Toybox", True
    except Exception as exc:
        print(f"[警告] 云端硬盘未挂载，本次改存 {local_dir}（{exc}）")
        return local_dir, False


# ------------------------------------------------------------------ HF token

def _read_secrets(path: Path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError, ValueError):
        return None


def _write_secrets(path: Path, data: dict) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=".secrets-", suffix=".tmp", mode="w", encoding="utf-8", delete=False,
        ) as handle:
            tmp = Path(handle.name)
            handle.write(json.dumps(data, ensure_ascii=False, indent=1))
        os.replace(tmp, path)
        return True
    except OSError:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
        return False


def _token_state(manual_token: str = "", token_store: Path | None = None, allow_drive_read: bool = True) -> str:
    token = (manual_token or "").strip()
    if token.upper() == "__CLEAR__":
        os.environ.pop("HF_TOKEN", None)
        STATE.token_managed = False
        if token_store is not None and token_store.is_file():
            stored = _read_secrets(token_store)
            if isinstance(stored, dict) and "hf_token" in stored:
                stored.pop("hf_token", None)
                _write_secrets(token_store, stored)
        return "已清除"
    if token:
        os.environ["HF_TOKEN"] = token
        STATE.token_managed = True
        if token_store is not None:
            stored = _read_secrets(token_store)
            if isinstance(stored, dict):
                if stored.get("hf_token") == token or _write_secrets(token_store, {**stored, "hf_token": token}):
                    return "已读取（表单，已存云端硬盘）"
        return "已读取（表单）"

    secret_state = "未配置"
    try:
        from google.colab import userdata
        token = (userdata.get("HF_TOKEN") or "").strip()
    except Exception as exc:
        if type(exc).__name__ == "NotebookAccessError":
            secret_state = "已配置但未开启访问权限"
    if token:
        os.environ["HF_TOKEN"] = token
        STATE.token_managed = True
        return "已读取（Colab 密钥）"

    if allow_drive_read:
        drive_store = token_store
        if drive_store is None:
            default_store = Path("/content/drive/MyDrive/H3Toybox/secrets.json")
            if default_store.is_file():
                drive_store = default_store
        if drive_store is not None:
            stored = _read_secrets(drive_store)
            raw = stored.get("hf_token") if isinstance(stored, dict) else None
            saved_token = raw.strip() if isinstance(raw, str) else ""
            if saved_token:
                os.environ["HF_TOKEN"] = saved_token
                STATE.token_managed = True
                return "已读取（云端硬盘）"

    if STATE.token_managed:
        STATE.token_managed = False
        os.environ.pop("HF_TOKEN", None)
    if os.environ.get("HF_TOKEN", "").strip():
        return "已读取（环境变量）"
    return secret_state


# ------------------------------------------------------------------ GPU & env

def _require_gpu():
    import torch
    reason = "没有可用 GPU"
    if torch.cuda.is_available():
        cap = torch.cuda.get_device_capability(0)
        driver = ""
        if shutil.which("nvidia-smi"):
            res = subprocess.run(
                ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"],
                capture_output=True, text=True,
            )
            driver = res.stdout.strip().splitlines()[0] if res.stdout.strip() else ""
        major = driver.partition(".")[0]
        if cap >= (8, 0) and major.isdigit() and int(major) >= 580:
            STATE.capability = cap
            return torch, cap, driver
        reason = f"需要算力 >= 8.0 且驱动 >= 580（当前算力 {cap}，驱动 {driver or '未知'}）"
    raise RuntimeError(f"{reason}。请在「运行时 → 更改运行时类型」选择 G4 / A100 / L4 GPU 后重试。")


def _hw_profile() -> dict:
    gpu_name, vram_gib, ram_gib = "", 0.0, 0.0
    try:
        output = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            text=True, stderr=subprocess.DEVNULL,
        )
        name, memory_mib = output.partition("\n")[0].rsplit(",", 1)
        gpu_name, vram_gib = name.strip(), int(memory_mib) / 1024
    except (OSError, subprocess.CalledProcessError, ValueError):
        pass
    try:
        with Path("/proc/meminfo").open(encoding="utf-8") as meminfo:
            for line in meminfo:
                if line.startswith("MemTotal:"):
                    ram_gib = int(line.split()[1]) / 2**20
                    break
    except (OSError, ValueError, IndexError):
        pass
    capability = STATE.capability
    try:
        import torch
        if not gpu_name:
            gpu_name = torch.cuda.get_device_name(0)
        if capability is None:
            capability = torch.cuda.get_device_capability(0)
        cuda_vram = torch.cuda.get_device_properties(0).total_memory / 2**30
        vram_gib = min(vram_gib, cuda_vram) if vram_gib > 0 else cuda_vram
    except Exception:
        pass
    return {"gpu_name": gpu_name, "vram_gib": vram_gib, "ram_gib": ram_gib,
            "cc_major": capability[0] if capability else 0}


def _comfy_flags(comfy_dir: Path, hw: dict):
    base_flags, base_labels = ["--listen", "127.0.0.1", "--port", "8188"], []
    accel_flags, accel_labels = [], []
    if hw["vram_gib"] >= 64:
        base_flags.append("--highvram")
        base_labels.append("--highvram")
    cache = ["6", "10"] if hw["ram_gib"] >= 100 else ["10", "16"]
    base_flags.extend(["--cache-ram", *cache])
    base_labels.append(f"--cache-ram {' '.join(cache)}")
    if hw["cc_major"] >= 8:
        try:
            cli_args = (comfy_dir / "comfy/cli_args.py").read_text(errors="ignore")
        except OSError:
            cli_args = ""
        if re.search(r"--fast(?![\w-])", cli_args):
            lossless = [opt for opt in ("cublas_ops", "autotune", "diffusion_graphs") if opt in cli_args]
            if lossless:
                accel_flags.extend(["--fast", *lossless])
                accel_labels.append("--fast(无损)")
    return base_flags, accel_flags, base_labels, accel_labels


def _start_comfy(comfy_dir: Path, extra_args: list[str], hw: dict):
    base_flags, accel_flags, base_labels, accel_labels = _comfy_flags(comfy_dir, hw)
    log = "/content/comfyui.log"

    def start(flags):
        proc = _popen([sys.executable, "main.py", *base_flags, *flags, *extra_args], cwd=comfy_dir, log_path=log)
        try:
            _wait_http("http://127.0.0.1:8188/system_stats", "ComfyUI", log, proc=proc)
        except BaseException:
            STATE.procs["server"] = proc
            _stop_proc("server")
            raise
        STATE.procs["server"] = proc
        return proc

    try:
        return start(accel_flags), [*base_labels, *accel_labels]
    except Exception as exc:
        if not accel_flags:
            raise
        print(f"[警告] ComfyUI 加速启动失败，回退基础参数：{exc}")
    return start([]), list(base_labels)


def _install_userdata_slash_fix() -> None:
    fix = COMFY_DIR / "custom_nodes/colab_userdata_slash_fix"
    fix.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(REPO_DIR / "tools/userdata_slash_fix.py", fix / "__init__.py")


def _ensure_manager_config() -> bool:
    cfg = COMFY_DIR / "user/__manager/config.ini"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    try:
        with cfg.open("x", encoding="utf-8") as handle:
            handle.write("[default]\nsecurity_level = normal-\n")
    except FileExistsError:
        pass
    try:
        cli_args = (COMFY_DIR / "comfy/cli_args.py").read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    return bool(re.search(r"""['"]--enable-manager['"]""", cli_args))


def _ensure_uv() -> str | None:
    uv = shutil.which("uv")
    if not uv:
        try:
            subprocess.run([sys.executable, "-m", "pip", "install", "-q", "uv"], check=True)
        except subprocess.CalledProcessError:
            pass
        uv = shutil.which("uv")
    return uv


def _pip_install(requirements: list[Path], uv: str | None = None) -> None:
    args = ["install", "-q"]
    for req in requirements:
        args.extend(["-r", str(req)])
    args.extend(["huggingface_hub", "hf_xet"])
    cmd = [uv, "pip", *args, "--python", sys.executable] if uv else [sys.executable, "-m", "pip", *args]
    subprocess.run(cmd, check=True)


def _merge_tree(src: Path, dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for child in src.iterdir():
        target = dst / child.name
        if not target.exists() and not target.is_symlink():
            child.rename(target)
        elif child.is_dir() and not child.is_symlink() and target.is_dir():
            _merge_tree(child, target)


def _checkout_ref(dest: Path, ref: str) -> None:
    head = subprocess.check_output(["git", "-C", str(dest), "rev-parse", "HEAD"], text=True).strip()
    check = subprocess.run(["git", "-C", str(dest), "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
                           capture_output=True, text=True)
    if check.returncode == 0 and check.stdout.strip() == head:
        return
    fetch = subprocess.run(["git", "-C", str(dest), "fetch", "--depth", "1", "origin", "tag", ref],
                           capture_output=True, text=True)
    if fetch.returncode != 0:
        subprocess.run(["git", "-C", str(dest), "fetch", "--depth", "1", "origin", ref], check=True)
    subprocess.run(["git", "-C", str(dest), "-c", "advice.detachedHead=false", "checkout", "--force", "FETCH_HEAD"], check=True)
    subprocess.run(["git", "-C", str(dest), "clean", "-fd"], check=True)


def _clone_many(repos: list[tuple], update: bool = False) -> None:
    with tempfile.TemporaryDirectory(prefix="h3-repos-", dir=COMFY_DIR.parent) as staging:
        def clone(indexed):
            index, spec = indexed
            url, dest = spec[0], spec[1]
            ref = spec[2] if len(spec) > 2 else None
            if (dest / ".git").is_dir():
                if ref:
                    _checkout_ref(dest, ref)
                elif update:
                    subprocess.run(["git", "-C", str(dest), "pull", "--ff-only"], check=True)
                return None
            checkout = Path(staging) / f"repo-{index}"
            cmd = ["git", "-c", "advice.detachedHead=false", "clone", "--depth", "1"]
            if ref:
                cmd += ["--branch", ref]
            cmd += [url, str(checkout)]
            subprocess.run(cmd, check=True)
            return checkout, dest

        with ThreadPoolExecutor(max_workers=6) as pool:
            staged = list(pool.map(clone, enumerate(repos)))
        for checkout, dest in sorted(filter(None, staged), key=lambda pair: len(pair[1].parts)):
            if dest.exists():
                _merge_tree(checkout, dest)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                checkout.rename(dest)


def _install_env(repos: list[tuple], req_fn, *, update: bool, reuse_env: bool,
                 hf_token: str = "", token_store: Path | None = None, allow_drive_read: bool = True) -> None:
    t0 = time.monotonic()
    torch, cap, driver = _require_gpu()
    token_state = _token_state(hf_token, token_store=token_store, allow_drive_read=allow_drive_read)
    os.environ.setdefault("HF_XET_HIGH_PERFORMANCE", "1")
    os.environ.setdefault("HF_XET_CACHE", "/content/hf/xet")

    _clone_many(repos, update=update)
    req_files = req_fn()
    env_key = (sys.executable, tuple((p, p.read_bytes()) for p in req_files))
    cuda_query = [sys.executable, "-c", "import torch; print(torch.version.cuda or '')"]
    cuda_ver = subprocess.check_output(cuda_query, text=True).strip()
    if not reuse_env or STATE.env_key != env_key or not cuda_ver.startswith("13"):
        uv_bin = _ensure_uv()
        if not cuda_ver.startswith("13"):
            torch_args = ["install", "-q", "--upgrade", "torch", "torchvision", "torchaudio",
                          "--index-url", "https://download.pytorch.org/whl/cu130"]
            cmd = [uv_bin, "pip", *torch_args, "--python", sys.executable] if uv_bin else [sys.executable, "-m", "pip", *torch_args]
            subprocess.run(cmd, check=True)
        _pip_install(req_files, uv=uv_bin)
        cuda_ver = subprocess.check_output(cuda_query, text=True).strip()
    if not cuda_ver.startswith("13"):
        raise RuntimeError(f"ComfyUI 需要 CUDA 13 版 PyTorch（当前：{cuda_ver or '无'}）")
    if reuse_env:
        STATE.env_key = env_key

    gpu = torch.cuda.get_device_name(0)
    vram = torch.cuda.get_device_properties(0).total_memory / 2**30
    disk_free = shutil.disk_usage("/content").free / 2**30
    print(f"[环境就绪] {gpu} ({vram:.1f} GiB, SM{cap[0]}{cap[1]}) | 驱动 {driver} | "
          f"磁盘剩余 {disk_free:.1f} GiB | HF 令牌：{token_state} | 耗时 {time.monotonic() - t0:.1f}s")


# ------------------------------------------------------------------ downloads

def _disk_check(downloads, selected: Path, clean: bool = False):
    if clean:
        for old in selected.parent.glob("*.safetensors"):
            if old != selected and (old.is_file() or old.is_symlink()):
                old.unlink()
    missing = [item for item in downloads if not item[2].is_file()]
    estimate = sum(item[3] for item in missing)
    free = shutil.disk_usage("/content").free / 2**30
    if missing and free < estimate + 6:
        raise RuntimeError(f"磁盘空间不足：缺失 {len(missing)} 个文件约 {estimate:.1f} GiB，需留 6 GiB 余量，当前仅剩 {free:.1f} GiB")
    return missing


def _copy_file(source: Path, target: Path, on_progress=None) -> None:
    total = source.stat().st_size
    copied = 0
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".h3-copy-", delete=False) as handle:
        staging = Path(handle.name)
    try:
        with source.open("rb") as src, staging.open("wb") as dst:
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


def _ensure_aria2() -> str | None:
    aria2 = shutil.which("aria2c")
    if aria2:
        return aria2
    apt = shutil.which("apt-get")
    if not apt:
        return None
    try:
        subprocess.run([apt, "update", "-qq"], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run([apt, "install", "-qq", "-y", "aria2"], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError):
        return None
    return shutil.which("aria2c")


def _resolve_hf_url(repo: str, name: str, token: str = "") -> tuple[str, dict, int]:
    quoted = "/".join(urllib.parse.quote(part, safe="") for part in name.split("/"))
    url = f"https://huggingface.co/{repo}/resolve/main/{quoted}"
    base_host = urllib.parse.urlparse(url).netloc

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, hdrs, newurl):
            return None

    opener = urllib.request.build_opener(_NoRedirect)
    size = 0
    for _ in range(4):
        headers = {"User-Agent": "h3-toybox/1.0"}
        if token and urllib.parse.urlparse(url).netloc == base_host:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(url, headers=headers, method="HEAD")
        try:
            with opener.open(req, timeout=20) as resp:
                raw_size = resp.headers.get("Content-Length") or "0"
                if raw_size.isdigit() and int(raw_size) > 0:
                    size = int(raw_size)
                return url, headers, size
        except urllib.error.HTTPError as exc:
            if exc.code in (301, 302, 303, 307, 308) and exc.headers.get("Location"):
                raw_size = exc.headers.get("X-Linked-Size") or "0"
                if raw_size.isdigit() and int(raw_size) > 0:
                    size = int(raw_size)
                loc = urllib.parse.urljoin(url, exc.headers["Location"])
                if urllib.parse.urlparse(loc).netloc != base_host:
                    return loc, {"User-Agent": "h3-toybox/1.0"}, size
                url = loc
                continue
            raise
    return url, {"User-Agent": "h3-toybox/1.0"}, size


def _aria2_download(aria2_bin: str, repo: str, name: str, target: Path, *, connections: int = 16, on_progress=None) -> int:
    token = os.environ.get("HF_TOKEN", "").strip()
    dl_url, dl_headers, expected_size = _resolve_hf_url(repo, name, token=token)
    if expected_size > 0 and on_progress is not None:
        on_progress(0, expected_size)
    part = target.parent / f".h3-dl-{target.name}"
    ctrl = target.parent / f"{part.name}.aria2"
    cmd = [
        aria2_bin, "--allow-overwrite=true", "--auto-file-renaming=false",
        "--file-allocation=none", "--continue=true",
        f"--max-connection-per-server={connections}", f"--split={connections}",
        "--min-split-size=8M", "--max-tries=3", "--retry-wait=2",
        "--connect-timeout=15", "--timeout=30",
        "--summary-interval=1", "--show-console-readout=false",
        "--human-readable=false", "--enable-color=false",
        "--download-result=hide", "--console-log-level=notice",
        "-d", str(target.parent), "-o", part.name,
    ]
    for key, value in dl_headers.items():
        cmd.extend(["--header", f"{key}: {value}"])
    cmd.append(dl_url)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            match = _ARIA2_PROGRESS.search(line)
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
        raise RuntimeError(f"aria2c exited with code {code}")
    actual_size = part.stat().st_size
    if expected_size > 0 and actual_size != expected_size:
        part.unlink(missing_ok=True)
        ctrl.unlink(missing_ok=True)
        raise RuntimeError(f"size mismatch ({actual_size} != {expected_size})")
    part.replace(target)
    ctrl.unlink(missing_ok=True)
    return actual_size


def _download_assets(downloads, missing, cache: Path | None) -> None:
    if not missing and cache is None:
        print(f"[模型就绪] 全部 {len(downloads)} 个模型已存在，跳过下载。")
        return
    os.environ.setdefault("HF_XET_HIGH_PERFORMANCE", "1")
    os.environ.setdefault("HF_XET_CACHE", "/content/hf/xet")
    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    aria2_bin = _ensure_aria2() if any(item[3] >= 0.1 for item in missing) else None
    if missing and importlib.util.find_spec("hf_xet") is None:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "hf_xet"], check=False)
        importlib.invalidate_caches()
    from huggingface_hub import hf_hub_download
    try:
        from huggingface_hub.utils import disable_progress_bars
        disable_progress_bars()
    except ImportError:
        pass
    try:
        from huggingface_hub.utils import is_xet_available
        if hasattr(is_xet_available, "cache_clear"):
            is_xet_available.cache_clear()
    except ImportError:
        pass
    supports_tqdm = "tqdm_class" in inspect.signature(hf_hub_download).parameters

    class _UnauthFilter(logging.Filter):
        def filter(self, record):
            return "unauthenticated requests" not in record.getMessage().lower()

    hf_logger = logging.getLogger("huggingface_hub")
    http_logger = logging.getLogger("huggingface_hub.utils._http")
    unauth_filter = _UnauthFilter()

    started = time.monotonic()
    lock = threading.Lock()
    large_sem = threading.Semaphore(1)
    missing_targets = {item[2] for item in missing}
    backfills = [item for item in downloads
                 if cache is not None and item[2] not in missing_targets and not (cache / item[2].name).is_file()]
    pending_targets = missing_targets | {item[2] for item in backfills}
    complete = ("已存在", "已下载", "Drive 缓存", "已写回 Drive")
    active_states = ("下载", "复制", "写回")

    rows = {}
    for _, _, target, estimate in downloads:
        est_bytes = int(estimate * 2**30)
        exists = target not in pending_targets
        actual = target.stat().st_size if target not in missing_targets and target.is_file() else 0
        total = actual or est_bytes
        rows[target] = {"status": "已存在" if exists else "等待", "done": total if exists else 0,
                        "total": total, "exact_total": bool(actual), "bars": {}}
    samples = deque([(started, sum(info["done"] for info in rows.values()))])
    last_line_len = 0

    def set_progress(target: Path, done: int, total: int = 0) -> None:
        with lock:
            rec = rows[target]
            if total:
                rec["total"] = max(rec["total"], total) if rec["exact_total"] else total
                rec["exact_total"] = True
            if rec["total"]:
                done = min(done, rec["total"])
            rec["done"] = max(0, done)

    def make_bar_class(target: Path):
        class _SilentBar:
            def __init__(self, total=None, initial=0, desc="", **kwargs):
                self._id = id(self)
                self._is_transfer_only = "downloading bytes" in str(desc).lower()
                self._last_sync = 0.0
                self.disable = False
                self.total = int(total) if total else 0
                self.n = int(initial) if initial else 0
                self._transfer_n = 0
                self._sync(force=True)

            def _sync(self, force=False):
                now = time.monotonic()
                if not force and now - self._last_sync < 0.2:
                    return
                self._last_sync = now
                current = max(self.n, self._transfer_n)
                with lock:
                    rec = rows[target]
                    if self.total and not self._is_transfer_only:
                        rec["total"] = max(rec["total"], self.total) if rec["exact_total"] else self.total
                        rec["exact_total"] = True
                    rec["bars"][self._id] = current
                    done = max(rec["bars"].values(), default=current)
                    rec["done"] = min(done, rec["total"]) if rec["total"] else done

            def update(self, n=1):
                if n:
                    self.n = max(0, self.n + int(n))
                    self._sync()

            def update_transfer(self, n=1):
                if n:
                    self._transfer_n = max(0, self._transfer_n + int(n))
                    self._sync()

            def set_postfix_str(self, *a, **kw): pass
            def set_transfer_postfix_str(self, *a, **kw): pass
            def set_description(self, *a, **kw): pass
            def set_description_str(self, *a, **kw): pass
            def clear(self, *a, **kw): pass
            def refresh(self): self._sync(force=True)
            def close(self): self._sync(force=True)
            def reset(self, total=None):
                self.n = self._transfer_n = 0
                if total is not None:
                    self.total = int(total)
                self._sync(force=True)
            def __enter__(self): return self
            def __exit__(self, *exc): self.close()
        return _SilentBar

    def report(final: bool = False) -> None:
        nonlocal last_line_len
        now = time.monotonic()
        with lock:
            snapshot = {target: dict(info) for target, info in rows.items()}
        done_count = sum(info["status"] in complete for info in snapshot.values())
        total_bytes = sum(max(info["total"], info["done"]) for info in snapshot.values())
        done_bytes = sum(info["done"] for info in snapshot.values())
        pct = 100 * done_bytes / total_bytes if total_bytes else 100.0
        if final:
            skipped = sum(info["status"] == "已存在" for info in snapshot.values())
            line = (f"[模型就绪] {len(rows)} 个文件（跳过 {skipped} 个已有）| "
                    f"{_fmt_bytes(done_bytes)} | 用时 {now - started:.1f}s")
            print("\r" + line.ljust(last_line_len))
            return
        if not samples or now - samples[-1][0] >= 0.25:
            samples.append((now, done_bytes))
        while len(samples) > 2 and now - samples[1][0] >= 5.0:
            samples.popleft()
        dt = now - samples[0][0]
        rate = max(0, done_bytes - samples[0][1]) / dt if dt >= 0.2 else 0
        active = [target.name for target, info in snapshot.items() if info["status"].startswith(active_states)]
        engine = "aria2c" if aria2_bin else "hf"
        names = ", ".join(active[:2]) + ("…" if len(active) > 2 else "")
        line = (f"[下载 {engine}] {done_count}/{len(rows)} ({pct:.1f}%) · "
                f"{_fmt_bytes(done_bytes)}/{_fmt_bytes(total_bytes)} · "
                f"{_fmt_bytes(rate)}/s · {now - started:.0f}s"
                + (f" · {names}" if names else ""))
        pad = max(0, last_line_len - len(line))
        sys.stdout.write("\r" + line + " " * pad)
        sys.stdout.flush()
        last_line_len = len(line)

    def download_with_hf(repo: str, name: str, target: Path, stage: str) -> None:
        kwargs = {"repo_id": repo, "filename": name, "local_dir": "/content/hf"}
        if supports_tqdm:
            kwargs["tqdm_class"] = make_bar_class(target)
        for attempt in range(1, 4):
            if attempt > 1:
                with lock:
                    rows[target].update(status=f"{stage}（重试 {attempt - 1}/2）", done=0, bars={})
                time.sleep(2 * attempt)
            try:
                got = Path(hf_hub_download(**kwargs))
                break
            except Exception as exc:
                code = getattr(getattr(exc, "response", None), "status_code", None)
                if code in (401, 403, 404) or attempt == 3:
                    raise
        shutil.move(str(got), str(target))

    def acquire(item) -> None:
        repo, name, target, estimate = item
        cached = cache / target.name if cache is not None else None
        backfill = target not in missing_targets
        using_cache = cached is not None and cached.is_file()
        is_large = estimate >= 1.0 and not backfill
        stage, result = (
            ("写回 Drive", "已写回 Drive") if backfill else
            ("复制缓存", "Drive 缓存") if using_cache else
            ("下载", "已下载")
        )
        acquired_sem = False
        try:
            if is_large:
                large_sem.acquire()
                acquired_sem = True
            with lock:
                rows[target].update(status=stage, done=0, bars={})
            target.parent.mkdir(parents=True, exist_ok=True)
            if backfill:
                _copy_file(target, cached, on_progress=lambda d, t: set_progress(target, d, t))
            elif using_cache:
                _copy_file(cached, target, on_progress=lambda d, t: set_progress(target, d, t))
            else:
                downloaded = False
                if aria2_bin and estimate >= 0.1:
                    try:
                        _aria2_download(
                            aria2_bin, repo, name, target,
                            connections=16 if estimate >= 1.0 else 8,
                            on_progress=lambda d, t: set_progress(target, d, t),
                        )
                        downloaded = True
                    except urllib.error.HTTPError as exc:
                        if exc.code == 401:
                            raise RuntimeError("HF_TOKEN 无效或已过期，请在表单重填或填 __CLEAR__ 清除旧令牌") from exc
                        if exc.code in (403, 404):
                            raise
                    except Exception:
                        with lock:
                            rows[target].update(done=0, bars={})
                if not downloaded:
                    download_with_hf(repo, name, target, stage)
                    (target.parent / f".h3-dl-{target.name}").unlink(missing_ok=True)
                    (target.parent / f".h3-dl-{target.name}.aria2").unlink(missing_ok=True)
                if cached is not None and not cached.is_file():
                    actual = target.stat().st_size
                    with lock:
                        rows[target].update(status="写回 Drive", done=actual, total=actual)
                    _copy_file(target, cached)
            actual = target.stat().st_size
        except Exception as exc:
            with lock:
                rows[target]["status"] = "失败"
            raise RuntimeError(f"{target.name} 失败：{exc}") from exc
        finally:
            if acquired_sem:
                large_sem.release()
        with lock:
            rows[target].update(status=result, done=actual, total=actual)

    errors = []
    work = [*missing, *backfills]
    large_work = [item for item in work if item[3] >= 1.0 and item[2] in missing_targets]
    small_work = [item for item in work if item not in large_work]
    ordered = [large_work[0], *small_work, *large_work[1:]] if large_work else small_work
    hf_logger.addFilter(unauth_filter)
    http_logger.addFilter(unauth_filter)
    try:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message=".*unauthenticated requests.*")
            with ThreadPoolExecutor(max_workers=3) as pool:
                pending = {pool.submit(acquire, item) for item in ordered}
                while pending:
                    finished, pending = wait(pending, timeout=0.4, return_when="FIRST_COMPLETED")
                    for future in finished:
                        try:
                            future.result()
                        except Exception as exc:
                            errors.append(exc)
                    report()
        if errors:
            print()
            raise RuntimeError("；".join(str(err) for err in errors))
    finally:
        hf_logger.removeFilter(unauth_filter)
        http_logger.removeFilter(unauth_filter)
        if missing:
            shutil.rmtree("/content/hf", ignore_errors=True)
    report(final=True)


def _base_assets(model_preset: str) -> tuple[list, Path, dict]:
    info = MODEL_PRESETS[model_preset]
    model_dir = COMFY_DIR / "models"
    common_repo = "Comfy-Org/MiniMax-H3"
    selected = model_dir / "diffusion_models" / Path(info["file"]).name
    assets = [(info["repo"], info["file"], selected, info["size_gb"])]
    assets += [(common_repo, name, model_dir / name, size) for name, size in [
        ("text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", 14.62),
        ("vae/minimax_h3_video_vae_fp16.safetensors", 4.85),
        ("vae/minimax_h3_audio_vae_fp32.safetensors", 0.57),
    ]]
    return assets, selected, info


def _toy_assets(model_preset: str):
    assets, selected, info = _base_assets(model_preset)
    model_dir = COMFY_DIR / "models"
    mirror = "dseditor/minimax-h3-studio-assets"
    assets.append(("Comfy-Org/MiniMax-H3", "loras/pika_h3_flex_ref2va_v1_bf16.safetensors",
                   model_dir / "loras/pika_h3_flex_ref2va_v1_bf16.safetensors", 1.83))
    assets += [(mirror, name, model_dir / name, size) for name, size in [
        ("loras/MysticXXX_MMH3-V2.safetensors", 0.17),
        ("loras/H3_Combat_V2.safetensors", 0.15),
        ("loras/Motion_Repair.safetensors", 0.15),
        ("loras/H3_SPEED_slider.safetensors", 0.15),
        ("semantic_bridge/t8_compat/BUNNY_H3_ActionLogic_Bridge_V1_T8_Compat.safetensors", 0.03),
        ("latent_upscale_models/minimax_h3_latent_upscaler_3d_fp16_V2.safetensors", 0.65),
    ]]
    assets.append((mirror, REWRITER_FILE, model_dir / REWRITER_FILE, 6.85))
    assets += [("PrunaAI/P-H3-Image-Comfy", name, model_dir / name, size) for name, size in PH3_ASSETS]
    for name in ("VIDEO_PROMPT_WRITING_GUIDE_ref_en.md", "VIDEO_PROMPT_WRITING_GUIDE_base_en.md"):
        assets.append(("MiniMaxAI/MiniMax-H3", "docs/" + name, TOYBOX_DIR / "guides" / name, 0.0))
    return assets, selected, info


# ------------------------------------------------------------------ Toybox entrypoints

def deploy_toybox(
    *,
    model_preset: str,
    hf_token: str = "",
    save_to_drive: bool = True,
    use_drive_cache: bool = False,
    clean_other_models: bool = False,
    **_ignored,
) -> None:
    _require_gpu()
    data_dir, drive_ok = _resolve_data_dir(save_to_drive)
    token_store = (data_dir / "secrets.json") if drive_ok else None

    repos = [
        ("https://github.com/Comfy-Org/ComfyUI.git", COMFY_DIR),
        ("https://github.com/T8mars/comfyui-minimax-h3-audio-T8", COMFY_DIR / "custom_nodes/minimax-h3-audio-t8"),
        ("https://github.com/facok/comfyui-SelfLift", COMFY_DIR / "custom_nodes/comfyui-SelfLift"),
        # 1.0.0 dropped frame-based chaining (vae/context_frames) and pinned hold required by SelfLiftH3Sampler
        ("https://github.com/NikoDemon80/ComfyUI-H3-Motion-Context", COMFY_DIR / "custom_nodes/ComfyUI-H3-Motion-Context", "v0.9.3"),
        ("https://github.com/T8mars/comfyui-minimax-h3-prompt-enhancer-T8", Path("/content/t8-enhancer")),
    ]

    def req_fn() -> list[Path]:
        paths = [COMFY_DIR / "requirements.txt"]
        paths.extend(repo[1] / "requirements.txt" for repo in repos[1:4]
                     if (repo[1] / "requirements.txt").is_file())
        manager = COMFY_DIR / "manager_requirements.txt"
        if manager.is_file():
            paths.append(manager)
        return paths

    _install_env(
        repos, req_fn,
        update=True, reuse_env=True, hf_token=hf_token, token_store=token_store, allow_drive_read=save_to_drive,
    )
    _install_userdata_slash_fix()

    assets, selected, info = _toy_assets(model_preset)
    missing = _disk_check(assets, selected, clean_other_models)
    cache = (_ensure_drive() / "H3_models") if use_drive_cache else None
    if cache is not None:
        cache.mkdir(parents=True, exist_ok=True)
    _download_assets(assets, missing, cache)
    STATE.selected_unet, STATE.selected_steps = selected.name, info["steps"]

    _stop_proc("toybox")
    _stop_proc("server")

    output_root = COMFY_DIR / "output"
    (output_root / "H3Toybox").mkdir(parents=True, exist_ok=True)
    if drive_ok:
        (data_dir / "output" / "H3Toybox").mkdir(parents=True, exist_ok=True)

    hw = _hw_profile()
    comfy_args = ["--output-directory", str(output_root), "--enable-cors-header", "--enable-compress-response-body"]
    if _ensure_manager_config():
        comfy_args.append("--enable-manager")
    _, accel_labels = _start_comfy(COMFY_DIR, comfy_args, hw)
    large_vram = hw["vram_gib"] >= 64
    large_ram = hw["ram_gib"] >= 72
    if large_vram:
        accel_labels.append("模型常驻")
    elif large_ram:
        accel_labels.append("内存常驻缓存")

    (COMFY_DIR / "input").mkdir(exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = data_dir / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
    cfg.update({
        "comfy_url": "http://127.0.0.1:8188",
        "comfy_input_dir": str(COMFY_DIR / "input"),
        "comfy_output_dir": str(output_root),
        "skills_dir": "/content/t8-enhancer/directional_skills",
        "free_after_rewrite": not large_ram,
        "keep_upscaler_loaded": large_vram,
    })
    cfg.pop("guides", None)

    models = COMFY_DIR / "models"
    model_dir = models / "diffusion_models"
    installed = {p.name for p in model_dir.glob("*.safetensors") if p.is_file()}
    accel_map = {Path(m["file"]).name: m["accelerated"] for m in MODEL_PRESETS.values()}
    preferred = (STATE.selected_unet, cfg.get("unet"), *accel_map, *sorted(installed))
    active = next((n for n in preferred if n in installed), None)
    if active is None:
        raise RuntimeError("未找到扩散模型，请重跑 ①")
    accelerated = accel_map.get(active, "turbo" in active.lower())
    step_key = "steps" if accelerated else "steps_unaccelerated"
    defaults = {"fast": [8, 4], "normal": [8, 2]} if accelerated else {"fast": [20, 10], "normal": [24, 12]}
    step_settings = {**defaults, **(cfg.get(step_key) or {})}
    fast, normal = step_settings["fast"][0], step_settings["normal"][0]

    cfg["unet"] = active
    agent = cfg.get("agent") or {}
    cfg["agent"] = dict(agent, provider=agent.get("provider", "gemini"))
    cfg["image"] = dict(cfg.get("image") or {}, engine="ph3")
    cfg["image"].pop("installed", None)
    ph3 = cfg["image"].get("ph3") or {}
    if ph3.get("unet"):
        ph3_model = Path(ph3["unet"].replace("\\", "/"))
        if ph3_model.is_absolute() or ".." in ph3_model.parts or not (model_dir / ph3_model).is_file():
            ph3["unet"] = ""
    cfg["image"]["ph3"] = ph3

    with tempfile.TemporaryDirectory(dir=data_dir, prefix=".config-") as staging:
        staged = Path(staging) / cfg_path.name
        staged.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
        staged.replace(cfg_path)

    secrets = data_dir / "secrets.json"
    env = dict(os.environ, H3TOYBOX_PORT="8190", H3TOYBOX_DATA=str(data_dir), H3TOYBOX_SECRETS=str(secrets))
    gpu = hw["gpu_name"].upper()
    if re.search(r"\bL4\b", gpu):
        env["H3TOYBOX_GPU_PROFILE"] = "l4"
    elif "A100" in gpu or "H100" in gpu or hw["vram_gib"] >= 64:
        env["H3TOYBOX_GPU_PROFILE"] = "a100"

    toybox = _popen([sys.executable, "server.py"], cwd=TOYBOX_DIR, env=env, log_path="/content/toybox.log")
    STATE.procs["toybox"] = toybox
    _wait_http("http://127.0.0.1:8190/api/config", "H3 Toybox", "/content/toybox.log", proc=toybox, tries=60)

    rw_provider = (cfg.get("rewriter") or {}).get("provider", "local")
    print(f"[启动完成] 版本 {NOTEBOOK_VERSION} | 主模型 {active} ({fast}/{normal} 步)")
    print(f"           P-H3 生图：已启用 | 改写模型：{rw_provider} | 数据目录：{data_dir}")
    print(f"           硬件加速：{' / '.join(accel_labels) or '标准模式'}")
    print("           ComfyUI（8188）已就绪，运行 ②-b 打开。")
    from google.colab import output
    output.serve_kernel_port_as_window(8190, anchor_text="打开 H3 Toybox")


def reopen_toybox() -> None:
    if not _online("http://127.0.0.1:8190/api/config"):
        raise RuntimeError("H3 Toybox 端口 8190 未启动，请先运行 ①")
    print("[运行中] H3 Toybox (端口 8190)，未重启服务。")
    from google.colab import output
    output.serve_kernel_port_as_window(8190, anchor_text="重新打开 H3 Toybox")


# ------------------------------------------------------------------ ComfyUI & Digital Human

def setup_comfy(hf_token: str = "") -> None:
    lh = COMFY_DIR / "custom_nodes/ComfyUI-ListHelper"
    repos = [
        ("https://github.com/Comfy-Org/ComfyUI.git", COMFY_DIR),
        ("https://github.com/dseditor/ComfyUI-ListHelper.git", lh),
    ]

    def reqs():
        paths = [COMFY_DIR / "requirements.txt", lh / "requirements.txt"]
        manager = COMFY_DIR / "manager_requirements.txt"
        if manager.is_file():
            paths.append(manager)
        return paths

    _install_env(repos, reqs, update=False, reuse_env=False, hf_token=hf_token)
    _install_userdata_slash_fix()


def _sync_digital_workflow() -> None:
    wf_path = COMFY_DIR / "user/default/workflows/H3_digital_human.json"
    if wf_path.is_file() and STATE.selected_unet:
        workflow = json.loads(wf_path.read_text(encoding="utf-8"))
        nodes = {node["id"]: node for node in workflow["nodes"]}
        for node_id, index, name, value in [(1, 0, "unet_name", STATE.selected_unet), (54, 2, "steps", STATE.selected_steps)]:
            node = nodes[node_id]
            node["widgets_values"][index] = value
            if "widgets_values_named" in node:
                node["widgets_values_named"][name] = value
        text = json.dumps(workflow, ensure_ascii=False, indent=2)
        wf_path.write_text(text, encoding="utf-8")
        Path("/content/H3_digital_human.json").write_text(text, encoding="utf-8")


def launch_comfy() -> None:
    if not (COMFY_DIR / "main.py").is_file():
        raise RuntimeError("未找到 ComfyUI，请先运行 ①")
    _stop_proc("server")
    ui_wf = (REPO_DIR / "workflows/H3_digital_human.json").read_text(encoding="utf-8")
    wf_dir = COMFY_DIR / "user/default/workflows"
    wf_dir.mkdir(parents=True, exist_ok=True)
    (wf_dir / "H3_digital_human.json").write_text(ui_wf, encoding="utf-8")
    Path("/content/H3_digital_human.json").write_text(ui_wf, encoding="utf-8")
    _sync_digital_workflow()
    comfy_args = ["--enable-cors-header", "--enable-compress-response-body"]
    if _ensure_manager_config():
        comfy_args.append("--enable-manager")
    _, labels = _start_comfy(COMFY_DIR, comfy_args, _hw_profile())
    print(f"[ComfyUI 已启动] 端口 8188 | 加速：{' / '.join(labels) or '标准模式'}")


def open_comfy(download_workflow: bool = False) -> None:
    if not _online("http://127.0.0.1:8188/system_stats"):
        raise RuntimeError("ComfyUI 端口 8188 不可达，请先运行启动步骤")
    from google.colab import output
    output.serve_kernel_port_as_window(8188, anchor_text="打开 ComfyUI")
    if download_workflow:
        from google.colab import files
        files.download("/content/H3_digital_human.json")


def download_comfy_models(
    model_preset: str,
    *,
    use_drive_cache: bool = False,
    clean_other_models: bool = False,
) -> None:
    assets, selected, info = _base_assets(model_preset)
    missing = _disk_check(assets, selected, clean_other_models)
    cache = (_ensure_drive() / "H3_models") if use_drive_cache else None
    if cache is not None:
        cache.mkdir(parents=True, exist_ok=True)
    _download_assets(assets, missing, cache)
    STATE.selected_unet, STATE.selected_steps = selected.name, info["steps"]
    _sync_digital_workflow()


def start_tunnel(port: int, endpoint: str, service_name: str, start_step: str) -> None:
    target_url = f"http://127.0.0.1:{port}"
    if not _online(target_url + endpoint):
        raise RuntimeError(f"{service_name} 端口 {port} 不可达，请先运行 {start_step}")
    cloudflared = Path("/content/cloudflared")
    if not cloudflared.is_file():
        with tempfile.TemporaryDirectory(dir=cloudflared.parent) as temp:
            binary = Path(temp) / cloudflared.name
            subprocess.run(
                ["wget", "-q", "-O", str(binary),
                 "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"],
                check=True,
            )
            binary.chmod(0o755)
            binary.replace(cloudflared)
    proc_key = f"tunnel_{port}"
    _stop_proc(proc_key, timeout=10)
    log = f"/content/cloudflared_{port}.log"
    tun = _popen([str(cloudflared), "tunnel", "--no-autoupdate", "--url", target_url], log_path=log)
    STATE.procs[proc_key] = tun
    match = None
    for _ in range(60):
        if tun.poll() is not None:
            break
        match = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", _tail(log))
        if match:
            break
        time.sleep(1)
    if not match:
        _stop_proc(proc_key, timeout=5)
        raise RuntimeError(f"Cloudflare 隧道未返回网址：\n{_tail(log, 1600)}")
    url = match.group(0)
    print(f"[备用隧道] {service_name}：{url}（无密码，请勿外传）")
    try:
        from IPython.display import HTML, display
        display(HTML(f'<a href="{url}" target="_blank" rel="noopener noreferrer">打开 {service_name} ({url})</a>'))
    except Exception:
        pass


def open_tunnel(service: str = "H3 Toybox (8190)") -> None:
    services = {
        "H3 Toybox (8190)": (8190, "/api/config", "H3 Toybox"),
        "ComfyUI (8188)": (8188, "/system_stats", "ComfyUI"),
    }
    target = services.get(service)
    if target is None:
        raise ValueError(f"未知的隧道服务：{service!r}，请选择 {' 或 '.join(services)}")
    start_tunnel(*target, "①")


def diagnose(check_toybox: bool = True) -> None:
    services = [("ComfyUI", 8188, "/system_stats", "server", "/content/comfyui.log")]
    if check_toybox:
        services.append(("H3 Toybox", 8190, "/api/config", "toybox", "/content/toybox.log"))
    for name, port, endpoint, key, _ in services:
        proc = STATE.procs.get(key)
        pstate = "未记录" if proc is None else ("运行中" if proc.poll() is None else f"退出({proc.returncode})")
        online = "在线" if _online(f"http://127.0.0.1:{port}{endpoint}") else "离线"
        print(f"- {name}: 进程 {pstate} / 端口 {port} {online}")
    gpu = "未检测到 GPU"
    if shutil.which("nvidia-smi"):
        res = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.used,memory.total", "--format=csv,noheader"],
            capture_output=True, text=True,
        )
        gpu = res.stdout.strip() or gpu
    mem = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines() if ":" in line)
    print(f"- GPU 显存: {gpu}")
    print(f"- 可用内存: {int(mem['MemAvailable'].split()[0]) / 2**20:.1f} GiB | "
          f"磁盘剩余: {shutil.disk_usage('/content').free / 2**30:.1f} GiB")
    keys = ("error", "traceback", "out of memory", "import failed", "prompt executed", "fallback")
    for name, _, _, _, log in services:
        tail = _tail(log, 12000)
        lines = [line for line in tail.splitlines() if any(k in line.lower() for k in keys)]
        print(f"\n=== {name} 日志 ===\n" + ("\n".join(lines) or tail)[-2000:])


# ------------------------------------------------------------------ Digital Human cells

def digital_upload() -> None:
    from google.colab import files
    from IPython.display import Image as _H3Image, display
    from PIL import Image, UnidentifiedImageError

    uploads = files.upload()
    if not uploads:
        print("已取消上传。")
        return
    filename, data = next(iter(uploads.items()))
    try:
        with Image.open(BytesIO(data)) as image:
            width, height = image.size
            image.thumbnail((320, 320))
            thumb = BytesIO()
            image.convert("RGB").save(thumb, format="PNG")
    except (UnidentifiedImageError, OSError) as exc:
        raise RuntimeError("无法读取照片，请选择有效图片文件") from exc
    target = COMFY_DIR / "input" / Path(filename).name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    STATE.image_info = {"name": target.name, "width": width, "height": height, "ratio": width / height}
    print(f"[已上传] {target.name} ({width}×{height}, {width / height:.2f}:1)")
    display(_H3Image(data=thumb.getvalue(), format="png"))


def digital_prompt() -> None:
    import ipywidgets as W
    from IPython.display import display

    api_wf = json.loads((REPO_DIR / "workflows/H3_digital_human_api.json").read_text(encoding="utf-8"))
    sample_prompt = api_wf["7"]["inputs"].get("prompt", "")
    prev = STATE.prompt_widgets["prompt"].value if STATE.prompt_widgets else sample_prompt
    prompt_box = W.Textarea(value=prev, placeholder="粘贴英文提示词，台词保留原文",
                            layout=W.Layout(width="100%", height="240px"))
    dur_box = W.IntSlider(value=10, min=5, max=15, description="时长(秒)")
    mp_box = W.FloatText(value=0.4, description="百万像素")
    seed_box = W.IntText(value=-1, description="随机种子")
    steps_box = W.IntSlider(value=STATE.selected_steps or 6, min=4, max=30, description="采样步数")
    info_line = W.HTML()

    def update(_=None):
        pic = STATE.image_info
        words = len(re.findall(r"(?<![\w])[A-Za-z]+(?:['’-][A-Za-z]+)*(?![\w])", prompt_box.value))
        res_txt = ""
        if 0 < mp_box.value < math.inf:
            ratio = pic["ratio"] if pic else 2 / 3
            area = mp_box.value * 1_000_000
            w = max(32, 32 * round((area * ratio) ** 0.5 / 32))
            h = max(32, 32 * round((area / ratio) ** 0.5 / 32))
            res_txt = f" | 约 {w}×{h}"
        photo = f"{pic['name']} ({pic['width']}×{pic['height']})" if pic else "尚未上传照片"
        info_line.value = f"照片：{photo} | 英文词数：{words}（建议 350–500）{res_txt}"

    restore = W.Button(description="恢复示例")
    clear = W.Button(description="清空")
    sync = W.Button(description="同步推荐步数")
    restore.on_click(lambda _: setattr(prompt_box, "value", sample_prompt))
    clear.on_click(lambda _: setattr(prompt_box, "value", ""))
    sync.on_click(lambda _: setattr(steps_box, "value", STATE.selected_steps or 6))
    prompt_box.observe(update, names="value")
    mp_box.observe(update, names="value")
    update()

    STATE.prompt_widgets = {"prompt": prompt_box, "dur": dur_box, "mp": mp_box, "seed": seed_box, "steps": steps_box}
    display(W.VBox([info_line, W.HBox([restore, clear, sync]), prompt_box, dur_box, mp_box, seed_box, steps_box]))


def digital_generate(auto_download: bool = True):
    import ipywidgets as W
    from IPython.display import HTML, Video, display, update_display

    if STATE.video_task and not STATE.video_task.done():
        print("已有生成任务运行中，请等待结束或点击「停止生成」。")
        return STATE.video_task
    if not STATE.image_info or not STATE.prompt_widgets:
        raise RuntimeError("请先运行 ⑤ 上传照片，并运行 ⑥ 设置提示词")
    w = STATE.prompt_widgets
    prompt = w["prompt"].value.strip()
    if not prompt or not 0 < w["mp"].value < math.inf:
        raise RuntimeError("请输入提示词，并设置有效的百万像素")

    workflow = json.loads((REPO_DIR / "workflows/H3_digital_human_api.json").read_text(encoding="utf-8"))
    seed = w["seed"].value if w["seed"].value >= 0 else random.randint(0, 2**50)
    workflow["7"]["inputs"]["prompt"] = prompt
    workflow["5"]["inputs"]["image"] = STATE.image_info["name"]
    workflow["56"]["inputs"]["value"] = w["dur"].value
    workflow["61"]["inputs"]["megapixels"] = w["mp"].value
    workflow["54"]["inputs"].update(seed=seed, steps=w["steps"].value)
    if STATE.selected_unet:
        workflow["1"]["inputs"]["unet_name"] = STATE.selected_unet

    def comfy_json(endpoint, body=None):
        args = {} if body is None else {"data": json.dumps(body).encode(), "headers": {"Content-Type": "application/json"}}
        req = urllib.request.Request("http://127.0.0.1:8188" + endpoint, **args)
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = resp.read()
                return json.loads(data) if data else None
        except urllib.error.HTTPError as exc:
            with exc:
                msg = exc.read(2400).decode(errors="replace")
            raise RuntimeError(f"{endpoint} HTTP {exc.code}\n{msg}") from exc

    loop = asyncio.get_running_loop()
    status = W.HTML(value="提交任务…")
    stop = W.Button(description="停止生成", button_style="danger", disabled=True)
    playback_id = uuid4().hex
    started = time.monotonic()
    cancel_evt = asyncio.Event()

    async def req(ep, body=None):
        return await asyncio.to_thread(comfy_json, ep, body)

    async def watch():
        try:
            pid = (await req("/prompt", {"prompt": workflow}))["prompt_id"]
            stop.disabled = False
            while True:
                if cancel_evt.is_set():
                    await req("/queue", {"delete": [pid]})
                    await req("/interrupt", {"prompt_id": pid})
                    status.value = f"已停止（seed={seed}）"
                    return
                entry = (await req("/history/" + pid)).get(pid)
                if entry is not None:
                    break
                q = await req("/queue")
                pending = [item[1] for item in q.get("queue_pending", [])]
                running = [item[1] for item in q.get("queue_running", [])]
                stage = f"排队第 {pending.index(pid) + 1} 位" if pid in pending else ("执行中" if pid in running else "等待结果")
                status.value = f"[{stage}] 已用 {time.monotonic() - started:.1f}s | seed={seed}"
                try:
                    await asyncio.wait_for(cancel_evt.wait(), timeout=2)
                except asyncio.TimeoutError:
                    pass
            st = entry.get("status", {})
            msgs = dict(st.get("messages", []))
            if "execution_interrupted" in msgs:
                status.value = "任务已中断"
                return
            if st.get("status_str") == "error" or "execution_error" in msgs:
                info = msgs.get("execution_error", {})
                status.value = f"失败：{info.get('exception_message') or info.get('exception_type') or '请运行排错诊断'}"
                return
            videos = [f for out in entry.get("outputs", {}).values()
                      for k in ("images", "videos", "gifs") for f in out.get(k, [])
                      if f.get("type", "output") == "output" and f.get("filename", "").lower().endswith(".mp4")]
            if not videos:
                raise RuntimeError("ComfyUI 未返回 MP4 文件")
            root = (COMFY_DIR / "output").resolve()
            path = (root / videos[0].get("subfolder", "") / videos[0]["filename"]).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                raise RuntimeError("找不到输出视频文件")
            status.value = f"完成：{path.name}（用时 {time.monotonic() - started:.1f}s | seed={seed}）"
            update_display(Video(str(path), embed=True, width=640), display_id=playback_id)
            if auto_download:
                from google.colab import files
                files.download(str(path))
        except Exception as exc:
            status.value = f"失败：{exc}"
        finally:
            stop.disabled = True

    def on_stop(_):
        stop.disabled = True
        stop.description = "正在停止"
        loop.call_soon_threadsafe(cancel_evt.set)

    stop.on_click(on_stop)
    display(W.VBox([status, stop]))
    display(HTML(""), display_id=playback_id)
    STATE.video_task = loop.create_task(watch())
    return STATE.video_task
