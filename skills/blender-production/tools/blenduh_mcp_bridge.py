#!/usr/bin/env python3
"""blenduh_mcp_bridge.py -- optional live bridge into an already-open Blender session.

Newline-delimited JSON over TCP, bound to 127.0.0.1 only. Stdlib only on both sides; the file is
the Blender add-on, the server and the client at once.

Blender side (every ``bpy`` call runs on Blender's main thread):

  GUI:       Edit > Preferences > Add-ons > Install from Disk... (this file), then the
             "Blenduh" tab of the 3D viewport sidebar > Start Bridge.  Or from the Python console:
             ``import blenduh_mcp_bridge as br; br.start_server()``  (pumped by ``bpy.app.timers``)
  launch:    blender scene.blend --python blenduh_mcp_bridge.py -- serve [--port 9876]
  headless:  blender -b scene.blend --python-exit-code 3 --python blenduh_mcp_bridge.py -- serve
             (no event loop in background mode, so ``serve_forever`` pumps the queue itself)

Client side (plain python3, no bpy):

  python3 blenduh_mcp_bridge.py ping
  python3 blenduh_mcp_bridge.py scene-info
  python3 blenduh_mcp_bridge.py exec --code "result = [o.name for o in bpy.data.objects]"
  python3 blenduh_mcp_bridge.py exec --file fix_lights.py
  python3 blenduh_mcp_bridge.py render-preview --samples 16 --percentage 50
  python3 blenduh_mcp_bridge.py shutdown

  from blenduh_mcp_bridge import BridgeClient
  with BridgeClient() as c:
      c.ping(); c.scene_info(); c.exec_python("result = len(bpy.data.objects)"); c.render_preview()

Commands: ``ping``, ``scene_info``, ``exec_python`` (code -> stdout, stderr, JSON ``result``,
``exception``), ``render_preview`` (active camera at draft quality -> temp PNG path) and
``shutdown`` (stops the server; Blender keeps running unless ``serve_forever`` owns it).

SECURITY: ``exec_python`` runs arbitrary code with your user's rights. The server refuses any bind
address but loopback, yet any local process can still connect: set ``BLENDUH_BRIDGE_TOKEN`` (or pass
``token=``) on both sides to require a shared secret, and stop the bridge when you are done.

Wire format: one JSON object per line. Request ``{"id": 1, "cmd": "ping", "args": {}, "token": ""}``;
response ``{"id": 1, "ok": true, "result": {...}}`` or ``{"id": 1, "ok": false, "error": "..."}``.
"""

from __future__ import annotations

import argparse
import contextlib
import hmac
import io
import json
import os
import queue
import socket
import sys
import tempfile
import threading
import time
import traceback

try:
    import bpy
except ImportError:  # plain python3: client only
    bpy = None

bl_info = {
    "name": "blenduh bridge",
    "author": "blenduh",
    "version": (1, 0, 0),
    "blender": (5, 0, 0),
    "location": "View3D > Sidebar > Blenduh",
    "description": "Localhost JSON bridge so a coding agent can inspect and drive this Blender session",
    "category": "Development",
}

BRIDGE_VERSION = "1.0.0"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 9876
LOOPBACK_NAMES = ("127.0.0.1", "localhost")
MAX_LINE_BYTES = 16 * 1024 * 1024
JOB_TIMEOUT_S = 600.0
PUMP_INTERVAL_S = 0.05
TOKEN_ENV = "BLENDUH_BRIDGE_TOKEN"


class BridgeError(RuntimeError):
    """A bridge request failed (transport, protocol or a command-level error)."""


# =========================================================================== JSON helpers
def to_jsonable(obj, depth=0):
    """Best-effort conversion of bpy / mathutils values into plain JSON types."""
    if depth > 6:
        return repr(obj)
    if obj is None or isinstance(obj, (bool, int, str)):
        return obj
    if isinstance(obj, float):
        return obj if obj == obj and obj not in (float("inf"), float("-inf")) else None
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v, depth + 1) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [to_jsonable(v, depth + 1) for v in obj]
    if bpy is not None and isinstance(obj, bpy.types.ID):
        return {"id_type": type(obj).__name__, "name": obj.name}
    if hasattr(obj, "to_list"):  # mathutils.Matrix
        return to_jsonable(obj.to_list(), depth + 1)
    if hasattr(obj, "__len__") and hasattr(obj, "__getitem__"):  # Vector, Color, Euler, bpy_prop_array
        try:
            return [to_jsonable(obj[i], depth + 1) for i in range(len(obj))]
        except Exception:  # noqa: BLE001
            pass
    if hasattr(obj, "item"):  # numpy scalar
        try:
            return to_jsonable(obj.item(), depth + 1)
        except Exception:  # noqa: BLE001
            pass
    return repr(obj)


def _r(vec, n=4):
    return [round(float(v), n) for v in vec]


# =========================================================================== server state
class _Job:
    __slots__ = ("request", "response", "done")

    def __init__(self, request):
        self.request = request
        self.response = None
        self.done = threading.Event()


_STATE = {
    "sock": None, "thread": None, "stop": None, "queue": None, "token": "",
    "host": None, "port": None, "timer": False, "ns": None, "serving": False, "conns": set(),
}
_HANDLERS = {}


def command(name):
    """Register ``fn(args: dict) -> JSON-able`` as bridge command ``name`` (runs on the main thread)."""
    def deco(fn):
        _HANDLERS[name] = fn
        return fn
    return deco


def is_running():
    return _STATE["sock"] is not None


def server_address():
    return (_STATE["host"], _STATE["port"]) if is_running() else None


def start_server(host=DEFAULT_HOST, port=DEFAULT_PORT, token=None, use_timer=None):
    """Listen on ``127.0.0.1:port``; returns the bound ``(host, port)`` (``port=0`` picks one).

    Network threads only parse JSON and queue jobs; :func:`pump` executes them on the calling
    (main) thread. ``use_timer`` (default: whenever a GUI event loop exists) registers
    ``bpy.app.timers`` to pump every 50 ms; otherwise call :func:`pump` / :func:`serve_forever`.
    """
    if host not in LOOPBACK_NAMES:
        raise ValueError(f"blenduh bridge binds to 127.0.0.1 only; refusing host {host!r}")
    if is_running():
        raise RuntimeError(f"blenduh bridge already running on {server_address()}")
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((DEFAULT_HOST, int(port)))
        sock.listen(8)
    except OSError:
        sock.close()
        raise
    sock.settimeout(0.2)
    stop = threading.Event()
    _STATE.update(sock=sock, stop=stop, queue=queue.Queue(), host=DEFAULT_HOST, port=sock.getsockname()[1],
                  token=os.environ.get(TOKEN_ENV, "") if token is None else str(token), ns=None)
    t = threading.Thread(target=_accept_loop, args=(sock, stop), name="blenduh-bridge-accept", daemon=True)
    _STATE["thread"] = t
    t.start()
    if use_timer is None:
        use_timer = bpy is not None and not bpy.app.background
    if use_timer:
        if bpy is None:
            raise RuntimeError("use_timer=True needs Blender (bpy.app.timers)")
        bpy.app.timers.register(_timer, first_interval=PUMP_INTERVAL_S, persistent=True)
        _STATE["timer"] = True
    print(f"blenduh bridge: listening on {DEFAULT_HOST}:{_STATE['port']}"
          f"{' (token required)' if _STATE['token'] else ''}", flush=True)
    return DEFAULT_HOST, _STATE["port"]


def stop_server():
    """Close the listener, fail any queued jobs and unregister the timer. Safe to call twice."""
    sock, stop, q = _STATE["sock"], _STATE["stop"], _STATE["queue"]
    if sock is None:
        return False
    stop.set()
    with contextlib.suppress(OSError):
        sock.close()
    t = _STATE["thread"]
    if t is not None and t is not threading.current_thread():
        t.join(timeout=2.0)
    if _STATE["timer"] and bpy is not None and bpy.app.timers.is_registered(_timer):
        bpy.app.timers.unregister(_timer)
    while q is not None:
        try:
            job = q.get_nowait()
        except queue.Empty:
            break
        job.response = {"id": job.request.get("id"), "ok": False, "error": "bridge stopped"}
        job.done.set()
    _STATE.update(sock=None, thread=None, stop=None, queue=None, timer=False, host=None, port=None)
    print("blenduh bridge: stopped", flush=True)
    return True


def pump(max_jobs=32):
    """Run up to ``max_jobs`` queued requests on THIS thread (Blender's main thread). Returns count."""
    q = _STATE["queue"]
    n = 0
    while q is not None and n < max_jobs:
        try:
            job = q.get_nowait()
        except queue.Empty:
            break
        job.response = _dispatch(job.request)
        job.done.set()
        n += 1
        if _STATE["queue"] is None:  # a `shutdown` job stopped the server
            break
    return n


def serve_forever(host=DEFAULT_HOST, port=DEFAULT_PORT, token=None, poll=0.01, idle_timeout=None):
    """Blocking main-thread pump for ``blender --background`` (no event loop, so no timers).

    Returns when a client sends ``shutdown`` (or after ``idle_timeout`` seconds without requests).
    """
    if not is_running():
        start_server(host, port, token, use_timer=False)
    _STATE["serving"] = True
    last = time.monotonic()
    try:
        while is_running():
            if pump():
                last = time.monotonic()
            elif idle_timeout is not None and time.monotonic() - last > idle_timeout:
                print("blenduh bridge: idle timeout", flush=True)
                break
            else:
                time.sleep(poll)
    finally:
        _STATE["serving"] = False
        stop_server()
        for t in list(_STATE["conns"]):  # let in-flight replies (e.g. to `shutdown`) reach the client
            t.join(timeout=2.0)


def _timer():
    if not is_running():
        return None
    try:
        pump()
    except Exception:  # noqa: BLE001 -- never let a request kill the GUI timer
        traceback.print_exc()
    return PUMP_INTERVAL_S if is_running() else None


# ------------------------------------------------------------------ network threads
def _accept_loop(sock, stop):
    while not stop.is_set():
        try:
            conn, addr = sock.accept()
        except socket.timeout:
            continue
        except OSError:
            break
        if addr[0] != "127.0.0.1":  # defence in depth: the bind already limits this
            conn.close()
            continue
        t = threading.Thread(target=_serve_conn, args=(conn, stop), name="blenduh-bridge-conn", daemon=True)
        _STATE["conns"].add(t)
        t.start()


def _send(conn, obj):
    conn.sendall((json.dumps(obj, default=repr) + "\n").encode("utf-8"))


def _serve_conn(conn, stop):
    buf = b""
    conn.settimeout(0.5)
    try:
        while not stop.is_set():
            try:
                chunk = conn.recv(65536)
            except socket.timeout:
                continue
            if not chunk:
                return
            buf += chunk
            if len(buf) > MAX_LINE_BYTES and b"\n" not in buf:
                _send(conn, {"id": None, "ok": False, "error": f"request exceeds {MAX_LINE_BYTES} bytes"})
                return
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if line.strip():
                    _send(conn, _handle_line(line, stop))
    except OSError:
        return
    finally:
        with contextlib.suppress(OSError):
            conn.close()
        _STATE["conns"].discard(threading.current_thread())


def _handle_line(line, stop):
    try:
        req = json.loads(line.decode("utf-8"))
        if not isinstance(req, dict):
            raise ValueError("request must be a JSON object")
    except (ValueError, UnicodeDecodeError) as e:
        return {"id": None, "ok": False, "error": f"bad request: {e}"}
    rid = req.get("id")
    want = _STATE["token"]
    if want and not hmac.compare_digest(str(req.get("token") or ""), want):
        return {"id": rid, "ok": False, "error": "unauthorized: bad or missing token"}
    if req.get("cmd") not in _HANDLERS:
        return {"id": rid, "ok": False, "error": f"unknown command {req.get('cmd')!r}; known: {sorted(_HANDLERS)}"}
    q = _STATE["queue"]
    if q is None or stop.is_set():
        return {"id": rid, "ok": False, "error": "bridge stopped"}
    job = _Job(req)
    q.put(job)
    timeout = float(req.get("timeout") or JOB_TIMEOUT_S)
    if not job.done.wait(timeout):
        return {"id": rid, "ok": False, "error": f"timed out after {timeout:.0f}s waiting for Blender's main thread"}
    return job.response


def _dispatch(req):
    rid = req.get("id")
    try:
        args = req.get("args") or {}
        if not isinstance(args, dict):
            raise TypeError("args must be a JSON object")
        result = _HANDLERS[req["cmd"]](args)
        return {"id": rid, "ok": True, "result": to_jsonable(result)}
    except Exception as e:  # noqa: BLE001
        return {"id": rid, "ok": False, "error": f"{type(e).__name__}: {e}",
                "traceback": traceback.format_exc()[-4000:]}


# =========================================================================== commands (main thread)
def _need_bpy():
    if bpy is None:
        raise RuntimeError("this command needs Blender (bpy is not importable here)")


def _scene(args):
    _need_bpy()
    name = args.get("scene")
    if name:
        sc = bpy.data.scenes.get(name)
        if sc is None:
            raise KeyError(f"no scene {name!r}")
        return sc
    return bpy.context.scene


@command("ping")
def cmd_ping(args):
    out = {"bridge": BRIDGE_VERSION, "pid": os.getpid(), "thread": threading.current_thread().name}
    if bpy is None:
        return dict(out, blender=None)
    sc = _scene(args)
    return dict(out, blender=bpy.app.version_string, scene=sc.name, object_count=len(sc.objects),
                file=bpy.data.filepath or None, background=bool(bpy.app.background))


@command("scene_info")
def cmd_scene_info(args):
    sc = _scene(args)

    def walk(coll, depth=0):
        rows = [{"name": coll.name, "depth": depth, "objects": len(coll.objects),
                 "children": [c.name for c in coll.children], "hide_render": bool(getattr(coll, "hide_render", False))}]
        for c in coll.children:
            rows += walk(c, depth + 1)
        return rows

    hero_coll = next((c for c in bpy.data.collections if c.name.upper() == "HERO"), None)
    hero = []
    if hero_coll is not None:
        for o in hero_coll.all_objects:
            hero.append({"name": o.name, "type": o.type, "location": _r(o.matrix_world.translation),
                         "dimensions": _r(o.dimensions),
                         "materials": [s.material.name for s in o.material_slots if s.material]})
    mats = {}
    for o in sc.objects:
        for s in getattr(o, "material_slots", ()):
            if s.material is not None:
                mats.setdefault(s.material.name, []).append(o.name)
    lights = [{"name": o.name, "type": o.data.type, "energy": round(float(o.data.energy), 4),
               "color": _r(o.data.color), "location": _r(o.matrix_world.translation),
               "hide_render": bool(o.hide_render)}
              for o in sc.objects if o.type == "LIGHT"]
    cam = sc.camera
    cam_info = None
    if cam is not None:
        cam_info = {"name": cam.name, "location": _r(cam.matrix_world.translation),
                    "rotation_euler": _r(cam.matrix_world.to_euler())}
        if cam.type == "CAMERA":
            cam_info.update(lens=round(cam.data.lens, 3), sensor_width=round(cam.data.sensor_width, 3),
                            dof=bool(cam.data.dof.use_dof))
    counts = {}
    for o in sc.objects:
        counts[o.type] = counts.get(o.type, 0) + 1
    r = sc.render
    return {
        "scene": sc.name, "file": bpy.data.filepath or None,
        "collections": walk(sc.collection),
        "hero_collection": hero_coll.name if hero_coll else None, "hero_objects": hero,
        "materials": [{"name": k, "objects": v[:50]} for k, v in sorted(mats.items())],
        "lights": lights, "camera": cam_info, "object_counts": counts,
        "frame_range": {"start": sc.frame_start, "end": sc.frame_end, "current": sc.frame_current,
                        "fps": round(r.fps / r.fps_base, 4)},
        "render": {"engine": r.engine, "resolution": [r.resolution_x, r.resolution_y],
                   "percentage": r.resolution_percentage, "view_transform": sc.view_settings.view_transform,
                   "look": sc.view_settings.look},
    }


@command("exec_python")
def cmd_exec_python(args):
    """Run ``args['code']`` on the main thread. Variables persist between calls unless ``fresh``.

    Assign ``result = ...`` to return a JSON value. Exceptions (including ``SystemExit``) are
    captured into ``exception`` and never reach Blender.
    """
    code = args.get("code")
    if not isinstance(code, str):
        raise TypeError("exec_python needs args.code (a string)")
    if _STATE["ns"] is None or args.get("fresh"):
        _STATE["ns"] = {"__name__": "__blenduh_bridge__", "__builtins__": __builtins__}
        if bpy is not None:
            _STATE["ns"].update(bpy=bpy, C=bpy.context, D=bpy.data)
    ns = _STATE["ns"]
    ns["result"] = None
    out, err = io.StringIO(), io.StringIO()
    exc = None
    t0 = time.time()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            exec(compile(code, "<blenduh-bridge>", "exec"), ns)  # noqa: S102 -- the bridge's purpose
        except BaseException as e:  # noqa: BLE001 -- SystemExit / KeyboardInterrupt must not kill Blender
            exc = {"type": type(e).__name__, "message": str(e), "traceback": traceback.format_exc()[-4000:]}
    return {"stdout": out.getvalue(), "stderr": err.getvalue(), "result": to_jsonable(ns.get("result")),
            "exception": exc, "seconds": round(time.time() - t0, 4)}


@command("render_preview")
def cmd_render_preview(args):
    """Render the active camera at draft quality to a PNG; every touched setting is restored."""
    sc = _scene(args)
    if sc.camera is None:
        raise RuntimeError(f"scene {sc.name!r} has no active camera")
    samples = max(1, int(args.get("samples", 16)))
    pct = min(100, max(1, int(args.get("percentage", 50))))
    path = args.get("path") or os.path.join(tempfile.gettempdir(), "blenduh_bridge",
                                            f"preview_{os.getpid()}_{int(time.time() * 1000)}.png")
    path = os.path.abspath(os.path.expanduser(path))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    r, ims = sc.render, sc.render.image_settings
    saved = []

    def setattr_saved(obj, attr, value):
        if hasattr(obj, attr):
            saved.append((obj, attr, getattr(obj, attr)))
            setattr(obj, attr, value)

    t0 = time.time()
    try:
        setattr_saved(ims, "media_type", "IMAGE")
        setattr_saved(ims, "file_format", "PNG")
        setattr_saved(ims, "color_mode", "RGBA" if r.film_transparent else "RGB")
        setattr_saved(ims, "color_depth", "8")
        setattr_saved(r, "filepath", path)
        setattr_saved(r, "use_file_extension", False)
        setattr_saved(r, "resolution_percentage", pct)
        if r.engine == "CYCLES":
            setattr_saved(sc.cycles, "samples", samples)
            setattr_saved(sc.cycles, "use_adaptive_sampling", True)
            setattr_saved(sc.cycles, "time_limit", float(args.get("time_limit", 0.0)))
        elif hasattr(sc, "eevee"):
            setattr_saved(sc.eevee, "taa_render_samples", samples)
        bpy.ops.render.render(write_still=True, scene=sc.name)
    finally:
        for obj, attr, value in reversed(saved):
            with contextlib.suppress(Exception):
                setattr(obj, attr, value)
    if not os.path.isfile(path):
        raise RuntimeError(f"render finished but {path} was not written")
    return {"path": path, "width": int(r.resolution_x * pct / 100), "height": int(r.resolution_y * pct / 100),
            "engine": r.engine, "samples": samples, "camera": sc.camera.name, "seconds": round(time.time() - t0, 3)}


@command("shutdown")
def cmd_shutdown(args):
    serving = _STATE["serving"]
    stop_server()
    return {"stopped": True, "blender_exits": bool(serving and bpy is not None and bpy.app.background)}


# =========================================================================== client
class BridgeClient:
    """Blocking client: ``BridgeClient().call("ping")`` or the typed helpers below."""

    def __init__(self, host=DEFAULT_HOST, port=DEFAULT_PORT, timeout=JOB_TIMEOUT_S, token=None):
        self.host, self.port, self.timeout = host, int(port), float(timeout)
        self.token = os.environ.get(TOKEN_ENV, "") if token is None else str(token)
        self._sock = None
        self._buf = b""
        self._id = 0
        self._lock = threading.Lock()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def connect(self):
        if self._sock is None:
            try:
                self._sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
            except OSError as e:
                raise BridgeError(f"cannot reach blenduh bridge at {self.host}:{self.port} ({e}); "
                                  "start it in Blender first (see this file's docstring)") from e
            self._buf = b""
        return self

    def close(self):
        if self._sock is not None:
            with contextlib.suppress(OSError):
                self._sock.close()
            self._sock = None

    def request(self, cmd, args=None, timeout=None):
        """Send one request and return the raw response dict (``ok`` may be false)."""
        with self._lock:
            self.connect()
            self._id += 1
            req = {"id": self._id, "cmd": cmd, "args": args or {}, "token": self.token}
            if timeout is not None:
                req["timeout"] = float(timeout)
            try:
                self._sock.sendall((json.dumps(req) + "\n").encode("utf-8"))
                while b"\n" not in self._buf:
                    chunk = self._sock.recv(65536)
                    if not chunk:
                        raise BridgeError("bridge closed the connection")
                    self._buf += chunk
            except OSError as e:
                self.close()
                raise BridgeError(f"bridge transport error: {e}") from e
            line, self._buf = self._buf.split(b"\n", 1)
            return json.loads(line.decode("utf-8"))

    def call(self, cmd, **args):
        resp = self.request(cmd, args)
        if not resp.get("ok"):
            raise BridgeError(resp.get("error", "unknown bridge error") +
                              (("\n" + resp["traceback"]) if resp.get("traceback") else ""))
        return resp["result"]

    def ping(self):
        return self.call("ping")

    def scene_info(self, scene=None):
        return self.call("scene_info", **({"scene": scene} if scene else {}))

    def exec_python(self, code, fresh=False, raise_on_error=True):
        res = self.call("exec_python", code=code, fresh=bool(fresh))
        if raise_on_error and res.get("exception"):
            raise BridgeError(f"exec_python raised {res['exception']['type']}: {res['exception']['message']}\n"
                              f"{res['exception']['traceback']}")
        return res

    def render_preview(self, samples=16, percentage=50, path=None):
        args = {"samples": samples, "percentage": percentage}
        if path:
            args["path"] = path
        return self.call("render_preview", **args)

    def shutdown(self):
        return self.call("shutdown")


# =========================================================================== Blender add-on UI
if bpy is not None:
    class BLENDUH_OT_bridge_start(bpy.types.Operator):
        """Start the blenduh localhost bridge (127.0.0.1 only)"""
        bl_idname = "blenduh.bridge_start"
        bl_label = "Start Bridge"

        port: bpy.props.IntProperty(name="Port", default=DEFAULT_PORT, min=1024, max=65535)

        def execute(self, context):
            try:
                host, port = start_server(port=self.port, use_timer=True)
            except (OSError, RuntimeError, ValueError) as e:
                self.report({"ERROR"}, f"blenduh bridge: {e}")
                return {"CANCELLED"}
            self.report({"INFO"}, f"blenduh bridge listening on {host}:{port}")
            return {"FINISHED"}

    class BLENDUH_OT_bridge_stop(bpy.types.Operator):
        """Stop the blenduh localhost bridge"""
        bl_idname = "blenduh.bridge_stop"
        bl_label = "Stop Bridge"

        def execute(self, context):
            stop_server()
            return {"FINISHED"}

    class VIEW3D_PT_blenduh_bridge(bpy.types.Panel):
        bl_label = "blenduh bridge"
        bl_space_type = "VIEW_3D"
        bl_region_type = "UI"
        bl_category = "Blenduh"

        def draw(self, context):
            col = self.layout.column()
            if is_running():
                host, port = server_address()
                col.label(text=f"Listening on {host}:{port}", icon="LINKED")
                col.operator(BLENDUH_OT_bridge_stop.bl_idname, icon="CANCEL")
            else:
                col.label(text="Stopped", icon="UNLINKED")
                col.operator(BLENDUH_OT_bridge_start.bl_idname, icon="PLAY")

    _CLASSES = (BLENDUH_OT_bridge_start, BLENDUH_OT_bridge_stop, VIEW3D_PT_blenduh_bridge)
else:
    _CLASSES = ()


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    stop_server()
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)


# =========================================================================== CLI
def _parse(argv):
    ap = argparse.ArgumentParser(prog="blenduh_mcp_bridge.py", description=__doc__.split("\n")[0])
    ap.add_argument("--host", default=DEFAULT_HOST)
    ap.add_argument("--port", type=int, default=int(os.environ.get("BLENDUH_BRIDGE_PORT", DEFAULT_PORT)))
    ap.add_argument("--token", default=None, help=f"shared secret (default ${TOKEN_ENV})")
    ap.add_argument("--timeout", type=float, default=JOB_TIMEOUT_S)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="inside Blender: start the server (blocks in --background)")
    s.add_argument("--idle-timeout", type=float, default=None)
    sub.add_parser("ping")
    s = sub.add_parser("scene-info")
    s.add_argument("--scene")
    s = sub.add_parser("exec", help="run Python on Blender's main thread; `result = ...` is returned")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--code")
    g.add_argument("--file", help="path, or - for stdin")
    s.add_argument("--fresh", action="store_true", help="start from an empty namespace")
    s = sub.add_parser("render-preview")
    s.add_argument("--samples", type=int, default=16)
    s.add_argument("--percentage", type=int, default=50)
    s.add_argument("--out", default=None)
    sub.add_parser("shutdown")
    return ap.parse_args(argv)


def main(argv=None):
    if argv is None:
        argv = sys.argv[sys.argv.index("--") + 1:] if (bpy is not None and "--" in sys.argv) else sys.argv[1:]
    a = _parse(argv)
    if a.cmd == "serve":
        if bpy is None:
            sys.exit("`serve` runs inside Blender: blender [-b] scene.blend --python blenduh_mcp_bridge.py -- serve")
        if bpy.app.background:
            serve_forever(a.host, a.port, a.token, idle_timeout=a.idle_timeout)
        else:
            start_server(a.host, a.port, a.token, use_timer=True)
        return 0
    c = BridgeClient(a.host, a.port, a.timeout, a.token)
    try:
        if a.cmd == "ping":
            res = c.ping()
        elif a.cmd == "scene-info":
            res = c.scene_info(a.scene)
        elif a.cmd == "exec":
            code = a.code if a.code is not None else (sys.stdin.read() if a.file == "-" else open(a.file).read())
            res = c.exec_python(code, fresh=a.fresh, raise_on_error=False)
        elif a.cmd == "render-preview":
            res = c.render_preview(a.samples, a.percentage, a.out)
        else:
            res = c.shutdown()
    except BridgeError as e:
        print(f"blenduh bridge: {e}", file=sys.stderr)
        return 1
    finally:
        c.close()
    print(json.dumps(res, indent=2))
    return 1 if (a.cmd == "exec" and res.get("exception")) else 0


if __name__ == "__main__":
    rc = main()
    if bpy is None:
        sys.exit(rc)
    elif rc:
        raise SystemExit(rc)
