#!/usr/bin/env python3
"""blender_cli.py — stdlib-only driver for headless Blender 5.x + the ``blenduh`` toolkit.

Runs with any plain ``python3`` (no bpy / numpy needed). Blender is found via ``$BLENDER_BIN``,
``/Applications/Blender.app/Contents/MacOS/blender`` or ``blender`` on ``PATH``.

  probe   [--refresh] [--json]               capabilities of this Blender (cached JSON)
  run     script.py [--open in.blend] [--save out.blend] [--verbose] [-- script args...]
  review  scene.blend --out DIR [--clay] [--quality review] [--include-uv] [--include-motion]
  deliver scene.blend --out DIR [--quality final] [--mp4] [--samples N] [--no-save-blend]
  accept  OUT_DIR TOKEN --defects "1. ...; 2. ...; 3. ..."
  audit   scene.blend --out DIR [--quality draft]
  api     [--live]                           one-line-per-verb cheat sheet
  mcp     [--print-config | --serve] [--port N]   opt-in MCP server for a live Blender GUI session

Every Blender call uses ``--background --factory-startup --python-exit-code 3`` with
``tools/`` on ``sys.path``. Startup / render-progress spam is filtered; ``BLENDUH`` verdict
blocks, script prints, warnings and full Python tracebacks always pass through, and the
exact Blender exit code is returned (``deliver`` exits 2 when the verdict is not ok).
"""

from __future__ import annotations

import argparse
import datetime as _dt
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
PKG_DIR = os.path.join(TOOLS_DIR, "blenduh")
MCP_SERVER = os.path.join(TOOLS_DIR, "blenduh_mcp_server.py")
MAC_BLENDER = "/Applications/Blender.app/Contents/MacOS/blender"
PYTHON_EXIT_CODE = 3
EXIT_VERDICT_FAIL = 2

# ---------------------------------------------------------------------------
# Blender discovery & invocation
# ---------------------------------------------------------------------------


def find_blender() -> str:
    """``$BLENDER_BIN`` > macOS app bundle > ``blender`` on PATH; exits 127 if none."""
    env = os.environ.get("BLENDER_BIN")
    if env:
        if os.path.isfile(env) and os.access(env, os.X_OK):
            return env
        sys.exit(f"blender_cli: BLENDER_BIN={env!r} is not an executable file")
    if os.path.isfile(MAC_BLENDER) and os.access(MAC_BLENDER, os.X_OK):
        return MAC_BLENDER
    found = shutil.which("blender")
    if found:
        return found
    print("blender_cli: Blender not found. Set BLENDER_BIN, install Blender.app, or put "
          "`blender` on PATH.", file=sys.stderr)
    sys.exit(127)


# Lines dropped by the output filter (only when no KEEP pattern matches the same line).
_NOISE = [re.compile(p) for p in (
    r"^Blender \d+\.\d+\.\d+ \(hash \w+ built .*\)$",
    r"^Blender quit$",
    r"^Read (prefs|blend):",
    r"^Fra:\d+ ",                                   # Cycles progress (non-log builds)
    r"^\d{2}:\d{2}\.\d{3}\s+render\s+\|",           # 5.x render log ("Saved: ...", "Video append")
    r"^\d{2}:\d{2}\.\d{3}\s+(cycles|gpu|eevee|blend|image)\s+\|",
    r"^Info: Saved (copy )?(as )?\"",
    r"^Saved: '",
    r"^\s*Time: \d+:\d+\.\d+ \(Saving: ",
    r"^(Device|Metal|OIDN) .*(initialized|selected)",
    r"^Color management: ",
    r"^Unable to open a display",
    r"^AL lib: ",
    r"^Warning: Falling back to the standard locale",
)]
_KEEP = re.compile(r"BLENDUH|Traceback|Exception|\b(?:[A-Za-z]*Error|error|ERROR|[Ww]arning|WARNING)s?\b")


def _keep_line(line: str) -> bool:
    """Drop known Blender noise unless the line mentions BLENDUH / an error / a warning."""
    if _KEEP.search(line):
        return True
    return not any(p.match(line) for p in _NOISE)


def run_blender(py_args, blend=None, script_args=(), verbose=False, capture=False):
    """Run Blender headless; stream filtered output (or capture it); return (code, text)."""
    blender = find_blender()
    # Blender ignores PYTHON* env vars, so the prelude puts tools/ on sys.path and makes
    # stdout line-buffered (prints stay in order with tracebacks on the merged pipe).
    path_expr = (f"import sys; p={TOOLS_DIR!r}; "
                 f"sys.path.insert(0, p) if p not in sys.path else None; "
                 f"sys.stdout.reconfigure(line_buffering=True); "
                 f"sys.stderr.reconfigure(line_buffering=True)")
    cmd = [blender, "--background", "--factory-startup"]
    if blend:
        cmd.append(os.path.abspath(blend))
    cmd += ["--python-exit-code", str(PYTHON_EXIT_CODE), "--python-expr", path_expr]
    cmd += list(py_args)
    cmd += ["--", *script_args]
    env = dict(os.environ)
    env["PYTHONPATH"] = TOOLS_DIR + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["BLENDUH_TOOLS"] = TOOLS_DIR
    env.setdefault("PYTHONUNBUFFERED", "1")
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            bufsize=1, env=env, errors="replace")
    kept = []
    try:
        for line in proc.stdout:
            line = line.rstrip("\n")
            if verbose or _keep_line(line):
                if capture:
                    kept.append(line)
                else:
                    print(line, flush=True)
    except KeyboardInterrupt:  # pragma: no cover - interactive only
        proc.kill()
        raise
    code = proc.wait()
    return code, "\n".join(kept)


def _run_inline(source: str, blend=None, payload=None, capture=False, verbose=False):
    """Write ``source`` to a temp script and run it; ``payload`` arrives as JSON in argv."""
    fd, path = tempfile.mkstemp(prefix="blenduh_cli_", suffix=".py")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(source)
    try:
        args = [json.dumps(payload)] if payload is not None else []
        return run_blender(["--python", path], blend=blend, script_args=args,
                           capture=capture, verbose=verbose)
    finally:
        os.unlink(path)


_PAYLOAD = "import json, sys\nARGS = json.loads(sys.argv[sys.argv.index('--') + 1])\n"

# ---------------------------------------------------------------------------
# probe
# ---------------------------------------------------------------------------

_PROBE_SRC = r'''
import json, bpy
out = {"blender_version": list(bpy.app.version), "version_string": bpy.app.version_string}
sc = bpy.context.scene

def try_set(obj, attr, value):
    old = getattr(obj, attr)
    try:
        setattr(obj, attr, value)
        return getattr(obj, attr) == value
    except Exception:
        return False
    finally:
        try:
            setattr(obj, attr, old)
        except Exception:
            pass

out["engines"] = [e for e in ("CYCLES", "BLENDER_EEVEE", "BLENDER_EEVEE_NEXT", "BLENDER_WORKBENCH")
                  if try_set(sc.render, "engine", e)]
cyc = {"backends": [], "devices": [], "gpu_backend": None}
try:  # compute_device_type is a dynamic enum: introspection is empty headless -> try-set
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for backend in ("METAL", "OPTIX", "CUDA", "HIP", "ONEAPI"):
        try:
            prefs.compute_device_type = backend
            if prefs.compute_device_type != backend:
                continue
            prefs.refresh_devices()
        except Exception:
            continue
        devs = [{"name": d.name, "type": d.type} for d in prefs.devices if d.type == backend]
        if devs:
            cyc["backends"].append(backend)
            if cyc["gpu_backend"] is None:
                cyc["gpu_backend"] = backend
                cyc["devices"] = devs
    prefs.compute_device_type = "NONE"
except Exception as e:
    cyc["error"] = f"{type(e).__name__}: {e}"
out["cycles"] = cyc
vs = sc.view_settings
VTS = ("Standard", "Khronos PBR Neutral", "AgX", "AgX Log", "Filmic", "Filmic Log", "False Color",
       "Raw", "Display Native", "ACES 1.3", "ACES 2.0")
out["view_transforms"] = [v for v in VTS if try_set(vs, "view_transform", v)]
LOOKS = ("None", "AgX - Punchy", "AgX - Greyscale", "AgX - Very High Contrast", "AgX - High Contrast",
         "AgX - Medium High Contrast", "AgX - Base Contrast", "AgX - Medium Low Contrast",
         "AgX - Low Contrast", "AgX - Very Low Contrast")
old_vt = vs.view_transform
looks = []
try:
    vs.view_transform = "AgX"
    looks = [l for l in LOOKS if try_set(vs, "look", l)]
except Exception:
    pass
vs.view_transform = old_vt
out["agx_looks"] = looks
eff = {"available": hasattr(sc, "compositor_effects")}
if eff["available"]:
    try:
        e = sc.compositor_effects.new("ProbeFX")
        eff["new_remove"] = True
        sc.compositor_effects.remove(e)
    except Exception as ex:
        eff["new_remove"] = False
        eff["error"] = f"{type(ex).__name__}: {ex}"
out["compositor_effects"] = eff
slot = {"ActionSlot": hasattr(bpy.types, "ActionSlot")}
try:
    act = bpy.data.actions.new("ProbeAction")
    s = act.slots.new(id_type="OBJECT", name="Probe")
    slot["slots_new"] = True
    slot["layers"] = hasattr(act, "layers")
    bpy.data.actions.remove(act)
except Exception as ex:
    slot["slots_new"] = False
    slot["error"] = f"{type(ex).__name__}: {ex}"
out["slotted_actions"] = slot
try:
    import numpy
    out["numpy"] = numpy.__version__
except Exception:
    out["numpy"] = None
import sys
out["python"] = sys.version.split()[0]
print("BLENDUH_PROBE_JSON " + json.dumps(out))
'''


def _cache_path() -> str:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    path = os.path.join(base, "blenduh")
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".write_test")
        with open(probe, "w") as fh:
            fh.write("")
        os.unlink(probe)
    except OSError:
        path = os.path.join(tempfile.gettempdir(), "blenduh")
        os.makedirs(path, exist_ok=True)
    return os.path.join(path, "probe.json")


def cmd_probe(args) -> int:
    cache = _cache_path()
    blender = find_blender()
    data = None
    if not args.refresh and os.path.exists(cache):
        try:
            with open(cache, encoding="utf-8") as fh:
                data = json.load(fh)
            if data.get("blender_bin") != blender or \
                    data.get("blender_mtime") != os.path.getmtime(blender):
                data = None  # a different / updated Blender: re-probe
        except (OSError, ValueError):
            data = None
    cached = data is not None
    if data is None:
        code, text = _run_inline(_PROBE_SRC, capture=True)
        line = next((l for l in text.splitlines() if l.startswith("BLENDUH_PROBE_JSON ")), None)
        if code != 0 or line is None:
            print(text)
            print(f"blender_cli probe: failed (exit {code})", file=sys.stderr)
            return code or 1
        data = json.loads(line.split(" ", 1)[1])
        data["blender_bin"] = blender
        data["blender_mtime"] = os.path.getmtime(blender)
        data["probed_at"] = _dt.datetime.now().isoformat(timespec="seconds")
        tmp = cache + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, cache)
    if args.json:
        print(json.dumps(data, indent=2))
        return 0
    cyc = data.get("cycles", {})
    gpu = cyc.get("gpu_backend") or "CPU only"
    gpus = ", ".join(d["name"] for d in cyc.get("devices", []) if d["type"] != "CPU") or "-"
    eff = data.get("compositor_effects", {})
    slot = data.get("slotted_actions", {})
    print(f"BLENDUH PROBE  Blender {data.get('version_string')}  python {data.get('python')}  "
          f"numpy {data.get('numpy')}  ({'cached' if cached else 'fresh'}: {cache})")
    print(f"  engines          {' '.join(data.get('engines', []))}")
    print(f"  cycles gpu       {gpu}: {gpus}")
    print(f"  view transforms  {' '.join(data.get('view_transforms', []))}")
    print(f"  AgX looks        {len(data.get('agx_looks', []))}: "
          f"{', '.join(l.replace('AgX - ', '') for l in data.get('agx_looks', []))}")
    print(f"  compositor_fx    {'yes' if eff.get('available') and eff.get('new_remove') else 'NO'}")
    print(f"  slotted actions  {'yes' if slot.get('slots_new') else 'NO'}")
    return 0


# ---------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------


def cmd_run(args) -> int:
    script = os.path.abspath(args.script)
    if not os.path.isfile(script):
        print(f"blender_cli run: no such script {args.script!r}", file=sys.stderr)
        return 2
    if args.open and not os.path.isfile(args.open):
        print(f"blender_cli run: no such .blend {args.open!r}", file=sys.stderr)
        return 2
    py = ["--python", script]
    if args.save:
        out = os.path.abspath(args.save)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        # Runs only if the script succeeded (--python-exit-code exits first on an exception).
        py += ["--python-expr",
               f"import bpy; bpy.ops.wm.save_as_mainfile(filepath={out!r}, check_existing=False); "
               f"print('BLENDUH saved ' + {out!r})"]
    code, _ = run_blender(py, blend=args.open, script_args=args.script_args, verbose=args.verbose)
    return code


# ---------------------------------------------------------------------------
# review / deliver / audit
# ---------------------------------------------------------------------------

_REVIEW_SRC = _PAYLOAD + r'''
import blenduh as B
B.review(ARGS["out"], clay=ARGS["clay"], quality=ARGS["quality"],
         include_uv=ARGS["include_uv"], include_motion=ARGS["include_motion"])
'''

_DELIVER_SRC = _PAYLOAD + r'''
import blenduh as B
B.deliver(ARGS["out"], quality=ARGS["quality"], save_blend=ARGS["save_blend"],
          render_mp4=ARGS["mp4"], samples=ARGS.get("samples"))
'''

_AUDIT_SRC = _PAYLOAD + r'''
import json, os, traceback
import bpy
import blenduh as B

out = os.path.abspath(ARGS["out"])
os.makedirs(out, exist_ok=True)
sc = bpy.context.scene
heroes = B.hero_objects()
meshes = [o for o in heroes if o.type == "MESH"]
sections, errors = {}, []

def guarded(name, fn, *a, **k):
    try:
        return fn(*a, **k)
    except Exception as e:
        errors.append({"section": name, "error": f"{type(e).__name__}: {e}",
                       "traceback": traceback.format_exc()})
        return B.make_verdict(warns=[{"code": "AUDIT_ERROR", "object": name,
                                      "message": f"{type(e).__name__}: {e}"[:150]}])

targets = heroes or None
sections["geometry"] = guarded("geometry", B.audit_geometry, targets=targets)
sections["materials"] = guarded("materials", B.audit_materials, targets=targets)
sections["lighting"] = guarded("lighting", B.audit_lighting, scene=sc, subject=targets)
uv_fails, uv_warns, uv_stats = [], [], {}
for o in meshes:
    v = guarded(f"uv:{o.name}", B.analyze_uvs, o)
    uv_fails += [{"object": o.name, **f} for f in v["fails"]]
    uv_warns += [{"object": o.name, **w} for w in v["warns"]]
    uv_stats[o.name] = v.get("stats", {})
sections["uv"] = B.make_verdict(uv_fails, uv_warns, uv_stats)
merged = B.merge_verdicts(sections)
print(f"BLENDUH AUDIT scene={bpy.data.filepath or '<unsaved>'}  heroes={len(heroes)} "
      f"({', '.join(o.name for o in heroes[:6])}{' ...' if len(heroes) > 6 else ''})  "
      f"hero_collection={'HERO' in bpy.data.collections}")
for name, v in sections.items():
    print(f"  {name:<10} {len(v['fails'])} FAIL  {len(v['warns'])} WARN")
report = guarded("review", B.review, out, targets=targets, quality=ARGS["quality"],
                 include_uv=True, include_motion=False)
audit = {"kind": "audit", "scene": bpy.data.filepath, "heroes": [o.name for o in heroes],
         "has_hero_collection": "HERO" in bpy.data.collections,
         "verdict": merged, "ok": merged["ok"], "errors": errors,
         "review_sheet": report.get("sheet_path") if isinstance(report, dict) else None}

def _plain(v):
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    try:
        return float(v)
    except Exception:
        return str(v)

with open(os.path.join(out, "audit.json"), "w") as fh:
    json.dump(_plain(audit), fh, indent=2)
print(f"BLENDUH AUDIT report: {os.path.join(out, 'audit.json')}  errors={len(errors)}")
for e in errors:
    print(f"  AUDIT_ERROR {e['section']}: {e['error']}")
'''


def _check_blend(path) -> bool:
    if not os.path.isfile(path):
        print(f"blender_cli: no such .blend {path!r}", file=sys.stderr)
        return False
    return True


def cmd_review(args) -> int:
    if not _check_blend(args.blend):
        return 2
    payload = {"out": os.path.abspath(args.out), "clay": args.clay, "quality": args.quality,
               "include_uv": args.include_uv, "include_motion": args.include_motion}
    code, _ = _run_inline(_REVIEW_SRC, blend=args.blend, payload=payload, verbose=args.verbose)
    return code


def cmd_deliver(args) -> int:
    if not _check_blend(args.blend):
        return 2
    out = os.path.abspath(args.out)
    report_path = os.path.join(out, "deliver_report.json")
    if os.path.exists(report_path):
        os.unlink(report_path)  # never read a stale verdict
    payload = {"out": out, "quality": args.quality, "mp4": args.mp4,
               "save_blend": not args.no_save_blend, "samples": args.samples}
    code, _ = _run_inline(_DELIVER_SRC, blend=args.blend, payload=payload, verbose=args.verbose)
    if code != 0:
        return code
    try:
        with open(report_path, encoding="utf-8") as fh:
            ok = bool(json.load(fh).get("ok"))
    except (OSError, ValueError) as e:
        print(f"blender_cli deliver: cannot read {report_path}: {e}", file=sys.stderr)
        return 1
    if not ok:
        print(f"blender_cli deliver: verdict NOT ok -> exit {EXIT_VERDICT_FAIL}", file=sys.stderr)
        return EXIT_VERDICT_FAIL
    return 0


def cmd_audit(args) -> int:
    if not _check_blend(args.blend):
        return 2
    payload = {"out": os.path.abspath(args.out), "quality": args.quality}
    code, _ = _run_inline(_AUDIT_SRC, blend=args.blend, payload=payload, verbose=args.verbose)
    return code


# ---------------------------------------------------------------------------
# accept (pure Python: no Blender)
# ---------------------------------------------------------------------------

_NUMBERING = re.compile(r"^\s*(?:\d+\s*[.):-]|[-*•])\s*")


def parse_defects(values) -> list[str]:
    """Split ``--defects`` values on ';' / newlines, strip numbering, drop empties."""
    out = []
    for value in values or ():
        for part in re.split(r"[;\n]", value):
            text = _NUMBERING.sub("", part).strip()
            if text:
                out.append(text)
    return out


def _is_real_defect(text: str) -> bool:
    """A defect must say something: >= 2 words with letters (rejects '...', 'x', 'TODO')."""
    words = re.findall(r"[A-Za-z]{2,}", text)
    return len(words) >= 2 and text.strip(". ").lower() not in {"todo", "tbd", "none", "n/a"}


def cmd_accept(args) -> int:
    out_dir = os.path.abspath(args.out_dir)
    path = os.path.join(out_dir, "report.json")
    try:
        with open(path, encoding="utf-8") as fh:
            report = json.load(fh)
    except FileNotFoundError:
        print(f"blender_cli accept: no report.json in {out_dir} (run review first)", file=sys.stderr)
        return 2
    except ValueError as e:
        print(f"blender_cli accept: corrupt {path}: {e}", file=sys.stderr)
        return 2
    expected = str(report.get("token", "")).strip().upper()
    if not expected or len(expected) != 3:
        print(f"blender_cli accept: {path} carries no view token", file=sys.stderr)
        return 2
    if args.token.strip().upper() != expected:
        sheet = report.get("sheet_path") or os.path.join(out_dir, "sheet.png")
        print(f"blender_cli accept: TOKEN MISMATCH. Open {sheet}, read the 3-char token burned "
              f"into the corner, and retry.", file=sys.stderr)
        return 1
    defects = parse_defects(args.defects)
    weak = [d for d in defects if not _is_real_defect(d)]
    if len(defects) < 3 or weak:
        print(f"blender_cli accept: need >= 3 concrete observed defects separated by ';' or "
              f"newlines (got {len(defects)}{', placeholder: ' + repr(weak[0]) if weak else ''}).",
              file=sys.stderr)
        return 2
    report["accepted"] = True
    report["defects"] = defects
    report["accepted_at"] = _dt.datetime.now().isoformat(timespec="seconds")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    os.replace(tmp, path)
    print(f"BLENDUH ACCEPT {out_dir}   token OK   {len(defects)} defects recorded -> {path}")
    for i, d in enumerate(defects, 1):
        print(f"  {i}. {d}")
    return 0


# ---------------------------------------------------------------------------
# api
# ---------------------------------------------------------------------------


def _load_api_module():
    spec = importlib.util.spec_from_file_location("_blenduh_api_sheet", os.path.join(PKG_DIR, "_api.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def cmd_api(args) -> int:
    if args.live:
        code, _ = run_blender(["--python-expr", "import blenduh; print(blenduh.api_sheet())"])
        return code
    print(_load_api_module().api_sheet())
    return 0


def cmd_mcp(args) -> int:
    """Opt-in front end for ``blenduh_mcp_server.py``; headless commands never touch it."""
    extra = ["--port", str(args.port)] if args.port is not None else []
    extra += ["--host", args.host] if args.host else []
    if args.serve:  # replace this process: stdin / stdout become the MCP stdio transport
        sys.stdout.flush()
        os.execv(sys.executable, [sys.executable, MCP_SERVER, *extra])
    return subprocess.run([sys.executable, MCP_SERVER, "--print-config", *extra]).returncode


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def _positive_int(text: str) -> int:
    try:
        n = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected an integer, got {text!r}") from None
    if n < 1:
        raise argparse.ArgumentTypeError(f"must be >= 1, got {n}")
    return n


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="blender_cli.py", description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("probe", help="probe engines / GPU / AgX / compositor / slotted actions")
    s.add_argument("--refresh", action="store_true", help="ignore the cache and re-probe")
    s.add_argument("--json", action="store_true", help="print the full JSON")
    s.set_defaults(fn=cmd_probe)

    s = sub.add_parser("run", help="run a script headless (exit code passed through)")
    s.add_argument("script")
    s.add_argument("--open", metavar="IN_BLEND")
    s.add_argument("--save", metavar="OUT_BLEND")
    s.add_argument("--verbose", action="store_true", help="do not filter Blender output")
    s.set_defaults(fn=cmd_run, script_args=[])

    s = sub.add_parser("review", help="4-panel review sheet + verdict for a .blend")
    s.add_argument("blend")
    s.add_argument("--out", required=True)
    s.add_argument("--clay", action="store_true")
    s.add_argument("--quality", default="review", choices=("draft", "review", "final"))
    s.add_argument("--include-uv", action="store_true")
    s.add_argument("--include-motion", action="store_true")
    s.add_argument("--verbose", action="store_true")
    s.set_defaults(fn=cmd_review)

    s = sub.add_parser("deliver", help="final render + audits (exit 2 if verdict not ok)")
    s.add_argument("blend")
    s.add_argument("--out", required=True)
    s.add_argument("--quality", default="final", choices=("draft", "review", "final"))
    s.add_argument("--mp4", action="store_true")
    s.add_argument("--samples", type=_positive_int, default=None, metavar="N",
                   help="override the tier's Cycles samples for final.png and the MP4")
    s.add_argument("--no-save-blend", action="store_true")
    s.add_argument("--verbose", action="store_true")
    s.set_defaults(fn=cmd_deliver)

    s = sub.add_parser("accept", help="confirm the sheet token and record >= 3 defects")
    s.add_argument("out_dir")
    s.add_argument("token")
    s.add_argument("--defects", action="append", required=True,
                   help='"1. ...; 2. ...; 3. ..." (repeatable; ; or newline separated)')
    s.set_defaults(fn=cmd_accept)

    s = sub.add_parser("audit", help="geometry/material/lighting/UV audit + sheet of any .blend")
    s.add_argument("blend")
    s.add_argument("--out", required=True)
    s.add_argument("--quality", default="draft", choices=("draft", "review", "final"))
    s.add_argument("--verbose", action="store_true")
    s.set_defaults(fn=cmd_audit)

    s = sub.add_parser("api", help="print the one-line-per-verb blenduh cheat sheet")
    s.add_argument("--live", action="store_true", help="import blenduh inside Blender instead of parsing source")
    s.set_defaults(fn=cmd_api)

    s = sub.add_parser("mcp", help="opt-in MCP server for a live Blender session (config or stdio serve)")
    mode = s.add_mutually_exclusive_group()
    mode.add_argument("--print-config", action="store_true",
                      help="print the MCP client JSON + Blender launch one-liner (default)")
    mode.add_argument("--serve", action="store_true", help="exec the stdio MCP server in this process")
    s.add_argument("--port", type=_positive_int, default=None, help="bridge port (default $BLENDUH_BRIDGE_PORT or 9876)")
    s.add_argument("--host", default=None, help="bridge host (default 127.0.0.1)")
    s.set_defaults(fn=cmd_mcp)
    return p


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    extra = []
    if "--" in argv:  # everything after the first "--" goes to the script untouched
        i = argv.index("--")
        argv, extra = argv[:i], argv[i + 1:]
    args = build_parser().parse_args(argv)
    if extra:
        if args.cmd != "run":
            build_parser().error("'-- args' are only accepted by `run`")
        args.script_args = extra
    return int(args.fn(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
