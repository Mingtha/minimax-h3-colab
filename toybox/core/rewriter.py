"""Prompt rewriting for H3 video and image generation."""
import base64
import io
import json
import logging
import math
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from PIL import Image, ImageOps

from .comfy import queue_prompt, release_rewriter_memory, wait_prompt
from .media import media_path, video_frames
from .store import DEFAULT_STATS, STATS_LOCK, STATS_PATH, comfy_input_dir, load_json, save_json
from .workflows import LABEL, collect, ph3_mode


SYSTEM_REF = (
    "You enhance prompts for reference-conditioned video and audio generation (Ref2VA). "
    "Infer reference roles from the user's prompt and supplied media. "
    "Preserve intent and explicit constraints while adding relevant visual and sound details. "
    "Follow the guide below and return only its six sections in order, "
    "with each header ending in a colon on its own line (subject_definitions:, summary:, "
    "retention_analysis:, detailed_description:, overall_soundscape:, non_diegetic_music:) and no Markdown fences. "
    "Every supplied <Picture N> MUST be explicitly referenced in subject_definitions: (e.g. '<Subject 1> is ... from <Picture 1>, ...'). "
    "If the user prompt explicitly requests changing, removing, or omitting clothing or accessories shown in <Picture N>, "
    "or if a continuation last-frame shows a different wardrobe state from earlier reference pictures, treat those earlier "
    "<Picture N> as facial/hair/body identity references only and strictly maintain the requested or current wardrobe state "
    "in retention_analysis: and detailed_description: without reverting removed clothing or accessories. "
    "In spoken dialogue, never use ellipses ('...', '…', '……') or hesitation dashes ('——'); "
    "write natural spoken sentences punctuated only with commas, periods, question marks, or exclamation marks to prevent garbled speech. "
    "Always write shot cut timestamps strictly as MM:SS.mmm (e.g. 'At 00:04.000,'), never 'At 04.000' or 'At 06:00.000'.\n\n"
)
SYSTEM_BASE = (
    "You enhance prompts for video and audio generation ({task}). "
    "Preserve intent and explicit constraints while adding relevant visual and sound details. "
    "Follow the guide below. Return the alignment instruction line if the task has one, then only the three core "
    "sections integrated_multimodal_description, overall_soundscape and non_diegetic_music, "
    "with plain-text headers and no Markdown fences. "
    "In spoken dialogue, never use ellipses ('...', '…', '……') or hesitation dashes ('——'); "
    "use commas or periods instead to prevent garbled speech.\n\n"
)


CHINESE_NAME = {"image": "图片", "video": "视频", "audio": "音频"}


VISION = "<|vision_start|><|image_pad|><|vision_end|>"
# Display names follow the T8 enhancer's docs/directional-skills.md
SKILL_NAMES = {
    "wushu_combat": "Jojocodex-武术打斗", "high_density_combat": "土豆-高密度连续攻防",
    "continuous_combat": "Fisher-连续战斗长镜头", "cinematic_gunfight": "兔子-电影枪战导演",
    "ning_wenwu": "宁版-文武双全", "drama_scene": "戏剧场面｜关系与潜台词",
    "situational_drama": "情境戏剧｜处境与铺垫回收", "zhenzhen_pov": "贞贞-POV剧情导演",
}


def load_skills(cfg):
    skills = []
    if not cfg.get("skills_dir"):
        return skills
    base = Path(cfg["skills_dir"])
    if base.is_dir():
        for d in sorted(base.iterdir()):
            if (d / "SKILL.md").is_file():
                skills.append({"id": d.name, "title": SKILL_NAMES.get(d.name, d.name)})
    return skills


def skill_text(cfg, skill_id):
    if not skill_id:
        return ""
    path = Path(cfg["skills_dir"]) / skill_id / "SKILL.md"
    if not cfg["skills_dir"] or path.parent.parent != Path(cfg["skills_dir"]) or not path.is_file():
        raise ValueError(f"找不到导演 Skill：{skill_id}")
    return re.sub(r"^---\n.*?\n---\n", "", path.read_text(encoding="utf-8"), flags=re.S).strip()


def pad_square(im, side):
    im = ImageOps.exif_transpose(im).convert("RGB")
    im.thumbnail((side, side))
    canvas = Image.new("RGB", (side, side), "white")
    canvas.paste(im, ((side - im.width) // 2, (side - im.height) // 2))
    return canvas


def alignment_line(task, duration, last_shot=1):
    """The fixed first line the base guide requires for keyframe tasks (section 2.1)."""
    end = f"{duration:.2f}"
    if task == "I2VA":
        return "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced."
    if task == "FL2VA":
        return ("How the reference pictures align with the target video — Picture 1 (from Shot 1) aligns with the "
                f"0.00-second mark of the target video; Picture 2 (from Shot {last_shot}) aligns with the "
                f"{end}-second mark of the target video.")
    if task == "L2VA":
        return ("How the reference pictures align with the target video — <Picture 1> (from "
                f"[Shot {last_shot}]) aligns with the {end}-second mark of the target video.")
    return ""


BASE_SECTIONS = ("integrated_multimodal_description", "overall_soundscape", "non_diegetic_music")
REF_SECTIONS = ("subject_definitions", "summary", "retention_analysis", "detailed_description") + BASE_SECTIONS[1:]

_REFUSAL_RE = re.compile(
    r"(?:^|\b)(?:"
    r"i (?:cannot|can't|am unable to|must decline to) (?:fulfill|comply|generate|create|write|rewrite|assist|provide)|"
    r"(?:violates?|under|against) (?:my |our )?(?:safety|content) (?:policies|policy|guidelines)|"
    r"restricted from generating|strictly prohibited|"
    r"cannot generate sexually explicit|"
    r"无法满足该请求|违反安全政策|无法生成此类"
    r")",
    re.IGNORECASE,
)
_REF_HEADER_RE = re.compile(r"^(subject_definitions|summary|retention_analysis|detailed_description|overall_soundscape|non_diegetic_music)\s*:?\s*$", re.MULTILINE)
_BAD_TS_NOMIN_RE = re.compile(r"\bAt\s+(\d{1,2})\.(\d{3})\b")
_BAD_TS_MINSEC_RE = re.compile(r"\bAt\s+(\d{2}):00\.(\d{3})\b")
_DIALOGUE_PAUSE_RE = re.compile(r"\s*(?:…+|\.{3,}|。{2,}|—{2,})\s*")
_QUOTED_DIALOGUE_RE = re.compile(r'「([^「」\n]+)」|『([^『』\n]+)』|“([^“”\n]+)”|"([^"\n]+)"')
_PUNCT_EDGE = set(",，。！？!?:：;；、")


def clean_dialogue_line(text):
    """Remove ellipses/hesitation dashes inside dialogue lines so H3 TTS does not produce garbled speech."""
    s = str(text or "")
    if not _DIALOGUE_PAUSE_RE.search(s):
        return s.strip()
    has_cjk = bool(re.search(r"[\u3400-\u9fff]", s))
    sep = "，" if has_cjk else ", "
    out, pos = [], 0
    for m in _DIALOGUE_PAUSE_RE.finditer(s):
        out.append(s[pos:m.start()])
        before = "".join(out).rstrip()
        after = s[m.end():].lstrip()
        if not before or not after or before[-1] in _PUNCT_EDGE or after[0] in _PUNCT_EDGE:
            pass
        else:
            out.append(sep)
        pos = m.end()
    out.append(s[pos:])
    return "".join(out).strip()


def sanitize_dialogue_ellipses(text):
    """Clean ellipses/hesitation dashes inside quoted dialogue spans without touching narration or timestamps."""
    s = str(text or "")
    if not _DIALOGUE_PAUSE_RE.search(s):
        return s

    def _repl(m):
        full = m.group(0)
        inner = next(g for g in m.groups() if g is not None)
        cleaned = clean_dialogue_line(inner)
        return full[0] + cleaned + full[-1]

    return _QUOTED_DIALOGUE_RE.sub(_repl, s)


def is_refusal(text):
    """Detect safety refusals returned by remote LLM providers so they never get sent to ComfyUI."""
    cleaned = (text or "").strip()
    if not cleaned:
        return True
    has_structure = bool(re.search(r"(?:detailed_description|integrated_multimodal_description)\s*:?", cleaned))
    if not has_structure and _REFUSAL_RE.search(cleaned):
        return True
    if len(cleaned) < 500 and not has_structure and re.search(r"\b(?:sorry|apologize|cannot|can't|policy|policies|explicit)\b", cleaned, re.IGNORECASE):
        return True
    return False


def normalize_ref(text, duration, expected_pics=0):
    """Normalize Ref2VA headers and timestamps, and verify reference tags are preserved.

    Returns (normalized_text, issue_reason_or_None).
    """
    cleaned = re.sub(r"^```\w*\n|\n```$", "", (text or "").strip())
    if is_refusal(cleaned):
        return cleaned, "改写模型触发安全拒答"
    if not re.search(r"^\s*detailed_description\s*:?", cleaned, re.MULTILINE):
        return cleaned, "改写结果缺少 detailed_description 结构"
    # Ensure all six Ref2VA section headers end with a colon.
    cleaned = _REF_HEADER_RE.sub(r"\1:", cleaned)
    # Fix missing minutes ("At 04.000" -> "At 00:04.000").
    cleaned = _BAD_TS_NOMIN_RE.sub(lambda m: f"At 00:{int(m.group(1)):02d}.{m.group(2)}", cleaned)
    # Fix seconds accidentally written in the minutes slot ("At 06:00.000" on a 13s clip -> "At 00:06.000").
    if duration < 60:
        max_sec = max(1, int(math.ceil(duration)))
        def _fix_minsec(m):
            val = int(m.group(1))
            return f"At 00:{val:02d}.{m.group(2)}" if 1 <= val <= max_sec else m.group(0)
        cleaned = _BAD_TS_MINSEC_RE.sub(_fix_minsec, cleaned)
    if expected_pics > 0:
        missing = [i for i in range(1, expected_pics + 1) if f"<Picture {i}>" not in cleaned]
        if missing:
            tags = "、".join(f"<Picture {i}>" for i in missing)
            return cleaned, f"改写结果丢失了参考图绑定（{tags}）"
    return sanitize_dialogue_ellipses(cleaned), None


def normalize_base(text, task, duration):
    """Bring the rewriter's answer into the base guide's format.

    The rewriter was trained on Ref2VA, so for T2VA/I2VA/FL2VA/L2VA it sometimes answers in the
    six Ref2VA sections. Keep its description, map <Subject N> back to plain words, and rebuild the
    alignment line, which is formulaic anyway.
    """
    text = re.sub(r"^```\w*\n|\n```$", "", text.strip())
    keys = "|".join(REF_SECTIONS + BASE_SECTIONS[:1])
    parts = {}
    for m in re.finditer(rf"^\s*({keys})\s*:\s*(.*?)(?=^\s*(?:{keys})\s*:|\Z)", text, flags=re.S | re.M):
        parts[m.group(1)] = m.group(2).strip()
    body = parts.get("integrated_multimodal_description") or parts.get("detailed_description")
    if not body:
        body = text
        for line in text.splitlines():  # drop a stray alignment line; it is rebuilt below
            if line.startswith(("How the reference pictures", "For the target video")):
                body = text.replace(line, "", 1).strip()
    subjects = {}
    for m in re.finditer(r"<Subject (\d+)>\s+is\s+(.+)", parts.get("subject_definitions", "")):
        subjects[m.group(1)] = m.group(2).split(",")[0].strip().rstrip(".")
    body = re.sub(r"<Subject (\d+)>", lambda m: subjects.get(m.group(1), "the character"), body)
    shots = [int(n) for n in re.findall(r"\[Shot (\d+)\]", body)]
    out = []
    head = alignment_line(task, duration, max(shots) if shots else 1)
    if head:
        out += [head, ""]
    out.append("integrated_multimodal_description: " + body)
    out.append("\noverall_soundscape: " + (parts.get("overall_soundscape") or "N/A"))
    out.append("\nnon_diegetic_music: " + (parts.get("non_diegetic_music") or "N/A"))
    return sanitize_dialogue_ellipses("\n".join(out))


def raw_prompt(text, task, duration, chosen, src):
    """Final prompt when the rewriter is off."""
    text = sanitize_dialogue_ellipses(text)
    if task == "Ref2VA":
        if src:
            k = len(chosen["image"])
            text += (f"\n<Picture {k}> is the last frame of the previous clip; the video continues directly from it.")
        return text
    head = alignment_line(task, duration)
    return (head + "\n\n" if head else "") + text


def rewrite_message(cfg, tagged_text, chosen, task, duration, skill_id, src):
    """The rewriter's input as (system text, user parts), parts = [("text", str) | ("image", PIL.Image)].

    Order and wording follow post_vllm.build_messages, so every backend sees the same message.
    """
    rw = cfg["rewriter"]
    side = int(rw["image_side"])
    names = ({"Subject": "主体", "Picture": "图片", "Video": "视频", "Audio": "音频"}
             if re.search(r"[㐀-鿿]", tagged_text) else
             {"Subject": "subject ", "Picture": "image ", "Video": "video ", "Audio": "audio "})
    original = re.sub(r"<(Subject|Picture|Video|Audio)\s+(\d+)>", lambda m: names[m[1]] + m[2], tagged_text.strip())

    text = f"Target video duration: {duration:.6f} seconds.\n"
    if task == "Ref2VA":
        if chosen["image"]:
            text += "Inspect the reference images labeled <Picture N> and use them according to the user's instructions.\n"
        if src:
            k = len(chosen["image"])
            text += (f"<Picture {k}> is the last frame of the previous clip. The target video is its direct continuation: "
                     f"it starts exactly from <Picture {k}> and carries the same scene, characters, wardrobe/accessory state and motion forward.")
            if k > 1:
                text += (f" If any character's clothing or accessories in <Picture {k}> differ from earlier reference pictures, "
                         f"follow <Picture {k}> and use earlier reference pictures for facial/hair/body identity only.")
            text += "\n"
        if chosen["video"]:
            text += "Video frames are sparse samples of their labeled <Video N>; timestamps refer to source time, not target cuts.\n"
        if chosen["audio"]:
            text += ("The user has also provided reference audio, but you do not know its actual content and should not guess. "
                     "Enhance the prompt according to the user's instructions.\n")
    else:
        text += f"Task: {task}.\n"
        if task == "I2VA":
            text += "<Picture 1> is the actual first frame of the video at 0.00 seconds.\n"
        elif task == "FL2VA":
            text += f"<Picture 1> is the first frame at 0.00 seconds and <Picture 2> is the last frame at {duration:.2f} seconds.\n"
        elif task == "L2VA":
            text += f"<Picture 1> is the final frame of the video at {duration:.2f} seconds.\n"
    text += ("Choose shots that best express the original intent. "
             "Allocate shot durations and cut timing within the target duration according to content and pacing. "
             "Respect explicit shot requests, reference constraints and the guide's transition rules.\n")
    skill = skill_text(cfg, skill_id)
    if skill:
        text += ("Directing method for choreography and shot planning only; it never changes the guide's "
                 f"output format, reference labels, dialogue or duration:\n{skill}\n")
    text += f"Original prompt:\n{original}\n"

    parts = []
    for kind in ("image", "video", "audio"):
        for i, item in enumerate(chosen[kind], start=1):
            label = f"<{LABEL[kind]} {i}>"
            text += f"{CHINESE_NAME[kind]}{i} / reference {kind} {i}: {label}."
            if kind == "image":
                with Image.open(media_path(item)) as im:
                    parts += [("text", text), ("image", pad_square(im, side))]
                text = ""
            elif kind == "video":
                src_duration, frames = video_frames(media_path(item), int(rw["video_frames"]))
                text += f"{label} duration: {src_duration:.6f}s. Frames follow in source order."
                for ts, im in frames:
                    text += f"{label} frame near source time {ts:.6f}s."
                    parts += [("text", text), ("image", pad_square(im, side))]
                    text = ""
    if text:
        parts.append(("text", text))

    if task == "Ref2VA":
        system = SYSTEM_REF + Path(cfg["guides"]["ref"]).read_text(encoding="utf-8")
    else:
        system = SYSTEM_BASE.format(task=task) + Path(cfg["guides"]["base"]).read_text(encoding="utf-8")
    return system.strip(), parts


def jpeg_b64(im):
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=90)
    return base64.b64encode(buf.getvalue()).decode()


def rewrite_local(cfg, system, parts, job_id, cancel_check=None, on_queue_state=None):
    """ComfyUI TextGenerate with the quantized H3 rewriter: raw Qwen3.5 chat text + vision images."""
    rw = cfg["rewriter"]
    body = "".join(p if kind == "text" else VISION for kind, p in parts)
    raw = (f"<|im_start|>system\n{system}<|im_end|>\n"
           f"<|im_start|>user\n{body.strip()}<|im_end|>\n<|im_start|>assistant\n")
    raw += "<think>\n" if rw["thinking"] else "<think>\n\n</think>\n\n"
    images = [p for kind, p in parts if kind == "image"]
    inp = comfy_input_dir(cfg, required=True) if images else None
    wf = {"1": {"class_type": "CLIPLoader", "inputs": {"clip_name": rw["model"], "type": "stable_diffusion", "device": "default"}}}
    batch, names = None, []
    for n, im in enumerate(images):
        name = f"h3fe_rw_{job_id}_{n}.jpg"
        im.save(inp / name, quality=92)
        names.append(name)
        wf[f"i{n}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
        if batch is None:
            batch = [f"i{n}", 0]
        else:
            wf[f"b{n}"] = {"class_type": "ImageBatch", "inputs": {"image1": batch, "image2": [f"i{n}", 0]}}
            batch = [f"b{n}", 0]
    gen = {"clip": ["1", 0], "prompt": raw, "max_length": int(rw["max_length"]),
           "sampling_mode": "on", "sampling_mode.temperature": float(rw["temperature"]),
           "sampling_mode.top_k": int(rw["top_k"]), "sampling_mode.top_p": float(rw["top_p"]),
           "sampling_mode.min_p": 0.0, "sampling_mode.repetition_penalty": 1.0,
           "sampling_mode.seed": random.randint(0, 2**31 - 1), "sampling_mode.presence_penalty": 0.0,
           "thinking": bool(rw["thinking"]), "use_default_template": True, "mtp": rw["mtp"]}
    if batch:
        gen["image"] = batch
    wf["2"] = {"class_type": "TextGenerate", "inputs": gen}
    wf["3"] = {"class_type": "PreviewAny", "inputs": {"source": ["2", 0]}}
    try:
        if cancel_check is not None and cancel_check():
            raise RuntimeError("提示词改写已取消")
        entry = wait_prompt(cfg, queue_prompt(cfg, wf), cancel_check=cancel_check, on_queue_state=on_queue_state)
    finally:
        for name in names:
            (inp / name).unlink(missing_ok=True)
    if cfg.get("free_after_rewrite"):
        release_rewriter_memory(cfg)
    return "".join(entry["outputs"].get("3", {}).get("text", [])).strip()


def http_json(url, payload=None, headers=None, timeout=600, retries=2):
    """JSON request; transient server errors (500/502/503, common on free Gemini/Gemma tiers) are retried."""
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET",
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code in (500, 502, 503) and retries > 0:
            time.sleep(3)
            return http_json(url, payload, headers, timeout, retries - 1)
        detail = e.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(detail)
            if isinstance(parsed, list) and parsed:  # Google's OpenAI-compatible endpoint wraps errors in a list
                parsed = parsed[0]
            err = parsed.get("error", detail)
            detail = err.get("message", err) if isinstance(err, dict) else err
        except (ValueError, AttributeError):
            pass
        raise RuntimeError(f"HTTP {e.code}：{str(detail)[:600]}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"连不上端点：{e.reason}")
    except OSError as e:
        raise RuntimeError(f"远程调用中断：{e}") from e
    except ValueError as e:
        raise RuntimeError("端点没有返回有效的 JSON") from e


GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"


def rewrite_gemini(gm, rw, system, parts, max_tokens=None):
    if not gm.get("api_key"):
        raise ValueError("还没有填 Gemini API 密钥")
    model = (gm.get("model") or "gemini-3.8-flash").strip()
    contents = [{"text": p} if kind == "text" else {"inline_data": {"mime_type": "image/jpeg", "data": jpeg_b64(p)}}
                for kind, p in parts]
    payload = {"contents": [{"role": "user", "parts": contents}],
               "generationConfig": {"temperature": float(rw["temperature"]), "topP": float(rw["top_p"]),
                                    "maxOutputTokens": int(max_tokens or rw["max_length"])}}
    if system:
        payload["system_instruction"] = {"parts": [{"text": system}]}
    out = http_json(f"{GEMINI_BASE}/models/{urllib.parse.quote(model)}:generateContent", payload,
                    {"x-goog-api-key": gm["api_key"]})
    if not isinstance(out, dict):
        raise RuntimeError("Gemini 返回了无效的响应")
    candidates = out.get("candidates") or []
    if not candidates:
        reason = (out.get("promptFeedback") or {}).get("blockReason")
        raise RuntimeError(f"Gemini 没有返回候选结果（{reason or '缺少 candidates'}）")
    candidate = candidates[0]
    reason = candidate.get("finishReason")
    if reason in {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "RECITATION", "SPII", "IMAGE_SAFETY"}:
        raise RuntimeError(f"Gemini 拦截了输出（{reason}）")
    parts = (candidate.get("content") or {}).get("parts") or []
    text = "".join(p.get("text") or "" for p in parts if not p.get("thought")).strip()
    if not text:
        raise RuntimeError(f"Gemini 没有返回文本（{reason or '缺少文本内容'}）")
    return text


def openai_url(base):
    base = (base or "").strip().rstrip("/")
    if not base:
        raise ValueError("还没有填 OpenAI 兼容端点网址")
    return base if base.endswith("/chat/completions") else base + "/chat/completions"


def rewrite_openai(oa, rw, system, parts, max_tokens=None):
    content = [{"type": "text", "text": p} if kind == "text" else
               {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + jpeg_b64(p)}} for kind, p in parts]
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": content}]
    payload = {"model": (oa.get("model") or "").strip() or "default", "messages": messages,
               "temperature": float(rw["temperature"]), "top_p": float(rw["top_p"]),
               "max_tokens": int(max_tokens or rw["max_length"])}
    headers = {"Authorization": "Bearer " + oa["api_key"]} if oa.get("api_key") else {}
    out = http_json(openai_url(oa.get("base_url")), payload, headers)
    try:
        text = out["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise RuntimeError("端点没有返回内容：" + json.dumps(out, ensure_ascii=False)[:400])
    if isinstance(text, list):
        text = "".join(c.get("text", "") for c in text)
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()


def rewrite(cfg, req, cancel_check=None, on_queue_state=None):
    tagged, chosen, task, src = collect(cfg, req, req["prompt"])
    duration = float(req["seconds"])
    system, parts = rewrite_message(cfg, tagged, chosen, task, duration, req.get("skill"), src)
    rw = cfg["rewriter"]
    provider = rw.get("provider", "local")
    expected_pics = len(chosen["image"]) if task == "Ref2VA" else 0
    t0 = time.time()
    fallback_from = None
    issue = None
    try:
        if provider == "gemini":
            text = rewrite_gemini(rw["gemini"], rw, system, parts)
        elif provider == "openai":
            text = rewrite_openai(rw["openai"], rw, system, parts)
        else:
            text = rewrite_local(cfg, system, parts, uuid.uuid4().hex[:8],
                                 cancel_check=cancel_check, on_queue_state=on_queue_state)
    except RuntimeError as exc:
        if provider not in ("gemini", "openai") or (cancel_check and cancel_check()):
            raise
        issue = str(exc) or type(exc).__name__
    else:
        text = re.sub(r"^```\w*\n|\n```$", "", text.strip())
        if task == "Ref2VA":
            text, issue = normalize_ref(text, duration, expected_pics=expected_pics)
        elif is_refusal(text):
            issue = "改写模型触发安全拒答"
    if issue and provider != "local":
        if cancel_check and cancel_check():
            raise RuntimeError("改写已取消")
        logging.warning("Remote rewriter (%s) failed (%s); falling back to local 9B rewriter.",
                        provider, issue)
        fallback_from = provider
        provider = "local"
        text = rewrite_local(cfg, system, parts, uuid.uuid4().hex[:8],
                             cancel_check=cancel_check, on_queue_state=on_queue_state)
        text = re.sub(r"^```\w*\n|\n```$", "", text.strip())
        if task == "Ref2VA":
            text, local_issue = normalize_ref(text, duration, expected_pics=0)
            if local_issue:
                raise RuntimeError(f"本地 9B 改写结果无效：{local_issue}")
        elif is_refusal(text):
            raise RuntimeError("本地 9B 改写结果无效")
    elif issue:
        if is_refusal(text) or not re.search(r"^\s*detailed_description\s*:?", text, re.MULTILINE):
            raise RuntimeError(f"提示词改写结果无效：{issue}")
    if task != "Ref2VA":
        text = normalize_base(text, task, duration)
    used = round(time.time() - t0, 1)
    with STATS_LOCK:
        stats = load_json(STATS_PATH, DEFAULT_STATS)
        stats["rewrite"] = round(stats["rewrite"] * 0.6 + used * 0.4, 1)
        save_json(STATS_PATH, stats)
    out = {"prompt": text, "seconds_used": used, "task": task, "provider": provider}
    if fallback_from:
        out["fallback_from"] = fallback_from
    return out


def test_rewriter(cfg, body):
    """Settings' 验证 button: a tiny POST to the chosen endpoint, plus its model list when it offers one.

    An empty api_key in the form means "keep the stored key" (the browser never receives stored keys).
    """
    provider = body.get("provider")
    if provider not in ("gemini", "openai"):
        raise ValueError("本地小模型不需要验证")
    conf = dict(cfg["rewriter"].get(provider, {}))
    conf.update({k: v for k, v in (body.get("conf") or {}).items() if v not in ("", None)})
    rw = dict(cfg["rewriter"], temperature=0.2, top_p=0.9)
    ping = [("text", "Reply with the single word OK.")]
    t0 = time.time()
    models = []
    if provider == "gemini":
        reply = rewrite_gemini(conf, rw, "", ping, max_tokens=512)
        try:
            listed = http_json(f"{GEMINI_BASE}/models?pageSize=200", headers={"x-goog-api-key": conf["api_key"]}, timeout=30)
            models = [m["name"].split("/", 1)[-1] for m in listed.get("models", [])
                      if "generateContent" in m.get("supportedGenerationMethods", []) and "gemini" in m["name"]]
        except Exception:
            pass
    else:
        reply = rewrite_openai(conf, rw, "", ping, max_tokens=512)
        try:
            base = openai_url(conf.get("base_url")).rsplit("/chat/completions", 1)[0]
            headers = {"Authorization": "Bearer " + conf["api_key"]} if conf.get("api_key") else {}
            models = [m["id"] for m in http_json(base + "/models", headers=headers, timeout=20).get("data", [])]
        except Exception:
            pass
    return {"ok": True, "reply": reply[:80], "ms": int((time.time() - t0) * 1000), "models": models}


def rewrite_image_prompt(cfg, tagged, refs):
    """Optional: rewrite with Qwen-Image's official rewriter spec (remote providers only; the local 9B is
    trained for H3 video prompts, not pictures). The spec answers in JSON; only the prompt goes to Qwen."""
    ph3 = ph3_mode(cfg)
    rw = cfg["rewriter"]
    provider = rw.get("provider", "local")
    if provider not in ("gemini", "openai"):
        raise ValueError("图片的提示词改写要用 Gemini 或 OpenAI 端点（本地 9B 是视频专用的改写模型）")
    spec_path = Path(cfg["image"]["ph3"]["spec"] if ph3 else cfg["image"]["spec_edit" if refs else "spec_t2i"])
    if not spec_path.is_file():
        raise ValueError(f"找不到图片提示词改写规范文件：{spec_path}")
    spec = spec_path.read_text(encoding="utf-8")
    system = spec + "\n\nReturn only the final rewritten prompt, nothing else."
    parts = [("text", f"User input: {tagged}\nNumber of input images: {len(refs)}")]
    for i, item in enumerate(refs, 1):
        with Image.open(media_path(item)) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((int(rw["image_side"]),) * 2)  # keep its real shape: the spec reads the ratio off it
            parts += [("text", f"<Picture {i}>:" if ph3 else f"<image{i}>:"), ("image", im)]
    out = (rewrite_gemini(rw["gemini"], rw, system, parts) if provider == "gemini"
           else rewrite_openai(rw["openai"], rw, system, parts))
    out = re.sub(r"^```\w*\n|\n```$", "", out.strip())
    m = re.search(r"\{.*\}", out, flags=re.S)
    if m:
        try:
            data = json.loads(m.group(0))
            out = str(data.get("rewritten_prompt") or data.get("prompt") or out).strip()
        except ValueError:
            pass
    return out
