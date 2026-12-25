"""Short-film planning and serial segment generation."""
import copy
import json
import logging
import queue
import re
import tempfile
import threading
import time
import urllib.parse
import uuid
from pathlib import Path

from PIL import Image, ImageOps

from .comfy import comfy_download
from .jobs import cancel_job, generate, get_jobs_snapshot, job_state_seq, notify_jobs_changed, refresh_jobs, wait_jobs_change
from .media import add_output_to_library, asset, folder_action, join_many_clips, library_index, media_path
from .rewriter import is_refusal, rewrite, rewrite_gemini, rewrite_local, rewrite_openai
from .store import (
    AGENT_PATH, JOBS_PATH, LOCAL_OUTPUTS, OUTPUTS, atomic_copy_file, load_json, local_comfy_output,
    resolve_output_file, safe_local_file, save_json, sync_file_to_drive, unlink_on_drive,
)
from .workflows import ASPECTS, dims

VALID_PLANNERS = ("gemini", "openai", "local")


class _AgentStopped(Exception):
    pass


AGENT_CPS = 4.0  # spoken characters per second a segment can carry
AGENT_SYSTEM = """你是短片导演。用户给你几张参考图（标签：{labels}）和一句指示，你要规划一支 {total} 秒的短片，
分成 {n} 段；每段是一次视频生成（4 到 15 秒），段与段会直接接在一起播放。

只输出一个 JSON 对象，不要任何说明：
{{"title": "片名",
  "logline": "一句话说完整个故事",
  "bible": {{"characters": [{{"ref": "图片1", "name": "名字", "look": "外观与服装，一句"}}],
            "location": "主要场景、时间与光线，一句",
            "style": "影像风格，一句"}},
  "segments": [{{"seconds": 10,
                "refs": ["图片1"],
                "action": "这一段画面里实际发生的事：谁在画面哪一侧、做了什么具体动作、镜头怎么带",
                "dialogue": [{{"who": "名字", "line": "台词"}}],
                "sound": "环境声与音效",
                "end_state": "这一段最后一刻的画面：每个人在哪、什么姿势、手上拿着什么"}}]}}

规则：
- 一段只做一件事；第 k 段从第 k-1 段的 end_state 开始，因果要接得上，最后一段要有收尾。
- 每段的台词总字数不超过「秒数×4」；可以没有台词（dialogue 给空数组）。
- refs 只能用上面列出的标签；角色出现在哪一段，那一段的 refs 就要有他的图。
- 所有段的 seconds 加起来必须等于 {total}。
- 写看得见、拍得出来的东西，不写心理活动。"""
AGENT_REVISE = """下面是目前这部短片的规划 JSON。用户想修改：{message}

只改用户要求的部分，其他段落一字不动；输出修改后的完整 JSON（同样格式、同样的总秒数 {total}）。

目前的规划：
{plan}"""
AGENT_LOCK = threading.Lock()
# Keep a segment import from racing with deletion of its run's library folder.
AGENT_IMPORT_LOCK = threading.Lock()
AGENT_CANCEL = set()
AGENT_QUEUE = queue.Queue()
AGENT_DISPATCHER_LOCK = threading.Lock()
_AGENT_DISPATCHER = None


def recover_stale_runs():
    with AGENT_LOCK:
        runs = agent_runs()
        changed = False
        for run in runs:
            if run.get("status") in ("queued", "planning", "generating"):
                run.update(status="error", error="服务重启已中断")
                changed = True
        if changed:
            save_json(AGENT_PATH, runs)


def agent_runs():
    return load_json(AGENT_PATH, [])


def _segment_preview_url(seg, job, lib_map):
    if job:
        vid = job.get("video")
        if isinstance(vid, dict) and vid.get("filename"):
            q = urllib.parse.urlencode({
                "filename": vid["filename"],
                "subfolder": vid.get("subfolder") or "",
                "type": vid.get("type") or "output",
            })
            return f"api/view?{q}"
        if job.get("full_video"):
            return f"outputs/{urllib.parse.quote(job['full_video'])}"
    if seg.get("video"):
        return f"outputs/{urllib.parse.quote(seg['video'])}"
    item = lib_map.get(seg.get("asset"))
    if item and item.get("file"):
        return f"library/{urllib.parse.quote(item['file'])}"
    return None


def agent_runs_snapshot(cfg):
    runs = agent_runs()
    if not runs:
        return runs
    jobs_map = {j["id"]: j for j in get_jobs_snapshot(cfg)}
    lib_map = {i["id"]: i for i in library_index()}
    for run in runs:
        if run.get("plan") and run.get("images"):
            _normalize_plan_refs(run["plan"], [f"图片{i}" for i in range(1, len(run["images"]) + 1)])
        for seg in run.get("segments") or []:
            if not isinstance(seg, dict):
                continue
            job = jobs_map.get(seg.get("job"))
            if seg.get("status") == "generating" and job and job.get("progress"):
                seg["progress"] = job["progress"]
            if seg.get("status") == "done":
                url = _segment_preview_url(seg, job, lib_map)
                if url:
                    seg["preview_url"] = url
    return runs


def _resolve_auto_aspect(images):
    if not images:
        return "9:16"
    try:
        first = asset(images[0])
        w, h = float(first.get("width") or 0), float(first.get("height") or 0)
        if w > 0 and h > 0:
            ratio = w / h
            return min(ASPECTS.keys(), key=lambda k: abs((ASPECTS[k][0] / ASPECTS[k][1]) - ratio))
    except Exception:
        pass
    return "9:16"


def agent_update(run_id, **fields):
    with AGENT_LOCK:
        runs = agent_runs()
        run = None
        for r in runs:
            if r["id"] == run_id:
                r.update(fields)
                run = dict(r)
                save_json(AGENT_PATH, runs)
                break
    return run


def agent_log(run_id, text):
    with AGENT_LOCK:
        runs = agent_runs()
        for r in runs:
            if r["id"] == run_id:
                r.setdefault("log", []).append([round(time.time()), text])
                save_json(AGENT_PATH, runs)
                break


def _agent_remote_chat(ag, rw, provider, knobs, system, parts):
    if provider == "gemini":
        key_file = Path(ag.get("gemini_key_file") or "")
        key = key_file.read_text(encoding="utf-8").strip() if key_file.is_file() else rw["gemini"].get("api_key", "")
        model = (rw["gemini"].get("model") or ag.get("gemini_model") or "gemini-3.8-flash").strip()
        return rewrite_gemini({"api_key": key, "model": model}, knobs, system, parts, max_tokens=8192)
    oa = rw.get("openai") or {}
    if (oa.get("base_url") or "").strip():
        oa_conf = {"base_url": oa["base_url"], "api_key": oa.get("api_key", ""), "model": oa.get("model") or ag.get("model", "")}
    else:
        oa_conf = {"base_url": ag.get("base_url", ""), "api_key": "", "model": ag.get("model", "")}
    return rewrite_openai(oa_conf, knobs, system, parts, max_tokens=8192)


def _agent_chat_with_fallback(cfg, system, parts, *, run_id=None, force_local=False):
    ag, rw = cfg["agent"], cfg["rewriter"]
    provider = ag.get("provider") or "gemini"
    knobs = {"temperature": float(ag["temperature"]), "top_p": 0.9, "max_length": max(4096, int(rw.get("max_length", 8192)))}
    if provider != "local" and not force_local:
        try:
            raw = _agent_remote_chat(ag, rw, provider, knobs, system, parts)
        except RuntimeError as exc:
            reason = str(exc)
        else:
            if not is_refusal(raw):
                return raw, False
            reason = "模型拒答或未返回文本"
        if run_id in AGENT_CANCEL:
            raise _AgentStopped()
        if run_id:
            agent_log(run_id, f"{provider} 规划受限或失败（{reason}），已自动切换本地 9B 规划")
    local_cfg = copy.deepcopy(cfg)
    local_cfg["rewriter"].update(knobs)
    tag = f"ag_{run_id or uuid.uuid4().hex[:6]}"
    return rewrite_local(local_cfg, system, parts, tag,
                         cancel_check=(lambda: run_id in AGENT_CANCEL) if run_id else None), True


def agent_chat(cfg, system, parts, *, run_id=None, force_local=False):
    """Return planner text from Gemini, an OpenAI-compatible endpoint, or the local 9B model."""
    return _agent_chat_with_fallback(cfg, system, parts, run_id=run_id, force_local=force_local)[0]


def parse_contract(text):
    cleaned = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    cleaned = re.sub(r"^```\w*\n|\n```$", "", cleaned)
    m = re.search(r"\{.*\}", cleaned, flags=re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except ValueError:
        try:  # the most common small-model slip: a trailing comma before } or ]
            return json.loads(re.sub(r",\s*([}\]])", r"\1", m.group(0)))
        except ValueError:
            return None


def spoken(seg):
    return "".join(str(d.get("line", "")) for d in seg.get("dialogue") or [] if isinstance(d, dict))


_REF_LABEL_RE = re.compile(r"^(?:@)?(?:图片|圖片|图|圖|picture|image|img)?\s*(\d+)$", re.IGNORECASE)


def _normalize_ref_label(raw, labels):
    """Normalize planner ref variants ('@图片1', '<Picture 1>', 'Image 1', '1') into canonical '图片N'."""
    if not isinstance(raw, (str, int)):
        return None
    s = str(raw).strip().strip("<>《》「」\"' ")
    if s in labels:
        return s
    m = _REF_LABEL_RE.match(s)
    if m:
        cand = f"图片{int(m.group(1))}"
        if cand in labels:
            return cand
    return None


def _normalize_plan_refs(plan, labels):
    """Normalize bible.characters[*].ref and infer/restore missing segment refs so images are never dropped."""
    if not isinstance(plan, dict) or not labels:
        return []
    bad_refs = []
    bible = plan.get("bible")
    char_by_name = []
    if isinstance(bible, dict) and isinstance(bible.get("characters"), list):
        used_char_refs = set()
        for c in bible["characters"]:
            if not isinstance(c, dict):
                continue
            norm = _normalize_ref_label(c.get("ref"), labels)
            if norm:
                c["ref"] = norm
                used_char_refs.add(norm)
        remaining = [l for l in labels if l not in used_char_refs]
        for c in bible["characters"]:
            if not isinstance(c, dict):
                continue
            if not _normalize_ref_label(c.get("ref"), labels) and remaining:
                c["ref"] = remaining.pop(0)
            norm = _normalize_ref_label(c.get("ref"), labels)
            if norm:
                name = str(c.get("name") or "").strip()
                if name:
                    char_by_name.append((name, norm))
    segs = plan.get("segments")
    if not isinstance(segs, list):
        return bad_refs
    mention_re = re.compile(r"@?(?:图片|圖片|Picture|Image)\s*(\d+)", re.IGNORECASE)
    for k, seg in enumerate(segs, 1):
        if not isinstance(seg, dict):
            continue
        raw_refs = seg.get("refs")
        if isinstance(raw_refs, str):
            raw_refs = [x.strip() for x in re.split(r"[,，、\s]+", raw_refs) if x.strip()]
        elif not isinstance(raw_refs, list):
            raw_refs = []
        norm_refs = []
        bad = []
        for r in raw_refs:
            nr = _normalize_ref_label(r, labels)
            if nr:
                if nr not in norm_refs:
                    norm_refs.append(nr)
            else:
                bad.append(r)
        if bad:
            bad_refs.append((k, bad))
        # Also auto-bind any character named in action/dialogue/end_state, or explicit 图片N mentions
        blob = "\n".join([
            str(seg.get("action") or ""),
            str(seg.get("end_state") or ""),
            " ".join(f"{d.get('who', '')} {d.get('line', '')}" for d in (seg.get("dialogue") or []) if isinstance(d, dict)),
        ])
        for m in mention_re.finditer(blob):
            cand = f"图片{int(m.group(1))}"
            if cand in labels and cand not in norm_refs:
                norm_refs.append(cand)
        for name, ref in char_by_name:
            if name in blob and ref not in norm_refs:
                norm_refs.append(ref)
        # Never drop all tray reference images on a segment when references were supplied
        if not norm_refs:
            norm_refs = list(labels)
        seg["refs"] = norm_refs
    return bad_refs


def check_contract(plan, labels, total):
    """Local contract checks. Mechanical slips (durations, ref formatting) are fixed here; content problems are returned
    as a list for one correction round, the way T8's quality layer sends a prompt back."""
    errors, fixes = [], []
    segs = plan.get("segments") if isinstance(plan, dict) else None
    if not isinstance(segs, list) or not segs:
        return plan, ["没有 segments 数组"], fixes
    for k, bad in _normalize_plan_refs(plan, labels):
        errors.append(f"第 {k} 段的 refs 用了不存在的标签 {bad}（只能用 {labels}）")
    for k, seg in enumerate(segs, 1):
        if not isinstance(seg, dict):
            errors.append(f"第 {k} 段不是对象")
            continue
        try:
            sec = float(seg.get("seconds", 0))
        except (TypeError, ValueError):
            sec = 0
        if not 4 <= sec <= 15:
            fixes.append(f"第 {k} 段 {sec:g} 秒 → 限制在 4–15 秒")
            sec = min(15.0, max(4.0, sec or 8.0))
        seg["seconds"] = sec
        if len(str(seg.get("action", ""))) < 15:
            errors.append(f"第 {k} 段的 action 太短，要写出看得见的具体动作和镜头")
        if not str(seg.get("end_state", "")).strip():
            errors.append(f"第 {k} 段缺 end_state（下一段要从这里接）")
        n_chars = len(re.sub(r"[\s，。！？、,.!?…「」\"']", "", spoken(seg)))
        if n_chars > sec * AGENT_CPS * 1.25:
            errors.append(f"第 {k} 段台词 {n_chars} 字，{sec:g} 秒最多约 {int(sec * AGENT_CPS)} 字：删短或拆段")
    secs = [s["seconds"] for s in segs if isinstance(s, dict)]
    if secs and abs(sum(secs) - total) > 0.5:  # rescale, then let the last segment absorb rounding
        scale = total / sum(secs)
        for s in segs[:-1]:
            s["seconds"] = float(min(15, max(4, round(s["seconds"] * scale))))
        segs[-1]["seconds"] = float(min(15, max(4, total - sum(s["seconds"] for s in segs[:-1]))))
        fixes.append(f"总秒数 {sum(secs):g} → 依比例调成 {sum(s['seconds'] for s in segs):g}")
    return plan, errors, fixes


def agent_plan(cfg, run, revise=None):
    """One planning call (+ at most one correction call). Returns the checked plan."""
    labels = [f"图片{i}" for i in range(1, len(run["images"]) + 1)]
    total = int(run["total"])
    n = max(1, -(-total // 15))  # ceil(total / 15): fewest segments that fit, each ≤ 15 s
    system = AGENT_SYSTEM.format(labels="、".join(labels) or "（没有参考图）", total=total, n=n)
    parts = []
    for label, aid in zip(labels, run["images"]):
        with Image.open(media_path(asset(aid))) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((512, 512))
            parts += [("text", f"{label}："), ("image", im)]
    if revise:
        parts.append(("text", AGENT_REVISE.format(message=revise, total=total,
                                                  plan=json.dumps(run["plan"], ensure_ascii=False, indent=1))))
    else:
        parts.append(("text", f"指示：{run['instruction']}"))
    t0 = time.time()
    raw, used_local = _agent_chat_with_fallback(cfg, system, parts, run_id=run["id"])
    plan = parse_contract(raw)
    errors = ["输出不是合法的 JSON"] if plan is None else check_contract(plan, labels, total)[1]
    rounds = 1
    if errors:  # one correction round with the exact problems, like T8's correction_messages
        if run["id"] in AGENT_CANCEL:
            raise _AgentStopped()
        agent_log(run["id"], "契约检查没过，送回修正：" + "；".join(errors))
        fix = parts + [("text", "你上一版的输出：\n" + raw[:6000] + "\n\n有这些问题，只修正它们，输出完整 JSON：\n- "
                        + "\n- ".join(errors))]
        raw2, _ = _agent_chat_with_fallback(cfg, system, fix, run_id=run["id"], force_local=used_local)
        plan2 = parse_contract(raw2)
        rounds = 2
        if plan2 is not None:
            plan, raw = plan2, raw2
    if plan is None:
        raise RuntimeError("规划模型没有给出合法的 JSON：" + raw[:300])
    plan, errors, fixes = check_contract(plan, labels, total)
    return plan, {"seconds": round(time.time() - t0, 1), "rounds": rounds, "errors": errors, "fixes": fixes}


def segment_prompt(plan, k, labels=None):
    """A 🧸 参考 prompt for segment k: bible facts the segment needs, then what happens, all in plain Chinese
    with @图片N tags. The 9B rewriter turns it into the official Ref2VA prompt."""
    seg, bible = plan["segments"][k], plan.get("bible") or {}
    refs = []
    for r in seg.get("refs") or []:
        nr = _normalize_ref_label(r, labels) if labels else (str(r).strip().lstrip("@") or None)
        if nr and nr not in refs:
            refs.append(nr)
    if not refs and labels:
        refs = list(labels)
    lines = [x for x in (bible.get("style"), bible.get("location")) if x]
    used = set()
    for c in bible.get("characters") or []:
        if not isinstance(c, dict):
            continue
        cref = _normalize_ref_label(c.get("ref"), labels) if labels else str(c.get("ref") or "").strip().lstrip("@")
        if cref and cref in refs:
            lines.append(f"{c.get('name', '')}（@{cref}）：{c.get('look', '')}")
            used.add(cref)
    for r in refs:
        if r not in used:
            lines.append(f"参考 @{r}")
    if k > 0:
        lines.append("紧接上一段的最后一刻：" + str(plan["segments"][k - 1].get("end_state", "")))
    lines.append(str(seg.get("action", "")))
    for d in seg.get("dialogue") or []:
        if isinstance(d, dict) and d.get("line"):
            lines.append(f"{d.get('who', '')}说：「{d['line']}」")
    if seg.get("sound"):
        lines.append("声音：" + str(seg["sound"]))
    lines.append("这一段结束在：" + str(seg.get("end_state", "")))
    return "\n".join(lines)


def wait_job(cfg, job_id, run_id):
    while True:
        if run_id in AGENT_CANCEL:
            try:
                cancel_job(cfg, job_id)
            except Exception:
                pass
            raise _AgentStopped()
        seq = job_state_seq()
        job = next((j for j in refresh_jobs(cfg) if j["id"] == job_id), None)
        if job is None:
            raise RuntimeError("工作不见了（被移除了？）")
        if job["status"] == "error":
            raise RuntimeError(job.get("error") or "生成失败")
        if job["status"] == "cancelled":
            if run_id in AGENT_CANCEL:
                raise _AgentStopped()
            raise RuntimeError("生成任务已取消")
        if job["status"] == "done":
            return job
        wait_jobs_change(seq, timeout=2.0)


def _finish_agent_run(cfg, run, jobs, items):
    run_id = run["id"]
    segs = run["segments"]
    last = segs[-1]
    last_job = jobs.get(last.get("job"), {})
    old_final = last.get("video") or last_job.get("full_video")
    if len(segs) == 1 or (old_final and not last.get("clip")):
        agent_update(run_id, status="done", final={"full_video": old_final, "video": last_job.get("video")})
        return

    agent_log(run_id, f"全部 {len(segs)} 段已生成，正在一次性拼接成片…")
    name = f"agent_{run_id}_full.mp4"
    first_job = jobs.get(segs[0].get("job"), {})
    width, height = first_job.get("width"), first_job.get("height")
    if not (width and height):
        width, height = dims(run["aspect"], run["resolution"])
    with tempfile.TemporaryDirectory(prefix="h3t-agent-") as work:
        work_dir = Path(work)
        clips = []
        # Legacy extension runs may already have a cumulative prefix. Use it once when resuming.
        start = 0
        for i in range(len(segs) - 2, -1, -1):
            seg = segs[i]
            if not seg.get("clip") and seg.get("video"):
                path = resolve_output_file(seg["video"])
                item = items.get(seg.get("asset"))
                if path is None and item and (item.get("file") or item.get("path")):
                    library_path = media_path(item, cfg)
                    if library_path.is_file():
                        path = library_path
                if path is not None:
                    clips.append(path)
                    start = i + 1
                    break
        for i, seg in enumerate(segs[start:], start):
            info = jobs.get(seg.get("job"), {}).get("video")
            path = local_comfy_output(cfg, info)
            item = items.get(seg.get("asset"))
            if path is None and item and (item.get("file") or item.get("path")):
                library_path = media_path(item, cfg)
                if library_path.is_file() and (seg.get("clip") or not seg.get("video") or not run.get("chain", True)):
                    path = library_path
            if path is None:
                if not info:
                    raise RuntimeError(f"找不到第 {i + 1} 段的视频文件")
                path = work_dir / f"clip_{i}.mp4"
                comfy_download(cfg, info, path)
            clips.append(path)
        joined = work_dir / name
        join_many_clips(clips, joined, width=width, height=height)
        dest = (LOCAL_OUTPUTS or OUTPUTS) / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".agent-", dir=dest.parent) as staging:
            staged = Path(staging) / name
            atomic_copy_file(joined, staged)
            with AGENT_LOCK:
                runs = agent_runs()
                current = next((r for r in runs if r["id"] == run_id), None)
                if current is None:
                    return
                if run_id in AGENT_CANCEL:
                    raise _AgentStopped()
                staged.replace(dest)
                if LOCAL_OUTPUTS is not None:
                    sync_file_to_drive(dest, OUTPUTS / name)
                current.update(status="done", final={"full_video": name})
                save_json(AGENT_PATH, runs)


def agent_worker(cfg, run_id, start=0, revise=None, plan_only=False):
    try:
        run = next((r for r in agent_runs() if r["id"] == run_id), None)
        if run is None:
            return
        if run_id in AGENT_CANCEL:
            raise _AgentStopped()
        cfg = copy.deepcopy(cfg)
        cfg["agent"]["provider"] = run.get("planner") or cfg["agent"]["provider"]
        if revise is not None or not run.get("plan"):
            if agent_update(run_id, status="planning") is None:
                return
            plan, meta = agent_plan(cfg, run, revise)
            if run_id in AGENT_CANCEL:
                raise _AgentStopped()
            if revise is not None:  # first segment whose contract changed; everything after it re-chains
                old = run.get("plan") or {}
                same_bible = old.get("bible") == plan.get("bible")
                start = 0
                if same_bible:
                    olds = old.get("segments") or []
                    while start < min(len(olds), len(plan["segments"])) and olds[start] == plan["segments"][start]:
                        start += 1
                agent_log(run_id, f"修改：{revise} → " + ("已更新剧本" if plan_only else f"从第 {start + 1} 段开始重做"))
            segs = (run.get("segments") or [])[:start] + [{"status": "waiting"} for _ in plan["segments"][start:]]
            next_status = "planned" if plan_only else "generating"
            title = str(plan.get("title") or "").strip()
            if run.get("folder") and title:
                try:
                    folder_action({"action": "rename", "id": run["folder"], "name": "🤖 " + title})
                except Exception:
                    logging.getLogger(__name__).exception("短片素材文件夹改名失败")
            run = agent_update(run_id, plan=plan, plan_meta=meta, segments=segs, status=next_status, final=None)
            if run is None:
                return
            agent_log(run_id, f"规划完成（{meta['seconds']} 秒，{meta['rounds']} 轮）" +
                      (f"；仍有提醒：{'；'.join(meta['errors'])}" if meta["errors"] else ""))
            if plan_only:
                agent_log(run_id, "剧本已就绪，审阅或编辑后点「🎬 确认开拍」")
                return
        elif agent_update(run_id, status="generating") is None:
            return
        plan = run["plan"]
        labels = [f"图片{i}" for i in range(1, len(run.get("images") or []) + 1)]
        prev_asset = run["segments"][start - 1].get("asset") if start > 0 else None
        new_jobs, new_items = {}, {}
        for k in range(start, len(plan["segments"])):
            if run_id in AGENT_CANCEL:
                raise _AgentStopped()
            cur_run = next((r for r in agent_runs() if r["id"] == run_id), None)
            if cur_run is None:
                return
            seg = plan["segments"][k]
            tray = [{"id": aid, "use_audio": True, "extend": False} for aid in run["images"]]
            if prev_asset and run.get("chain", True):
                tray.append({"id": prev_asset, "use_audio": True, "extend": True})
            req = {"mode": "ref", "prompt": segment_prompt(plan, k, labels=labels), "tray": tray, "seconds": seg["seconds"],
                   "aspect": run["aspect"], "resolution": run["resolution"], "intensity": run.get("intensity", "off"),
                   "skill": run.get("skill", ""), "fast": bool(run.get("fast", True)), "seed": None, "skip_join": True}
            segs = cur_run["segments"]
            segs[k] = {"status": "rewriting", "prompt": req["prompt"]}
            if agent_update(run_id, segments=segs) is None:
                return
            req["final_prompt"] = rewrite(cfg, req, cancel_check=lambda: run_id in AGENT_CANCEL)["prompt"]
            if run_id in AGENT_CANCEL:
                raise _AgentStopped()
            if next((r for r in agent_runs() if r["id"] == run_id), None) is None:
                return
            job = generate(cfg, req)
            segs[k].update(status="generating", job=job["id"])
            if agent_update(run_id, segments=segs) is None:
                try:
                    cancel_job(cfg, job["id"])
                except Exception:
                    pass
                return
            job = wait_job(cfg, job["id"], run_id)
            with AGENT_IMPORT_LOCK:
                if next((r for r in agent_runs() if r["id"] == run_id), None) is None:
                    return
                item = add_output_to_library(cfg, job["id"], run.get("folder"))
            prev_asset = item["id"]
            new_jobs[job["id"]], new_items[item["id"]] = job, item
            segs[k].update(status="done", asset=item["id"], video=None, clip=True)
            if agent_update(run_id, segments=segs) is None:
                return
        jobs = {job["id"]: job for job in load_json(JOBS_PATH, [])}
        jobs.update(new_jobs)
        items = {item["id"]: item for item in library_index()}
        items.update(new_items)
        current = next((r for r in agent_runs() if r["id"] == run_id), None)
        if current is None:
            return
        if run_id in AGENT_CANCEL:
            raise _AgentStopped()
        _finish_agent_run(cfg, current, jobs, items)
        agent_log(run_id, "完成 🎬")
    except _AgentStopped:
        with AGENT_LOCK:
            runs = agent_runs()
            for r in runs:
                if r["id"] == run_id:
                    for s in r.get("segments") or []:
                        if isinstance(s, dict) and s.get("status") in ("rewriting", "generating"):
                            s["status"] = "waiting"
                            s.pop("job", None)
                    r["status"] = "stopped"
                    r.pop("error", None)
                    r.setdefault("log", []).append([round(time.time()), "已停止，已中断当前渲染（可点「↻ 继续生成」续拍）"])
                    save_json(AGENT_PATH, runs)
                    break
    except Exception as e:
        if run_id in AGENT_CANCEL:
            agent_update(run_id, status="stopped")
            agent_log(run_id, "已停止")
        else:
            agent_update(run_id, status="error", error=f"{type(e).__name__}: {e}")
    finally:
        AGENT_CANCEL.discard(run_id)


def agent_runs_get(run_id):
    return next(r for r in agent_runs() if r["id"] == run_id)


def _agent_dispatcher():
    while True:
        cfg, run_id, start, revise, plan_only = AGENT_QUEUE.get()
        try:
            agent_worker(cfg, run_id, start=start, revise=revise, plan_only=plan_only)
        except Exception:
            logging.exception("Agent task %s failed", run_id)
        finally:
            AGENT_QUEUE.task_done()


def enqueue_agent_task(cfg, run_id, start=0, revise=None, plan_only=False):
    global _AGENT_DISPATCHER
    with AGENT_DISPATCHER_LOCK:
        if _AGENT_DISPATCHER is None or not _AGENT_DISPATCHER.is_alive():
            _AGENT_DISPATCHER = threading.Thread(target=_agent_dispatcher, daemon=True)
            _AGENT_DISPATCHER.start()
    AGENT_QUEUE.put((cfg, run_id, start, revise, plan_only))


def agent_start(cfg, b):
    images = [i for i in b.get("images", []) if asset(i)["kind"] == "image"]
    if not b.get("instruction", "").strip():
        raise ValueError("请写一句你想要的短片")
    total = int(b.get("total", 30))
    if not 8 <= total <= int(cfg["agent"]["max_seconds"]):
        raise ValueError(f"短片长度要在 8 到 {cfg['agent']['max_seconds']} 秒之间")
    aspect = b.get("aspect", "auto")
    if not aspect or aspect == "auto":
        aspect = _resolve_auto_aspect(images)
    plan_only = bool(b.get("plan_only", False))
    run_id = uuid.uuid4().hex[:10]
    folder = folder_action({"action": "create", "name": "🤖 " + b["instruction"][:12]})[-1]["id"]
    run = {"id": run_id, "created": time.time(), "status": "queued", "instruction": b["instruction"], "images": images,
           "total": total, "aspect": aspect,
           "resolution": b.get("resolution", "720P"), "intensity": b.get("intensity", "off"), "skill": b.get("skill", ""),
           "chain": bool(b.get("chain", True)), "fast": bool(b.get("fast", True)), "folder": folder,
           "planner": b.get("planner") if b.get("planner") in VALID_PLANNERS else cfg["agent"]["provider"], "log": []}
    with AGENT_LOCK:
        runs = agent_runs()
        runs.insert(0, run)
        save_json(AGENT_PATH, runs)
    enqueue_agent_task(cfg, run_id, plan_only=plan_only)
    return run


def agent_confirm(cfg, b):
    """Start generating a run currently sitting in 'planned' (preview) state."""
    run_id = b.get("id")
    with AGENT_LOCK:
        runs = agent_runs()
        run = next((r for r in runs if r.get("id") == run_id), None)
        if run is None:
            raise ValueError("短片不存在")
        if run.get("status") != "planned":
            raise ValueError("只有待开拍的剧本可以确认开拍")
        plan_segs = (run.get("plan") or {}).get("segments")
        if not isinstance(plan_segs, list) or not plan_segs:
            raise ValueError("剧本为空，无法开拍")
        for aid in run.get("images") or []:
            asset(aid)
        run["segments"] = [{"status": "waiting"} for _ in plan_segs]
        run.update(status="queued", final=None)
        run.pop("error", None)
        run.setdefault("log", []).append([round(time.time()), "已确认剧本，开始逐段生成 🎬"])
        save_json(AGENT_PATH, runs)
    enqueue_agent_task(cfg, run_id, start=0, plan_only=False)
    return run


def agent_revise(cfg, b):
    run_id, message = b["id"], b["message"]
    plan_only = False
    with AGENT_LOCK:
        runs = agent_runs()
        run = next((r for r in runs if r["id"] == run_id), None)
        if run is None:
            raise ValueError("还没有规划可以改")
        if run["status"] in ("queued", "planning", "generating"):
            raise ValueError("这部短片还在做，等它好了再改（或先停止）")
        if not run.get("plan"):
            raise ValueError("还没有规划可以改")
        plan_only = run.get("status") == "planned"
        run.update(status="queued")
        run.pop("error", None)
        save_json(AGENT_PATH, runs)
    enqueue_agent_task(cfg, run_id, revise=message, plan_only=plan_only)
    return run


def agent_edit_segment(cfg, b):
    run_id = b.get("id")
    index = b.get("index")
    if type(index) is not int:
        raise ValueError("段落下标无效")
    try:
        seconds = float(b.get("seconds"))
    except (TypeError, ValueError, OverflowError):
        raise ValueError("秒数无效") from None
    action, end_state = b.get("action"), b.get("end_state")
    if not all(isinstance(text, str) and text.strip() for text in (action, end_state)):
        raise ValueError("动作和结尾状态不能为空")
    if "sound" in b and not isinstance(b["sound"], str):
        raise ValueError("声音必须是文本")
    if not 4 <= seconds <= 15:
        raise ValueError("每段秒数要在 4 到 15 秒之间")
    stay_planned = False
    with AGENT_LOCK:
        runs = agent_runs()
        run = next((r for r in runs if r.get("id") == run_id), None)
        if run is None:
            raise ValueError("短片不存在")
        if run.get("status") in ("queued", "planning", "generating"):
            raise ValueError("这部短片还在做，等它好了再编辑")
        plan = run.get("plan") or {}
        segs = plan.get("segments")
        if not isinstance(segs, list) or not 0 <= index < len(segs):
            raise ValueError("段落下标越界")
        stay_planned = run.get("status") == "planned"
        old_segments = run.get("segments") or []
        if not stay_planned and index > 0:
            if len(old_segments) < index or any(s.get("status") != "done" for s in old_segments[:index]):
                raise ValueError("前面的段落尚未生成完成，请先从更早的段落开始重拍")
            if run.get("chain", True) and not old_segments[index - 1].get("asset"):
                raise ValueError("前一段缺少衔接素材，请先从更早的段落开始重拍")
        total = round(sum(seconds if i == index else s["seconds"] for i, s in enumerate(segs)))
        if total > int(cfg["agent"]["max_seconds"]):
            raise ValueError("修改后的总时长超过短片最大时长")
        segs[index].update(action=action.strip(), seconds=seconds, end_state=end_state.strip())
        if "sound" in b:
            segs[index]["sound"] = b["sound"].strip()
        run["total"] = total
        if stay_planned:
            run["segments"] = [{"status": "waiting"} for _ in segs]
            run.setdefault("log", []).append([round(time.time()), f"已编辑第 {index + 1} 段剧本（尚未开拍）"])
        else:
            run["segments"] = old_segments[:index] + [{"status": "waiting"} for _ in segs[index:]]
            run.update(status="queued", final=None)
            run.pop("error", None)
            run.setdefault("log", []).append([round(time.time()), f"手动编辑第 {index + 1} 段，从该段起重新生成"])
        save_json(AGENT_PATH, runs)
    if not stay_planned:
        enqueue_agent_task(cfg, run_id, start=index)
    return run


def agent_retry(cfg, b):
    """Resume a failed/stopped run from its first incomplete segment, or re-plan if no plan exists."""
    run_id = b.get("id")
    requested_planner = b.get("planner")
    with AGENT_LOCK:
        runs = agent_runs()
        run = next((r for r in runs if r.get("id") == run_id), None)
        if run is None:
            raise ValueError("短片不存在")
        if run.get("status") in ("queued", "planning", "generating"):
            raise ValueError("这部短片还在运行中")
        if run.get("status") not in ("error", "stopped"):
            raise ValueError("只有失败或已停止的短片才能重试")
        for aid in run.get("images") or []:
            asset(aid)
        plan_segs = (run.get("plan") or {}).get("segments")
        if not isinstance(plan_segs, list) or not plan_segs:
            start = 0
            run["segments"] = []
            if requested_planner in VALID_PLANNERS:
                run["planner"] = requested_planner
            note = "重试：重新规划并生成"
        else:
            existing_assets = {item["id"] for item in library_index()}
            old_segs = run.get("segments") or []
            chain = bool(run.get("chain", True))
            start = 0
            while start < len(plan_segs):
                seg = old_segs[start] if start < len(old_segs) else None
                if not isinstance(seg, dict) or seg.get("status") != "done":
                    break
                if chain and seg.get("asset") not in existing_assets:
                    break
                start += 1
            if start >= len(plan_segs) and not any(s.get("clip") for s in old_segs[:start]):
                start = len(plan_segs) - 1
            run["segments"] = old_segs[:start] + [{"status": "waiting"} for _ in plan_segs[start:]]
            if start == len(plan_segs):
                note = "重试：所有片段已生成，重新拼接成片"
            else:
                note = f"断点续拍：保留前 {start} 段，从第 {start + 1} 段继续" if start > 0 else "重试：从第 1 段开始生成"
        run.update(status="queued", final=None)
        run.pop("error", None)
        run.setdefault("log", []).append([round(time.time()), note])
        save_json(AGENT_PATH, runs)
    enqueue_agent_task(cfg, run_id, start=start)
    return run


def agent_delete(cfg, run_id, *, delete_folder=False):
    with AGENT_LOCK:
        runs = agent_runs()
        run = next((r for r in runs if r["id"] == run_id), None)
        if run is not None:
            if run.get("status") in ("queued", "planning", "generating"):
                AGENT_CANCEL.add(run_id)
            save_json(AGENT_PATH, [r for r in runs if r["id"] != run_id])
    if run is not None:
        name = f"agent_{run_id}_full.mp4"
        # An edit or failed retry can clear final while the previous output is still on disk.
        has_final = (run.get("final") or {}).get("full_video") == name
        if LOCAL_OUTPUTS is not None:
            local = safe_local_file(LOCAL_OUTPUTS, name)
            if local is not None:
                has_final = has_final or local.is_file()
                local.unlink(missing_ok=True)
        drive = safe_local_file(OUTPUTS, name)
        if drive is not None and (has_final or drive.is_file()):
            unlink_on_drive(drive)
        notify_jobs_changed()
        for seg in run.get("segments") or []:
            if seg.get("job") and seg.get("status") != "done":
                try:
                    cancel_job(cfg, seg["job"])
                except Exception:
                    pass
        if delete_folder and run.get("folder"):
            with AGENT_IMPORT_LOCK:
                folder_action({"action": "delete", "id": run["folder"], "delete_assets": True}, cfg=cfg)
    return {"ok": True}



def agent_stop(run_id):
    with AGENT_LOCK:
        AGENT_CANCEL.add(run_id)
    notify_jobs_changed()
