#!/usr/bin/env python3
"""Claude Code Stop hook: do not end the turn on a blenduh review nobody looked at.

Finds the newest ``report.json`` written by ``B.review()`` under the working directory
(modified within the last 60 minutes). If its ``verdict.ok`` is false or ``accepted`` is
false, prints ``{"decision": "block", "reason": ...}`` so Claude keeps working: view the
sheet, fix the top FAIL, run ``blender_cli.py accept``.

Exits 0 silently in every other case: no report, stale report, someone else's
``report.json``, corrupt JSON, or any internal error (a hook must never break a session).
The same unchanged report blocks at most ``MAX_BLOCKS`` times, so the turn can always end.
Pure stdlib. The view token is never printed: it has to be read off the image.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import time

MAX_AGE_S = 60 * 60
MAX_DEPTH = 6          # directories below cwd that are searched
MAX_DIRS = 5000        # hard cap so a huge tree cannot stall the hook
MAX_BLOCKS = 3
SKIP_DIRS = {"node_modules", "__pycache__", "venv", "site-packages", "dist", "build"}


def recent_reports(root: str, now: float) -> list[tuple[float, str]]:
    """``(mtime, path)`` of every fresh ``report.json`` under ``root``, newest first."""
    found, seen = [], 0
    base_depth = root.rstrip(os.sep).count(os.sep)
    for dirpath, dirnames, filenames in os.walk(root):
        seen += 1
        depth = dirpath.count(os.sep) - base_depth
        dirnames[:] = [] if depth >= MAX_DEPTH or seen >= MAX_DIRS else [
            d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS]
        if "report.json" in filenames:
            path = os.path.join(dirpath, "report.json")
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                continue
            if 0 <= now - mtime <= MAX_AGE_S:
                found.append((mtime, path))
    return sorted(found, reverse=True)


def load_blenduh_report(path: str):
    """The parsed report if ``path`` is a blenduh review report, else ``None``."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("verdict"), dict):
        return None
    if "token" not in data or "accepted" not in data:
        return None
    return data


def may_block(path: str, mtime: float, stop_hook_active: bool) -> bool:
    """Count blocks per unchanged report; allow the stop after ``MAX_BLOCKS`` of them."""
    key = hashlib.sha1(path.encode("utf-8")).hexdigest()[:16]
    state_path = os.path.join(tempfile.gettempdir(), f"blenduh_stop_hook_{key}.json")
    try:
        with open(state_path, encoding="utf-8") as fh:
            state = json.load(fh)
    except (OSError, ValueError):
        state = {}
    blocks = int(state.get("blocks", 0)) if state.get("mtime") == mtime else 0
    if blocks >= MAX_BLOCKS:
        return False
    try:
        with open(state_path, "w", encoding="utf-8") as fh:
            json.dump({"mtime": mtime, "blocks": blocks + 1}, fh)
    except OSError:
        return not stop_hook_active  # no state: fall back to blocking once per stop
    return True


def cli_path() -> str:
    root = os.environ.get("CLAUDE_PLUGIN_ROOT") or os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    cli = os.path.join(root, "skills", "blender-production", "tools", "blender_cli.py")
    return cli if os.path.isfile(cli) else "blender_cli.py"


def build_reason(report: dict, report_path: str, cwd: str) -> str:
    def rel(p: str) -> str:
        try:
            r = os.path.relpath(p, cwd)
        except ValueError:
            return p
        return p if r == "." or r.startswith("..") else r

    out_dir = os.path.dirname(report_path)
    sheet = report.get("sheet_path") or os.path.join(out_dir, "sheet.png")
    fails = [f for f in report["verdict"].get("fails", []) if isinstance(f, dict)]
    ok = bool(report["verdict"].get("ok", not fails))
    accepted = bool(report.get("accepted"))
    state = (f"{len(fails)} FAIL" if not ok else "0 FAIL") + (
        ", accepted" if accepted else ", NOT ACCEPTED")
    lines = [f"BLENDUH: the newest review is not finished: {rel(out_dir)} ({state})."]
    if not ok:
        top = "; ".join(f"{f.get('code', '?')} {f.get('object', '')}".strip() for f in fails[:3])
        more = f" (+{len(fails) - 3} more)" if len(fails) > 3 else ""
        lines.append(f"Fix the top FAIL and re-run the review: {top}{more}.")
    if not accepted or not ok:
        lines.append(f"Open {rel(str(sheet))} and look at it; read the 3-char token burned "
                     f"into its corner, then run:")
        lines.append(f'  python3 {cli_path()} accept {rel(out_dir)} <TOKEN> '
                     f'--defects "1. ...; 2. ...; 3. ..."')
        lines.append("List three defects you can actually see, then fix the worst one.")
    return "\n".join(lines)


def main() -> int:
    raw = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
    try:
        event = json.loads(raw) if raw.strip() else {}
    except ValueError:
        event = {}
    if not isinstance(event, dict):
        event = {}
    cwd = event.get("cwd") or os.getcwd()
    if not os.path.isdir(cwd):
        return 0
    cwd = os.path.abspath(cwd)
    for mtime, path in recent_reports(cwd, time.time()):
        report = load_blenduh_report(path)
        if report is None:
            continue  # not ours: try the next newest
        verdict_ok = bool(report["verdict"].get("ok", not report["verdict"].get("fails")))
        if verdict_ok and report.get("accepted") is True:
            return 0  # newest blenduh review is clean and was looked at
        if may_block(path, mtime, bool(event.get("stop_hook_active"))):
            print(json.dumps({"decision": "block", "reason": build_reason(report, path, cwd)}))
        return 0
    return 0  # no blenduh session here


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # never break the session because of the reminder
        sys.exit(0)
