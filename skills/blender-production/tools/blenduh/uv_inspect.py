"""blenduh.uv_inspect — Tool 4: UV stretch / overlap / texel analyzer, SLIM unwrap, heatmaps.

Verified against Blender 5.3.1. Public verbs:

* ``analyze_uvs(obj, ...)`` — world-space (unapplied scale is honestly measured) closed-form
  3x2 Jacobian singular values per triangle: conformal ``K = smax / smin``, symmetric area
  stretch ``max(r, 1/r)``, Blender "Display Stretch -> Area" ``1 - min(r, 1/r)``, signed-area
  flips, zero-area and out-of-bounds triangles, exact fixed-point numpy rasterized overlap %
  and packing efficiency, texel density (px/m) and UV island count. Returns the shared
  ``{ok, fails, warns, stats}`` verdict.
* ``smart_unwrap_and_pack(obj, ...)`` — apply scale, ensure ``'UVMap'``, auto-seam closed
  unseamed meshes (sharp edges + equatorial plane cut + boundary-to-boundary meridian
  cuts), SLIM ``MINIMUM_STRETCH`` / ``ANGLE_BASED`` / ``CONFORMAL`` unwrap (or
  ``SMART_PROJECT``), ``average_islands_scale`` + ``pack_islands``; before/after metrics.
* ``rasterize_uv_layout(obj, output_path, ...)`` — pure-numpy 2D UV layout PNG (island
  colors, red overlaps, magenta flips, wireframe, summary header). No Blender render.
* ``render_uv_diagnostic(obj, output_path, mode="BOTH", ...)`` — COLOR_GRID checker +
  CORNER/FLOAT_COLOR stretch heatmap rendered under the ``Standard`` view transform in an
  isolated temporary scene, composited side by side (+ optional 2D layout panel).

Blender 5.x rules honoured here: no ``BMLoopUV.select``/``select_edge`` access; UV ops run
with ``tool_settings.use_uv_select_sync = True`` (restored afterwards); heatmaps use
``mesh.color_attributes.new(name, 'FLOAT_COLOR', 'CORNER')``; generated grid images are
created first and then given ``generated_type = 'COLOR_GRID'``; scale is applied with
explicit ``transform_apply(location=False, rotation=False, scale=True, isolate_users=True)``.
"""

from __future__ import annotations

import heapq
import math
import os
import shutil
import tempfile
import time
import warnings

import numpy as np

# np.median/percentile lazily import numpy.ma, whose float32 finfo probe emits a spurious
# "smallest subnormal ... is zero" UserWarning inside Blender (flush-to-zero CPU mode).
# Pre-import it once with only that message silenced.
with warnings.catch_warnings():
    warnings.filterwarnings("ignore", message="The value of the smallest subnormal",
                            category=UserWarning)
    import numpy.ma  # noqa: F401

from . import _compat as C

try:
    import bpy
except ImportError:  # pragma: no cover - only outside Blender
    bpy = None

__all__ = [
    "analyze_uvs",
    "smart_unwrap_and_pack",
    "rasterize_uv_layout",
    "render_uv_diagnostic",
    "stretch_to_color",
    "UNWRAP_METHODS",
]

UNWRAP_METHODS = ("MINIMUM_STRETCH", "ANGLE_BASED", "CONFORMAL", "SMART_PROJECT")

_EPS_AREA = 1e-12          # absolute UV^2 / m^2 degeneracy floor
_UV_WELD_TOL = 1e-5        # UVs closer than this at a shared vertex are "connected"
_OOB_TOL = 1e-5            # tolerance on the [0, 1] tile border
_OOB_SIGNIFICANT = 0.02    # spill beyond this is a FAIL (margin bleed below it is a WARN)
_RASTER_SIZE = 512         # analysis raster for overlap / packing
_RASTER_SUB = 16           # fixed-point sub-pixel precision (exact integer edge functions)
_RASTER_CHUNK = 4_000_000  # max samples evaluated per vectorized batch

# Heatmap ramp: stretch value -> linear RGB (blue 1.0, green 1.25, yellow 1.6, red >= 2.2).
_RAMP_STOPS = np.array([1.0, 1.25, 1.6, 2.2])
_RAMP_COLORS = np.array([
    (0.02, 0.12, 0.85),
    (0.08, 0.78, 0.18),
    (0.95, 0.75, 0.02),
    (0.92, 0.05, 0.04),
])
_MAGENTA = (0.95, 0.02, 0.85)

# Panel side (px) of each rendered diagnostic view per quality tier.
_PANEL_SIZE = {"draft": 480, "review": 720, "final": 1080}
_DIAG_SAMPLES = {"draft": 16, "review": 32, "final": 64}


# ---------------------------------------------------------------------------
# Small numpy helpers
# ---------------------------------------------------------------------------

def _pct(a, q, w=None):
    """Percentile ``q`` of ``a``; with weights ``w`` an area-weighted percentile (midpoint CDF,
    identical to ``np.percentile`` for uniform weights up to interpolation)."""
    a = np.asarray(a, dtype=np.float64)
    if not len(a):
        return 0.0
    if w is None:
        return float(np.percentile(a, q))
    w = np.asarray(w, dtype=np.float64)
    tot = float(w.sum())
    if tot <= 0.0:
        return float(np.percentile(a, q))
    o = np.argsort(a, kind="stable")
    cdf = (np.cumsum(w[o]) - 0.5 * w[o]) / tot
    return float(np.interp(float(q) / 100.0, cdf, a[o]))


def _summ(a, keys=("median", "p95", "max"), w=None):
    """Summary stats; ``median`` / ``pNN`` / ``mean`` are weighted by ``w`` when given."""
    a = np.asarray(a, dtype=np.float64)
    out = {}
    for k in keys:
        if not len(a):
            out[k] = None
        elif k == "median":
            out[k] = _pct(a, 50.0, w)
        elif k == "mean":
            out[k] = float(np.average(a, weights=w)) if w is not None and np.sum(w) > 0 else float(np.mean(a))
        elif k == "min":
            out[k] = float(np.min(a))
        elif k == "max":
            out[k] = float(np.max(a))
        elif k.startswith("p"):
            out[k] = _pct(a, float(k[1:]), w)
    return out


def _components(n, a, b):
    """Connected-component labels for ``n`` nodes joined by edge arrays ``a``-``b``.

    Vectorized min-label propagation with pointer jumping; labels are compacted to 0..k-1.
    """
    labels = np.arange(n, dtype=np.int64)
    a = np.asarray(a, dtype=np.int64)
    b = np.asarray(b, dtype=np.int64)
    if n == 0:
        return labels, 0
    if len(a):
        while True:
            m = np.minimum(labels[a], labels[b])
            new = labels.copy()
            np.minimum.at(new, a, m)
            np.minimum.at(new, b, m)
            while True:  # pointer jumping
                nxt = new[new]
                if np.array_equal(nxt, new):
                    break
                new = nxt
            if np.array_equal(new, labels):
                break
            labels = new
    uniq, compact = np.unique(labels, return_inverse=True)
    return compact.astype(np.int64), int(len(uniq))


def stretch_to_color(stretch, flipped=None):
    """Map stretch values (``>= 1``) to linear RGB: 1.0 blue, 1.25 green, 1.6 yellow,
    ``>= 2.2`` red; ``flipped`` (bool mask) -> magenta. Returns ``(n, 3)`` float array."""
    s = np.nan_to_num(np.asarray(stretch, dtype=np.float64), nan=10.0, posinf=10.0)
    s = np.clip(s, _RAMP_STOPS[0], _RAMP_STOPS[-1])
    rgb = np.stack([np.interp(s, _RAMP_STOPS, _RAMP_COLORS[:, c]) for c in range(3)], axis=-1)
    if flipped is not None:
        rgb[np.asarray(flipped, dtype=bool)] = _MAGENTA
    return rgb


# ---------------------------------------------------------------------------
# Mesh gathering & per-triangle Jacobian metrics
# ---------------------------------------------------------------------------

def _resolve_uv_layer(me, uv_layer):
    if len(me.uv_layers) == 0:
        return None
    if uv_layer is None:
        return me.uv_layers.active or me.uv_layers[0]
    if isinstance(uv_layer, int):
        return me.uv_layers[uv_layer] if 0 <= uv_layer < len(me.uv_layers) else None
    name = getattr(uv_layer, "name", uv_layer)
    return me.uv_layers.get(str(name))


def _loop_topology(me):
    """Per-loop vertex/edge/poly/next-loop arrays (all int64)."""
    nl, npoly = len(me.loops), len(me.polygons)
    lv = np.empty(nl, np.int64)
    le = np.empty(nl, np.int64)
    me.loops.foreach_get("vertex_index", lv) if nl else None
    me.loops.foreach_get("edge_index", le) if nl else None
    starts = np.empty(npoly, np.int64)
    totals = np.empty(npoly, np.int64)
    if npoly:
        me.polygons.foreach_get("loop_start", starts)
        me.polygons.foreach_get("loop_total", totals)
    lp = np.repeat(np.arange(npoly, dtype=np.int64), totals)
    pos = np.arange(nl, dtype=np.int64) - starts[lp] if nl else np.zeros(0, np.int64)
    nxt = starts[lp] + (pos + 1) % totals[lp] if nl else np.zeros(0, np.int64)
    return {"lv": lv, "le": le, "lp": lp, "next": nxt, "starts": starts, "totals": totals}


def _uv_islands(topo, uv, ok_edges=None):
    """UV island label per polygon: polygons sharing a mesh edge are joined when the UVs of
    both shared vertices coincide (``ok_edges`` optionally restricts joinable edges)."""
    lv, le, lp, nxt = topo["lv"], topo["le"], topo["lp"], topo["next"]
    npoly = len(topo["starts"])
    if not len(le):
        return np.zeros(npoly, np.int64), npoly
    order = np.argsort(le, kind="stable")
    se = le[order]
    first_idx = np.searchsorted(se, se, side="left")
    a = order[first_idx]          # first loop of each edge group
    b = order                      # every loop
    m = a != b
    a, b = a[m], b[m]
    if ok_edges is not None:
        keep = ok_edges[le[a]]
        a, b = a[keep], b[keep]
    if uv is None:
        return _components(npoly, lp[a], lp[b])
    an, bn = nxt[a], nxt[b]
    # Match loop b's uv at loop a's start vertex, then at a's end vertex.
    b_at_a0 = np.where(lv[b] == lv[a], b, bn)
    b_at_a1 = np.where(lv[b] == lv[an], b, bn)
    d0 = np.abs(uv[a] - uv[b_at_a0]).max(axis=1)
    d1 = np.abs(uv[an] - uv[b_at_a1]).max(axis=1)
    join = (d0 <= _UV_WELD_TOL) & (d1 <= _UV_WELD_TOL)
    return _components(npoly, lp[a][join], lp[b][join])


def _gather(me, matrix_world, uv_layer, unit_scale=1.0):
    """Read a mesh into world-space numpy arrays for UV analysis (mesh must stay alive)."""
    layer = _resolve_uv_layer(me, uv_layer)
    if hasattr(me, "calc_loop_triangles"):
        me.calc_loop_triangles()
    nv, nl, nt = len(me.vertices), len(me.loops), len(me.loop_triangles)
    co = np.empty(nv * 3, np.float64)
    if nv:
        me.vertices.foreach_get("co", co)
    co = co.reshape(nv, 3)
    mw = np.array(matrix_world, dtype=np.float64)
    co_w = (co @ mw[:3, :3].T + mw[:3, 3]) * float(unit_scale)
    tv = np.empty(nt * 3, np.int64)
    tl = np.empty(nt * 3, np.int64)
    tp = np.empty(nt, np.int64)
    if nt:
        me.loop_triangles.foreach_get("vertices", tv)
        me.loop_triangles.foreach_get("loops", tl)
        me.loop_triangles.foreach_get("polygon_index", tp)
    uv = None
    if layer is not None and nl:
        buf = np.empty(nl * 2, np.float32)
        layer.uv.foreach_get("vector", buf)
        uv = np.nan_to_num(buf.reshape(nl, 2).astype(np.float64), nan=0.0)
    topo = _loop_topology(me)
    return {
        "layer_name": layer.name if layer is not None else None,
        "layer_names": [l.name for l in me.uv_layers],
        "co": co_w, "uv": uv, "tri_verts": tv.reshape(nt, 3), "tri_loops": tl.reshape(nt, 3),
        "tri_poly": tp, "topo": topo, "n_polys": len(me.polygons), "n_tris": nt,
    }


def _tri_metrics(g, texture_size=2048):
    """Closed-form per-triangle Jacobian metrics (vectorized, no SVD)."""
    P = g["co"][g["tri_verts"]]            # (n, 3, 3)
    U = g["uv"][g["tri_loops"]]            # (n, 3, 2)
    E1, E2 = P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]
    d1, d2 = U[:, 1] - U[:, 0], U[:, 2] - U[:, 0]
    a3 = 0.5 * np.linalg.norm(np.cross(E1, E2), axis=1)
    det = d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]
    a2s = 0.5 * det
    a2 = np.abs(a2s)
    n = len(a3)

    med2 = float(np.median(a2[a2 > 0])) if np.any(a2 > 0) else 0.0
    eps2 = max(_EPS_AREA, 1e-7 * med2)
    deg3 = a3 <= _EPS_AREA
    zero = (a2 <= eps2) & ~deg3
    flipped = (a2s < -eps2) & ~deg3
    valid = ~deg3 & ~zero

    K = np.full(n, np.inf)
    smax = np.zeros(n)
    smin = np.zeros(n)
    if np.any(valid):
        dv = det[valid][:, None]
        Ju = (d2[valid, 1][:, None] * E1[valid] - d1[valid, 1][:, None] * E2[valid]) / dv
        Jv = (-d2[valid, 0][:, None] * E1[valid] + d1[valid, 0][:, None] * E2[valid]) / dv
        a = np.einsum("ij,ij->i", Ju, Ju)
        b = np.einsum("ij,ij->i", Ju, Jv)
        c = np.einsum("ij,ij->i", Jv, Jv)
        delta = np.sqrt(np.maximum((a - c) ** 2 + 4.0 * b * b, 0.0))
        smx = np.sqrt(np.maximum((a + c + delta) * 0.5, 0.0))
        smn = np.sqrt(np.maximum((a + c - delta) * 0.5, 0.0))
        smax[valid], smin[valid] = smx, smn
        with np.errstate(divide="ignore", invalid="ignore"):
            K[valid] = np.where(smn > 0, smx / smn, np.inf)

    S = np.full(n, np.inf)
    blender = np.ones(n)
    tot3 = a3[valid].sum()
    tot2 = a2[valid].sum()
    if tot3 > 0 and tot2 > 0:
        r = (a2[valid] / tot2) / (a3[valid] / tot3)
        S[valid] = np.maximum(r, 1.0 / r)
        blender[valid] = 1.0 - np.minimum(r, 1.0 / r)
    td = np.zeros(n)
    td[valid] = np.sqrt(a2[valid]) * float(texture_size) / np.sqrt(a3[valid])
    oob = ((U < -_OOB_TOL) | (U > 1.0 + _OOB_TOL)).any(axis=(1, 2)) & ~deg3
    return {
        "U": U, "a3": a3, "a2s": a2s, "a2": a2, "K": K, "S": S, "blender": blender, "td": td,
        "smax": smax, "smin": smin, "valid": valid, "zero": zero, "flipped": flipped,
        "deg3": deg3, "oob": oob,
    }


# ---------------------------------------------------------------------------
# Exact fixed-point UV rasterizer (top-left fill rule => watertight, no double hits)
# ---------------------------------------------------------------------------

def _pow2(x):
    return 1 << int(max(0, math.ceil(math.log2(max(1, int(x))))))


def _raster_tris(uv_tris, size, sub=_RASTER_SUB):
    """Rasterize UV triangles over the ``[0, 1]^2`` tile into a ``size x size`` grid.

    Vertices snap to a ``1/sub`` pixel fixed-point grid; edge functions are exact int64,
    and the top-left rule assigns every pixel centre on a shared edge to exactly one of the
    two triangles, so adjacent (non-overlapping) triangles never double-count a pixel.
    Returns ``(pix, tri)``: flat pixel indices (``iy * size + ix``, ``iy`` from the
    bottom, v-up) and the triangle index covering each hit.
    """
    uv_tris = np.asarray(uv_tris, dtype=np.float64)
    n = len(uv_tris)
    if n == 0:
        return np.zeros(0, np.int64), np.zeros(0, np.int64)
    uvc = np.clip(np.nan_to_num(uv_tris, nan=-10.0), -10.0, 11.0)
    q = np.rint(uvc * (size * sub)).astype(np.int64)
    x, y = q[..., 0], q[..., 1]
    area2 = (x[:, 1] - x[:, 0]) * (y[:, 2] - y[:, 0]) - (y[:, 1] - y[:, 0]) * (x[:, 2] - x[:, 0])
    swap = area2 < 0
    x[swap, 1], x[swap, 2] = x[swap, 2].copy(), x[swap, 1].copy()
    y[swap, 1], y[swap, 2] = y[swap, 2].copy(), y[swap, 1].copy()
    half = sub // 2
    px0 = np.maximum(0, -((-(x.min(1) - half)) // sub))   # ceil((min - half) / sub)
    px1 = np.minimum(size - 1, (x.max(1) - half) // sub)
    py0 = np.maximum(0, -((-(y.min(1) - half)) // sub))
    py1 = np.minimum(size - 1, (y.max(1) - half) // sub)
    keep = (area2 != 0) & (px1 >= px0) & (py1 >= py0)
    idx = np.nonzero(keep)[0]
    if not len(idx):
        return np.zeros(0, np.int64), np.zeros(0, np.int64)
    bw = (px1 - px0 + 1)[idx]
    bh = (py1 - py0 + 1)[idx]
    keys = np.array([_pow2(v) for v in bw]) * 4096 + np.array([_pow2(v) for v in bh])
    pix_out, tri_out = [], []
    # edges (0->1), (1->2), (2->0)
    for key in np.unique(keys):
        sel = idx[keys == key]
        W, H = int(key // 4096), int(key % 4096)
        step = max(1, _RASTER_CHUNK // (W * H))
        for s in range(0, len(sel), step):
            t = sel[s:s + step]
            ix = px0[t][:, None] + np.arange(W)[None, :]            # (m, W)
            iy = py0[t][:, None] + np.arange(H)[None, :]            # (m, H)
            X = (ix * sub + half)[:, None, :]                       # (m, 1, W)
            Y = (iy * sub + half)[:, :, None]                       # (m, H, 1)
            inside = (ix <= px1[t][:, None])[:, None, :] & (iy <= py1[t][:, None])[:, :, None]
            tx, ty = x[t], y[t]
            for i0, i1 in ((0, 1), (1, 2), (2, 0)):
                ax, ay = tx[:, i0][:, None, None], ty[:, i0][:, None, None]
                dx = (tx[:, i1] - tx[:, i0])[:, None, None]
                dy = (ty[:, i1] - ty[:, i0])[:, None, None]
                e = dx * (Y - ay) - dy * (X - ax)
                owner = (dy < 0) | ((dy == 0) & (dx < 0))
                inside &= (e > 0) | ((e == 0) & owner)
            m_i, h_i, w_i = np.nonzero(inside)
            pix_out.append(iy[m_i, h_i] * size + ix[m_i, w_i])
            tri_out.append(t[m_i])
    return np.concatenate(pix_out), np.concatenate(tri_out)


def _coverage(uv_tris, size=_RASTER_SIZE):
    pix, tri = _raster_tris(uv_tris, size)
    count = np.bincount(pix, minlength=size * size) if len(pix) else np.zeros(size * size, np.int64)
    covered = int((count >= 1).sum())
    over = int((count > 1).sum())
    return {
        "overlap_pct": 100.0 * over / covered if covered else 0.0,
        "packing_efficiency": 100.0 * covered / (size * size),
        "covered_px": covered, "overlap_px": over, "raster_size": size,
    }, pix, tri, count


# ---------------------------------------------------------------------------
# Object helpers
# ---------------------------------------------------------------------------

def _scale_info(obj):
    mw = np.array(obj.matrix_world, dtype=np.float64)[:3, :3]
    s = np.linalg.norm(mw, axis=0)
    det = float(np.linalg.det(mw))
    ratio = float(s.max() / s.min()) if s.min() > 0 else math.inf
    return {"world_scale": [float(v) for v in s], "scale_ratio": ratio, "negative_scale": det < 0}


def _unit_scale():
    try:
        return float(bpy.context.scene.unit_settings.scale_length) or 1.0
    except Exception:  # pragma: no cover
        return 1.0


class _EvaluatedMesh:
    """Context manager yielding (evaluated_object, mesh) and always clearing to_mesh()."""

    def __init__(self, obj):
        self.obj = obj

    def __enter__(self):
        dg = bpy.context.evaluated_depsgraph_get()
        self.ev = self.obj.evaluated_get(dg)
        self.me = self.ev.to_mesh()
        return self.ev, self.me

    def __exit__(self, *exc):
        self.ev.to_mesh_clear()
        return False


# ---------------------------------------------------------------------------
# 1. analyze_uvs
# ---------------------------------------------------------------------------

def analyze_uvs(obj, uv_layer=None, texture_size=2048, area_p95_limit=1.45,
                angle_p95_limit=1.45, overlap_pct_limit=1.0) -> dict:
    """Audit one object's UVs on its evaluated, world-space, triangulated mesh.

    Unapplied (non-uniform) object scale is honoured: a ``(4, 1, 1)`` cube with untouched
    UVs reports ``angle p95 = 4.0``. Per triangle: exact Jacobian ``J`` (UV -> world),
    ``G = J^T J`` closed-form singular values; conformal ``K = smax/smin``; symmetric area
    ``max(r, 1/r)`` with ``r = (A2D / sum A2D) / (A3D / sum A3D)``; Blender's display
    stretch ``1 - min(r, 1/r)``; signed-area flips; zero-area / out-of-[0,1] triangles;
    fixed-point rasterized overlap % and packing efficiency; texel density
    ``sqrt(A2D) * texture_size / sqrt(A3D)`` px/m; UV island count. Medians / percentiles /
    CV are 3D-area-weighted over non-degenerate triangles (tiny fillet slivers cannot outvote
    the surface that actually shows the texture). Returns ``make_verdict(fails, warns, stats)``.
    """
    name = obj.name
    fails, warns = [], []
    scale = _scale_info(obj)
    stats = {"object": name, "texture_size": int(texture_size), **scale,
             "limits": {"angle_p95": angle_p95_limit, "area_p95": area_p95_limit,
                        "overlap_pct": overlap_pct_limit}}

    def scale_issue():
        if scale["negative_scale"]:
            fails.append({"code": "UV_UNAPPLIED_SCALE", "object": name, "value": "negative",
                          "limit": "positive", "message": "negative (mirrored) object scale",
                          "fix": "B.apply_scale(obj) (or recalc normals after mirroring)"})
        elif scale["scale_ratio"] > 1.10:
            fails.append({"code": "UV_UNAPPLIED_SCALE", "object": name,
                          "value": round(scale["scale_ratio"], 4), "limit": 1.10,
                          "message": f"non-uniform scale {tuple(round(s, 3) for s in scale['world_scale'])}",
                          "fix": "B.apply_scale(obj) then B.smart_unwrap_and_pack(obj)"})
        elif scale["scale_ratio"] > 1.02:
            warns.append({"code": "UV_UNAPPLIED_SCALE", "object": name,
                          "value": round(scale["scale_ratio"], 4), "limit": 1.02,
                          "fix": "B.apply_scale(obj)"})

    if obj.type not in {"MESH", "CURVE", "SURFACE", "FONT", "META"}:
        fails.append({"code": "UV_MISSING", "object": name, "value": obj.type, "limit": "MESH",
                      "message": f"{obj.type} object has no mesh/UVs", "fix": "convert to mesh first"})
        return C.make_verdict(fails, warns, stats)

    with _EvaluatedMesh(obj) as (ev, me):
        g = _gather(me, ev.matrix_world, uv_layer, _unit_scale())
    stats.update(uv_layer=g["layer_name"], uv_layers=g["layer_names"], n_tris=g["n_tris"],
                 n_polys=g["n_polys"])
    scale_issue()

    if g["uv"] is None:
        want = f"UV layer {uv_layer!r}" if uv_layer is not None else "UV layer"
        fails.insert(0, {"code": "UV_MISSING", "object": name, "value": 0, "limit": ">=1",
                         "message": f"mesh has no {want}",
                         "fix": "B.smart_unwrap_and_pack(obj) (creates 'UVMap')"})
        return C.make_verdict(fails, warns, stats)
    if g["n_tris"] == 0:
        warns.append({"code": "UV_EMPTY_MESH", "object": name, "value": 0, "limit": ">0 tris",
                      "fix": "nothing to unwrap"})
        return C.make_verdict(fails, warns, stats)

    t = _tri_metrics(g, texture_size)
    v = t["valid"]
    n = g["n_tris"]
    n_valid = int(v.sum())
    a3_tot = float(t["a3"].sum())
    flipped = int(t["flipped"].sum())
    zero = int(t["zero"].sum())
    oob = int(t["oob"].sum())
    zero_area_pct = 100.0 * float(t["a3"][t["zero"]].sum()) / a3_tot if a3_tot > 0 else 0.0

    K, S, Bl, td = t["K"][v], t["S"][v], t["blender"][v], t["td"][v]
    cov, _, _, _ = _coverage(t["U"][~t["deg3"]])
    islands_lbl, n_islands = _uv_islands(g["topo"], g["uv"])

    U = g["uv"]
    uv_bounds = [float(U[:, 0].min()), float(U[:, 0].max()), float(U[:, 1].min()), float(U[:, 1].max())]
    spill = max(0.0, -uv_bounds[0], uv_bounds[1] - 1.0, -uv_bounds[2], uv_bounds[3] - 1.0)
    w3 = t["a3"][v]
    # Every distribution statistic is weighted by 3D surface area: a texture artifact is only
    # as visible as the surface it covers, so hundreds of sub-millimetre fillet / ball-corner
    # slivers must not outvote the faces that carry the texture.
    if len(td) and w3.sum() > 0:
        td_mean = float(np.average(td, weights=w3))
        td_cv = float(np.sqrt(np.average((td - td_mean) ** 2, weights=w3)) / td_mean * 100.0) if td_mean > 0 else 0.0
    else:
        td_mean = float(td.mean()) if len(td) else 0.0
        td_cv = float(td.std() / td_mean * 100.0) if td_mean > 0 else 0.0

    stats.update({
        "valid_tris": n_valid,
        "angle_stretch": _summ(K, w=w3),
        "area_stretch": _summ(S, w=w3),
        # Mirrors Blender's own UV-editor stretch display (a plain per-face mean): unweighted.
        "blender_area_distortion": _summ(Bl, ("mean", "p95", "max")),
        "flipped_tris": flipped, "flipped_pct": 100.0 * flipped / n,
        "zero_area_uv_tris": zero, "zero_area_pct_3d": zero_area_pct,
        "degenerate_3d_tris": int(t["deg3"].sum()),
        "out_of_bounds_tris": oob, "uv_bounds": uv_bounds, "uv_spill": spill,
        "overlap_pct": cov["overlap_pct"], "packing_efficiency": cov["packing_efficiency"],
        "raster_size": cov["raster_size"],
        "uv_area_sum": float(t["a2"][v].sum()),
        "percentiles": "3d_area_weighted",
        "texel_density": {
            "median": _pct(td, 50.0, w3) if len(td) else 0.0,
            "min": float(td.min()) if len(td) else 0.0,
            "max": float(td.max()) if len(td) else 0.0,
            "area_weighted_mean": td_mean,
            "p05": _pct(td, 5, w3), "p95": _pct(td, 95, w3),
            "cv_pct": td_cv,
            "unit": "px/m",
        },
        "islands": n_islands,
    })

    # --- verdict rules -----------------------------------------------------
    if flipped:
        fails.append({"code": "UV_FLIPPED_FACES", "object": name, "value": flipped, "limit": 0,
                      "message": f"{flipped}/{n} tris ({100.0 * flipped / n:.1f}%) have inverted UV winding",
                      "fix": "B.smart_unwrap_and_pack(obj) (never bpy.ops.uv.cube_project)"})
    if zero:
        item = {"code": "UV_ZERO_AREA", "object": name, "value": zero, "limit": 0,
                "message": f"{zero} collapsed UV tris ({zero_area_pct:.2f}% of surface)",
                "fix": "B.smart_unwrap_and_pack(obj) (mark seams on closed shells)"}
        (fails if (zero > 2 or zero_area_pct > 0.2) else warns).append(item)
    if n_valid:
        kp95, sp95 = stats["angle_stretch"]["p95"], stats["area_stretch"]["p95"]
        kmed = stats["angle_stretch"]["median"]
        if kp95 > angle_p95_limit:
            fails.append({"code": "UV_ANGLE_STRETCH", "object": name, "value": round(kp95, 4),
                          "limit": angle_p95_limit,
                          "message": f"conformal stretch p95 {kp95:.3f} (median {kmed:.3f})",
                          "fix": ("B.apply_scale(obj); B.smart_unwrap_and_pack(obj)"
                                  if scale["scale_ratio"] > 1.02 else
                                  "B.smart_unwrap_and_pack(obj, method='ANGLE_BASED')")})
        elif kmed > 1.0 + (angle_p95_limit - 1.0) / 3.0:
            warns.append({"code": "UV_ANGLE_STRETCH", "object": name, "value": round(kmed, 4),
                          "limit": round(1.0 + (angle_p95_limit - 1.0) / 3.0, 4),
                          "message": f"conformal stretch median {kmed:.3f}",
                          "fix": "B.smart_unwrap_and_pack(obj)"})
        bmean = stats["blender_area_distortion"]["mean"]
        if sp95 > area_p95_limit:
            fails.append({"code": "UV_AREA_STRETCH", "object": name, "value": round(sp95, 4),
                          "limit": area_p95_limit,
                          "message": f"area stretch p95 {sp95:.3f} (Blender mean {bmean:.3f})",
                          "fix": "B.smart_unwrap_and_pack(obj, method='MINIMUM_STRETCH')"})
        elif bmean > 0.15:
            warns.append({"code": "UV_AREA_STRETCH", "object": name, "value": round(bmean, 4),
                          "limit": 0.15, "message": f"Blender area distortion mean {bmean:.3f}",
                          "fix": "B.smart_unwrap_and_pack(obj, method='MINIMUM_STRETCH')"})
        cv = stats["texel_density"]["cv_pct"]
        if cv > 30.0:
            warns.append({"code": "UV_TEXEL_DENSITY", "object": name, "value": round(cv, 2),
                          "limit": 30.0, "message": f"texel density CV {cv:.1f}%",
                          "fix": "bpy.ops.uv.average_islands_scale() via B.smart_unwrap_and_pack(obj)"})
    ov = cov["overlap_pct"]
    if ov > overlap_pct_limit:
        fails.append({"code": "UV_OVERLAP", "object": name, "value": round(ov, 3),
                      "limit": overlap_pct_limit, "message": f"{ov:.2f}% of covered UV pixels overlap",
                      "fix": "B.smart_unwrap_and_pack(obj) (re-pack islands)"})
    elif ov > 0.0:
        warns.append({"code": "UV_OVERLAP", "object": name, "value": round(ov, 3), "limit": 0.0,
                      "message": f"{ov:.3f}% of covered UV pixels overlap",
                      "fix": "bpy.ops.uv.pack_islands(margin=0.015)"})
    if oob:
        # blenduh.geometry STRIP layouts tile on purpose (u wraps 0..1, v = metric arc length):
        # outside [0,1] is the design there, so it is a warning (bake with uv_fit="ATLAS").
        tiling = C.get_tag(obj, "uv_layout") == "STRIP"
        item = {"code": "UV_OUT_OF_BOUNDS", "object": name, "value": oob, "limit": 0,
                "message": f"{oob} tris outside [0,1] (spill {spill:.3f})"
                           + (" - tiling STRIP layout" if tiling else ""),
                "fix": ("rebuild with uv_fit='ATLAS' before baking" if tiling else
                        "B.smart_unwrap_and_pack(obj) (ignore if the texture tiles on purpose)")}
        (fails if spill > _OOB_SIGNIFICANT and not tiling else warns).append(item)
    if n_valid and cov["packing_efficiency"] < 35.0 and not oob:
        warns.append({"code": "UV_LOW_PACKING", "object": name,
                      "value": round(cov["packing_efficiency"], 2), "limit": 35.0,
                      "fix": "bpy.ops.uv.pack_islands(margin=0.015, scale=True)"})
    return C.make_verdict(fails, warns, stats)


# ---------------------------------------------------------------------------
# 2. smart_unwrap_and_pack (+ automatic seam marking)
# ---------------------------------------------------------------------------

def _edge_faces(topo, n_edges):
    """Per mesh edge: (count, first loop, second loop) of adjacent loops."""
    le = topo["le"]
    cnt = np.bincount(le, minlength=n_edges)
    order = np.argsort(le, kind="stable")
    se = le[order]
    first = np.full(n_edges, -1, np.int64)
    second = np.full(n_edges, -1, np.int64)
    starts = np.searchsorted(se, np.arange(n_edges), side="left")
    has1 = cnt >= 1
    first[has1] = order[starts[has1]]
    has2 = cnt >= 2
    second[has2] = order[starts[has2] + 1]
    return cnt, first, second


def _region_topology(topo, seams, cnt, first, second):
    """Regions (face sets joined across non-seam manifold edges) and their cut-surface
    vertex classes (loops joined at a shared vertex across non-seam edges)."""
    lv, le, lp, nxt = topo["lv"], topo["le"], topo["lp"], topo["next"]
    npoly, nl = len(topo["starts"]), len(lv)
    inner = (cnt == 2) & ~seams
    e_in = np.nonzero(inner)[0]
    a, b = first[e_in], second[e_in]
    reg, n_reg = _components(npoly, lp[a], lp[b])
    an, bn = nxt[a], nxt[b]
    b_at_a0 = np.where(lv[b] == lv[a], b, bn)
    b_at_a1 = np.where(lv[b] == lv[an], b, bn)
    cls, n_cls = _components(nl, np.concatenate([a, an]), np.concatenate([b_at_a0, b_at_a1]))
    return reg, n_reg, cls, n_cls, inner


def _region_chi(topo, reg, n_reg, cls, inner):
    """Euler characteristic of every cut region and its boundary loop count."""
    le, lp, nxt = topo["le"], topo["lp"], topo["next"]
    loop_reg = reg[lp]
    F = np.bincount(reg, minlength=n_reg)
    cls_reg = np.full(cls.max() + 1 if len(cls) else 0, -1, np.int64)
    cls_reg[cls] = loop_reg
    V = np.bincount(cls_reg[cls_reg >= 0], minlength=n_reg)
    is_inner_loop = inner[le]
    # inner edges are seen by 2 loops (count half each); boundary sides count once
    E2 = np.bincount(loop_reg, weights=np.where(is_inner_loop, 1.0, 2.0), minlength=n_reg)
    E = np.rint(E2 / 2.0).astype(np.int64)
    chi = V - E + F
    # boundary components per region: join classes along boundary edge-sides
    bl = np.nonzero(~is_inner_loop)[0]
    ncls = len(cls_reg)
    bcomp, _ = _components(ncls, cls[bl], cls[nxt[bl]])
    on_b = np.zeros(ncls, bool)
    on_b[cls[bl]] = True
    nb = np.zeros(n_reg, np.int64)
    if on_b.any():
        pairs = np.unique(np.stack([cls_reg[on_b], bcomp[on_b]], 1), axis=0)
        nb = np.bincount(pairs[:, 0], minlength=n_reg)
    return chi, nb, bcomp, on_b, cls_reg


def _plane_cut(topo, co, reg, r, seams, cnt, first, second, poly_centers):
    """Mark seams where region ``r`` crosses its mid plane along its longest bbox axis."""
    faces = np.nonzero(reg == r)[0]
    c = poly_centers[faces]
    ext = c.max(0) - c.min(0)
    axis = 2 if ext[2] >= 0.98 * ext.max() else int(np.argmax(ext))
    mid = 0.5 * (c[:, axis].max() + c[:, axis].min())
    side = poly_centers[:, axis] >= mid
    lp = topo["lp"]
    e = np.nonzero((cnt == 2) & ~seams)[0]
    pa, pb = lp[first[e]], lp[second[e]]
    cut = e[(reg[pa] == r) & (reg[pb] == r) & (side[pa] != side[pb])]
    seams[cut] = True
    return len(cut)


def _path_cut(topo, co, cls, cls_reg, r, inner, seams, bcomp, on_b, source="boundary"):
    """Shortest interior path (Dijkstra on 3D edge length) inside region ``r`` from one
    boundary component to another (or, for a closed region, between its two extreme
    vertices along its longest axis). Marks the path edges as seams; returns edge count."""
    lv, le, nxt = topo["lv"], topo["le"], topo["next"]
    loops = np.nonzero(cls_reg[cls] == r)[0]
    il = loops[inner[le[loops]]]
    ca, cb = cls[il], cls[nxt[il]]
    w = np.linalg.norm(co[lv[il]] - co[lv[nxt[il]]], axis=1)
    adj = {}
    for x, y, d, e in zip(ca.tolist(), cb.tolist(), w.tolist(), le[il].tolist()):
        adj.setdefault(x, []).append((y, d, e))
        adj.setdefault(y, []).append((x, d, e))
    rcls = np.unique(cls[loops])
    if source == "boundary":
        bc = rcls[on_b[rcls]]
        if not len(bc):
            return 0
        comps = bcomp[bc]
        c0 = comps.min()
        srcs = bc[comps == c0].tolist()
        targets = set(bc[comps != c0].tolist())
    else:
        pos = {}
        for li in loops.tolist():
            pos.setdefault(int(cls[li]), co[lv[li]])
        keys = list(pos)
        P = np.array([pos[k] for k in keys])
        ext = P.max(0) - P.min(0)
        axis = 2 if ext[2] >= 0.98 * ext.max() else int(np.argmax(ext))
        srcs = [keys[int(np.argmin(P[:, axis]))]]
        targets = {keys[int(np.argmax(P[:, axis]))]}
    if not targets:
        return 0
    dist = {s: 0.0 for s in srcs}
    prev = {}
    heap = [(0.0, s) for s in srcs]
    heapq.heapify(heap)
    hit = None
    while heap:
        d, u = heapq.heappop(heap)
        if d > dist.get(u, math.inf):
            continue
        if u in targets:
            hit = u
            break
        for v, wd, e in adj.get(u, ()):
            nd = d + wd
            if nd < dist.get(v, math.inf):
                dist[v] = nd
                prev[v] = (u, e)
                heapq.heappush(heap, (nd, v))
    if hit is None:
        return 0
    k = 0
    while hit in prev:
        hit, e = prev[hit]
        seams[e] = True
        k += 1
    return k


def _auto_seams(me, angle_limit_deg, max_iter=8) -> dict:
    """Mark seams on a mesh that has none so every region unwraps as a topological disk.

    1. edges whose face-normal angle exceeds ``angle_limit_deg`` become seams;
    2. closed regions (no boundary) get an equatorial plane cut across their longest axis
       (or a pole-to-pole meridian path if the plane cut finds no edge);
    3. regions with several boundary loops (annuli, cut tori) get shortest boundary-to-
       boundary meridian paths, until every region has Euler characteristic 1 (a disk).
    """
    topo = _loop_topology(me)
    ne, npoly = len(me.edges), len(me.polygons)
    seams = np.zeros(ne, bool)
    info = {"sharp": 0, "plane_cuts": 0, "path_cuts": 0, "disk_regions": 0, "non_disk_regions": 0}
    if not npoly:
        return info
    nv = len(me.vertices)
    co = np.empty(nv * 3, np.float64)
    me.vertices.foreach_get("co", co)
    co = co.reshape(nv, 3)
    pn = np.empty(npoly * 3, np.float64)
    me.polygons.foreach_get("normal", pn)
    pn = pn.reshape(npoly, 3)
    pc = np.empty(npoly * 3, np.float64)
    me.polygons.foreach_get("center", pc)
    pc = pc.reshape(npoly, 3)
    cnt, first, second = _edge_faces(topo, ne)
    lp = topo["lp"]
    m2 = cnt == 2
    dots = np.einsum("ij,ij->i", pn[lp[first[m2]]], pn[lp[second[m2]]])
    ang = np.degrees(np.arccos(np.clip(dots, -1.0, 1.0)))
    sharp = np.zeros(ne, bool)
    sharp[np.nonzero(m2)[0][ang > float(angle_limit_deg)]] = True
    sharp |= cnt > 2  # non-manifold fins
    seams |= sharp
    info["sharp"] = int(sharp.sum())
    for _ in range(max_iter):
        reg, n_reg, cls, _, inner = _region_topology(topo, seams, cnt, first, second)
        chi, nb, bcomp, on_b, cls_reg = _region_chi(topo, reg, n_reg, cls, inner)
        bad = [r for r in range(n_reg) if chi[r] != 1]
        if not bad:
            break
        changed = 0
        for r in bad:
            if nb[r] == 0:
                k = _plane_cut(topo, co, reg, r, seams, cnt, first, second, pc)
                info["plane_cuts"] += int(k > 0)
                if k == 0:
                    k = _path_cut(topo, co, cls, cls_reg, r, inner, seams, bcomp, on_b, "poles")
                    info["path_cuts"] += int(k > 0)
            elif nb[r] >= 2:
                k = _path_cut(topo, co, cls, cls_reg, r, inner, seams, bcomp, on_b, "boundary")
                info["path_cuts"] += int(k > 0)
            else:
                k = 0  # genus>0 with one boundary: leave to the smart_project fallback
            changed += k
        if not changed:
            break
    reg, n_reg, cls, _, inner = _region_topology(topo, seams, cnt, first, second)
    chi, *_ = _region_chi(topo, reg, n_reg, cls, inner)
    info["disk_regions"] = int((chi == 1).sum())
    info["non_disk_regions"] = int((chi != 1).sum())
    me.edges.foreach_set("use_seam", seams)
    me.update()
    info["seams_marked"] = int(seams.sum())
    return info


def _score(v):
    s = v.get("stats", {})
    if "angle_stretch" not in s or s.get("valid_tris", 0) == 0:
        return math.inf
    return (s["angle_stretch"]["p95"] + s["area_stretch"]["p95"] + s["flipped_pct"]
            + s["zero_area_pct_3d"] + s["overlap_pct"] / 10.0)


def _run_uv_ops(obj, method, angle_limit_deg, island_margin, iterations):
    """Enter Edit Mode on ``obj`` alone, select all, unwrap + average + pack, back to Object."""
    angle = math.radians(min(89.0, max(1.0, float(angle_limit_deg))))
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        bpy.ops.mesh.select_all(action="SELECT")
        if method == "SMART_PROJECT":
            bpy.ops.uv.smart_project(angle_limit=angle, island_margin=float(island_margin),
                                     rotate_method="AXIS_ALIGNED", correct_aspect=True)
        else:
            kw = dict(method=method, iterations=int(iterations), margin=float(island_margin),
                      fill_holes=True, correct_aspect=True)
            if method == "MINIMUM_STRETCH":
                kw["no_flip"] = True
            bpy.ops.uv.unwrap(**kw)
        bpy.ops.uv.average_islands_scale()
        bpy.ops.uv.pack_islands(margin=float(island_margin), rotate=True, scale=True,
                                margin_method="SCALED")
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")


def smart_unwrap_and_pack(obj, method="MINIMUM_STRETCH", angle_limit_deg=66.0,
                          island_margin=0.015, respect_authored=True, iterations=10) -> dict:
    """Unwrap + pack ``obj`` and report ``{"before", "after", "improved", ...}``.

    * ``respect_authored``: objects tagged ``obj["blenduh_uv_authored"] = True`` whose UVs
      already pass ``analyze_uvs`` are left untouched (``skipped_authored=True``).
    * Scale is applied first (``_compat.apply_scale``); a ``'UVMap'`` layer is created when
      the mesh has none.
    * For ``MINIMUM_STRETCH`` (SLIM) / ``ANGLE_BASED`` / ``CONFORMAL`` on a mesh with no
      seams, seams are auto-marked (sharp edges > ``angle_limit_deg``, equatorial cut on
      closed smooth shells, meridian cuts on annuli) so unwrap never silently fails.
      ``SMART_PROJECT`` uses ``smart_project(angle_limit=radians(angle_limit_deg))``.
    * ``average_islands_scale`` + ``pack_islands(margin=island_margin)`` run with
      ``use_uv_select_sync = True`` (previous value restored). If the solve leaves > 5%
      collapsed UV area, it falls back to ``SMART_PROJECT`` (reported in ``fallback``).
    """
    method = str(method).upper()
    if method not in UNWRAP_METHODS:
        raise ValueError(f"method must be one of {UNWRAP_METHODS}; got {method!r}")
    if obj.type != "MESH":
        raise TypeError(f"smart_unwrap_and_pack needs a MESH object, got {obj.type} ({obj.name}).")

    before = analyze_uvs(obj)
    if respect_authored and bool(C.get_tag(obj, "uv_authored", False)) and before["ok"]:
        return {"object": obj.name, "skipped_authored": True, "before": before, "after": before,
                "improved": False, "method": None, "seams": None, "fallback": None}

    ctx = bpy.context
    view_layer = ctx.view_layer
    ts = ctx.scene.tool_settings
    prev_sync = ts.use_uv_select_sync
    prev_active = view_layer.objects.active
    prev_sel = [o for o in view_layer.objects if o.select_get()]
    prev_mode = obj.mode
    seam_info = None
    fallback = None
    t0 = time.perf_counter()
    try:
        if ctx.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        C.apply_scale(obj)
        me = obj.data
        created_layer = False
        if len(me.uv_layers) == 0:
            me.uv_layers.new(name="UVMap")
            created_layer = True
        if me.uv_layers.active is None:
            me.uv_layers.active = me.uv_layers[0]

        if method != "SMART_PROJECT":
            has_seam = np.zeros(len(me.edges), bool)
            if len(me.edges):
                me.edges.foreach_get("use_seam", has_seam)
            if not has_seam.any():
                seam_info = _auto_seams(me, angle_limit_deg)
            else:
                seam_info = {"seams_marked": int(has_seam.sum()), "existing": True}

        for o in list(view_layer.objects):
            if o.select_get():
                o.select_set(False)
        obj.select_set(True)
        view_layer.objects.active = obj
        ts.use_uv_select_sync = True

        _run_uv_ops(obj, method, angle_limit_deg, island_margin, iterations)
        if C.has_tag(obj, "uv_layout"):  # re-packed into [0,1]^2: no longer a tiling strip
            obj["blenduh_uv_layout"] = "PACKED"
        after = analyze_uvs(obj)
        zs = after["stats"].get("zero_area_pct_3d", 0.0)
        if method != "SMART_PROJECT" and (zs > 5.0 or after["stats"].get("valid_tris", 0) == 0):
            fallback = "SMART_PROJECT"
            _run_uv_ops(obj, "SMART_PROJECT", angle_limit_deg, island_margin, iterations)
            after = analyze_uvs(obj)
    finally:
        ts.use_uv_select_sync = prev_sync
        if obj.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        for o in list(view_layer.objects):
            o.select_set(o in prev_sel)
        if prev_active is not None and prev_active.name in view_layer.objects:
            view_layer.objects.active = prev_active
        if prev_mode != "OBJECT" and view_layer.objects.active == obj:
            try:
                bpy.ops.object.mode_set(mode=prev_mode)
            except RuntimeError:
                pass

    sb, sa = _score(before), _score(after)
    improved = (len(after["fails"]) < len(before["fails"])) or (
        len(after["fails"]) <= len(before["fails"]) and sa < sb - 1e-6)

    def brief(v):
        s = v["stats"]
        if "angle_stretch" not in s:
            return {"ok": v["ok"], "uv": None}
        return {"ok": v["ok"], "angle_p95": s["angle_stretch"]["p95"],
                "area_p95": s["area_stretch"]["p95"], "flipped": s["flipped_tris"],
                "overlap_pct": s["overlap_pct"], "td_cv_pct": s["texel_density"]["cv_pct"],
                "islands": s["islands"]}

    return {"object": obj.name, "skipped_authored": False, "method": method, "fallback": fallback,
            "uv_layer_created": created_layer, "seams": seam_info, "before": before, "after": after,
            "improved": bool(improved), "summary": {"before": brief(before), "after": brief(after)},
            "seconds": round(time.perf_counter() - t0, 3)}


# ---------------------------------------------------------------------------
# 3. rasterize_uv_layout (pure numpy PNG)
# ---------------------------------------------------------------------------

def _island_palette(n):
    """Distinct muted RGB uint8 colors (golden-ratio hue walk)."""
    h = (np.arange(n) * 0.61803398875 + 0.12) % 1.0
    s, v = 0.42, 0.78
    i = np.floor(h * 6).astype(int) % 6
    f = h * 6 - np.floor(h * 6)
    p, q, t = v * (1 - s), v * (1 - s * f), v * (1 - s * (1 - f))
    vv = np.full(n, v)
    pp, qq, tt = np.full(n, p), q, t
    r = np.choose(i, [vv, qq, pp, pp, tt, vv])
    g = np.choose(i, [tt, vv, vv, qq, pp, pp])
    b = np.choose(i, [pp, pp, tt, vv, vv, qq])
    return np.clip(np.rint(np.stack([r, g, b], 1) * 255), 0, 255).astype(np.uint8)


def _draw_segments(canvas, p0, p1, color, alpha=1.0):
    """Draw 1-px line segments (top-down pixel coords) with vectorized point sampling."""
    if not len(p0):
        return
    H, W = canvas.shape[:2]
    d = p1 - p0
    n = np.maximum(1, np.ceil(np.abs(d).max(axis=1)).astype(np.int64) + 1)
    n = np.minimum(n, 4 * max(H, W))
    seg = np.repeat(np.arange(len(p0)), n)
    tpar = (np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)) / np.repeat(np.maximum(n - 1, 1), n)
    pts = p0[seg] + d[seg] * tpar[:, None]
    xi = np.rint(pts[:, 0]).astype(np.int64)
    yi = np.rint(pts[:, 1]).astype(np.int64)
    ok = (xi >= 0) & (xi < W) & (yi >= 0) & (yi < H)
    xi, yi = xi[ok], yi[ok]
    col = np.array(color[:3], np.float32)
    if alpha >= 1.0:
        canvas[yi, xi, :3] = col.astype(np.uint8)
    else:
        cur = canvas[yi, xi, :3].astype(np.float32)
        canvas[yi, xi, :3] = np.rint(cur * (1 - alpha) + col * alpha).astype(np.uint8)


def _layout_canvas(g, t, size, name):
    """Return (top-down RGBA uint8 canvas, summary dict) for a gathered mesh."""
    size = int(size)
    img = np.zeros((size, size, 4), np.uint8)
    img[..., :3] = (30, 31, 36)
    img[..., 3] = 255
    # 0.1 grid + tile border
    for k in range(11):
        c = int(round(k / 10 * (size - 1)))
        shade = (70, 72, 80) if k in (0, 10) else (44, 45, 52)
        img[:, c, :3] = shade
        img[c, :, :3] = shade
    labels, n_isl = _uv_islands(g["topo"], g["uv"])
    pal = _island_palette(max(1, n_isl))
    keep = ~t["deg3"]
    tri_ids = np.nonzero(keep)[0]
    pix, tri = _raster_tris(t["U"][keep], size)
    tri = tri_ids[tri]
    flat = img.reshape(-1, 4)
    rows = size - 1 - pix // size            # v-up -> top-down
    fidx = rows * size + pix % size
    count = np.bincount(fidx, minlength=size * size) if len(fidx) else np.zeros(size * size, np.int64)
    flat[fidx, :3] = pal[labels[g["tri_poly"][tri]]]
    over = count > 1
    flat[over, :3] = (235, 30, 30)
    fl = t["flipped"][tri]
    flat[fidx[fl], :3] = (245, 20, 220)
    # overlaps on top of flips as red diagonal hatching so both defects stay visible
    yy, xx = np.divmod(np.arange(size * size), size)
    hatch = over & (((xx + yy) // max(3, size // 170)) % 2 == 0)
    flat[hatch, :3] = (235, 30, 30)
    covered = int((count >= 1).sum())
    # wireframe: polygon edges (not triangulation diagonals)
    topo, uv = g["topo"], g["uv"]
    p0 = np.stack([uv[:, 0] * (size - 1), (1.0 - uv[:, 1]) * (size - 1)], 1)
    p1 = p0[topo["next"]]
    _draw_segments(img, p0, p1, (12, 12, 14), alpha=0.75)
    # zero-area tris: magenta outlines
    z = np.nonzero(t["zero"])[0]
    if len(z):
        U = t["U"][z]
        q = np.stack([U[..., 0] * (size - 1), (1.0 - U[..., 1]) * (size - 1)], -1)
        for i0, i1 in ((0, 1), (1, 2), (2, 0)):
            _draw_segments(img, q[:, i0], q[:, i1], (245, 20, 220))
    summ = {
        "islands": int(n_isl), "flipped_tris": int(t["flipped"].sum()),
        "zero_area_uv_tris": int(t["zero"].sum()),
        "overlap_pct": 100.0 * int(over.sum()) / covered if covered else 0.0,
        "packing_efficiency": 100.0 * covered / (size * size), "size": size,
    }
    return img, summ


def rasterize_uv_layout(obj, output_path, uv_layer=None, size=1024) -> dict:
    """Write a pure-numpy 2D UV layout PNG of ``obj`` (no Blender render).

    Islands get distinct muted colors, pixels covered by > 1 triangle are red, flipped
    triangles magenta (zero-area triangles magenta outlines), polygon edges are drawn as a
    crisp wireframe over the ``[0, 1]`` tile with a 0.1 grid, and a summary header
    (islands / overlap / packing / flips) is stamped above. Returns a summary dict.
    """
    size = max(64, int(size))
    with _EvaluatedMesh(obj) as (ev, me):
        g = _gather(me, ev.matrix_world, uv_layer, _unit_scale())
    if g["uv"] is None:
        raise ValueError(f"rasterize_uv_layout: {obj.name} has no UV layer {uv_layer!r}")
    t = _tri_metrics(g)
    img, summ = _layout_canvas(g, t, size, obj.name)
    scale = max(1, size // 512)
    lines = [
        f"UV LAYOUT {obj.name} [{g['layer_name']}]",
        f"ISLANDS {summ['islands']}  PACK {summ['packing_efficiency']:.1f}%  "
        f"OVERLAP {summ['overlap_pct']:.2f}%  FLIPPED {summ['flipped_tris']}",
        "RED=OVERLAP (HATCHED OVER FLIPS)  MAGENTA=FLIPPED/ZERO",
    ]
    _, lh = C.text_size("X", scale)
    head_h = len(lines) * (lh + 3 * scale) + 6 * scale
    canvas = np.zeros((head_h + size, size, 4), np.uint8)
    canvas[..., :3] = (18, 18, 22)
    canvas[..., 3] = 255
    canvas[head_h:] = img
    for i, line in enumerate(lines):
        C.draw_text_u8(canvas, line, 4 * scale, 3 * scale + i * (lh + 3 * scale),
                       color=(255, 255, 255, 255) if i < 2 else (200, 200, 210, 255),
                       scale=scale, bg=None)
    path = C.save_rgba_u8_png(canvas, output_path)
    return {"path": path, "object": obj.name, "uv_layer": g["layer_name"],
            "width": canvas.shape[1], "height": canvas.shape[0], **summ}


# ---------------------------------------------------------------------------
# 4. render_uv_diagnostic
# ---------------------------------------------------------------------------

def _face_heat(obj, uv_name):
    """Per-polygon (stretch, bad) on the ORIGINAL mesh in world space for the heatmap."""
    g = _gather(obj.data, obj.matrix_world, uv_name, 1.0)
    if g["uv"] is None:
        return None, None, g
    npoly = g["n_polys"]
    t = _tri_metrics(g)
    comb = np.where(t["valid"], np.maximum(t["K"], t["S"]), 1.0)
    comb = np.nan_to_num(comb, nan=10.0, posinf=10.0)
    stretch = np.ones(npoly)
    np.maximum.at(stretch, g["tri_poly"], comb)
    bad = np.zeros(npoly, bool)
    np.logical_or.at(bad, g["tri_poly"], t["flipped"] | t["zero"])
    return stretch, bad, g


def _make_checker_material(uv_name, res=1024):
    img = bpy.data.images.new("Blenduh_UVColorGrid", width=res, height=res, alpha=False)
    img.generated_type = "COLOR_GRID"          # must be set after creation in 5.3.1
    mat = bpy.data.materials.new("Blenduh_UVCheckerMat")
    nt = C.ensure_material_nodes(mat)
    nt.nodes.clear()
    n_uv = nt.nodes.new("ShaderNodeUVMap")
    n_uv.uv_map = uv_name or ""
    n_tex = nt.nodes.new("ShaderNodeTexImage")
    n_tex.image = img
    n_tex.interpolation = "Closest"
    # Facing-based fake shading keeps form readable with zero scene lights.
    n_lw = nt.nodes.new("ShaderNodeLayerWeight")
    n_lw.inputs["Blend"].default_value = 0.5
    n_shade = C.new_mix_node(nt, data_type="RGBA", blend_type="MULTIPLY", factor=0.45)
    nt.links.new(n_tex.outputs["Color"], C.mix_socket(n_shade, "A"))
    n_inv = nt.nodes.new("ShaderNodeInvert")
    nt.links.new(n_lw.outputs["Facing"], n_inv.inputs["Color"])
    nt.links.new(n_inv.outputs["Color"], C.mix_socket(n_shade, "B"))
    n_emit = nt.nodes.new("ShaderNodeEmission")
    n_emit.inputs["Strength"].default_value = 1.0
    nt.links.new(C.mix_socket(n_shade, "Result"), n_emit.inputs["Color"])
    n_bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    n_bsdf.inputs["Roughness"].default_value = 0.6
    nt.links.new(n_tex.outputs["Color"], n_bsdf.inputs["Base Color"])
    n_mixs = nt.nodes.new("ShaderNodeMixShader")
    n_mixs.inputs["Fac"].default_value = 0.85     # 85% unlit checker, 15% lit Principled
    nt.links.new(n_bsdf.outputs["BSDF"], n_mixs.inputs[1])
    nt.links.new(n_emit.outputs["Emission"], n_mixs.inputs[2])
    n_out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(n_mixs.outputs["Shader"], n_out.inputs["Surface"])
    return mat, img


def _make_heatmap_material(attr_name):
    mat = bpy.data.materials.new("Blenduh_UVStretchMat")
    nt = C.ensure_material_nodes(mat)
    nt.nodes.clear()
    n_attr = nt.nodes.new("ShaderNodeAttribute")
    n_attr.attribute_type = "GEOMETRY"
    n_attr.attribute_name = attr_name
    n_emit = nt.nodes.new("ShaderNodeEmission")
    n_emit.inputs["Strength"].default_value = 1.0
    nt.links.new(n_attr.outputs["Color"], n_emit.inputs["Color"])
    n_out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(n_emit.outputs["Emission"], n_out.inputs["Surface"])
    return mat


def _frame_camera(scene, obj, cam_obj, size):
    lo, hi = C.evaluated_world_bounds([obj])
    lo, hi = np.array(lo), np.array(hi)
    center = 0.5 * (lo + hi)
    radius = max(1e-4, 0.5 * float(np.linalg.norm(hi - lo)))
    az, el = math.radians(35.0), math.radians(28.0)
    d = np.array([math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el)])
    cam = cam_obj.data
    cam.lens = 50.0
    cam.sensor_width = 36.0
    cam.sensor_fit = "AUTO"
    half_fov = 2.0 * math.atan(18.0 / 50.0) * 0.5
    dist = radius / math.sin(half_fov) * 1.08
    cam.clip_start = max(1e-4, dist - radius * 2.0) * 0.5
    cam.clip_end = dist + radius * 4.0
    loc = center + d * dist
    cam_obj.location = loc.tolist()
    from mathutils import Vector
    cam_obj.rotation_euler = (Vector(center.tolist()) - Vector(loc.tolist())).to_track_quat("-Z", "Y").to_euler()


def _render_panel(scene, path):
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True, scene=scene.name)
    return C.load_image_rgba_u8(path)


def _draw_legend(tile):
    """Stamp a compact stretch legend on the bottom of a heatmap tile (in place)."""
    H, W = tile.shape[:2]
    scale = max(1, H // 360)
    entries = [("1.0", 1.0, False), ("1.25", 1.25, False), ("1.6", 1.6, False),
               ("2.2+", 2.2, False), ("FLIP", 1.0, True)]
    _, th = C.text_size("X", scale)
    sw = 6 * scale + th
    y = H - th - 8 * scale
    x = 8 * scale
    for label, val, flip in entries:
        rgb = stretch_to_color([val], [flip])[0]
        srgb = [int(round(C.linear_to_srgb(c) * 255)) for c in rgb]
        C.draw_rect_u8(tile, x - 2, y - 2, sw + 4, th + 4, (0, 0, 0, 255))
        C.draw_rect_u8(tile, x, y, sw, th, (*srgb, 255))
        x += sw + 4 * scale
        box = C.draw_text_u8(tile, label, x, y, scale=scale, bg=(0, 0, 0, 170), pad=2)
        x = box[0] + box[2] + 6 * scale


def render_uv_diagnostic(obj, output_path, mode="BOTH", quality="draft", layout_2d_path=None) -> dict:
    """Render UV diagnostics for ``obj`` and save a labeled side-by-side PNG.

    ``mode``: ``"CHECKER"`` (COLOR_GRID image through ``ShaderNodeUVMap`` on the inspected
    UV layer), ``"HEATMAP"`` (per-face ``max(K, area stretch)`` written to a ``CORNER`` +
    ``FLOAT_COLOR`` attribute ``BlenduhUVStretch``: 1.0 blue, 1.25 green, 1.6 yellow,
    >= 2.2 red, magenta = flipped / zero-area; ``ShaderNodeAttribute -> Emission``) or
    ``"BOTH"``. ``layout_2d_path`` additionally writes ``rasterize_uv_layout`` there and
    adds it as a third ``2D UV LAYOUT`` panel.

    Rendering happens in an isolated temporary scene (Cycles, ``Standard`` view transform,
    look ``None``, no denoiser => bit-exact diagnostic colors); the object's material slots,
    active color attribute and the user's scene color management are saved and restored in
    ``finally``, and every temporary datablock is removed.
    """
    mode = str(mode).upper()
    if mode == "STRETCH":
        mode = "HEATMAP"
    if mode not in ("CHECKER", "HEATMAP", "BOTH"):
        raise ValueError(f"mode must be CHECKER, HEATMAP or BOTH; got {mode!r}")
    tier = (quality or "draft").lower()
    if tier not in _PANEL_SIZE:
        raise ValueError(f"quality must be one of {list(_PANEL_SIZE)}; got {quality!r}")
    if obj.type != "MESH":
        raise TypeError(f"render_uv_diagnostic needs a MESH object, got {obj.type} ({obj.name}).")

    t0 = time.perf_counter()
    verdict = analyze_uvs(obj)
    uv_name = verdict["stats"].get("uv_layer")
    p95 = (verdict["stats"].get("angle_stretch") or {}).get("p95")
    ap95 = (verdict["stats"].get("area_stretch") or {}).get("p95")
    side = _PANEL_SIZE[tier]

    user_scene = bpy.context.scene
    vs, ds = user_scene.view_settings, user_scene.display_settings
    saved_cm = {"view_transform": vs.view_transform, "look": vs.look, "exposure": vs.exposure,
                "gamma": vs.gamma, "display_device": ds.display_device}
    me = obj.data
    saved_slots = []
    added_slot = False
    saved_active_color = getattr(me.color_attributes, "active_color_name", None)
    saved_default_color = getattr(me.color_attributes, "default_color_name", None)
    attr_name = "BlenduhUVStretch"
    prior_attr = None
    if attr_name in me.color_attributes:
        a = me.color_attributes[attr_name]
        prior_attr = (a.data_type, a.domain, np.empty(len(a.data) * 4, np.float32))
        a.data.foreach_get("color", prior_attr[2])
    tmp_dir = tempfile.mkdtemp(prefix="blenduh_uvdiag_")
    temp = {"materials": [], "images": [], "scene": None, "camera": None, "world": None}
    panels, labels = [], []
    try:
        # --- isolated render scene ---
        sc = bpy.data.scenes.new("Blenduh_UVDiagScene")
        temp["scene"] = sc
        sc.collection.objects.link(obj)
        cam_data = bpy.data.cameras.new("Blenduh_UVDiagCam")
        cam = bpy.data.objects.new("Blenduh_UVDiagCam", cam_data)
        temp["camera"] = (cam, cam_data)
        sc.collection.objects.link(cam)
        sc.camera = cam
        world = bpy.data.worlds.new("Blenduh_UVDiagWorld")
        temp["world"] = world
        wt = C.ensure_world_nodes(world)
        bg = next((n for n in wt.nodes if n.bl_idname == "ShaderNodeBackground"), None)
        if bg is not None:
            bg.inputs["Color"].default_value = (0.045, 0.047, 0.055, 1.0)
            bg.inputs["Strength"].default_value = 1.0
        sc.world = world
        C.configure_render_engine(sc, engine="CYCLES", quality=tier, resolution=(side, side),
                                  samples=_DIAG_SAMPLES[tier])
        sc.cycles.use_denoising = False
        sc.cycles.use_adaptive_sampling = False
        sc.render.use_compositing = False
        C.configure_color_management(sc, view_transform="Standard", look="None", exposure=0.0)
        _frame_camera(sc, obj, cam, side)

        # --- swap material slots to OBJECT-linked diagnostic materials (mesh untouched) ---
        if len(obj.material_slots) == 0:
            # materials.append/pop leaves the object's slot count stale in 5.3.1: use the ops.
            with bpy.context.temp_override(object=obj, active_object=obj):
                bpy.ops.object.material_slot_add()
            added_slot = True
        for slot in obj.material_slots:
            link = slot.link
            slot.link = "OBJECT"
            saved_slots.append((link, slot.material))

        def assign(mat):
            for slot in obj.material_slots:
                slot.link = "OBJECT"
                slot.material = mat

        if mode in ("CHECKER", "BOTH"):
            mat, img = _make_checker_material(uv_name, 1024)
            temp["materials"].append(mat)
            temp["images"].append(img)
            assign(mat)
            panels.append(_render_panel(sc, os.path.join(tmp_dir, "checker.png")))
            labels.append("COLOR_GRID CHECKER")

        if mode in ("HEATMAP", "BOTH"):
            stretch, bad, g = _face_heat(obj, uv_name)
            if stretch is None:
                stretch, bad = np.full(len(me.polygons), 10.0), np.ones(len(me.polygons), bool)
            rgb = stretch_to_color(stretch, bad)
            if attr_name in me.color_attributes:
                me.color_attributes.remove(me.color_attributes[attr_name])
            attr = me.color_attributes.new(attr_name, "FLOAT_COLOR", "CORNER")
            lp = _loop_topology(me)["lp"]
            rgba = np.ones((len(lp), 4), np.float32)
            rgba[:, :3] = rgb[lp]
            attr.data.foreach_set("color", rgba.ravel())
            me.update()
            mat = _make_heatmap_material(attr_name)
            temp["materials"].append(mat)
            assign(mat)
            tile = _render_panel(sc, os.path.join(tmp_dir, "heatmap.png"))
            _draw_legend(tile)
            panels.append(tile)
            labels.append(f"STRETCH HEATMAP (P95={p95:.2f})" if p95 is not None else "STRETCH HEATMAP (NO UV)")

        layout_info = None
        if layout_2d_path:
            if verdict["stats"].get("uv_layer") is not None:
                layout_info = rasterize_uv_layout(obj, layout_2d_path, uv_layer=uv_name, size=1024)
                lay_img = C.load_image_rgba_u8(layout_info["path"])
                panels.append(lay_img[-layout_info["size"]:])  # square tile, drop own header
                labels.append("2D UV LAYOUT")

        status = "OK" if verdict["ok"] else f"{len(verdict['fails'])} FAIL"
        header = (f"UV DIAGNOSTIC {obj.name} [{uv_name}]  {status}  "
                  + (f"ANGLE P95 {p95:.2f}  AREA P95 {ap95:.2f}  "
                     f"FLIP {verdict['stats']['flipped_tris']}  "
                     f"OVERLAP {verdict['stats']['overlap_pct']:.1f}%" if p95 is not None else "NO UVS"))
        sheet = C.compose_grid(panels, cols=len(panels), tile_size=(side, side), labels=labels,
                               header=header)
        path = C.save_rgba_u8_png(sheet, output_path)
    finally:
        # restore material slots (object-level material, then original link)
        for slot, (link, omat) in zip(list(obj.material_slots), saved_slots):
            slot.link = "OBJECT"
            slot.material = omat
            slot.link = link
        if added_slot:
            prev_idx = obj.active_material_index
            obj.active_material_index = len(obj.material_slots) - 1
            with bpy.context.temp_override(object=obj, active_object=obj):
                bpy.ops.object.material_slot_remove()
            obj.active_material_index = min(prev_idx, max(0, len(obj.material_slots) - 1))
        if attr_name in me.color_attributes:
            me.color_attributes.remove(me.color_attributes[attr_name])
        if prior_attr is not None:
            a = me.color_attributes.new(attr_name, prior_attr[0], prior_attr[1])
            a.data.foreach_set("color", prior_attr[2])
        if saved_active_color is not None and saved_active_color in me.color_attributes:
            me.color_attributes.active_color_name = saved_active_color
        if saved_default_color is not None and saved_default_color in me.color_attributes:
            me.color_attributes.default_color_name = saved_default_color
        me.update()
        if temp["scene"] is not None:
            bpy.data.scenes.remove(temp["scene"])
        if temp["camera"] is not None:
            bpy.data.objects.remove(temp["camera"][0])
            bpy.data.cameras.remove(temp["camera"][1])
        if temp["world"] is not None:
            bpy.data.worlds.remove(temp["world"])
        for m in temp["materials"]:
            if m.name in bpy.data.materials:
                bpy.data.materials.remove(m)
        for im in temp["images"]:
            if im.name in bpy.data.images:
                bpy.data.images.remove(im)
        # user scene color management is never touched, but re-assert it defensively
        for k, v in saved_cm.items():
            target = ds if k == "display_device" else vs
            if getattr(target, k) != v:
                C._try_set(target, k, v)
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return {"path": path, "object": obj.name, "mode": mode, "quality": tier,
            "panels": labels, "panel_size": side, "angle_p95": p95, "area_p95": ap95,
            "ok": verdict["ok"], "fails": [f["code"] for f in verdict["fails"]],
            "layout": layout_info, "width": int(sheet.shape[1]), "height": int(sheet.shape[0]),
            "seconds": round(time.perf_counter() - t0, 3)}
