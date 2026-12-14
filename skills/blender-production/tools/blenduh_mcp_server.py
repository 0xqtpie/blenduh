#!/usr/bin/env python3
"""blenduh_mcp_server.py -- opt-in, zero-dependency stdio MCP server for a live Blender session.

A thin MCP (JSON-RPC 2.0 over stdio) front end for the localhost TCP bridge in
``blenduh_mcp_bridge.py``: it never imports ``bpy`` and holds no Blender state. Start Blender with
the bridge, then point any MCP client at this file:

  blender scene.blend --python blenduh_mcp_bridge.py -- serve          # GUI, or add -b for headless
  python3 blenduh_mcp_server.py --print-config                         # Claude Code / Cursor JSON

Tools: blenduh_ping, blenduh_scene_info, blenduh_exec, blenduh_viewport_render, blenduh_review.
Framing: newline-delimited JSON (MCP stdio spec); ``Content-Length`` framed messages are also
accepted and answered in kind. stdout carries protocol messages only; logs go to stderr.
Bridge address / auth: ``--host`` / ``--port`` (``$BLENDUH_BRIDGE_PORT``, default 9876) and
``$BLENDUH_BRIDGE_TOKEN`` -- the same settings the bridge itself reads. When no bridge is
listening every tool returns ``isError: true`` with the exact launch command; the server never dies.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from blenduh_mcp_bridge import BRIDGE_VERSION, DEFAULT_HOST, DEFAULT_PORT, TOKEN_ENV, BridgeClient, BridgeError  # noqa: E402

SERVER_NAME, SERVER_VERSION = "blenduh", "1.0.0"
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
BRIDGE = os.path.join(HERE, "blenduh_mcp_bridge.py")


def log(*parts):
    print("blenduh-mcp:", *parts, file=sys.stderr, flush=True)


def _blender_bin():
    for cand in (os.environ.get("BLENDER_BIN"), os.environ.get("BLENDER"),
                 "/Applications/Blender.app/Contents/MacOS/blender"):
        if cand and os.path.isfile(cand):
            return cand
    return shutil.which("blender") or "blender"


def launch_hint(port):
    return f'"{_blender_bin()}" --python "{BRIDGE}" -- serve --port {port}'


def _obj(props, required=()):
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


TOOLS = [
    {"name": "blenduh_ping", "description": "Check whether a live Blender bridge is reachable; returns "
     "Blender version, scene, object count and bridge status.", "inputSchema": _obj({})},
    {"name": "blenduh_scene_info", "description": "Live scene summary: collections, HERO objects, materials, "
     "lights, active camera, render engine/resolution and frame range.",
     "inputSchema": _obj({"scene": {"type": "string", "description": "Scene name (default: active scene)"}})},
    {"name": "blenduh_exec", "description": "Execute Python on Blender's main thread (bpy, C, D preloaded; "
     "variables persist). Assign `result = ...` to return JSON. Returns stdout, stderr, result, exception.",
     "inputSchema": _obj({"code": {"type": "string", "description": "Python source"},
                          "fresh": {"type": "boolean", "description": "Start from an empty namespace"}}, ["code"])},
    {"name": "blenduh_viewport_render", "description": "Render a quick draft PNG of the active camera in the "
     "live session (render settings are restored afterwards).",
     "inputSchema": _obj({"path": {"type": "string", "description": "Output PNG path"},
                          "width": {"type": "integer", "minimum": 16, "maximum": 8192},
                          "height": {"type": "integer", "minimum": 16, "maximum": 8192},
                          "samples": {"type": "integer", "minimum": 1, "maximum": 4096}}, ["path"])},
    {"name": "blenduh_review", "description": "Run blenduh.review() in the live session: 4-panel look-dev sheet "
     "+ merged geometry/material/lighting/render audits. Returns the sheet path and verdict text.",
     "inputSchema": _obj({"out_dir": {"type": "string", "description": "Directory for sheet.png / report.json"},
                          "quality": {"type": "string", "enum": ["draft", "review", "final"]}}, ["out_dir"])},
]


class ToolError(Exception):
    """A tool-level failure reported to the client as ``isError: true`` (never a crash)."""


def _need(args, key):
    if not isinstance(args.get(key), str) or not args[key]:
        raise ToolError(f"missing required string argument `{key}`")
    return args[key]


class Server:
    def __init__(self, host=DEFAULT_HOST, port=DEFAULT_PORT, token=None, timeout=600.0):
        self.host, self.port, self.token, self.timeout = host, int(port), token, float(timeout)

    # ------------------------------------------------------------------ bridge
    def bridge(self, cmd, **args):
        client = BridgeClient(self.host, self.port, timeout=self.timeout, token=self.token)
        try:
            try:
                client.connect()
            except BridgeError as e:
                raise ToolError(f"No live Blender bridge at {self.host}:{self.port} ({e.__cause__ or e}).\n"
                                f"Launch Blender with the bridge, then retry:\n  {launch_hint(self.port)}") from None
            resp = client.request(cmd, args)
        except BridgeError as e:
            raise ToolError(f"bridge error: {e}") from None
        finally:
            client.close()
        if not resp.get("ok"):
            raise ToolError(resp.get("error", "unknown bridge error") + (("\n" + resp["traceback"]) if resp.get("traceback") else ""))
        return resp["result"]

    def exec_py(self, code):
        res = self.bridge("exec_python", code=code)
        if res.get("exception"):
            raise ToolError(f"{res['exception']['type']}: {res['exception']['message']}\n"
                            f"{res['exception']['traceback']}\nstdout:\n{res.get('stdout', '')}")
        return res

    # ------------------------------------------------------------------ tools
    def t_ping(self, a):
        return dict(self.bridge("ping"), status="connected", host=self.host, port=self.port)

    def t_scene_info(self, a):
        return self.bridge("scene_info", **({"scene": a["scene"]} if a.get("scene") else {}))

    def t_exec(self, a):
        res = self.bridge("exec_python", code=_need(a, "code"), fresh=bool(a.get("fresh")))
        return res, bool(res.get("exception"))

    def t_viewport_render(self, a):
        path = os.path.abspath(os.path.expanduser(_need(a, "path")))
        w, h = a.get("width"), a.get("height")
        args = {"path": path, "samples": int(a.get("samples") or 16), "percentage": 100 if (w or h) else 50}
        if not (w or h):
            return self.bridge("render_preview", **args)
        rs = "bpy.context.scene.render"
        saved = self.exec_py(f"result = [{rs}.resolution_x, {rs}.resolution_y]")["result"]
        w = int(w or round(int(h) * saved[0] / saved[1]))
        h = int(h or round(w * saved[1] / saved[0]))
        self.exec_py(f"{rs}.resolution_x, {rs}.resolution_y = {w}, {h}")
        try:
            return self.bridge("render_preview", **args)
        finally:
            self.exec_py(f"{rs}.resolution_x, {rs}.resolution_y = {saved[0]}, {saved[1]}")

    def t_review(self, a):
        out_dir = os.path.abspath(os.path.expanduser(_need(a, "out_dir")))
        quality = a.get("quality") or "draft"
        code = (f"import sys\nif {HERE!r} not in sys.path: sys.path.insert(0, {HERE!r})\n"
                "import blenduh as _B\n"
                f"_rep = _B.review({out_dir!r}, quality={quality!r})\n"
                "result = {'sheet_path': _rep.get('sheet_path'), 'ok': _rep.get('ok'),\n"
                "          'fails': [f.get('code') for f in _rep['verdict'].get('fails', [])],\n"
                "          'warns': [w.get('code') for w in _rep['verdict'].get('warns', [])]}\n")
        res = self.exec_py(code)
        return dict(res["result"], verdict=res.get("stdout", "").strip(), seconds=res.get("seconds"))

    HANDLERS = {"blenduh_ping": "t_ping", "blenduh_scene_info": "t_scene_info", "blenduh_exec": "t_exec",
                "blenduh_viewport_render": "t_viewport_render", "blenduh_review": "t_review"}

    def call_tool(self, name, args):
        try:
            out = getattr(self, self.HANDLERS[name])(args)
            payload, is_err = out if isinstance(out, tuple) else (out, False)
        except ToolError as e:
            return {"content": [{"type": "text", "text": str(e)}], "isError": True}
        except Exception as e:  # noqa: BLE001 -- a tool bug must never take the server down
            log(f"{name} crashed: {type(e).__name__}: {e}")
            return {"content": [{"type": "text", "text": f"{type(e).__name__}: {e}"}], "isError": True}
        res = {"content": [{"type": "text", "text": json.dumps(payload, indent=1, default=repr)}], "isError": is_err}
        if isinstance(payload, dict):
            res["structuredContent"] = payload
        return res

    # ------------------------------------------------------------------ JSON-RPC
    def handle(self, msg):
        if isinstance(msg, list):
            out = [r for r in (self.handle(m) for m in msg) if r is not None]
            return out or None
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            return _err(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")
        mid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
        if "id" not in msg:  # notification: never answered
            if method not in ("notifications/initialized", "notifications/cancelled"):
                log("ignoring notification", method)
            return None
        if method == "initialize":
            want = params.get("protocolVersion")
            return _ok(mid, {"protocolVersion": want if want in PROTOCOLS else PROTOCOLS[0],
                             "capabilities": {"tools": {"listChanged": False}},
                             "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                             "instructions": f"Drives a live Blender session through the blenduh bridge "
                                             f"{BRIDGE_VERSION} on {self.host}:{self.port}. Call blenduh_ping first."})
        if method == "ping":
            return _ok(mid, {})
        if method == "tools/list":
            return _ok(mid, {"tools": TOOLS})
        if method == "tools/call":
            name, args = params.get("name"), params.get("arguments") or {}
            if name not in self.HANDLERS:
                return _err(mid, -32602, f"Unknown tool: {name!r}")
            if not isinstance(args, dict):
                return _err(mid, -32602, "arguments must be an object")
            return _ok(mid, self.call_tool(name, args))
        return _err(mid, -32601, f"Method not found: {method}")


def _ok(mid, result):
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _err(mid, code, message):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def serve(server, stdin=None, stdout=None):
    """Read messages until EOF. Plain lines are JSON; ``Content-Length:`` headers switch framing."""
    stdin, stdout = stdin or sys.stdin.buffer, stdout or sys.stdout.buffer
    while True:
        line = stdin.readline()
        if not line:
            return 0
        framed = line[:15].lower() == b"content-length:"
        if framed:
            length = int(line.split(b":", 1)[1].strip())
            while line.strip():  # skip remaining headers up to the blank line
                line = stdin.readline()
                if not line:
                    return 0
            body = stdin.read(length)
        elif not line.strip():
            continue
        else:
            body = line
        try:
            resp = server.handle(json.loads(body.decode("utf-8")))
        except (ValueError, UnicodeDecodeError) as e:
            resp = _err(None, -32700, f"Parse error: {e}")
        if resp is None:
            continue
        data = json.dumps(resp, separators=(",", ":"), default=repr).encode("utf-8")
        stdout.write(b"Content-Length: %d\r\n\r\n%s" % (len(data), data) if framed else data + b"\n")
        stdout.flush()


def print_config(port, token_set):
    env = {"BLENDUH_BRIDGE_PORT": str(port)}
    if token_set:
        env[TOKEN_ENV] = "<same token as the Blender side>"
    cfg = {"mcpServers": {SERVER_NAME: {"command": sys.executable or "python3",
                                        "args": [os.path.abspath(__file__)], "env": env}}}
    print(json.dumps(cfg, indent=2))
    log(f"Claude Code: claude mcp add {SERVER_NAME} -- {sys.executable or 'python3'} {os.path.abspath(__file__)}")
    log(f"then start Blender with: {launch_hint(port)}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--host", default=DEFAULT_HOST)
    ap.add_argument("--port", type=int, default=int(os.environ.get("BLENDUH_BRIDGE_PORT", DEFAULT_PORT)))
    ap.add_argument("--timeout", type=float, default=600.0, help="seconds to wait for Blender per request")
    ap.add_argument("--print-config", action="store_true", help="print an MCP client config snippet and exit")
    a = ap.parse_args(argv)
    if a.print_config:
        print_config(a.port, bool(os.environ.get(TOKEN_ENV)))
        return 0
    log(f"stdio server ready (bridge {a.host}:{a.port})")
    try:
        return serve(Server(a.host, a.port, timeout=a.timeout))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
