"""Generation submission, refresh and lifecycle management."""
import logging
import math
import queue
import random
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .comfy import (
    MONITOR, cancel_prompt, comfy, comfy_download, execution_error, free_comfy_memory, history_entry, prepare_comfy_mode,
    queue_prompt,
)
from .media import asset, conform, join_clips
from .rewriter import raw_prompt, rewrite, rewrite_image_prompt
from .store import (
    DEFAULT_STATS, DRIVE_OUTPUT_DIR, JOBS_PATH, LIBRARY, LOCAL_OUTPUTS, OUTPUTS, STATS_PATH, atomic_copy_file,
    comfy_input_dir, comfy_output_dir, load_config, load_json, local_comfy_output, resolve_library_file,
    safe_local_file, save_json, sync_comfy_output_to_drive, sync_file_to_drive, unlink_on_drive,
)
from .workflows import (
    N_SAMPLER, N_SCHED, N_UNET, build_generate, check_image_wiring, collect, dims, estimate,
    extend_source, image_dims, image_estimate, image_graph, image_refs, learn, learn_image, ph3_mode, saved_image,
    saved_video,
)


JOBS_LOCK = threading.Lock()
REFRESH_LOCK = threading.Lock()
JOBS_CHANGED = threading.Event()
_JOB_STATE_COND = threading.Condition()
_JOB_STATE_SEQ = 0
REWRITE_QUEUE = queue.Queue()
REWRITE_CANCEL = set()
RETRYING_IDS = set()
REWRITE_DISPATCHER_LOCK = threading.Lock()
_REWRITE_DISPATCHER = None
EXTEND_SOURCE_LOCK = threading.RLock()
EXTEND_SOURCE_USERS = {}


@contextmanager
def hold_extend_source(cfg, source_job_id):
    if not source_job_id:
        yield
        return
    with EXTEND_SOURCE_LOCK:
        EXTEND_SOURCE_USERS[source_job_id] = EXTEND_SOURCE_USERS.get(source_job_id, 0) + 1
    try:
        yield
    finally:
        with EXTEND_SOURCE_LOCK:
            EXTEND_SOURCE_USERS[source_job_id] -= 1
            if not EXTEND_SOURCE_USERS[source_job_id]:
                del EXTEND_SOURCE_USERS[source_job_id]
                clean_extend_tail(cfg, {"extend": {"source_job_id": source_job_id}})


def notify_jobs_changed(*, wake_refresher=True):
    global _JOB_STATE_SEQ
    if wake_refresher:
        JOBS_CHANGED.set()
    with _JOB_STATE_COND:
        _JOB_STATE_SEQ += 1
        _JOB_STATE_COND.notify_all()


def job_state_seq():
    with _JOB_STATE_COND:
        return _JOB_STATE_SEQ


def wait_jobs_change(seen_seq, timeout=2.0):
    with _JOB_STATE_COND:
        if _JOB_STATE_SEQ != seen_seq:
            return _JOB_STATE_SEQ
        _JOB_STATE_COND.wait(timeout)
        return _JOB_STATE_SEQ


MONITOR.add_terminal_listener(notify_jobs_changed)


def _prompt_id(job) -> str:
    return job.get("prompt_id") or job["id"]


def _enqueue_rewrite(kind, job_id, cfg, req):
    global _REWRITE_DISPATCHER
    with REWRITE_DISPATCHER_LOCK:
        if _REWRITE_DISPATCHER is None or not _REWRITE_DISPATCHER.is_alive():
            _REWRITE_DISPATCHER = threading.Thread(target=_rewrite_dispatcher, daemon=True, name="toybox-rewriter")
            _REWRITE_DISPATCHER.start()
        REWRITE_QUEUE.put((kind, job_id, cfg, req))


def _rewrite_dispatcher():
    while True:
        item = REWRITE_QUEUE.get()
        try:
            _, _, cfg, req = item
            with hold_extend_source(cfg, req.get("extend_job_id")):
                _rewrite_worker(*item)
        except Exception:
            logging.exception("Could not update Toybox rewrite job")
        finally:
            REWRITE_QUEUE.task_done()


def _insert_job(job, cfg, req):
    with JOBS_LOCK:
        jobs = load_json(JOBS_PATH, [])
        jobs.insert(0, job)
        save_json(JOBS_PATH, jobs)
        if job["status"] == "rewriting":
            _enqueue_rewrite("image" if job["mode"] == "image" else "video", job["id"], cfg, req)
    notify_jobs_changed()
    return job


def _build_video(cfg, req, job, final_text, chosen, src, tail):
    size = (job["width"], job["height"])
    wf, seed = build_generate(cfg, final_text, chosen, job["task"], req, size, {"tail_name": tail} if src else None)
    if src:
        source_path = Path(src["path"]) if src.get("path") else (resolve_library_file(cfg, src["file"]) or (LIBRARY / src["file"]))
        conform(source_path, comfy_input_dir(cfg, required=True) / tail, *size, src.get("has_audio"),
                tail=cfg["extend"]["tail_seconds"])
    return wf, {"seed": seed, "unet": wf[N_UNET]["inputs"]["unet_name"], "steps": wf[N_SCHED]["inputs"]["steps"],
                "transition_step": wf[N_SAMPLER]["inputs"].get("transition_step", 0)}


def generate(cfg, req):
    source_job_id = req.get("extend_job_id") if req.get("mode", "ref") == "ref" else None
    with hold_extend_source(cfg, source_job_id):
        return _generate(cfg, req)


def _generate(cfg, req):
    mode = req.get("mode", "ref")
    if mode not in ("ref", "frames", "text"):
        raise ValueError("未知的模式")
    duration = float(req["seconds"])
    tagged, chosen, task, src = collect(cfg, req, req["prompt"])

    auto_size = None
    if src:
        auto_size = (src["width"], src["height"])
    elif task in ("I2VA", "FL2VA", "L2VA"):
        first = chosen["image"][0]
        auto_size = (first.get("width"), first.get("height")) if first.get("width") else None
    size = dims(req["aspect"], req["resolution"], auto_size)
    job = {"mode": mode, "task": task, "prompt": req["prompt"], "aspect": req["aspect"],
           "resolution": req["resolution"], "width": size[0], "height": size[1], "seconds": req["seconds"],
           "intensity": req.get("intensity", "off"), "skill": req.get("skill") or "", "tray": req.get("tray", []),
           "first_id": req.get("first_id"), "last_id": req.get("last_id"), "fast": bool(req.get("fast", True))}
    if src:
        job["extend"] = {"source_id": src["id"], "source_name": src["name"], "has_audio": src.get("has_audio", False)}
        if src.get("job_id"):
            job["extend"]["source_job_id"] = src["job_id"]
        if bool(req.get("skip_join", False)):
            job["extend"]["skip_join"] = True
    if req.get("rewrite") and not req.get("final_prompt"):
        seed = int(req["seed"]) if req.get("seed") not in (None, "") else -1
        job.update(id="rw_" + uuid.uuid4().hex[:10], status="rewriting", created=time.time(),
                   rewrite_started=None, final_prompt="", seed=random.randint(0, 2**48) if seed == -1 else seed,
                   unet=req.get("unet") or cfg.get("unet"))
        return _insert_job(job, cfg, req)

    final_text = req.get("final_prompt") or raw_prompt(tagged, task, duration, chosen, src)
    tail = f"h3t_tail_{uuid.uuid4().hex[:12]}.mp4" if src else None
    if src:
        job["extend"]["tail"] = tail
    try:
        wf, details = _build_video(cfg, req, job, final_text, chosen, src, tail)
        prepare_comfy_mode(cfg, "video")
        prompt_id = queue_prompt(cfg, wf)
    except Exception:
        if src:
            clean_extend_tail(cfg, job)
        raise
    queued_at = time.time()
    job.update(id=prompt_id, created=queued_at, queued_at=queued_at, status="queued", final_prompt=final_text, **details)
    return _insert_job(job, cfg, req)


def generate_image(cfg, req):
    if not req.get("prompt", "").strip():
        raise ValueError("请先写一段描述喔")
    needs_rewrite = req.get("rewrite") and not req.get("final_prompt")
    if needs_rewrite and cfg["rewriter"].get("provider", "local") not in ("gemini", "openai"):
        raise ValueError("图片的提示词改写要用 Gemini 或 OpenAI 端点（本地 9B 是视频专用的改写模型）")
    tagged, refs = image_refs(req, req["prompt"], cfg=cfg)
    w, h = image_dims(req.get("aspect", "auto"), req.get("image_size", "1.3K"), refs)
    seed = req.get("seed")
    seed = int(seed) if seed not in (None, "", -1) else random.randint(0, 2**48)
    job = {"mode": "image", "task": "Edit" if refs else "T2I", "prompt": req["prompt"], "seed": seed,
           "aspect": req.get("aspect", "auto"), "image_size": req.get("image_size", "1.3K"), "width": w, "height": h,
           "tray": req.get("tray", []), "refs": [r["comfy_name"] for r in refs],
           "engine": cfg["image"].get("engine", "qwen"),
           "steps": 8 if ph3_mode(cfg) else int(cfg["image"]["steps"])}
    if needs_rewrite:
        job.update(id="rw_" + uuid.uuid4().hex[:10], status="rewriting", created=time.time(),
                   rewrite_started=None, final_prompt="")
        return _insert_job(job, cfg, req)

    final_text = req.get("final_prompt") or tagged
    wf = image_graph(cfg, final_text, w, h, refs, seed)
    prepare_comfy_mode(cfg, "image")
    prompt_id = queue_prompt(cfg, wf)
    queued_at = time.time()
    job.update(id=prompt_id, created=queued_at, queued_at=queued_at, status="queued", final_prompt=final_text)
    return _insert_job(job, cfg, req)


def _rewrite_worker(kind, job_id, cfg, req):
    def rewrite_target(jobs):
        if job_id in REWRITE_CANCEL:
            return None
        return next((job for job in jobs if job["id"] == job_id and job["status"] == "rewriting"), None)

    def is_cancelled():
        with JOBS_LOCK:
            return rewrite_target(load_json(JOBS_PATH, [])) is None

    def update_rewrite_state(state):
        with JOBS_LOCK:
            jobs = load_json(JOBS_PATH, [])
            target = rewrite_target(jobs)
            if target is not None and target.get("rewrite_state") != state:
                target["rewrite_state"] = state
                target["rewrite_started"] = time.time() if state == "running" else None
                save_json(JOBS_PATH, jobs)
            return target

    prompt_id = tail = None
    try:
        initial_state = "waiting_comfy" if cfg["rewriter"].get("provider", "local") == "local" else "running"
        job = update_rewrite_state(initial_state)
        if job is None:
            return

        if kind == "image":
            tagged, refs = image_refs(req, req["prompt"], cfg=cfg)
            final_text = rewrite_image_prompt(cfg, tagged, refs)
        else:
            final_text = rewrite(cfg, req, cancel_check=is_cancelled, on_queue_state=update_rewrite_state)["prompt"]
        if is_cancelled():
            return
        if not (final_text or "").strip():
            raise RuntimeError("改写器返回了空提示词")

        if kind == "image":
            wf = image_graph(cfg, final_text, job["width"], job["height"], refs, job["seed"])
            details = {"refs": [r["comfy_name"] for r in refs]}
        else:
            _, chosen, _, src = collect(cfg, req, req["prompt"])
            if src:
                tail = f"h3t_tail_{job_id}.mp4"
                job["extend"]["tail"] = tail
            wf, details = _build_video(cfg, dict(req, seed=job["seed"]), job, final_text, chosen, src, tail)
            if tail:
                details["extend"] = job["extend"]
        prepare_comfy_mode(cfg, kind)
        if is_cancelled():
            return
        prompt_id = queue_prompt(cfg, wf)
        if is_cancelled():
            return

        with REFRESH_LOCK, JOBS_LOCK:
            jobs = load_json(JOBS_PATH, [])
            target = rewrite_target(jobs)
            if target is None:
                return
            target.update(status="queued", prompt_id=prompt_id, queued_at=time.time(), final_prompt=final_text, **details)
            target.pop("rewrite_started", None)
            target.pop("rewrite_state", None)
            save_json(JOBS_PATH, jobs)
            prompt_id = tail = None  # The persisted job now owns the ComfyUI prompt and extension tail.
        notify_jobs_changed()
    except Exception as e:
        with JOBS_LOCK:
            jobs = load_json(JOBS_PATH, [])
            target = rewrite_target(jobs)
            if target is not None:
                target.update(status="error", error=f"提示词改写失败：{e}", finished=time.time())
                target.pop("rewrite_started", None)
                target.pop("rewrite_state", None)
                save_json(JOBS_PATH, jobs)
                notify_jobs_changed()
    finally:
        with JOBS_LOCK:
            REWRITE_CANCEL.discard(job_id)
        if prompt_id is not None:
            cancel_prompt(cfg, prompt_id)
        if tail is not None:
            clean_extend_tail(cfg, job)


def finish_extend(cfg, job):
    """Join the source and the new clip on local SSD, then copy the final video atomically to OUTPUTS."""
    source_job_id = job["extend"].get("source_job_id")
    src = extend_source({"extend_job_id": source_job_id}, cfg=cfg) if source_job_id else asset(job["extend"]["source_id"])
    name = f"{job['id']}_full.mp4"
    width, height = job["width"], job["height"]
    with tempfile.TemporaryDirectory(prefix="h3t-ext-") as work:
        work_dir = Path(work)
        part = local_comfy_output(cfg, job["video"])
        if part is None:
            part = work_dir / f"{job['id']}_part.mp4"
            comfy_download(cfg, job["video"], part)
        first = Path(src["path"]) if src.get("path") else (resolve_library_file(cfg, src["file"]) or (LIBRARY / src["file"]))
        if not src.get("has_audio", False):
            full_src = work_dir / f"{job['id']}_src.mp4"
            conform(first, full_src, width, height, False)
            first = full_src
        joined = work_dir / name
        join_clips(first, part, joined, width=width, height=height, first_has_audio=True)
        if LOCAL_OUTPUTS is not None:
            LOCAL_OUTPUTS.mkdir(parents=True, exist_ok=True)
            local_full = LOCAL_OUTPUTS / name
            atomic_copy_file(joined, local_full)
            sync_file_to_drive(local_full, OUTPUTS / name)
        else:
            OUTPUTS.mkdir(exist_ok=True)
            atomic_copy_file(joined, OUTPUTS / name)
    return name


def clean_extend_tail(cfg, job):
    extension = job.get("extend") or {}
    tail = extension.get("tail")
    source_job_id = extension.get("source_job_id")
    inp = comfy_input_dir(cfg)
    if inp is None:
        return

    def remove(name):
        try:
            path = safe_local_file(inp, name)
            if path is not None:
                path.unlink(missing_ok=True)
        except OSError:
            pass

    if tail:
        remove(tail)
    if source_job_id:
        # The last frame and downloaded source can be shared by several jobs.
        with EXTEND_SOURCE_LOCK:
            if EXTEND_SOURCE_USERS.get(source_job_id) or any(
                other["id"] != job.get("id")
                and other.get("status") in ("rewriting", "queued", "running", "joining")
                and (other.get("extend") or {}).get("source_job_id") == source_job_id
                for other in load_json(JOBS_PATH, [])
            ):
                return
            remove(f"h3t_last_job_{source_job_id}.jpg")
            remove(f"h3t_prev_{source_job_id}.mp4")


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


def _stop_rewrite(job_id, *, delete=False):
    # A rewrite can be stopped while refresh is waiting on ComfyUI.
    with JOBS_LOCK:
        jobs = load_json(JOBS_PATH, [])
        job = next((j for j in jobs if j["id"] == job_id and j["status"] == "rewriting"), None)
        if job is None:
            return None
        if delete:
            jobs.remove(job)
        else:
            job.update(status="cancelled", finished=time.time())
            job.pop("rewrite_started", None)
            job.pop("rewrite_state", None)
        save_json(JOBS_PATH, jobs)
        REWRITE_CANCEL.add(job_id)
    notify_jobs_changed()
    return job


def delete_job(cfg, job_id):
    if _stop_rewrite(job_id, delete=True) is not None:
        return {"ok": True, "deleted_files": 0, "failed_files": []}
    with REFRESH_LOCK:
        with JOBS_LOCK:
            jobs = load_json(JOBS_PATH, [])
            job = next((j for j in jobs if j["id"] == job_id), None)
            remaining = [j for j in jobs if j["id"] != job_id]
            if job is not None:
                save_json(JOBS_PATH, remaining)
        notify_jobs_changed()
        if job is None:
            return {"ok": True, "deleted_files": 0, "failed_files": []}

        if job.get("status") in ("queued", "running"):
            cancel_prompt(cfg, _prompt_id(job))

        shared = set()
        for other in remaining:
            shared.update(_job_file_refs(other))

        out_dir = comfy_output_dir(cfg)
        deleted = 0
        failed = []
        for kind, subfolder, filename in _job_file_refs(job) - shared:
            local_targets = []
            drive_target = None
            if kind == "outputs":
                if LOCAL_OUTPUTS is not None and LOCAL_OUTPUTS.is_dir():
                    local_targets.append(safe_local_file(LOCAL_OUTPUTS, filename))
                drive_target = safe_local_file(OUTPUTS, filename)
            else:
                if out_dir is not None:
                    local_targets.append(safe_local_file(out_dir, subfolder, filename))
                if DRIVE_OUTPUT_DIR is not None and DRIVE_OUTPUT_DIR.is_dir():
                    drive_target = safe_local_file(DRIVE_OUTPUT_DIR, subfolder, filename)
            removed_any = False
            for target in local_targets:
                if target is None or not target.is_file():
                    continue
                try:
                    target.unlink()
                    removed_any = True
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    failed.append(f"{filename}: {exc}")
            if drive_target is not None:
                if drive_target not in local_targets:
                    if DRIVE_OUTPUT_DIR is not None or LOCAL_OUTPUTS is not None:
                        unlink_on_drive(drive_target)
                        removed_any = True
                    elif drive_target.is_file():
                        try:
                            drive_target.unlink()
                            removed_any = True
                        except FileNotFoundError:
                            pass
                        except OSError as exc:
                            failed.append(f"{filename}: {exc}")
            if removed_any:
                deleted += 1

        clean_extend_tail(cfg, job)
        return {"ok": True, "deleted_files": deleted, "failed_files": failed}


def cancel_job(cfg, job_id):
    stopped = _stop_rewrite(job_id)
    if stopped is not None:
        return stopped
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

        prompt_id = _prompt_id(job)
        q = comfy(cfg, "/queue")
        if any(item[1] == prompt_id for item in q.get("queue_pending", [])):
            comfy(cfg, "/queue", {"delete": [prompt_id]}, expect_json=False)
            # The prompt may have started between reading the queue and deleting it.
            q = comfy(cfg, "/queue")
        if any(item[1] == prompt_id for item in q.get("queue_running", [])):
            comfy(cfg, "/interrupt", {"prompt_id": prompt_id}, expect_json=False)
        elif any(item[1] == prompt_id for item in q.get("queue_pending", [])):
            raise ValueError("任务仍在排队，请重试停止")
        entry = history_entry(cfg, prompt_id)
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
        notify_jobs_changed()
        return job


def retry_job(cfg, job_id):
    with JOBS_LOCK:
        if job_id in RETRYING_IDS:
            raise ValueError("该任务正在重试中，请稍候")
        job = next((j for j in load_json(JOBS_PATH, []) if j["id"] == job_id), None)
        if job is None:
            raise ValueError("找不到要重试的任务")
        if job.get("status") not in ("error", "cancelled"):
            raise ValueError("只有失败或已取消的任务才能重试")
        RETRYING_IDS.add(job_id)
    try:
        mode = job.get("mode", "ref")
        req = {
            "mode": mode,
            "prompt": job.get("prompt", ""),
            "aspect": job.get("aspect", "auto"),
            "tray": job.get("tray") or [],
            "seed": job.get("seed"),
        }
        final_prompt = (job.get("final_prompt") or "").strip()
        if final_prompt:
            req["final_prompt"] = job["final_prompt"]
        elif str(job.get("id", "")).startswith("rw_"):
            req["rewrite"] = True

        if mode == "image":
            req["image_size"] = job.get("image_size", "1.3K")
            new_job = generate_image(cfg, req)
        else:
            req.update({
                "resolution": job.get("resolution", "720P"),
                "seconds": job.get("seconds", 5),
                "intensity": job.get("intensity", "off"),
                "skill": job.get("skill") or "",
                "first_id": job.get("first_id"),
                "last_id": job.get("last_id"),
                "fast": bool(job.get("fast", True)),
            })
            extension = job.get("extend") or {}
            if extension.get("source_job_id"):
                req.update(extend_job_id=extension["source_job_id"], skip_join=bool(extension.get("skip_join", False)))
            new_job = generate(cfg, req)
        delete_job(cfg, job_id)
        return new_job
    finally:
        with JOBS_LOCK:
            RETRYING_IDS.discard(job_id)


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
        joining, cleanup = [], []
        for job in pending:
            prompt_id = _prompt_id(job)
            try:
                entry = history_entry(cfg, prompt_id)
            except OSError:
                continue
            if entry and was_interrupted(entry):
                job.update(status="cancelled", finished=time.time())
                job.pop("progress", None)
                cleanup.append(job)
                continue
            if entry and job.get("mode") == "image":
                st = MONITOR.snapshot(prompt_id)
                learn_image(st)
                if entry["status"].get("status_str") == "error":
                    job.update(status="error", error=execution_error(entry))
                    continue
                finished = time.time()
                miswired = check_image_wiring(entry, [{"comfy_name": n} for n in job.get("refs", [])])
                img_info = saved_image(entry)
                job.update(image=img_info, finished=finished, status="done")
                if st and st.get("started"):
                    job["elapsed"] = round(max(0.0, (st.get("finished") or finished) - st["started"]), 1)
                if miswired:
                    job.update(status="error", error=miswired)
                elif img_info:
                    sync_comfy_output_to_drive(cfg, img_info)
                continue
            if entry:
                st = MONITOR.snapshot(prompt_id)
                if st:
                    learn(job, st)
                if entry["status"].get("status_str") == "error":
                    job.update(status="error", error=execution_error(entry))
                    cleanup.append(job)
                    continue
                finished = time.time()
                vid_info = saved_video(entry)
                job.update(video=vid_info, finished=finished)
                if st and st.get("started"):
                    job["elapsed"] = round(max(0.0, (st.get("finished") or finished) - st["started"]), 1)
                if vid_info:
                    sync_comfy_output_to_drive(cfg, vid_info)
                if job.get("extend") and vid_info and not job["extend"].get("skip_join"):
                    job["status"] = "joining"
                    joining.append(dict(job))
                else:
                    if job.get("extend"):
                        cleanup.append(job)
                    job["status"] = "done"
            elif prompt_id in running:
                job["status"] = "running"
            elif prompt_id not in queued and time.time() - float(job.get("queued_at") or job.get("created", 0)) > 15:
                job.update(status="error", error="任务已从 ComfyUI 队列消失（可能因服务重启）", finished=time.time())
                job.pop("progress", None)
                cleanup.append(job)
        completed_any = any(j["status"] not in ("queued", "running") for j in pending)
        changed = {job["id"]: job for job in pending if job != before[job["id"]]}
        if changed:
            with JOBS_LOCK:
                stored = load_json(JOBS_PATH, [])
                ids = {job["id"] for job in stored}
                if ids.intersection(changed):
                    save_json(JOBS_PATH, [changed.get(job["id"], job) for job in stored])
            notify_jobs_changed(wake_refresher=False)
            for job in joining:
                if job["id"] in ids:
                    threading.Thread(target=join_worker, args=(cfg, job), daemon=True).start()
        for job in cleanup:
            if job.get("extend"):
                clean_extend_tail(cfg, job)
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
            stage, percent, eta = est(job, MONITOR.snapshot(_prompt_id(job)), stats)
            job["progress"] = {"stage": stage, "percent": percent, "eta": round(eta) if eta is not None else None,
                               "live": MONITOR.connected}
        elif job["status"] == "rewriting":
            started = job.get("rewrite_started")
            if job.get("rewrite_state") == "waiting_comfy":
                stage, percent, eta = "rewrite_comfy_wait", 4, None
            elif not started:
                stage, percent, eta = "rewrite_wait", 2, None
            else:
                expect = stats.get("rewrite", 25.0)
                elapsed = max(0, time.time() - started)
                percent = min(95, max(5, round(100 * (1 - math.exp(-elapsed / max(8.0, expect) * 1.6)))))
                stage, eta = "rewrite", max(0, round(expect - elapsed))
            job["progress"] = {"stage": stage, "percent": percent, "eta": eta, "live": True}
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
            notify_jobs_changed()
        else:
            orphan = update.get("full_video")
    clean_extend_tail(cfg, job)
    if orphan:
        if LOCAL_OUTPUTS is not None and LOCAL_OUTPUTS.is_dir():
            local_orphan = safe_local_file(LOCAL_OUTPUTS, orphan)
            if local_orphan is not None and local_orphan.is_file():
                local_orphan.unlink(missing_ok=True)
        path = safe_local_file(OUTPUTS, orphan)
        if path is not None:
            unlink_on_drive(path)


def recover_stale_jobs(cfg):
    with JOBS_LOCK:
        jobs = load_json(JOBS_PATH, [])
        interrupted = []
        for job in jobs:
            if job.get("status") == "rewriting":
                job.update(status="error", error="服务重启导致提示词改写中断", finished=time.time())
                job.pop("rewrite_started", None)
                job.pop("rewrite_state", None)
                interrupted.append(job)
            elif job.get("status") == "joining":
                job.update(status="error", error="服务重启导致接回原片中断", finished=time.time())
                job.pop("progress", None)
                interrupted.append(job)
        if interrupted:
            save_json(JOBS_PATH, jobs)
    for job in interrupted:
        if job.get("extend"):
            clean_extend_tail(cfg, job)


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
