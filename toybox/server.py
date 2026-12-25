"""Serve H3 Toybox with ComfyUI's Python (including under python -I)."""
import http.client
import json
import logging
import mimetypes
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import agent, comfy, jobs, media, rewriter, store, workflows


def file_range(value, total):
    match = re.fullmatch(r"bytes=([0-9]*)-([0-9]*)", value.strip(), re.IGNORECASE)
    if not match or not total:
        raise ValueError("invalid byte range")
    first, last = match.groups()
    end = total - 1
    if first:
        start = int(first)
        if last:
            end = min(int(last), end)
    else:
        start = max(0, total - int(last or "0"))
    if start > end:
        raise ValueError("unsatisfiable byte range")
    return start, end


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def send_json(self, data, code=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def copy_media(self, source, remaining=None):
        while remaining is None or remaining > 0:
            size = 64 * 1024 if remaining is None else min(64 * 1024, remaining)
            chunk = source.read(size)
            if not chunk:
                break
            self.wfile.write(chunk)
            if remaining is not None:
                remaining -= len(chunk)

    def send_file(self, path, head_only=False, *, immutable=False):
        if path is None or not path.is_file():
            return self.send_error(404)
        with path.open("rb") as stream:
            total = os.fstat(stream.fileno()).st_size
            start, end, status = 0, total - 1, 200
            range_header = None if head_only else self.headers.get("Range")
            if range_header is not None:
                try:
                    start, end = file_range(range_header, total)
                except ValueError:
                    self.send_response(416, "Range Not Satisfiable")
                    self.send_header("Content-Range", f"bytes */{total}")
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = 206
            length = end - start + 1
            self.send_response(status)
            self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
            self.send_header("Cache-Control", "public, max-age=31536000, immutable" if immutable else "no-cache")
            self.end_headers()
            if not head_only:
                stream.seek(start)
                self.copy_media(stream, length)

    def proxy_view(self, cfg, query, head_only):
        params = dict(urllib.parse.parse_qsl(query))
        local_path = store.local_comfy_output(cfg, params)
        if local_path is not None:
            return self.send_file(local_path, head_only, immutable=True)
        q = urllib.parse.urlencode(params)
        headers = {"Range": self.headers["Range"]} if not head_only and "Range" in self.headers else {}
        req = urllib.request.Request(cfg["comfy_url"].rstrip("/") + "/view?" + q, headers=headers,
                                     method="HEAD" if head_only else "GET")
        try:
            response = urllib.request.urlopen(req, timeout=60)
        except urllib.error.HTTPError as e:
            response = e
        with response as upstream:
            self.send_response(upstream.status)
            for key in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                if key in upstream.headers:
                    self.send_header(key, upstream.headers[key])
            if upstream.status in (200, 206):
                self.send_header("Cache-Control", "public, max-age=31536000, immutable")
            if "Content-Length" not in upstream.headers:
                self.close_connection = True
            self.end_headers()
            if not head_only:
                try:
                    self.copy_media(upstream)
                except (TimeoutError, http.client.HTTPException):
                    self.close_connection = True

    def body_json(self):
        return json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")

    def do_GET(self):
        self.serve_read()

    def do_HEAD(self):
        self.serve_read(head_only=True)

    def serve_read(self, head_only=False):
        url = urllib.parse.urlparse(self.path)
        try:
            if url.path == "/":
                return self.send_file(store.STATIC / "index.html", head_only)
            if url.path.startswith("/static/"):
                return self.send_file(store.safe_child(store.STATIC, url.path[len("/static/"):]), head_only)
            if url.path.startswith("/library/"):
                rel = urllib.parse.unquote(url.path[len("/library/"):])
                cfg = store.load_config()
                return self.send_file(store.resolve_library_file(cfg, rel, cache_thumb=True), head_only, immutable=True)
            if url.path.startswith("/outputs/"):
                rel = urllib.parse.unquote(url.path[len("/outputs/"):])
                return self.send_file(store.resolve_output_file(rel), head_only, immutable=True)
            if url.path == "/api/view":
                return self.proxy_view(store.load_config(), url.query, head_only)
            if head_only:
                return self.send_error(404)
            if url.path == "/api/ui-prefs":
                return self.send_json(store.load_ui_prefs())
            if url.path == "/api/sync":
                return self.send_json(store.drive_sync_status())
            cfg = store.load_config()
            if url.path == "/api/folders":
                return self.send_json(store.load_json(store.FOLDERS_PATH, []))
            if url.path == "/api/library":
                return self.send_json(media.library_index())
            if url.path == "/api/jobs":
                return self.send_json(jobs.get_jobs_snapshot(cfg))
            if url.path == "/api/agent/runs":
                return self.send_json(agent.agent_runs_snapshot(cfg))
            if url.path == "/api/config":
                return self.send_json(workflows.config_details(cfg, skills=rewriter.load_skills(cfg)))
            if url.path in ("/api/unets", "/api/models"):
                query = urllib.parse.parse_qs(url.query)
                force = query.get("refresh") == ["1"]
                if url.path == "/api/models":
                    return self.send_json(comfy.list_rewriter_models(cfg, force=force))
                names = comfy.list_unets(cfg, force=force)
                if query.get("describe") == ["1"]:
                    return self.send_json({name: workflows.describe_unet(name) for name in names})
                return self.send_json(names)
            self.send_error(404)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            if head_only:
                self.send_error(500)
            else:
                self.send_json({"error": str(e)}, 500)

    def do_POST(self):
        url = urllib.parse.urlparse(self.path)
        try:
            if url.path == "/api/ui-prefs":
                saved = store.save_ui_prefs(self.body_json())
                return self.send_json({"ok": True, "prefs": saved})
            if url.path == "/api/sync/retry":
                length = int(self.headers.get("Content-Length", 0))
                if length > 0:
                    self.rfile.read(length)
                return self.send_json(store.retry_failed_drive_sync())
            cfg = store.load_config()
            if url.path == "/api/upload":
                name = urllib.parse.unquote(self.headers.get("X-Filename", "upload"))
                length = int(self.headers.get("Content-Length", 0))
                folder = urllib.parse.unquote(self.headers.get("X-Folder", "")) or None
                return self.send_json(media.add_asset_stream(cfg, name, self.rfile, length, folder))
            if url.path == "/api/library/delete":
                media.delete_asset(cfg, self.body_json()["id"])
                return self.send_json({"ok": True})
            if url.path == "/api/library/delete_many":
                return self.send_json(media.delete_assets(cfg, self.body_json().get("ids", [])))
            if url.path == "/api/library/from_job":
                b = self.body_json()
                return self.send_json(media.add_output_to_library(cfg, b["id"], b.get("folder")))
            if url.path == "/api/folders":
                return self.send_json(media.folder_action(self.body_json(), cfg=cfg))
            if url.path == "/api/library/move":
                b = self.body_json()
                return self.send_json(media.move_assets(b["ids"], b.get("folder")))
            if url.path == "/api/rewriter/test":
                return self.send_json(rewriter.test_rewriter(cfg, self.body_json()))
            if url.path == "/api/rewrite":
                b = self.body_json()
                if b.get("mode") == "image":
                    t0 = time.time()
                    tagged, refs = workflows.image_refs(b, b.get("prompt", ""), cfg=cfg)
                    return self.send_json({"prompt": rewriter.rewrite_image_prompt(cfg, tagged, refs), "task": "Edit" if refs else "T2I",
                                           "seconds_used": round(time.time() - t0, 1)})
                return self.send_json(rewriter.rewrite(cfg, b))
            if url.path == "/api/generate":
                b = self.body_json()
                return self.send_json(jobs.generate_image(cfg, b) if b.get("mode") == "image" else jobs.generate(cfg, b))
            if url.path == "/api/agent/start":
                return self.send_json(agent.agent_start(cfg, self.body_json()))
            if url.path == "/api/agent/confirm":
                return self.send_json(agent.agent_confirm(cfg, self.body_json()))
            if url.path == "/api/agent/revise":
                return self.send_json(agent.agent_revise(cfg, self.body_json()))
            if url.path == "/api/agent/edit_segment":
                return self.send_json(agent.agent_edit_segment(cfg, self.body_json()))
            if url.path == "/api/agent/retry":
                return self.send_json(agent.agent_retry(cfg, self.body_json()))
            if url.path == "/api/agent/stop":
                agent.agent_stop(self.body_json()["id"])
                return self.send_json({"ok": True})
            if url.path == "/api/agent/delete":
                b = self.body_json()
                return self.send_json(agent.agent_delete(cfg, b["id"], delete_folder=bool(b.get("delete_folder", False))))
            if url.path == "/api/jobs/cancel":
                return self.send_json(jobs.cancel_job(cfg, self.body_json()["id"]))
            if url.path == "/api/jobs/retry":
                return self.send_json(jobs.retry_job(cfg, self.body_json()["id"]))
            if url.path == "/api/jobs/delete":
                return self.send_json(jobs.delete_job(cfg, self.body_json()["id"]))
            if url.path == "/api/config":
                new = self.body_json()
                store.save_config(new)
                return self.send_json({"ok": True})
            self.close_connection = True
            self.send_error(404)
        except media.UploadTooLarge as e:
            self.close_connection = True
            self.send_json({"error": str(e)}, 413)
        except subprocess.CalledProcessError as e:
            self.close_connection = True
            self.send_json({"error": "ffmpeg 失败：" + (e.stderr or b"").decode("utf-8", "replace")[-800:]}, 400)
        except (ValueError, RuntimeError, KeyError) as e:
            self.close_connection = True
            self.send_json({"error": str(e)}, 400)
        except Exception as e:
            self.close_connection = True
            self.send_json({"error": f"{type(e).__name__}: {e}"}, 500)


def recover_stale_state(cfg):
    jobs.recover_stale_jobs(cfg)
    agent.recover_stale_runs()


def _restore_inputs_bg(cfg):
    try:
        n = store.restore_inputs(cfg)
        if n:
            print(f"Restored {n} library files into local cache / ComfyUI input")
    except Exception:
        logging.exception("Background restore_inputs failed")


def main():
    store.LIBRARY.mkdir(parents=True, exist_ok=True)
    store.OUTPUTS.mkdir(parents=True, exist_ok=True)
    if store.LOCAL_LIBRARY is not None:
        store.LOCAL_LIBRARY.mkdir(parents=True, exist_ok=True)
    if store.LOCAL_OUTPUTS is not None:
        store.LOCAL_OUTPUTS.mkdir(parents=True, exist_ok=True)
    cfg = store.load_config()
    # Windows lets a second process bind the same port when SO_REUSEADDR is set; an old server
    # would then keep answering. Refuse instead, so a double start fails loudly.
    ThreadingHTTPServer.allow_reuse_address = os.name != "nt"
    with ThreadingHTTPServer(("127.0.0.1", store.PORT), Handler) as httpd:
        def _shutdown(signum, frame):
            threading.Thread(target=httpd.shutdown, daemon=True).start()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, _shutdown)
            except (OSError, ValueError):
                pass
        recover_stale_state(cfg)
        jobs.get_jobs_snapshot(cfg)  # Warm the jobs and ETA caches before serving requests.
        threading.Thread(target=_restore_inputs_bg, args=(cfg,), daemon=True, name="toybox-restore-inputs").start()
        comfy.MONITOR.start()
        jobs.JobRefresher().start()
        mode_note = f", ssd-cache: {store.LOCAL_CACHE}" if store.LOCAL_CACHE else ""
        print(f"H3 Toybox running at http://127.0.0.1:{httpd.server_port}  (data: {store.DATA}{mode_note})")
        try:
            httpd.serve_forever()
        finally:
            store.flush_drive_sync()


if __name__ == "__main__":
    main()
