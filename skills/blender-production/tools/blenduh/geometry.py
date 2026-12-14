"""blenduh.geometry — Tool 1: smooth production geometry, placement, arrays, fusion & audit.

Every builder is data-level BMesh (no edit-mode operators), idempotent (reruns replace the
datablock by name via ``_compat.remove_if_exists`` — never ``.001``), works in metres and
degrees, and authors its own right-handed UV map named ``'UVMap'`` (``U x V = +N`` on every
face, zero flipped faces, seam-safe closing quads, arc-length metric ``v``) tagged
``obj["blenduh_uv_authored"] = True``.

Builders:
    rounded_box / create_beveled_box   rounded-corner + edge-filleted box (band + cap UVs)
    chamfered_cylinder                 filleted cylinder, optional diamond/straight knurl
    lathe                              Catmull-Rom revolve, sharp corners, wall thickness
    loft                               skin ordered 3D rings (arc-length UVs, outward normals)
    extrude_profile                    filleted 2D outline extruded along Z
    pipe                               rotation-minimizing (Bishop) frame sweep
    fuse_organic                       voxel-remesh + smooth union of overlapping parts
    emboss_text                        3D text converted to a welded, manifold mesh

Tools:
    array, boolean_cut, place, add_edge_bevel_and_weighted_normals, audit_geometry

Blender 5.x traps handled here: ``bm.loops.layers.uv.verify()`` names the layer ``'Float2'``
(we always create ``'UVMap'``); ``bpy.ops.uv.cube_project`` flips half the faces (we project
analytically); ``Boolean(solver='MANIFOLD')`` returns 0 faces on open shells (we inspect
manifoldness first); ``Mesh.shade_smooth()`` drops sharp edges (we set flags in BMesh);
``use_auto_smooth`` is gone (we use ``set_sharp_from_angle`` + ``WeightedNormal``).
"""

from __future__ import annotations

import math

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from . import _compat as C

__all__ = [
    "rounded_box", "create_beveled_box", "chamfered_cylinder", "lathe", "loft",
    "extrude_profile", "pipe", "fuse_organic", "array", "boolean_cut", "place",
    "emboss_text", "add_edge_bevel_and_weighted_normals", "audit_geometry",
]

UV_NAME = "UVMap"
_TAU = 2.0 * math.pi
_CHART_LAYER = "blenduh_uv_chart"
_MESHABLE = {"MESH", "CURVE", "SURFACE", "FONT", "META"}
_RAY_DIR = Vector((0.2672612, 0.5345225, 0.8017837))  # skewed: avoids grazing axis-aligned edges


# ---------------------------------------------------------------------------
# Small numeric helpers (numpy, 2D/3D polylines)
# ---------------------------------------------------------------------------

def _unit(v):
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-15 else v * 0.0


def _arclen(P: np.ndarray) -> np.ndarray:
    if len(P) < 2:
        return np.zeros(len(P))
    d = np.linalg.norm(np.diff(P, axis=0), axis=1)
    return np.concatenate([[0.0], np.cumsum(d)])


def _dedupe(P: np.ndarray, eps: float, closed: bool = False):
    """Drop consecutive points closer than ``eps``; returns (points, kept indices)."""
    keep = [0]
    for i in range(1, len(P)):
        if np.linalg.norm(P[i] - P[keep[-1]]) > eps:
            keep.append(i)
    if closed and len(keep) > 2 and np.linalg.norm(P[keep[-1]] - P[keep[0]]) <= eps:
        keep.pop()
    return P[keep], keep


def _resample(P: np.ndarray, nseg: int, s0: float | None = None, s1: float | None = None):
    """``nseg + 1`` points evenly spaced by arc length on polyline ``P`` within [s0, s1]."""
    s = _arclen(P)
    s0 = 0.0 if s0 is None else s0
    s1 = s[-1] if s1 is None else s1
    t = np.linspace(s0, s1, int(nseg) + 1)
    return np.stack([np.interp(t, s, P[:, k]) for k in range(P.shape[1])], axis=1)


def _cr_span(p0, p1, p2, p3, ts, alpha=0.5):
    """Centripetal Catmull-Rom (Barry-Goldman) between p1 and p2 at parameters ``ts``."""
    def knot(t, a, b):
        return t + max(float(np.linalg.norm(b - a)), 1e-12) ** alpha
    t0 = 0.0
    t1 = knot(t0, p0, p1)
    t2 = knot(t1, p1, p2)
    t3 = knot(t2, p2, p3)
    t = (t1 + (t2 - t1) * ts)[:, None]
    a1 = (t1 - t) / (t1 - t0) * p0 + (t - t0) / (t1 - t0) * p1
    a2 = (t2 - t) / (t2 - t1) * p1 + (t - t1) / (t2 - t1) * p2
    a3 = (t3 - t) / (t3 - t2) * p2 + (t - t2) / (t3 - t2) * p3
    b1 = (t2 - t) / (t2 - t0) * a1 + (t - t0) / (t2 - t0) * a2
    b2 = (t3 - t) / (t3 - t1) * a2 + (t - t1) / (t3 - t1) * a3
    return (t2 - t) / (t2 - t1) * b1 + (t - t1) / (t2 - t1) * b2


def _catmull_rom(P, per_seg: int = 32, closed: bool = False) -> np.ndarray:
    """Dense centripetal Catmull-Rom polyline through every control point (no overshoot cusps)."""
    P = np.asarray(P, dtype=np.float64)
    n = len(P)
    if n < 2:
        return P.copy()
    if n == 2 and not closed:
        return _resample(P, per_seg)
    if closed:
        Q = np.vstack([P[-1], P, P[0], P[1]])
        spans = n
    else:
        Q = np.vstack([2 * P[0] - P[1], P, 2 * P[-1] - P[-2]])
        spans = n - 1
    ts = np.linspace(0.0, 1.0, per_seg, endpoint=False)
    out = [_cr_span(Q[i], Q[i + 1], Q[i + 2], Q[i + 3], ts) for i in range(spans)]
    out.append((P[0] if closed else P[-1])[None, :])
    return np.vstack(out)


def _tangents(Cpts: np.ndarray) -> np.ndarray:
    T = np.zeros_like(Cpts)
    T[1:-1] = Cpts[2:] - Cpts[:-2]
    T[0] = Cpts[1] - Cpts[0]
    T[-1] = Cpts[-1] - Cpts[-2]
    n = np.linalg.norm(T, axis=1, keepdims=True)
    return T / np.maximum(n, 1e-15)


def _perpendicular(t: np.ndarray) -> np.ndarray:
    ref = np.array([0.0, 0.0, 1.0]) if abs(t[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    return _unit(ref - ref.dot(t) * t)


def _rotation_minimizing_frames(Cpts: np.ndarray, T: np.ndarray):
    """Bishop frames by Wang et al. double reflection: zero twist, no Frenet flips."""
    N = np.zeros_like(Cpts)
    N[0] = _perpendicular(T[0])
    for i in range(len(Cpts) - 1):
        v1 = Cpts[i + 1] - Cpts[i]
        c1 = float(v1.dot(v1))
        if c1 < 1e-24:
            N[i + 1] = N[i]
            continue
        r_l = N[i] - (2.0 / c1) * v1.dot(N[i]) * v1
        t_l = T[i] - (2.0 / c1) * v1.dot(T[i]) * v1
        v2 = T[i + 1] - t_l
        c2 = float(v2.dot(v2))
        n_next = r_l - (2.0 / c2) * v2.dot(r_l) * v2 if c2 > 1e-24 else r_l
        n_next = n_next - n_next.dot(T[i + 1]) * T[i + 1]
        N[i + 1] = _unit(n_next) if np.linalg.norm(n_next) > 1e-12 else _perpendicular(T[i + 1])
    B = np.cross(T, N)
    return N, B


def _shoelace(poly: np.ndarray) -> float:
    x, y = poly[:, 0], poly[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def _left(d: np.ndarray) -> np.ndarray:
    return np.array([-d[1], d[0]])


def _smoothstep(e0: float, e1: float, x: float) -> float:
    if e1 <= e0:
        return 1.0
    t = min(max((x - e0) / (e1 - e0), 0.0), 1.0)
    return t * t * (3.0 - 2.0 * t)


def _tri_wave(x: float) -> float:
    """0 at integers, 1 at half-integers."""
    return 1.0 - abs(2.0 * (x - math.floor(x)) - 1.0)


# ---------------------------------------------------------------------------
# BMesh / object helpers
# ---------------------------------------------------------------------------

def _uv_layer(bm):
    """The ``'UVMap'`` loop layer — never ``uv.verify()`` (which names it ``'Float2'``).

    Also creates the temporary UV-chart face layer: adding a layer later would invalidate
    every BMFace reference held by a builder, so both are created before any geometry.
    """
    uvl = bm.loops.layers.uv.get(UV_NAME) or bm.loops.layers.uv.new(UV_NAME)
    _chart_layer(bm)
    return uvl


def _chart_layer(bm):
    return bm.faces.layers.int.get(_CHART_LAYER) or bm.faces.layers.int.new(_CHART_LAYER)


def _tag(bm, faces, chart_id: int) -> None:
    lay = _chart_layer(bm)
    for f in faces:
        f[lay] = chart_id


def _charts_from_tags(bm) -> list:
    lay = bm.faces.layers.int.get(_CHART_LAYER)
    if lay is None:
        return [list(bm.faces)]
    groups: dict[int, list] = {}
    for f in bm.faces:
        groups.setdefault(f[lay], []).append(f)
    return [groups[k] for k in sorted(groups)]


def _drop_chart_layer(bm) -> None:
    lay = bm.faces.layers.int.get(_CHART_LAYER)
    if lay is not None:
        bm.faces.layers.int.remove(lay)


# A wrap strip uses ONE u-scale for every ring, so a ring whose circumference differs from the
# reference by a factor c is stretched by exactly c (conformal K = area stretch = c). Rows are
# therefore grouped into contiguous bands whose circumferences stay within _BAND_RATIO; each
# band gets its own u-scale (geometric mean of its extremes) at ONE global physical texel
# density (u and v both in metres, then a single uniform layout scale), so a UV-grid square is
# the same physical size on belly, neck and foot: |du/circumference / dv/meridian - 1| <=
# sqrt(_BAND_RATIO) - 1 = 10 % anywhere, and the size step across a band seam <= 21 %
# (v1 used 1.69: +/-30 % inside a band and visible 69 % jumps between bands).
# Profiles that already fit stay ONE seamless strip.
_BAND_RATIO = 1.21
_BAND_CHART_BASE = 3  # chart ids: 0 = widest band, 1/2 = caps, 3.. = other bands


def _strip_bands(spans, ratio: float = _BAND_RATIO) -> list:
    """Greedy contiguous partition of rows into bands whose ring circumferences stay within
    ``max / min <= ratio``. ``spans`` = per row ``(c_min, c_max)`` of its two rings. Returns
    ``[[row_pos, ...], ...]`` (positions into ``spans``)."""
    bands, cur, lo, hi = [], [], math.inf, 0.0
    for i, (a, b) in enumerate(spans):
        a, b = max(float(min(a, b)), 1e-15), max(float(max(a, b)), 1e-15)
        nlo, nhi = min(lo, a), max(hi, b)
        if cur and nhi / nlo > ratio:
            bands.append(cur)
            cur, nlo, nhi = [], a, b
        cur.append(i)
        lo, hi = nlo, nhi
    if cur:
        bands.append(cur)
    return bands


def _band_ref(band, spans) -> float:
    """Band u-scale: geometric mean of its extreme circumferences (balances worst K)."""
    return math.sqrt(min(min(spans[i]) for i in band) * max(max(spans[i]) for i in band))


def _band_chart_ids(bands, spans) -> list:
    """Chart id per band: the widest band is chart 0 (spans u = 0..1 in STRIP layout)."""
    if len(bands) == 1:
        return [0]
    widest = int(np.argmax([_band_ref(b, spans) for b in bands]))
    ids, nxt = [], _BAND_CHART_BASE
    for k in range(len(bands)):
        if k == widest:
            ids.append(0)
        else:
            ids.append(nxt)
            nxt += 1
    return ids


def _free_name(name: str) -> None:
    """Remove object ``name`` and an unused mesh ``name`` so a rebuild keeps the exact name."""
    C.remove_if_exists(name, "OBJECT")
    me = bpy.data.meshes.get(name)
    if me is not None:
        if me.users == 0:
            bpy.data.meshes.remove(me)
        else:  # still shared (e.g. array clones of an older build): step aside, never break users
            me.name = name + "_prev"


def _new_object(name: str, bm, collection, kind: str):
    """BMesh -> mesh object ``name`` linked (exclusively) into ``collection``; frees ``bm``."""
    _free_name(name)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    uv = me.uv_layers.get(UV_NAME)
    if uv is not None:
        me.uv_layers.active = uv
        uv.active_render = True
    me.update()
    obj = bpy.data.objects.new(name, me)
    C.link_to_collection(obj, collection or "HERO")
    obj["blenduh_kind"] = kind
    return obj


def _add_weighted_normal(obj):
    """WeightedNormal (FACE_AREA, keep_sharp, face influence) kept last in the stack."""
    mod = next((m for m in obj.modifiers if m.type == "WEIGHTED_NORMAL"), None)
    if mod is None:
        mod = obj.modifiers.new("WeightedNormal", "WEIGHTED_NORMAL")
    mod.mode = "FACE_AREA"
    mod.weight = 50
    mod.keep_sharp = True
    mod.use_face_influence = True
    idx = list(obj.modifiers).index(mod)
    if idx != len(obj.modifiers) - 1:
        obj.modifiers.move(idx, len(obj.modifiers) - 1)
    return mod


def _orient_like_neighbors(bm, faces) -> bool:
    """Flip the face group ``faces`` if its winding disagrees with an adjacent outside face."""
    fs = set(faces)
    for f in faces:
        for loop in f.loops:
            for other in loop.edge.link_faces:
                if other in fs:
                    continue
                ol = next(x for x in other.loops if x.edge == loop.edge)
                if ol.vert == loop.vert:  # both traverse the edge the same way -> inconsistent
                    bmesh.ops.reverse_faces(bm, faces=list(faces))
                    return True
                return False
    return False


def _grid_cap(bm, ring, z_profile=None, smooth=True):
    """Pure-quad two-rail ``grid_fill`` cap (ring length % 4 == 0): no pole, no starburst.

    ``z_profile`` = (r, z) samples from the axis (r=0) out to the ring, used to lift interior
    verts so a domed/curved pole region keeps the lathe profile's shape.
    """
    n = len(ring)
    q = n // 4
    edges = [bm.edges.get((ring[j], ring[(j + 1) % n])) for j in range(n)]
    res = bmesh.ops.grid_fill(bm, edges=edges[0:q] + edges[n // 2:n // 2 + q],
                              use_interp_simple=False)
    faces = list(res["faces"])
    if not faces:
        raise RuntimeError("grid_fill produced no faces (ring must be closed, len % 4 == 0).")
    if z_profile is not None and len(z_profile) >= 2:
        rr = np.asarray(z_profile[:, 0])
        zz = np.asarray(z_profile[:, 1])
        ring_set = set(ring)
        for v in {v for f in faces for v in f.verts} - ring_set:
            rho = math.hypot(v.co.x, v.co.y)
            v.co.z = float(np.interp(rho, rr, zz))
    for f in faces:
        f.smooth = smooth
    return faces


def _planar_basis(n: Vector):
    """Orthonormal (e1, e2) with ``e1 x e2 = n`` (right-handed planar projection)."""
    n = n.normalized()
    ref = Vector((0.0, 1.0, 0.0)) if abs(n.y) < 0.9 else Vector((0.0, 0.0, 1.0))
    e2 = (ref - ref.dot(n) * n).normalized()
    e1 = e2.cross(n)
    return e1, e2


def _planar_uv(uvl, faces, normal: Vector, origin=None) -> None:
    e1, e2 = _planar_basis(normal)
    o = origin if origin is not None else Vector((0.0, 0.0, 0.0))
    for f in faces:
        for loop in f.loops:
            d = loop.vert.co - o
            loop[uvl].uv = (d.dot(e1), d.dot(e2))


def _mean_normal(faces) -> Vector:
    acc = Vector((0.0, 0.0, 0.0))
    for f in faces:
        acc += f.normal * f.calc_area()
    return acc.normalized() if acc.length > 1e-20 else Vector((0.0, 0.0, 1.0))


def _uv_signed_area(uvl, faces) -> float:
    tot = 0.0
    for f in faces:
        uvs = [loop[uvl].uv for loop in f.loops]
        k = len(uvs)
        tot += sum(uvs[i].x * uvs[(i + 1) % k].y - uvs[(i + 1) % k].x * uvs[i].y for i in range(k))
    return 0.5 * tot


def _ensure_right_handed(uvl, faces) -> bool:
    """Mirror a chart in U if its UV winding disagrees with its 3D winding (``U x V = -N``)."""
    if faces and _uv_signed_area(uvl, faces) < 0.0:
        for f in faces:
            for loop in f.loops:
                uv = loop[uvl].uv
                loop[uvl].uv = (-uv.x, uv.y)
        return True
    return False


def _box_uv(n, p):
    """Right-handed box projection of point ``p`` on a face with normal ``n`` -> (chart, uv).

    +X:(y,z) -X:(-y,z) +Y:(-x,z) -Y:(x,z) +Z:(x,y) -Z:(-x,y)  (``U x V = +N`` on all six).
    """
    ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
    if az >= ax and az >= ay:
        return (0, (p.x, p.y)) if n.z >= 0 else (1, (-p.x, p.y))
    if ax >= ay:
        return (2, (p.y, p.z)) if n.x >= 0 else (3, (-p.y, p.z))
    return (4, (-p.x, p.z)) if n.y >= 0 else (5, (p.x, p.z))


def _box_project(bm, uvl, chart_offset: int = 0) -> int:
    """Analytic right-handed box projection on every face; tags up to 6 charts.

    Never ``bpy.ops.uv.cube_project`` (it flips half the faces in Blender 5.x).
    """
    lay = _chart_layer(bm)
    bm.normal_update()
    for f in bm.faces:
        cid = _box_uv(f.normal, f.calc_center_median())[0]
        f[lay] = chart_offset + cid
        for loop in f.loops:
            loop[uvl].uv = _box_uv(f.normal, loop.vert.co)[1]
    return chart_offset + 6


def _uv_append_faces(bm, uvl, new_faces, margin_frac: float = 0.02) -> None:
    """Give ``new_faces`` right-handed box UVs at the texel density of the rest of the mesh,
    shelf-packed into free space above the existing islands (no overlap); an atlas that was
    inside [0, 1]^2 is uniformly rescaled to stay there."""
    new_set = set(new_faces)
    old = [f for f in bm.faces if f not in new_set]
    a3 = sum(f.calc_area() for f in old)
    a2 = sum(abs(_uv_signed_area(uvl, [f])) for f in old)
    s = math.sqrt(a2 / a3) if a3 > 0 and a2 > 0 else 1.0
    if old:
        us = [loop[uvl].uv.x for f in old for loop in f.loops]
        vs = [loop[uvl].uv.y for f in old for loop in f.loops]
        umin, umax, vmin, vmax = min(us), max(us), min(vs), max(vs)
    else:
        umin = umax = vmin = vmax = 0.0
    bm.normal_update()
    groups: dict[int, list] = {}
    metric = {}
    for f in new_faces:
        groups.setdefault(_box_uv(f.normal, f.calc_center_median())[0], []).append(f)
        for loop in f.loops:
            metric[loop] = _box_uv(f.normal, loop.vert.co)[1]
    boxes = []
    for cid, faces in groups.items():
        us = [metric[loop][0] for f in faces for loop in f.loops]
        vs = [metric[loop][1] for f in faces for loop in f.loops]
        boxes.append((faces, min(us), min(vs), (max(us) - min(us)) * s, (max(vs) - min(vs)) * s))
    boxes.sort(key=lambda b: -b[4])
    margin = margin_frac * max(umax - umin, vmax - vmin, 1e-9)
    row_w = max([umax - umin] + [b[3] for b in boxes])
    x, y, row_h = umin, vmax + margin, 0.0
    for faces, bu, bv, w, h in boxes:
        if x > umin and x + w > umin + row_w + 1e-12:
            x, y, row_h = umin, y + row_h + margin, 0.0
        for f in faces:
            for loop in f.loops:
                mu, mv = metric[loop]
                loop[uvl].uv = (x + (mu - bu) * s, y + (mv - bv) * s)
        x += w + margin
        row_h = max(row_h, h)
    if old and umin >= -1e-6 and vmin >= -1e-6 and umax <= 1 + 1e-6 and vmax <= 1 + 1e-6:
        ext = max(max(loop[uvl].uv.x for f in bm.faces for loop in f.loops),
                  max(loop[uvl].uv.y for f in bm.faces for loop in f.loops))
        if ext > 1.0:
            k = (1.0 - margin_frac * 0.5) / ext
            for f in bm.faces:
                for loop in f.loops:
                    uv = loop[uvl].uv
                    loop[uvl].uv = (uv.x * k, uv.y * k)


def _layout_charts(bm, uvl, mode: str = "ATLAS", margin_frac: float = 0.02) -> float:
    """Translate metric UV charts into a non-overlapping layout with ONE uniform scale.

    ``"STRIP"``: chart 0 (the wrap strip) sits at the origin and spans exactly ``u = 0..1``
    (horizontally tileable, seam at u=0/1); other charts (caps) shelf-pack above it, so
    ``v`` keeps the true metric aspect (may exceed 1). ``"ATLAS"``: everything is packed and
    uniformly scaled into ``[0, 1]^2`` (bake-safe). Returns UV units per metre.
    """
    charts = [c for c in _charts_from_tags(bm) if c]
    for c in charts:
        _ensure_right_handed(uvl, c)
    if not charts:
        return 1.0
    boxes = []
    for c in charts:
        us = [loop[uvl].uv.x for f in c for loop in f.loops]
        vs = [loop[uvl].uv.y for f in c for loop in f.loops]
        boxes.append((min(us), min(vs), max(us) - min(us), max(vs) - min(vs)))
    mode = mode.upper()
    if mode not in ("STRIP", "ATLAS"):
        raise ValueError(f"uv_fit must be 'STRIP' or 'ATLAS', got {mode!r}")
    place = {}
    if mode == "STRIP":
        w0 = max(boxes[0][2], 1e-12)
        margin = margin_frac * w0
        place[0] = (0.0, 0.0)
        row_w = max([w0] + [b[2] for b in boxes])
        y = boxes[0][3] + margin
        order = sorted(range(1, len(boxes)), key=lambda i: -boxes[i][3])
        scale = 1.0 / w0
    else:
        area = sum(b[2] * b[3] for b in boxes)
        margin = margin_frac * math.sqrt(max(area, 1e-24))
        row_w = max(max(b[2] for b in boxes), 1.1 * math.sqrt(sum((b[2] + margin) * (b[3] + margin)
                                                                   for b in boxes)))
        y = margin
        order = sorted(range(len(boxes)), key=lambda i: -boxes[i][3])
        scale = None
    x = margin if mode == "ATLAS" else 0.0
    row_h = 0.0
    for i in order:
        w, h = boxes[i][2], boxes[i][3]
        if x > margin * 1.5 and x + w > row_w + 1e-12:
            y += row_h + margin
            x = margin if mode == "ATLAS" else 0.0
            row_h = 0.0
        place[i] = (x, y)
        x += w + margin
        row_h = max(row_h, h)
    if scale is None:
        ext_u = max(place[i][0] + boxes[i][2] for i in place) + margin
        ext_v = max(place[i][1] + boxes[i][3] for i in place) + margin
        scale = 1.0 / max(ext_u, ext_v, 1e-12)
    for i, c in enumerate(charts):
        du = place[i][0] - boxes[i][0]
        dv = place[i][1] - boxes[i][1]
        for f in c:
            for loop in f.loops:
                uv = loop[uvl].uv
                loop[uvl].uv = ((uv.x + du) * scale, (uv.y + dv) * scale)
    return scale


def _finish_uvs(bm, uvl, mode: str) -> float:
    scale = _layout_charts(bm, uvl, mode)
    _drop_chart_layer(bm)
    return scale


def _cleanup(bm, dist: float) -> None:
    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=dist)
    bmesh.ops.dissolve_degenerate(bm, dist=dist, edges=list(bm.edges))


def _split_folded_quads(bm) -> int:
    """Split non-planar 'folded' quads along the diagonal whose two triangles both agree with
    the quad normal (font bevels produce a few; otherwise one loop triangle renders/UVs flipped)."""
    fixed = 0
    bm.normal_update()
    for f in [f for f in bm.faces if len(f.verts) == 4]:
        n = f.normal
        v = [loop.vert for loop in f.loops]
        c = [x.co for x in v]

        def agrees(a, b, d):
            return (c[b] - c[a]).cross(c[d] - c[a]).dot(n) > 0

        d02 = agrees(0, 1, 2) and agrees(0, 2, 3)
        d13 = agrees(0, 1, 3) and agrees(1, 2, 3)
        if d02 and d13:
            continue
        if d13 and not d02:
            bmesh.utils.face_split(f, v[1], v[3])
        else:  # d02, or a bow-tie where neither works: triangles then get their own normals
            bmesh.utils.face_split(f, v[0], v[2])
        fixed += 1
    if fixed:
        bm.normal_update()
    return fixed


def _is_closed_bm(bm) -> bool:
    return (len(bm.faces) > 0 and all(e.is_manifold for e in bm.edges)
            and all(len(v.link_edges) > 0 for v in bm.verts))


def _evaluated_mesh_copy(obj, depsgraph=None):
    """New mesh datablock = evaluated geometry of ``obj`` (modifiers applied, local space)."""
    dg = depsgraph or bpy.context.evaluated_depsgraph_get()
    return bpy.data.meshes.new_from_object(obj.evaluated_get(dg), preserve_all_data_layers=True,
                                           depsgraph=dg)


# ---------------------------------------------------------------------------
# Revolve (lathe core): poles -> two-rail grid caps, arc-length UVs, outward normals
# ---------------------------------------------------------------------------

def _revolve(bm, uvl, prof, sharp, N: int, closed_loop: bool = False, cap_start: bool = False,
             cap_end: bool = False, smooth: bool = True, cap_frac: float = 0.2,
             flat_cos: float = 0.82) -> dict:
    """Revolve an (r, z) profile around +Z into ``bm`` with tagged UV charts (metric units).

    Orientation is normalized so faces point outward (closed volumes: positive signed area of
    the profile closed along the axis; open surfaces: away from the axis). ``r = 0`` poles never
    stack ``N`` vertices: they become a two-rail pure-quad ``grid_fill`` cap (``N % 4 == 0``)
    whose interior follows the profile, or a single welded fan vertex otherwise.
    Charts: 0 = wrap strip (``u`` = circumference, ``v`` = profile arc length), 1/2 = planar
    pole/cap islands (cap faces + adjacent near-flat rows, right-handed by their normal).
    When the strip's ring circumferences vary by more than ``_BAND_RATIO`` it is split into
    radius bands (charts 0 = widest, 3..) at one global metres-per-UV scale, so the angle /
    area stretch stays <= ~1.1 and UV-grid squares keep the same physical size on every band.
    """
    prof = np.array(prof, dtype=np.float64)
    sharp = np.array(sharp, dtype=bool)
    prof[:, 0] = np.maximum(prof[:, 0], 0.0)
    ext = max(float(np.ptp(prof[:, 0])), float(np.ptp(prof[:, 1])), 1e-6)
    eps = 1e-7 * ext
    prof, keep = _dedupe(prof, eps * 10.0, closed=closed_loop)
    sharp = sharp[keep]
    K = len(prof)
    if K < 2:
        raise ValueError("lathe profile needs at least 2 distinct points.")
    start_pole = (not closed_loop) and prof[0, 0] <= eps
    end_pole = (not closed_loop) and prof[-1, 0] <= eps
    if start_pole:
        prof[0, 0] = 0.0
    if end_pole:
        prof[-1, 0] = 0.0

    # -- outward orientation (material on the left of travel in the (r, z) plane)
    if closed_loop:
        flip = _shoelace(prof) < 0.0
    elif (start_pole or cap_start) and (end_pole or cap_end):
        poly = [prof]
        if not start_pole:
            poly.insert(0, np.array([[0.0, prof[0, 1]]]))
        if not end_pole:
            poly.append(np.array([[0.0, prof[-1, 1]]]))
        flip = _shoelace(np.vstack(poly)) < 0.0
    else:
        rise = prof[-1, 1] - prof[0, 1]
        flip = rise < 0.0 if abs(rise) > eps else (prof[-1, 0] - prof[0, 0]) > 0.0
    if flip:
        prof, sharp = prof[::-1].copy(), sharp[::-1].copy()
        start_pole, end_pole = end_pole, start_pole
        cap_start, cap_end = cap_end, cap_start

    # -- pole trimming: the cap ring sits where r has grown to ~cap_frac * r_max
    grid_ok = N % 4 == 0 and N >= 8
    rmax = float(prof[:, 0].max())
    lo, hi = 0, K - 1
    start_kind = end_kind = None
    start_rz = end_rz = None
    if start_pole:
        if grid_ok:
            k = 1
            limit = (K - 1) // 2 if end_pole else K - 1
            while k + 1 <= limit and prof[k + 1, 0] > prof[k, 0] and prof[k + 1, 0] <= cap_frac * rmax:
                k += 1
            start_kind, start_rz, lo = "pole_grid", prof[:k + 1].copy(), k
        else:
            start_kind, lo = "fan", 1
    elif cap_start:
        start_kind = "grid" if grid_ok else "ngon"
    if end_pole:
        if grid_ok:
            k = K - 2
            while k - 1 >= lo and prof[k - 1, 0] > prof[k, 0] and prof[k - 1, 0] <= cap_frac * rmax:
                k -= 1
            end_kind, end_rz, hi = "pole_grid", prof[k:][::-1].copy(), k
        else:
            end_kind, hi = "fan", K - 2
    elif cap_end:
        end_kind = "grid" if grid_ok else "ngon"
    if hi < lo:
        raise ValueError("lathe profile too short to revolve after pole handling.")

    phis = np.arange(N) * (_TAU / N)
    cs, sn = np.cos(phis), np.sin(phis)
    rings = {}
    for i in range(lo, hi + 1):
        r, z = prof[i]
        rings[i] = [bm.verts.new((r * c, r * s, z)) for c, s in zip(cs, sn)]
    rows = [(i, i + 1) for i in range(lo, hi)]
    if closed_loop:
        rows.append((hi, lo))
    s_prof = _arclen(prof)
    s_total = s_prof[-1] + (float(np.linalg.norm(prof[0] - prof[-1])) if closed_loop else 0.0)

    row_faces = []
    for a, b in rows:
        A, Bv = rings[a], rings[b]
        fs = []
        for j in range(N):
            jn = (j + 1) % N
            f = bm.faces.new((A[j], A[jn], Bv[jn], Bv[j]))
            f.smooth = smooth
            fs.append(f)
        row_faces.append(fs)

    def ring_edges(ring):
        return [bm.edges.get((ring[j], ring[(j + 1) % N])) for j in range(N)]

    def make_cap(kind, ring_idx, rz, at_start):
        ring = rings[ring_idx]
        if kind in ("pole_grid", "grid"):
            faces = _grid_cap(bm, ring, rz if kind == "pole_grid" else None, smooth)
        elif kind == "fan":
            pole = bm.verts.new((0.0, 0.0, float(prof[0 if at_start else -1, 1])))
            faces = []
            for j in range(N):
                jn = (j + 1) % N
                tri = (pole, ring[jn], ring[j]) if at_start else (ring[j], ring[jn], pole)
                faces.append(bm.faces.new(tri))
            for f in faces:
                f.smooth = smooth
        else:  # ngon
            faces = [bm.faces.new(list(reversed(ring)) if at_start else ring)]
            faces[0].smooth = smooth
        if kind in ("grid", "ngon"):  # flat cap on an open end: crisp rim
            for e in ring_edges(ring):
                e.smooth = False
        _orient_like_neighbors(bm, faces)
        return faces

    start_faces = make_cap(start_kind, lo, start_rz, True) if start_kind else []
    end_faces = make_cap(end_kind, hi, end_rz, False) if end_kind else []
    if not rows:  # lens/disc: no strip to orient against
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    for i in range(lo, hi + 1):
        if sharp[i]:
            for e in ring_edges(rings[i]):
                e.smooth = False
    bm.normal_update()

    # -- UV charts
    def row_nz(a, b):
        d = prof[b] - prof[a]
        L = float(np.linalg.norm(d))
        return -d[0] / L if L > 0 else 0.0

    start_rows, end_rows = [], []
    if start_faces and not closed_loop:
        sgn = 1.0 if _mean_normal(start_faces).z >= 0 else -1.0
        k = 0
        while k < len(rows) and row_nz(*rows[k]) * sgn >= flat_cos:
            start_rows.append(k)
            k += 1
    if end_faces and not closed_loop:
        sgn = 1.0 if _mean_normal(end_faces).z >= 0 else -1.0
        k = len(rows) - 1
        while k >= 0 and k not in start_rows and row_nz(*rows[k]) * sgn >= flat_cos:
            end_rows.append(k)
            k -= 1
    strip_rows = [k for k in range(len(rows)) if k not in start_rows and k not in end_rows]

    c_mean = _TAU * max(rmax, 1e-9)
    n_bands = 0
    if strip_rows:
        num = den = 0.0
        for k in strip_rows:
            a, b = rows[k]
            L = float(np.linalg.norm(prof[b] - prof[a]))
            num += math.pi * (prof[a, 0] + prof[b, 0]) * L
            den += L
        if den > 0 and num > 0:
            c_mean = num / den
        spans = [(_TAU * prof[rows[k][0], 0], _TAU * prof[rows[k][1], 0]) for k in strip_rows]
        bands = _strip_bands(spans)
        chart_ids = _band_chart_ids(bands, spans)
        n_bands = len(bands)
        for band, cid in zip(bands, chart_ids):
            c_ref = c_mean if n_bands == 1 else _band_ref(band, spans)
            s0 = s_prof[rows[strip_rows[band[0]]][0]]
            band_faces = []
            for pos in band:
                k = strip_rows[pos]
                a, b = rows[k]
                va = s_prof[a] - s0
                vb = (s_total if (closed_loop and b == lo and a == hi) else s_prof[b]) - s0
                A, Bv = rings[a], rings[b]
                for j, f in enumerate(row_faces[k]):
                    u0, u1 = j / N * c_ref, (j + 1) / N * c_ref  # closing quad ends at u=1, never 0
                    uvmap = {A[j]: (u0, va), A[(j + 1) % N]: (u1, va),
                             Bv[(j + 1) % N]: (u1, vb), Bv[j]: (u0, vb)}
                    for loop in f.loops:
                        loop[uvl].uv = uvmap[loop.vert]
                    band_faces.append(f)
            _tag(bm, band_faces, cid)
    for cid, (cap_faces, crow) in enumerate(((start_faces, start_rows), (end_faces, end_rows)), 1):
        faces = list(cap_faces) + [f for k in crow for f in row_faces[k]]
        if faces:
            _planar_uv(uvl, faces, _mean_normal(cap_faces))
            _tag(bm, faces, cid)
    return {"segments": N, "rings": hi - lo + 1, "c_mean": c_mean, "uv_bands": n_bands,
            "closed_loop": closed_loop,
            "start_cap": start_kind, "end_cap": end_kind, "flipped_profile": bool(flip)}


def _profile_curve(ctrl, mode: str, sps: int, sharp_indices, corner_bevel: float,
                   corner_segments: int = 3):
    """Interpolate + arc-length resample a 2D profile. Returns (points, sharp_flags).

    The control polygon is split at ``sharp_indices``; each smooth piece is a centripetal
    Catmull-Rom (``"CATMULL"``) or polyline (``"LINEAR"``) resampled evenly by arc length with
    ``sps`` samples per control span, so corners stay exactly crisp. ``corner_bevel > 0`` rounds
    those corners with a tangent-continuous fillet of about that radius instead.
    """
    ctrl = np.asarray(ctrl, dtype=np.float64)
    n = len(ctrl)
    mode = str(mode).upper()
    if mode not in ("CATMULL", "LINEAR"):
        raise ValueError(f"interpolate must be 'CATMULL' or 'LINEAR', got {mode!r}")
    sharp_set = {(int(i) + n) % n for i in sharp_indices}
    sharp_set = {i for i in sharp_set if 0 < i < n - 1}
    cuts = list(range(n)) if mode == "LINEAR" else [0] + sorted(sharp_set) + [n - 1]
    pieces = []
    for a, b in zip(cuts[:-1], cuts[1:]):
        pc = ctrl[a:b + 1]
        dense = _catmull_rom(pc, 32) if (mode == "CATMULL" and len(pc) >= 3) else pc
        dense, _ = _dedupe(dense, 1e-12)
        if len(dense) < 2:
            continue
        pieces.append({"dense": dense, "s": _arclen(dense), "spans": b - a, "end_idx": b})
    trims = [[0.0, 0.0] for _ in pieces]
    fillet = [False] * max(len(pieces) - 1, 0)
    for k in range(len(pieces) - 1):
        if corner_bevel <= 0 or pieces[k]["end_idx"] not in sharp_set:
            continue
        d1 = _unit(pieces[k]["dense"][-1] - pieces[k]["dense"][-2])
        d2 = _unit(pieces[k + 1]["dense"][1] - pieces[k + 1]["dense"][0])
        th = math.acos(min(max(float(d1.dot(d2)), -1.0), 1.0))
        if th < math.radians(1.0):
            continue
        t = corner_bevel * math.tan(min(th, math.radians(170.0)) / 2.0)
        t = min(t, 0.45 * pieces[k]["s"][-1], 0.45 * pieces[k + 1]["s"][-1])
        trims[k][1] = t
        trims[k + 1][0] = t
        fillet[k] = True
    out, flags = [], []
    for k, pc in enumerate(pieces):
        nseg = max(1, pc["spans"] * int(sps))
        pts = _resample(pc["dense"], nseg, trims[k][0], pc["s"][-1] - trims[k][1])
        if k == 0:
            out.extend(pts)
            flags.extend([False] * len(pts))
            continue
        if fillet[k - 1]:
            A, B = np.array(out[-1]), pts[0]
            Cc = ctrl[pieces[k - 1]["end_idx"]]
            for q in range(1, corner_segments):
                tt = q / corner_segments
                out.append((1 - tt) ** 2 * A + 2 * (1 - tt) * tt * Cc + tt ** 2 * B)
                flags.append(False)
            out.extend(pts)
            flags.extend([False] * len(pts))
        else:
            flags[-1] = pieces[k - 1]["end_idx"] in sharp_set
            out.extend(pts[1:])
            flags.extend([False] * (len(pts) - 1))
    return np.array(out), np.array(flags, dtype=bool)


def _offset_controls(ctrl: np.ndarray, mode: str, sharp_indices, t: float) -> np.ndarray:
    """Offset the control polygon by ``t`` to the left of travel (into the wall): miter at
    corners, curve normal (from neighbouring controls) at smooth points, poles stay on axis.

    The inner wall is then interpolated from these controls with the same spline, sharp
    corners and fillets as the outer wall, so a corner fillet smaller than the thickness never
    folds the inner surface into a loop (a plain polyline offset would)."""
    n = len(ctrl)
    corners = set(range(n)) if str(mode).upper() == "LINEAR" else {
        (int(i) + n) % n for i in sharp_indices}
    out = np.empty_like(ctrl)
    for i in range(n):
        if i == 0 or i == n - 1:
            d = _unit(ctrl[1] - ctrl[0]) if i == 0 else _unit(ctrl[-1] - ctrl[-2])
            nrm = _left(d)
        elif i in corners:
            n1 = _left(_unit(ctrl[i] - ctrl[i - 1]))
            n2 = _left(_unit(ctrl[i + 1] - ctrl[i]))
            m = _unit(n1 + n2)
            nrm = m / max(float(m.dot(n1)), 0.35) if np.linalg.norm(m) > 1e-9 else n2
        else:
            nrm = _left(_unit(ctrl[i + 1] - ctrl[i - 1]))
        out[i] = ctrl[i] + t * nrm
    for i in (0, n - 1):
        if ctrl[i, 0] <= 1e-12:
            out[i, 0] = 0.0
    out[:, 0] = np.maximum(out[:, 0], 0.0)
    return out


def _thicken(P: np.ndarray, sharp: np.ndarray, Pi: np.ndarray, sharp_i: np.ndarray, t: float):
    """Closed wall profile: outer ``P`` + rounded lip + inner ``Pi`` (reversed) (+ a second lip
    when the profile does not start on the axis). Returns (profile, flags, closed_loop)."""
    if len(P) < 2 or len(Pi) < 2:
        raise ValueError("thickness needs a profile with >= 2 points.")
    eps = 1e-9
    start_pole = P[0, 0] <= eps
    end_pole = P[-1, 0] <= eps
    if start_pole and end_pole:
        raise ValueError("thickness > 0 needs an opening: profile starts AND ends on the axis.")
    if end_pole:
        P, sharp, Pi, sharp_i = P[::-1].copy(), sharp[::-1].copy(), Pi[::-1].copy(), sharp_i[::-1].copy()
        start_pole = True
    if start_pole:
        Pi[0, 0] = 0.0
    d_end = _unit(P[-1] - P[-2])
    d_start = _unit(P[1] - P[0])
    ds = float(np.mean(np.linalg.norm(np.diff(P, axis=0), axis=1)))
    n_lip = int(min(16, max(4, math.ceil(0.5 * math.pi * t / max(ds, 1e-9)))))

    def lip(o, i_pt, fwd):
        c = 0.5 * (o + i_pt)
        a = o - c
        rho = float(np.linalg.norm(a))
        return [c + math.cos(ph) * a + math.sin(ph) * rho * fwd
                for ph in np.linspace(0.0, math.pi, n_lip + 2)[1:-1]]

    end_lip = lip(P[-1], Pi[-1], d_end)
    parts = [P, np.array(end_lip), Pi[::-1]]
    flags = [sharp, np.zeros(len(end_lip), bool), sharp_i[::-1]]
    closed = not start_pole
    if closed:
        start_lip = lip(P[0], Pi[0], -d_start)[::-1]  # Pi[0] -> P[0]
        parts.append(np.array(start_lip))
        flags.append(np.zeros(len(start_lip), bool))
    return np.vstack(parts), np.concatenate(flags), closed


# ---------------------------------------------------------------------------
# Beveled prism core (rounded_box / extrude_profile)
# ---------------------------------------------------------------------------

def _ccw(outline: np.ndarray) -> np.ndarray:
    return outline if _shoelace(outline) >= 0 else outline[::-1].copy()


def _outline(P, ctr=None, kind=None):
    """Closed outline record: points + per-point arc centre and arc kind (+1 convex, -1 concave,
    0 plain vertex). Arc points offset exactly (same centre, radius -/+ d); plain ones miter."""
    P = np.asarray(P, dtype=np.float64)
    n = len(P)
    ctr = np.full((n, 2), np.nan) if ctr is None else np.asarray(ctr, dtype=np.float64)
    kind = np.zeros(n, dtype=np.int64) if kind is None else np.asarray(kind, dtype=np.int64)
    return {"P": P, "ctr": ctr, "kind": kind}


def _outline_dedupe(ol: dict, eps: float) -> dict:
    _, keep = _dedupe(ol["P"], eps, closed=True)
    return _outline(ol["P"][keep], ol["ctr"][keep], ol["kind"][keep])


def _rounded_rect(sx: float, sy: float, R: float, nseg: int) -> dict:
    hx, hy = 0.5 * sx, 0.5 * sy
    R = min(max(R, 0.0), hx, hy)
    if R <= 1e-12:
        return _outline([[hx, -hy], [hx, hy], [-hx, hy], [-hx, -hy]])
    pts, ctrs = [], []
    for cx, cy, a0 in ((hx - R, -hy + R, -90.0), (hx - R, hy - R, 0.0),
                       (-hx + R, hy - R, 90.0), (-hx + R, -hy + R, 180.0)):
        for k in range(nseg + 1):
            a = math.radians(a0 + 90.0 * k / nseg)
            pts.append((cx + R * math.cos(a), cy + R * math.sin(a)))
            ctrs.append((cx, cy))
    ol = _outline(pts, ctrs, np.ones(len(pts), dtype=np.int64))
    return _outline_dedupe(ol, 1e-9 * max(sx, sy))


def _fillet_polygon(P: np.ndarray, radius: float, segs: int, min_turn_deg: float = 15.0) -> dict:
    """Round every corner of a closed CCW polygon turning more than ``min_turn_deg`` with an
    exact circular arc (convex and concave corners alike)."""
    n = len(P)
    pts, ctrs, kinds = [], [], []
    for i in range(n):
        p, a, c = P[i], P[i - 1], P[(i + 1) % n]
        d1, d2 = _unit(p - a), _unit(c - p)
        turn = math.atan2(d1[0] * d2[1] - d1[1] * d2[0], float(d1.dot(d2)))
        th = abs(turn)
        if radius <= 0 or th < math.radians(min_turn_deg):
            pts.append(p)
            ctrs.append((np.nan, np.nan))
            kinds.append(0)
            continue
        t = radius * math.tan(min(th, math.radians(170.0)) / 2.0)
        t = min(t, 0.45 * float(np.linalg.norm(p - a)), 0.45 * float(np.linalg.norm(c - p)))
        R = t / math.tan(th / 2.0)
        A = p - d1 * t
        ctr = A + (_left(d1) if turn > 0 else -_left(d1)) * R
        v0 = A - ctr
        k = max(1, int(round(segs * th / (0.5 * math.pi))))
        for q in range(k + 1):
            ang = turn * q / k
            ca, sa = math.cos(ang), math.sin(ang)
            pts.append(ctr + np.array([ca * v0[0] - sa * v0[1], sa * v0[0] + ca * v0[1]]))
            ctrs.append(ctr)
            kinds.append(1 if turn > 0 else -1)
    return _outline_dedupe(_outline(np.array(pts), np.array(ctrs), np.array(kinds)), 1e-10)


def _offset_outline(ol: dict, d: float) -> np.ndarray:
    """Inward offset of a closed CCW outline by ``d``: exact on arcs (convex radii shrink to a
    clean point instead of overshooting into a bow-tie), miter on plain vertices."""
    P = ol["P"]
    if abs(d) < 1e-15:
        return P.copy()
    prev = P - np.roll(P, 1, axis=0)
    nxt = np.roll(P, -1, axis=0) - P
    prev /= np.maximum(np.linalg.norm(prev, axis=1, keepdims=True), 1e-15)
    nxt /= np.maximum(np.linalg.norm(nxt, axis=1, keepdims=True), 1e-15)
    n_prev = np.stack([-prev[:, 1], prev[:, 0]], axis=1)
    n_next = np.stack([-nxt[:, 1], nxt[:, 0]], axis=1)
    m = n_prev + n_next
    ml = np.linalg.norm(m, axis=1, keepdims=True)
    m = np.where(ml > 1e-9, m / np.maximum(ml, 1e-15), n_next)
    cosv = np.maximum(np.sum(m * n_prev, axis=1, keepdims=True), 0.25)
    out = P + m * (d / cosv)
    for i in np.nonzero(ol["kind"])[0]:
        c = ol["ctr"][i]
        v = P[i] - c
        R = float(np.linalg.norm(v))
        if R > 1e-15:
            out[i] = c + v * (max(R - ol["kind"][i] * d, 0.0) / R)
    return out


def _beveled_prism(bm, uvl, outline: dict, height: float, bevel: float, segs: int,
                   z0: float) -> dict:
    """Outline (CCW, corners pre-rounded) swept through an edge-fillet cross-section.

    Rings = outline offset inward by ``d`` at height ``z`` for each (d, z) of a quarter-round
    fillet profile; side band = one strip (chart 0, ``u`` = perimeter fraction x mean
    perimeter, ``v`` = profile arc length), caps = planar ngons (charts 1, 2). Convex corners
    whose rounding radius equals the bevel collapse to clean ball corners (welded afterwards).
    """
    b = max(0.0, min(bevel, 0.5 * height * 0.999))
    if b > 0:
        prof = []
        for k in range(segs + 1):
            ph = 0.5 * math.pi * k / segs
            prof.append((b * (1.0 - math.sin(ph)), b * (1.0 - math.cos(ph))))
        for k in range(segs + 1):
            ph = 0.5 * math.pi * k / segs
            prof.append((b * (1.0 - math.cos(ph)), height - b + b * math.sin(ph)))
        prof = np.array(prof)
        prof, _ = _dedupe(prof, 1e-9 * max(height, 1e-6))
    else:
        prof = np.array([[0.0, 0.0], [0.0, height]])
    rings_xy = [_offset_outline(outline, d) for d, _ in prof]
    M = len(outline["P"])
    rings = [[bm.verts.new((float(p[0]), float(p[1]), float(z) + z0)) for p in rxy]
             for rxy, (_, z) in zip(rings_xy, prof)]
    # Every ring uses the wall ring's (d = 0) perimeter parameterization: straight runs map
    # 1:1 on all rows (no shear accumulating around the outline); only the short bevel rows at
    # convex corners are compressed by (R - d) / R.
    wall = rings_xy[int(np.argmin(prof[:, 0]))]
    seg = np.linalg.norm(np.roll(wall, -1, axis=0) - wall, axis=1)
    acc = np.concatenate([[0.0], np.cumsum(seg)])
    p_mean = float(max(acc[-1], 1e-15))
    fracs = [acc / p_mean] * len(rings_xy)
    s_prof = _arclen(prof)
    strip = []
    for i in range(len(rings) - 1):
        A, Bv = rings[i], rings[i + 1]
        for j in range(M):
            jn = (j + 1) % M
            f = bm.faces.new((A[j], A[jn], Bv[jn], Bv[j]))
            f.smooth = True
            uvmap = {A[j]: (fracs[i][j] * p_mean, s_prof[i]),
                     A[jn]: (fracs[i][j + 1] * p_mean, s_prof[i]),
                     Bv[jn]: (fracs[i + 1][j + 1] * p_mean, s_prof[i + 1]),
                     Bv[j]: (fracs[i + 1][j] * p_mean, s_prof[i + 1])}
            for loop in f.loops:
                loop[uvl].uv = uvmap[loop.vert]
            strip.append(f)
    _tag(bm, strip, 0)
    top = bm.faces.new(rings[-1])
    bot = bm.faces.new(list(reversed(rings[0])))
    for f, cid, nrm in ((top, 1, Vector((0, 0, 1))), (bot, 2, Vector((0, 0, -1)))):
        f.smooth = True
        _planar_uv(uvl, [f], nrm)
        _tag(bm, [f], cid)
    if b <= 0:
        for ring in (rings[0], rings[-1]):
            for j in range(M):
                bm.edges.get((ring[j], ring[(j + 1) % M])).smooth = False
    size = max(float(np.ptp(outline["P"][:, 0])), float(np.ptp(outline["P"][:, 1])), height)
    _cleanup(bm, 1e-6 * size)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    return {"rings": len(rings), "outline_points": M, "bevel": b, "perimeter": p_mean}


def _z_offset(origin: str, height: float) -> float:
    o = str(origin).lower()
    if o == "bottom":
        return 0.0
    if o == "center":
        return -0.5 * height
    raise ValueError(f"origin must be 'bottom' or 'center', got {origin!r}")


# ---------------------------------------------------------------------------
# Public builders
# ---------------------------------------------------------------------------

def rounded_box(name: str, size=(1.0, 1.0, 1.0), corner_radius: float = 0.0,
                edge_bevel: float = 0.01, bevel_segments: int = 4, weighted_normals: bool = True,
                collection: str = "HERO", origin: str = "bottom", uv_fit: str = "ATLAS"):
    """Box with vertical XY ``corner_radius`` AND a 3D ``edge_bevel`` fillet on every edge.

    Sizes/radii in metres; built analytically (no bevel modifier needed, no clamp collapse).
    ``origin="bottom"`` rests the box on ``z = 0`` (``min_z == 0``), ``"center"`` centres it.
    UVs: right-handed side band (perimeter arc length x height, distortion-free on the walls) +
    planar top/bottom caps, packed into ``[0, 1]^2`` (``uv_fit="ATLAS"``). Adds a WeightedNormal
    modifier (``keep_sharp``, ``use_face_influence``) when ``weighted_normals``.
    """
    sx, sy, sz = (float(v) for v in size)
    if min(sx, sy, sz) <= 0:
        raise ValueError(f"rounded_box size must be positive, got {size}")
    segs = max(1, int(bevel_segments))
    e = max(0.0, min(float(edge_bevel), 0.499 * min(sx, sy, sz)))
    cr = max(0.0, min(float(corner_radius), 0.5 * min(sx, sy)))
    R = max(cr, e)
    nc = segs if cr <= e else max(2 * segs, 8)
    outline = _rounded_rect(sx, sy, R, nc)
    bm = bmesh.new()
    uvl = _uv_layer(bm)
    info = _beveled_prism(bm, uvl, outline, sz, e, segs, _z_offset(origin, sz))
    _finish_uvs(bm, uvl, uv_fit)
    obj = _new_object(name, bm, collection, "rounded_box")
    if e <= 0:
        obj.data.set_sharp_from_angle(angle=math.radians(30.0))
    if weighted_normals:
        _add_weighted_normal(obj)
    obj["blenduh_uv_authored"] = True
    obj["blenduh_uv_layout"] = str(uv_fit).upper()  # STRIP tiles on purpose (v may exceed 1)
    obj["blenduh_params"] = {"size": [sx, sy, sz], "corner_radius": cr, "edge_bevel": e,
                            "bevel_segments": segs, "rings": info["rings"]}
    return obj


create_beveled_box = rounded_box


def chamfered_cylinder(name: str, radius: float = 0.5, depth: float = 1.0, segments: int = 48,
                       bevel_width: float = 0.01, bevel_segments: int = 3, knurl: int = 0,
                       knurl_depth: float = 0.0008, weighted_normals: bool = True,
                       origin: str = "bottom", collection: str = "HERO",
                       knurl_style: str = "DIAMOND", uv_fit: str = "STRIP"):
    """Smooth cylinder with filleted top/bottom rims and optional knurled barrel.

    ``knurl`` = number of ridges around the circumference (0 = smooth); ``knurl_style`` is
    ``"DIAMOND"`` (crossed 45° helical grooves -> pyramids) or ``"STRAIGHT"`` (axial ridges);
    grooves are ``knurl_depth`` deep and fade out before the fillets. ``segments`` is rounded up
    to a multiple of 4 (pure-quad grid caps: no 48-valence pole). UVs: arc-length strip over
    barrel + fillets (``u = 0..1`` around) and planar right-handed cap islands.
    """
    r, h = float(radius), float(depth)
    if r <= 0 or h <= 0:
        raise ValueError("chamfered_cylinder radius and depth must be positive.")
    segs = max(1, int(bevel_segments))
    b = max(0.0, min(float(bevel_width), 0.45 * min(r, 0.5 * h)))
    knurl = max(0, int(knurl))
    N = max(8, int(segments))
    if knurl > 0:
        N = max(N, 4 * knurl)
    N = int(math.ceil(N / 4.0)) * 4
    prof, sharp = [(0.0, 0.0)], [False]
    if b > 0:
        for k in range(segs + 1):
            ph = 0.5 * math.pi * k / segs
            prof.append((r - b + b * math.sin(ph), b - b * math.cos(ph)))
            sharp.append(False)
    else:
        prof.append((r, 0.0))
        sharp.append(True)
    z_lo, z_hi = b, h - b
    n_bar = 1
    if knurl > 0:
        n_bar = max(1, int(math.ceil((z_hi - z_lo) / (_TAU * r / N))))
    for k in range(1, n_bar):
        prof.append((r, z_lo + (z_hi - z_lo) * k / n_bar))
        sharp.append(False)
    if b > 0:
        for k in range(segs + 1):
            ph = 0.5 * math.pi * k / segs
            prof.append((r - b + b * math.cos(ph), h - b + b * math.sin(ph)))
            sharp.append(False)
    else:
        prof.append((r, h))
        sharp.append(True)
    prof.append((0.0, h))
    sharp.append(False)
    bm = bmesh.new()
    uvl = _uv_layer(bm)
    info = _revolve(bm, uvl, np.array(prof), np.array(sharp), N, smooth=True)
    if knurl > 0 and knurl_depth > 0:
        pitch = _TAU * r / knurl
        fade = min(pitch, 0.25 * (z_hi - z_lo))
        style = str(knurl_style).upper()
        if style not in ("DIAMOND", "STRAIGHT"):
            raise ValueError("knurl_style must be 'DIAMOND' or 'STRAIGHT'.")
        tol = 1e-9 * max(r, h)
        for v in bm.verts:
            x, y, z = v.co
            rho = math.hypot(x, y)
            if rho < r - tol or z < z_lo - tol or z > z_hi + tol:
                continue
            turns = (math.atan2(y, x) / _TAU) % 1.0
            if style == "DIAMOND":
                hgt = min(_tri_wave(knurl * turns + (z - z_lo) / pitch),
                          _tri_wave(knurl * turns - (z - z_lo) / pitch))
            else:
                hgt = _tri_wave(knurl * turns)
            w = _smoothstep(0.0, fade, z - z_lo) * _smoothstep(0.0, fade, z_hi - z)
            s = (rho - knurl_depth * (1.0 - hgt) * w) / rho
            v.co.x *= s
            v.co.y *= s
        bm.normal_update()
    dz = _z_offset(origin, h)
    if dz:
        bmesh.ops.translate(bm, verts=list(bm.verts), vec=(0.0, 0.0, dz))
    _finish_uvs(bm, uvl, uv_fit)
    obj = _new_object(name, bm, collection, "chamfered_cylinder")
    if weighted_normals:
        _add_weighted_normal(obj)
    obj["blenduh_uv_authored"] = True
    obj["blenduh_uv_layout"] = str(uv_fit).upper()  # STRIP tiles on purpose (v may exceed 1)
    obj["blenduh_params"] = {"radius": r, "depth": h, "segments": N, "bevel_width": b,
                            "knurl": knurl, "knurl_depth": float(knurl_depth) if knurl else 0.0,
                            "rings": info["rings"]}
    return obj


def lathe(name: str, profile_rz, segments: int = 64, interpolate: str = "CATMULL",
          samples_per_seg: int = 8, sharp_indices=(), thickness: float = 0.0,
          cap_bottom: bool = True, cap_top: bool = False, smooth: bool = True,
          collection: str = "HERO", corner_bevel: float = 0.0, uv_fit: str = "STRIP"):
    """Revolve an ``(r, z)`` profile (metres, listed bottom -> top) around +Z.

    * Centripetal Catmull-Rom through the control points, split at ``sharp_indices`` so those
      corners stay crisp (sharp edges); ``corner_bevel > 0`` gives them a small fillet instead.
    * Arc-length resampling: ``samples_per_seg`` rings per control span, evenly spaced.
    * ``thickness > 0``: watertight wall — outer surface (the profile), rounded lip, inner
      surface offset inward (towards the vessel's inside); an ``r = 0`` start makes a solid
      floor. Result is a closed manifold with outward normals.
    * Poles (``r = 0``): two-rail pure-quad ``grid_fill`` caps whose interior follows the
      profile (``segments % 4 == 0``) — no stacked vertices, no high-valence starburst; other
      segment counts weld a single fan vertex. ``cap_bottom``/``cap_top`` close open ends
      (``r > 0``) of a zero-thickness surface with flat grid caps.
    * UVs: ``u`` = circumference ``0..1`` (closing quad ends at 1.0 — no seam smear), ``v`` =
      profile arc length / mean circumference (texels stay square); flat pole regions get
      right-handed planar islands placed above the strip. ``uv_fit="ATLAS"`` packs into [0,1]^2.
    """
    ctrl = np.asarray(profile_rz, dtype=np.float64)
    if ctrl.ndim != 2 or ctrl.shape[1] != 2 or len(ctrl) < 2:
        raise ValueError("profile_rz must be a sequence of >= 2 (r, z) pairs.")
    if (ctrl[:, 0] < -1e-9).any():
        raise ValueError("profile_rz radii must be >= 0.")
    pts, sharp = _profile_curve(ctrl, interpolate, max(1, int(samples_per_seg)), sharp_indices,
                                float(corner_bevel))
    pts[:, 0] = np.maximum(pts[:, 0], 0.0)
    closed_loop = False
    t = float(thickness)
    if t > 0:
        ictrl = _offset_controls(ctrl, interpolate, sharp_indices, t)
        ipts, isharp = _profile_curve(ictrl, interpolate, max(1, int(samples_per_seg)),
                                      sharp_indices, float(corner_bevel))
        ipts[:, 0] = np.maximum(ipts[:, 0], 0.0)
        pts, sharp, closed_loop = _thicken(pts, sharp, ipts, isharp, t)
    bm = bmesh.new()
    uvl = _uv_layer(bm)
    info = _revolve(bm, uvl, pts, sharp, max(3, int(segments)), closed_loop=closed_loop,
                    cap_start=bool(cap_bottom) and t <= 0, cap_end=bool(cap_top) and t <= 0,
                    smooth=smooth)
    uv_per_m = _finish_uvs(bm, uvl, uv_fit)
    obj = _new_object(name, bm, collection, "lathe")
    obj["blenduh_uv_authored"] = True
    obj["blenduh_uv_layout"] = str(uv_fit).upper()  # STRIP tiles on purpose (v may exceed 1)
    obj["blenduh_params"] = {"segments": info["segments"], "rings": info["rings"],
                            "thickness": t, "closed_loop": closed_loop,
                            "start_cap": info["start_cap"] or "", "end_cap": info["end_cap"] or "",
                            "uv_bands": info["uv_bands"], "uv_units_per_m": float(uv_per_m)}
    return obj


def loft(name: str, rings, cyclic_u: bool = True, cyclic_v: bool = False, cap_ends: bool = False,
         subdiv_levels: int = 0, smooth: bool = True, collection: str = "HERO",
         uv_fit: str = "STRIP"):
    """Skin ordered 3D cross-section ``rings`` (each a list of the same number of points).

    ``cyclic_u`` closes each ring, ``cyclic_v`` joins the last ring back to the first (torus),
    ``cap_ends`` closes both ends (pure-quad grid caps when ring size % 4 == 0, else ngons).
    Faces are wound outward (rings are reversed automatically if needed). UVs: ``u`` = per-ring
    perimeter fraction (seam closes at 1.0), ``v`` = surface arc length between rings / mean
    perimeter (true aspect); rings whose perimeters differ by more than 1.21x go to separate
    bands (own u-scale, ONE global metres-per-UV texel density) so stretch stays <= ~1.1 and
    a UV-grid square is the same physical size on every band. ``subdiv_levels > 0`` adds a Subdivision Surface modifier.
    """
    try:
        R = np.array([np.asarray(r, dtype=np.float64) for r in rings])
    except ValueError:
        raise ValueError("loft rings must all have the same number of points.") from None
    if R.ndim != 3 or R.shape[2] != 3 or R.shape[0] < 2 or R.shape[1] < (3 if cyclic_u else 2):
        raise ValueError("loft needs >= 2 rings of >= 3 xyz points (2 if cyclic_u=False).")
    nr, M = R.shape[0], R.shape[1]
    rows = [(i, i + 1) for i in range(nr - 1)] + ([(nr - 1, 0)] if cyclic_v else [])
    cols = M if cyclic_u else M - 1
    if cyclic_u:
        cent = R.mean(axis=1)
        score = 0.0
        for a, b in rows:
            for k in range(cols):
                k1 = (k + 1) % M
                nrm = np.cross(R[a, k1] - R[a, k], R[b, k] - R[a, k])
                ctr = 0.25 * (R[a, k] + R[a, k1] + R[b, k] + R[b, k1])
                score += float(nrm.dot(ctr - 0.5 * (cent[a] + cent[b])))
        if score < 0:
            R = R[:, ::-1].copy()
    bm = bmesh.new()
    uvl = _uv_layer(bm)
    verts = [[bm.verts.new(tuple(p)) for p in ring] for ring in R]
    fracs, perims = [], []
    for ring in R:
        seg = np.linalg.norm((np.roll(ring, -1, axis=0) - ring) if cyclic_u else np.diff(ring, axis=0),
                             axis=1)
        acc = np.concatenate([[0.0], np.cumsum(seg)])
        perims.append(acc[-1])
        fracs.append(acc / max(acc[-1], 1e-15))
    p_mean = float(np.mean(perims))
    v_acc = [0.0]
    for a, b in rows:
        v_acc.append(v_acc[-1] + float(np.mean(np.linalg.norm(R[b] - R[a], axis=1))))
    spans = [(perims[a], perims[b]) for a, b in rows]
    bands = _strip_bands(spans)
    chart_ids = _band_chart_ids(bands, spans)
    for band, cid in zip(bands, chart_ids):
        p_ref = p_mean if len(bands) == 1 else _band_ref(band, spans)
        band_faces = []
        for ri in band:
            a, b = rows[ri]
            va, vb = v_acc[ri], v_acc[ri + 1]
            A, Bv = verts[a], verts[b]
            for k in range(cols):
                k1 = (k + 1) % M
                f = bm.faces.new((A[k], A[k1], Bv[k1], Bv[k]))
                f.smooth = smooth
                uvmap = {A[k]: (fracs[a][k] * p_ref, va), A[k1]: (fracs[a][k + 1] * p_ref, va),
                         Bv[k1]: (fracs[b][k + 1] * p_ref, vb), Bv[k]: (fracs[b][k] * p_ref, vb)}
                for loop in f.loops:
                    loop[uvl].uv = uvmap[loop.vert]
                band_faces.append(f)
        _tag(bm, band_faces, cid)
    if cap_ends and cyclic_u and not cyclic_v:
        for cid, ring in ((1, verts[0]), (2, verts[-1])):
            if M % 4 == 0 and M >= 8:
                faces = _grid_cap(bm, ring, None, smooth)
            else:
                faces = [bm.faces.new(list(reversed(ring)) if cid == 1 else ring)]
                faces[0].smooth = smooth
            _orient_like_neighbors(bm, faces)
            for j in range(M):
                bm.edges.get((ring[j], ring[(j + 1) % M])).smooth = False
            bm.normal_update()
            ctr = Vector(R[0 if cid == 1 else -1].mean(axis=0))
            _planar_uv(uvl, faces, _mean_normal(faces), ctr)
            _tag(bm, faces, cid)
    bm.normal_update()
    uv_per_m = _finish_uvs(bm, uvl, uv_fit)
    obj = _new_object(name, bm, collection, "loft")
    if int(subdiv_levels) > 0:
        mod = obj.modifiers.new("Subdivision", "SUBSURF")
        mod.levels = int(subdiv_levels)
        mod.render_levels = int(subdiv_levels)
        mod.uv_smooth = "PRESERVE_BOUNDARIES"
    obj["blenduh_uv_authored"] = True
    obj["blenduh_uv_layout"] = str(uv_fit).upper()  # STRIP tiles on purpose (v may exceed 1)
    obj["blenduh_params"] = {"rings": nr, "ring_points": M, "cyclic_u": bool(cyclic_u),
                            "cyclic_v": bool(cyclic_v), "cap_ends": bool(cap_ends),
                            "uv_bands": len(bands), "uv_units_per_m": float(uv_per_m)}
    return obj


def extrude_profile(name: str, outline_xy, depth: float = 0.1, bevel_width: float = 0.002,
                    bevel_segments: int = 3, weighted_normals: bool = True,
                    origin: str = "bottom", collection: str = "HERO", uv_fit: str = "ATLAS"):
    """Extrude a closed 2D outline (metres, any winding, convex or concave) along +Z.

    Corners turning > 15° are rounded with ``bevel_width`` and every perimeter edge gets a
    quarter-round fillet of ``bevel_width`` (``bevel_segments`` segments), so nothing is
    razor-sharp. Normals outward, WeightedNormal optional, UVs = side band (perimeter arc
    length x height) + planar caps packed into [0,1]^2.
    """
    P = np.asarray(outline_xy, dtype=np.float64)
    if P.ndim != 2 or P.shape[1] != 2 or len(P) < 3:
        raise ValueError("outline_xy must be >= 3 (x, y) points.")
    h = float(depth)
    if h <= 0:
        raise ValueError("extrude_profile depth must be positive.")
    size = max(float(np.ptp(P[:, 0])), float(np.ptp(P[:, 1])))
    P, _ = _dedupe(P, 1e-9 * size, closed=True)
    P = _ccw(P)
    segs = max(1, int(bevel_segments))
    b = max(0.0, min(float(bevel_width), 0.499 * h))
    outline = _fillet_polygon(P, b, segs)
    bm = bmesh.new()
    uvl = _uv_layer(bm)
    info = _beveled_prism(bm, uvl, outline, h, b, segs, _z_offset(origin, h))
    _finish_uvs(bm, uvl, uv_fit)
    obj = _new_object(name, bm, collection, "extrude_profile")
    if b <= 0:
        obj.data.set_sharp_from_angle(angle=math.radians(30.0))
    if weighted_normals:
        _add_weighted_normal(obj)
    obj["blenduh_uv_authored"] = True
    obj["blenduh_uv_layout"] = str(uv_fit).upper()  # STRIP tiles on purpose (v may exceed 1)
    obj["blenduh_params"] = {"depth": h, "bevel_width": b, "outline_points": info["outline_points"]}
    return obj


def pipe(name: str, points, radius: float = 0.01, profile_segments: int = 24,
         smooth_substeps: int = 8, cap_ends: bool = True, collection: str = "HERO",
         cap_bevel: float | None = None, uv_fit: str = "STRIP"):
    """Sweep a circle of ``radius`` along a Catmull-Rom-smoothed 3D path through ``points``.

    Rotation-minimizing (Bishop, double-reflection) frames: zero twist, no Frenet flips at
    inflections or vertical tangents. ``cap_ends`` closes both ends with a small rounded rim
    (``cap_bevel``, default ``0.3 * radius``) and pure-quad grid caps (``profile_segments %
    4 == 0``), so the tube is a watertight solid with no razor rim. Points are world positions
    (object origin stays at the world origin). UVs: ``u`` = full ``0..1`` circumferential wrap
    (closing quad ends at 1.0), ``v`` = surface arc length / circumference.
    """
    P = np.asarray(points, dtype=np.float64)
    if P.ndim != 2 or P.shape[1] != 3 or len(P) < 2:
        raise ValueError("pipe points must be >= 2 xyz points.")
    r = float(radius)
    if r <= 0:
        raise ValueError("pipe radius must be positive.")
    size = max(float(np.ptp(P, axis=0).max()), r)
    P, _ = _dedupe(P, 1e-9 * size)
    if len(P) < 2:
        raise ValueError("pipe points collapse to a single point.")
    dense = _catmull_rom(P, 32) if len(P) >= 3 else _resample(P, 32)
    dense, _ = _dedupe(dense, 1e-12)
    L = float(_arclen(dense)[-1])
    M = max(3, int(profile_segments))
    b = 0.0
    if cap_ends:
        b = 0.3 * r if cap_bevel is None else float(cap_bevel)
        b = max(0.0, min(b, 0.9 * r, 0.2 * L))
    nseg = max(2, (len(P) - 1) * max(1, int(smooth_substeps)))
    centers = _resample(dense, nseg, b, L - b)
    T = _tangents(centers)
    Nf, Bf = _rotation_minimizing_frames(centers, T)
    th = np.arange(M) * (_TAU / M)
    ring_specs = [(centers[i], Nf[i], Bf[i], r) for i in range(len(centers))]
    if b > 0:
        fs = 3
        start = []
        end = []
        for k in range(1, fs + 1):
            ph = 0.5 * math.pi * k / fs
            rad = r - b + b * math.cos(ph)
            start.append((centers[0] - T[0] * b * math.sin(ph), Nf[0], Bf[0], rad))
            end.append((centers[-1] + T[-1] * b * math.sin(ph), Nf[-1], Bf[-1], rad))
        ring_specs = start[::-1] + ring_specs + end
    bm = bmesh.new()
    uvl = _uv_layer(bm)
    ring_pos = [c + rad * (np.cos(th)[:, None] * n[None, :] + np.sin(th)[:, None] * bb[None, :])
                for c, n, bb, rad in ring_specs]
    rings = [[bm.verts.new(tuple(p)) for p in rp] for rp in ring_pos]
    v_acc = [0.0]
    for i in range(1, len(ring_pos)):
        v_acc.append(v_acc[-1] + float(np.mean(np.linalg.norm(ring_pos[i] - ring_pos[i - 1], axis=1))))
    circ = _TAU * r
    strip = []
    for i in range(len(rings) - 1):
        A, Bv = rings[i], rings[i + 1]
        for k in range(M):
            k1 = (k + 1) % M
            f = bm.faces.new((A[k], A[k1], Bv[k1], Bv[k]))
            f.smooth = True
            u0, u1 = k / M * circ, (k + 1) / M * circ
            uvmap = {A[k]: (u0, v_acc[i]), A[k1]: (u1, v_acc[i]),
                     Bv[k1]: (u1, v_acc[i + 1]), Bv[k]: (u0, v_acc[i + 1])}
            for loop in f.loops:
                loop[uvl].uv = uvmap[loop.vert]
            strip.append(f)
    _tag(bm, strip, 0)
    if cap_ends:
        for cid, idx, nrm in ((1, 0, -T[0]), (2, -1, T[-1])):
            ring = rings[idx]
            if M % 4 == 0 and M >= 8:
                faces = _grid_cap(bm, ring, None, True)
            else:
                faces = [bm.faces.new(list(reversed(ring)) if cid == 1 else ring)]
                faces[0].smooth = True
            _orient_like_neighbors(bm, faces)
            if b <= 0:
                for j in range(M):
                    bm.edges.get((ring[j], ring[(j + 1) % M])).smooth = False
            _planar_uv(uvl, faces, Vector(nrm), Vector(ring_specs[idx][0]))
            _tag(bm, faces, cid)
    bm.normal_update()
    _finish_uvs(bm, uvl, uv_fit)
    obj = _new_object(name, bm, collection, "pipe")
    obj["blenduh_uv_authored"] = True
    obj["blenduh_uv_layout"] = str(uv_fit).upper()  # STRIP tiles on purpose (v may exceed 1)
    obj["blenduh_params"] = {"radius": r, "length": L, "profile_segments": M, "rings": len(rings),
                            "cap_bevel": b}
    return obj


def fuse_organic(name: str, objects, voxel_size: float = 0.005, smooth_iterations: int = 4,
                 decimate_ratio: float | None = None, remove_sources: bool = False,
                 collection: str = "HERO"):
    """Smooth boolean union of overlapping parts: join -> Remesh(VOXEL) -> Smooth (-> Decimate).

    The evaluated world-space geometry of ``objects`` is joined, voxel-remeshed (``voxel_size``
    metres, auto-coarsened to <= 600 voxels across the largest dimension), smoothed and
    optionally decimated, then cleaned (welded, outward normals, smooth shaded, box UVs). The
    new object's origin is the bottom centre of the result. ``remove_sources`` deletes inputs.
    """
    objs = [bpy.data.objects[o] if isinstance(o, str) else o for o in objects]
    objs = [o for o in objs if o is not None and o.type in _MESHABLE]
    if not objs:
        raise ValueError("fuse_organic needs at least one mesh-like object.")
    dg = bpy.context.evaluated_depsgraph_get()
    verts, faces = [], []
    for o in objs:
        ob = o.evaluated_get(dg)
        me = ob.to_mesh()
        try:
            n = len(me.vertices)
            co = np.empty(n * 3)
            me.vertices.foreach_get("co", co)
            mw = np.array(ob.matrix_world)
            wco = co.reshape(n, 3) @ mw[:3, :3].T + mw[:3, 3]
            off = len(verts)
            verts.extend(map(tuple, wco))
            flip = np.linalg.det(mw[:3, :3]) < 0
            for p in me.polygons:
                idx = [off + i for i in p.vertices]
                faces.append(idx[::-1] if flip else idx)
        finally:
            ob.to_mesh_clear()
    vmin, vmax = np.min(verts, axis=0), np.max(verts, axis=0)
    extent = float(np.max(vmax - vmin))
    vs = max(float(voxel_size), extent / 600.0, 1e-5)
    tmp_name = name + "__fuse_src"
    _free_name(tmp_name)
    tmp_me = bpy.data.meshes.new(tmp_name)
    tmp_me.from_pydata(verts, [], faces)
    tmp_me.update()
    tmp = bpy.data.objects.new(tmp_name, tmp_me)
    bpy.context.scene.collection.objects.link(tmp)
    try:
        rem = tmp.modifiers.new("Remesh", "REMESH")
        rem.mode = "VOXEL"
        rem.voxel_size = vs
        rem.adaptivity = 0.0
        rem.use_smooth_shade = True
        if int(smooth_iterations) > 0:
            sm = tmp.modifiers.new("Smooth", "SMOOTH")
            sm.factor = 0.5
            sm.iterations = int(smooth_iterations)
        if decimate_ratio is not None and 0.0 < float(decimate_ratio) < 1.0:
            dec = tmp.modifiers.new("Decimate", "DECIMATE")
            dec.decimate_type = "COLLAPSE"
            dec.ratio = float(decimate_ratio)
        fused = _evaluated_mesh_copy(tmp)
    finally:
        bpy.data.objects.remove(tmp, do_unlink=True)
        if tmp_me.users == 0:
            bpy.data.meshes.remove(tmp_me)
    bm = bmesh.new()
    bm.from_mesh(fused)
    bpy.data.meshes.remove(fused)
    if not bm.faces:
        bm.free()
        raise RuntimeError("fuse_organic: remesh produced no faces (voxel_size too large?).")
    _cleanup(bm, vs * 1e-3)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    lo = Vector(np.min([v.co[:] for v in bm.verts], axis=0).tolist())
    hi = Vector(np.max([v.co[:] for v in bm.verts], axis=0).tolist())
    base = Vector(((lo.x + hi.x) * 0.5, (lo.y + hi.y) * 0.5, lo.z))
    bmesh.ops.translate(bm, verts=list(bm.verts), vec=-base)
    for f in bm.faces:
        f.smooth = True
    uvl = _uv_layer(bm)
    _box_project(bm, uvl)
    _finish_uvs(bm, uvl, "ATLAS")
    src_names = [o.name for o in objs]
    if remove_sources:
        for nm in src_names:
            C.remove_if_exists(nm, "OBJECT")
    obj = _new_object(name, bm, collection, "fuse_organic")
    obj.location = base
    obj["blenduh_fused_from"] = ",".join(src_names)
    obj["blenduh_voxel_size"] = vs
    return obj


# ---------------------------------------------------------------------------
# Arrays, booleans, placement, text, bevel stack
# ---------------------------------------------------------------------------

_AXES = {"X": Vector((1, 0, 0)), "Y": Vector((0, 1, 0)), "Z": Vector((0, 0, 1))}
_RADIAL_REF = {"X": Vector((0, 1, 0)), "Y": Vector((0, 0, 1)), "Z": Vector((1, 0, 0))}


def array(obj, count: int = 4, step=(0.1, 0.0, 0.0), radial_axis: str | None = None,
          radial_radius: float = 0.0, collection: str | None = None, center=None) -> list:
    """Clone ``obj`` into a linear or radial array; returns ``[obj, clone_01, ...]``.

    Element 0 is ``obj`` itself; clones are linked duplicates (shared mesh, copied modifiers)
    named ``f"{obj.name}_{i:02d}"``, replaced on rerun (stale higher-index clones from an older
    run are removed). Linear: clone ``i`` at ``obj + i * step`` (metres). Radial
    (``radial_axis`` in X/Y/Z): ``count`` elements evenly around a ring of ``radial_radius``,
    each rotated to keep facing outward; the ring centre is ``center`` (``obj`` is moved onto
    the ring) or, if omitted, ``radial_radius`` behind ``obj`` along -X (-Y for X, -Z for Y).
    """
    count = max(1, int(count))
    coll_name = collection or (obj.users_collection[0].name if obj.users_collection else "HERO")
    base_mw = obj.matrix_world.copy()
    axis_key = str(radial_axis).upper() if radial_axis else None
    if axis_key and axis_key not in _AXES:
        raise ValueError("radial_axis must be 'X', 'Y', 'Z' or None.")
    if axis_key:
        ax, ref = _AXES[axis_key], _RADIAL_REF[axis_key]
        R = float(radial_radius)
        if center is None:
            ctr = base_mw.translation - ref * R
        else:
            ctr = Vector(center)
            base_mw.translation = ctr + ref * R
            obj.matrix_world = base_mw
    out = [obj]
    for i in range(1, count):
        nm = f"{obj.name}_{i:02d}"
        C.remove_if_exists(nm, "OBJECT")
        clone = obj.copy()
        clone.name = nm
        clone["blenduh_array_of"] = obj.name
        if axis_key:
            rot = Matrix.Rotation(_TAU * i / count, 4, ax)
            clone.matrix_world = (Matrix.Translation(ctr) @ rot @ Matrix.Translation(-ctr)) @ base_mw
        else:
            mw = base_mw.copy()
            mw.translation = base_mw.translation + Vector(step) * i
            clone.matrix_world = mw
        C.link_to_collection(clone, coll_name)
        out.append(clone)
    for i in range(count, 100):
        stale = bpy.data.objects.get(f"{obj.name}_{i:02d}")
        if stale is not None and C.get_tag(stale, "array_of") == obj.name:
            C.remove_if_exists(stale.name, "OBJECT")
    bpy.context.view_layer.update()
    return out


def _mesh_is_closed(me) -> bool:
    bm = bmesh.new()
    bm.from_mesh(me)
    try:
        return _is_closed_bm(bm)
    finally:
        bm.free()


def _evaluated_is_closed(obj) -> bool:
    dg = bpy.context.evaluated_depsgraph_get()
    ob = obj.evaluated_get(dg)
    me = ob.to_mesh()
    try:
        return _mesh_is_closed(me)
    finally:
        ob.to_mesh_clear()


def boolean_cut(target, cutter, operation: str = "DIFFERENCE", solver: str = "AUTO",
                bevel_width: float = 0.0, apply: bool = True, hide_cutter: bool = True) -> dict:
    """Boolean ``target`` with ``cutter``, choosing the solver safely (Blender 5.x).

    ``solver="AUTO"`` inspects both meshes: ``'MANIFOLD'`` only when both are closed manifold
    solids (fast, robust coplanar cuts), else ``'EXACT'`` (+ hole tolerant) — MANIFOLD on an open
    shell silently returns 0 faces. The Boolean goes first in the stack (base mesh, before any
    bevel/WN). ``apply=True`` bakes it into the mesh, falls back to EXACT if a result comes back
    empty, raises instead of ever leaving 0 faces, then welds, dissolves degenerate faces and
    recalculates outward normals. ``bevel_width > 0`` adds the Bevel + WeightedNormal stack.
    ``hide_cutter`` hides the cutter (render + viewport), moves it to ``CUTTERS`` and tags it
    ``blenduh_role = "cutter"`` so audits ignore it. Returns a report dict.
    """
    if target.type != "MESH" or cutter.type not in _MESHABLE:
        raise TypeError("boolean_cut needs a MESH target and a mesh-like cutter.")
    op = str(operation).upper()
    if op not in ("DIFFERENCE", "UNION", "INTERSECT"):
        raise ValueError("operation must be DIFFERENCE, UNION or INTERSECT.")
    t_closed = _mesh_is_closed(target.data)
    c_closed = _evaluated_is_closed(cutter)
    req = str(solver).upper()
    if req == "AUTO":
        chosen = "MANIFOLD" if (t_closed and c_closed) else "EXACT"
    elif req in ("EXACT", "FLOAT", "MANIFOLD"):
        chosen = req
    else:
        raise ValueError("solver must be AUTO, EXACT, FLOAT or MANIFOLD.")
    if chosen == "MANIFOLD" and not (t_closed and c_closed):
        chosen = "EXACT"  # never feed MANIFOLD an open shell (would return 0 faces)

    def add_mod(solver_name):
        mod = target.modifiers.new(f"Boolean_{cutter.name}", "BOOLEAN")
        mod.operation = op
        mod.operand_type = "OBJECT"
        mod.object = cutter
        mod.solver = solver_name
        if solver_name == "EXACT":
            mod.use_self = False
            mod.use_hole_tolerant = not (t_closed and c_closed)
        target.modifiers.move(len(target.modifiers) - 1, 0)
        return mod

    old = target.modifiers.get(f"Boolean_{cutter.name}")
    if old is not None:
        target.modifiers.remove(old)
    report = {"object": target, "solver": chosen, "requested": req, "target_closed": t_closed,
              "cutter_closed": c_closed, "applied": bool(apply), "fallback": False}
    if not apply:
        add_mod(chosen)
    else:
        before = len(target.data.polygons)
        marker = "blenduh_from_target"  # 1 on the target's faces; faces made from the cutter get 0
        attr = target.data.attributes.get(marker) or target.data.attributes.new(marker, "INT", "FACE")
        attr.data.foreach_set("value", [1] * len(target.data.polygons))
        result = None
        for attempt in ([chosen] + (["EXACT"] if chosen != "EXACT" else [])):
            mod = add_mod(attempt)
            others = [(m, m.show_viewport) for m in target.modifiers if m != mod]
            for m, _ in others:
                m.show_viewport = False
            try:
                new_me = _evaluated_mesh_copy(target)
            finally:
                for m, state in others:
                    m.show_viewport = state
                target.modifiers.remove(mod)
            if len(new_me.polygons) > 0:
                result = new_me
                report["solver"] = attempt
                report["fallback"] = attempt != chosen
                break
            bpy.data.meshes.remove(new_me)
        if result is None:
            target.data.attributes.remove(target.data.attributes[marker])
            raise RuntimeError(
                f"boolean_cut({target.name}, {cutter.name}, {op}) produced 0 faces with every solver; "
                "target left unchanged (check the cutter overlaps the target / normals point outward).")
        bm = bmesh.new()
        bm.from_mesh(result)
        lo, hi = C.evaluated_world_bounds([target])
        _cleanup(bm, max(1e-7, 1e-6 * (hi - lo).length))
        closed = _is_closed_bm(bm)
        if closed:
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        uvl = bm.loops.layers.uv.get(UV_NAME)
        mlay = bm.faces.layers.int.get(marker)
        if uvl is not None and mlay is not None:
            cut_faces = [f for f in bm.faces if f[mlay] == 0]
            if cut_faces:  # cutter UVs arrive mirrored/overlapping: re-author them
                _uv_append_faces(bm, uvl, cut_faces)
            report["new_faces"] = len(cut_faces)
        if mlay is not None:
            bm.faces.layers.int.remove(mlay)
        bm.to_mesh(result)
        bm.free()
        old_me = target.data
        old_name = old_me.name
        if marker in old_me.attributes:
            old_me.attributes.remove(old_me.attributes[marker])
        target.data = result
        if old_me.users == 0:
            bpy.data.meshes.remove(old_me)
        result.name = old_name
        report.update({"faces_before": before, "faces": len(result.polygons), "closed": closed})
    if bevel_width and bevel_width > 0:
        add_edge_bevel_and_weighted_normals(target, width=float(bevel_width), segments=2)
    if hide_cutter:
        cutter["blenduh_role"] = "cutter"
        cutter.hide_render = True
        cutter.display_type = "WIRE"
        C.link_to_collection(cutter, "CUTTERS")
        try:
            cutter.hide_set(True)
        except RuntimeError:
            pass
    bpy.context.view_layer.update()
    return report


def _axis_side(side: str):
    s = str(side).upper().strip()
    if len(s) != 2 or s[0] not in "+-" or s[1] not in "XYZ":
        raise ValueError(f"against side must be one of +X -X +Y -Y +Z -Z, got {side!r}")
    return "XYZ".index(s[1]), (1.0 if s[0] == "+" else -1.0)


def place(obj, on=None, align: str = "center", at=None, gap: float = 0.0,
          against=None, world=None) -> dict:
    """Exact placement from evaluated world-space bounds (modifiers included), metres.

    * ``on="ground"`` (or ``None`` without ``against``): rests ``min_z == gap``. XY is kept,
      unless ``at=(x, y)`` is given: then the evaluated XY bounds centre moves to world
      ``(x, y)`` (``B.place(shard, on="ground", at=(0.2, -0.1))``).
    * ``on=other``: ``min_z == other.max_z + gap``; with ``align="center"`` XY is centred on
      ``other`` plus the offset ``at=(dx, dy)`` (default ``(0, 0)``; ``align="none"`` keeps XY).
    * ``world=(wx, wy)``: the evaluated XY bounds centre goes to absolute world ``(wx, wy)``
      whatever ``on`` is (``B.place(knob, on=body, world=(0.05, 0.0))``); overrides ``at``.
    * ``against=(other, "+X"|"-X"|"+Y"|"-Y")``: flush side-to-side with ``gap`` (``obj.min_x ==
      other.max_x + gap`` for "+X"); with ``align="center"`` the other horizontal axis is
      centred on ``other`` (+ ``at``), or set from ``world``. Combine with ``on`` to also rest
      it (then ``gap`` is the side gap only and Z rests flush).
    Returns ``{"delta": (dx, dy, dz), "min": ..., "max": ...}``.
    """
    def _xy(v, name):
        try:
            x, y = (float(c) for c in v)
        except (TypeError, ValueError):
            raise ValueError(f"place({name}=...) must be an (x, y) pair, got {v!r}") from None
        return x, y

    at_xy = _xy(at, "at") if at is not None else None
    world_xy = _xy(world, "world") if world is not None else None
    rel = at_xy or (0.0, 0.0)
    lo, hi = C.evaluated_world_bounds([obj])
    centre = (0.5 * (lo.x + hi.x), 0.5 * (lo.y + hi.y))
    delta = Vector((0.0, 0.0, 0.0))
    al = str(align).lower()
    if al not in ("center", "none", "keep"):
        raise ValueError("align must be 'center' or 'none'.")
    if on is None and against is None:
        on = "ground"
    z_gap = float(gap) if against is None else 0.0  # with ``against``, gap is the side gap
    if isinstance(on, str):
        if on.lower() != "ground":
            on = bpy.data.objects.get(on)
            if on is None:
                raise ValueError("place(on=...) must be 'ground', an object or an object name.")
        else:
            delta.z = z_gap - lo.z
            if at_xy is not None and against is None:  # explicit ground XY (absolute)
                delta.x = at_xy[0] - centre[0]
                delta.y = at_xy[1] - centre[1]
    if on is not None and not isinstance(on, str):
        if on == obj:
            raise ValueError("place: cannot place an object on itself.")
        olo, ohi = C.evaluated_world_bounds([on])
        delta.z = ohi.z + z_gap - lo.z
        if al == "center" and against is None:
            delta.x = 0.5 * (olo.x + ohi.x) + rel[0] - centre[0]
            delta.y = 0.5 * (olo.y + ohi.y) + rel[1] - centre[1]
    flush_axis = None
    if against is not None:
        other, side = against
        if isinstance(other, str):
            other = bpy.data.objects[other]
        axis, sgn = _axis_side(side)
        flush_axis = axis
        olo, ohi = C.evaluated_world_bounds([other])
        if sgn > 0:
            delta[axis] = ohi[axis] + float(gap) - lo[axis]
        else:
            delta[axis] = olo[axis] - float(gap) - hi[axis]
        if al == "center" and axis in (0, 1):
            perp = 1 - axis
            delta[perp] = 0.5 * (olo[perp] + ohi[perp]) + rel[perp] - centre[perp]
    if world_xy is not None:  # absolute world XY wins (except along a flush ``against`` axis)
        for ax in (0, 1):
            if ax != flush_axis:
                delta[ax] = world_xy[ax] - centre[ax]
    mw = obj.matrix_world.copy()
    mw.translation = mw.translation + delta
    obj.matrix_world = mw
    bpy.context.view_layer.update()
    nlo, nhi = C.evaluated_world_bounds([obj])
    return {"delta": tuple(delta), "min": tuple(nlo), "max": tuple(nhi)}


def emboss_text(name: str, text: str, size: float = 0.01, extrude: float = 0.0004,
                bevel: float = 0.0001, align_x: str = "CENTER", align_y: str = "CENTER",
                to_mesh: bool = True, collection: str = "HERO"):
    """Embossed / silk-screen label: ``size`` = font size (m), ``extrude`` = total relief height
    (m, bevel included), ``bevel`` = rounded edge radius (m).

    ``to_mesh=True`` (default) converts to a welded, manifold mesh with outward normals,
    resting on ``z = 0`` (origin at its base, centred per ``align_x/align_y``) and a
    right-handed box-projected ``'UVMap'`` — ready for ``place(label, on=body)``.
    ``to_mesh=False`` keeps an editable FONT object.
    """
    ax, ay = str(align_x).upper(), str(align_y).upper()
    curve_name = name + "_text" if to_mesh else name
    _free_name(name)
    C.remove_if_exists(curve_name, "OBJECT")
    C.remove_if_exists(curve_name, "CURVE")
    bev = max(0.0, min(float(bevel), 0.45 * float(extrude)))
    cu = bpy.data.curves.new(curve_name, "FONT")
    cu.body = str(text)
    cu.size = float(size)
    cu.align_x = ax
    cu.align_y = ay
    cu.extrude = max(0.0, 0.5 * float(extrude) - bev)
    cu.bevel_depth = bev
    cu.bevel_resolution = 1 if bev > 0 else 0
    ob = bpy.data.objects.new(curve_name, cu)
    if not to_mesh:
        C.link_to_collection(ob, collection)
        ob["blenduh_kind"] = "emboss_text"
        return ob
    bpy.context.scene.collection.objects.link(ob)
    try:
        me = _evaluated_mesh_copy(ob)
    finally:
        bpy.data.objects.remove(ob, do_unlink=True)
        if cu.users == 0:
            bpy.data.curves.remove(cu)
    bm = bmesh.new()
    bm.from_mesh(me)
    bpy.data.meshes.remove(me)
    if not bm.verts:
        bm.free()
        raise ValueError(f"emboss_text: text {text!r} produced no geometry.")
    _cleanup(bm, max(1e-9, 1e-5 * float(size)))
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    _split_folded_quads(bm)
    zmin = min(v.co.z for v in bm.verts)
    bmesh.ops.translate(bm, verts=list(bm.verts), vec=(0.0, 0.0, -zmin))
    for f in bm.faces:
        f.smooth = False
    for lay in list(bm.loops.layers.uv.keys()):
        if lay != UV_NAME:
            bm.loops.layers.uv.remove(bm.loops.layers.uv[lay])
    uvl = _uv_layer(bm)
    _box_project(bm, uvl)
    _finish_uvs(bm, uvl, "ATLAS")
    obj = _new_object(name, bm, collection, "emboss_text")
    obj["blenduh_text"] = str(text)
    return obj


def add_edge_bevel_and_weighted_normals(obj, width: float = 0.005, segments: int = 3,
                                        angle_limit_deg: float = 30.0):
    """Non-destructive hard-surface finish: Bevel (angle-limited, arc miters, face strength)
    -> WeightedNormal (FACE_AREA, keep_sharp, face influence), idempotent (reuses its
    modifiers). Applies object scale first (bevel widths are metres only at unit scale).
    """
    if obj.type != "MESH":
        raise TypeError(f"add_edge_bevel_and_weighted_normals needs a MESH, got {obj.type}.")
    C.apply_scale(obj)
    obj.data.shade_smooth()
    bev = obj.modifiers.get("BlenduhBevel")
    if bev is None:
        bev = obj.modifiers.new("BlenduhBevel", "BEVEL")
    bev.offset_type = "OFFSET"
    bev.width = float(width)
    bev.segments = max(1, int(segments))
    bev.profile = 0.5
    bev.limit_method = "ANGLE"
    bev.angle_limit = math.radians(float(angle_limit_deg))
    bev.use_clamp_overlap = True
    bev.loop_slide = True
    bev.miter_outer = "MITER_ARC"
    bev.harden_normals = False
    bev.face_strength_mode = "FSTR_AFFECTED"
    wn = _add_weighted_normal(obj)
    names = [m.name for m in obj.modifiers]
    if names.index(bev.name) > names.index(wn.name):
        obj.modifiers.move(names.index(bev.name), names.index(wn.name))
    return obj


# ---------------------------------------------------------------------------
# Geometry audit
# ---------------------------------------------------------------------------

def _audit_targets(targets):
    if targets is None:
        objs = C.hero_objects()
    else:
        if not isinstance(targets, (list, tuple, set)):
            targets = [targets]
        objs = [bpy.data.objects[t] if isinstance(t, str) else t for t in targets]
    return [o for o in objs if o is not None and o.type in _MESHABLE
            and not o.hide_render and C.get_tag(o, "role") != "cutter"]


def _inspect(obj, dg) -> dict:
    """Topology / shading / scale stats of the evaluated mesh + world-space BVH."""
    ob = obj.evaluated_get(dg)
    me = ob.to_mesh()
    try:
        mw = ob.matrix_world.copy()
        n = len(me.vertices)
        co = np.empty(n * 3)
        me.vertices.foreach_get("co", co)
        co = co.reshape(n, 3)
        polys = [tuple(p.vertices) for p in me.polygons]
        cen = np.empty(len(me.polygons) * 3)
        me.polygons.foreach_get("center", cen)
        cen = cen.reshape(-1, 3)
        bm = bmesh.new()
        bm.from_mesh(me)
    finally:
        ob.to_mesh_clear()
    try:
        info = {"obj": obj, "verts": len(bm.verts), "edges": len(bm.edges), "faces": len(bm.faces)}
        nonman = sum(1 for e in bm.edges if not e.is_manifold)
        info["non_manifold_edges"] = nonman
        info["inconsistent_edges"] = sum(1 for e in bm.edges if e.is_manifold and not e.is_contiguous)
        info["closed"] = nonman == 0 and len(bm.faces) > 0
        info["volume"] = float(bm.calc_volume(signed=True)) if info["closed"] else None
        info["quads"] = sum(1 for f in bm.faces if len(f.verts) == 4)
        info["face_sizes"] = sorted({len(f.verts) for f in bm.faces})
        bm.transform(mw)
        bm.normal_update()
        wco = co @ np.array(mw)[:3, :3].T + np.array(mw)[:3, 3] if n else co
        lo = wco.min(axis=0) if n else np.zeros(3)
        hi = wco.max(axis=0) if n else np.zeros(3)
        diag = float(np.linalg.norm(hi - lo))
        wcen = cen @ np.array(mw)[:3, :3].T + np.array(mw)[:3, 3] if len(cen) else cen
        # Vertices + face centres: face centres sample deep overlaps that box corners miss.
        info.update({"world_co": wco, "probe_co": np.vstack([wco, wcen]) if len(cen) else wco,
                     "min": lo, "max": hi, "diag": diag})
        area_thr = max(1e-14, (1e-6 * diag) ** 2)
        bm.faces.ensure_lookup_table()
        areas = np.array([f.calc_area() for f in bm.faces])
        info["degenerate_faces"] = int(np.sum(areas < area_thr))
        # Razor edge: dihedral > 30° between two faces that both extend far across the edge
        # (a bevel/chamfer strip is narrow across it), or > 60° unless the faces are sub-1.5 mm
        # micro detail (knurl tips). Razor edges are then grouped into connected chains and
        # chains shorter than 1.5 mm (isolated glyph corners) are ignored — a finely tessellated
        # unbeveled rim still chains into one long razor line.
        w_thr = max(0.02 * diag, 0.0015)
        w_abs = 0.0015
        feat = 0.0
        cand = []
        for e in bm.edges:
            if len(e.link_faces) != 2:
                continue
            ang = e.calc_face_angle(0.0)
            if ang <= math.radians(30.0):
                continue
            L = e.calc_length()
            feat += L
            f1, f2 = e.link_faces
            extent = min(areas[f1.index], areas[f2.index]) / max(L, 1e-12)
            if extent > w_thr or (ang > math.radians(60.0) and extent > w_abs):
                cand.append((e.verts[0].index, e.verts[1].index, L))
        parent: dict[int, int] = {}

        def root(x):
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for a, b, _ in cand:
            parent[root(a)] = root(b)
        chain: dict[int, float] = {}
        for a, _, L in cand:
            chain[root(a)] = chain.get(root(a), 0.0) + L
        razor = sum(L for a, _, L in cand if chain[root(a)] >= w_abs)
        info["feature_len"] = feat
        info["razor_len"] = razor
        info["razor_ratio"] = razor / feat if feat > 0 else 0.0
    finally:
        bm.free()
    info["bvh"] = BVHTree.FromPolygons([tuple(p) for p in wco], polys, all_triangles=False) if polys else None
    m3 = mw.to_3x3()
    info["det"] = float(m3.determinant())
    info["scale"] = tuple(abs(s) for s in mw.to_scale())
    return info


def _sample(arr: np.ndarray, limit: int = 2000) -> np.ndarray:
    if len(arr) <= limit:
        return arr
    return arr[:: int(math.ceil(len(arr) / limit))]


def _inside_parity(bvh, p: Vector, max_hits: int = 64) -> bool:
    count = 0
    o = p.copy()
    for _ in range(max_hits):
        loc, _n, _i, _d = bvh.ray_cast(o, _RAY_DIR)
        if loc is None:
            break
        count += 1
        o = loc + _RAY_DIR * 1e-6
    return count % 2 == 1


def _pair_contact(a: dict, b: dict, float_tol: float, pen_tol: float) -> dict:
    """Contact / penetration between two inspected objects (world space)."""
    res = {"touch": False, "depth": 0.0}
    if a["bvh"] is None or b["bvh"] is None:
        return res
    if a["bvh"].overlap(b["bvh"]):
        res["touch"] = True
    for src, dst in ((a, b), (b, a)):
        lo, hi = dst["min"] - float_tol, dst["max"] + float_tol
        pts = src["probe_co"]
        pts = pts[np.all((pts >= lo) & (pts <= hi), axis=1)]
        for p in _sample(pts, 1500):
            v = Vector(p)
            hit = dst["bvh"].find_nearest(v)
            if hit[0] is None:
                continue
            dist = hit[3]
            if dist <= float_tol:
                res["touch"] = True
            if dst["closed"] and dist > pen_tol and _inside_parity(dst["bvh"], v):
                res["touch"] = True
                res["depth"] = max(res["depth"], dist)
    return res


def _underside_samples(a: dict, n_min: int = 5, n_max: int = 128) -> list:
    """World points on ``a``'s actual underside over a grid across its bottom footprint.

    Vertex probes alone miss a narrow support crossing under the middle of a long part
    (a pergola slat resting mid-span on a beam: every vertex sits over the overhangs).
    The grid has at least ``n_min`` interior samples per axis, densified along the long
    axis so the spacing is <= a quarter of the short side (capped at ``n_max``). Each grid
    point is projected up from below the footprint onto ``a``'s own surface, so sloped or
    rounded bottoms report their true local underside, not ``min_z``.
    """
    bvh = a["bvh"]
    if bvh is None:
        return []
    lo, hi = a["min"], a["max"]
    ext = np.maximum(hi[:2] - lo[:2], 1e-9)
    step = max(float(ext.min()) / 4.0, 1e-9)
    counts = [int(min(n_max, max(n_min, math.ceil(e / step)))) for e in ext]
    up = Vector((0.0, 0.0, 1.0))
    z0 = float(lo[2]) - max(1e-4, 1e-3 * float(a["diag"]))
    out = []
    for i in range(counts[0]):
        x = lo[0] + ext[0] * (i + 1) / (counts[0] + 1)
        for j in range(counts[1]):
            y = lo[1] + ext[1] * (j + 1) / (counts[1] + 1)
            loc, _n, _i, _d = bvh.ray_cast(Vector((x, y, z0)), up)
            if loc is not None:
                out.append(loc)
    return out


def _gap_below(a: dict, others: list, ground_z: float) -> float:
    """Smallest vertical gap from ``a``'s underside down to another surface / ground.

    Probes both ``a``'s lowest vertices and a grid of points across its bottom footprint
    (see ``_underside_samples``), casting straight down onto every other part and keeping
    the minimum non-negative distance.
    """
    pts = a["world_co"]
    best = float(a["min"][2] - ground_z)
    if len(pts) == 0:
        return best
    eps = max(1e-6, 1e-6 * float(a["diag"]))
    probes = [Vector(p) for p in pts[np.argsort(pts[:, 2])[:64]]]
    probes += _underside_samples(a)
    down = Vector((0.0, 0.0, -1.0))
    lo_xy, hi_xy = a["min"][:2], a["max"][:2]
    for o in others:
        if o["bvh"] is None:
            continue
        # Only parts whose footprint overlaps ours and that start below our top can support us.
        if np.any(o["min"][:2] > hi_xy) or np.any(o["max"][:2] < lo_xy) or o["min"][2] > a["max"][2]:
            continue
        for p in probes:
            loc, _n, _i, dist = o["bvh"].ray_cast(p + Vector((0.0, 0.0, eps)), down)
            if loc is not None:
                best = min(best, max(0.0, dist - eps))
    return best


def audit_geometry(targets=None, ground_z: float = 0.0, float_tolerance: float = 0.002,
                   penetration_tolerance: float = 0.002, allow_pairs=None) -> dict:
    """Audit evaluated hero meshes; returns the shared verdict ``{ok, fails, warns, stats}``.

    FAIL codes: ``GEO_NON_MANIFOLD`` (boundary/wire/>2-face edges; WARN if the object sets
    ``blenduh_open_shell``), ``GEO_INCONSISTENT_NORMALS`` (neighbouring faces wound oppositely),
    ``GEO_INVERTED_NORMALS`` (closed mesh with negative signed volume), ``GEO_DEGENERATE_FACES``
    (zero area), ``GEO_NEGATIVE_SCALE``, ``GEO_UNAPPLIED_SCALE`` (non-uniform; uniform = WARN),
    ``GEO_RAZOR_EDGES`` (> 35 % of sharp > 30° edge length unbeveled), ``GEO_PRIMITIVE_CUBE`` /
    ``GEO_PRIMITIVE_CYLINDER`` (untouched 8-vert box / n-gon-capped cylinder),
    ``GEO_FLOATING`` (not touching ground or any other part, gap > ``float_tolerance``; opt
    out per object with ``blenduh_allow_float``), ``GEO_BELOW_GROUND``, ``GEO_INTERPENETRATION``
    (BVHTree.FromPolygons overlap deeper than ``penetration_tolerance``; parent/child pairs,
    ``allow_pairs=[(a, b), ...]`` and objects with ``blenduh_allow_overlap`` are exempt).
    Backdrop objects (``blenduh_role == 'backdrop'``) count as support surfaces.
    """
    objs = _audit_targets(targets)
    dg = bpy.context.evaluated_depsgraph_get()
    fails, warns = [], []
    stats = {"objects": {}, "ground_z": ground_z, "float_tolerance": float_tolerance,
             "penetration_tolerance": penetration_tolerance}
    infos = [_inspect(o, dg) for o in objs]
    target_set = set(objs)
    supports = [_inspect(o, dg) for o in bpy.context.scene.objects
                if o.type in _MESHABLE and o not in target_set and C._is_backdrop(o)
                and not o.hide_render]
    allowed = set()
    for pair in allow_pairs or ():
        names = tuple(sorted(p.name if hasattr(p, "name") else str(p) for p in pair))
        allowed.add(names)

    def add(level, code, obj, value, limit, fix):
        (fails if level == "fail" else warns).append(
            {"code": code, "object": obj.name, "value": value, "limit": limit, "fix": fix})

    for info in infos:
        o = info["obj"]
        nm = o.name
        if info["faces"] == 0:
            add("fail", "GEO_EMPTY", o, 0, "> 0 faces", f"rebuild {nm} (a boolean/remesh emptied it)")
            continue
        if info["non_manifold_edges"]:
            lvl = "warn" if C.get_tag(o, "open_shell") else "fail"
            add(lvl, "GEO_NON_MANIFOLD", o, info["non_manifold_edges"], 0,
                "close holes / cap ends (B.lathe(..., thickness=...), cap_ends=True) or weld")
        if info["inconsistent_edges"]:
            add("fail", "GEO_INCONSISTENT_NORMALS", o, info["inconsistent_edges"], 0,
                "bmesh.ops.recalc_face_normals on the mesh")
        if info["volume"] is not None and info["volume"] < 0:
            add("fail", "GEO_INVERTED_NORMALS", o, round(info["volume"], 9), "> 0 m^3",
                "flip normals outward (recalc_face_normals)")
        if info["degenerate_faces"]:
            add("fail", "GEO_DEGENERATE_FACES", o, info["degenerate_faces"], 0,
                "bmesh.ops.dissolve_degenerate + remove_doubles")
        if info["det"] < 0:
            add("fail", "GEO_NEGATIVE_SCALE", o, round(info["det"], 4), "> 0",
                f"mirror in mesh data, not object scale; B.apply_scale({nm})")
        sc = info["scale"]
        if max(abs(s - 1.0) for s in sc) > 1e-4:
            uniform = max(sc) - min(sc) < 1e-4
            add("warn" if uniform else "fail", "GEO_UNAPPLIED_SCALE", o,
                [round(s, 4) for s in sc], "(1, 1, 1)", f"B.apply_scale({nm})")
        if info["razor_len"] > 0:
            ratio = info["razor_ratio"]
            if ratio > 0.35 and info["razor_len"] > 0.05 * info["diag"]:
                add("fail", "GEO_RAZOR_EDGES", o, round(ratio, 3), "<= 0.35",
                    f"B.add_edge_bevel_and_weighted_normals({nm}, width=0.002..0.006)")
            else:
                add("warn", "GEO_RAZOR_EDGES", o, round(ratio, 3), "0", "bevel remaining sharp edges")
        V, E, F = info["verts"], info["edges"], info["faces"]
        if V == 8 and F == 6 and E == 12:
            add("fail", "GEO_PRIMITIVE_CUBE", o, "8v/6f", "modelled form",
                f"B.rounded_box('{nm}', size=..., edge_bevel=0.004)")
        elif V % 2 == 0 and 6 <= V // 2 <= 128 and F == V // 2 + 2 and E == 3 * (V // 2) \
                and info["quads"] == V // 2:
            add("fail", "GEO_PRIMITIVE_CYLINDER", o, f"{V // 2}-seg primitive", "modelled form",
                f"B.chamfered_cylinder('{nm}', bevel_width=...)")
        elif V == 4 and F == 1:
            add("warn", "GEO_PRIMITIVE_PLANE", o, "4v/1f", "thickness", "give it real thickness")
        stats["objects"][nm] = {k: info[k] for k in (
            "verts", "faces", "non_manifold_edges", "inconsistent_edges", "volume",
            "degenerate_faces", "razor_ratio", "razor_len", "closed")}
        stats["objects"][nm].update({"min": [round(float(x), 6) for x in info["min"]],
                                     "max": [round(float(x), 6) for x in info["max"]]})

    # -- pairwise contact / interpenetration
    pool = infos + supports
    touching = {id(i): False for i in infos}
    target_ids = {id(i) for i in infos}
    for ia in range(len(infos)):
        a = infos[ia]
        for b in pool[ia + 1:]:
            if np.any(a["min"] > b["max"] + float_tolerance) or np.any(b["min"] > a["max"] + float_tolerance):
                continue
            c = _pair_contact(a, b, float_tolerance, penetration_tolerance)
            if c["touch"]:
                touching[id(a)] = True
                if id(b) in touching:
                    touching[id(b)] = True
            if c["depth"] > penetration_tolerance and id(b) in target_ids:
                oa, ob = a["obj"], b["obj"]
                key = tuple(sorted((oa.name, ob.name)))
                exempt = (key in allowed or oa.parent == ob or ob.parent == oa
                          or C.get_tag(oa, "allow_overlap") or C.get_tag(ob, "allow_overlap"))
                if not exempt:
                    fails.append({"code": "GEO_INTERPENETRATION", "object": f"{oa.name}<->{ob.name}",
                                  "value": round(c["depth"], 5), "limit": penetration_tolerance,
                                  "fix": f"B.place({oa.name}, on={ob.name}) or fuse_organic / parent them"})
                else:
                    stats.setdefault("allowed_overlaps", []).append([oa.name, ob.name, round(c["depth"], 5)])

    # -- floating / below ground
    for info in infos:
        o = info["obj"]
        if info["faces"] == 0:
            continue
        min_z = float(info["min"][2])
        if min_z < ground_z - penetration_tolerance and not supports:
            add("fail", "GEO_BELOW_GROUND", o, round(ground_z - min_z, 5), penetration_tolerance,
                f"B.place({o.name}, on='ground')")
        grounded = abs(min_z - ground_z) <= float_tolerance
        if grounded or touching[id(info)] or C.get_tag(o, "allow_float"):
            continue
        others = [x for x in pool if x is not info]
        gap = _gap_below(info, others, ground_z)
        if gap > float_tolerance:
            add("fail", "GEO_FLOATING", o, round(gap, 5), float_tolerance,
                f"B.place({o.name}, on='ground' or on=<support>)")
        stats["objects"].setdefault(o.name, {})["gap_below"] = round(gap, 6)
    stats["counted"] = len(infos)
    return C.make_verdict(fails, warns, stats)
