"""Live proof for skills/blender-production/tools/blenduh_mcp_bridge.py (Blender 5.3.1).

ONE command runs everything from plain Python 3:

  python3 tests/test_mcp_bridge.py

Phase 1 (plain python, no Blender): the TCP protocol and the main-thread queue. The server
refuses non-loopback binds and listens on 127.0.0.1; requests queued by network threads only
run when the main thread calls ``pump()``; malformed JSON, unknown commands, bad tokens, bpy-only
commands, ``exec_python`` stdout/stderr/result/exception/SystemExit capture, a persistent
namespace, 8 concurrent clients, and ``stop_server()`` failing queued jobs cleanly.

Phase 2 (live): spawns ``blender --background --factory-startup --python-exit-code 3`` running
THIS file, which treats every warning as an error, builds a HERO scene, checks the add-on
``register()`` / ``unregister()`` and the GUI ``bpy.app.timers`` pump path, then serves via
``serve_forever``. The client drives ``ping``, ``scene_info``, ``exec_python`` (mutating the scene
on Blender's main thread, then reading it back), concurrent exec calls, ``render_preview`` (PNG
written at draft size, render settings restored) and ``shutdown``; Blender must exit 0 with no
warning or traceback in its output.
"""

from __future__ import annotations

import os
import socket
import struct
import subprocess
import sys
import threading
import time
import warnings

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TOOLS = os.path.join(ROOT, "skills", "blender-production", "tools")
BRIDGE = os.path.join(TOOLS, "blenduh_mcp_bridge.py")
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

try:
    import bpy
    IN_BLENDER = True
except ImportError:
    IN_BLENDER = False

warnings.simplefilter("error")
import blenduh_mcp_bridge as br  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    detail = str(detail)
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  [{detail[:200]}]" if detail and (not cond or len(detail) < 120) else ""),
          flush=True)
    if not cond:
        raise AssertionError(f"{name}: {detail}")


def raises(fn, exc=Exception):
    try:
        fn()
    except exc as e:  # noqa: BLE001
        return e
    return None


def find_blender():
    env = os.environ.get("BLENDER_BIN") or os.environ.get("BLENDER")
    for cand in (env, "/Applications/Blender.app/Contents/MacOS/blender"):
        if cand and os.path.isfile(cand):
            return cand
    import shutil
    return shutil.which("blender")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def png_size(path):
    with open(path, "rb") as fh:
        head = fh.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", head[16:24])


# =========================================================================== phase 1: protocol
def pumped(fn, timeout=15.0):
    """Run client ``fn`` on a worker thread while THIS (main) thread pumps the bridge queue."""
    box = {}

    def run():
        try:
            box["value"] = fn()
        except BaseException as e:  # noqa: BLE001
            box["error"] = e

    t = threading.Thread(target=run)
    t.start()
    t0 = time.time()
    while t.is_alive() and time.time() - t0 < timeout:
        br.pump()
        time.sleep(0.002)
    t.join(1.0)
    if "error" in box:
        raise box["error"]
    return box.get("value")


def one_shot(port, token, method="request", *a):
    with br.BridgeClient(port=port, token=token, timeout=10) as cl:
        return getattr(cl, method)(*a)


def raw_lines(port, payloads):
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    out = []
    try:
        for p in payloads:
            s.sendall(p)
            buf = b""
            while b"\n" not in buf:
                buf += s.recv(65536)
            out.append(br.json.loads(buf.split(b"\n", 1)[0]))
    finally:
        s.close()
    return out


def phase_protocol():
    print("phase 1: protocol + main-thread queue (no Blender)", flush=True)
    check("bpy absent in plain python", br.bpy is None)
    for bad in ("0.0.0.0", "192.168.1.10", "::"):
        e = raises(lambda bad=bad: br.start_server(host=bad, port=0, use_timer=False), ValueError)
        check(f"refuses non-loopback bind {bad}", e is not None and "127.0.0.1" in str(e), e)
    check("nothing listening after refusals", not br.is_running())

    host, port = br.start_server(port=0, use_timer=False, token="")
    check("binds 127.0.0.1 only", host == "127.0.0.1" and br._STATE["sock"].getsockname()[0] == "127.0.0.1",
          br._STATE["sock"].getsockname())
    check("double start refused", raises(lambda: br.start_server(port=0), RuntimeError) is not None)

    seen = []

    @br.command("_probe_thread")
    def _probe(args):
        seen.append(threading.current_thread() is threading.main_thread())
        return {"echo": args.get("x")}

    c = br.BridgeClient(port=port, timeout=10)
    # queued work does not run until the main thread pumps
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("r", c.call("_probe_thread", x=7)))
    t.start()
    time.sleep(0.3)
    check("request waits for main-thread pump", t.is_alive() and not seen)
    t0 = time.time()
    while t.is_alive() and time.time() - t0 < 5:
        br.pump()
        time.sleep(0.002)
    t.join(1)
    check("handler ran on the main thread", seen == [True] and box.get("r") == {"echo": 7}, (seen, box))

    p = pumped(c.ping)
    check("ping without bpy", p["bridge"] == br.BRIDGE_VERSION and p["blender"] is None and p["thread"] == "MainThread", p)

    bad = raw_lines(port, [b"{not json\n", b"[1, 2]\n", b'{"id": 9, "cmd": "nope"}\n'])
    check("malformed JSON rejected", bad[0]["ok"] is False and "bad request" in bad[0]["error"], bad[0])
    check("non-object request rejected", bad[1]["ok"] is False and "JSON object" in bad[1]["error"], bad[1])
    check("unknown command rejected with id", bad[2]["ok"] is False and bad[2]["id"] == 9 and "unknown command" in bad[2]["error"], bad[2])

    e = pumped(lambda: raises(c.scene_info, br.BridgeError))
    check("bpy-only command errors cleanly", e is not None and "needs Blender" in str(e), e)

    r = pumped(lambda: c.exec_python("print('hi'); import sys; print('oops', file=sys.stderr); x = 41; result = {'v': x + 1}", fresh=True))
    check("exec_python stdout/stderr/result", r["stdout"] == "hi\n" and r["stderr"] == "oops\n" and r["result"] == {"v": 42}, r)
    r = pumped(lambda: c.exec_python("result = x * 2"))
    check("exec_python namespace persists", r["result"] == 82, r)
    r = pumped(lambda: c.exec_python("result = 'x' in globals()", fresh=True))
    check("exec_python fresh namespace", r["result"] is False, r)
    r = pumped(lambda: c.exec_python("print('before'); raise ValueError('boom')", raise_on_error=False))
    check("exec_python exception captured", r["exception"]["type"] == "ValueError" and "boom" in r["exception"]["traceback"]
          and r["stdout"] == "before\n", r["exception"])
    e = pumped(lambda: raises(lambda: c.exec_python("raise KeyError('k')"), br.BridgeError))
    check("exec_python raise_on_error", e is not None and "KeyError" in str(e), e)
    r = pumped(lambda: c.exec_python("import sys; sys.exit(3)", raise_on_error=False))
    check("SystemExit captured, server alive", r["exception"]["type"] == "SystemExit" and pumped(c.ping)["bridge"], r["exception"])
    r = pumped(lambda: c.exec_python("result = {'s': {1}, 't': (1, 2.5), 'f': float('nan'), 'o': object}"))
    check("result made JSON-safe", r["result"]["s"] == [1] and r["result"]["t"] == [1, 2.5] and r["result"]["f"] is None
          and "object" in r["result"]["o"], r["result"])

    # 8 concurrent clients, 5 calls each: all serialized onto the main thread
    errs, oks = [], []

    def worker(i):
        try:
            with br.BridgeClient(port=port, timeout=20) as cc:
                for j in range(5):
                    rr = cc.exec_python(f"import threading; result = [{i}, {j}, threading.current_thread() is threading.main_thread()]")
                    oks.append(tuple(rr["result"]))
        except Exception as ex:  # noqa: BLE001
            errs.append(ex)

    ths = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for th in ths:
        th.start()
    t0 = time.time()
    while any(th.is_alive() for th in ths) and time.time() - t0 < 20:
        br.pump()
        time.sleep(0.001)
    for th in ths:
        th.join(1)
    check("8 concurrent clients x 5 calls", not errs and len(oks) == 40 and all(o[2] for o in oks)
          and len(set(o[:2] for o in oks)) == 40, errs or len(oks))
    c.close()

    # queued jobs fail cleanly on stop
    c2 = br.BridgeClient(port=port, timeout=10)
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("r", c2.request("ping")))
    t.start()
    t0 = time.time()
    while br._STATE["queue"].qsize() == 0 and time.time() - t0 < 5:
        time.sleep(0.01)
    check("stop_server returns True", br.stop_server() is True)
    t.join(5)
    check("queued job answered 'bridge stopped'", box.get("r", {}).get("error") == "bridge stopped", box)
    check("stop_server idempotent", br.stop_server() is False and not br.is_running())
    c2.close()
    e = raises(lambda: one_shot(port, "", "ping"), br.BridgeError)
    check("port closed after stop", e is not None and "cannot reach" in str(e), e)

    # token auth
    host, port = br.start_server(port=0, use_timer=False, token="s3cret")
    r = pumped(lambda: one_shot(port, "", "request", "ping"))
    check("missing token rejected", r["ok"] is False and "unauthorized" in r["error"], r)
    r = pumped(lambda: one_shot(port, "wrong", "request", "ping"))
    check("wrong token rejected", r["ok"] is False and "unauthorized" in r["error"], r)
    r = pumped(lambda: one_shot(port, "s3cret", "ping"))
    check("right token accepted", r["bridge"] == br.BRIDGE_VERSION, r)
    r = pumped(lambda: one_shot(port, "s3cret", "shutdown"))
    check("shutdown command stops the server", r["stopped"] and not br.is_running(), r)
    br._HANDLERS.pop("_probe_thread", None)


# =========================================================================== phase 2: live Blender
LIVE_TOKEN = "live-token-123"


def blender_side(port):
    """Runs INSIDE Blender (background): scene + add-on + timer checks, then serve until shutdown."""
    print("blender side: building scene", flush=True)
    scene = bpy.context.scene
    hero = bpy.data.collections.new("HERO")
    scene.collection.children.link(hero)
    cube = bpy.data.objects["Cube"]
    for col in list(cube.users_collection):
        col.objects.unlink(cube)
    hero.objects.link(cube)
    mat = bpy.data.materials.new("HeroClay")
    mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.8, 0.35, 0.1, 1.0)
    cube.data.materials.clear()
    cube.data.materials.append(mat)
    scene.frame_start, scene.frame_end = 1, 48
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = 320, 180, 100
    scene.render.filepath = "//untouched_"

    br.register()
    ok = all(hasattr(bpy.types, n) for n in ("BLENDUH_OT_bridge_start", "BLENDUH_OT_bridge_stop", "VIEW3D_PT_blenduh_bridge"))
    br.unregister()
    gone = not any(hasattr(bpy.types, n) for n in ("BLENDUH_OT_bridge_start", "VIEW3D_PT_blenduh_bridge"))
    print(f"ADDON register={ok} unregister={gone}", flush=True)
    if not (ok and gone):
        raise SystemExit(4)

    br.start_server(port=0, use_timer=True)
    reg = bpy.app.timers.is_registered(br._timer)
    nxt = br._timer()
    br.stop_server()
    unreg = not bpy.app.timers.is_registered(br._timer)
    print(f"TIMER registered={reg} interval={nxt} unregistered={unreg}", flush=True)
    if not (reg and nxt == br.PUMP_INTERVAL_S and unreg):
        raise SystemExit(5)

    br.serve_forever(port=port, token=LIVE_TOKEN, idle_timeout=180)
    print("blender side: served, exiting", flush=True)


def phase_live():
    print("phase 2: live Blender 5.x bridge", flush=True)
    blender = find_blender()
    check("Blender found", blender is not None, blender)
    port = free_port()
    proc = subprocess.Popen([blender, "--background", "--factory-startup", "--python-exit-code", "3",
                             "--python", os.path.abspath(__file__), "--", "--blender-side", str(port)],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    lines = []
    reader = threading.Thread(target=lambda: lines.extend(iter(proc.stdout.readline, "")), daemon=True)
    reader.start()
    c = br.BridgeClient(port=port, timeout=120, token=LIVE_TOKEN)
    try:
        t0 = time.time()
        while True:
            try:
                ping = c.ping()
                break
            except br.BridgeError:
                if proc.poll() is not None or time.time() - t0 > 120:
                    check("bridge came up", False, "".join(lines)[-3000:])
                time.sleep(0.25)
        check("live ping", ping["blender"].startswith("5.") and ping["background"] is True and ping["object_count"] == 3
              and ping["thread"] == "MainThread", ping)
        out = "".join(lines)
        check("add-on register/unregister in Blender", "ADDON register=True unregister=True" in out)
        check("GUI timer pump registers/unregisters", "TIMER registered=True interval=0.05 unregistered=True" in out)
        r = one_shot(port, "nope", "request", "ping")
        check("live bad token rejected", r["ok"] is False and "unauthorized" in r["error"], r)

        si = c.scene_info()
        hero_names = [o["name"] for o in si["hero_objects"]]
        check("scene_info hero objects", si["hero_collection"] == "HERO" and hero_names == ["Cube"]
              and si["hero_objects"][0]["materials"] == ["HeroClay"], si["hero_objects"])
        check("scene_info collections", any(cc["name"] == "HERO" for cc in si["collections"]), si["collections"])
        check("scene_info materials", [m["name"] for m in si["materials"]] == ["HeroClay"], si["materials"])
        check("scene_info lights", [li["name"] for li in si["lights"]] == ["Light"] and si["lights"][0]["type"] == "POINT", si["lights"])
        check("scene_info camera", si["camera"]["name"] == "Camera" and si["camera"]["lens"] > 0, si["camera"])
        check("scene_info frame range", si["frame_range"]["start"] == 1 and si["frame_range"]["end"] == 48, si["frame_range"])
        check("scene_info render", si["render"]["engine"] == "CYCLES" and si["render"]["resolution"] == [320, 180], si["render"])

        r = c.exec_python(
            "import bmesh, threading\n"
            "me = bpy.data.meshes.new('BridgeProbe')\n"
            "bm = bmesh.new(); bmesh.ops.create_cube(bm, size=0.2); bm.to_mesh(me); bm.free()\n"
            "ob = bpy.data.objects.new('BridgeProbe', me)\n"
            "D.collections['HERO'].objects.link(ob)\n"
            "ob.location = (1.0, 2.0, 0.1)\n"
            "print('linked', ob.name)\n"
            "result = {'main': threading.current_thread() is threading.main_thread(), 'loc': ob.location, 'n': len(C.scene.objects)}\n")
        check("exec_python mutates scene on main thread", r["result"] == {"main": True, "loc": [1.0, 2.0, 0.10000000149011612], "n": 4}
              and r["stdout"] == "linked BridgeProbe\n", r)
        si = c.scene_info()
        check("mutation visible to scene_info", sorted(o["name"] for o in si["hero_objects"]) == ["BridgeProbe", "Cube"],
              si["hero_objects"])
        r = c.exec_python("bpy.data.objects['DoesNotExist']", raise_on_error=False)
        check("live exception captured", r["exception"]["type"] == "KeyError", r["exception"])
        r = c.exec_python("import sys; sys.exit(7)", raise_on_error=False)
        check("live SystemExit captured, Blender alive", r["exception"]["type"] == "SystemExit" and c.ping()["object_count"] == 4)

        c.exec_python("counter = 0")
        errs = []

        def bump():
            try:
                with br.BridgeClient(port=port, timeout=60, token=LIVE_TOKEN) as cc:
                    for _ in range(3):
                        cc.exec_python("counter += 1\nC.scene.frame_current = (counter % 40) + 1")
            except Exception as ex:  # noqa: BLE001
                errs.append(ex)

        ths = [threading.Thread(target=bump) for _ in range(6)]
        for th in ths:
            th.start()
        for th in ths:
            th.join(60)
        check("6 concurrent live clients serialized", not errs and c.exec_python("result = counter")["result"] == 18, errs)

        pv = c.render_preview(samples=4, percentage=50)
        size = png_size(pv["path"]) if os.path.isfile(pv["path"]) else None
        check("render_preview writes a draft PNG", size == (160, 90) and (pv["width"], pv["height"]) == (160, 90)
              and pv["engine"] == "CYCLES" and pv["camera"] == "Camera", (pv, size))
        r = c.exec_python("r = C.scene.render; result = [r.resolution_percentage, r.filepath, C.scene.cycles.samples != 4]")
        check("render settings restored", r["result"] == [100, "//untouched_", True], r["result"])
        os.remove(pv["path"])

        sd = c.shutdown()
        check("live shutdown", sd["stopped"] and sd["blender_exits"], sd)
        c.close()
        rc = proc.wait(60)
        reader.join(5)
        out = "".join(lines)
        check("Blender exited 0", rc == 0, f"rc={rc}\n{out[-3000:]}")
        check("served and exited cleanly", "blender side: served, exiting" in out, out[-2000:])
        bad = [ln for ln in out.splitlines() if "Warning" in ln or "warning:" in ln.lower() or "Traceback" in ln]
        check("zero warnings / tracebacks in Blender output", not bad, bad)
    finally:
        c.close()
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
        phase_protocol()
        phase_live()
    except AssertionError as e:
        print(f"\nFAILED: {e}", flush=True)
        print(f"{sum(ok for _, ok in RESULTS)}/{len(RESULTS)} checks passed before the failure")
        return 1
    print(f"\ntest_mcp_bridge: {len(RESULTS)}/{len(RESULTS)} checks passed, 0 warnings ({time.time() - t0:.1f}s)")
    return 0


if __name__ == "__main__":
    rc = main()
    if not IN_BLENDER:
        sys.exit(rc)
