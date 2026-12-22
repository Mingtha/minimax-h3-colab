"""ComfyUI client, model discovery and live progress."""
import base64
import copy
import json
import os
import shutil
import socket
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from .store import load_config


N_SAMPLER = "397"
N_IMG_SAMPLER = "isamp"


def comfy(cfg, path, payload=None, timeout=60, *, expect_json=True):
    url = cfg["comfy_url"].rstrip("/") + path
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if expect_json:
            return json.load(r)
        return None


_MEMORY_LOCK = threading.Lock()
_LAST_COMFY_KIND = None


def free_comfy_memory(cfg, *, unload_models=False):
    try:
        comfy(cfg, "/free", {"unload_models": unload_models, "free_memory": True}, timeout=10, expect_json=False)
    except Exception:
        pass


def release_rewriter_memory(cfg):
    global _LAST_COMFY_KIND
    with _MEMORY_LOCK:
        _LAST_COMFY_KIND = None
    free_comfy_memory(cfg, unload_models=True)


def prepare_comfy_mode(cfg, kind):
    global _LAST_COMFY_KIND
    with _MEMORY_LOCK:
        prev = _LAST_COMFY_KIND
        _LAST_COMFY_KIND = kind
    if not cfg.get("free_after_rewrite") or not prev or prev == kind:
        return
    try:
        q = comfy(cfg, "/queue", timeout=5)
        if not q.get("queue_running") and not q.get("queue_pending"):
            free_comfy_memory(cfg, unload_models=True)
    except Exception:
        pass


def queue_prompt(cfg, wf):
    try:
        return comfy(cfg, "/prompt", {"prompt": wf, "client_id": MONITOR.client_id})["prompt_id"]
    except urllib.error.HTTPError as e:
        raise RuntimeError("ComfyUI 拒绝了工作流：" + e.read().decode("utf-8", "replace")[:2000])


def history_entry(cfg, prompt_id):
    return comfy(cfg, f"/history/{prompt_id}").get(prompt_id)


def cancel_prompt(cfg, prompt_id):
    try:
        q = comfy(cfg, "/queue", timeout=5)
        if any(item[1] == prompt_id for item in q.get("queue_pending", [])):
            comfy(cfg, "/queue", {"delete": [prompt_id]}, timeout=5, expect_json=False)
            # It may have started between reading the queue and deleting the prompt.
            q = comfy(cfg, "/queue", timeout=5)
        if any(item[1] == prompt_id for item in q.get("queue_running", [])):
            comfy(cfg, "/interrupt", {"prompt_id": prompt_id}, timeout=5, expect_json=False)
    except Exception:
        pass


def wait_prompt(cfg, prompt_id, timeout=1800, cancel_check=None, on_queue_state=None):
    deadline = time.monotonic() + timeout
    next_queue_check = 0
    try:
        while True:
            if cancel_check is not None and cancel_check():
                raise RuntimeError("提示词改写已取消")
            now = time.monotonic()
            if on_queue_state is not None and (now >= next_queue_check or now >= deadline):
                next_queue_check = now + 2
                try:
                    q = comfy(cfg, "/queue", timeout=5)
                except OSError:
                    q = {}
                for key, state in (("queue_running", "running"), ("queue_pending", "waiting_comfy")):
                    if any(item[1] == prompt_id for item in q.get(key, [])):
                        deadline = time.monotonic() + timeout
                        on_queue_state(state)
                        break
            if time.monotonic() >= deadline:
                raise RuntimeError("等待 ComfyUI 超时")
            entry = history_entry(cfg, prompt_id)
            if entry:
                status = entry.get("status", {})
                if status.get("status_str") == "error":
                    raise RuntimeError(execution_error(entry))
                if status.get("status_str") == "execution_interrupted" or any(
                    name == "execution_interrupted" for name, _ in status.get("messages", [])
                ):
                    raise RuntimeError("提示词改写已中断")
                return entry
            if MONITOR.wait_done(prompt_id, timeout=1.0):
                # Terminal websocket event arrived; allow a brief moment for /history to flush without busy-spinning.
                time.sleep(0.05)
    except Exception:
        if cancel_check is not None:
            cancel_prompt(cfg, prompt_id)
        raise


def execution_error(entry):
    for name, msg in entry["status"].get("messages", []):
        if name == "execution_error":
            return f"{msg.get('node_type')}: {msg.get('exception_message', '').strip()}"
    return "ComfyUI 执行失败"


def comfy_download(cfg, fileinfo, dest):
    q = urllib.parse.urlencode({"filename": fileinfo["filename"], "subfolder": fileinfo.get("subfolder", ""),
                                "type": fileinfo.get("type", "output")})
    with urllib.request.urlopen(cfg["comfy_url"].rstrip("/") + "/view?" + q, timeout=600) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f)


# ---------------------------------------------------------------- progress monitor (stdlib websocket)

class Monitor(threading.Thread):
    """Listens to ComfyUI's websocket so jobs can show their stage, step and a time estimate.

    Prompts are queued with this client id, so ComfyUI sends their progress events here.
    """

    def __init__(self):
        super().__init__(daemon=True)
        self.client_id = "h3toybox-" + uuid.uuid4().hex[:8]
        self.state = {}          # prompt_id -> live state
        self.connected = False
        self.mutex = threading.Lock()
        self._done_events = {}
        self._terminal_listeners = []
        self._max_state = 256

    def add_terminal_listener(self, callback):
        with self.mutex:
            if callback not in self._terminal_listeners:
                self._terminal_listeners.append(callback)

    def wait_done(self, pid, timeout=1.0):
        with self.mutex:
            if self.state.get(pid, {}).get("done"):
                return True
            event = self._done_events.get(pid)
            if event is None:
                event = self._done_events[pid] = threading.Event()
        return event.wait(timeout)

    def _prune_state_locked(self):
        if len(self.state) <= self._max_state:
            return
        done_pids = [pid for pid, st in self.state.items() if st.get("done")]
        for pid in done_pids[:len(self.state) - self._max_state]:
            self.state.pop(pid, None)
            self._done_events.pop(pid, None)

    def run(self):
        while True:
            try:
                self.listen(load_config()["comfy_url"])
            except Exception:
                pass
            self.connected = False
            time.sleep(3)

    def listen(self, comfy_url):
        u = urllib.parse.urlparse(comfy_url)
        host, port = u.hostname, u.port or (443 if u.scheme == "https" else 80)
        sock = socket.create_connection((host, port), timeout=30)
        if u.scheme == "https":
            import ssl
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        key = base64.b64encode(os.urandom(16)).decode()
        sock.sendall((f"GET {u.path.rstrip('/')}/ws?clientId={self.client_id} HTTP/1.1\r\nHost: {host}:{port}\r\n"
                      f"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                      "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = sock.recv(1024)
            if not chunk:
                raise ConnectionError("websocket handshake failed")
            head += chunk
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError("websocket refused")
        buf = head.split(b"\r\n\r\n", 1)[1]
        sock.settimeout(None)
        self.connected = True

        def read(n):
            nonlocal buf
            while len(buf) < n:
                chunk = sock.recv(65536)
                if not chunk:
                    raise ConnectionError("websocket closed")
                buf += chunk
            out, buf = buf[:n], buf[n:]
            return out

        while True:
            b1, b2 = read(2)
            opcode, length = b1 & 0x0F, b2 & 0x7F
            if length == 126:
                length = struct.unpack(">H", read(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", read(8))[0]
            mask = read(4) if b2 & 0x80 else None
            payload = read(length)
            if mask:
                payload = bytes(c ^ mask[i % 4] for i, c in enumerate(payload))
            if opcode == 8:
                raise ConnectionError("websocket closed")
            if opcode == 9:  # ping -> masked pong
                m = os.urandom(4)
                sock.sendall(bytes([0x8A, 0x80 | len(payload)]) + m + bytes(c ^ m[i % 4] for i, c in enumerate(payload)))
            elif opcode == 1:
                try:
                    self.handle(json.loads(payload))
                except Exception:
                    pass

    def handle(self, msg):
        kind, data = msg.get("type"), msg.get("data") or {}
        pid = data.get("prompt_id")
        if not pid:
            return
        now = time.time()
        listeners = ()
        with self.mutex:
            st = self.state.setdefault(pid, {"started": None, "node": None, "node_since": None, "steps": [],
                                             "max": 0, "nodes_seen": {}, "done": False})
            was_done = st["done"]
            if kind == "execution_start":
                st["started"] = now
            elif kind == "executing":
                node = data.get("node")
                if st["node"] is not None and st["node_since"]:
                    st["nodes_seen"][st["node"]] = now - st["node_since"]
                st["node"], st["node_since"] = node, now
                if node is None:
                    st["done"] = True
                    st.setdefault("finished", now)
            elif kind == "progress":
                if data.get("node") in (N_SAMPLER, N_IMG_SAMPLER):
                    st["max"] = data.get("max", 0)
                    if not st["steps"] or st["steps"][-1][1] != data.get("value"):
                        st["steps"].append((now, data.get("value")))
            elif kind in ("execution_success", "execution_error", "execution_interrupted"):
                st["done"] = True
                st["finished"] = now
            if st["done"] and not was_done:
                event = self._done_events.get(pid)
                if event is not None:
                    event.set()
                listeners = tuple(self._terminal_listeners)
                self._prune_state_locked()
        for callback in listeners:
            try:
                callback()
            except Exception:
                pass

    def snapshot(self, pid):
        with self.mutex:
            st = self.state.get(pid)
            return copy.deepcopy(st) if st else None


MONITOR = Monitor()


MODEL_LIST_TTL = 30
_MODEL_LIST_CACHE = {}
_MODEL_LIST_LOCK = threading.Lock()


def _list_models(cfg, node, extract, force):
    key = (cfg["comfy_url"], node)
    with _MODEL_LIST_LOCK:
        cached = _MODEL_LIST_CACHE.get(key)
        if not force and cached and time.monotonic() < cached[0]:
            return list(cached[1])
    info = comfy(cfg, f"/object_info/{node}")
    names = extract(info)
    with _MODEL_LIST_LOCK:
        _MODEL_LIST_CACHE[key] = (time.monotonic() + MODEL_LIST_TTL, tuple(names))
    return names


def _unet_names(info):
    names = info.get("UNETLoader", {}).get("input", {}).get("required", {}).get("unet_name", [])
    while True:
        if isinstance(names, dict):
            names = next((names[k] for k in ("options", "choices", "values")
                          if isinstance(names.get(k), (list, dict))), list(names))
        elif isinstance(names, list) and names and isinstance(names[0], (list, dict)):
            names = names[0]
        elif isinstance(names, list) and len(names) > 1 and names[0] == "COMBO" and isinstance(names[1], dict):
            names = names[1].get("options", [])
        else:
            break
    return [n for n in names if isinstance(n, str)] if isinstance(names, list) else []


def _rewriter_names(info):
    names = info["CLIPLoader"]["input"]["required"]["clip_name"][0]
    return [n for n in names if "qwen3.5" in n.lower() or "rewriter" in n.lower()]


def list_unets(cfg, *, force=False):
    return _list_models(cfg, "UNETLoader", _unet_names, force)


def list_rewriter_models(cfg, *, force=False):
    return _list_models(cfg, "CLIPLoader", _rewriter_names, force)


_NODE_CAPS_CACHE = {}
_NODE_CAPS_TTL = 60
_NODE_CAPS_LOCK = threading.Lock()


def _extract_combo_keys(spec):
    """Extract string option keys from ComfyUI V1 or V3 (COMBO / DYNAMICCOMBO) /object_info specs."""
    if not isinstance(spec, list) or not spec:
        return set()
    first = spec[0]
    if isinstance(first, list):
        return {v for v in first if isinstance(v, str)}
    meta = spec[1] if len(spec) > 1 and isinstance(spec[1], dict) else {}
    opts = meta.get("options")
    if isinstance(opts, list):
        keys = set()
        for item in opts:
            if isinstance(item, str):
                keys.add(item)
            elif isinstance(item, dict) and isinstance(item.get("key"), str):
                keys.add(item["key"])
        return keys
    return set()


def node_capabilities(cfg, *, force=False):
    """Probe ComfyUI for recent MiniMax-H3 acceleration features (spark-attn, text_and_audio, ForecastCache)."""
    url = cfg.get("comfy_url", "")
    with _NODE_CAPS_LOCK:
        cached = _NODE_CAPS_CACHE.get(url)
        if not force and cached and time.monotonic() < cached[0]:
            return dict(cached[1])
    caps = {"spark_attn": False, "text_and_audio": False, "forecast_cache": False}
    try:
        sparse_info = comfy(cfg, "/object_info/BlockSparseAttention", timeout=5)
        req = sparse_info.get("BlockSparseAttention", {}).get("input", {}).get("required", {})
        caps["spark_attn"] = "spark-attn" in _extract_combo_keys(req.get("selection"))
        caps["text_and_audio"] = "text_and_audio" in _extract_combo_keys(req.get("sink_conditioning"))
    except Exception:
        return caps
    try:
        fc_info = comfy(cfg, "/object_info/ForecastCache", timeout=5)
        caps["forecast_cache"] = isinstance(fc_info, dict) and "ForecastCache" in fc_info
    except Exception:
        caps["forecast_cache"] = False
    with _NODE_CAPS_LOCK:
        _NODE_CAPS_CACHE[url] = (time.monotonic() + _NODE_CAPS_TTL, dict(caps))
    return caps
