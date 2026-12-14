"""Live Blender 5.3.1 verification for blenduh.geometry (Tool 1).

Run:
  /Applications/Blender.app/Contents/MacOS/blender --background --factory-startup \
      --python-exit-code 3 --python tests/test_geometry.py -- [out_dir]

Every DeprecationWarning is promoted to an error and any other warning fails the run.
Exits non-zero (3) on the first failed check. Set BLENDUH_NO_RENDER=1 to skip the final
Cycles sanity render.
"""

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
OUT = os.path.abspath(argv[0]) if argv else tempfile.mkdtemp(prefix="blenduh_geometry_")
os.makedirs(OUT, exist_ok=True)

import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Matrix, Vector  # noqa: E402

RESULTS = []
T0 = time.time()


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


def topo(obj, evaluated=False):
    """Topology stats of the base (or evaluated) mesh."""
    if evaluated:
        dg = bpy.context.evaluated_depsgraph_get()
        ob = obj.evaluated_get(dg)
        me = ob.to_mesh()
    else:
        me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    if evaluated:
        obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh_clear()
    out = {
        "verts": len(bm.verts), "faces": len(bm.faces),
        "non_manifold": sum(1 for e in bm.edges if not e.is_manifold),
        "inconsistent": sum(1 for e in bm.edges if e.is_manifold and not e.is_contiguous),
        "loose": sum(1 for v in bm.verts if not v.link_edges),
        "max_valence": max((len(v.link_edges) for v in bm.verts), default=0),
        "min_area": min((f.calc_area() for f in bm.faces), default=0.0),
        "sharp_edges": sum(1 for e in bm.edges if not e.smooth),
    }
    out["closed"] = out["non_manifold"] == 0 and out["faces"] > 0
    out["volume"] = bm.calc_volume(signed=True) if out["closed"] else None
    bm.free()
    return out


def bounds(obj):
    return B.evaluated_world_bounds([obj])


def wpct(values, weights, q):
    order = np.argsort(values)
    v, w = values[order], weights[order]
    cw = np.cumsum(w)
    return float(v[np.searchsorted(cw, q * cw[-1])]) if len(v) else float("nan")


def uv_metrics(obj):
    """Jacobian UV analysis on the base mesh (research/05 §2): conformal K = smax/smin,
    symmetric area stretch, flipped / degenerate counts, bounds, max per-face U span."""
    me = obj.data
    uvl = me.uv_layers.get("UVMap")
    assert uvl is not None, f"{obj.name} has no 'UVMap' (layers: {[u.name for u in me.uv_layers]})"
    me.calc_loop_triangles()
    nt = len(me.loop_triangles)
    tv = np.empty(nt * 3, np.int64)
    tl = np.empty(nt * 3, np.int64)
    me.loop_triangles.foreach_get("vertices", tv)
    me.loop_triangles.foreach_get("loops", tl)
    co = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    uv = np.empty(len(me.loops) * 2)
    uvl.data.foreach_get("uv", uv)
    uv = uv.reshape(-1, 2)
    P, U = co[tv.reshape(-1, 3)], uv[tl.reshape(-1, 3)]
    E1, E2 = P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]
    d1, d2 = U[:, 1] - U[:, 0], U[:, 2] - U[:, 0]
    det = d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]
    A3 = 0.5 * np.linalg.norm(np.cross(E1, E2), axis=1)
    A2 = 0.5 * np.abs(det)
    real = A3 > 1e-14
    flipped = int(np.sum((det < -1e-16) & real))
    degenerate = int(np.sum((np.abs(det) <= 1e-16) & real))
    ok = real & (np.abs(det) > 1e-16)
    det_o, E1o, E2o, d1o, d2o = det[ok], E1[ok], E2[ok], d1[ok], d2[ok]
    Ju = (d2o[:, 1, None] * E1o - d1o[:, 1, None] * E2o) / det_o[:, None]
    Jv = (-d2o[:, 0, None] * E1o + d1o[:, 0, None] * E2o) / det_o[:, None]
    a, b, c = np.sum(Ju * Ju, 1), np.sum(Ju * Jv, 1), np.sum(Jv * Jv, 1)
    disc = np.sqrt(np.maximum((a - c) ** 2 + 4 * b * b, 0.0))
    smax = np.sqrt((a + c + disc) / 2)
    smin = np.sqrt(np.maximum((a + c - disc) / 2, 1e-30))
    K = smax / smin
    w = A3[ok]
    r = (A2[ok] / A2[ok].sum()) / (w / w.sum())
    sym = np.maximum(r, 1.0 / np.maximum(r, 1e-12))
    spans = []
    for p in me.polygons:
        us = [uv[li, 0] for li in p.loop_indices]
        spans.append(max(us) - min(us))
    return {"flipped": flipped, "degenerate": degenerate, "tris": nt,
            "K_med": wpct(K, w, 0.5), "K_p95": wpct(K, w, 0.95),
            "area_p95": wpct(sym, w, 0.95), "umin": float(uv[:, 0].min()), "umax": float(uv[:, 0].max()),
            "vmin": float(uv[:, 1].min()), "vmax": float(uv[:, 1].max()), "max_face_uspan": max(spans),
            "active": me.uv_layers.active.name, "render": [u.name for u in me.uv_layers if u.active_render]}


def uv_ok(label, obj, k_med, k_p95, area_p95, unit_square=False, strip_u=False):
    m = uv_metrics(obj)
    detail = (f"flip={m['flipped']} deg={m['degenerate']} Kmed={m['K_med']:.3f} Kp95={m['K_p95']:.3f} "
              f"Ap95={m['area_p95']:.3f} u=[{m['umin']:.3f},{m['umax']:.3f}] v=[{m['vmin']:.3f},{m['vmax']:.3f}]")
    check(f"{label}: 'UVMap' active+render, blenduh_uv_authored",
          m["active"] == "UVMap" and m["render"] == ["UVMap"] and len(obj.data.uv_layers) == 1
          and obj.get("blenduh_uv_authored") is True)
    check(f"{label}: zero flipped / degenerate UV faces", m["flipped"] == 0 and m["degenerate"] == 0, detail)
    check(f"{label}: UV aspect K median <= {k_med}, p95 <= {k_p95}", m["K_med"] <= k_med and m["K_p95"] <= k_p95, detail)
    check(f"{label}: UV area stretch p95 <= {area_p95}", m["area_p95"] <= area_p95, detail)
    check(f"{label}: no seam smear (every face spans < 0.5 in U)", m["max_face_uspan"] < 0.5,
          f"max span {m['max_face_uspan']:.3f}")
    if unit_square:
        check(f"{label}: UVs packed inside [0,1]^2", m["umin"] >= -1e-6 and m["vmin"] >= -1e-6
              and m["umax"] <= 1 + 1e-6 and m["vmax"] <= 1 + 1e-6, detail)
    if strip_u:
        check(f"{label}: strip wraps exactly u = 0..1", abs(m["umin"]) < 1e-6 and abs(m["umax"] - 1.0) < 1e-6, detail)
    return m


def uv_physical_scale(obj, ring_size=None):
    """Per wrap-strip face edge: UV length per metre / the object's ONE global uv_units_per_m.

    Returns ``(su, sv, su_by_z)``: ring-direction ratios (``du / circumference``), meridian
    ratios (``dv / meridian arc``) and ring ratios keyed by ring height (bands). Every ratio is
    1.0 when a UV square is the same physical size everywhere. Near-flat cap rows (planar
    islands) are skipped. Lathe edges are classified geometrically (ring = same z and radius,
    meridian = same azimuth); loft edges by vertex index (``ring_size`` points per ring).
    """
    me = obj.data
    uvl = me.uv_layers.active.data
    k = float(obj["blenduh_params"]["uv_units_per_m"])
    su, sv, by_z = [], [], {}
    for p in me.polygons:
        if p.loop_total != 4 or (ring_size is None and abs(p.normal.z) >= 0.8):
            continue
        for li in range(4):
            l0, l1 = p.loop_start + li, p.loop_start + (li + 1) % 4
            ia, ib = me.loops[l0].vertex_index, me.loops[l1].vertex_index
            a, b = me.vertices[ia].co, me.vertices[ib].co
            d3 = (b - a).length
            if d3 < 1e-9:
                continue
            r = (uvl[l1].uv - uvl[l0].uv).length / k / d3
            ra, rb = a.xy.length, b.xy.length
            if ring_size is not None:
                if ia >= ring_size * obj["blenduh_params"]["rings"] or ib >= ring_size * obj["blenduh_params"]["rings"]:
                    continue  # cap interior vertices
                if ia // ring_size == ib // ring_size:
                    su.append(r)
                    by_z.setdefault(ia // ring_size, []).append(r)
                elif ia % ring_size == ib % ring_size:
                    sv.append(r)
            elif abs(a.z - b.z) < 1e-7 and abs(ra - rb) < 1e-7:
                su.append(r)
                by_z.setdefault(round(0.5 * (a.z + b.z), 5), []).append(r)
            elif ra > 1e-9 and rb > 1e-9 and a.xy.normalized().dot(b.xy.normalized()) > 1.0 - 1e-9:
                sv.append(r)
    return np.array(su), np.array(sv), by_z


def scale_ok(label, obj, ring_tol, merid_tol, n_bands_min=1, ring_size=None):
    su, sv, by_z = uv_physical_scale(obj, ring_size)
    bands = obj["blenduh_params"]["uv_bands"]
    ring_med = np.array([np.median(v) for v in by_z.values()])
    steps = np.abs(np.diff(np.log(ring_med[np.argsort(list(by_z))]))) if len(ring_med) > 1 else np.zeros(1)
    detail = (f"bands={bands} ring du/C in [{su.min():.3f},{su.max():.3f}] merid dv/s in "
              f"[{sv.min():.3f},{sv.max():.3f}] max ring-to-ring step {np.exp(steps.max()):.3f}")
    check(f"{label}: ONE global metres-per-UV scale on every band (du/C ~ dv/s ~ 1)",
          su.size > 0 and sv.size > 0 and bands >= n_bands_min
          and np.abs(np.log(su)).max() <= math.log(ring_tol) and np.abs(np.log(sv)).max() <= math.log(merid_tol),
          detail)
    check(f"{label}: no visible square-size jump between bands (ring-to-ring step <= 1.21)",
          np.exp(steps.max()) <= 1.21 + 1e-3, detail)
    return su, sv


def codes(verdict, level="fails"):
    return sorted({i["code"] for i in verdict[level]})


with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    warnings.simplefilter("error", DeprecationWarning)

    import blenduh as B
    from blenduh import geometry as G

    print("== 0. API surface")
    for verb in G.__all__:
        check(f"B.{verb} exported", callable(getattr(B, verb, None)))
    check("create_beveled_box is rounded_box alias", B.create_beveled_box is B.rounded_box)
    B.new_scene(engine="CYCLES", seed=11)

    # ------------------------------------------------------------------ rounded_box
    print("== 1. rounded_box")
    box = B.rounded_box("Box", size=(0.4, 0.3, 0.2), edge_bevel=0.01, bevel_segments=4)
    t = topo(box)
    lo, hi = bounds(box)
    check("box closed manifold, consistent, outward", t["closed"] and t["inconsistent"] == 0 and t["volume"] > 0, str(t))
    check("box origin=bottom rests on z=0", abs(lo.z) < 2e-6 and abs(hi.z - 0.2) < 2e-6, f"{lo.z} {hi.z}")
    check("box exact XY size, centred", (hi - lo - Vector((0.4, 0.3, 0.2))).length < 1e-6 and abs(lo.x + 0.2) < 2e-6)
    vol_expected = 0.4 * 0.3 * 0.2
    check("box volume ~ size product minus fillets", 0.97 * vol_expected < t["volume"] < vol_expected, f"{t['volume']:.6f}")
    check("box zero-area faces none", t["min_area"] > 1e-12, f"{t['min_area']:.3e}")
    wn = [m for m in box.modifiers if m.type == "WEIGHTED_NORMAL"]
    check("box WeightedNormal keep_sharp + face influence",
          len(wn) == 1 and wn[0].keep_sharp and wn[0].use_face_influence and wn[0].mode == "FACE_AREA")
    check("box object scale is (1,1,1)", tuple(box.scale) == (1.0, 1.0, 1.0))
    uv_ok("rounded_box", box, 1.05, 1.25, 1.35, unit_square=True)
    n_obj, n_me = len(bpy.data.objects), len(bpy.data.meshes)
    box = B.rounded_box("Box", size=(0.4, 0.3, 0.2), edge_bevel=0.01, bevel_segments=4)
    check("rounded_box rerun idempotent (no .001)", len(bpy.data.objects) == n_obj and len(bpy.data.meshes) == n_me
          and box.name == "Box" and box.data.name == "Box" and "Box.001" not in bpy.data.objects)
    pill = B.rounded_box("Pill", size=(0.3, 0.2, 0.05), corner_radius=0.04, edge_bevel=0.006, origin="center")
    t = topo(pill)
    lo, hi = bounds(pill)
    check("corner_radius + edge_bevel: closed, outward", t["closed"] and t["inconsistent"] == 0 and t["volume"] > 0, str(t))
    check("origin=center centres Z", abs(lo.z + 0.025) < 2e-6 and abs(hi.z - 0.025) < 2e-6)
    check("rounded corner XY extents exact", abs((hi.x - lo.x) - 0.3) < 1e-6 and abs((hi.y - lo.y) - 0.2) < 1e-6)
    corner_r = min(math.hypot(v.co.x, v.co.y) for v in pill.data.vertices if v.co.x > 0.1 and v.co.y > 0.05
                   and abs(v.co.z) < 0.02)
    check("vertical corner is rounded (corner pulled in from the sharp corner)",
          math.hypot(0.15, 0.1) - corner_r > 0.01, f"{corner_r:.4f}")
    uv_ok("rounded_box(corner)", pill, 1.05, 1.25, 1.35, unit_square=True)
    razor = B.rounded_box("RazorBox", size=(0.2, 0.2, 0.2), edge_bevel=0.0)
    t = topo(razor)
    check("edge_bevel=0 -> plain 8-vert box with sharp edges", t["verts"] == 8 and t["faces"] == 6 and t["sharp_edges"] == 12)

    # ------------------------------------------------------------------ chamfered_cylinder
    print("== 2. chamfered_cylinder")
    cyl = B.chamfered_cylinder("Cyl", radius=0.05, depth=0.12, segments=48, bevel_width=0.004, bevel_segments=3)
    t = topo(cyl)
    lo, hi = bounds(cyl)
    check("cylinder closed manifold, outward", t["closed"] and t["inconsistent"] == 0 and t["volume"] > 0, str(t))
    check("cylinder grid caps: max valence <= 4 (no 48-pole)", t["max_valence"] <= 4, str(t["max_valence"]))
    check("cylinder rests on z=0 with exact height & radius",
          abs(lo.z) < 2e-6 and abs(hi.z - 0.12) < 2e-6 and abs(hi.x - 0.05) < 1e-6)
    vc = math.pi * 0.05 ** 2 * 0.12
    check("cylinder volume ~ pi r^2 h (minus fillets, polygonal)", 0.97 * vc < t["volume"] < vc, f"{t['volume']:.6e} vs {vc:.6e}")
    uv_ok("chamfered_cylinder", cyl, 1.03, 1.15, 1.25, strip_u=False)
    m = uv_metrics(cyl)
    check("cylinder strip spans u = 0..1", abs(m["umin"]) < 1e-6 and abs(m["umax"] - 1) < 1e-6, f"{m['umin']} {m['umax']}")
    knob = B.chamfered_cylinder("Knob", radius=0.02, depth=0.025, segments=48, bevel_width=0.0015,
                                bevel_segments=3, knurl=36, knurl_depth=0.0006)
    t = topo(knob)
    check("knurled knob closed manifold, outward", t["closed"] and t["inconsistent"] == 0 and t["volume"] > 0, str(t))
    co = np.array([v.co[:] for v in knob.data.vertices])
    mid = co[np.abs(co[:, 2] - 0.0125) < 0.002]
    rho = np.hypot(mid[:, 0], mid[:, 1])
    check("diamond knurl grooves ~knurl_depth deep, ridges at full radius",
          abs(rho.max() - 0.02) < 1e-6 and abs((rho.max() - rho.min()) - 0.0006) < 1.5e-4,
          f"rho {rho.min():.5f}..{rho.max():.5f}")
    check("knurl segments rounded to 4*knurl", knob["blenduh_params"]["segments"] == 144)
    uv_ok("knurled cylinder", knob, 1.1, 1.4, 1.5)
    sk = B.chamfered_cylinder("KnobStraight", radius=0.02, depth=0.02, knurl=24, knurl_style="STRAIGHT",
                              origin="center")
    t = topo(sk)
    lo, hi = bounds(sk)
    check("straight knurl closed + origin=center", t["closed"] and t["volume"] > 0 and abs(lo.z + 0.01) < 2e-6)
    check("bad knurl_style raises", raises(ValueError, B.chamfered_cylinder, "Bad", knurl=4, knurl_style="X") is not None)
    B.chamfered_cylinder("Bad", knurl=0)
    sharp_cyl = B.chamfered_cylinder("SharpCyl", radius=0.03, depth=0.05, bevel_width=0.0)
    t = topo(sharp_cyl)
    check("bevel_width=0 cylinder: closed with sharp rims", t["closed"] and t["sharp_edges"] == 2 * 48, str(t["sharp_edges"]))

    # ------------------------------------------------------------------ lathe
    print("== 3. lathe")
    pitcher_profile = [(0.0, 0.0), (0.052, 0.0), (0.060, 0.004), (0.068, 0.030), (0.071, 0.080),
                       (0.064, 0.135), (0.054, 0.175), (0.056, 0.200), (0.063, 0.215)]
    body = B.lathe("PitcherBody", pitcher_profile, segments=64, samples_per_seg=8, sharp_indices=(1,),
                   corner_bevel=0.003, thickness=0.004)
    t = topo(body)
    lo, hi = bounds(body)
    check("pitcher: watertight closed manifold, outward normals",
          t["closed"] and t["inconsistent"] == 0 and t["loose"] == 0 and t["volume"] > 0, str(t))
    check("pitcher: zero high-valence poles (grid caps)", t["max_valence"] <= 4, str(t["max_valence"]))
    check("pitcher: zero-area faces none", t["min_area"] > 1e-12, f"{t['min_area']:.3e}")
    check("pitcher: rests on z=0, rim lip above 0.215", abs(lo.z) < 2e-6 and 0.215 < hi.z < 0.222, f"{lo.z} {hi.z}")
    co = np.array([v.co[:] for v in body.data.vertices])
    band = co[np.abs(co[:, 2] - 0.08) < 0.004]
    rho = np.hypot(band[:, 0], band[:, 1])
    wall = rho.max() - rho.min()
    check("pitcher: wall thickness ~ 4 mm at the belly", abs(wall - 0.004) < 0.0008, f"{wall * 1000:.2f} mm")
    floor = co[(np.hypot(co[:, 0], co[:, 1]) < 0.01)]
    check("pitcher: solid floor (outer z=0, inner z~4 mm)",
          abs(floor[:, 2].min()) < 2e-6 and abs(floor[:, 2].max() - 0.004) < 3e-4, f"{floor[:, 2].max():.5f}")
    shell_vol = t["volume"]
    check("pitcher: wall volume plausible (thin shell)", 1e-4 < shell_vol < 6e-4, f"{shell_vol:.3e}")
    m = uv_ok("lathe pitcher", body, 1.2, 1.6, 1.7, strip_u=True)
    scale_ok("lathe pitcher", body, 1.105, 1.005, n_bands_min=2)
    body2 = B.lathe("PitcherBody", pitcher_profile, segments=64, samples_per_seg=8, sharp_indices=(1,),
                    corner_bevel=0.003, thickness=0.004)
    check("lathe rerun idempotent", body2.name == "PitcherBody" and "PitcherBody.001" not in bpy.data.objects
          and "PitcherBody.001" not in bpy.data.meshes)
    vase = B.lathe("Vase", [(0.0, 0.0), (0.04, 0.0), (0.05, 0.05), (0.03, 0.12), (0.035, 0.16)],
                   interpolate="LINEAR", sharp_indices=(1, 3), cap_bottom=True, cap_top=False)
    t = topo(vase)
    check("open vase (thickness 0): only the rim is open", t["non_manifold"] == 64 and t["inconsistent"] == 0, str(t))
    check("LINEAR + sharp_indices -> crisp sharp rings", t["sharp_edges"] == 2 * 64, str(t["sharp_edges"]))
    uv_ok("lathe open vase", vase, 1.3, 1.8, 1.9, strip_u=True)
    scale_ok("lathe open vase", vase, 1.105, 1.005, n_bands_min=3)
    sphere_prof = [(0.05 * math.sin(a), -0.05 * math.cos(a) + 0.05) for a in np.linspace(0, math.pi, 9)]
    ball = B.lathe("Ball", sphere_prof, segments=32)
    t = topo(ball)
    check("closed ball: two grid pole caps, closed, max valence 4",
          t["closed"] and t["volume"] > 0 and t["max_valence"] <= 4, str(t))
    vb = 4 / 3 * math.pi * 0.05 ** 3
    check("ball volume ~ 4/3 pi r^3", 0.95 * vb < t["volume"] < 1.01 * vb, f"{t['volume']:.4e} vs {vb:.4e}")
    uv_ok("lathe ball", ball, 1.25, 1.6, 2.2)
    fan = B.lathe("FanBall", sphere_prof, segments=30)
    t = topo(fan)
    check("segments % 4 != 0 -> single welded pole vertex (closed, no stacking)",
          t["closed"] and t["volume"] > 0 and t["verts"] == fan["blenduh_params"]["rings"] * 30 + 2, str(t))
    rev = B.lathe("Reversed", [(0.035, 0.16), (0.03, 0.12), (0.05, 0.05), (0.04, 0.0), (0.0, 0.0)])
    t = topo(rev)
    check("profile listed top->bottom still gets outward normals", t["inconsistent"] == 0)
    me = rev.data
    me.calc_loop_triangles()
    p = me.polygons[len(me.polygons) // 2]
    check("reversed profile: mid face normal points away from axis",
          Vector(p.normal).dot(Vector((p.center.x, p.center.y, 0)).normalized()) > 0.5)
    check("thickness with both ends on axis raises", raises(ValueError, B.lathe, "Bad", sphere_prof, thickness=0.01) is not None)
    tube = B.lathe("Tube", [(0.03, 0.0), (0.03, 0.1)], thickness=0.003, samples_per_seg=4)
    t = topo(tube)
    check("open tube + thickness -> lipped closed torus-like wall", t["closed"] and t["volume"] > 0, str(t))
    vt = math.pi * (0.03 ** 2 - 0.027 ** 2) * 0.1
    check("tube wall volume ~ annulus x height", 0.9 * vt < t["volume"] < 1.1 * vt, f"{t['volume']:.3e} vs {vt:.3e}")

    # ------------------------------------------------------------------ loft
    print("== 4. loft")
    rings = []  # elliptical cross-sections perpendicular to a gently bent spine (arc R=0.4 m)
    for i in range(12):
        s = i / 11
        al = 0.55 * s
        ctr = np.array([0.4 * (1 - math.cos(al)), 0.0, 0.4 * math.sin(al)])
        nrm, bin_ = np.array([math.cos(al), 0.0, -math.sin(al)]), np.array([0.0, 1.0, 0.0])
        a, b2 = 0.03 + 0.012 * math.sin(math.pi * s), 0.02
        rings.append([tuple(ctr + a * math.cos(th) * nrm + b2 * math.sin(th) * bin_)
                      for th in np.linspace(0, 2 * math.pi, 16, endpoint=False)])
    lf = B.loft("Loft", rings, cap_ends=True)
    t = topo(lf)
    check("loft capped: closed manifold, outward", t["closed"] and t["inconsistent"] == 0 and t["volume"] > 0, str(t))
    uv_ok("loft", lf, 1.1, 1.35, 1.5)
    scale_ok("loft", lf, 1.105, 1.12, ring_size=16)  # v = MEAN ring spacing: bend spreads it per edge
    lf_rev = B.loft("LoftCW", [r[::-1] for r in rings], cap_ends=True)
    t2 = topo(lf_rev)
    check("CW rings are reversed -> outward volume", t2["volume"] > 0 and abs(t2["volume"] - t["volume"]) < 2e-6)
    torus = [[((0.1 + 0.02 * math.cos(p)) * math.cos(th), (0.1 + 0.02 * math.cos(p)) * math.sin(th), 0.02 * math.sin(p))
              for p in np.linspace(0, 2 * math.pi, 12, endpoint=False)] for th in np.linspace(0, 2 * math.pi, 24, endpoint=False)]
    tor = B.loft("Torus", torus, cyclic_v=True, subdiv_levels=1)
    t = topo(tor)
    check("cyclic_u + cyclic_v torus: closed, outward", t["closed"] and t["volume"] > 0, str(t))
    check("subdiv_levels adds SUBSURF", tor.modifiers[0].type == "SUBSURF" and tor.modifiers[0].levels == 1)
    uv_ok("loft torus", tor, 1.3, 1.6, 1.8)
    sheet = B.loft("Sheet", [[(x, 0, 0) for x in np.linspace(0, 0.1, 5)], [(x, 0.05, 0.01) for x in np.linspace(0, 0.1, 5)]],
                   cyclic_u=False)
    check("open loft sheet keeps boundary", topo(sheet)["faces"] == 4)

    # ------------------------------------------------------------------ extrude_profile
    print("== 5. extrude_profile")
    L_shape = [(0, 0), (0.1, 0), (0.1, 0.03), (0.03, 0.03), (0.03, 0.08), (0, 0.08)]
    ex = B.extrude_profile("LBracket", L_shape, depth=0.02, bevel_width=0.003, bevel_segments=3)
    t = topo(ex)
    lo, hi = bounds(ex)
    check("L extrude closed manifold, outward", t["closed"] and t["inconsistent"] == 0 and t["volume"] > 0, str(t))
    area = 0.1 * 0.03 + 0.03 * 0.05
    check("L extrude volume ~ area x depth", 0.93 * area * 0.02 < t["volume"] < area * 0.02, f"{t['volume']:.3e}")
    check("L extrude bounds exact", abs(lo.z) < 2e-6 and abs(hi.z - 0.02) < 2e-6 and abs(hi.x - lo.x - 0.1) < 1e-6
          and abs(hi.y - lo.y - 0.08) < 1e-6)
    uv_ok("extrude_profile", ex, 1.05, 1.3, 1.45, unit_square=True)
    star = [((0.05 if k % 2 == 0 else 0.022) * math.cos(math.pi * k / 5), (0.05 if k % 2 == 0 else 0.022) * math.sin(math.pi * k / 5))
            for k in range(10)][::-1]
    st = B.extrude_profile("Star", star, depth=0.01, bevel_width=0.0015, origin="center")
    t = topo(st)
    check("concave CW star extrude: closed, outward, centred", t["closed"] and t["volume"] > 0
          and abs(bounds(st)[0].z + 0.005) < 2e-6, str(t))
    sharp_ex = B.extrude_profile("FlatPlate", [(0, 0), (0.1, 0), (0.1, 0.1), (0, 0.1)], depth=0.01, bevel_width=0)
    check("bevel_width=0 extrude marks sharp rims", topo(sharp_ex)["sharp_edges"] == 12)

    # ------------------------------------------------------------------ pipe
    print("== 6. pipe")
    handle_pts = [(0.066, 0, 0.165), (0.095, 0, 0.170), (0.118, 0, 0.140), (0.115, 0, 0.085), (0.068, 0, 0.055)]
    handle = B.pipe("Handle", handle_pts, radius=0.007, profile_segments=24, smooth_substeps=10)
    t = topo(handle)
    check("pipe capped: closed manifold, outward, max valence 4",
          t["closed"] and t["inconsistent"] == 0 and t["volume"] > 0 and t["max_valence"] <= 4, str(t))
    m = uv_ok("pipe", handle, 1.1, 1.3, 1.5, strip_u=True)
    co = np.array([v.co[:] for v in handle.data.vertices])
    d_start = np.linalg.norm(co - np.array(handle_pts[0]), axis=1).min()
    check("pipe ends reach the path endpoints (rounded cap)", d_start < 0.004, f"{d_start:.4f}")
    L = handle["blenduh_params"]["length"]
    vt = math.pi * 0.007 ** 2 * L
    check("pipe volume ~ pi r^2 L", 0.85 * vt < t["volume"] < 1.05 * vt, f"{t['volume']:.3e} vs {vt:.3e}")
    # twist: Bishop frames keep consecutive rings' vertex 0 aligned (small rotation per ring)
    M = 24
    rings_co = co[: (len(co) // M) * M].reshape(-1, M, 3)[:handle["blenduh_params"]["rings"]]
    cen = rings_co.mean(axis=1)
    radial = rings_co[:, 0] - cen
    radial /= np.linalg.norm(radial, axis=1, keepdims=True)
    tw = np.degrees(np.arccos(np.clip(np.sum(radial[1:] * radial[:-1], axis=1), -1, 1)))
    check("pipe has no frame flips (max per-ring seam rotation < 20 deg)", tw.max() < 20.0, f"{tw.max():.2f} deg")
    spiral = [(0.05 * math.cos(a), 0.05 * math.sin(a), 0.02 * a) for a in np.linspace(0, 4 * math.pi, 13)]
    sp = B.pipe("Spiral", spiral, radius=0.006, profile_segments=16, cap_ends=False)
    t = topo(sp)
    check("open spiral pipe: only the two end rings are boundary", t["non_manifold"] == 32 and t["inconsistent"] == 0, str(t))
    uv_ok("spiral pipe", sp, 1.1, 1.35, 1.5, strip_u=True)
    vert = B.pipe("VertPipe", [(0, 0, 0), (0, 0, 0.1), (0.05, 0, 0.15)], radius=0.005, profile_segments=12)
    check("vertical-tangent pipe + ngon caps (12 segs) closed", topo(vert)["closed"] and topo(vert)["volume"] > 0)

    # ------------------------------------------------------------------ emboss_text
    print("== 7. emboss_text")
    label = B.emboss_text("Label", "BLENDUH 5.3", size=0.012, extrude=0.0006, bevel=0.0001)
    t = topo(label)
    lo, hi = bounds(label)
    check("text mesh welded: closed manifold, outward", t["closed"] and t["inconsistent"] == 0 and t["volume"] > 0, str(t))
    check("text rests on z=0 with relief height == extrude", abs(lo.z) < 2e-6 and abs(hi.z - 0.0006) < 2e-5, f"{hi.z:.6f}")
    check("text centred in XY", abs(lo.x + hi.x) < 0.002 and abs(lo.y + hi.y) < 0.004, f"{lo} {hi}")
    mt = uv_metrics(label)
    check("text has 'UVMap', zero flipped UVs, packed", mt["flipped"] == 0 and mt["active"] == "UVMap"
          and mt["umin"] >= -1e-6 and mt["umax"] <= 1 + 1e-6, str(mt["flipped"]))
    check("text rerun idempotent", B.emboss_text("Label", "BLENDUH 5.3").name == "Label"
          and "Label.001" not in bpy.data.objects and "Label_text" not in bpy.data.curves)
    font = B.emboss_text("LabelFont", "ABC", to_mesh=False)
    check("to_mesh=False keeps a FONT object", font.type == "FONT")

    # ------------------------------------------------------------------ add_edge_bevel_and_weighted_normals
    print("== 8. add_edge_bevel_and_weighted_normals")
    raw = bpy.data.meshes.new("RawCube")
    bmr = bmesh.new()
    bmesh.ops.create_cube(bmr, size=0.1)
    bmr.to_mesh(raw)
    bmr.free()
    rc = bpy.data.objects.new("RawCube", raw)
    B.link_to_collection(rc, "HERO")
    rc.scale = (1.0, 2.0, 1.0)
    rc.location = (2, 0, 0.1)
    B.add_edge_bevel_and_weighted_normals(rc, width=0.004, segments=3)
    B.add_edge_bevel_and_weighted_normals(rc, width=0.004, segments=3)
    types = [m.type for m in rc.modifiers]
    check("bevel stack idempotent & ordered (BEVEL -> WEIGHTED_NORMAL)", types == ["BEVEL", "WEIGHTED_NORMAL"], str(types))
    bev = rc.modifiers["BlenduhBevel"]
    check("bevel settings (arc miter, FSTR_AFFECTED, angle 30)", bev.miter_outer == "MITER_ARC"
          and bev.face_strength_mode == "FSTR_AFFECTED" and abs(math.degrees(bev.angle_limit) - 30) < 1e-4)
    check("scale applied before bevel", tuple(rc.scale) == (1.0, 1.0, 1.0) and abs(bounds(rc)[1].y - bounds(rc)[0].y - 0.2) < 1e-6)
    v = B.audit_geometry([rc])
    check("beveled raw cube passes razor & primitive checks",
          not {"GEO_RAZOR_EDGES", "GEO_PRIMITIVE_CUBE"} & set(codes(v)) and not codes(v, "warns"), str(v["fails"] + v["warns"]))

    # ------------------------------------------------------------------ array
    print("== 9. array")
    B.new_scene(engine="CYCLES", seed=12)
    bolt = B.chamfered_cylinder("Bolt", radius=0.005, depth=0.01, bevel_width=0.001)
    arr = B.array(bolt, count=4, step=(0.03, 0.0, 0.0))
    check("linear array names", [o.name for o in arr] == ["Bolt", "Bolt_01", "Bolt_02", "Bolt_03"])
    check("linear array positions", all((o.matrix_world.translation - Vector((0.03 * i, 0, 0))).length < 2e-6
                                        for i, o in enumerate(arr)))
    check("clones share mesh data + keep modifiers", all(o.data == bolt.data and len(o.modifiers) == len(bolt.modifiers) for o in arr))
    arr = B.array(bolt, count=2, step=(0.03, 0.0, 0.0))
    check("array rerun with fewer elements removes stale clones",
          [o.name for o in arr] == ["Bolt", "Bolt_01"] and "Bolt_02" not in bpy.data.objects and "Bolt_03" not in bpy.data.objects)
    nut = B.rounded_box("Nut", size=(0.01, 0.01, 0.005), edge_bevel=0.001)
    ring_ = B.array(nut, count=6, radial_axis="Z", radial_radius=0.05, center=(0, 0, 0))
    radii = [o.matrix_world.translation.length for o in ring_]
    angs = sorted(round(math.degrees(math.atan2(o.matrix_world.translation.y, o.matrix_world.translation.x)) % 360, 4) for o in ring_)
    check("radial array: 6 on r=0.05 every 60 deg", all(abs(r - 0.05) < 2e-6 for r in radii)
          and np.allclose(angs, [0, 60, 120, 180, 240, 300], atol=1e-4), f"{angs}")
    check("radial clones rotated to face outward", abs(math.degrees(ring_[1].matrix_world.to_euler().z) - 60) < 1e-4)
    ring2 = B.array(nut, count=6, radial_axis="Z", radial_radius=0.05, center=(0, 0, 0))
    check("radial rerun with center is stable", (ring2[0].matrix_world.translation - Vector((0.05, 0, 0))).length < 2e-6)

    # ------------------------------------------------------------------ place
    print("== 10. place")
    B.new_scene(engine="CYCLES", seed=13)
    base = B.rounded_box("Base", size=(0.3, 0.2, 0.05), edge_bevel=0.004)
    base.location = (0.4, 0.1, 0.3)
    r = B.place(base, on="ground")
    lo, hi = bounds(base)
    check("place on ground: min_z == 0, XY unchanged", abs(lo.z) < 2e-6 and abs(base.location.x - 0.4) < 2e-6, str(r["delta"]))
    k = B.chamfered_cylinder("TopKnob", radius=0.02, depth=0.03, bevel_width=0.002, origin="center")
    k.location = (-1, -1, -1)
    B.place(k, on=base, at=(0.05, -0.02), gap=0.0)
    klo, khi = bounds(k)
    check("place on object: min_z == other.max_z", abs(klo.z - hi.z) < 2e-6, f"{klo.z} {hi.z}")
    kc = (klo + khi) / 2
    check("place on object: XY centred + at offset", abs(kc.x - 0.45) < 2e-6 and abs(kc.y - 0.08) < 2e-6, f"{kc}")
    B.place(k, on=base, gap=0.001)
    check("place gap respected", abs(bounds(k)[0].z - hi.z - 0.001) < 2e-6)
    side = B.rounded_box("SideBox", size=(0.1, 0.1, 0.1), edge_bevel=0.004)
    side.location = (5, 5, 5)
    B.place(side, on="ground", against=(base, "+X"), gap=0.002)
    slo, shi = bounds(side)
    check("against +X: flush with gap, Y centred, on ground", abs(slo.x - hi.x - 0.002) < 2e-6
          and abs((slo.y + shi.y) / 2 - (lo.y + hi.y) / 2) < 2e-6 and abs(slo.z) < 2e-6,
          f"side {tuple(slo)} {tuple(shi)} base {tuple(lo)} {tuple(hi)}")
    B.place(side, against=(base, "-Y"))
    slo, shi = bounds(side)
    check("against -Y: side.max_y == base.min_y", abs(shi.y - lo.y) < 2e-6)
    check("bad side raises", raises(ValueError, B.place, side, against=(base, "+Q")) is not None)

    print("== 10b. place at= / world=")
    import inspect
    sig = inspect.signature(B.place).parameters
    check("place signature: at=None, world=None defaults", sig["at"].default is None and sig["world"].default is None)
    shard = B.rounded_box("Shard", size=(0.06, 0.04, 0.02), edge_bevel=0.002)
    shard.location = (0.7, -0.6, 0.25)
    B.place(shard, on="ground")
    s_lo, s_hi = bounds(shard)
    sc_ = (s_lo + s_hi) / 2
    check("place(on='ground'): keeps XY, rests min_z == 0", abs(sc_.x - 0.7) < 2e-6 and abs(sc_.y + 0.6) < 2e-6
          and abs(s_lo.z) < 2e-6, f"{tuple(sc_)} z0 {s_lo.z}")
    B.place(shard, on="ground", at=(0.2, -0.1))
    s_lo, s_hi = bounds(shard)
    sc_ = (s_lo + s_hi) / 2
    check("place(on='ground', at=(0.2, -0.1)): XY centre moves there", abs(sc_.x - 0.2) < 2e-6
          and abs(sc_.y + 0.1) < 2e-6 and abs(s_lo.z) < 2e-6, f"{tuple(sc_)} z0 {s_lo.z}")
    B.place(shard, on="ground", at=(-0.3, 0.15), gap=0.01)
    s_lo, s_hi = bounds(shard)
    sc_ = (s_lo + s_hi) / 2
    check("place(on='ground', at=..., gap=0.01): XY + gap", abs(sc_.x + 0.3) < 2e-6 and abs(sc_.y - 0.15) < 2e-6
          and abs(s_lo.z - 0.01) < 2e-6, f"{tuple(sc_)} z0 {s_lo.z}")
    shard2 = B.rounded_box("Shard2", size=(0.05, 0.05, 0.02), edge_bevel=0.002)
    shard2.location = (1.0, 1.0, 1.0)
    B.place(shard2, at=(0.25, 0.3))
    s2lo, s2hi = bounds(shard2)
    check("place(at=...) with on=None goes to ground XY", abs((s2lo.x + s2hi.x) / 2 - 0.25) < 2e-6
          and abs((s2lo.y + s2hi.y) / 2 - 0.3) < 2e-6 and abs(s2lo.z) < 2e-6)
    check("two ground at= placements no longer stack at the origin", (sc_ - (s2lo + s2hi) / 2).length > 0.1)
    # Off-origin, asymmetric object: XY centre comes from evaluated bounds, not the origin.
    lop = B.rounded_box("Lopsided", size=(0.08, 0.04, 0.03), edge_bevel=0.002)
    lop.data.transform(Matrix.Translation((0.1, 0.0, 0.0)))
    lop.location = (0.0, 0.0, 0.5)
    B.place(lop, on="ground", at=(0.2, -0.1))
    llo, lhi = bounds(lop)
    check("ground at= uses evaluated bounds centre (offset mesh)", abs((llo.x + lhi.x) / 2 - 0.2) < 2e-6
          and abs((llo.y + lhi.y) / 2 + 0.1) < 2e-6 and abs(lop.location.x - 0.1) < 2e-6, f"loc {tuple(lop.location)}")
    body = B.rounded_box("PlaceBody", size=(0.2, 0.12, 0.05), edge_bevel=0.003)
    body.location = (0.5, 0.4, 0.0)
    B.place(body, on="ground")
    b_lo, b_hi = bounds(body)
    bc = (b_lo + b_hi) / 2
    nub = B.chamfered_cylinder("Nub", radius=0.01, depth=0.01, bevel_width=0.001, origin="center")
    nub.location = (-2, -2, -2)
    B.place(nub, on=body, at=(0.05, 0.0))
    n_lo, n_hi = bounds(nub)
    nc = (n_lo + n_hi) / 2
    check("place(on=body, at=(0.05, 0)): relative to body centre", abs(nc.x - (bc.x + 0.05)) < 2e-6
          and abs(nc.y - bc.y) < 2e-6 and abs(n_lo.z - b_hi.z) < 2e-6, f"{tuple(nc)} body {tuple(bc)}")
    B.place(nub, on=body, world=(0.05, 0.0))
    n_lo, n_hi = bounds(nub)
    nc = (n_lo + n_hi) / 2
    check("place(on=body, world=(0.05, 0)): absolute world XY, rests on body", abs(nc.x - 0.05) < 2e-6
          and abs(nc.y) < 2e-6 and abs(n_lo.z - b_hi.z) < 2e-6, f"{tuple(nc)}")
    B.place(nub, on=body, at=(0.9, 0.9), world=(0.45, 0.42))
    n_lo, n_hi = bounds(nub)
    nc = (n_lo + n_hi) / 2
    check("world= overrides at=", abs(nc.x - 0.45) < 2e-6 and abs(nc.y - 0.42) < 2e-6)
    B.place(shard2, on="ground", world=(-0.4, -0.4))
    s2lo, s2hi = bounds(shard2)
    check("place(on='ground', world=...): absolute XY", abs((s2lo.x + s2hi.x) / 2 + 0.4) < 2e-6
          and abs((s2lo.y + s2hi.y) / 2 + 0.4) < 2e-6 and abs(s2lo.z) < 2e-6)
    B.place(side, on="ground", against=(base, "+X"), world=(0.0, -0.33))
    slo, shi = bounds(side)
    check("against +X with world=: flush X kept, Y from world", abs(slo.x - hi.x) < 2e-6
          and abs((slo.y + shi.y) / 2 + 0.33) < 2e-6, f"{tuple(slo)} {tuple(shi)}")
    check("bad at= raises ValueError", raises(ValueError, B.place, shard, on="ground", at=0.2) is not None)

    # ------------------------------------------------------------------ boolean_cut
    print("== 11. boolean_cut")
    B.new_scene(engine="CYCLES", seed=14)
    bb = B.rounded_box("BoolBox", size=(0.2, 0.2, 0.1), edge_bevel=0.004)
    v0 = topo(bb)["volume"]
    cutter = B.chamfered_cylinder("BoolCutter", radius=0.04, depth=0.2, bevel_width=0.0, origin="center")
    cutter.location = (0, 0, 0.05)
    rep = B.boolean_cut(bb, cutter)
    t = topo(bb)
    check("closed solids -> MANIFOLD solver chosen", rep["solver"] == "MANIFOLD" and not rep["fallback"], str(rep["solver"]))
    check("boolean result closed manifold, outward", t["closed"] and t["inconsistent"] == 0 and t["volume"] > 0, str(t))
    hole = math.pi * 0.04 ** 2 * 0.1
    check("boolean removed ~ the cylinder volume", abs((v0 - t["volume"]) - hole) / hole < 0.03,
          f"{v0 - t['volume']:.4e} vs {hole:.4e}")
    check("cutter hidden, tagged, moved to CUTTERS", cutter.hide_render and cutter.get("blenduh_role") == "cutter"
          and cutter.users_collection[0].name == "CUTTERS" and cutter not in B.hero_objects())
    check("boolean target keeps its name + UVMap + WN", bb.data.name == "BoolBox" and bb.data.uv_layers.get("UVMap") is not None
          and any(m.type == "WEIGHTED_NORMAL" for m in bb.modifiers) and not any(m.type == "BOOLEAN" for m in bb.modifiers))
    mb = uv_metrics(bb)
    check("boolean result UVs not flipped", mb["flipped"] == 0, str(mb["flipped"]))
    vb = B.audit_geometry([bb])
    check("un-beveled boolean hole flagged razor", "GEO_RAZOR_EDGES" in codes(vb) + codes(vb, "warns"), str(vb["fails"]))
    bb2 = B.rounded_box("BoolBox2", size=(0.2, 0.2, 0.1), edge_bevel=0.004)
    bb2.location = (0.5, 0, 0)
    c2 = B.chamfered_cylinder("BoolCutter2", radius=0.03, depth=0.2, bevel_width=0.0, origin="center")
    c2.location = (0.5, 0, 0.05)
    rep2 = B.boolean_cut(bb2, c2, bevel_width=0.002)
    check("bevel_width adds Bevel + WN stack", [m.type for m in bb2.modifiers][-2:] == ["BEVEL", "WEIGHTED_NORMAL"],
          str([m.type for m in bb2.modifiers]))
    vb2 = B.audit_geometry([bb2])
    check("beveled boolean passes the geometry audit", vb2["ok"], str(vb2["fails"]))
    vase = B.lathe("OpenVase", [(0.0, 0.0), (0.04, 0.0), (0.05, 0.06), (0.04, 0.1)], segments=32, cap_top=False)
    vase.location = (-0.5, 0, 0)
    vc = B.rounded_box("VaseCut", size=(0.03, 0.2, 0.03), edge_bevel=0.002, origin="center")
    vc.location = (-0.5, 0, 0.05)
    rep3 = B.boolean_cut(vase, vc)
    check("open shell target -> EXACT (never MANIFOLD -> 0 faces)", rep3["solver"] == "EXACT" and rep3["faces"] > 0,
          f"{rep3['solver']} faces={rep3.get('faces')}")
    bb3 = B.rounded_box("BoolLive", size=(0.1, 0.1, 0.1), edge_bevel=0.004)
    bb3.location = (0, 0.5, 0)
    c3 = B.rounded_box("BoolLiveCut", size=(0.05, 0.05, 0.3), edge_bevel=0.0, origin="center")
    c3.location = (0, 0.5, 0.05)
    rep4 = B.boolean_cut(bb3, c3, apply=False)
    check("apply=False keeps a live Boolean first in the stack", bb3.modifiers[0].type == "BOOLEAN"
          and bb3.modifiers[0].solver == "MANIFOLD" and topo(bb3, evaluated=True)["faces"] > topo(bb3)["faces"])
    tiny = B.rounded_box("Tiny", size=(0.01, 0.01, 0.01), edge_bevel=0.001)
    tiny.location = (2, 2, 0)
    big = B.rounded_box("BigCut", size=(0.2, 0.2, 0.2), edge_bevel=0.0, origin="center")
    big.location = (2, 2, 0)
    nf = len(tiny.data.polygons)
    msg = raises(RuntimeError, B.boolean_cut, tiny, big)
    check("boolean that would leave 0 faces raises, target unchanged", msg is not None and "0 faces" in msg
          and len(tiny.data.polygons) == nf, str(msg))

    # ------------------------------------------------------------------ fuse_organic
    print("== 12. fuse_organic")
    B.new_scene(engine="CYCLES", seed=15)
    s1 = B.lathe("BlobA", sphere_prof, segments=32)
    s2 = B.lathe("BlobB", sphere_prof, segments=32)
    s2.location = (0.06, 0, 0.02)
    s3 = B.pipe("BlobArm", [(0.0, 0, 0.05), (-0.05, 0, 0.09), (-0.09, 0, 0.08)], radius=0.015, profile_segments=16)
    union_lo, union_hi = B.evaluated_world_bounds([s1, s2, s3])
    fused = B.fuse_organic("Blob", [s1, s2, s3], voxel_size=0.004, smooth_iterations=4)
    t = topo(fused)
    flo, fhi = bounds(fused)
    check("fused: single closed manifold with outward normals", t["closed"] and t["inconsistent"] == 0 and t["volume"] > 0, str(t))
    check("fused bounds ~ union bounds (within 1.5 voxels)", (flo - union_lo).length < 0.008 and (fhi - union_hi).length < 0.008,
          f"{flo} {union_lo} | {fhi} {union_hi}")
    check("fused origin at bottom centre", abs(fused.location.z - flo.z) < 1e-6)
    check("fused smooth shaded + UVMap", all(p.use_smooth for p in fused.data.polygons) and fused.data.uv_layers.get("UVMap") is not None)
    check("sources kept by default", all(n in bpy.data.objects for n in ("BlobA", "BlobB", "BlobArm")))
    check("fused has one connected shell (no internal faces)",
          t["volume"] < topo(s1)["volume"] + topo(s2)["volume"] + topo(s3)["volume"])
    fused_d = B.fuse_organic("BlobLow", [s1, s2, s3], voxel_size=0.004, decimate_ratio=0.3, remove_sources=True)
    tris = lambda o: sum(len(p.vertices) - 2 for p in o.data.polygons)  # noqa: E731
    td = topo(fused_d)
    check("decimate_ratio=0.3 keeps ~30% of triangles; remove_sources deletes inputs",
          0.2 * tris(fused) < tris(fused_d) < 0.4 * tris(fused) and td["closed"]
          and not any(n in bpy.data.objects for n in ("BlobA", "BlobB", "BlobArm")), f"{tris(fused_d)} vs {tris(fused)}")
    check("fuse rerun idempotent", B.fuse_organic("Blob", [fused_d], voxel_size=0.006).name == "Blob" and "Blob.001" not in bpy.data.objects)

    # ------------------------------------------------------------------ audit: clean assembled scene
    print("== 13. audit_geometry: clean pitcher still-life passes")
    B.new_scene(engine="CYCLES", seed=16)
    table = B.rounded_box("TableTop", size=(0.5, 0.35, 0.03), corner_radius=0.02, edge_bevel=0.004)
    body = B.lathe("Pitcher", pitcher_profile, segments=64, sharp_indices=(1,), corner_bevel=0.003, thickness=0.004)
    B.place(body, on=table, at=(-0.1, 0.0))
    handle = B.pipe("PitcherHandle", handle_pts, radius=0.007, profile_segments=24)
    handle.location = body.location
    handle.parent = body
    handle.matrix_parent_inverse = body.matrix_world.inverted()
    knob = B.chamfered_cylinder("Knob", radius=0.018, depth=0.022, bevel_width=0.0015, knurl=30)
    B.place(knob, on=table, at=(0.12, 0.05))
    tag = B.emboss_text("Tag", "5.3.1", size=0.02, extrude=0.0008, bevel=0.0001)
    B.place(tag, on=table, at=(0.12, -0.1))
    bpy.context.view_layer.update()
    v = B.audit_geometry()
    print("     ", B.format_verdict_block("geometry clean", v).replace("\n", "\n      "))
    check("clean scene: audit ok (0 fails)", v["ok"] and not v["fails"], str(v["fails"]))
    check("clean scene: no warnings", not v["warns"], str(v["warns"]))
    check("clean scene: audited every hero", v["stats"]["counted"] == 5, str(v["stats"]["counted"]))
    check("handle touches the body (supported, not floating) and is a parented exemption",
          "GEO_FLOATING" not in codes(v) and "GEO_INTERPENETRATION" not in codes(v) and handle.parent == body,
          str(v["stats"].get("allowed_overlaps")))
    handle.parent = None
    handle.matrix_world = body.matrix_world.copy()
    v_np = B.audit_geometry([body, handle])
    pen = [i for i in v_np["fails"] if i["code"] == "GEO_INTERPENETRATION"]
    check("un-parented embedded handle is reported as interpenetration (or within tolerance)",
          all(i["object"] in ("Pitcher<->PitcherHandle", "PitcherHandle<->Pitcher") for i in pen), str(v_np["fails"]))
    handle.parent = body
    handle.matrix_parent_inverse = body.matrix_world.inverted()

    print("== 14. audit_geometry: deliberate defects are caught")
    floater = B.rounded_box("Floater", size=(0.1, 0.1, 0.1), edge_bevel=0.004)
    floater.location = (1.0, 0, 0.05)
    v = B.audit_geometry([floater])
    f = next((i for i in v["fails"] if i["code"] == "GEO_FLOATING"), None)
    check("floating cube -> GEO_FLOATING with measured gap", f is not None and abs(f["value"] - 0.05) < 1e-4, str(v["fails"]))
    check("verdict contract shape", set(v) == {"ok", "fails", "warns", "stats"} and v["ok"] is False
          and set(f) == {"code", "object", "value", "limit", "fix"})
    B.place(floater, on="ground")
    check("place(on='ground') fixes the float", B.audit_geometry([floater])["ok"])
    stacked = B.rounded_box("Stacked", size=(0.05, 0.05, 0.05), edge_bevel=0.003)
    B.place(stacked, on=floater, gap=0.01)
    v = B.audit_geometry([floater, stacked])
    f = next((i for i in v["fails"] if i["code"] == "GEO_FLOATING"), None)
    check("part hovering 10 mm above its support -> GEO_FLOATING ~0.01", f is not None and f["object"] == "Stacked"
          and abs(f["value"] - 0.01) < 1e-4, str(v["fails"]))
    B.place(stacked, on=floater)
    check("resting part passes", B.audit_geometry([floater, stacked])["ok"])
    # Regression (pergola mid-span): long slats resting across a narrow support beam with
    # overhangs at both ends. Every slat vertex sits over an overhang and no face centre of
    # either part lies over the other, so only the underside footprint grid finds the beam.
    span_beam = B.rounded_box("SpanBeam", size=(0.08, 0.9, 0.12), edge_bevel=0.003)
    span_beam.location = (20.0, 0.0, 0.0)
    B.place(span_beam, on="ground")
    span_slats = []
    for k, (dx, dy) in enumerate(((0.15, 0.25), (-0.12, -0.3), (0.05, 0.12))):
        s = B.rounded_box(f"SpanSlat{k}", size=(1.4, 0.06, 0.025), edge_bevel=0.002)
        B.place(s, on=span_beam, at=(dx, dy), gap=0.001)
        span_slats.append(s)
    v = B.audit_geometry([span_beam] + span_slats)
    check("slats resting mid-span on a narrow beam (overhangs both ends) -> 0 GEO_FLOATING",
          "GEO_FLOATING" not in codes(v) and v["ok"], str(v["fails"]))
    B.place(span_slats[0], on=span_beam, at=(0.15, 0.25), gap=0.01)
    v = B.audit_geometry([span_beam] + span_slats)
    f = next((i for i in v["fails"] if i["code"] == "GEO_FLOATING"), None)
    check("same slat hovering 10 mm over the beam mid-span -> GEO_FLOATING ~0.01",
          f is not None and f["object"] == "SpanSlat0" and abs(f["value"] - 0.01) < 2e-4, str(v["fails"]))
    razor = B.rounded_box("RazorBox", size=(0.2, 0.2, 0.2), edge_bevel=0.0)
    razor.location = (2, 0, 0)
    v = B.audit_geometry([razor])
    check("razor-edge primitive box -> GEO_RAZOR_EDGES + GEO_PRIMITIVE_CUBE",
          {"GEO_RAZOR_EDGES", "GEO_PRIMITIVE_CUBE"} <= set(codes(v)), str(codes(v)))
    inv = B.rounded_box("Inverted", size=(0.1, 0.1, 0.1), edge_bevel=0.004)
    inv.location = (3, 0, 0)
    inv.data.flip_normals()
    v = B.audit_geometry([inv])
    check("inverted normals -> GEO_INVERTED_NORMALS", "GEO_INVERTED_NORMALS" in codes(v), str(codes(v)))
    mixed = B.rounded_box("MixedNormals", size=(0.1, 0.1, 0.1), edge_bevel=0.004)
    mixed.location = (4, 0, 0)
    bmm = bmesh.new()
    bmm.from_mesh(mixed.data)
    bmesh.ops.reverse_faces(bmm, faces=list(bmm.faces)[:3])
    bmm.to_mesh(mixed.data)
    bmm.free()
    v = B.audit_geometry([mixed])
    check("partially flipped faces -> GEO_INCONSISTENT_NORMALS", "GEO_INCONSISTENT_NORMALS" in codes(v), str(codes(v)))
    sc = B.rounded_box("Scaled", size=(0.1, 0.1, 0.1), edge_bevel=0.004)
    sc.location = (5, 0, 0)
    sc.scale = (2.0, 1.0, 1.0)
    v = B.audit_geometry([sc])
    check("non-uniform unapplied scale -> GEO_UNAPPLIED_SCALE", "GEO_UNAPPLIED_SCALE" in codes(v), str(codes(v)))
    sc.scale = (-1.0, 1.0, 1.0)
    v = B.audit_geometry([sc])
    check("negative scale -> GEO_NEGATIVE_SCALE", "GEO_NEGATIVE_SCALE" in codes(v), str(codes(v)))
    sc.scale = (1.5, 1.5, 1.5)
    v = B.audit_geometry([sc])
    check("uniform unapplied scale -> warning only", "GEO_UNAPPLIED_SCALE" in codes(v, "warns")
          and "GEO_UNAPPLIED_SCALE" not in codes(v), str(v["fails"]))
    pa = B.rounded_box("PenA", size=(0.1, 0.1, 0.1), edge_bevel=0.004)
    pb = B.rounded_box("PenB", size=(0.1, 0.1, 0.1), edge_bevel=0.004)
    pa.location, pb.location = (6, 0, 0), (6.07, 0, 0)
    v = B.audit_geometry([pa, pb])
    f = next((i for i in v["fails"] if i["code"] == "GEO_INTERPENETRATION"), None)
    check("30 mm overlap -> GEO_INTERPENETRATION (BVH)", f is not None and 0.01 < f["value"] <= 0.031, str(v["fails"]))
    v = B.audit_geometry([pa, pb], allow_pairs=[(pa, pb)])
    check("allow_pairs exempts an intended overlap", "GEO_INTERPENETRATION" not in codes(v), str(v["fails"]))
    B.place(pb, on="ground", against=(pa, "+X"))
    v = B.audit_geometry([pa, pb])
    check("flush side-by-side boxes: no interpenetration, both supported", v["ok"], str(v["fails"]))
    opn = B.lathe("OpenBowl", [(0.0, 0.0), (0.05, 0.0), (0.06, 0.04)], segments=32, cap_top=False)
    opn.location = (7, 0, 0)
    v = B.audit_geometry([opn])
    check("open zero-thickness shell -> GEO_NON_MANIFOLD", "GEO_NON_MANIFOLD" in codes(v), str(codes(v)))
    opn["blenduh_open_shell"] = True
    check("blenduh_open_shell downgrades to warning", "GEO_NON_MANIFOLD" in codes(B.audit_geometry([opn]), "warns"))
    bpy.ops.mesh.primitive_cylinder_add(radius=0.05, depth=0.1, location=(8, 0, 0.05))
    prim = bpy.context.active_object
    v = B.audit_geometry([prim])
    check("default 32-seg primitive cylinder -> GEO_PRIMITIVE_CYLINDER", "GEO_PRIMITIVE_CYLINDER" in codes(v), str(codes(v)))
    sunk = B.rounded_box("Sunk", size=(0.1, 0.1, 0.1), edge_bevel=0.004)
    sunk.location = (9, 0, -0.03)
    check("sunk below ground -> GEO_BELOW_GROUND", "GEO_BELOW_GROUND" in codes(B.audit_geometry([sunk])))
    hanging = B.rounded_box("Lamp", size=(0.1, 0.1, 0.1), edge_bevel=0.004)
    hanging.location = (10, 0, 1.0)
    hanging["blenduh_allow_float"] = True
    check("blenduh_allow_float opt-out", B.audit_geometry([hanging])["ok"])

    # ------------------------------------------------------------------ sanity render of the clean still-life
    if os.environ.get("BLENDUH_NO_RENDER") != "1":
        print("== 15. sanity render")
        for nm in [o.name for o in bpy.data.objects if o.name not in
                   ("TableTop", "Pitcher", "PitcherHandle", "Knob", "Tag")]:
            B.remove_if_exists(nm, "OBJECT")
        sc_ = bpy.context.scene
        B.configure_render_engine(sc_, engine="CYCLES", quality="draft")
        cam_data = bpy.data.cameras.new("Cam")
        cam = bpy.data.objects.new("Cam", cam_data)
        B.link_to_collection(cam, "CAMERAS")
        sc_.camera = cam
        ld = bpy.data.lights.new("Key", "AREA")
        ld.energy = 25
        ld.size = 0.6
        key = bpy.data.objects.new("Key", ld)
        B.link_to_collection(key, "LIGHTS")
        key.location = (0.6, -0.3, 0.8)
        key.rotation_euler = (Vector((0, 0, 0.05)) - key.location).to_track_quat("-Z", "Y").to_euler()
        mat = bpy.data.materials.new("Clay")
        bsdf = B.get_bsdf(mat)
        B.set_bsdf_input(bsdf, "Base Color", (0.45, 0.45, 0.47, 1.0))
        B.set_bsdf_input(bsdf, "Roughness", 0.35)
        for o in bpy.data.objects:
            if o.type == "MESH":
                o.data.materials.clear()
                o.data.materials.append(mat)
        tc = (bounds(knob)[0] + bounds(knob)[1]) / 2
        for fname, lens, cam_loc, target in (
                ("geometry_still_life.png", 35, Vector((0.75, -0.8, 0.6)), Vector((0.0, 0.0, 0.08))),
                ("geometry_detail_knurl.png", 85, tc + Vector((0.07, -0.13, 0.07)), tc)):
            cam_data.lens = lens
            cam.location = cam_loc
            cam.rotation_euler = (target - cam_loc).to_track_quat("-Z", "Y").to_euler()
            sc_.render.filepath = os.path.join(OUT, fname)
            tr = time.time()
            bpy.ops.render.render(write_still=True)
            check(f"rendered {fname}", os.path.exists(sc_.render.filepath), f"{time.time() - tr:.1f}s -> {sc_.render.filepath}")

    other = list(caught)

print("== warnings")
for w in other:
    print("  WARNING:", w.category.__name__, w.message)
check("zero warnings recorded (incl. DeprecationWarning)", len(other) == 0, f"{len(other)} warnings")
print(f"\nALL {len(RESULTS)} CHECKS PASSED in {time.time() - T0:.1f}s  out={OUT}")
