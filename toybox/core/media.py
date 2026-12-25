"""Media inspection, uploads, library and video processing."""
import io
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

import av
from PIL import Image, ImageOps

from .comfy import comfy_download
from .store import (
    AUDIO_EXT, FOLDERS_PATH, FPS, IMAGE_EXT, JOBS_PATH, JOIN_CRF, LIBRARY, LOCAL_LIBRARY, OUTPUTS, VIDEO_EXT,
    atomic_copy_file, comfy_input_dir, load_config, load_json, local_comfy_output, resolve_library_file,
    resolve_output_file, safe_local_file, save_json, sync_file_to_drive, unlink_on_drive,
)


LIBRARY_LOCK = threading.Lock()


def library_index():
    return load_json(LIBRARY / "library.json", [])


def probe_video(path):
    with av.open(str(path)) as c:
        stream = c.streams.video[0]
        duration = float(stream.duration * stream.time_base) if stream.duration else float(c.duration or 0) / av.time_base
        fps = float(stream.average_rate or 0)
        return duration, fps, len(c.streams.audio) > 0, stream.codec_context.width, stream.codec_context.height


def video_frames(path, count, *, metadata=None):
    """Sample frames uniformly like post_vllm.sample_video; returns [(timestamp, PIL.Image)]."""
    duration, fps, *_ = metadata if metadata is not None else probe_video(path)
    last = max(0.0, duration - max(0.1, 1 / fps if fps > 0 else 0.1))
    if fps > 0:
        count = max(1, min(count, round(duration * fps)))
    stamps = [round(last * i / (count - 1), 6) for i in range(count)] if count > 1 else [0.0]
    out = []
    with av.open(str(path)) as c:
        stream = c.streams.video[0]
        for ts in stamps:
            c.seek(int(ts / stream.time_base), stream=stream, backward=True)
            frame = None
            for f in c.decode(stream):
                frame = f
                if f.time is not None and f.time >= ts:
                    break
            if frame is not None:
                out.append((ts, frame.to_image()))
    return duration, out


def last_frame(path):
    """The final decodable frame of a video."""
    frame = None
    with av.open(str(path)) as c:
        stream = c.streams.video[0]
        duration = probe_video(path)[0]
        c.seek(int(max(0.0, duration - 1.5) / stream.time_base), stream=stream, backward=True)
        for f in c.decode(stream):
            frame = f
    if frame is None:
        raise ValueError("无法读取延伸视频的最后一帧")
    return frame.to_image()


MAX_UPLOAD_BYTES = 2 * 1024**3
UPLOAD_CHUNK_BYTES = 1024**2


class UploadTooLarge(ValueError):
    pass


def add_asset(cfg, filename, body, folder=None):
    return add_asset_stream(cfg, filename, io.BytesIO(body), len(body), folder)


def add_asset_stream(cfg, filename, stream, content_length, folder=None):
    if content_length > MAX_UPLOAD_BYTES:
        raise UploadTooLarge("上传文件超过 2 GiB")
    if content_length <= 0:
        raise ValueError("上传文件为空")
    ext = Path(filename).suffix.lower()
    kind = "image" if ext in IMAGE_EXT else "video" if ext in VIDEO_EXT else "audio" if ext in AUDIO_EXT else None
    if kind is None:
        raise ValueError(f"不支持的文件格式：{ext}")
    inp = comfy_input_dir(cfg, required=True)
    asset_id = uuid.uuid4().hex[:10]
    LIBRARY.mkdir(exist_ok=True)
    stored = LIBRARY / f"{asset_id}{ext}"
    item = {"id": asset_id, "name": Path(filename).name, "kind": kind, "file": stored.name,
            "comfy_name": f"h3fe_{asset_id}{ext}", "created": time.time(), "folder": folder or None}
    thumb = LIBRARY / f"{asset_id}_thumb.jpg"
    dest = inp / item["comfy_name"]
    tmp = None
    thumb_tmp = None
    try:
        # Stage and probe on local SSD (ComfyUI/input) instead of Google Drive FUSE, then write once to LIBRARY.
        with tempfile.NamedTemporaryFile(dir=inp, prefix=f".{asset_id}-", suffix=ext, delete=False) as upload:
            tmp = Path(upload.name)
            remaining = content_length
            while remaining:
                chunk = stream.read(min(UPLOAD_CHUNK_BYTES, remaining))
                if not chunk:
                    raise ValueError("上传数据少于声明的长度")
                upload.write(chunk)
                remaining -= len(chunk)
        try:
            im = None
            if kind == "image":
                with Image.open(tmp) as source:
                    im = ImageOps.exif_transpose(source).convert("RGB")
                item["width"], item["height"] = im.size
            elif kind == "video":
                metadata = probe_video(tmp)
                duration, fps, has_audio, w, h = metadata
                item.update(duration=round(duration, 2), fps=round(fps, 2), has_audio=has_audio, width=w, height=h)
                frames = video_frames(tmp, 1, metadata=metadata)[1]
                if not frames:
                    raise ValueError("视频没有可解码的画面")
                im = frames[0][1].convert("RGB")
            else:
                with av.open(str(tmp)) as audio:
                    if not audio.streams.audio or next(audio.decode(audio=0), None) is None:
                        raise ValueError("没有可解码的音轨")
            if im is not None:
                im.thumbnail((360, 360))
                with tempfile.NamedTemporaryFile(dir=inp, prefix=f".{asset_id}-thumb-", suffix=".jpg", delete=False) as tf:
                    thumb_tmp = Path(tf.name)
                im.save(thumb_tmp, quality=85)
                item["thumb"] = thumb.name
        except (OSError, av.error.FFmpegError, IndexError, ValueError, Image.DecompressionBombError) as exc:
            raise ValueError(f"无法读取上传的{kind}文件：{exc}") from exc
        tmp.replace(dest)
        tmp = None
        if LOCAL_LIBRARY is not None:
            LOCAL_LIBRARY.mkdir(parents=True, exist_ok=True)
            if thumb_tmp is not None:
                local_thumb = LOCAL_LIBRARY / thumb.name
                thumb_tmp.replace(local_thumb)
                thumb_tmp = None
                sync_file_to_drive(local_thumb, thumb)
            sync_file_to_drive(dest, stored)
        else:
            atomic_copy_file(dest, stored)
            if thumb_tmp is not None:
                atomic_copy_file(thumb_tmp, thumb)
                thumb_tmp.unlink(missing_ok=True)
                thumb_tmp = None
        with LIBRARY_LOCK:
            index = library_index()
            index.insert(0, item)
            save_json(LIBRARY / "library.json", index)
    except BaseException:
        local_thumb = (LOCAL_LIBRARY / thumb.name) if LOCAL_LIBRARY is not None else None
        for path in (tmp, thumb_tmp, stored, dest, thumb, local_thumb):
            if path is not None:
                path.unlink(missing_ok=True)
        raise
    return item


def _import_output(cfg, name, source, folder):
    with source.open("rb") as stream:
        return add_asset_stream(cfg, name, stream, source.stat().st_size, folder)


def add_output_to_library(cfg, job_id, folder=None):
    job = next((j for j in load_json(JOBS_PATH, []) if j["id"] == job_id), None)
    if not job or job.get("status") != "done":
        raise ValueError("这个工作还没有完成的视频")
    if job.get("full_video") and not job.get("image"):
        name = job["full_video"]
        source = resolve_output_file(name)
        if source is None:
            raise ValueError("无效的输出文件路径")
        return _import_output(cfg, name, source, folder)
    is_image = bool(job.get("image"))
    if is_image:
        known = next((i for i in library_index() if i.get("from_job") == job_id), None)
        if known:
            return known
    info = job["image" if is_image else "video"]
    local_src = local_comfy_output(cfg, info)
    if local_src is not None:
        item = _import_output(cfg, info["filename"], local_src, folder)
    else:
        with tempfile.TemporaryDirectory(prefix="h3t-imp-") as work:
            source = Path(work) / "download"
            comfy_download(cfg, info, source)
            item = _import_output(cfg, info["filename"], source, folder)
    if is_image:
        with LIBRARY_LOCK:
            index = library_index()
            for entry in index:
                if entry["id"] == item["id"]:
                    entry["from_job"] = job_id
            save_json(LIBRARY / "library.json", index)
        item["from_job"] = job_id
    return item


def delete_asset(cfg, asset_id):
    delete_assets(cfg, [asset_id])


def delete_assets(cfg, asset_ids):
    if not isinstance(asset_ids, list) or any(not isinstance(aid, str) for aid in asset_ids):
        raise ValueError("ids 必须是素材 ID 列表")
    ids = set(asset_ids)
    if not ids:
        return {"ok": True, "deleted": 0}
    with LIBRARY_LOCK:
        index = library_index()
        deleted = [item for item in index if item.get("id") in ids]
        if deleted:
            save_json(LIBRARY / "library.json", [item for item in index if item.get("id") not in ids])
    inp = comfy_input_dir(cfg)
    for item in deleted:
        for base, key in ((LOCAL_LIBRARY, "file"), (LOCAL_LIBRARY, "thumb"), (inp, "comfy_name")):
            path = safe_local_file(base, item.get(key)) if base is not None and base.is_dir() else None
            if path is not None and path.is_file():
                path.unlink(missing_ok=True)
        for key in ("file", "thumb"):
            path = safe_local_file(LIBRARY, item.get(key))
            if path is not None:
                unlink_on_drive(path)
    return {"ok": True, "deleted": len(deleted)}


def folder_action(b, cfg=None):
    """Create, rename or delete a library folder, optionally deleting its assets."""
    to_delete = []
    with LIBRARY_LOCK:
        folders = load_json(FOLDERS_PATH, [])
        act = b.get("action")
        if act == "create":
            name = (b.get("name") or "").strip() or "新文件夹"
            folders.append({"id": uuid.uuid4().hex[:8], "name": name[:40], "created": time.time()})
        elif act == "rename":
            for f in folders:
                if f["id"] == b.get("id"):
                    f["name"] = ((b.get("name") or "").strip() or f["name"])[:40]
                    break
            else:
                return folders
        elif act == "delete":
            folder_id = b.get("id")
            remaining = [f for f in folders if f["id"] != folder_id]
            if len(remaining) == len(folders):
                return folders
            folders = remaining
            index = library_index()
            inside = [item for item in index if item.get("folder") == folder_id]
            if b.get("delete_assets", False):
                to_delete = [item["id"] for item in inside]
            else:
                for item in inside:
                    item["folder"] = None
                save_json(LIBRARY / "library.json", index)
        else:
            raise ValueError("未知的文件夹动作")
        save_json(FOLDERS_PATH, folders)
    if to_delete:
        delete_assets(cfg or load_config(), to_delete)
    return folders


def move_assets(ids, folder):
    with LIBRARY_LOCK:
        if folder and folder not in {f["id"] for f in load_json(FOLDERS_PATH, [])}:
            raise ValueError("文件夹不存在")
        index = library_index()
        for item in index:
            if item["id"] in ids:
                item["folder"] = folder or None
        save_json(LIBRARY / "library.json", index)
        return index


# ---------------------------------------------------------------- references

def asset(asset_id):
    item = next((i for i in library_index() if i["id"] == asset_id), None)
    if item is None:
        raise ValueError("素材已经不在素材库里了")
    return item


def media_path(item, cfg=None):
    if item.get("path"):
        return Path(item["path"])
    resolved = resolve_library_file(cfg or load_config(), item["file"])
    return resolved if resolved is not None else LIBRARY / item["file"]


def ffmpeg_exe():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        raise RuntimeError("找不到 ffmpeg：延伸视频需要 ffmpeg")


def conform(src_path, dest, width, height, has_audio, tail=None):
    """Re-encode (the tail of) a video at 24 fps and the generation size, always with a stereo track."""
    cmd = [ffmpeg_exe(), "-y", "-loglevel", "error"]
    if tail:
        cmd += ["-sseof", f"-{tail}"]
    cmd += ["-i", str(src_path)]
    if not has_audio:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
    cmd += ["-vf", f"fps={FPS},scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1",
            "-map", "0:v:0", "-map", "0:a:0" if has_audio else "1:a:0", "-shortest",
            "-c:v", "libx264", "-crf", "12", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", str(dest)]
    subprocess.run(cmd, check=True, capture_output=True)


def join_clips(first, second, dest, *, width, height, first_has_audio=True):
    if not first_has_audio:
        with tempfile.TemporaryDirectory(dir=Path(dest).parent) as tmp:
            conformed = Path(tmp) / "source.mp4"
            conform(first, conformed, width, height, False)
            join_clips(conformed, second, dest, width=width, height=height)
        return

    filters = (f"[0:v]fps={FPS},scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1[v0];"
               f"[1:v]fps={FPS},setsar=1[v1];"
               "[0:a]aresample=48000,aformat=channel_layouts=stereo[a0];"
               "[1:a]aresample=48000,aformat=channel_layouts=stereo[a1];"
               "[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]")
    cmd = [ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(first), "-i", str(second), "-filter_complex", filters,
           "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-crf", JOIN_CRF, "-preset", "veryfast",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(dest)]
    subprocess.run(cmd, check=True, capture_output=True)


def join_many_clips(clips, dest, *, width, height):
    """Conform every segment in the filter graph and encode the concatenated film once."""
    if not clips:
        raise ValueError("没有可拼接的视频片段")
    cmd = [ffmpeg_exe(), "-y", "-loglevel", "error"]
    filters, streams = [], []
    for i, clip in enumerate(clips):
        path, audio_hint = clip if isinstance(clip, tuple) else (clip, None)
        duration, _, detected_audio, _, _ = probe_video(path)
        has_audio = detected_audio if audio_hint is None else audio_hint
        cmd += ["-i", str(path)]
        # Match the video frame grid so short or long input audio cannot shift the next cut.
        seconds = max(1, round(duration * FPS)) / FPS
        filters.append(f"[{i}:v:0]setpts=PTS-STARTPTS,fps={FPS},"
                       f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                       f"crop={width}:{height},setsar=1[v{i}]")
        audio = (f"[{i}:a:0]aresample=48000,aformat=channel_layouts=stereo,apad" if has_audio
                 else "anullsrc=channel_layout=stereo:sample_rate=48000")
        filters.append(f"{audio},atrim=duration={seconds:.9f},asetpts=PTS-STARTPTS[a{i}]")
        streams.append(f"[v{i}][a{i}]")
    output = ["[v0]", "[a0]"]
    if len(clips) > 1:
        filters.append(f"{''.join(streams)}concat=n={len(clips)}:v=1:a=1[v][a]")
        output = ["[v]", "[a]"]
    cmd += ["-filter_complex_threads", "1", "-filter_complex", ";".join(filters), "-map", output[0], "-map", output[1],
            "-c:v", "libx264", "-crf", JOIN_CRF, "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(dest)]
    subprocess.run(cmd, check=True, capture_output=True)
