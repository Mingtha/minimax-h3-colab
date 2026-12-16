"""Generation submission, refresh and lifecycle management."""
import logging
import random
import threading
import time
import uuid

from .comfy import (
    MONITOR, comfy, comfy_download, execution_error, free_comfy_memory, history_entry, prepare_comfy_mode, queue_prompt,
)
from .media import asset, conform, join_clips
from .rewriter import raw_prompt
from .store import (
    DEFAULT_STATS, JOBS_PATH, LIBRARY, OUTPUTS, STATS_PATH, comfy_input_dir, comfy_output_dir,
    load_config, load_json, safe_local_file, save_json,
)
from .workflows import (
    N_SAMPLER, N_SCHED, N_UNET, build_generate, check_image_wiring, collect, dims, estimate,
    image_dims, image_estimate, image_graph, image_refs, learn, learn_image, ph3_mode, saved_image, saved_video,
)


JOBS_LOCK = threading.Lock()
REFRESH_LOCK = threading.Lock()
JOBS_CHANGED = threading.Event()


def generate(cfg, req):
    mode = req.get("mode", "ref")
    if mode not in ("ref", "frames", "text"):
        raise ValueError("未知的模式")
    duration = float(req["seconds"])
    tagged, chosen, task, src = collect(cfg, req, req["prompt"])
    final_text = req.get("final_prompt") or raw_prompt(tagged, task, duration, chosen, src)

    auto_size = None
    if src:
        auto_size = (src["width"], src["height"])
    elif task in ("I2VA", "FL2VA", "L2VA"):
        first = chosen["image"][0]
        auto_size = (first.get("width"), first.get("height")) if first.get("width") else None
    size = dims(req["aspect"], req["resolution"], auto_size)

    job_id = uuid.uuid4().hex[:12]
    src_job = None
    if src:
        tail = f"h3t_tail_{job_id}.mp4"
        conform(LIBRARY / src["file"], comfy_input_dir(cfg, required=True) / tail, *size, src.get("has_audio"),
                tail=cfg["extend"]["tail_seconds"])
        src_job = {"tail_name": tail}
    wf, seed = build_generate(cfg, final_text, chosen, task, req, size, src_job)
    prepare_comfy_mode(cfg, "video")
    prompt_id = queue_prompt(cfg, wf)
    job = {"id": prompt_id, "created": time.time(), "status": "queued", "mode": mode, "task": task,
           "prompt": req["prompt"], "final_prompt": final_text, "seed": seed, "aspect": req["aspect"],
           "resolution": req["resolution"], "width": size[0], "height": size[1], "seconds": req["seconds"],
           "intensity": req.get("intensity", "off"), "skill": req.get("skill") or "", "tray": req.get("tray", []),
           "first_id": req.get("first_id"), "last_id": req.get("last_id"),
           "fast": bool(req.get("fast", True)), "unet": wf[N_UNET]["inputs"]["unet_name"], "steps": wf[N_SCHED]["inputs"]["steps"],
           "transition_step": wf[N_SAMPLER]["inputs"]["transition_step"]}
    if src:
        job["extend"] = {"source_id": src["id"], "source_name": src["name"], "tail": src_job["tail_name"],
                         "has_audio": src.get("has_audio", False)}
    with JOBS_LOCK:
        jobs = load_json(JOBS_PATH, [])
        jobs.insert(0, job)
        save_json(JOBS_PATH, jobs)
    JOBS_CHANGED.set()
    return job


def generate_image(cfg, req):
    if not req.get("prompt", "").strip():
        raise ValueError("请先写一段描述喔")
    if not cfg["image"].get("installed", True):  # Colab: the picture models are an optional download
        raise ValueError("这台还没有安装生图模型：回到 Colab 第 ② 个单元格勾选「INSTALL_IMAGE」再执行一次，然后重新运行 ③")
    tagged, refs = image_refs(req, req["prompt"], cfg=cfg)
    final_text = req.get("final_prompt") or tagged
    w, h = image_dims(req.get("aspect", "auto"), req.get("image_size", "1.3K"), refs)
    seed = req.get("seed")
    seed = int(seed) if seed not in (None, "", -1) else random.randint(0, 2**48)
    wf = image_graph(cfg, final_text, w, h, refs, seed)
    prepare_comfy_mode(cfg, "image")
    prompt_id = queue_prompt(cfg, wf)
    job = {"id": prompt_id, "created": time.time(), "status": "queued", "mode": "image",
           "task": "Edit" if refs else "T2I", "prompt": req["prompt"], "final_prompt": final_text, "seed": seed,
           "aspect": req.get("aspect", "auto"), "image_size": req.get("image_size", "1.3K"), "width": w, "height": h,
           "tray": req.get("tray", []), "refs": [r["comfy_name"] for r in refs],
           "engine": cfg["image"].get("engine", "qwen"),
           "steps": 8 if ph3_mode(cfg) else int(cfg["image"]["steps"])}
    with JOBS_LOCK:
        jobs = load_json(JOBS_PATH, [])
        jobs.insert(0, job)
        save_json(JOBS_PATH, jobs)
    JOBS_CHANGED.set()
    return job


def finish_extend(cfg, job):
    """Join the source and the new clip, adding a silent track if needed."""
    part = OUTPUTS / f"{job['id']}_part.mp4"
    full_src = OUTPUTS / f"{job['id']}_src.mp4"
    try:
        src = asset(job["extend"]["source_id"])
        OUTPUTS.mkdir(exist_ok=True)
        comfy_download(cfg, job["video"], part)
        name = f"{job['id']}_full.mp4"
        first = LIBRARY / src["file"]
        width, height = job["width"], job["height"]
        if not src.get("has_audio", False):
            conform(first, full_src, width, height, False)
            first = full_src
        join_clips(first, part, OUTPUTS / name, width=width, height=height, first_has_audio=True)
        return name
    finally:
        for path in (part, full_src):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        clean_extend_tail(cfg, job)


def clean_extend_tail(cfg, job):
    tail = (job.get("extend") or {}).get("tail")
    inp = comfy_input_dir(cfg)
    if tail and inp is not None:
        try:
            path = safe_local_file(inp, tail)
            if path is not None:
                path.unlink(missing_ok=True)
        except OSError:
            pass


def was_interrupted(entry):
    status = entry.get("status", {})
    return status.get("status_str") == "execution_interrupted" or any(
        name == "execution_interrupted" for name, _ in status.get("messages", [])
    )


def _job_file_refs(job):
    refs = set()
    if job.get("full_video"):
        refs.add(("outputs", "", str(job["full_video"])))
    for key in ("video", "image"):
        info = job.get(key)
        if isinstance(info, dict) and info.get("filename") and info.get("type", "output") == "output":
            refs.add(("comfy_output", str(info.get("subfolder") or ""), str(info["filename"])))
    return refs


def delete_job(cfg, job_id):
    with REFRESH_LOCK:
        with JOBS_LOCK:
            jobs = load_json(JOBS_PATH, [])
            job = next((j for j in jobs if j["id"] == job_id), None)
            remaining = [j for j in jobs if j["id"] != job_id]
            if job is not None:
                save_json(JOBS_PATH, remaining)
        JOBS_CHANGED.set()
        if job is None:
            return {"ok": True, "deleted_files": 0, "failed_files": []}

        if job.get("status") in ("queued", "running"):
            try:
                q = comfy(cfg, "/queue")
                if any(item[1] == job_id for item in q.get("queue_pending", [])):
                    comfy(cfg, "/queue", {"delete": [job_id]}, expect_json=False)
                    q = comfy(cfg, "/queue")
                if any(item[1] == job_id for item in q.get("queue_running", [])):
                    comfy(cfg, "/interrupt", {"prompt_id": job_id}, expect_json=False)
            except Exception:
                pass

        shared = set()
        for other in remaining:
            shared.update(_job_file_refs(other))

        out_dir = comfy_output_dir(cfg)
        deleted = 0
        failed = []
        for kind, subfolder, filename in _job_file_refs(job) - shared:
            if kind == "outputs":
                target = safe_local_file(OUTPUTS, filename)
            elif out_dir is not None:
                target = safe_local_file(out_dir, subfolder, filename)
            else:
                target = None
            if target is None or not target.is_file():
                continue
            try:
                target.unlink()
                deleted += 1
            except FileNotFoundError:
                pass
            except OSError as exc:
                failed.append(f"{filename}: {exc}")

        clean_extend_tail(cfg, job)
        return {"ok": True, "deleted_files": deleted, "failed_files": failed}


def cancel_job(cfg, job_id):
    # Serialize cancellation with refresh so an in-flight history check cannot overwrite it.
    with REFRESH_LOCK:
        with JOBS_LOCK:
            job = next((j for j in load_json(JOBS_PATH, []) if j["id"] == job_id), None)
        if job is None:
            raise ValueError("找不到要停止的任务")
        if job["status"] == "cancelled":
            return job
        if job["status"] not in ("queued", "running"):
            raise ValueError("任务已结束或正在接回原片")

        q = comfy(cfg, "/queue")
        if any(item[1] == job_id for item in q.get("queue_pending", [])):
            comfy(cfg, "/queue", {"delete": [job_id]}, expect_json=False)
            # The prompt may have started between reading the queue and deleting it.
            q = comfy(cfg, "/queue")
        if any(item[1] == job_id for item in q.get("queue_running", [])):
            comfy(cfg, "/interrupt", {"prompt_id": job_id}, expect_json=False)
        elif any(item[1] == job_id for item in q.get("queue_pending", [])):
            raise ValueError("任务仍在排队，请重试停止")
        entry = history_entry(cfg, job_id)
        if entry and not was_interrupted(entry):
            raise ValueError("任务已结束")

        with JOBS_LOCK:
            jobs = load_json(JOBS_PATH, [])
            for current in jobs:
                if current["id"] == job_id:
                    current.update(status="cancelled", finished=time.time())
                    current.pop("progress", None)
                    job = current
                    break
            save_json(JOBS_PATH, jobs)
        clean_extend_tail(cfg, job)
        JOBS_CHANGED.set()
        return job


def refresh_jobs(cfg):
    # Serialize background and synchronous refreshes so each extension is joined once.
    with REFRESH_LOCK:
        return _refresh_jobs(cfg)


def _refresh_jobs(cfg):
    jobs = load_json(JOBS_PATH, [])
    pending = [j for j in jobs if j["status"] in ("queued", "running")]
    if pending:
        before = {job["id"]: dict(job) for job in pending}
        try:
            q = comfy(cfg, "/queue")
        except OSError:
            return get_jobs_snapshot(cfg)
        running = {item[1] for item in q.get("queue_running", [])}
        queued = {item[1] for item in q.get("queue_pending", [])}
        joining = []
        for job in pending:
            try:
                entry = history_entry(cfg, job["id"])
            except OSError:
                continue
            if entry and was_interrupted(entry):
                job.update(status="cancelled", finished=time.time())
                job.pop("progress", None)
                clean_extend_tail(cfg, job)
                continue
            if entry and job.get("mode") == "image":
                learn_image(MONITOR.snapshot(job["id"]))
                if entry["status"].get("status_str") == "error":
                    job.update(status="error", error=execution_error(entry))
                    continue
                miswired = check_image_wiring(entry, [{"comfy_name": n} for n in job.get("refs", [])])
                job.update(image=saved_image(entry), finished=time.time(), status="done")
                if miswired:
                    job.update(status="error", error=miswired)
                continue
            if entry:
                st = MONITOR.snapshot(job["id"])
                if st:
                    learn(job, st)
                if entry["status"].get("status_str") == "error":
                    job.update(status="error", error=execution_error(entry))
                    continue
                job.update(video=saved_video(entry), finished=time.time())
                if job.get("extend") and job["video"]:
                    job["status"] = "joining"
                    joining.append(dict(job))
                else:
                    job["status"] = "done"
            elif job["id"] in running:
                job["status"] = "running"
            elif entry is None and job["id"] not in queued and time.time() - float(job.get("created", 0)) > 15:
                job.update(status="error", error="任务已从 ComfyUI 队列消失（可能因服务重启）", finished=time.time())
                job.pop("progress", None)
                clean_extend_tail(cfg, job)
        completed_any = any(j["status"] not in ("queued", "running") for j in pending)
        changed = {job["id"]: job for job in pending if job != before[job["id"]]}
        if changed:
            with JOBS_LOCK:
                stored = load_json(JOBS_PATH, [])
                ids = {job["id"] for job in stored}
                if ids.intersection(changed):
                    save_json(JOBS_PATH, [changed.get(job["id"], job) for job in stored])
            for job in joining:
                if job["id"] in ids:
                    threading.Thread(target=join_worker, args=(cfg, job), daemon=True).start()
        if completed_any and cfg.get("free_after_rewrite") and not running and not queued:
            free_comfy_memory(cfg, unload_models=False)
    return get_jobs_snapshot(cfg)


def get_jobs_snapshot(cfg):
    jobs = load_json(JOBS_PATH, [])
    stats = load_json(STATS_PATH, DEFAULT_STATS)
    for job in jobs:
        job.pop("progress", None)
        if job["status"] in ("queued", "running"):
            est = image_estimate if job.get("mode") == "image" else estimate
            stage, percent, eta = est(job, MONITOR.snapshot(job["id"]), stats)
            job["progress"] = {"stage": stage, "percent": percent, "eta": round(eta) if eta is not None else None,
                               "live": MONITOR.connected}
        elif job["status"] == "joining":
            job["progress"] = {"stage": "join", "percent": 99, "eta": 5, "live": True}
    return jobs


def join_worker(cfg, job):
    try:
        update = {"status": "done", "full_video": finish_extend(cfg, job)}
    except Exception as e:
        update = {"status": "done", "join_error": f"接回原片失败：{e}"}
    orphan = None
    with JOBS_LOCK:
        jobs = load_json(JOBS_PATH, [])
        target = next((j for j in jobs if j["id"] == job["id"]), None)
        if target is not None:
            target.update(update)
            save_json(JOBS_PATH, jobs)
        else:
            orphan = update.get("full_video")
    if orphan:
        path = safe_local_file(OUTPUTS, orphan)
        if path is not None and path.is_file():
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


def recover_stale_jobs(cfg):
    with JOBS_LOCK:
        jobs = load_json(JOBS_PATH, [])
        changed = False
        for job in jobs:
            if job.get("status") == "joining":
                job.update(status="error", error="服务重启导致接回原片中断", finished=time.time())
                job.pop("progress", None)
                clean_extend_tail(cfg, job)
                changed = True
        if changed:
            save_json(JOBS_PATH, jobs)


class JobRefresher(threading.Thread):
    def __init__(self, interval=1.75):
        super().__init__(daemon=True, name="toybox-job-refresher")
        self.interval = interval

    def run(self):
        while True:
            JOBS_CHANGED.clear()
            active = True
            try:
                active = any(job["status"] in ("queued", "running") for job in load_json(JOBS_PATH, []))
                if active:
                    active = any(job["status"] in ("queued", "running") for job in refresh_jobs(load_config()))
            except Exception:
                logging.exception("Could not refresh Toybox jobs")
            JOBS_CHANGED.wait(self.interval if active else None)
