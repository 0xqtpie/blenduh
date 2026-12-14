"""evals/compare_sheet.py -- side-by-side comparison PNGs for the A/B evals (stdlib + numpy).

Runs with plain ``python3`` (or inside Blender). Never imports blenduh.

  python3 evals/compare_sheet.py --challenge c1_pocket_synth \
      --arm baseline=runs/c1/A/r1 --arm with_skill=runs/c1/B/r1 --out runs/c1/compare [--seed 7]

An arm is ``NAME=PATH``; PATH is a run directory (``final.png`` plus, when every arm has them,
the harness artefacts ``eval_uv_swap.png`` (c2) / ``eval_filmstrip.png`` (c4, c10: the 8-frame motion
strip written by ``metrics.py``) as extra rows) or a single PNG. Works unchanged for c1-c10.
Known names get the protocol labels: ``baseline`` -> BASELINE (NO SKILL), ``with_skill`` ->
WITH BLENDUH SKILL, ``baseline_generic`` -> BASELINE + GENERIC LOOP.

Writes into ``--out``:
* ``compare_<challenge>.png``         labelled sheet, every arm side by side (for humans, after judging);
* ``blind_<challenge>_<token>.png``   for every pair of arms, two anonymised LEFT/RIGHT images
                                      (random sides, then the same pair swapped), named by random token;
* ``.blind_key_<challenge>.json``     hidden key: token file -> which arm is LEFT / RIGHT.
The key is never printed; show judges only the ``blind_*.png`` files and the prompt.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import itertools
import json
import os
import random
import secrets
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import imgio  # noqa: E402

LABELS = {"baseline": "BASELINE (NO SKILL)", "with_skill": "WITH BLENDUH SKILL",
          "baseline_generic": "BASELINE + GENERIC LOOP"}
ROWS = ("final.png", "eval_uv_swap.png", "eval_filmstrip.png")
BG = (0.07, 0.07, 0.08)
INK = (0.92, 0.92, 0.92)


def parse_arm(text: str):
    if "=" not in text:
        raise SystemExit(f"--arm expects NAME=PATH, got {text!r}")
    name, path = text.split("=", 1)
    return name.strip(), os.path.abspath(os.path.expanduser(path.strip()))


def arm_rows(path: str) -> dict:
    if os.path.isfile(path):
        return {"final.png": path}
    return {r: os.path.join(path, r) for r in ROWS if os.path.isfile(os.path.join(path, r))}


_PANELS: dict = {}


def load_panel(path: str | None, w: int, h: int, missing: str = "MISSING") -> np.ndarray:
    if (path, w, h) in _PANELS:
        return _PANELS[(path, w, h)]
    _PANELS[(path, w, h)] = _load_panel(path, w, h, missing)
    return _PANELS[(path, w, h)]


def _load_panel(path: str | None, w: int, h: int, missing: str = "MISSING") -> np.ndarray:
    if path and os.path.isfile(path):
        try:
            return imgio.resize_area(imgio.read_png(path)[..., :3], w, h)
        except Exception as e:  # noqa: BLE001 - a broken image is shown, not fatal
            missing = f"UNREADABLE {type(e).__name__}"
    panel = np.full((h, w, 3), 0.18, np.float32)
    s = max(2, h // 60)
    imgio.draw_text(panel, missing, (w - imgio.text_width(missing, s)) // 2, h // 2 - 4 * s, s, (0.9, 0.3, 0.3))
    return panel


def row_height(paths: list, width: int) -> int:
    ratios = []
    for p in paths:
        if p and os.path.isfile(p):
            try:
                w, h = imgio.png_size(p)
                ratios.append(h / w)
            except ValueError:
                pass
    return int(round(width * (max(ratios) if ratios else 9 / 16)))


def build_sheet(title: str, columns: list, rows: list, width: int) -> np.ndarray:
    """columns: [(label, {row_name: path})]; one panel per (row, column)."""
    gap, s_title, s_lab = 12, 3, 3
    head = 7 * s_title + 2 * gap
    lab_h = 7 * s_lab + gap
    blocks = []
    for r in rows:
        h = row_height([c[1].get(r) for c in columns], width)
        panels = [load_panel(c[1].get(r), width, h) for c in columns]
        line = np.full((h, len(columns) * (width + gap) + gap, 3), BG, np.float32)
        for i, p in enumerate(panels):
            line[:, gap + i * (width + gap): gap + i * (width + gap) + width] = p
        blocks.append(line)
    W = len(columns) * (width + gap) + gap
    labels = np.full((lab_h, W, 3), BG, np.float32)
    for i, (lab, _) in enumerate(columns):
        x = gap + i * (width + gap) + (width - imgio.text_width(lab, s_lab)) // 2
        imgio.draw_text(labels, lab, x, gap // 2, s_lab, INK)
    top = np.full((head, W, 3), BG, np.float32)
    imgio.draw_text(top, title, gap, gap, s_title, (1.0, 0.8, 0.3))
    parts = [top, labels]
    for b in blocks:
        parts += [b, np.full((gap, W, 3), BG, np.float32)]
    return np.vstack(parts)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Side-by-side and blind comparison sheets for the blenduh evals.")
    ap.add_argument("--challenge", required=True)
    ap.add_argument("--arm", action="append", required=True, help="NAME=RUN_DIR_OR_PNG (repeat, >= 2)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--panel-width", type=int, default=960)
    ap.add_argument("--seed", type=int, default=None, help="reproducible side order (default: OS randomness)")
    args = ap.parse_args(argv)
    arms = [parse_arm(a) for a in args.arm]
    if len(arms) < 2 or len({n for n, _ in arms}) != len(arms):
        raise SystemExit("need >= 2 arms with distinct names")
    os.makedirs(args.out, exist_ok=True)
    rng = random.Random(args.seed) if args.seed is not None else random.SystemRandom()
    rows_by_arm = {n: arm_rows(p) for n, p in arms}
    shared = [r for r in ROWS if r == "final.png" or all(r in rows_by_arm[n] for n, _ in arms)]
    cid = args.challenge
    tag = cid.upper().replace("_", " ")

    labelled = build_sheet(tag, [(LABELS.get(n, n.upper()), rows_by_arm[n]) for n, _ in arms], shared, args.panel_width)
    sheet_path = imgio.write_png(os.path.join(args.out, f"compare_{cid}.png"), labelled)

    key_path = os.path.join(args.out, f".blind_key_{cid}.json")
    key = {"challenge": cid, "pairs": []}
    if os.path.isfile(key_path):
        with open(key_path) as fh:
            key = json.load(fh)
    blind_files = []
    for (a, pa), (b, pb) in itertools.combinations(arms, 2):
        first = [(a, pa), (b, pb)]
        rng.shuffle(first)
        for order in (first, first[::-1]):
            token = secrets.token_hex(4) if args.seed is None else "%08x" % rng.getrandbits(32)
            fname = f"blind_{cid}_{token}.png"
            img = build_sheet(f"{tag}   PAIR {token}", [("LEFT", rows_by_arm[order[0][0]]),
                                                         ("RIGHT", rows_by_arm[order[1][0]])], shared, args.panel_width)
            imgio.write_png(os.path.join(args.out, fname), img)
            blind_files.append(fname)
            key["pairs"].append({"file": fname, "LEFT": order[0][0], "RIGHT": order[1][0],
                                 "left_path": order[0][1], "right_path": order[1][1],
                                 "rows": shared, "created": _dt.datetime.now().isoformat(timespec="seconds")})
    with open(key_path, "w") as fh:
        json.dump(key, fh, indent=2)
    print(f"labelled sheet : {sheet_path}")
    print(f"blind images   : {len(blind_files)} in {os.path.abspath(args.out)} (sides hidden; key in {os.path.basename(key_path)})")
    for f in blind_files:
        print("  ", f)
    return 0


if __name__ == "__main__":
    sys.exit(main())
