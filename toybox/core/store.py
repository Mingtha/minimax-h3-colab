"""Persistent paths, JSON storage and configuration."""
import atexit
import copy
import json
import logging
import os
import shutil
import tempfile
import threading
import time
import urllib.parse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "static"
TEMPLATE_PATH = ROOT / "WF.json"
# Everything the user makes lives under DATA (Colab points it at Google Drive so a dropped runtime loses nothing).
DATA = Path(os.environ.get("H3TOYBOX_DATA") or ROOT)
LIBRARY = DATA / "library"
OUTPUTS = DATA / "outputs"
CONFIG_PATH = DATA / "config.json"
UI_PREFS_PATH = DATA / "ui_prefs.json"
JOBS_PATH = DATA / "jobs.json"
FOLDERS_PATH = LIBRARY / "folders.json"
STATS_PATH = DATA / "stats.json"
# API keys are kept apart from the settings, so settings can sync to Drive while keys stay local.
SECRETS_PATH = Path(os.environ.get("H3TOYBOX_SECRETS") or DATA / "secrets.json")


def _detect_local_cache():
    explicit = (os.environ.get("H3TOYBOX_LOCAL_CACHE") or "").strip()
    if explicit:
        return Path(explicit)
    if str(DATA.absolute()).startswith("/content/drive/"):
        return Path("/content/h3toybox_cache")
    return None


# When DATA lives on Google Drive FUSE, mirror hot media/writes on local SSD and flush to Drive in the background.
LOCAL_CACHE = _detect_local_cache()
LOCAL_LIBRARY = (LOCAL_CACHE / "library") if LOCAL_CACHE else None
LOCAL_OUTPUTS = (LOCAL_CACHE / "outputs") if LOCAL_CACHE else None
DRIVE_OUTPUT_DIR = (DATA / "output") if LOCAL_CACHE else None
PORT = int(os.environ.get("H3TOYBOX_PORT", 8190))
FPS = 24
JOIN_CRF = "14"
SPARSE_ATTENTION_MODES = ("fast", "on", "off")
REF_IMAGE_SIZE_MODES = ("match", "max")

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".avi"}
AUDIO_EXT = {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac"}

DEFAULT_CONFIG = {
    "config_version": 2,
    "unet": "Sulphur3_10ErosMax_SingularityV2_TriPRISM_TurboFusion_realism_int8_convrot.safetensors",
    "comfy_url": "http://127.0.0.1:8188",
    "comfy_input_dir": "",
    "comfy_output_dir": "",
    "guides": {
        "ref": str(ROOT / "guides" / "VIDEO_PROMPT_WRITING_GUIDE_ref_en.md"),
        "base": str(ROOT / "guides" / "VIDEO_PROMPT_WRITING_GUIDE_base_en.md"),
    },
    "skills_dir": "",
    "rewriter": {
        "model": "minimax_h3_rewriter_ref2va_qwen3.5_9b_w4a8.safetensors",
        "thinking": False,
        "mtp": "auto",
        "max_length": 8192,
        "temperature": 0.7,
        "top_p": 0.8,
        "top_k": 20,
        "image_side": 768,
        "video_frames": 8,
        # local = the quantized H3 rewriter inside ComfyUI; gemini / openai = remote endpoints
        "provider": "local",
        "gemini": {"api_key": "", "model": "gemini-3.8-flash"},
        "openai": {"base_url": "", "api_key": "", "model": ""},
    },
    # Sulphur-3 TurboFusion is an 8-step distilled model:
    # fast = 4 low + 4 high + Sol-Attn (~53s, sharp); normal = 2 low + 6 high + full attention (~85s, sharpest).
    "steps": {"normal": [8, 2], "fast": [8, 4]},
    "steps_unaccelerated": {"normal": [24, 12], "fast": [20, 10]},
    "sparse_attention": "fast",
    "ref_image_size": "match",
    "tst": False,
    "keep_upscaler_loaded": False,
    # LoRA node ids in WF.json. "drama" LoRAs always apply; "action" LoRAs apply only
    # when motion intensity is on, with strength = template strength * multiplier.
    # Node 53 (pika_h3_flex_ref2va) is disabled by default because Sulphur-3 TurboFusion already
    # merges Singularity V2 (ref2va) + Realism 1.5; stacking 53 causes haze/softness.
    "loras": {
        "drama": [],
        "action": ["342", "344", "343"],
        "disabled": ["53", "400"],
    },
    "intensity_multipliers": {"low": 0.6, "mid": 1.0, "high": 1.3},
    # extension (H3 Motion Context): frames of the source tail pinned into the new clip
    "extend": {
        "context_length": "22",
        "audio_context_length": 18,
        "tail_seconds": 3.0,
        "hold": "pinned",
        "geiru_drop": False,
        "sound_release": 12,
    },
    # Colab: unload the 9B rewriter right after it answers, so it never sits in RAM next to the H3 models
    "free_after_rewrite": False,
    # 🤖 短片 Agent: the planner that turns refs + one instruction into a segment contract.
    # openai = any OpenAI-compatible server (the local MoE on llama.cpp by default);
    # gemini = Google API, key read from key_file at call time (never copied into config or the browser)
    "agent": {
        "provider": "openai",
        "base_url": "http://127.0.0.1:8080/v1",
        "model": "qwen36-35b-a3b",
        "gemini_model": "gemini-3.5-flash-lite",
        "gemini_key_file": "",
        "temperature": 0.6,
        "max_seconds": 120,
    },
    # 🖼 图片 tab: Qwen-Image 2.1 with ComfyUI's own template wiring (TextEncodeQwenImage21 + KSampler, cfg 1)
    "image": {
        # qwen = Qwen-Image 2.1 (desktop); ph3 = P-H3-Image, a LoRA on the H3 model (Colab: +10 GB instead of +20 GB)
        "engine": "qwen",
        "ph3": {
            "unet": "",
            "lora": "p-h3-image_lora_bf16.safetensors",
            "clip": "p-h3-image_text_encoder_int8_convrot.safetensors",
            "vae": "p-h3-image_vae_int8_convrot.safetensors",
            "sigmas": "1.0, 0.984753, 0.967905, 0.951688, 0.925372, 0.881923, 0.810083, 0.528718, 0.0",
            "spec": str(ROOT / "guides" / "p_h3_image_spec.txt"),
        },
        "unet": "qwen_image_2.1_int8_convrot.safetensors",
        "clip": "qwen3vl_8b_int8_convrot.safetensors",
        "vae": "qwen_image_2.1_vae_bf16.safetensors",
        "steps": 25,
        "cfg": 1.0,
        "spec_t2i": str(ROOT / "guides" / "qwen_image_2.1_t2i_spec.txt"),
        "spec_edit": str(ROOT / "guides" / "qwen_image_2.1_edit_spec.txt"),
    },
}


AGENT_PATH = DATA / "agent_runs.json"


REF_WORK = 1664 * 928 * 124
DEFAULT_STATS = {
    "l4": {"pre": 22.0, "low_step": 14.0, "high_step": 32.0, "transition": 4.0, "post": 28.0,
           "rewrite": 25.0, "runs": 0},
    "a100": {"pre": 8.0, "low_step": 4.5, "high_step": 11.5, "transition": 2.0, "post": 16.0,
             "rewrite": 18.0, "runs": 0},
}.get(
    os.environ.get("H3TOYBOX_GPU_PROFILE", "").lower(),
    {"pre": 12.0, "low_step": 3.4, "high_step": 8.9, "transition": 1.6, "post": 16.0,
     "rewrite": 25.0, "runs": 0},
)


STATS_LOCK = threading.Lock()


_JSON_CACHE = {}
_PATH_KEYS = {}
_PATH_LOCKS = {}
_CACHE_LOCK = threading.Lock()
_CACHE_GENERATION = 0
_CONFIG_LOCK = threading.RLock()
_UI_PREFS_LOCK = threading.Lock()
_UI_PREF_TYPES = {
    "aspect": str, "resolution": str, "intensity": str, "imageSize": str,
    "top": str, "videoMode": str, "agentPlanner": str, "skill": str,
    "seconds": int, "agentSeconds": int,
    "fastMode": bool, "useRewrite": bool,
}
_MISSING = object()
_UNCACHED = object()


def _path_key(path):
    # Reuse the resolved key on warm reads, including when DATA is on Drive.
    absolute = Path(path).absolute()
    with _CACHE_LOCK:
        key = _PATH_KEYS.get(absolute)
    if key is None:
        key = absolute.resolve()
        with _CACHE_LOCK:
            key = _PATH_KEYS.setdefault(absolute, key)
    return key


def _path_lock(key):
    with _CACHE_LOCK:
        return _PATH_LOCKS.setdefault(key, threading.Lock())


def load_json(path, default):
    key = _path_key(path)
    with _CACHE_LOCK:
        value = _JSON_CACHE.get(key, _UNCACHED)
    if value is not _UNCACHED:
        return copy.deepcopy(default if value is _MISSING else value)
    with _path_lock(key):
        with _CACHE_LOCK:
            value = _JSON_CACHE.get(key, _UNCACHED)
            generation = _CACHE_GENERATION
        if value is _UNCACHED:
            try:
                value = json.loads(key.read_text(encoding="utf-8"))
            except FileNotFoundError:
                value = _MISSING
            with _CACHE_LOCK:
                if generation == _CACHE_GENERATION:
                    _JSON_CACHE[key] = value
    return copy.deepcopy(default if value is _MISSING else value)


def _write_text_atomic(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=f".{path.stem}-", suffix=".tmp", mode="w", encoding="utf-8", delete=False,
        ) as stream:
            tmp = Path(stream.name)
            stream.write(payload)
        os.replace(tmp, path)
    except BaseException:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
        raise


def _is_under_data(key):
    data_key = _path_key(DATA)
    return key == data_key or data_key in key.parents


class _DriveSync:
    """Ordered, coalescing background writer for Google Drive FUSE paths."""

    def __init__(self):
        self._cond = threading.Condition()
        self._queue = deque()
        self._seq = 0
        self._pending_json = {}
        self._pending_ops = {}
        self._failed = {}
        self._inflight = 0
        self._synced = 0
        self._last_synced_at = None
        self._thread = None

    def _ensure_started(self):
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, daemon=True, name="toybox-drive-sync")
            self._thread.start()

    def enqueue_json(self, key, payload):
        with self._cond:
            self._failed.pop(key, None)
            self._seq += 1
            self._pending_json[key] = (self._seq, payload)
            # Always append a fresh sequence entry at the tail so JSON metadata never flushes ahead
            # of preceding media file copies; stale earlier queue entries for the same key are skipped.
            self._queue.append(("json", key, self._seq))
            self._ensure_started()
            self._cond.notify_all()

    def enqueue_copy(self, src, dest):
        src_p, dest_p = Path(src), Path(dest)
        with self._cond:
            self._failed.pop(dest_p, None)
            self._seq += 1
            self._pending_ops[dest_p] = (self._seq, "copy", src_p)
            self._queue.append(("op", dest_p, self._seq))
            self._ensure_started()
            self._cond.notify_all()

    def enqueue_unlink(self, dest):
        dest_p = Path(dest)
        with self._cond:
            self._failed.pop(dest_p, None)
            self._seq += 1
            self._pending_ops[dest_p] = (self._seq, "unlink", None)
            self._queue.append(("op", dest_p, self._seq))
            self._ensure_started()
            self._cond.notify_all()

    def status(self):
        if LOCAL_CACHE is None:
            return {"enabled": False, "state": "off", "pending": 0, "failed": 0, "synced": 0,
                    "last_synced_at": None, "last_error": ""}
        with self._cond:
            pending = len(self._pending_json) + len(self._pending_ops) + self._inflight
            failed = len(self._failed)
            last_error = next(reversed(self._failed.values()))[2] if failed else ""
            state = "syncing" if pending > 0 else "error" if failed > 0 else "synced"
            return {
                "enabled": True,
                "state": state,
                "pending": pending,
                "failed": failed,
                "synced": self._synced,
                "last_synced_at": self._last_synced_at,
                "last_error": last_error,
            }

    def retry_failed(self):
        with self._cond:
            items = list(self._failed.items())
            self._failed.clear()
            for target, (op_kind, arg, _) in items:
                self._seq += 1
                if op_kind == "json":
                    self._pending_json[target] = (self._seq, arg)
                    self._queue.append(("json", target, self._seq))
                else:
                    self._pending_ops[target] = (self._seq, op_kind, arg)
                    self._queue.append(("op", target, self._seq))
            if items:
                self._ensure_started()
                self._cond.notify_all()
        return self.status()

    def flush(self, timeout=30.0):
        deadline = None if timeout is None else (time.monotonic() + timeout)
        with self._cond:
            while self._pending_json or self._pending_ops or self._inflight:
                remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
                if remaining == 0.0:
                    return False
                self._cond.wait(remaining)
            return True

    def _run(self):
        while True:
            with self._cond:
                while not self._queue:
                    self._cond.wait()
                kind, target, seq = self._queue.popleft()
                if kind == "json":
                    entry = self._pending_json.get(target)
                    if entry is None or entry[0] != seq:
                        continue
                    self._pending_json.pop(target, None)
                    op = ("json", entry[1])
                else:
                    entry = self._pending_ops.get(target)
                    if entry is None or entry[0] != seq:
                        continue
                    self._pending_ops.pop(target, None)
                    op = (entry[1], entry[2])
                self._inflight += 1
            err = None
            try:
                if op[0] == "json":
                    _write_text_atomic(target, op[1])
                elif op[0] == "copy":
                    src_p = op[1]
                    if src_p.is_file():
                        atomic_copy_file(src_p, target)
                elif op[0] == "unlink":
                    target.unlink(missing_ok=True)
            except FileNotFoundError:
                pass
            except Exception as exc:
                err = f"{target.name}: {exc}"
                logging.exception("Background Drive sync failed for %s", target)
            finally:
                with self._cond:
                    self._inflight -= 1
                    if err is None:
                        self._synced += 1
                        self._last_synced_at = time.time()
                    elif target not in self._pending_json and target not in self._pending_ops:
                        self._failed[target] = (op[0], op[1], err)
                    if not self._pending_json and not self._pending_ops and self._inflight == 0:
                        self._cond.notify_all()


_DRIVE_SYNC = _DriveSync()
atexit.register(_DRIVE_SYNC.flush)


def drive_sync_status():
    return _DRIVE_SYNC.status()


def retry_failed_drive_sync():
    return _DRIVE_SYNC.retry_failed()


def flush_drive_sync(timeout=30.0):
    return _DRIVE_SYNC.flush(timeout=timeout)


def sync_file_to_drive(src, dest):
    if LOCAL_CACHE is not None:
        _DRIVE_SYNC.enqueue_copy(src, dest)
    else:
        atomic_copy_file(src, dest)


def unlink_on_drive(dest):
    if LOCAL_CACHE is not None:
        _DRIVE_SYNC.enqueue_unlink(dest)
    else:
        Path(dest).unlink(missing_ok=True)


def save_json(path, data, *, sync=False):
    path = Path(path)
    key = _path_key(path)
    snapshot = copy.deepcopy(data)
    payload = json.dumps(snapshot, ensure_ascii=False, indent=1)
    if LOCAL_CACHE is not None and not sync and _is_under_data(key):
        with _path_lock(key):
            with _CACHE_LOCK:
                _JSON_CACHE[key] = snapshot
            _DRIVE_SYNC.enqueue_json(key, payload)
        return
    if LOCAL_CACHE is not None and _is_under_data(key):
        _DRIVE_SYNC.flush()
    with _path_lock(key):
        _write_text_atomic(path, payload)
        with _CACHE_LOCK:
            _JSON_CACHE[key] = snapshot


def invalidate_cache(path=None):
    """Discard cached JSON so the next read observes external changes."""
    global _CACHE_GENERATION
    if LOCAL_CACHE is not None:
        _DRIVE_SYNC.flush()
    if path is None:
        with _CACHE_LOCK:
            _JSON_CACHE.clear()
            _CACHE_GENERATION += 1
        return
    key = _path_key(path)
    with _path_lock(key), _CACHE_LOCK:
        _JSON_CACHE.pop(key, None)


def _sanitize_ui_prefs(data):
    if not isinstance(data, dict):
        return {}
    return {key: data[key] for key, expected in _UI_PREF_TYPES.items() if type(data.get(key)) is expected}


def _read_ui_prefs():
    try:
        return _sanitize_ui_prefs(load_json(UI_PREFS_PATH, {}))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {}


def load_ui_prefs():
    with _UI_PREFS_LOCK:
        return _read_ui_prefs()


def save_ui_prefs(data):
    if not isinstance(data, dict):
        raise ValueError("界面偏好必须是对象")
    prefs = _sanitize_ui_prefs(data)
    with _UI_PREFS_LOCK:
        merged = _read_ui_prefs()
        merged.update(prefs)
        UI_PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
        save_json(UI_PREFS_PATH, merged)
        return merged


def deep_merge(base, extra):
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            deep_merge(base[k], v)
        else:
            base[k] = v
    return base


API_KEYS = (("rewriter", "gemini"), ("rewriter", "openai"))


def _normalize_agent_max(cfg):
    agent = cfg.get("agent")
    if not isinstance(agent, dict):
        agent = cfg["agent"] = copy.deepcopy(DEFAULT_CONFIG["agent"])
    default = DEFAULT_CONFIG["agent"]["max_seconds"]
    value = agent.get("max_seconds", default)
    try:
        seconds = default if isinstance(value, bool) else int(value)
    except (TypeError, ValueError, OverflowError):
        seconds = default
    agent["max_seconds"] = max(30, min(180, seconds))


_CONFIG_ENUMS = {
    "sparse_attention": (SPARSE_ATTENTION_MODES, "fast"),
    "ref_image_size": (REF_IMAGE_SIZE_MODES, "match"),
}


def _normalize_config(cfg):
    _normalize_agent_max(cfg)
    for key, (allowed, default) in _CONFIG_ENUMS.items():
        if cfg.get(key) not in allowed:
            cfg[key] = default
    raw_version = cfg.get("config_version")
    try:
        version = 0 if isinstance(raw_version, bool) or raw_version is None else int(raw_version)
    except (TypeError, ValueError):
        version = 0
    loras = cfg.get("loras")
    if isinstance(loras, dict):
        for g in ("drama", "action", "disabled"):
            if isinstance(loras.get(g), list):
                loras[g] = [nid for nid in loras[g] if nid != "404"]
    if version < 2:
        if isinstance(loras, dict):
            drama = loras.setdefault("drama", [])
            disabled = loras.setdefault("disabled", [])
            for nid in ("53", "400"):
                if isinstance(drama, list) and nid in drama:
                    drama.remove(nid)
                    if isinstance(disabled, list) and nid not in disabled:
                        disabled.append(nid)
        cfg["tst"] = False
        steps = cfg.get("steps")
        if isinstance(steps, dict) and steps.get("normal") in ([12, 6], [8, 4]):
            steps["normal"] = [8, 2]
        cfg["config_version"] = 2
    else:
        cfg["tst"] = bool(cfg.get("tst", False))
        cfg["config_version"] = version


def load_config():
    with _CONFIG_LOCK:
        saved = load_json(CONFIG_PATH, {})
        cfg = deep_merge(copy.deepcopy(DEFAULT_CONFIG), saved)
        if isinstance(saved, dict) and saved and "config_version" not in saved:
            cfg["config_version"] = 0
        _normalize_config(cfg)
        secrets = load_json(SECRETS_PATH, {})
        for a, b in API_KEYS:
            if secrets.get(b):
                cfg[a][b]["api_key"] = secrets[b]
        return cfg


def public_config(cfg):
    """Config for the browser: API keys are never sent back, only whether one is stored."""
    out = copy.deepcopy(cfg)
    for a, b in API_KEYS:
        sect = out[a][b]
        sect["has_key"] = bool(sect.get("api_key"))
        sect["api_key"] = ""
    return out


def save_config(new):
    """An empty api_key from the form keeps the stored key; "__CLEAR__" removes it."""
    with _CONFIG_LOCK:
        old = load_config()
        new = {k: copy.deepcopy(new[k]) for k in DEFAULT_CONFIG if k in new}
        for a, b in API_KEYS:
            sect = new.get(a, {}).get(b)
            if isinstance(sect, dict):
                sect.pop("has_key", None)
                key = sect.get("api_key", "")
                sect["api_key"] = "" if key == "__CLEAR__" else key.strip() or old[a][b].get("api_key", "")
        existing = load_json(SECRETS_PATH, {})
        secrets = existing if isinstance(existing, dict) else {}
        for a, b in API_KEYS:
            sect = new.get(a, {}).get(b)
            key = sect.pop("api_key", "") if isinstance(sect, dict) else old[a][b].get("api_key", "")
            if key:
                secrets[b] = key
            else:
                secrets.pop(b, None)
        stored = deep_merge(load_json(CONFIG_PATH, {}), new)
        stored["config_version"] = DEFAULT_CONFIG["config_version"]
        _normalize_config(stored)
        for a, b in API_KEYS:  # ensure API keys stay in secrets.json only
            stored.get(a, {}).get(b, {}).pop("api_key", None)
        save_json(CONFIG_PATH, stored, sync=True)
        if secrets or SECRETS_PATH.exists():
            SECRETS_PATH.parent.mkdir(parents=True, exist_ok=True)
            save_json(SECRETS_PATH, secrets, sync=True)


def comfy_input_dir(cfg, required=False):
    value = cfg.get("comfy_input_dir")
    if value and Path(value).is_dir():
        return Path(value)
    if required:
        raise ValueError("找不到 ComfyUI 输入目录，请在 config.json 中将 comfy_input_dir 设为实际的 input 目录")
    return None


def comfy_output_dir(cfg):
    value = (cfg.get("comfy_output_dir") or "").strip()
    if value:
        path = Path(value)
        return path if path.is_dir() else None
    if DATA != ROOT:
        fallback = DATA / "output"
        if fallback.is_dir():
            return fallback
    return None


def safe_local_file(base, *parts):
    clean = [str(p) for p in parts if p]
    if not clean:
        return None
    for part in clean:
        rel = Path(part)
        if rel.is_absolute() or ".." in rel.parts:
            return None
    base_resolved = base.resolve()
    candidate = base_resolved.joinpath(*clean)
    if any(path.is_symlink() for path in (candidate, *candidate.parents) if base_resolved in path.parents):
        return None
    parent_resolved = candidate.parent.resolve()
    if parent_resolved != base_resolved and base_resolved not in parent_resolved.parents:
        return None
    resolved = candidate.resolve()
    if base_resolved not in resolved.parents:
        return None
    return candidate


def local_comfy_output(cfg, fileinfo):
    if not isinstance(fileinfo, dict) or fileinfo.get("type", "output") != "output":
        return None
    subfolder = str(fileinfo.get("subfolder") or "")
    filename = str(fileinfo.get("filename") or "")
    for base in (comfy_output_dir(cfg), DRIVE_OUTPUT_DIR):
        if base is None or not base.is_dir():
            continue
        path = safe_local_file(base, subfolder, filename)
        if path is not None and path.is_file():
            return path
    return None


def sync_comfy_output_to_drive(cfg, fileinfo):
    """Archive a newly generated ComfyUI output from local SSD to Drive DATA/output asynchronously."""
    if DRIVE_OUTPUT_DIR is None or not isinstance(fileinfo, dict) or fileinfo.get("type", "output") != "output":
        return
    out_dir = comfy_output_dir(cfg)
    if out_dir is None or out_dir.resolve() == DRIVE_OUTPUT_DIR.resolve():
        return
    DRIVE_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    subfolder = str(fileinfo.get("subfolder") or "")
    filename = str(fileinfo.get("filename") or "")
    src = safe_local_file(out_dir, subfolder, filename)
    dest = safe_local_file(DRIVE_OUTPUT_DIR, subfolder, filename)
    if src is not None and dest is not None and src.is_file():
        sync_file_to_drive(src, dest)


def resolve_library_file(cfg, filename, *, cache_thumb=False):
    """Look up a library asset/thumbnail on local SSD first, falling back to Google Drive LIBRARY."""
    if not filename:
        return None
    if LOCAL_LIBRARY is not None:
        LOCAL_LIBRARY.mkdir(parents=True, exist_ok=True)
        cached = safe_local_file(LOCAL_LIBRARY, filename)
        if cached is not None and cached.is_file():
            return cached
    if cfg is not None and not str(filename).endswith("_thumb.jpg"):
        inp = comfy_input_dir(cfg)
        if inp is not None:
            comfy_copy = safe_local_file(inp, f"h3fe_{filename}")
            if comfy_copy is not None and comfy_copy.is_file():
                return comfy_copy
    drive_file = safe_local_file(LIBRARY, filename)
    if drive_file is None or not drive_file.is_file():
        return None
    if cache_thumb and LOCAL_LIBRARY is not None and str(filename).endswith("_thumb.jpg"):
        cached = safe_local_file(LOCAL_LIBRARY, filename)
        if cached is not None:
            try:
                with _path_lock(_path_key(cached)):
                    if not cached.is_file():
                        atomic_copy_file(drive_file, cached)
                return cached
            except OSError:
                pass
    return drive_file


def resolve_output_file(filename):
    """Look up an extended full video on local SSD first, falling back to Google Drive OUTPUTS."""
    if not filename:
        return None
    if LOCAL_OUTPUTS is not None:
        LOCAL_OUTPUTS.mkdir(parents=True, exist_ok=True)
        cached = safe_local_file(LOCAL_OUTPUTS, filename)
        if cached is not None and cached.is_file():
            return cached
    drive_file = safe_local_file(OUTPUTS, filename)
    return drive_file if drive_file is not None and drive_file.is_file() else None


def ensure_comfy_input(cfg, item):
    """Ensure a library item's copy exists in ComfyUI's local input directory before job submission."""
    if not isinstance(item, dict) or not item.get("comfy_name") or not item.get("file"):
        return
    inp = comfy_input_dir(cfg)
    if inp is None:
        return
    dest = safe_local_file(inp, item["comfy_name"])
    if dest is None or dest.is_file():
        return
    src = safe_local_file(LIBRARY, item["file"])
    if src is None or not src.is_file():
        return
    with _path_lock(_path_key(dest)):
        if not dest.is_file():
            atomic_copy_file(src, dest)


def atomic_copy_file(src, dest, *, chunk_size=1024 * 1024):
    """Copy src to dest atomically via a temp file in dest.parent (safe across SSD <-> Drive FUSE)."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=f".{dest.stem}-", suffix=".tmp", delete=False) as out:
            tmp = Path(out.name)
            with Path(src).open("rb") as reader:
                shutil.copyfileobj(reader, out, chunk_size)
        tmp.replace(dest)
    except BaseException:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
        raise


def restore_inputs(cfg):
    """Restore library assets into ComfyUI's local input folder and warm local thumbnail cache."""
    inp = comfy_input_dir(cfg)
    if LOCAL_LIBRARY is not None:
        LOCAL_LIBRARY.mkdir(parents=True, exist_ok=True)
    pending = []
    for item in load_json(LIBRARY / "library.json", []):
        if LOCAL_LIBRARY is not None and item.get("thumb"):
            t_dest = safe_local_file(LOCAL_LIBRARY, item["thumb"])
            t_src = safe_local_file(LIBRARY, item["thumb"])
            if t_dest is not None and t_src is not None and not t_dest.exists() and t_src.is_file():
                pending.append((t_src, t_dest))
        if inp is not None:
            dest = safe_local_file(inp, item["comfy_name"])
            src = safe_local_file(LIBRARY, item["file"])
            if dest is not None and src is not None and not dest.exists() and src.is_file():
                pending.append((src, dest))
    if not pending:
        return 0

    def copy_one(pair):
        src, dest = pair
        try:
            with _path_lock(_path_key(dest)):
                if not dest.exists() and src.is_file():
                    atomic_copy_file(src, dest)
                    return 1
        except OSError:
            logging.warning("Could not restore %s to %s", src, dest)
        return 0

    if len(pending) == 1:
        return copy_one(pending[0])
    with ThreadPoolExecutor(max_workers=min(4, len(pending))) as pool:
        return sum(pool.map(copy_one, pending))


def safe_child(base, rel):
    path = (base / urllib.parse.unquote(rel)).resolve()
    if base.resolve() not in path.parents:
        raise ValueError("invalid path")
    return path
