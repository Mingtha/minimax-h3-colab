"""Generation graphs, reference resolution and ETA estimates."""
import random
import re
import tempfile
import time
import uuid
from pathlib import Path

from .comfy import N_IMG_SAMPLER, N_SAMPLER, comfy_download, list_loras
from .media import asset, last_frame, library_index, probe_video
from .store import (
    DEFAULT_CONFIG, DEFAULT_STATS, FPS, JOBS_PATH, LIBRARY, REF_IMAGE_SIZE_MODES, REF_WORK, STATS_LOCK, STATS_PATH,
    TEMPLATE_PATH,
    comfy_input_dir, drive_sync_status, ensure_comfy_input, load_config, load_json, load_ui_prefs, public_config,
    local_comfy_output, resolve_library_file, safe_local_file, save_json,
)


IMAGE_SIZES = {"1K": 1024, "1.3K": 1344, "1.6K": 1664, "2K": 2048, "2.7K": 2720}  # P-H3 is best at 2K+

# Node ids in WF.json that the server rewires
N_UNET = "192"
N_COND, N_SCHED, N_BRIDGE = "265", "261", "402"
N_VAE, N_AVAE, N_CLIP, N_LEN, N_SECONDS = "36", "37", "38", "250", "259"
N_DECODE, N_ADECODE = "253", "254"
N_REF2VA_LORA = "53"
N_ATTN_BACKEND = "331"
N_SPARSE_ATTN = "332"
TST_TAU = 0.2
PREVIEW_ONLY = ("401", "329", "364", "51", "252")  # ChunkFeedForward + preview override + VHS + sample inputs
N_IMG_ENC, N_IMG_SAVE = "ienc", "isave"  # node ids of the 🖼 图片 graph


LABEL = {"image": "Picture", "video": "Video", "audio": "Audio"}
CHINESE_NAME = {"image": "图片", "video": "视频", "audio": "音频"}
# @图片1 / @视频1 / @音频1, plus H3Easy-style @Image1 / @Video1 / @Audio1
MENTION_RE = re.compile(r"@(圖片|图片|Image|影片|视频|Video|音訊|音频|Audio)\s?(\d+)", re.IGNORECASE)
MENTION_KIND = {"圖片": "image", "图片": "image", "image": "image", "影片": "video", "视频": "video",
                "video": "video", "音訊": "audio", "音频": "audio", "audio": "audio"}
ASPECTS = {"16:9": (16, 9), "9:16": (9, 16), "1:1": (1, 1), "4:3": (4, 3), "3:4": (3, 4), "21:9": (21, 9)}


def describe_unet(name):
    filename = (name or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
    baked_turbo = "turbo" in filename
    kind = "baked_turbo" if baked_turbo else "native"
    label = {"baked_turbo": "内置 Turbo 加速（推荐 8 步）", "native": "Sulphur-3 原生模型"}[kind]
    return {"accelerated": baked_turbo, "kind": kind, "label": label}


def is_accelerated_unet(name):
    return describe_unet(name)["accelerated"]


def resolve_steps(cfg, unet_name, fast, custom_steps=None):
    if type(custom_steps) is int and custom_steps > 0:
        return [custom_steps, max(1, custom_steps // 2)]
    key = "steps" if is_accelerated_unet(unet_name) else "steps_unaccelerated"
    total, low = cfg[key]["fast" if fast else "normal"]
    return [int(total), int(low)]


def work_of(job):
    return max(1.0, job.get("width", 1280) * job.get("height", 720) * (float(job.get("seconds", 5)) * FPS + 1))


def scales(job):
    r = work_of(job) / REF_WORK
    return r ** 1.0, r ** 1.25  # linear parts (load/decode), attention-ish parts (sampling)


def sampler_steps(job):
    total = int(job.get("steps", 12))
    low = int(job.get("transition_step", 6))
    return low, total - low


def estimate(job, st, stats):
    """Returns (stage, percent 0-100, eta seconds or None)."""
    lin, att = scales(job)
    n_low, n_high = sampler_steps(job)
    transition = stats["transition"] if n_low > 0 else 0.0
    high_cut = n_low + 1 if n_low > 0 else 0
    pre = stats["pre"] * lin
    low_step, high_step = stats["low_step"] * att, stats["high_step"] * att
    post = stats["post"] * lin + (12 if job.get("extend") else 0)
    full = pre + n_low * low_step + transition + n_high * high_step + post
    now = time.time()
    if not st or not st.get("started"):
        return "queued", 0, full
    elapsed = now - st["started"]
    steps = st["steps"]
    node = st.get("node")
    if not steps:
        if node in (N_DECODE, N_ADECODE) or (node and st["nodes_seen"].get(N_SAMPLER)):
            remain = max(2.0, post - (now - (st["node_since"] or now)))
            stage = "decode"
        else:
            remain = max(3.0, pre - elapsed) + n_low * low_step + transition + n_high * high_step + post
            stage = "prepare"
    else:
        v = steps[-1][1]
        durs = [steps[i][0] - steps[i - 1][0] for i in range(1, len(steps))]
        low_durs = [d for (t, s), d in zip(steps[1:], durs) if s <= n_low]
        high_durs = [d for (t, s), d in zip(steps[1:], durs) if s > high_cut]
        if low_durs:
            low_step = sorted(low_durs)[len(low_durs) // 2]
            high_step = low_step * stats["high_step"] / stats["low_step"]
        if high_durs:
            high_step = sorted(high_durs)[len(high_durs) // 2]
        since = now - steps[-1][0]
        if node == N_SAMPLER and v < n_low + n_high:
            stage = "low" if v < n_low else "high"
            if v < n_low:
                remain = max(0.0, (n_low - v) * low_step - since) + transition + n_high * high_step + post
            else:
                remain = max(0.0, (n_low + n_high - v) * high_step - since) + post
        else:
            stage = "decode"
            remain = max(2.0, post - (now - (st["node_since"] or now)))
    percent = max(1, min(99, int(100 * elapsed / (elapsed + remain))))
    return stage, percent, remain


def learn(job, st):
    """Fold a finished job's measured stage times into stats.json (exponential moving average)."""
    steps = st.get("steps") or []
    if not st.get("started") or len(steps) < 3:
        return
    lin, att = scales(job)
    n_low, n_high = sampler_steps(job)
    high_cut = n_low + 1 if n_low > 0 else 0
    first_step = steps[0][0]
    durs = [(steps[i][1], steps[i][0] - steps[i - 1][0]) for i in range(1, len(steps))]
    low = [d for s, d in durs if s <= n_low]
    high = [d for s, d in durs if s > high_cut]
    end = st.get("finished") or time.time()
    sample = {"pre": max(0.0, first_step - st["started"]) / lin, "post": max(0.0, end - steps[-1][0]) / lin}
    if low:
        sample["low_step"] = sorted(low)[len(low) // 2] / att
    if high:
        sample["high_step"] = sorted(high)[len(high) // 2] / att
    if job.get("extend"):
        sample["post"] = max(0.0, sample["post"] - 12 / lin)
    with STATS_LOCK:
        stats = load_json(STATS_PATH, DEFAULT_STATS)
        for k, v in sample.items():
            stats[k] = round(stats[k] * 0.6 + v * 0.4, 3) if stats.get("runs") else round(v, 3)
        stats["runs"] = stats.get("runs", 0) + 1
        save_json(STATS_PATH, stats)


def resolve_mentions(text, tray):
    """Map @图片N mentions (N = position among tray items of that kind) to compact H3 tags.

    The extension source video is not a reference, so it is skipped when numbering.
    Only mentioned assets are used, numbered by first mention, like H3Easy's per-segment binding.
    Returns (text_with_tags, {"image": [...], "video": [...], "audio": [...]}).
    """
    index = {i["id"]: i for i in library_index()}
    by_kind = {"image": [], "video": [], "audio": []}
    for entry in tray:
        item = index.get(entry["id"])
        if item and not entry.get("extend"):
            by_kind[item["kind"]].append(dict(item, use_audio=entry.get("use_audio", True)))
    chosen = {"image": [], "video": [], "audio": []}
    assigned = {}

    def repl(m):
        kind = MENTION_KIND[m.group(1).lower() if m.group(1).isascii() else m.group(1)]
        n = int(m.group(2))
        pool = by_kind[kind]
        if not 1 <= n <= len(pool):
            raise ValueError(f"找不到参考素材 {m.group(0)}")
        key = (kind, n)
        if key not in assigned:
            chosen[kind].append(pool[n - 1])
            assigned[key] = len(chosen[kind])
        return f"<{LABEL[kind]} {assigned[key]}>"

    return MENTION_RE.sub(repl, text), chosen


def _extend_job_source(cfg, job_id):
    job = next((j for j in load_json(JOBS_PATH, []) if j["id"] == job_id), None)
    info = job.get("video") if job and job.get("status") == "done" else None
    if not isinstance(info, dict) or not info.get("filename"):
        raise ValueError("找不到已完成的延伸任务视频")
    path = local_comfy_output(cfg, info)
    if path is None:
        inp = comfy_input_dir(cfg, required=True)
        path = safe_local_file(inp, f"h3t_prev_{job_id}.mp4")
        if path is None:
            raise ValueError("延伸任务视频路径无效")
        if not path.is_file():
            with tempfile.TemporaryDirectory(dir=inp, prefix=".h3t-prev-") as work:
                downloaded = Path(work) / path.name
                comfy_download(cfg, info, downloaded)
                downloaded.replace(path)
    _, _, has_audio, width, height = probe_video(path)
    return {"id": f"job_{job_id}", "job_id": job_id, "name": f"短片上一段 ({job_id[:8]})", "kind": "video",
            "path": str(path), "width": width, "height": height, "has_audio": has_audio}


def extend_source(req, cfg=None):
    """The job output or tray video marked for extension (ref mode only), or None."""
    if req.get("mode", "ref") != "ref":
        return None
    marked = [t for t in req.get("tray", []) if t.get("extend")]
    job_id = req.get("extend_job_id")
    if len(marked) > 1 or (job_id and marked):
        raise ValueError("一次只能标记一段视频作为延伸")
    if job_id:
        return _extend_job_source(cfg or load_config(), job_id)
    if not marked:
        return None
    item = asset(marked[0]["id"])
    if item["kind"] != "video":
        raise ValueError("只有视频可以标记为延伸")
    return item


def extend_last_frame(cfg, src):
    """Save the source's last frame into ComfyUI's input folder; the new clip continues from it."""
    name = f"h3t_last_{src['id']}.jpg"
    inp = comfy_input_dir(cfg, required=True)
    path = safe_local_file(inp, name) if src.get("job_id") else inp / name
    if path is None:
        raise ValueError("延伸任务视频路径无效")
    if not path.exists():
        source_path = Path(src["path"]) if src.get("path") else (resolve_library_file(cfg, src["file"]) or (LIBRARY / src["file"]))
        with tempfile.TemporaryDirectory(dir=inp, prefix=".h3t-last-") as work:
            frame = Path(work) / name
            last_frame(source_path).convert("RGB").save(frame, quality=95)
            frame.replace(path)
    return {"id": f"last_{src['id']}", "name": "延伸来源最后一帧", "kind": "image", "comfy_name": name,
            "path": str(path), "extend_frame": True}


def collect(cfg, req, text):
    """Resolve the request into (tagged_text, chosen media, task, extend source)."""
    mode = req.get("mode", "ref")
    if mode == "ref":
        tagged, chosen = resolve_mentions(text, req.get("tray", []))
        for items in chosen.values():
            for item in items:
                ensure_comfy_input(cfg, item)
        src = extend_source(req, cfg=cfg)
        if src:
            if not src.get("path"):
                ensure_comfy_input(cfg, src)
            chosen["image"].append(extend_last_frame(cfg, src))
        return tagged, chosen, "Ref2VA", src
    chosen = {"image": [], "video": [], "audio": []}
    if mode == "frames":
        first, last = req.get("first_id"), req.get("last_id")
        if not first and not last:
            raise ValueError("首尾帧模式至少要放一张首帧或尾帧")
        for asset_id in (first, last):
            if asset_id:
                item = asset(asset_id)
                if item["kind"] != "image":
                    raise ValueError("首帧与尾帧必须是图片")
                ensure_comfy_input(cfg, item)
                chosen["image"].append(item)
        task = "FL2VA" if first and last else "I2VA" if first else "L2VA"
        return text, chosen, task, None
    return text, chosen, "T2VA", None


def round32(x):
    return max(32, int(round(x / 32)) * 32)


def dims(aspect, resolution, auto_size=None):
    """aspect "auto" follows auto_size (first frame / extension source) and falls back to 16:9."""
    short = int(resolution.rstrip("pP"))
    if aspect == "auto" and auto_size:
        a, b = auto_size
    else:
        a, b = ASPECTS.get(aspect, (16, 9))
    w, h = (short * a / b, short) if a >= b else (short, short * b / a)
    return round32(w), round32(h)


def bypass(wf, node_id, port="model"):
    """Remove a pass-through node and wire its consumers to its input."""
    upstream = wf[node_id]["inputs"][port]
    for other in wf.values():
        for k, v in other["inputs"].items():
            if v == [node_id, 0]:
                other["inputs"][k] = upstream
    del wf[node_id]


def build_generate(cfg, final_text, chosen, task, req, size, src_job=None):
    wf = load_json(TEMPLATE_PATH, {})
    # preview-only nodes are not needed behind a web frontend
    for node_id in ("329", "401"):
        if node_id in wf:
            bypass(wf, node_id)
    for node_id in PREVIEW_ONLY:
        wf.pop(node_id, None)
    width, height = size
    unet_name = req.get("unet") or cfg.get("unet") or wf[N_UNET]["inputs"]["unet_name"]
    wf[N_UNET]["inputs"]["unet_name"] = unet_name

    if task == "Ref2VA":
        ref = wf[N_COND]["inputs"]
        ref_size = req.get("ref_image_size") or cfg.get("ref_image_size") or "match"
        ref["ref_image_size"] = ref_size if ref_size in REF_IMAGE_SIZE_MODES else "match"
        for k in [k for k in ref if k.startswith("ref_") and "." in k]:  # autogrow slots only
            del ref[k]
        for i, item in enumerate(chosen["image"]):
            wf[f"ri{i}"] = {"class_type": "LoadImage", "inputs": {"image": item["comfy_name"]}}
            ref[f"ref_images.ref_image_{i}"] = [f"ri{i}", 0]
        for i, item in enumerate(chosen["video"]):
            wf[f"rv{i}"] = {"class_type": "LoadVideo", "inputs": {"file": item["comfy_name"]}}
            wf[f"rc{i}"] = {"class_type": "GetVideoComponents", "inputs": {"video": [f"rv{i}", 0]}}
            ref[f"ref_videos.ref_video_{i}"] = [f"rc{i}", 0]
            if item.get("has_audio") and item.get("use_audio", True):
                ref[f"ref_video_audios.ref_video_audio_{i}"] = [f"rc{i}", 1]
        for i, item in enumerate(chosen["audio"]):
            wf[f"ra{i}"] = {"class_type": "LoadAudio", "inputs": {"audio": item["comfy_name"]}}
            ref[f"ref_audios.ref_audio_{i}"] = [f"ra{i}", 0]
        ref["prompt"] = final_text
        ref["width"], ref["height"] = width, height
    else:  # T2VA / I2VA / FL2VA / L2VA share the stock image-to-video conditioning
        old = wf[N_COND]["inputs"]
        node = {"clip": [N_CLIP, 0], "vae": [N_VAE, 0], "prompt": final_text, "width": width, "height": height,
                "length": old["length"]}
        frames = chosen["image"]
        slots = {"I2VA": ["first_frame"], "FL2VA": ["first_frame", "last_frame"], "L2VA": ["last_frame"]}.get(task, [])
        for i, (slot, item) in enumerate(zip(slots, frames)):
            wf[f"kf{i}"] = {"class_type": "LoadImage", "inputs": {"image": item["comfy_name"]}}
            wf[f"ks{i}"] = {"class_type": "ImageScale", "inputs": {"image": [f"kf{i}", 0], "upscale_method": "lanczos",
                                                                    "width": width, "height": height, "crop": "center"}}
            node[slot] = [f"ks{i}", 0]
        wf[N_COND] = {"class_type": "MiniMaxH3ImageToVideo", "inputs": node}

    fast = bool(req.get("fast", True))
    wf[N_SECONDS]["inputs"]["value"] = float(req["seconds"])
    total, low = resolve_steps(cfg, wf[N_UNET]["inputs"]["unet_name"], fast, req.get("steps"))
    wf[N_SCHED]["inputs"]["steps"], wf[N_SAMPLER]["inputs"]["transition_step"] = total, low
    seed = req.get("seed")
    seed_val = int(seed) if seed not in (None, "", -1) else random.randint(0, 2**48)
    wf[N_SAMPLER]["inputs"]["seed"] = seed_val

    images, audio = [N_DECODE, 0], [N_ADECODE, 0]
    if src_job:  # pin the source tail into the head of the clip, then cut the pinned frames off again
        ext = cfg["extend"]
        wf["ev"] = {"class_type": "LoadVideo", "inputs": {"file": src_job["tail_name"]}}
        wf["ec"] = {"class_type": "GetVideoComponents", "inputs": {"video": ["ev", 0]}}
        wf["mc"] = {"class_type": "MiniMaxH3MotionContext", "inputs": {
            "conditioning": [N_BRIDGE, 0], "vae": [N_VAE, 0], "latent": [N_COND, 1],
            "context_length": str(ext["context_length"]), "audio_context_length": int(ext["audio_context_length"]),
            "hold": str(ext.get("hold", "pinned")),
            "geiru_drop": bool(ext.get("geiru_drop", False)),
            "sound_release": int(ext.get("sound_release", 12)),
            "context_frames": ["ec", 0], "audio_vae": [N_AVAE, 0], "context_audio": ["ec", 1]}}
        wf[N_SAMPLER]["inputs"]["positive"] = ["mc", 0]
        wf["mt"] = {"class_type": "MiniMaxH3MotionContextTrim", "inputs": {
            "images": images, "trim_frames": ["mc", 1], "audio": audio, "fps": float(FPS),
            "match_tail": True, "level_first_frame": True}}
        images, audio = ["mt", 0], ["mt", 1]

    wf["cv"] = {"class_type": "CreateVideo", "inputs": {"images": images, "audio": audio, "fps": float(FPS)}}
    wf["sv"] = {"class_type": "SaveVideo", "inputs": {"video": ["cv", 0], "filename_prefix": _output_prefix("h3t"),
                                                      "format": "mp4", "format.codec": "h264"}}

    apply_workflow_modifiers(wf, cfg, unet_name, task, req)
    active_loras = _lora_nodes(wf)
    installed = _installed_loras(cfg) if active_loras else None
    if installed is not None:
        for node_id, inputs in active_loras.items():
            name = inputs["lora_name"]
            if name not in installed:
                hint = "TurboFusion 无需开启，请在「⚙ 设置」中将其停用" if node_id == N_REF2VA_LORA else "请下载或在「⚙ 设置」中停用"
                raise ValueError(f"LoRA {name} 未下载（{hint}）")
    return wf, seed_val


def _output_prefix(kind):
    return f"H3Toybox/{kind}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}"


def _apply_lora_modifiers(wf, cfg, unet_name, task, req):
    if task != "Ref2VA" and N_REF2VA_LORA in wf:
        bypass(wf, N_REF2VA_LORA)
    loras = cfg.get("loras", {})
    for node_id in loras.get("disabled") or []:
        if node_id in wf:
            bypass(wf, node_id)
    mult = cfg.get("intensity_multipliers", {}).get(req.get("intensity", "off"))
    for node_id in loras.get("action") or []:
        if node_id not in wf:
            continue
        if mult is None:
            bypass(wf, node_id)
        else:
            node = wf[node_id]
            node["inputs"]["strength_model"] = round(node["inputs"]["strength_model"] * mult, 4)


def _apply_tst(wf, cfg):
    if not cfg.get("tst", False) or N_ATTN_BACKEND not in wf:
        return
    # Wire SelfLiftH3TST right before BlockSparseAttention so sparse attention wraps it on dense steps
    # and never gets overwritten by TST's attention override.
    for other in wf.values():
        if other.get("inputs", {}).get("model") == [N_ATTN_BACKEND, 0]:
            other["inputs"]["model"] = ["tst", 0]
    wf["tst"] = {
        "class_type": "SelfLiftH3TST",
        "inputs": {"model": [N_ATTN_BACKEND, 0], "tau": TST_TAU, "log_diagnostics": False},
    }


def _apply_sparse_attention(wf, cfg, req):
    if N_SPARSE_ATTN not in wf:
        return
    mode = cfg.get("sparse_attention", "fast")
    fast = bool(req.get("fast", True))
    if mode == "off" or (mode == "fast" and not fast):
        bypass(wf, N_SPARSE_ATTN)


def apply_workflow_modifiers(wf, cfg, unet_name, task, req):
    _apply_lora_modifiers(wf, cfg, unet_name, task, req)
    _apply_tst(wf, cfg)
    _apply_sparse_attention(wf, cfg, req)
    if N_SAMPLER in wf and wf[N_SAMPLER]["class_type"] == "SelfLiftH3Sampler":
        wf[N_SAMPLER]["inputs"]["upscaler_unload"] = not bool(cfg.get("keep_upscaler_loaded", False))


def image_dims(aspect, size_key, refs):
    """Picture size from the long-side button; aspect "auto" follows the first reference (1:1 without one)."""
    long_side = IMAGE_SIZES.get(size_key, 1344)
    if aspect == "auto":
        a, b = (refs[0]["width"], refs[0]["height"]) if refs and refs[0].get("width") else (1, 1)
    else:
        a, b = ASPECTS.get(aspect, (1, 1))
    w, h = (long_side, long_side * b / a) if a >= b else (long_side * a / b, long_side)
    return round32(w), round32(h)


def image_refs(req, text, *, cfg=None):
    """Reference pictures for Qwen and the prompt with @图片N turned into Qwen's own tags.

    Qwen's official edit spec: with two or more inputs the prompt must name them <image1>, <image2> ...;
    with a single input it must not tag it at all. Without any @ mention every tray picture is used, in order."""
    index = {i["id"]: i for i in library_index()}
    tray = [t for t in req.get("tray", []) if index.get(t["id"], {}).get("kind") == "image"]
    if MENTION_RE.search(text):
        tagged, chosen = resolve_mentions(text, tray)
        refs = chosen["image"]
    else:
        tagged, refs = text, [index[t["id"]] for t in tray]
    if len(refs) > 9:
        raise ValueError("参考图最多 9 张")
    active_cfg = load_config() if cfg is None else cfg
    for item in refs:
        ensure_comfy_input(active_cfg, item)
    if ph3_mode(active_cfg):  # P-H3 reads <Picture N> itself, up to 8 pictures (image_1 = the one edited)
        if len(refs) > 8:
            raise ValueError("P-H3 编辑最多 8 张图（第 1 张是要改的那张）")
        return tagged, refs
    if len(refs) == 1:
        word = "图片" if re.search(r"[㐀-鿿]", tagged) else "the image"
        tagged = re.sub(r"<Picture\s+1>", word, tagged)
    else:
        tagged = re.sub(r"<Picture\s+(\d+)>", r"<image\1>", tagged)
    return tagged, refs


def ph3_mode(cfg):
    return cfg["image"].get("engine", "qwen") == "ph3"


def ph3_graph(cfg, prompt, w, h, refs, seed):
    """PrunaAI's p-h3-image_lora_* workflows: the LoRA bypass-loaded on the H3 model, SigmaShift 1/1, the 8-step
    grid, BasicGuider, euler. Same node ids as the Qwen graph for the encoder, sampler and saver."""
    p = cfg["image"]["ph3"]
    unet = p.get("unet") or cfg.get("unet") or DEFAULT_CONFIG["unet"]
    g = {"iu": {"class_type": "UNETLoader", "inputs": {"unet_name": unet, "weight_dtype": "default"}},
         "ilo": {"class_type": "LoraLoaderBypassModelOnly", "inputs": {"model": ["iu", 0], "lora_name": p["lora"],
                                                                       "strength_model": 1.0}},
         "ish": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["ilo", 0], "shift_video": 1.0, "shift_audio": 1.0}},
         "il": {"class_type": "CLIPLoader", "inputs": {"clip_name": p["clip"], "type": "minimax", "device": "default"}},
         "iv": {"class_type": "VAELoader", "inputs": {"vae_name": p["vae"]}},
         N_IMG_ENC: {"class_type": "PH3ImageConditioning", "inputs": {"clip": ["il", 0], "vae": ["iv", 0], "prompt": prompt,
                                                                      "width": w, "height": h}},
         "ig": {"class_type": "BasicGuider", "inputs": {"model": ["ish", 0], "conditioning": [N_IMG_ENC, 0]}},
         "in": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
         "is": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
         "im": {"class_type": "ManualSigmas", "inputs": {"sigmas": p["sigmas"]}},
         N_IMG_SAMPLER: {"class_type": "SamplerCustomAdvanced", "inputs": {
             "noise": ["in", 0], "guider": ["ig", 0], "sampler": ["is", 0], "sigmas": ["im", 0],
             "latent_image": [N_IMG_ENC, 1]}},
         "id": {"class_type": "VAEDecode", "inputs": {"samples": [N_IMG_SAMPLER, 0], "vae": ["iv", 0]}},
         N_IMG_SAVE: {"class_type": "SaveImage", "inputs": {"images": ["id", 0], "filename_prefix": _output_prefix("img")}}}
    for i, item in enumerate(refs, 1):  # image_1 is the picture edited, the rest are references, in order
        g[f"ir{i}"] = {"class_type": "LoadImage", "inputs": {"image": item["comfy_name"]}}
        g[N_IMG_ENC]["inputs"][f"images.image_{i}"] = [f"ir{i}", 0]
    return g


def image_graph(cfg, prompt, w, h, refs, seed):
    if ph3_mode(cfg):
        return ph3_graph(cfg, prompt, w, h, refs, seed)
    im = cfg["image"]
    g = {"iu": {"class_type": "UNETLoader", "inputs": {"unet_name": im["unet"], "weight_dtype": "default"}},
         "ic": {"class_type": "QwenImage21Cache", "inputs": {"model": ["iu", 0], "device": "auto", "dtype": "default"}},
         "il": {"class_type": "CLIPLoader", "inputs": {"clip_name": im["clip"], "type": "qwen_image", "device": "default"}},
         "iv": {"class_type": "VAELoader", "inputs": {"vae_name": im["vae"]}},
         N_IMG_ENC: {"class_type": "TextEncodeQwenImage21", "inputs": {"clip": ["il", 0], "prompt": prompt,
                                                                      "negative_prompt": "", "resolution": 1024,
                                                                      "vae": ["iv", 0]}},
         "ie": {"class_type": "EmptyLatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
         N_IMG_SAMPLER: {"class_type": "KSampler", "inputs": {
             "model": ["ic", 0], "positive": [N_IMG_ENC, 0], "negative": [N_IMG_ENC, 1], "latent_image": ["ie", 0],
             "seed": seed, "steps": int(im["steps"]), "cfg": float(im["cfg"]), "sampler_name": "euler",
             "scheduler": "simple", "denoise": 1.0}},
         "id": {"class_type": "VAEDecode", "inputs": {"samples": [N_IMG_SAMPLER, 0], "vae": ["iv", 0]}},
         N_IMG_SAVE: {"class_type": "SaveImage", "inputs": {"images": ["id", 0], "filename_prefix": _output_prefix("img")}}}
    for i, item in enumerate(refs, 1):  # the encoder's dynamic input: slot N must carry reference N
        g[f"ir{i}"] = {"class_type": "LoadImage", "inputs": {"image": item["comfy_name"]}}
        g[N_IMG_ENC]["inputs"][f"images.image_{i}"] = [f"ir{i}", 0]
    return g


def check_image_wiring(entry, refs):
    """Read back the graph ComfyUI really ran. A LoadImage that exists but is not wired into the encoder's
    dynamic `images` input passes every other check and silently turns an edit into plain text-to-image."""
    ran = (entry.get("prompt") or [None, None, {}])[2]
    enc = ran.get(N_IMG_ENC, {})
    for i, item in enumerate(refs, 1):
        link = enc.get("inputs", {}).get(f"images.image_{i}")
        src = ran.get(link[0], {}) if isinstance(link, list) else {}
        if src.get("class_type") != "LoadImage" or src.get("inputs", {}).get("image") != item["comfy_name"]:
            return f"参考图第 {i} 张没有接进 {enc.get('class_type', '编码节点')} 的 images.image_{i}"
    return None


def saved_image(entry):
    for f in entry.get("outputs", {}).get(N_IMG_SAVE, {}).get("images", []) or []:
        if f.get("type", "output") == "output":
            return f
    return None


def image_estimate(job, st, stats):
    """(stage, percent, eta): model loading first, then KSampler steps at the measured median pace."""
    n = int(job.get("steps", 25))
    step = stats.get("img_step", 1.2)
    pre = stats.get("img_pre", 20.0)
    if not st or not st.get("started"):
        return "queued", 0, pre + n * step
    elapsed = time.time() - st["started"]
    steps = st["steps"]
    if not steps:
        return "prepare", max(1, min(30, int(100 * elapsed / (elapsed + pre + n * step)))), max(3.0, pre - elapsed) + n * step
    durs = [steps[i][0] - steps[i - 1][0] for i in range(1, len(steps))]
    if durs:
        step = sorted(durs)[len(durs) // 2]
    v = steps[-1][1]
    if v >= n:
        return "decode", 97, 3
    remain = (n - v) * step + 3
    return "draw", max(1, min(99, int(100 * elapsed / (elapsed + remain)))), remain


def learn_image(st):
    steps = (st or {}).get("steps") or []
    if not st or not st.get("started") or len(steps) < 3:
        return
    durs = [steps[i][0] - steps[i - 1][0] for i in range(1, len(steps))]
    sample = {"img_pre": max(0.0, steps[0][0] - st["started"]), "img_step": sorted(durs)[len(durs) // 2]}
    with STATS_LOCK:
        stats = load_json(STATS_PATH, DEFAULT_STATS)
        for k, v in sample.items():
            stats[k] = round(stats[k] * 0.6 + v * 0.4, 3) if k in stats else round(v, 3)
        save_json(STATS_PATH, stats)


def saved_video(entry):
    """The video our SaveVideo node wrote.

    LoadVideo also reports its input file as a UI output (type "input"), so only files of
    type "output" count, and the SaveVideo node ("sv") is preferred.
    """
    outputs = entry.get("outputs", {})
    ordered = ([outputs["sv"]] if "sv" in outputs else []) + list(outputs.values())
    for node_out in ordered:
        for key in ("images", "gifs", "videos", "video"):
            for f in node_out.get(key, []) or []:
                if (isinstance(f, dict) and f.get("type", "output") == "output"
                        and str(f.get("filename", "")).lower().endswith((".mp4", ".webm", ".mkv", ".mov"))):
                    return f
    return None


def _lora_nodes(wf):
    return {node_id: node["inputs"] for node_id, node in wf.items() if node["class_type"] == "LoraLoaderModelOnly"}


def _installed_loras(cfg):
    try:
        return set(list_loras(cfg))
    except (OSError, RuntimeError, ValueError, KeyError, TypeError):
        return None


def config_details(cfg, *, skills):
    wf = load_json(TEMPLATE_PATH, {})
    unet = cfg.get("unet") or wf[N_UNET]["inputs"]["unet_name"]
    info = describe_unet(unet)
    scope = {
        N_REF2VA_LORA: "默认停用（Sulphur-3 已融合 Ref2VA，叠加会导致起雾发糊；仅原生模型按需开启）",
        "400": "默认停用，拍强人体/成人镜头时再按需开启",
    }
    installed = _installed_loras(cfg)
    loras = []
    for node_id, inputs in _lora_nodes(wf).items():
        name = inputs["lora_name"]
        note = scope.get(node_id, "")
        if installed is not None and name not in installed:
            note += "（当前未下载）"
        loras.append({"id": node_id, "name": name, "strength": inputs["strength_model"], "scope_note": note})
    stats = load_json(STATS_PATH, DEFAULT_STATS)
    return {
        "config": public_config(dict(cfg, unet=unet)), "skills": skills,
        "ui_prefs": load_ui_prefs(),
        "drive_sync": drive_sync_status(),
        "aspects": list(ASPECTS), "image_sizes": list(IMAGE_SIZES),
        "lora_nodes": loras, "rewrite_seconds": stats["rewrite"],
        "unet_info": info, "unet_accelerated": info["accelerated"],
        "effective_steps": {"fast": resolve_steps(cfg, unet, True), "normal": resolve_steps(cfg, unet, False)},
    }
