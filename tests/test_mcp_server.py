"""Live proof for skills/blender-production/tools/blenduh_mcp_server.py (stdio MCP, JSON-RPC 2.0).

ONE command runs everything from plain Python 3:

  python3 tests/test_mcp_server.py

Phase 1 (offline): spawns the server as a real subprocess and speaks newline-delimited JSON-RPC
over its stdin/stdout: ``initialize`` -> ``notifications/initialized`` -> ``ping`` -> ``tools/list``
(all 5 tools, well-formed JSON Schemas), every ``tools/call`` with NO bridge listening (structured
``isError: true`` carrying the exact Blender launch command, server stays alive), JSON-RPC errors
(-32700 / -32600 / -32601 / -32602), ``Content-Length`` framing, a clean stdout (every line is
JSON-RPC) and ``--print-config`` (valid JSON).

Phase 2 (protocol-identical bridge): runs the real ``blenduh_mcp_bridge`` server in-process
(plain python, no bpy; a pump thread plays Blender's main thread) and drives it through the MCP
subprocess: ping, exec (result / stdout / exception -> isError), bpy-only commands failing cleanly,
and ``BLENDUH_BRIDGE_TOKEN`` auth (right token accepted, wrong token rejected).

Phase 3 (live): ``blender --background --factory-startup --python-exit-code 3`` runs THIS file,
which builds a blenduh scene with every DeprecationWarning as an error and serves the bridge.
Through MCP: ``blenduh_ping``, ``blenduh_scene_info``, ``blenduh_exec`` (mutates the scene on the
main thread), ``blenduh_viewport_render`` (exact width x height PNG, resolution restored) and
``blenduh_review`` (sheet.png + verdict text). Blender must exit 0 with no warning / traceback.
"""

from __future__ import annotations

import json
import os
import queue
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import warnings

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TOOLS = os.path.join(ROOT, "skills", "blender-production", "tools")
SERVER = os.path.join(TOOLS, "blenduh_mcp_server.py")
BRIDGE = os.path.join(TOOLS, "blenduh_mcp_bridge.py")
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

try:
    import bpy
    IN_BLENDER = True
except ImportError:
    IN_BLENDER = False

warnings.simplefilter("error", DeprecationWarning)
import blenduh_mcp_bridge as br  # noqa: E402

TOOL_NAMES = ["blenduh_ping", "blenduh_scene_info", "blenduh_exec", "blenduh_viewport_render", "blenduh_review"]
LIVE_TOKEN = "mcp-live-token"
RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    detail = str(detail)
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  [{detail[:200]}]" if detail and (not cond or len(detail) < 120) else ""),
          flush=True)
    if not cond:
        raise AssertionError(f"{name}: {detail}")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def find_blender():
    env = os.environ.get("BLENDER_BIN") or os.environ.get("BLENDER")
    for cand in (env, "/Applications/Blender.app/Contents/MacOS/blender"):
        if cand and os.path.isfile(cand):
            return cand
    import shutil
    return shutil.which("blender")


def png_size(path):
    with open(path, "rb") as fh:
        head = fh.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", head[16:24])


class Mcp:
    """A real MCP server subprocess; every stdout line must be one JSON-RPC message."""

    def __init__(self, port, env_extra=None):
        env = dict(os.environ)
        env.pop(br.TOKEN_ENV, None)
        env.update(env_extra or {})
        self.proc = subprocess.Popen([sys.executable, SERVER, "--port", str(port)], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        self.lines, self.stderr, self.raw = queue.Queue(), [], []
        self._id = 0
        self.readers = [threading.Thread(target=self._read, daemon=True),
                        threading.Thread(target=lambda: self.stderr.extend(iter(self.proc.stderr.readline, b"")), daemon=True)]
        for t in self.readers:
            t.start()

    def _read(self):
        for line in iter(self.proc.stdout.readline, b""):
            self.raw.append(line)
            self.lines.put(line)

    def send_raw(self, data: bytes):
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def recv(self, timeout=30.0):
        return json.loads(self.lines.get(timeout=timeout))

    def request(self, method, params=None, timeout=60.0):
        self._id += 1
        msg = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            msg["params"] = params
        self.send_raw((json.dumps(msg) + "\n").encode())
        resp = self.recv(timeout)
        assert resp.get("id") == self._id, (resp, self._id)
        return resp

    def notify(self, method, params=None):
        msg = {"jsonrpc": "2.0", "method": method, **({"params": params} if params is not None else {})}
        self.send_raw((json.dumps(msg) + "\n").encode())

    def call(self, name, args=None, timeout=300.0):
        return self.request("tools/call", {"name": name, "arguments": args or {}}, timeout)["result"]

    def handshake(self):
        r = self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "blenduh-test", "version": "0"}})
        self.notify("notifications/initialized")
        return r

    def close(self):
        if self.proc.poll() is None:
            self.proc.stdin.close()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(5)
        for t in self.readers:
            t.join(5)
        self.proc.stdout.close()
        self.proc.stderr.close()
        return self.proc.returncode


def payload(res):
    return json.loads(res["content"][0]["text"])


# =========================================================================== phase 1
def phase_offline():
    print("phase 1: stdio protocol, bridge offline", flush=True)
    port = free_port()
    m = Mcp(port)
    try:
        r = m.handshake()["result"]
        check("initialize negotiates protocol", r["protocolVersion"] == "2025-06-18", r["protocolVersion"])
        check("initialize serverInfo + tools capability", r["serverInfo"]["name"] == "blenduh"
              and "tools" in r["capabilities"], r)
        check("initialized notification gets no reply; ping answers", m.request("ping")["result"] == {})
        r = m.request("initialize", {"protocolVersion": "1999-01-01"})["result"]
        check("unknown protocol -> server's latest", r["protocolVersion"] == "2025-06-18")

        tools = m.request("tools/list")["result"]["tools"]
        check("tools/list exposes exactly the 5 tools", [t["name"] for t in tools] == TOOL_NAMES, [t["name"] for t in tools])
        for t in tools:
            s = t["inputSchema"]
            ok = (isinstance(t["description"], str) and len(t["description"]) > 20 and s["type"] == "object"
                  and isinstance(s["properties"], dict) and set(s["required"]) <= set(s["properties"])
                  and all(isinstance(p.get("type"), str) for p in s["properties"].values()))
            check(f"{t['name']} schema well-formed", ok, s)
        req = {t["name"]: t["inputSchema"]["required"] for t in tools}
        check("required args", req == {"blenduh_ping": [], "blenduh_scene_info": [], "blenduh_exec": ["code"],
                                       "blenduh_viewport_render": ["path"], "blenduh_review": ["out_dir"]}, req)

        args = {"blenduh_exec": {"code": "result = 1"}, "blenduh_viewport_render": {"path": "/tmp/x.png"},
                "blenduh_review": {"out_dir": "/tmp/blenduh_review"}}
        for name in TOOL_NAMES:
            res = m.call(name, args.get(name), timeout=30)
            text = res["content"][0]["text"]
            check(f"{name} offline -> isError with launch hint", res["isError"] is True and res["content"][0]["type"] == "text"
                  and f"-- serve --port {port}" in text and BRIDGE in text and "No live Blender bridge" in text, text)
        check("server alive after offline calls", m.proc.poll() is None and m.request("ping")["result"] == {})

        r = m.request("tools/call", {"name": "nope", "arguments": {}})
        check("unknown tool -> -32602", r["error"]["code"] == -32602, r)
        r = m.request("resources/list")
        check("unknown method -> -32601", r["error"]["code"] == -32601, r)
        m.send_raw(b"{not json\n")
        r = m.recv()
        check("parse error -> -32700, id null", r["error"]["code"] == -32700 and r["id"] is None, r)
        m.send_raw(b'{"id": 77, "method": "ping"}\n')
        r = m.recv()
        check("missing jsonrpc -> -32600", r["error"]["code"] == -32600 and r["id"] == 77, r)
        res = m.call("blenduh_exec", {})
        check("missing required arg -> isError result", res["isError"] and "code" in res["content"][0]["text"], res)

        bad = []
        for ln in m.raw:
            try:
                if json.loads(ln).get("jsonrpc") != "2.0":
                    bad.append(ln)
            except ValueError:
                bad.append(ln)
        check("stdout carries only JSON-RPC messages", not bad, bad[:3])
    finally:
        rc = m.close()
    check("server exits 0 on stdin EOF", rc == 0, b"".join(m.stderr)[-500:])
    check("logs went to stderr", any(b"stdio server ready" in ln for ln in m.stderr))

    # Content-Length framing (LSP-style clients): answered in kind, then newline framing still works
    msgs = [json.dumps({"jsonrpc": "2.0", "id": 900, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}).encode(),
            json.dumps({"jsonrpc": "2.0", "id": 901, "method": "tools/list"}).encode()]
    data = b"".join(b"Content-Length: %d\r\nContent-Type: application/json\r\n\r\n%s" % (len(b), b) for b in msgs)
    data += b'{"jsonrpc": "2.0", "id": 902, "method": "ping"}\n'
    out = subprocess.run([sys.executable, SERVER, "--port", str(port)], input=data, capture_output=True, timeout=30)
    buf, framed = out.stdout, []
    for _ in msgs:
        head, _sep, rest = buf.partition(b"\r\n\r\n")
        n = int(head.split(b":", 1)[1])
        framed.append(json.loads(rest[:n]))
        buf = rest[n:]
    check("Content-Length requests answered framed", [r["id"] for r in framed] == [900, 901]
          and framed[0]["result"]["protocolVersion"] == "2024-11-05" and len(framed[1]["result"]["tools"]) == 5, framed)
    check("newline framing works after framed msgs", json.loads(buf) == {"jsonrpc": "2.0", "id": 902, "result": {}}, buf)

    out = subprocess.run([sys.executable, SERVER, "--print-config", "--port", "9911"], capture_output=True, text=True, timeout=30)
    cfg = json.loads(out.stdout)
    entry = cfg["mcpServers"]["blenduh"]
    check("--print-config prints valid JSON", out.returncode == 0 and os.path.isfile(entry["args"][0])
          and entry["env"]["BLENDUH_BRIDGE_PORT"] == "9911" and entry["command"], cfg)
    check("--print-config hints on stderr", "claude mcp add blenduh" in out.stderr and "serve --port 9911" in out.stderr)


# =========================================================================== phase 2
def phase_mock_bridge():
    print("phase 2: real bridge protocol in-process (no bpy)", flush=True)
    host, port = br.start_server(port=0, token="s3cret", use_timer=False)
    stop = threading.Event()

    def pump_loop():
        while not stop.is_set():
            br.pump()
            time.sleep(0.005)

    th = threading.Thread(target=pump_loop, daemon=True)
    th.start()
    good, bad = Mcp(port, {br.TOKEN_ENV: "s3cret"}), Mcp(port, {br.TOKEN_ENV: "wrong"})
    try:
        good.handshake()
        bad.handshake()
        res = good.call("blenduh_ping")
        p = payload(res)
        check("ping via MCP -> bridge", not res["isError"] and p["status"] == "connected" and p["bridge"] == br.BRIDGE_VERSION
              and p["port"] == port and res["structuredContent"] == p, p)
        res = good.call("blenduh_exec", {"code": "print('hi')\nx = 20\nresult = {'v': x + 1}"})
        p = payload(res)
        check("exec result + stdout", not res["isError"] and p["result"] == {"v": 21} and p["stdout"] == "hi\n", p)
        p = payload(good.call("blenduh_exec", {"code": "result = x * 2"}))
        check("exec namespace persists", p["result"] == 40, p)
        res = good.call("blenduh_exec", {"code": "result = x", "fresh": True})
        check("exec fresh namespace", res["isError"] and payload(res)["exception"]["type"] == "NameError")
        res = good.call("blenduh_exec", {"code": "1/0"})
        check("exec exception -> isError + traceback", res["isError"] and payload(res)["exception"]["type"] == "ZeroDivisionError")
        res = good.call("blenduh_scene_info")
        check("bpy-only command fails cleanly", res["isError"] and "needs Blender" in res["content"][0]["text"], res)
        res = good.call("blenduh_viewport_render", {"path": "/tmp/blenduh_never.png", "width": 64})
        check("render without bpy -> isError", res["isError"], res)
        res = bad.call("blenduh_ping")
        check("wrong BLENDUH_BRIDGE_TOKEN rejected", res["isError"] and "unauthorized" in res["content"][0]["text"], res)
        check("both servers alive", good.request("ping")["result"] == {} and bad.request("ping")["result"] == {})
    finally:
        good.close()
        bad.close()
        stop.set()
        th.join(2)
        br.stop_server()


# =========================================================================== phase 3
def blender_side(port):
    """Runs INSIDE Blender (background): a real blenduh scene, then the bridge until shutdown."""
    import blenduh as B
    B.new_scene(engine="CYCLES", quality="draft")
    body = B.rounded_box("Body", size=(0.3, 0.2, 0.1), corner_radius=0.02, edge_bevel=0.005)
    B.material(body, "anodized_aluminum", name="BodyMat")
    B.backdrop("sweep", subject=body)
    B.light_rig("softbox_product", subject=body)
    cam = B.camera("HeroCamera")
    B.frame(cam, [body])
    sc = bpy.context.scene
    sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = 480, 270, 100
    print("blender side: scene ready", flush=True)
    br.serve_forever(port=port, token=LIVE_TOKEN, idle_timeout=600)
    print("blender side: served, exiting", flush=True)


def phase_live():
    print("phase 3: live Blender bridge through MCP", flush=True)
    blender = find_blender()
    check("Blender found", blender is not None, blender)
    port = free_port()
    proc = subprocess.Popen([blender, "--background", "--factory-startup", "--python-exit-code", "3",
                             "--python", os.path.abspath(__file__), "--", "--blender-side", str(port)],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    lines = []
    reader = threading.Thread(target=lambda: lines.extend(iter(proc.stdout.readline, "")), daemon=True)
    reader.start()
    m = Mcp(port, {br.TOKEN_ENV: LIVE_TOKEN})
    out_dir = tempfile.mkdtemp(prefix="blenduh_mcp_live_")
    try:
        m.handshake()
        t0 = time.time()
        while True:
            res = m.call("blenduh_ping", timeout=30)
            if not res["isError"]:
                break
            if proc.poll() is not None or time.time() - t0 > 180:
                check("bridge came up", False, "".join(lines)[-3000:])
            time.sleep(0.5)
        p = payload(res)
        check("live blenduh_ping", p["blender"].startswith("5.") and p["background"] is True and p["thread"] == "MainThread", p)

        si = payload(m.call("blenduh_scene_info"))
        check("live scene_info hero", [o["name"] for o in si["hero_objects"]] == ["Body"]
              and si["hero_objects"][0]["materials"] == ["BodyMat"], si["hero_objects"])
        check("live scene_info camera + engine", si["camera"]["name"] == "HeroCamera" and si["render"]["engine"] == "CYCLES"
              and si["render"]["resolution"] == [480, 270], (si["camera"], si["render"]))
        check("live scene_info collections + lights", any(c["name"] == "HERO" for c in si["collections"]) and len(si["lights"]) >= 1)

        res = m.call("blenduh_exec", {"code": "import threading\nob = D.objects['Body']\nob.location.x += 0.0\n"
                                              "D.objects['Body']['mcp_touched'] = 1\nprint('touched')\n"
                                              "result = {'main': threading.current_thread() is threading.main_thread(),"
                                              " 'n': len(C.scene.objects), 'v': bpy.app.version_string}"})
        p = payload(res)
        check("live exec on main thread", not res["isError"] and p["result"]["main"] is True
              and p["result"]["v"].startswith("5.3") and p["stdout"] == "touched\n", p)
        res = m.call("blenduh_exec", {"code": "result = D.objects['Body']['mcp_touched']"})
        check("live exec mutation persists", payload(res)["result"] == 1)
        res = m.call("blenduh_exec", {"code": "D.objects['Nope']"})
        check("live exec exception -> isError", res["isError"] and payload(res)["exception"]["type"] == "KeyError")

        png = os.path.join(out_dir, "preview.png")
        res = m.call("blenduh_viewport_render", {"path": png, "width": 320, "height": 200, "samples": 4})
        p = payload(res)
        check("live viewport_render exact size", not res["isError"] and os.path.isfile(png) and png_size(png) == (320, 200)
              and p["path"] == png, (p, png_size(png) if os.path.isfile(png) else None))
        res = m.call("blenduh_exec", {"code": "r = C.scene.render\nresult = [r.resolution_x, r.resolution_y, r.resolution_percentage]"})
        check("live render resolution restored", payload(res)["result"] == [480, 270, 100], payload(res)["result"])
        png2 = os.path.join(out_dir, "preview_default.png")
        res = m.call("blenduh_viewport_render", {"path": png2, "samples": 2})
        check("live viewport_render default 50%", not res["isError"] and png_size(png2) == (240, 135), payload(res))

        res = m.call("blenduh_review", {"out_dir": os.path.join(out_dir, "review"), "quality": "draft"}, timeout=600)
        p = payload(res)
        check("live blenduh_review sheet", not res["isError"] and os.path.isfile(p["sheet_path"])
              and png_size(p["sheet_path"]) is not None, p if res["isError"] else p["sheet_path"])
        check("live blenduh_review verdict text", "REVIEW" in p["verdict"] and isinstance(p["ok"], bool)
              and isinstance(p["fails"], list), p["verdict"][:300])
        check("MCP server alive after live session", m.request("ping")["result"] == {})

        with br.BridgeClient(port=port, timeout=60, token=LIVE_TOKEN) as c:
            sd = c.shutdown()
        check("live shutdown", sd["stopped"] and sd["blender_exits"], sd)
        rc = proc.wait(120)
        reader.join(5)
        out = "".join(lines)
        check("Blender exited 0", rc == 0, f"rc={rc}\n{out[-3000:]}")
        check("served and exited cleanly", "blender side: served, exiting" in out, out[-2000:])
        bad = [ln for ln in out.splitlines() if "Warning" in ln or "warning:" in ln.lower() or "Traceback" in ln]
        check("zero warnings / tracebacks in Blender output", not bad, bad)
        res = m.call("blenduh_ping", timeout=30)
        check("bridge gone -> isError again, server alive", res["isError"] and "serve --port" in res["content"][0]["text"])
    finally:
        m.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait(10)
        proc.stdout.close()


def main():
    if IN_BLENDER:
        argv = sys.argv[sys.argv.index("--") + 1:]
        blender_side(int(argv[argv.index("--blender-side") + 1]))
        return 0
    t0 = time.time()
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            warnings.filterwarnings("error", category=DeprecationWarning)
            phase_offline()
            phase_mock_bridge()
            phase_live()
        check("0 Python warnings in the test process", not caught, [str(w.message) for w in caught])
    except AssertionError as e:
        print(f"\nFAILED: {e}", flush=True)
        print(f"{sum(ok for _, ok in RESULTS)}/{len(RESULTS)} checks passed before the failure")
        return 1
    print(f"\ntest_mcp_server: {len(RESULTS)}/{len(RESULTS)} checks passed, 0 warnings ({time.time() - t0:.1f}s)")
    return 0


if __name__ == "__main__":
    rc = main()
    if not IN_BLENDER:
        sys.exit(rc)
    elif rc:
        raise SystemExit(rc)
