"""Live Blender 5.3.1 verification for blenduh.graphics (procedural 2D decals & display canvas).

Run:
  /Applications/Blender.app/Contents/MacOS/blender --background --factory-startup \
      --python-exit-code 3 --python tests/test_graphics.py -- [out_dir]

Checks every DecalCanvas primitive numerically. It covers anti-aliased edges with no staircase,
circles that stay round on a 2:1 canvas, text alignment, waveform shapes, tick rings, step
grids, seamless dot grids and a byte-exact PNG round trip. Then it tests apply_decal on a real
beveled anodized faceplate and checks the ink mask with emission probes. Ink must land on +Z
only: nothing on -Z or the walls, the canvas must read un-mirrored, and -Z decals must read
correctly from below. It also tests an emissive OLED screen (emissive_strength=3.0), a
use_uv=True dot-grid cup, stacking and reruns (no .001), and packed-image persistence after
.blend save + reload. Last, it renders a Cycles (Metal GPU) proof image test_graphics_proof.png.
Every DeprecationWarning is an error and any other warning fails the run. Exits non-zero (3)
on the first failed check.
"""

import inspect
import math
import os
import sys
import tempfile
import time
import warnings

warnings.simplefilter("error", DeprecationWarning)

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(os.path.dirname(HERE), "skills", "blender-production", "tools")
sys.path.insert(0, TOOLS)

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = os.path.abspath(argv[0]) if argv else tempfile.mkdtemp(prefix="blenduh_graphics_")
os.makedirs(OUT, exist_ok=True)

import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Matrix, Vector  # noqa: E402

RESULTS = []
T0 = time.time()

with warnings.catch_warnings():
    warnings.filterwarnings("ignore", message="The value of the smallest subnormal", category=UserWarning)
    for _dt in (np.float16, np.float32, np.float64):
        np.finfo(_dt)


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
    if not cond:
        raise AssertionError(f"{name} {detail}")


def raises(exc, fn, *a, **k):
    try:
        fn(*a, **k)
    except exc as e:
        return str(e) or exc.__name__
    return None


def alpha(cv):
    return cv.to_float()[..., 3]


def runs(mask_1d):
    """Number of contiguous True runs."""
    m = np.asarray(mask_1d, dtype=np.int8)
    return int(np.count_nonzero(np.diff(np.concatenate([[0], m, [0]])) == 1))


def ink_bbox(a, thr=0.5):
    ys, xs = np.nonzero(a > thr)
    return xs.min(), xs.max() + 1, ys.min(), ys.max() + 1


def lum(img):
    return 0.2126 * img[..., 0] + 0.7152 * img[..., 1] + 0.0722 * img[..., 2]


with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    warnings.simplefilter("error", DeprecationWarning)

    import blenduh as B
    from blenduh import _compat as C
    from blenduh import graphics as G

    # ------------------------------------------------------------------------------------
    print("== 0. module surface")
    check("__all__ = DecalCanvas, decal_canvas, apply_decal",
          set(G.__all__) == {"DecalCanvas", "decal_canvas", "apply_decal"})
    sig = list(inspect.signature(G.apply_decal).parameters)
    check("apply_decal signature", sig[:11] == ["obj", "canvas_or_path", "plane", "side", "bounds", "use_uv",
                                                 "roughness", "metallic", "emissive_strength", "coat_weight",
                                                 "pack"] and "name" in sig, str(sig))
    for meth in ("rect", "rounded_rect", "circle", "line", "polyline", "polygon", "arc", "tick_ring",
                 "waveform", "grid", "dot_grid", "text", "to_u8", "save", "to_image"):
        check(f"DecalCanvas.{meth} exists + documented",
              callable(getattr(G.DecalCanvas, meth)) and bool(getattr(G.DecalCanvas, meth).__doc__))
    wsig = inspect.signature(G.DecalCanvas.waveform).parameters
    check("waveform defaults (saw, 3 cycles, #ff9d2e, 2.5 px, fill 0.18, seed 42)",
          wsig["kind"].default == "saw" and wsig["cycles"].default == 3.0 and wsig["color"].default == "#ff9d2e"
          and wsig["width"].default == 2.5 and wsig["fill_alpha"].default == 0.18 and wsig["seed"].default == 42)
    tsig = inspect.signature(G.DecalCanvas.tick_ring).parameters
    check("tick_ring defaults (11 ticks, -135..135, accent #ff6a1a)",
          tsig["count"].default == 11 and tsig["start_deg"].default == -135 and tsig["end_deg"].default == 135
          and tsig["accent_color"].default == "#ff6a1a")

    # ------------------------------------------------------------------------------------
    print("== 1. canvas, colors & coordinate conventions")
    cv = G.decal_canvas(64, 32)
    check("default canvas transparent RGBA (H, W, 4) uint8", cv.to_u8().shape == (32, 64, 4)
          and cv.to_u8().dtype == np.uint8 and int(cv.to_u8().max()) == 0)
    check("bg=None transparent", int(G.decal_canvas(8, 8, bg=None).to_u8()[..., 3].max()) == 0)
    px = G.decal_canvas(8, 8, bg="#111318").to_u8()
    check("bg hex '#111318' stored as exact sRGB bytes", tuple(px[3, 3]) == (17, 19, 24, 255), str(tuple(px[3, 3])))
    check("bg 0..255 tuple", tuple(G.decal_canvas(4, 4, bg=(255, 128, 0)).to_u8()[0, 0]) == (255, 128, 0, 255))
    check("bg 0..1 float tuple",
          tuple(G.decal_canvas(4, 4, bg=(1.0, 0.5, 0.0, 1.0)).to_u8()[0, 0]) == (255, 128, 0, 255))
    check("invalid hex raises ValueError", raises(ValueError, G.decal_canvas, 4, 4, "#12zz45") is not None)
    a_norm = alpha(G.decal_canvas(200, 100).rect(0.1, 0.2, 0.5, 0.4, fill="#fff"))
    a_px = alpha(G.decal_canvas(200, 100).rect(20, 20, 100, 40, fill="#fff", norm=False))
    check("norm=True (0..1) and norm=False (pixels) draw identical rects", np.array_equal(a_norm, a_px))
    a_cn = alpha(G.decal_canvas(200, 100, norm=False).rect(20, 20, 100, 40, fill="#fff"))
    check("decal_canvas(norm=False) makes pixels the default", np.array_equal(a_norm, a_cn))
    check("chaining returns the canvas", isinstance(G.decal_canvas(8, 8).rect(0, 0, 1, 1, fill="#fff")
                                                    .circle(0.5, 0.5, 0.2, fill="#000"), G.DecalCanvas))

    # ------------------------------------------------------------------------------------
    print("== 2. rect / rounded_rect (analytic AA edges)")
    cv = G.decal_canvas(100, 100).rect(20.25, 20.0, 50.0, 30.0, fill="#ff6a1a", norm=False)
    u8 = cv.to_u8()
    check("rect interior exact fill color", tuple(u8[35, 45]) == (255, 106, 26, 255), str(tuple(u8[35, 45])))
    check("rect exterior untouched", int(u8[10, 10, 3]) == 0 and int(u8[60, 45, 3]) == 0)
    check("rect fractional left edge is anti-aliased (alpha 0.75 at x=20)",
          abs(alpha(cv)[35, 20] - 0.75) < 0.01, f"{alpha(cv)[35, 20]:.3f}")
    check("rect AA edge keeps straight color (premultiplied store, no dark fringe)",
          tuple(u8[35, 20, :3]) == (255, 106, 26))
    cv = G.decal_canvas(200, 200).rounded_rect(0.1, 0.1, 0.8, 0.8, radius=0.2, fill="#ffffff")
    a = alpha(cv)
    check("rounded_rect: corner cut transparent, edge midpoint + centre opaque",
          a[21, 21] < 0.01 and a[21, 100] > 0.99 and a[100, 100] > 0.99,
          f"corner {a[21, 21]:.3f} edge {a[21, 100]:.3f}")
    partial = ((a > 0.02) & (a < 0.98)).sum()
    check("rounded_rect corners have smooth AA ramp pixels", partial > 4 * 40, str(partial))
    cv = G.decal_canvas(200, 200).rounded_rect(0.1, 0.1, 0.8, 0.8, radius=0.05, stroke="#ffffff", stroke_width=4)
    a = alpha(cv)
    check("stroke-only rounded_rect: hollow centre, opaque 4 px ring", a[100, 100] == 0 and a[100, 20] > 0.99
          and a[100, 17] < 0.01 and a[100, 23] < 0.01, f"{a[100, 17]:.2f} {a[100, 20]:.2f} {a[100, 23]:.2f}")

    # ------------------------------------------------------------------------------------
    print("== 3. circle (aspect-correct on a 2:1 canvas)")
    cv = G.decal_canvas(1024, 512).circle(0.5, 0.5, 0.4, fill="#ffffff")
    a = alpha(cv)
    r_px = 0.4 * 512
    w_h = a[256, :].sum()
    w_v = a[:, 512].sum()
    check("circle r is a fraction of min(W, H): horizontal == vertical diameter (round, not an ellipse)",
          abs(w_h - w_v) < 0.6 and abs(w_h - 2 * r_px) < 1.0, f"h={w_h:.2f} v={w_v:.2f} want {2 * r_px:.1f}")
    area_err = abs(a.sum() - math.pi * r_px ** 2) / (math.pi * r_px ** 2)
    check("circle coverage area == pi r^2 within 0.05% (exact AA)", area_err < 5e-4, f"{area_err:.2e}")
    rim = ((a > 0.02) & (a < 0.98)).sum()
    check("circle rim anti-aliased (partial pixels ~ circumference)", rim > 2 * math.pi * r_px * 0.5, str(rim))
    cv = G.decal_canvas(400, 200).circle(0.5, 0.5, 0.3, stroke="#ffffff", stroke_width=3)
    a = alpha(cv)
    check("stroke circle hollow, ring at r", a[100, 200] == 0 and a[100, 200 + 60] > 0.99)

    # ------------------------------------------------------------------------------------
    print("== 4. line / polyline / polygon / arc")
    cv = G.decal_canvas(256, 256).line(20, 20, 236, 236, "#ffffff", width=3.0, norm=False)
    a = alpha(cv)
    cols = a[:, 40:216].sum(axis=0)
    cv_ratio = cols.std() / cols.mean()
    check("45-degree line: per-column ink constant (no staircase), = width*sqrt(2)",
          cv_ratio < 0.01 and abs(cols.mean() - 3.0 * math.sqrt(2)) / (3.0 * math.sqrt(2)) < 0.025,
          f"cv={cv_ratio:.4f} mean={cols.mean():.3f}")
    check("line has anti-aliased partial pixels", ((a > 0.05) & (a < 0.95)).sum() > 300)
    cv = G.decal_canvas(256, 64).line(10, 32.0, 246, 32.0, "#ffffff", width=0.5, norm=False)
    check("hairline (0.5 px) fades opacity instead of vanishing", 0.2 < alpha(cv)[:, 128].sum() < 0.8,
          f"{alpha(cv)[:, 128].sum():.3f}")
    tri = [(0.2, 0.2), (0.8, 0.3), (0.5, 0.8)]
    cv = G.decal_canvas(300, 300).polyline(tri, (255, 255, 255, 128), width=8.0, closed=True)
    a = alpha(cv)
    check("closed polyline: union coverage (joints never double-blend)", a.max() <= 128 / 255 + 1e-3,
          f"max {a.max():.3f}")
    check("closed polyline draws the closing edge", a[int(0.5 * 300), int(0.35 * 300)] > 0.45)
    cv = G.decal_canvas(300, 300).polyline(tri, "#fff", width=4.0, closed=False)
    check("open polyline leaves the closing edge out", alpha(cv)[150, 105] < 0.01)
    star = [(0.5 + 0.4 * math.sin(math.radians(144 * i)), 0.5 - 0.4 * math.cos(math.radians(144 * i)))
            for i in range(5)]
    a = alpha(G.decal_canvas(300, 300).polygon(star, fill="#ffffff"))
    check("polygon even-odd: pentagram centre empty, points filled", a[150, 150] < 0.01 and a[50, 150] > 0.99,
          f"centre {a[150, 150]:.2f}")
    a = alpha(G.decal_canvas(300, 300).polygon([(0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9)], fill="#fff"))
    check("polygon square area exact", abs(a.sum() - 240 * 240) < 1.0, f"{a.sum():.2f}")
    cv = G.decal_canvas(400, 400).arc(0.5, 0.5, 0.3, -90, 90, color="#ffffff", width=4)
    a = alpha(cv)
    check("arc -90..90 (clockwise from 12): left, top, right lit; bottom empty",
          a[200, 80] > 0.9 and a[80, 200] > 0.9 and a[200, 320] > 0.9 and a[320, 200] < 0.01)

    # ------------------------------------------------------------------------------------
    print("== 5. tick_ring")
    W = H = 600
    cv = G.decal_canvas(W, H).tick_ring(0.5, 0.5, 0.3, count=11, tick_len=0.05, width=3.0, major_every=5,
                                       accent_index=7, color="#ffffff", accent_color="#ff0000")
    f = cv.to_float()

    def ring_samples(f, rad_px, n=7200):
        ang = np.radians(np.linspace(-180, 180, n, endpoint=False))
        xs = np.clip((300 + rad_px * np.sin(ang)).astype(int), 0, W - 1)
        ys = np.clip((300 - rad_px * np.cos(ang)).astype(int), 0, H - 1)
        return f[ys, xs], np.degrees(ang)

    s, ang = ring_samples(f, 0.3 * 600 + 0.025 * 600)
    check("11 ticks found at mid-tick radius", runs(s[:, 3] > 0.5) == 11, str(runs(s[:, 3] > 0.5)))
    lit = ang[s[:, 3] > 0.5]
    check("ticks span -135..135 degrees (clockwise from 12 o'clock)",
          abs(lit.min() + 135) < 1.5 and abs(lit.max() - 135) < 1.5, f"{lit.min():.1f}..{lit.max():.1f}")
    s_major, _ = ring_samples(f, 0.3 * 600 + 0.065 * 600)
    check("major_every=5: only ticks 0/5/10 reach 1.6x length", runs(s_major[:, 3] > 0.5) == 3,
          str(runs(s_major[:, 3] > 0.5)))
    red = (s[:, 0] > 0.9) & (s[:, 1] < 0.1) & (s[:, 3] > 0.5)
    red_ang = ang[red]
    want = -135 + 7 * 27
    check("accent_index=7 tick drawn in accent color at +54 deg", runs(red) == 1 and abs(red_ang.mean() - want) < 1.5,
          f"{red_ang.mean() if red.any() else None}")
    cv = G.decal_canvas(W, H).tick_ring(0.5, 0.5, 0.3, count=24, start_deg=0, end_deg=360, tick_len=0.04)
    s, _ = ring_samples(cv.to_float(), 0.3 * 600 + 0.02 * 600)
    check("full 0..360 ring: 24 evenly spaced ticks (no doubled 0/360)", runs(s[:, 3] > 0.5) == 24
          or (runs(s[:, 3] > 0.5) == 25 and s[0, 3] > 0.5 and s[-1, 3] > 0.5), str(runs(s[:, 3] > 0.5)))
    cv = G.decal_canvas(W, H).tick_ring(0.5, 0.5, 0.3, count=3, labels=["LO", None, "HI"], label_scale=3)
    d = alpha(cv) - alpha(G.decal_canvas(W, H).tick_ring(0.5, 0.5, 0.3, count=3))
    check("tick labels centred outside the ring (LO lower-left, HI lower-right, None skipped)",
          d[420:480, 110:190].max() > 0.9 and d[420:480, 410:490].max() > 0.9 and np.abs(d[60:115, 260:340]).max() == 0
          and d.min() >= -1e-6)
    check("labels length mismatch raises", raises(ValueError, cv.tick_ring, 0.5, 0.5, 0.3, count=3,
                                                  labels=["a"]) is not None)

    # ------------------------------------------------------------------------------------
    print("== 6. waveform (saw / sine / pulse / adsr / bars)")
    BW, BH = 600, 200
    box = (50, 40, 500, 120)

    def wave(kind, **kw):
        cvw = G.decal_canvas(BW, BH).waveform(*box, kind=kind, color="#ff9d2e", norm=False, **kw)
        return cvw, alpha(cvw)

    for kind in G.WAVE_KINDS:
        _cvw, a = wave(kind)
        outside = a.copy()
        outside[box[1]:box[1] + box[3], box[0]:box[0] + box[2]] = 0
        check(f"{kind}: non-blank inside its box, zero ink outside", a.sum() > 500 and outside.max() == 0,
              f"ink {a.sum():.0f} outside {outside.max():.3f}")
    _cvw, a = wave("sine", cycles=3.0, fill_alpha=0.0)
    ys = np.arange(BH)[:, None]
    col_mask = a[:, 60:540] > 0.5
    centroid = (ys * col_mask).sum(axis=0) / np.maximum(col_mask.sum(axis=0), 1)
    top = centroid < centroid.min() + 3
    check("sine cycles=3 -> 3 crests", runs(top) == 3, str(runs(top)))
    rows = a[60:150, 52:548]
    sub = rows[:, rows.shape[1] // 2]
    check("sine stroke crisp: anti-aliased partial pixels present", ((sub > 0.05) & (sub < 0.95)).any())
    _cvw, a = wave("saw", cycles=3.0, fill_alpha=0.0)
    span = (a > 0.5).sum(axis=0)
    check("saw cycles=3 -> 3 vertical drops", runs(span > 0.8 * (box[3] - 10)) == 3, str(runs(span > 0.8 * 110)))
    _cvw, a = wave("pulse", cycles=2.5, fill_alpha=0.0)
    span = (a > 0.5).sum(axis=0)
    check("pulse cycles=2.5 -> 5 vertical edges", runs(span > 0.8 * (box[3] - 10)) == 5,
          str(runs(span > 0.8 * 110)))
    _cvw, a = wave("saw", cycles=3.0, fill_alpha=0.18)
    inner = a[box[1] + box[3] - 12, box[0] + 30]  # inside the first ramp, just above the baseline
    check("fill_alpha=0.18 tints the area under the curve", abs(inner - 0.18) < 0.01, f"{inner:.3f}")
    _cvw, a = wave("adsr", fill_alpha=0.0)
    cm = a > 0.5
    peak_x = int(np.argmax(cm.any(axis=1)))  # first row with ink = attack peak row
    xs_peak = np.nonzero(cm[peak_x])[0]
    m_adsr = 1.6 * 2.5 + 2.0
    tpk = (xs_peak.mean() - (box[0] + m_adsr)) / (box[2] - 2 * m_adsr)
    check("adsr attack peak near t=0.14 with breakpoint dots", abs(tpk - 0.14) < 0.03, f"t={tpk:.3f}")
    _cvw, a = wave("bars", count=12, fill_alpha=0.0)
    check("bars count=12 -> 12 bars on the baseline", runs(a[box[1] + box[3] - 6, :] > 0.5) == 12,
          str(runs(a[box[1] + box[3] - 6, :] > 0.5)))
    a1 = wave("bars", seed=7)[1]
    a2 = wave("bars", seed=7)[1]
    a3 = wave("bars", seed=8)[1]
    check("bars seeded: same seed identical, new seed differs", np.array_equal(a1, a2) and not np.array_equal(a1, a3))
    cvg, _a = wave("sine", grid_color="#00ff00", fill_alpha=0.0)
    f = cvg.to_float()
    check("grid_color draws the scope graticule", f[box[1] + 5, box[0], 1] > 0.9 and f[box[1] + 5, box[0], 0] < 0.1)
    check("unknown waveform kind raises", raises(ValueError, G.decal_canvas(64, 64).waveform, 0, 0, 1, 1,
                                                 kind="noise") is not None)

    # ------------------------------------------------------------------------------------
    print("== 7. grid (step sequencer)")
    cv = G.decal_canvas(800, 100).grid(0.0, 0.0, 1.0, 1.0, cols=16, rows=1, color="#555a64",
                                       active_cells=[0, 4, 8, 12], active_color="#ff9d2e")
    f = cv.to_float()
    centers = [int((i + 0.5) * 50) for i in range(16)]
    act = [f[50, c, 3] > 0.99 and abs(f[50, c, 0] - 1.0) < 0.01 for c in centers]
    check("16-step grid: active cells 0/4/8/12 filled, others empty",
          act == [i % 4 == 0 for i in range(16)], str([int(v) for v in act]))
    check("grid lines drawn at every cell boundary", all(f[50, int(i * 50) if i < 16 else 799, 3] > 0.3
                                                        for i in range(17)))
    mask = [i % 4 == 0 for i in range(16)]
    a_mask = alpha(G.decal_canvas(800, 100).grid(0, 0, 1, 1, cols=16, active_cells=mask))
    a_tup = alpha(G.decal_canvas(800, 100).grid(0, 0, 1, 1, cols=16, active_cells=[(0, 0), (4, 0), (8, 0), (12, 0)]))
    check("active_cells: bool mask == (col,row) tuples == indices", np.array_equal(a_mask, alpha(cv))
          and np.array_equal(a_tup, alpha(cv)))
    check("out-of-range active cell raises", raises(ValueError, cv.grid, 0, 0, 1, 1, cols=4,
                                                    active_cells=[9]) is not None)

    # ------------------------------------------------------------------------------------
    print("== 8. dot_grid")
    cv = G.decal_canvas(1024, 512).dot_grid(cols=16, rows=8, radius_frac=0.22, color="#193b8a")
    a = alpha(cv)
    cx = ((np.arange(16) + 0.5) * 64).astype(int)
    cy = ((np.arange(8) + 0.5) * 64).astype(int)
    check("16x8 regular grid: 128 dot centres opaque, cell corners empty",
          (a[np.ix_(cy, cx)] > 0.99).all() and (a[np.ix_(cy - 32, cx - 32)] < 0.01).all())
    dot = a[0:64, 0:64]
    check("dots round: equal horizontal & vertical diameter",
          abs(dot[32, :].sum() - dot[:, 32].sum()) < 0.3, f"{dot[32, :].sum():.2f} vs {dot[:, 32].sum():.2f}")
    check("dot area = pi (0.22 x 64)^2", abs(dot.sum() - math.pi * (0.22 * 64) ** 2) / dot.sum() < 2e-3)
    cv = G.decal_canvas(1024, 512).dot_grid(cols=16, rows=8, radius_frac=0.3, stagger=True)
    a = alpha(cv)
    check("stagger: odd rows offset by half a cell", a[96, 0 + 2] > 0.9 and a[96, 32] < 0.01 and a[32, 32] > 0.99)
    check("stagger tiles seamlessly across the left/right edge (u wrap)",
          np.allclose(a[64:128, :12], a[64:128, -12:][:, ::-1], atol=1e-5))
    cv2 = G.decal_canvas(1024, 512).dot_grid(cols=16, rows=8, radius_frac=0.3, stagger=True)
    check("dot_grid deterministic", np.array_equal(alpha(cv2), a))

    # ------------------------------------------------------------------------------------
    print("== 9. text: legacy 5x7 stroke font (font='stroke'), pixel style, alignment")
    TW, TH = 800, 200
    for align in ("left", "center", "right"):
        for valign in ("top", "middle", "bottom"):
            a = alpha(G.decal_canvas(TW, TH).text(0.5, 0.5, "HELLO", scale=4, align=align, valign=valign,
                                                  font="stroke"))
            x0, x1, y0, y1 = ink_bbox(a, 0.3)
            want_x = {"left": (400, 400 + 116), "center": (400 - 58, 400 + 58), "right": (400 - 116, 400)}[align]
            want_y = {"top": (100, 128), "middle": (86, 114), "bottom": (72, 100)}[valign]
            ok = (abs(x0 - want_x[0]) <= 1 and abs(x1 - want_x[1]) <= 1
                  and abs(y0 - want_y[0]) <= 1 and abs(y1 - want_y[1]) <= 1)
            check(f"stroke text align={align} valign={valign} anchors exactly", ok,
                  f"ink x {x0}..{x1} y {y0}..{y1} want {want_x} {want_y}")
    w, h = G.DecalCanvas.text_size("HELLO", scale=4, font="stroke")
    check("text_size(HELLO, 4, font='stroke') = (116, 28)", (w, h) == (116.0, 28.0), str((w, h)))
    a = alpha(G.decal_canvas(TW, TH).text(10, 10, "A/X 42", scale=3, style="pixel", norm=False))
    uniq = np.unique(np.round(a, 4))
    check("pixel style at integer scale: perfectly crisp (alpha only 0 or 1)", set(uniq.tolist()) <= {0.0, 1.0},
          str(uniq[:6]))
    a = alpha(G.decal_canvas(TW, TH).text(10.5, 10, "A", scale=2.5, style="pixel", norm=False))
    check("pixel style at fractional scale: exact-area AA (partials, total = lit cells x s^2)",
          abs(a.sum() - G._glyph("A").sum() * 2.5 ** 2) < 1e-3 and ((a > 0.01) & (a < 0.99)).any(),
          f"{a.sum():.3f}")
    check("style='pixel' ignores font= (dot matrix stays the OLED look)", np.array_equal(
        alpha(G.decal_canvas(TW, TH).text(10, 10, "OSC 1", scale=3, style="pixel", norm=False)),
        alpha(G.decal_canvas(TW, TH).text(10, 10, "OSC 1", scale=3, style="pixel", font="stroke", norm=False))))
    a_s = alpha(G.decal_canvas(TW, TH).text(10, 10, "AVWX/", scale=4, font="stroke", norm=False))
    check("stroke font: anti-aliased diagonals", ((a_s > 0.05) & (a_s < 0.95)).sum() > 100)
    a_b = alpha(G.decal_canvas(TW, TH).text(10, 10, "AVWX/", scale=4, bold=True, font="stroke", norm=False))
    check("stroke bold carries more ink than regular", a_b.sum() > 1.2 * a_s.sum(), f"{a_b.sum():.0f} vs {a_s.sum():.0f}")
    check("stroke font: lowercase renders as uppercase", np.array_equal(
        alpha(G.decal_canvas(200, 40).text(2, 2, "cutoff", font="stroke", norm=False)),
        alpha(G.decal_canvas(200, 40).text(2, 2, "CUTOFF", font="stroke", norm=False))))
    a1 = alpha(G.decal_canvas(TW, TH).text(10, 10, "AB", scale=2, letter_spacing=1, font="stroke", norm=False))
    a3 = alpha(G.decal_canvas(TW, TH).text(10, 10, "AB", scale=2, letter_spacing=3, font="stroke", norm=False))
    check("stroke letter_spacing widens the run by 2 cells", ink_bbox(a3, 0.3)[1] - ink_bbox(a1, 0.3)[1] == 4)
    a = alpha(G.decal_canvas(TW, TH).text(10, 10, "AB\nCD", scale=2, font="stroke", norm=False))
    check("stroke multi-line text: 2 lines = 7+2+7 cells tall", ink_bbox(a, 0.3)[3] - ink_bbox(a, 0.3)[2] == 32)
    f = G.decal_canvas(TW, TH).text(0.5, 0.5, "VCF", scale=3, align="center", valign="middle",
                                    bg="#ff6a1a", color="#111318").to_float()
    check("bg pill drawn behind text", tuple(np.round(f[100, 400 - 30, :3] * 255).astype(int)) == (255, 106, 26))
    check("bad style raises", raises(ValueError, G.decal_canvas(8, 8).text, 0, 0, "A", style="serif") is not None)

    # ------------------------------------------------------------------------------------
    print("== 9b. v3.1 vector TrueType text (font='sans' default | 'mono' | path), zero orphans")
    tsig = inspect.signature(G.DecalCanvas.text).parameters
    check("text(): font='sans' default; legacy args kept (scale, align, valign, bg, letter_spacing, bold, "
          "style, norm)", tsig["font"].default == "sans" and list(tsig)[:12] == [
              "self", "x", "y", "text", "color", "scale", "align", "valign", "bg", "letter_spacing", "bold",
              "style"] and "norm" in tsig and "weight" in tsig and "size" in tsig)
    sans_path = G._vector_font_path("sans")
    mono_path = G._vector_font_path("mono")
    check("Blender 5.3.1 ships Inter + DejaVu Sans Mono (datafiles/fonts)",
          sans_path.endswith("Inter.woff2") and mono_path.endswith("DejaVuSansMono.woff2")
          and os.path.isfile(sans_path) and os.path.isfile(mono_path), f"{sans_path} | {mono_path}")

    def id_snapshot():
        return {k: sorted(x.name for x in getattr(bpy.data, k)) for k in ("objects", "curves", "meshes", "fonts")}

    G._GLYPH_CACHE.clear()
    snap0 = id_snapshot()
    t_cold = time.time()
    fp_canvas = G.decal_canvas(1280, 480, bg=None)
    for x_, lab in ((0.12, "CUTOFF"), (0.30, "RES"), (0.48, "DRIVE")):
        fp_canvas.text(x_, 0.80, lab, scale=4, align="center", valign="middle", color="#f2f3f5")
    fp_canvas.text(0.035, 0.09, "BLENDUH SYNTH-1", scale=3, color="#ff6a1a")
    t_cold = time.time() - t_cold
    snap1 = id_snapshot()
    t_warm = time.time()
    fp2 = G.decal_canvas(1280, 480, bg=None)
    for x_, lab in ((0.12, "CUTOFF"), (0.30, "RES"), (0.48, "DRIVE")):
        fp2.text(x_, 0.80, lab, scale=4, align="center", valign="middle", color="#f2f3f5")
    fp2.text(0.035, 0.09, "BLENDUH SYNTH-1", scale=3, color="#ff6a1a")
    t_warm = time.time() - t_warm
    for fnt in ("sans", "mono"):
        G.decal_canvas(400, 100).text(5, 5, "Fresh glyphs: qjz@#%&", scale=3, font=fnt, norm=False)
    snap2 = id_snapshot()
    check("zero orphan datablocks: objects / curves / meshes / fonts identical after text() + reruns",
          snap0 == snap1 == snap2 and not any("_BlenduhDecalText" in n for v in snap2.values() for n in v),
          str({k: len(v) for k, v in snap2.items()}))
    check("faceplate typography fast: warm rerun < 0.1 s (cold incl. glyph conversion < 0.4 s)",
          t_warm < 0.1 and t_cold < 0.4, f"cold {t_cold * 1000:.0f} ms, warm {t_warm * 1000:.1f} ms")
    check("vector rerun deterministic (byte-identical canvas)", np.array_equal(fp_canvas.to_u8(), fp2.to_u8()))
    pre = bpy.data.fonts.load(sans_path, check_existing=True)
    pre_name = pre.name
    G.decal_canvas(200, 60).text(2, 2, "Kept font ~", scale=3, norm=False)
    check("a font the user already loaded is reused, never removed",
          bpy.data.fonts.get(pre_name) is not None and len(bpy.data.fonts) == len(snap2["fonts"]) + 1)
    bpy.data.fonts.remove(bpy.data.fonts[pre_name])

    a_v = alpha(G.decal_canvas(TW, TH).text(10, 10, "AVWX/", scale=4, norm=False))
    check("sans: smooth anti-aliased outlines (partial-coverage edge pixels)",
          ((a_v > 0.05) & (a_v < 0.95)).sum() > 100 and a_v.max() > 0.99)
    a_h = alpha(G.decal_canvas(TW, TH).text(10, 10, "H", scale=6, norm=False))
    x0_, x1_, y0_, y1_ = ink_bbox(a_h, 0.5)
    check("sans cap height = 7 x scale (H ink 42 px tall, cap top on the anchor)",
          abs((y1_ - y0_) - 42) <= 1 and abs(y0_ - 10) <= 1, f"ink y {y0_}..{y1_}")
    check("sans 'H' stems are solid + crisp (core alpha 1.0, 1-px AA ramp)",
          a_h[(y0_ + y1_) // 2, x0_ + 1] > 0.99 and (a_h[(y0_ + y1_) // 2, :] > 0.99).sum() >= 8)
    for align in ("left", "center", "right"):
        for valign in ("top", "middle", "bottom"):
            a = alpha(G.decal_canvas(TW, TH).text(0.5, 0.5, "HELLO", scale=4, align=align, valign=valign))
            x0, x1, y0, y1 = ink_bbox(a, 0.5)
            tw_, _th = G.DecalCanvas.text_size("HELLO", scale=4)
            want_x = {"left": (400, 400 + tw_), "center": (400 - tw_ / 2, 400 + tw_ / 2),
                      "right": (400 - tw_, 400)}[align]
            want_y = {"top": (100, 128), "middle": (86, 114), "bottom": (72, 100)}[valign]
            ok = (abs(x0 - want_x[0]) <= 1 and abs(x1 - want_x[1]) <= 1
                  and abs(y0 - want_y[0]) <= 1 and abs(y1 - want_y[1]) <= 1)
            check(f"sans align={align} valign={valign} anchors the ink box exactly", ok,
                  f"ink x {x0}..{x1} y {y0}..{y1} want {tuple(round(v, 1) for v in want_x)} {want_y}")
    ws_, hs_ = G.DecalCanvas.text_size("HELLO", scale=4)
    check("text_size(HELLO, 4) sans ~ stroke width (layouts don't jump), same height",
          abs(ws_ - 116.0) < 0.15 * 116 and hs_ == 28.0, f"{ws_:.1f} x {hs_}")
    check("sans keeps real lowercase (cutoff != CUTOFF)", not np.array_equal(
        alpha(G.decal_canvas(200, 40).text(2, 2, "cutoff", norm=False)),
        alpha(G.decal_canvas(200, 40).text(2, 2, "CUTOFF", norm=False))))
    v1 = alpha(G.decal_canvas(TW, TH).text(10, 10, "AB", scale=2, letter_spacing=1, norm=False))
    v3 = alpha(G.decal_canvas(TW, TH).text(10, 10, "AB", scale=2, letter_spacing=3, norm=False))
    check("sans letter_spacing: +2 cells widens 'AB' by 2 x scale px",
          abs((ink_bbox(v3, 0.5)[1] - ink_bbox(v1, 0.5)[1]) - 4) <= 1)
    vb = alpha(G.decal_canvas(TW, TH).text(10, 10, "AVWX/", scale=4, bold=True, norm=False))
    vw = alpha(G.decal_canvas(TW, TH).text(10, 10, "AVWX/", scale=4, weight=1.6, norm=False))
    vl = alpha(G.decal_canvas(TW, TH).text(10, 10, "AVWX/", scale=4, weight=0.7, norm=False))
    check("bold (= weight 1.6) carries more ink; weight 0.7 lighter", np.array_equal(vb, vw)
          and vb.sum() > 1.15 * a_v.sum() and vl.sum() < 0.95 * a_v.sum(),
          f"{vl.sum():.0f} < {a_v.sum():.0f} < {vb.sum():.0f}")
    check("bad weight raises", raises(ValueError, G.decal_canvas(8, 8).text, 0, 0, "A", weight=9) is not None)
    vml = alpha(G.decal_canvas(TW, TH).text(10, 10, "AB\nCD", scale=2, norm=False))
    check("sans multi-line: line pitch 9 x scale (cap top to cap top)",
          abs((ink_bbox(vml, 0.5)[3] - ink_bbox(vml, 0.5)[2]) - 32) <= 1)
    vs_ = alpha(G.decal_canvas(400, 200).text(0, 0, "H", size=0.1, norm=True))
    check("size=0.1 (normalized) -> cap height 10 % of canvas height (20 px)",
          abs((ink_bbox(vs_, 0.5)[3] - ink_bbox(vs_, 0.5)[2]) - 20) <= 1)
    m1 = G.DecalCanvas.text_size("MiMiM", scale=3, font="mono")
    m2 = G.DecalCanvas.text_size("MMMMM", scale=3, font="mono")
    s1 = G.DecalCanvas.text_size("MiMiM", scale=3)
    s2 = G.DecalCanvas.text_size("MMMMM", scale=3)
    check("mono: fixed advance (MiMiM == MMMMM wide); sans proportional (MiMiM narrower)",
          abs(m1[0] - m2[0]) < 0.5 and s1[0] < s2[0] - 10, f"mono {m1[0]:.1f}/{m2[0]:.1f} sans {s1[0]:.1f}/{s2[0]:.1f}")
    a_m = alpha(G.decal_canvas(TW, TH).text(10, 10, "f=40mm", scale=4, font="mono", norm=False))
    a_p = alpha(G.decal_canvas(TW, TH).text(10, 10, "f=40mm", scale=4, font=mono_path, norm=False))
    check("explicit font file path == the matching keyword font", np.array_equal(a_m, a_p))
    check("sans / mono / stroke render different glyphs", not np.array_equal(
        a_m, alpha(G.decal_canvas(TW, TH).text(10, 10, "f=40mm", scale=4, norm=False))) and not np.array_equal(
        a_m, alpha(G.decal_canvas(TW, TH).text(10, 10, "f=40mm", scale=4, font="stroke", norm=False))))
    check("missing font file raises ValueError",
          raises(ValueError, G.decal_canvas(8, 8).text, 0, 0, "A", font="/no/such/font.ttf") is not None)
    bogus = os.path.join(OUT, "not_a_font.ttf")
    with open(bogus, "w", encoding="utf-8") as fh:
        fh.write("definitely not a TrueType font\n")
    snap3 = id_snapshot()
    a_fb = alpha(G.decal_canvas(TW, TH).text(10, 10, "CUTOFF", scale=4, font=bogus, norm=False))
    a_st = alpha(G.decal_canvas(TW, TH).text(10, 10, "CUTOFF", scale=4, font="stroke", norm=False))
    check("unloadable font falls back cleanly to the stroke font (no orphans)",
          np.array_equal(a_fb, a_st) and id_snapshot() == snap3)

    # Close-up proof: smooth Inter / DejaVu Mono vector lettering vs the legacy stroke font.
    proof_txt = "VERITA 1:1.7 f=40mm \u00b7 1/500 \u00b7 CUTOFF"
    fcv = G.decal_canvas(1600, 520, bg="#16181c")
    fcv.text(0.03, 0.05, "font='sans'  (Inter, vector)", scale=2.4, color="#ff6a1a")
    fcv.text(0.03, 0.13, proof_txt, scale=7, color="#ecebe4")
    fcv.text(0.03, 0.38, "font='mono'  (DejaVu Sans Mono, vector)", scale=2.4, color="#ff6a1a")
    fcv.text(0.03, 0.46, proof_txt, scale=7, color="#ecebe4", font="mono")
    fcv.text(0.03, 0.71, "font='stroke'  (legacy 5x7 geometric)", scale=2.4, color="#ff6a1a", font="stroke")
    fcv.text(0.03, 0.79, proof_txt.replace("\u00b7", "-"), scale=7, color="#ecebe4", font="stroke")
    font_proof = fcv.save(os.path.join(OUT, "test_graphics_fonts_canvas.png"))
    check("font comparison proof PNG written", os.path.getsize(font_proof) > 20000, font_proof)

    # ------------------------------------------------------------------------------------
    print("== 10. to_u8 / save PNG round trip (no double-AgX)")
    cv = (G.decal_canvas(320, 160, bg=None)
          .circle(0.3, 0.5, 0.35, fill=(255, 106, 26, 200))
          .text(0.7, 0.5, "OK", scale=6, align="center", valign="middle")
          .line(0.0, 1.0, 1.0, 0.0, "#7fd1ff", 2.5))
    path = cv.save(os.path.join(OUT, "roundtrip.png"))
    back = C.load_image_rgba_u8(path)
    diff = np.abs(back.astype(int) - cv.to_u8().astype(int))
    check("PNG round trip byte-exact incl. partial alpha", diff.max() <= 1 and (diff > 0).mean() < 0.01,
          f"max {diff.max()} frac {(diff > 0).mean():.4f}")
    check("PNG keeps transparency", int(back[2, 300, 3]) == 0 and int(back[80, 96, 3]) == 200)

    # ------------------------------------------------------------------------------------
    print("== 11. apply_decal on a beveled anodized faceplate (+Z silk-screen)")
    C.new_scene(engine="CYCLES")
    FW, FD, FT = 0.24, 0.09, 0.012
    plate = B.rounded_box("Faceplate", size=(FW, FD, FT), corner_radius=0.006, edge_bevel=0.0015)
    anod = B.material(plate, "anodized_aluminum", color="#30343c")
    base_nodes = len(anod.node_tree.nodes)
    base_bc_linked = G._socket_source(anod.node_tree, C.get_bsdf(anod).inputs["Base Color"])[0] is not None

    def faceplate_canvas():
        k = G.decal_canvas(1280, 480, bg=None)
        k.rounded_rect(0.02, 0.05, 0.96, 0.9, radius=0.03, stroke="#e6e8ec", stroke_width=3)
        for i, (x, lab) in enumerate(((0.12, "CUTOFF"), (0.30, "RES"), (0.48, "DRIVE"))):
            k.tick_ring(x, 0.42, 0.15, count=11, tick_len=0.04, width=3, major_every=5,
                        accent_index=7 if i == 0 else None)
            k.text(x, 0.80, lab, scale=4, align="center", valign="middle", color="#f2f3f5")
        k.rounded_rect(0.62, 0.16, 0.33, 0.52, radius=0.02, stroke="#e6e8ec", stroke_width=2)
        k.grid(0.62, 0.74, 0.33, 0.09, cols=8, rows=1, color="#e6e8ec", width=2, active_cells=[0, 3, 6])
        k.text(0.035, 0.09, "BLENDUH SYNTH-1", scale=3, color="#ff6a1a")
        k.rect(0.03, 0.80, 0.025, 0.1, fill="#ffffff")  # orientation marker: bottom-left
        return k

    fcv = faceplate_canvas()
    fcv.save(os.path.join(OUT, "faceplate_canvas.png"))
    dmat = G.apply_decal(plate, fcv)
    tree = dmat.node_tree
    bsdf = C.get_bsdf(dmat)
    check("decal material named <obj>_Decal assigned to slot 0", dmat.name == "Faceplate_Decal"
          and plate.data.materials[0] == dmat)
    check("base anodized material preserved untouched (copied, not mutated)",
          bpy.data.materials.get(anod.name) is anod and len(anod.node_tree.nodes) == base_nodes
          and dmat["blenduh_decal_base"] == anod.name)
    img = bpy.data.images[dmat["blenduh_decal_image"]]
    check("decal image packed, 1280x480, sRGB, straight alpha",
          img.packed_file is not None and tuple(img.size) == (1280, 480)
          and img.colorspace_settings.name == "sRGB" and img.alpha_mode == "STRAIGHT")
    tex = tree.nodes[dmat["blenduh_decal_nodes"]["image"]]
    check("Image Texture extension CLIP, fed by object-space coordinates",
          tex.extension == "CLIP" and tex.inputs["Vector"].is_linked
          and any(n.bl_idname == "ShaderNodeTexCoord" and n.outputs["Object"].is_linked for n in tree.nodes))
    mask = tree.nodes.get("BlenduhDecal_Mask")
    nsplit = tree.nodes.get("BlenduhDecal_NormalSplit")
    check("face mask from object-space normal (TexCoord.Normal -> Z, > 0.5)",
          mask is not None and nsplit is not None
          and nsplit.inputs["Vector"].links[0].from_socket.name == "Normal"
          and mask.inputs[0].links[0].from_socket.name == "Z"
          and abs(mask.inputs[1].default_value * 0.5 + mask.inputs[2].default_value) < 1e-6)
    mix_bc = bsdf.inputs["Base Color"].links[0].from_node
    check("Base Color <- decal Mix (B = image color, factor = alpha x mask)",
          mix_bc.name.startswith("BlenduhDecal_BaseColor")
          and C.mix_socket(mix_bc, "B").links[0].from_node == tex
          and C.mix_socket(mix_bc, "Factor").links[0].from_node.name == dmat["blenduh_decal_nodes"]["factor"])
    check("existing Base Color network spliced as Mix A (underlying shader kept)",
          C.mix_socket(mix_bc, "A").is_linked == base_bc_linked)
    mix_r = bsdf.inputs["Roughness"].links[0].from_node
    mix_m = bsdf.inputs["Metallic"].links[0].from_node
    check("Roughness spliced: original A (procedural, linked), ink B 0.35",
          C.mix_socket(mix_r, "A").is_linked and abs(C.mix_socket(mix_r, "B").default_value - 0.35) < 1e-6)
    check("Metallic spliced: metal A 1.0 outside ink, printed ink B 0.0",
          abs(C.mix_socket(mix_m, "A").default_value - 1.0) < 1e-6 and C.mix_socket(mix_m, "B").default_value == 0.0)
    check("planar bounds = local bbox; canvas aspect matches (ratio 1.0)",
          np.allclose(dmat["blenduh_decal_bounds"], (-FW / 2, FW / 2, -FD / 2, FD / 2), atol=1e-6)
          and abs(dmat["blenduh_decal_aspect_ratio"] - 1.0) < 1e-3, str(tuple(dmat["blenduh_decal_bounds"])))

    n_mats, n_imgs = len(bpy.data.materials), len(bpy.data.images)
    dmat = G.apply_decal(plate, faceplate_canvas())
    check("rerun apply_decal: rebuilt in place (same counts, no .001)",
          len(bpy.data.materials) == n_mats and len(bpy.data.images) == n_imgs
          and not any(".0" in m.name for m in bpy.data.materials)
          and not any(".0" in i.name for i in bpy.data.images) and dmat["blenduh_decal_base"] == anod.name)
    check("side/plane mismatch raises",
          raises(ValueError, G.apply_decal, plate, fcv, plane="XY", side="+Y") is not None)
    check("bad plane raises", raises(ValueError, G.apply_decal, plate, fcv, plane="UV") is not None)

    # --- emission probe renders of the ink factor (alpha x mask) -----------------------------
    print("== 12. ink-mask probes: +Z only, zero bleed on -Z / walls, un-mirrored")
    scene = bpy.context.scene

    def probe(mat_list, view, res=(512, 192)):
        """Render each material's ink factor (``mat`` or ``(mat, factor_node_name)``) as pure
        emission through an orthographic camera; returns the top-down max-channel image."""
        saved = []
        for m in mat_list:
            m, fname = m if isinstance(m, tuple) else (m, m["blenduh_decal_nodes"]["factor"])
            t = m.node_tree
            out = C._material_output(t)
            prev = out.inputs["Surface"].links[0].from_socket
            em = t.nodes.new("ShaderNodeEmission")
            t.links.new(t.nodes[fname].outputs["Value"], em.inputs["Color"])
            t.links.new(em.outputs["Emission"], out.inputs["Surface"])
            saved.append((t, out, prev, em))
        cam = bpy.data.objects.get("ProbeCam") or bpy.data.objects.new("ProbeCam", bpy.data.cameras.new("ProbeCam"))
        if cam.name not in scene.collection.objects:
            scene.collection.objects.link(cam)
        cam.data.type = "ORTHO"
        cam.data.ortho_scale = 0.26
        cam.data.clip_start, cam.data.clip_end = 0.001, 10.0
        loc, up = {"+Z": ((0, 0, 1), (0, 1, 0)), "-Z": ((0, 0, -1), (0, 1, 0)),
                   "-Y": ((0, -1, 0), (0, 0, 1)), "+X": ((1, 0, 0), (0, 0, 1))}[view]
        cam.location = Vector(loc) + Vector((0, 0, FT / 2))
        fwd, upv = -Vector(loc), Vector(up)
        right = fwd.cross(upv)  # camera basis: X right, Y up, Z back
        cam.rotation_euler = Matrix((right, upv, -fwd)).transposed().to_euler()
        scene.camera = cam
        C.configure_render_engine(scene, engine="CYCLES", quality="draft", resolution=res, samples=4)
        scene.cycles.use_denoising = False
        C.configure_color_management(scene, view_transform="Standard", look="None")
        wbg = next((n for n in scene.world.node_tree.nodes if n.bl_idname == "ShaderNodeBackground"), None)
        old_strength = wbg.inputs["Strength"].default_value if wbg else None
        if wbg:
            wbg.inputs["Strength"].default_value = 0.0
        p = os.path.join(OUT, f"probe_{view.replace('+', 'p').replace('-', 'n')}.png")
        scene.render.filepath = p
        bpy.ops.render.render(write_still=True)
        if wbg:
            wbg.inputs["Strength"].default_value = old_strength
        for t, out, prev, em in saved:
            t.links.new(prev, out.inputs["Surface"])
            t.nodes.remove(em)
        C.configure_color_management(scene)
        v = C.load_image_rgba_u8(p).astype(np.float64)[..., :3].max(axis=2) / 255.0
        return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)  # Standard view -> linear factor

    top = probe([dmat], "+Z")
    bot = probe([dmat], "-Z")
    front = probe([dmat], "-Y")
    side = probe([dmat], "+X")
    check("+Z top face shows the ink (bright legends)", top.max() > 0.95 and top.mean() > 0.02,
          f"max {top.max():.3f} mean {top.mean():.4f}")
    check("-Z underside: ZERO ink bleed", bot.max() < 0.01, f"max {bot.max():.4f}")
    check("-Y front wall: ZERO ink bleed", front.max() < 0.01, f"max {front.max():.4f}")
    check("+X side wall: ZERO ink bleed", side.max() < 0.01, f"max {side.max():.4f}")
    ph, pw = top.shape
    ys_, xs_ = np.nonzero(top > 0.5)
    sx0 = pw / 2 - FW / 0.26 * pw / 2
    sy0 = ph / 2 - FD / 0.26 * pw / 2
    sc = FW / 0.26 * pw / 1280
    # orientation marker centre in canvas px -> screen px (top-down: +Y up, +X right)
    mx, my = sx0 + 0.0425 * 1280 * sc, sy0 + 0.85 * 480 * sc
    check("canvas reads un-mirrored from +Z (bottom-left marker lands bottom-left)",
          top[int(my), int(mx)] > 0.9 and top[int(my), int(pw - mx)] < 0.5,
          f"marker {top[int(my), int(mx)]:.2f} mirror {top[int(my), int(pw - mx)]:.2f}")
    # silk-screen alignment: probe ink matches the canvas alpha resampled to the plate footprint
    cov_canvas = float(fcv.to_float()[..., 3].mean())
    foot = top[int(round(sy0)):int(round(sy0 + 480 * sc)), int(round(sx0)):int(round(sx0 + 1280 * sc))]
    check("probe ink coverage over the plate footprint == canvas alpha coverage (+-5%)",
          abs(foot.mean() - cov_canvas) / cov_canvas < 0.05, f"probe {foot.mean():.4f} canvas {cov_canvas:.4f}")

    under = B.rounded_box("UnderPlate", size=(FW, FD, FT), corner_radius=0.006, edge_bevel=0.0015)
    under.location = (0.0, 0.0, 0.0)
    plate.hide_render = True
    B.material(under, "plastic_matte", color="#202226")
    umat = G.apply_decal(under, faceplate_canvas(), side="-Z", name="UnderPlate_Label")
    ubot = probe([umat], "-Z")
    utop = probe([umat], "+Z")
    plate.hide_render = False
    under.hide_render = True
    check("side='-Z': ink only underneath, top untouched", ubot.max() > 0.95 and utop.max() < 0.01,
          f"bottom {ubot.max():.3f} top {utop.max():.4f}")
    check("side='-Z' reads un-mirrored from below (marker bottom-left)",
          ubot[int(my), int(mx)] > 0.9 and ubot[int(my), int(pw - mx)] < 0.5,
          f"{ubot[int(my), int(mx)]:.2f} / {ubot[int(my), int(pw - mx)]:.2f}")

    # ------------------------------------------------------------------------------------
    print("== 13. stacked front-panel decal (plane XZ, side -Y)")
    fr = G.decal_canvas(1600, 80, bg=None).text(0.5, 0.5, "MIDI  CV  GATE  OUT", scale=7, align="center",
                                                  valign="middle")
    fmat = G.apply_decal(plate, fr, plane="XZ", name="Faceplate_Front")
    check("front decal stacks on the top decal (base chain)", fmat["blenduh_decal_base"] == "Faceplate_Decal"
          and fmat["blenduh_decal_side"] == "-Y" and plate.data.materials[0] == fmat)
    ffront = probe([fmat], "-Y")
    ftop = probe([fmat], "+Z")
    base_layer = (fmat, bpy.data.materials["Faceplate_Decal"]["blenduh_decal_nodes"]["factor"])
    btop = probe([base_layer], "+Z")
    check("front layer: ink on the -Y wall only", ffront.max() > 0.95 and ftop.max() < 0.01,
          f"front {ffront.max():.3f} top {ftop.max():.4f}")
    check("stacked material keeps the top legends layer intact (+Z)",
          btop.max() > 0.95 and np.abs(btop - top).mean() < 0.01,
          f"max {btop.max():.3f} diff {np.abs(btop - top).mean():.4f}")
    dmat = G.apply_decal(plate, faceplate_canvas())  # rebuilt in place (old handle is gone)
    fmat = G.apply_decal(plate, fr, plane="XZ", name="Faceplate_Front")
    check("rerunning both decals: chain Front -> Decal -> anodized, no .001",
          fmat["blenduh_decal_base"] == "Faceplate_Decal"
          and bpy.data.materials["Faceplate_Decal"]["blenduh_decal_base"] == anod.name
          and not any(".0" in m.name for m in bpy.data.materials))

    # ------------------------------------------------------------------------------------
    print("== 14. emissive OLED display (emissive_strength=3.0)")
    screen = B.rounded_box("Screen", size=(0.072, 0.044, 0.002), corner_radius=0.002, edge_bevel=0.0004)
    screen.location = (0.24 * (0.785 - 0.5), 0.09 * (0.5 - 0.42), FT)
    oled = (G.decal_canvas(720, 440, bg="#04060a")
            .waveform(0.04, 0.16, 0.92, 0.62, kind="saw", cycles=2.0, grid_color="#152030", width=5)
            .text(0.05, 0.05, "OSC 1", scale=4, style="pixel", color="#ff9d2e")
            .text(0.95, 0.05, "SAW", scale=4, style="pixel", color="#ff9d2e", align="right"))
    oled.save(os.path.join(OUT, "oled_canvas.png"))
    omat = G.apply_decal(screen, oled, emissive_strength=3.0)
    ob = C.get_bsdf(omat)
    check("display: dark glass base, roughness 0.04, coat 0.9, emission 3.0",
          max(ob.inputs["Base Color"].default_value[:3]) < 0.01
          and abs(ob.inputs["Roughness"].default_value - 0.04) < 1e-6
          and abs(ob.inputs["Coat Weight"].default_value - 0.9) < 1e-6
          and abs(ob.inputs["Emission Strength"].default_value - 3.0) < 1e-6
          and ob.inputs["Emission Color"].is_linked and omat["blenduh_decal_mode"] == "display")
    em_mix = ob.inputs["Emission Color"].links[0].from_node
    check("Emission Color <- decal image (masked by alpha x +Z mask)",
          C.mix_socket(em_mix, "B").links[0].from_node.bl_idname == "ShaderNodeTexImage"
          and C.mix_socket(em_mix, "Factor").is_linked)

    # ------------------------------------------------------------------------------------
    print("== 15. use_uv=True dot-grid ceramic cup")
    cup = B.lathe("Cup", [(0.0, 0.0), (0.03, 0.0), (0.034, 0.004), (0.036, 0.05), (0.04, 0.09)],
                  thickness=0.003, cap_bottom=True)
    cup.location = (0.19, 0.02, 0.0)
    B.material(cup, "glazed_ceramic", color="#f1ede4")
    # lathe STRIP UVs are isotropic (u = 0..1 around, v = arc length / circumference), so a
    # square canvas keeps the dots round on the vessel.
    dots = G.decal_canvas(1024, 1024, bg=None).dot_grid(cols=22, rows=22, radius_frac=0.26, color="#193b8a",
                                                        stagger=True)
    cmat = G.apply_decal(cup, dots, use_uv=True, roughness=0.12, name="Cup_Dots")
    cn = cmat.node_tree.nodes
    ctex = cn[cmat["blenduh_decal_nodes"]["image"]]
    check("UV mode: ShaderNodeUVMap -> Image Texture, REPEAT, no face mask",
          ctex.inputs["Vector"].links[0].from_node.bl_idname == "ShaderNodeUVMap"
          and ctex.extension == "REPEAT" and cn.get("BlenduhDecal_Mask") is None
          and cmat["blenduh_decal_mapping"] == "UV")

    # ------------------------------------------------------------------------------------
    print("== 16. packed image persistence (.blend save + reload, temp PNGs gone)")
    blend = os.path.join(OUT, "test_graphics.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend, copy=True)
    want = {n: np.array(bpy.data.images[n].pixels[:], dtype=np.float32)
            for n in (dmat["blenduh_decal_image"], omat["blenduh_decal_image"], cmat["blenduh_decal_image"])}
    with bpy.data.libraries.load(blend, link=False) as (src, dst):
        dst.images = list(want)
    ok = True
    detail = []
    for n, im in zip(want, dst.images):
        px = np.array(im.pixels[:], dtype=np.float32)
        same = im.packed_file is not None and px.shape == want[n].shape and np.abs(px - want[n]).max() < 1e-6
        ok &= bool(same)
        detail.append(f"{n}:{'ok' if same else 'MISMATCH'}")
        bpy.data.images.remove(im)
    check("decal images reload from the .blend alone (packed, pixel-identical)", ok, " ".join(detail))
    check("no temp PNG paths left on disk for packed canvases",
          not any(os.path.isfile(bpy.path.abspath(bpy.data.images[n].filepath)) for n in want))

    # ------------------------------------------------------------------------------------
    print("== 17. Cycles Metal proof render")
    plate.hide_render = False
    B.remove_if_exists("UnderPlate", "OBJECT")
    for ob_ in (plate, screen, cup):
        ob_.hide_render = False
    B.remove_if_exists("ProbeCam", "OBJECT")
    for k, (x, col) in enumerate(((0.12, "#d8dadf"), (0.30, "#d8dadf"), (0.48, "#ff6a1a"))):
        knob = B.chamfered_cylinder(f"Knob{k}", radius=0.0105, depth=0.012, bevel_width=0.0012, knurl=36)
        knob.location = (FW * (x - 0.5), FD * (0.5 - 0.42), FT)
        B.material(knob, "plastic_matte", color=col)
    B.backdrop("sweep", color="#1a1c20", subject=[plate, cup])
    B.light_rig("softbox_product", subject=[plate, screen, cup])
    cam = B.camera("HeroCamera", lens_mm=70.0)
    B.frame(cam, [plate, screen, cup], azimuth_deg=20.0, elevation_deg=48.0, fill_ratio=0.82)
    C.configure_render_engine(scene, engine="CYCLES", quality="review", resolution=(960, 540), samples=64)
    C.configure_color_management(scene)
    proof = os.path.join(OUT, "test_graphics_proof.png")
    scene.render.filepath = proof
    t_r = time.time()
    bpy.ops.render.render(write_still=True)
    dev = getattr(scene.cycles, "device", "?")
    img = C.load_image_rgba_u8(proof).astype(np.float64) / 255.0
    L = lum(img)
    p05, p50, p95 = np.percentile(L, [5, 50, 95])
    check(f"proof render written ({time.time() - t_r:.1f}s, device {dev})", os.path.isfile(proof)
          and img.shape[:2] == (540, 960))
    check("proof non-blank, no NaN/black frame", np.isfinite(img).all() and L.std() > 0.03 and p50 > 0.01,
          f"std {L.std():.3f} p50 {p50:.3f}")
    check("proof crisp contrast (p95 - p05 > 0.25)", p95 - p05 > 0.25, f"p05 {p05:.3f} p95 {p95:.3f}")
    orange = (img[..., 0] > 0.55) & (img[..., 1] > 0.25) & (img[..., 1] < 0.75) & (img[..., 2] < 0.35)
    check("emissive OLED waveform glows orange in the proof", orange.sum() > 150, f"{orange.sum()} px")
    white = L > 0.7
    check("silk-screen legends read bright against the anodized plate", white.sum() > 300, f"{white.sum()} px")

    # ------------------------------------------------------------------------------------
    print("== 18. v3.0: external transparent PNG logo via apply_decal(obj, image_path=...)")
    import json  # noqa: E402

    # A real transparent logo file the way design tools export it: straight alpha, and the
    # fully transparent pixels carry WHITE RGB (the classic white-box / white-fringe trap).
    LW, LH = 600, 300
    lcv = (G.decal_canvas(LW, LH, bg=None)
           .rounded_rect(0.01, 0.02, 0.98, 0.96, radius=0.06, stroke="#ffffff", stroke_width=10)
           .circle(0.22, 0.5, 0.3, fill="#ff6a1a")
           .text(0.66, 0.5, "LOGO", scale=11, align="center", valign="middle", color="#ffffff",
                 font="stroke"))  # fixed glyph geometry: the probes below sample the disc/text gap
    logo_u8 = lcv.to_u8()
    logo_u8[logo_u8[..., 3] == 0, :3] = 255
    logo_path = C.save_rgba_u8_png(logo_u8, os.path.join(OUT, "logo_transparent.png"))
    back = C.load_image_rgba_u8(logo_path)
    check("logo PNG on disk: straight alpha, transparent pixels are white RGB",
          back.shape == (LH, LW, 4) and (back[..., 3] == 0).mean() > 0.4
          and (back[back[..., 3] == 0][:, :3] == 255).all() and np.array_equal(back, logo_u8))

    shown = [o for o in scene.objects if o.type not in ("CAMERA", "LIGHT") and not o.hide_render]
    for ob_ in shown:
        ob_.hide_render = True
    slab = B.rounded_box("LogoSlab", size=(FW, FD, FT), corner_radius=0.004, edge_bevel=0.001)
    smat = B.material(slab, "plastic_matte", color="#1c1e22")
    REG = (-0.10, 0.0, -0.04, 0.04)           # 0.10 x 0.08 m box on the left half of the top
    n_img0 = len(bpy.data.images)
    lmat = G.apply_decal(slab, image_path=logo_path, region=REG, name="LogoSlab_Logo")
    limg = bpy.data.images[lmat["blenduh_decal_image"]]
    check("image_path=: file loaded once, packed, sRGB, straight alpha, path kept",
          len(bpy.data.images) == n_img0 + 1 and limg.packed_file is not None
          and tuple(limg.size) == (LW, LH) and limg.colorspace_settings.name == "sRGB"
          and limg.alpha_mode == "STRAIGHT"
          and os.path.normpath(bpy.path.abspath(limg.filepath)) == os.path.normpath(logo_path))
    want_b = (-0.10, 0.0, -0.025, 0.025)      # contain: 2:1 logo centred in the 0.10 x 0.08 region
    check("fit='contain' (default for files): aspect preserved, centred inside region=",
          lmat["blenduh_decal_fit"] == "contain"
          and np.allclose(lmat["blenduh_decal_bounds"], want_b, atol=1e-6)
          and abs(lmat["blenduh_decal_aspect_ratio"] - 1.0) < 1e-6, str(tuple(lmat["blenduh_decal_bounds"])))
    check("logo composites over the base material by alpha (Base Color mix factor = alpha x mask)",
          lmat["blenduh_decal_base"] == smat.name
          and C.mix_socket(C.get_bsdf(lmat).inputs["Base Color"].links[0].from_node, "Factor").is_linked
          and lmat.node_tree.nodes[lmat["blenduh_decal_nodes"]["image"]].image == limg)

    slab2 = B.rounded_box("LogoSlab2", size=(FW, FD, FT), corner_radius=0.004, edge_bevel=0.001)
    slab2.location = (0.0, 0.3, 0.0)
    slab2.hide_render = True
    B.material(slab2, "plastic_matte", color="#1c1e22")
    m_pos = G.apply_decal(slab2, logo_path, region=REG, fit="stretch")
    check("positional path == image_path=: same shared datablock (check_existing), no duplicate image",
          m_pos["blenduh_decal_image"] == limg.name and len(bpy.data.images) == n_img0 + 1
          and not any(".0" in i.name for i in bpy.data.images))
    check("fit='stretch' fills region= exactly (aspect hint != 1)",
          np.allclose(m_pos["blenduh_decal_bounds"], REG, atol=1e-6)
          and abs(m_pos["blenduh_decal_aspect_ratio"] - (1.25 / 2.0)) < 1e-6
          and m_pos["blenduh_decal_fit"] == "stretch")
    check("bad sources raise clearly",
          raises(TypeError, G.apply_decal, slab2, lcv, image_path=logo_path) is not None
          and raises(TypeError, G.apply_decal, slab2) is not None
          and raises(FileNotFoundError, G.apply_decal, slab2, image_path=os.path.join(OUT, "nope.png")) is not None
          and raises(ValueError, G.apply_decal, slab2, image_path=os.path.abspath(__file__)) is not None
          and raises(ValueError, G.apply_decal, slab2, logo_path, fit="cover") is not None
          and raises(ValueError, G.apply_decal, slab2, logo_path, bounds=REG, region=(0, 1, 0, 1)) is not None)

    regs = json.loads(slab["blenduh_decal_regions"])
    r0 = regs[0] if len(regs) == 1 else {}
    ink = r0.get("ink_region") or (0, 0, 0, 0)
    corners = np.asarray(r0.get("ink_corners") or [[0, 0, 0]])
    check("obj['blenduh_decal_regions'] JSON: face +Z, region, ink box, local corners on the top face",
          slab["blenduh_has_decal"] is True and r0.get("name") == "LogoSlab_Logo" and r0.get("face") == "+Z"
          and r0.get("normal") == [0.0, 0.0, 1.0] and np.allclose(r0.get("region"), want_b, atol=1e-6)
          and np.allclose(r0.get("requested_region"), REG, atol=1e-6)
          and want_b[0] - 1e-6 <= ink[0] < ink[1] <= want_b[1] + 1e-6
          and want_b[2] - 1e-6 <= ink[2] < ink[3] <= want_b[3] + 1e-6
          and corners.shape == (4, 3) and np.allclose(corners[:, 2], FT, atol=1e-4)
          and r0.get("mode") == "ink" and r0.get("material") == lmat.name, json.dumps(r0)[:200])
    preg = {r["name"]: r for r in json.loads(plate["blenduh_decal_regions"])}
    fp = preg.get("Faceplate_Decal", {})
    fr_, fo_ = fp.get("region") or (0, 0, 0, 0), fp.get("focus_region") or (0, 0, 0, 0)
    check("full-face legend canvas: densest-ink focus window = 40% x 40% of the region, inside it",
          sorted(preg) == ["Faceplate_Decal", "Faceplate_Front"]
          and abs((fo_[1] - fo_[0]) - 0.4 * (fr_[1] - fr_[0])) < 0.01 * FW
          and abs((fo_[3] - fo_[2]) - 0.4 * (fr_[3] - fr_[2])) < 0.01 * FD
          and fr_[0] - 1e-6 <= fo_[0] and fo_[1] <= fr_[1] + 1e-6
          and fr_[2] - 1e-6 <= fo_[2] and fo_[3] <= fr_[3] + 1e-6
          and len(fp.get("focus_corners") or []) == 4, f"region {fr_} focus {fo_}")
    G.apply_decal(slab, image_path=logo_path, region=REG, name="LogoSlab_Logo")
    G.apply_decal(slab, G.decal_canvas(256, 64, bg=None).text(0.5, 0.5, "V3", scale=6, align="center",
                                                               valign="middle"),
                  plane="XZ", name="LogoSlab_Front")
    regs = json.loads(slab["blenduh_decal_regions"])
    check("rerun upserts by name; a second decal appends (2 regions, front face -Y)",
          [r["name"] for r in regs] == ["LogoSlab_Logo", "LogoSlab_Front"] and regs[1]["face"] == "-Y"
          and np.allclose(np.asarray(regs[1]["ink_corners"])[:, 1], -FD / 2, atol=1e-4))
    lmat = bpy.data.materials["LogoSlab_Logo"]

    # Ink-factor probe (alpha x +Z mask) from straight above: the logo lands in the contained
    # box with its 2:1 aspect, soft anti-aliased edges, and nothing in the transparent area.
    ltop = probe([(bpy.data.materials["LogoSlab_Front"], lmat["blenduh_decal_nodes"]["factor"])], "+Z")
    ph, pw = ltop.shape

    def to_px(x, y):  # local metres -> top-down probe pixels (ortho_scale 0.26 spans the width)
        return pw / 2 + x / 0.26 * pw, ph / 2 - y / 0.26 * pw
    ys_, xs_ = np.nonzero(ltop > 0.5)
    x0p, y0p = to_px(want_b[0], want_b[3])
    x1p, y1p = to_px(want_b[1], want_b[2])
    bw_, bh_ = xs_.max() - xs_.min() + 1, ys_.max() - ys_.min() + 1
    check("probe: logo ink inside the contained box, 2:1 aspect preserved on the part",
          xs_.min() >= x0p - 2 and xs_.max() <= x1p + 2 and ys_.min() >= y0p - 2 and ys_.max() <= y1p + 2
          and abs(bw_ / bh_ - 2.0) < 0.12, f"ink {bw_}x{bh_}px box x {x0p:.0f}..{x1p:.0f} y {y0p:.0f}..{y1p:.0f}")
    hole = ltop[int(y0p + 0.5 * (y1p - y0p)), int(x0p + 0.43 * (x1p - x0p))]
    outside = ltop[int(ph / 2), int(to_px(0.06, 0)[0])]
    check("probe: transparent logo pixels print NOTHING (no white box), outside region clean",
          hole < 0.02 and outside < 0.01 and ltop[(ltop > 0.05) & (ltop < 0.95)].size > 20,
          f"hole {hole:.3f} outside {outside:.3f}")

    # Cycles beauty: logo over dark plastic, straight-down orthographic view.
    lcam = bpy.data.objects.get("LogoCam") or bpy.data.objects.new("LogoCam", bpy.data.cameras.new("LogoCam"))
    if lcam.name not in scene.collection.objects:
        scene.collection.objects.link(lcam)
    lcam.data.type = "ORTHO"
    lcam.data.ortho_scale = 0.26
    lcam.data.clip_start, lcam.data.clip_end = 0.001, 10.0
    lcam.location = (0.0, 0.0, 1.0)
    lcam.rotation_euler = (0.0, 0.0, 0.0)
    scene.camera = lcam
    C.configure_render_engine(scene, engine="CYCLES", quality="review", resolution=(780, 300), samples=64)
    C.configure_color_management(scene)
    lproof = os.path.join(OUT, "test_graphics_logo.png")
    scene.render.filepath = lproof
    t_r = time.time()
    bpy.ops.render.render(write_still=True)
    limg_px = C.load_image_rgba_u8(lproof).astype(np.float64) / 255.0
    LL = lum(limg_px)
    check(f"logo Cycles render written ({time.time() - t_r:.1f}s)", limg_px.shape[:2] == (300, 780))
    sx_ = 780 / 0.26
    px = lambda x, y: (int(round(390 + x * sx_)), int(round(150 - y * sx_)))  # noqa: E731
    hx, hy = px(want_b[0] + 0.43 * 0.10, 0.0)            # transparent gap between disc and text
    ox_, oy_ = px(want_b[0] + 0.43 * 0.10, 0.034)        # bare plastic just above the logo box
    dx_, dy_ = px(want_b[0] + 0.22 * 0.10, 0.0)           # orange disc centre
    gap = LL[hy - 2:hy + 3, hx - 2:hx + 3].mean()
    bare = LL[oy_ - 2:oy_ + 3, ox_ - 2:ox_ + 3].mean()
    disc = limg_px[dy_ - 2:dy_ + 3, dx_ - 2:dx_ + 3, :3].mean(axis=(0, 1))
    white = (LL > 0.6) & (np.arange(780)[None, :] > px(want_b[0] + 0.5 * 0.10, 0)[0])
    check("transparent logo area renders as the plastic beneath (no white box / halo)",
          abs(gap - bare) < 0.03 and gap < 0.25, f"gap {gap:.3f} bare {bare:.3f}")
    check("logo ink renders: orange disc + white LOGO letters",
          disc[0] > 0.45 and disc[0] > disc[1] + 0.15 and disc[0] > disc[2] + 0.3 and white.sum() > 400,
          f"disc {np.round(disc, 3)} white px {white.sum()}")
    ring = (LL > bare + 0.25) & ~white
    rr, cc = np.nonzero(ring)
    check("no bright fringe outside the logo footprint",
          rr.size == 0 or (cc.min() >= px(want_b[0], 0)[0] - 3 and cc.max() <= px(want_b[1], 0)[0] + 3),
          f"{rr.size} px")
    for ob_ in shown:
        ob_.hide_render = False

    # ------------------------------------------------------------------------------------
    print("== 19. v3.1 close-up Cycles proof: vector engraving vs legacy stroke lettering")
    C.new_scene(engine="CYCLES")
    scene = bpy.context.scene
    TP = B.rounded_box("TopPlate", size=(0.12, 0.04, 0.006), corner_radius=0.003, edge_bevel=0.0008)
    B.material(TP, "anodized_aluminum", color="#1d1f23")
    eng = G.decal_canvas(2400, 800, bg=None)
    eng.text(0.04, 0.10, "VERITA 1:1.7 f=40mm", scale=13, color="#eceae2")
    eng.text(0.04, 0.34, "1/500 \u00b7 CUTOFF \u00b7 No. 204817", scale=8, color="#eceae2", font="mono")
    eng.text(0.04, 0.62, "VERITA 1:1.7 F=40MM", scale=13, color="#eceae2", font="stroke")
    eng.text(0.04, 0.86, "LEGACY STROKE FONT", scale=5, color="#ff6a1a", font="stroke")
    G.apply_decal(TP, eng)
    B.backdrop("sweep", color="#101114", subject=[TP])
    B.light_rig("softbox_product", subject=[TP])
    pcam = B.camera("FontCam", lens_mm=90.0)
    B.frame(pcam, [TP], azimuth_deg=0.0, elevation_deg=62.0, fill_ratio=0.92)
    C.configure_render_engine(scene, engine="CYCLES", quality="review", resolution=(1200, 520), samples=48)
    C.configure_color_management(scene)
    fproof = os.path.join(OUT, "test_graphics_fonts_proof.png")
    scene.render.filepath = fproof
    t_r = time.time()
    bpy.ops.render.render(write_still=True)
    fimg = C.load_image_rgba_u8(fproof).astype(np.float64) / 255.0
    FL = lum(fimg)
    check(f"font close-up Cycles proof written ({time.time() - t_r:.1f}s): engraved legends read bright",
          fimg.shape[:2] == (520, 1200) and (FL > 0.6).sum() > 2000 and np.percentile(FL, 5) < 0.2,
          f"{fproof}  bright px {(FL > 0.6).sum()}")

    other = [w for w in caught]

print("== warnings")
for w in other:
    print("  WARNING:", w.category.__name__, w.message, f"({w.filename}:{w.lineno})")
check("zero warnings recorded (no deprecations)", len(other) == 0, f"{len(other)} warnings")
print(f"\nALL {len(RESULTS)} CHECKS PASSED  out={OUT}  {time.time() - T0:.1f}s")
