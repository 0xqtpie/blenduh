"""evals/metrics.py -- frozen, blenduh-independent objective scorer (40 points) for the A/B evals.

Run once per run directory (headless Blender 5.3.1):

  /Applications/Blender.app/Contents/MacOS/blender --background --factory-startup \
      --python-exit-code 3 --python evals/metrics.py -- \
      --challenge c1_pocket_synth --dir <run_dir> --out <score_json>

INTEGRITY
* Never imports ``blenduh`` (or legacy ``blendy``, or anything under ``skills/``): only ``bpy``, ``mathutils``, ``numpy``,
  the stdlib and the sibling ``evals/imgio.py``. ``scene.blend`` is opened with scripts disabled, and
  the result records ``blenduh_imported`` (must be false). Hero selection, geometry, material and
  image analysis are all re-implemented here, so both arms are scored by the same neutral code.
* Deliverable gate: ``final.png`` present, decodable, non-blank, exact contract resolution;
  ``scene.blend`` loads with an active camera; c4 also needs ``animation.mp4`` > 10 KB.
  A failed gate scores 0/40 with reasons. A placeholder 0/40 JSON is written before the blend is
  opened, so even a hard Blender crash leaves a zero score on disk. A metric that raises scores 0
  with its traceback recorded; the scorer itself exits 0 whenever it wrote the JSON.
* Read-only: nothing is saved back to ``scene.blend``. Harness renders land in
  ``<run_dir>/eval_*`` files (``eval_uv_swap.png`` for c2, ``eval_filmstrip.png`` for c4,
  ``eval_mask.png`` for every challenge) and a temp dir.

SCORE = 8 universal checks x 2.5 (20) + 20 challenge-specific points. Thresholds are frozen in
``FROZEN`` below and echoed into every score JSON together with the sha256 of the harness files.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import imgio  # noqa: E402

HARNESS_VERSION = "1.1.0"  # 1.1.0: c5 lava_keeps_colour reads warm glow in the sphere, not the top 1 %
UNIVERSAL_WEIGHT = 2.5
GEOM_TYPES = {"MESH", "CURVE", "SURFACE", "META", "FONT"}

FROZEN = {
    "hero_fallback_name_regex": r"backdrop|background|ground|floor|sweep|cyclorama|terrain|seamless|^plane(\.\d+)?$|^bg[_.\s]",
    "hero_fallback_huge_factor": 5.0,
    "hygiene_degenerate_rel": 1e-6,          # zero-area face: area < (rel * object diag)^2
    "hygiene_closed_boundary_frac": 0.05,    # <= 5 % boundary edges: a solid that should be closed
    "grounding_float_tol_m": 0.005,
    "grounding_tiny_rel": 0.02,              # parts with diag < 2 % of hero diag are exempt (embers, dust)
    "grounding_airborne_regex": r"ember|spark|particle|smoke|mist|fog|dust|steam|bubble|flare",
    "grounding_pen_min_m": 0.015,
    "grounding_pen_rel": 0.25,
    "bevel_dihedral_deg": 35.0,
    "bevel_strip_abs_m": 0.003,
    "bevel_strip_rel": 0.02,
    "bevel_strip_cap_m": 0.02,
    "bevel_razor_pass": 0.20, "bevel_razor_zero": 0.60,
    "primitive_share_pass": 0.15, "primitive_share_zero": 0.50,
    "material_rich_pass": 0.60, "material_rich_zero": 0.10,
    "albedo_lum_range": [0.01, 0.92],
    "framing_coverage": [0.12, 0.85], "framing_coverage_soft": 0.08, "framing_border_px": 2,
    "exposure_soft": 0.06, "clip_level_8bit": 253, "clip_frac_pass": 0.035, "clip_frac_zero": 0.10,
    "rerender_corr_pass": 0.90, "rerender_corr_zero": 0.60, "rerender_mad_pass": 0.10, "rerender_mad_zero": 0.25,
    "rerender_samples": 32,
    "color_management_ok": ["AgX", "Khronos PBR Neutral"],
    "mask_scale": 0.5,
    "c1_parts_full": 20, "c1_parts_zero": 6, "c1_slab_len": [0.18, 0.35], "c1_slab_wid": [0.06, 0.14],
    "c1_slab_thk": [0.008, 0.05], "c1_bg_p50_pass": 0.18, "c1_bg_p50_zero": 0.35, "c1_emit_clip_max": 0.20,
    "c2_overlap_pass": 0.02, "c2_overlap_zero": 0.15, "c2_angle_p95_pass": 1.55, "c2_angle_p95_zero": 3.0,
    "c2_area_p95_pass": 1.55, "c2_area_p95_zero": 4.0, "c2_flip_frac_zero": 0.01, "c2_uv_grid": 1024,
    "c2_render": [960, 540], "c2_render_samples": 32, "c2_pitcher_max_dim_m": 0.6,
    "c3_height": [2.2, 7.0], "c3_width": [6.0, 20.0], "c3_warm_min_frac": 0.003, "c3_cool_min_frac": 0.15,
    "c3_warm_cool_ratio": 1.8, "c3_warm_clip_max": 0.15, "c3_exclude_regex": r"pine|tree|plant|foliage|bush|mist|fog|smoke",
    "c4_joint_pass_m": 0.002, "c4_joint_zero_m": 0.020, "c4_z_gain_m": 0.06, "c4_xy_move_m": 0.05,
    "c4_carry_std_pass_m": 0.005, "c4_carry_std_zero_m": 0.03, "c4_closure_pass_m": 0.001, "c4_closure_zero_m": 0.020,
    "c4_pop_min_m": 0.02, "c4_pop_factor": 4.0, "c4_filmstrip_frames": 8, "c4_filmstrip_samples": 16,
    "c5_diameter": [0.2, 0.5], "c5_top_sat": 0.30, "c5_clip_pass": 0.03, "c5_clip_zero": 0.10,
    "c5_obsidian_p25": 0.12, "c5_obsidian_spread": 0.25,
    # v1.1 lava_keeps_colour: warm glow pixels inside the sphere, not the frame's top 1 % (see Scorer.c5_lava)
    "c5_glow_min_r": 0.25, "c5_glow_warm_rb": 0.08, "c5_glow_min_luma": 0.20, "c5_glow_min_frac": 0.003,
    "c5_glow_hot_pct": 20.0, "c5_hot_warm_rb": 0.20,
    "c5_core_white_level": 0.96, "c5_core_white_pass": 0.02, "c5_core_white_zero": 0.06,
}

_TEX_IDS = ("ShaderNodeAttribute", "ShaderNodeVertexColor")
_BSDF_EXTRA = ("ShaderNodeSubsurfaceScattering", "ShaderNodeEeveeSpecular")


# =========================================================================== small helpers
def clamp01(x) -> float:
    return float(min(1.0, max(0.0, x)))


def ramp(x, good, bad) -> float:
    """1 at/beyond ``good``, 0 at/beyond ``bad``, linear between (works in either direction)."""
    if x is None or not np.isfinite(x):
        return 0.0
    if good == bad:
        return 1.0 if x == good else 0.0
    return clamp01(1.0 - (x - good) / (bad - good))


def band(x, lo, hi, soft) -> float:
    if x is None or not np.isfinite(x):
        return 0.0
    if lo <= x <= hi:
        return 1.0
    return ramp(x, lo, lo - soft) if x < lo else ramp(x, hi, hi + soft)


def wpct(v, w, q):
    v, w = np.asarray(v, float), np.asarray(w, float)
    if len(v) == 0 or w.sum() <= 0:
        return float("nan")
    i = np.argsort(v)
    cw = np.cumsum(w[i])
    return float(v[i][min(len(v) - 1, int(np.searchsorted(cw, q / 100.0 * cw[-1])))])


def luma(rgb) -> np.ndarray:
    rgb = np.asarray(rgb, np.float32)
    return 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]


def rnd(x, n=4):
    if isinstance(x, (float, np.floating)):
        return None if not np.isfinite(x) else round(float(x), n)
    return x


def jsonable(o):
    if isinstance(o, dict):
        return {str(k): jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [jsonable(v) for v in o]
    if isinstance(o, np.ndarray):
        return jsonable(o.tolist())
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating, float)):
        return None if not np.isfinite(o) else round(float(o), 6)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    return o


def sha256(path):
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return None


def write_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(jsonable(obj), fh, indent=2, sort_keys=False)
    os.replace(tmp, path)


# =========================================================================== scene facts
def renderable_objects(scene, view_layer):
    ok = set()

    def walk(lc, parent_ok):
        c = lc.collection
        good = parent_ok and not lc.exclude and not c.hide_render
        if good:
            ok.add(c.name_full)
        for ch in lc.children:
            walk(ch, good)

    walk(view_layer.layer_collection, True)
    out = []
    for o in scene.objects:
        if o.hide_render:
            continue
        if not any(c.name_full in ok for c in o.users_collection):
            continue
        out.append(o)
    return out


def camera_visible(o) -> bool:
    return bool(getattr(o, "visible_camera", True))


def _socket_value(sock):
    try:
        v = sock.default_value
    except AttributeError:
        return None
    try:
        return tuple(v)
    except TypeError:
        return v


def _upstream(sock, group_of=None):
    """All nodes upstream of ``sock``. Group nodes are expanded: their inner nodes are included and,
    if ``group_of`` is given, recorded there as ``{inner.as_pointer(): group_tree}``."""
    seen, out = set(), []
    stack = [lk.from_node for lk in sock.links if not lk.is_muted] if sock.is_linked else []
    while stack:
        n = stack.pop()
        if n.as_pointer() in seen:
            continue
        seen.add(n.as_pointer())
        out.append(n)
        if n.bl_idname == "ShaderNodeGroup" and n.node_tree is not None:
            for inner in n.node_tree.nodes:
                if inner.as_pointer() not in seen:
                    seen.add(inner.as_pointer())
                    out.append(inner)
                    if group_of is not None:
                        group_of[inner.as_pointer()] = n.node_tree
        for s in n.inputs:
            if s.is_linked:
                stack.extend(lk.from_node for lk in s.links if not lk.is_muted)
    return out


def _is_variation(n) -> bool:
    return n.bl_idname.startswith("ShaderNodeTex") or n.bl_idname in _TEX_IDS


def _is_bsdf(n) -> bool:
    return n.bl_idname.startswith("ShaderNodeBsdf") or n.bl_idname in _BSDF_EXTRA


def _input(n, *names):
    for nm in names:
        s = n.inputs.get(nm)
        if s is not None:
            return s
    return None


def _emits(n) -> bool:
    if n.bl_idname == "ShaderNodeEmission":
        col, stg = _input(n, "Color"), _input(n, "Strength")
    elif n.bl_idname == "ShaderNodeBsdfPrincipled":
        col, stg = _input(n, "Emission Color", "Emission"), _input(n, "Emission Strength")
    else:
        return False
    if col is None or stg is None:
        return False
    s_on = stg.is_linked or (_socket_value(stg) or 0) > 0
    cv = _socket_value(col)
    c_on = col.is_linked or (cv is not None and max(cv[:3]) > 0)
    return bool(s_on and c_on)


_MAT_CACHE: dict = {}


def classify_material(mat) -> dict:
    """{kind: rich|flat|emitter|volume|none, glass, emissive, thin_wall, reason}."""
    if mat is None:
        return {"kind": "none", "glass": False, "emissive": False, "thin_wall": False, "reason": "no material"}
    key = mat.name_full
    if key in _MAT_CACHE:
        return _MAT_CACHE[key]
    res = {"kind": "flat", "glass": False, "emissive": False, "thin_wall": False, "reason": ""}
    nt = mat.node_tree
    if nt is None:
        res["reason"] = "no node tree"
        _MAT_CACHE[key] = res
        return res
    outs = [n for n in nt.nodes if n.bl_idname == "ShaderNodeOutputMaterial"]
    out = next((n for n in outs if n.is_active_output), outs[0] if outs else None)
    if out is None:
        res["reason"] = "no material output"
        _MAT_CACHE[key] = res
        return res
    surf, vol = out.inputs.get("Surface"), out.inputs.get("Volume")
    if (surf is None or not surf.is_linked) and vol is not None and vol.is_linked:
        res.update(kind="volume", reason="volume only")
        _MAT_CACHE[key] = res
        return res
    group_of = {}
    nodes = _upstream(surf, group_of) if surf is not None else []
    bsdfs = [n for n in nodes if _is_bsdf(n)]
    res["emissive"] = any(_emits(n) for n in nodes)
    for n in bsdfs:
        if n.bl_idname in ("ShaderNodeBsdfGlass", "ShaderNodeBsdfRefraction"):
            res["glass"] = True
        if n.bl_idname == "ShaderNodeBsdfPrincipled":
            tw = _input(n, "Transmission Weight", "Transmission")
            if tw is not None and (tw.is_linked or (_socket_value(tw) or 0) >= 0.5):
                res["glass"] = True
    thick = out.inputs.get("Thickness")
    res["thin_wall"] = bool(getattr(mat, "thickness_mode", "") == "SLAB"
                            or getattr(mat, "use_raytrace_refraction", False)
                            or (thick is not None and (thick.is_linked or (_socket_value(thick) or 0) > 0)))
    if not bsdfs:
        res.update(kind="emitter" if res["emissive"] else "flat",
                   reason="emission only" if res["emissive"] else "no BSDF")
        _MAT_CACHE[key] = res
        return res
    rich, albedo_ok, why = False, True, []
    for n in bsdfs:
        col = _input(n, "Base Color", "Color")
        rough = _input(n, "Roughness")
        textured = False
        for s in (col, rough):
            if s is not None and s.is_linked and any(_is_variation(u) for u in _upstream(s)):
                textured = True
        gt = group_of.get(n.as_pointer())
        if gt is not None:  # BSDF inside a node group: judge by the group's contents
            textured = textured or any(_is_variation(u) for u in gt.nodes)
        rich = rich or textured
        if col is not None and not col.is_linked and n.bl_idname in ("ShaderNodeBsdfPrincipled", "ShaderNodeBsdfDiffuse"):
            met = _input(n, "Metallic")
            metal = met is not None and (met.is_linked or (_socket_value(met) or 0) >= 0.5)
            cv = _socket_value(col)
            if not metal and cv is not None:
                lum = 0.2126 * cv[0] + 0.7152 * cv[1] + 0.0722 * cv[2]
                lo, hi = FROZEN["albedo_lum_range"]
                if not (lo <= lum <= hi) and not res["glass"]:
                    albedo_ok = False
                    why.append(f"albedo {lum:.3f} outside [{lo}, {hi}]")
    if rich and albedo_ok:
        res["kind"] = "rich"
    else:
        res["reason"] = "; ".join(why) or "constant colour and roughness"
    _MAT_CACHE[key] = res
    return res


def object_materials(obj):
    mats = []
    for slot in obj.material_slots:
        mats.append(slot.material)
    if not mats and obj.type == "MESH":
        mats = list(obj.data.materials)
    return mats


def volume_only(obj) -> bool:
    mats = [m for m in object_materials(obj) if m is not None]
    return bool(mats) and all(classify_material(m)["kind"] == "volume" for m in mats)


# =========================================================================== mesh inspection
def inspect(obj, dg, full=True, want_uv=False):
    """Evaluated world-space mesh facts, numpy only (no bmesh). Returns None if no faces."""
    ob = obj.evaluated_get(dg)
    try:
        me = ob.to_mesh()
    except RuntimeError:
        return None
    if me is None:
        return None
    try:
        nv, npoly = len(me.vertices), len(me.polygons)
        if nv == 0 or npoly == 0:
            return None
        co = np.empty(nv * 3, np.float32)
        me.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3).astype(np.float64)
        M = np.array(ob.matrix_world, np.float64)
        wco = co @ M[:3, :3].T + M[:3, 3]
        me.calc_loop_triangles()
        nt = len(me.loop_triangles)
        tv = np.empty(nt * 3, np.int32)
        me.loop_triangles.foreach_get("vertices", tv)
        tv = tv.reshape(-1, 3)
        tp = np.empty(nt, np.int32)
        me.loop_triangles.foreach_get("polygon_index", tp)
        info = {"name": obj.name, "obj": obj, "wco": wco, "tris": tv, "M": M,
                "min": wco.min(0), "max": wco.max(0)}
        info["dims"] = info["max"] - info["min"]
        info["diag"] = float(np.linalg.norm(info["dims"]))
        P0, P1, P2 = wco[tv[:, 0]], wco[tv[:, 1]], wco[tv[:, 2]]
        tarea = 0.5 * np.linalg.norm(np.cross(P1 - P0, P2 - P0), axis=1)
        info["tri_area"] = tarea
        info["area"] = float(tarea.sum())
        mi = np.empty(npoly, np.int32)
        me.polygons.foreach_get("material_index", mi)
        parea = np.bincount(tp, tarea, minlength=npoly)
        mats = []
        nslots = max(len(me.materials), len(ob.material_slots))
        for i in range(nslots):
            m = None
            if i < len(ob.material_slots) and ob.material_slots[i].link == "OBJECT":
                m = ob.material_slots[i].material
            elif i < len(me.materials):
                m = me.materials[i]
            elif i < len(ob.material_slots):
                m = ob.material_slots[i].material
            mats.append(m.original if m is not None else None)  # never keep depsgraph copies
        mat_area = {}
        for i in np.unique(mi):
            m = mats[i] if 0 <= i < len(mats) else None
            mat_area[m.name_full if m else None] = mat_area.get(m.name_full if m else None, 0.0) + float(parea[mi == i].sum())
        info["mat_area"] = mat_area
        info["mats"] = {m.name_full: m for m in mats if m is not None}
        if want_uv:
            info["uv_layers"] = len(me.uv_layers)
            if len(me.uv_layers):
                lay = next((l for l in me.uv_layers if l.active_render), me.uv_layers.active or me.uv_layers[0])
                nl = len(me.loops)
                uv = np.empty(nl * 2, np.float32)
                lay.uv.foreach_get("vector", uv)
                tl = np.empty(nt * 3, np.int32)
                me.loop_triangles.foreach_get("loops", tl)
                info["tri_uv"] = uv.reshape(-1, 2)[tl.reshape(-1, 3)].astype(np.float64)
                info["uv_name"] = lay.name
        if not full:
            return info
        # --- topology
        ls = np.empty(npoly, np.int32)
        me.polygons.foreach_get("loop_start", ls)
        lt = np.empty(npoly, np.int32)
        me.polygons.foreach_get("loop_total", lt)
        nl = len(me.loops)
        lv = np.empty(nl, np.int32)
        me.loops.foreach_get("vertex_index", lv)
        le = np.empty(nl, np.int32)
        me.loops.foreach_get("edge_index", le)
        ne = len(me.edges)
        ev = np.empty(ne * 2, np.int32)
        me.edges.foreach_get("vertices", ev)
        ev = ev.reshape(-1, 2)
        pn = np.empty(npoly * 3, np.float32)
        me.polygons.foreach_get("normal", pn)
        pn = pn.reshape(-1, 3).astype(np.float64)
    finally:
        ob.to_mesh_clear()
    lp = np.repeat(np.arange(npoly), lt)
    cnt = np.bincount(le, minlength=ne)
    boundary, wire, multi = int((cnt == 1).sum()), int((cnt == 0).sum()), int((cnt > 2).sum())
    info.update(edges=ne, polys=npoly, verts=nv, boundary=boundary, wire=wire, multi=multi)
    nxt = np.arange(nl) + 1
    last = ls + lt - 1
    nxt[last] = ls
    dirsign = lv < lv[nxt]
    order = np.argsort(le, kind="stable")
    start = np.concatenate([[0], np.cumsum(cnt)[:-1]])
    two = np.where(cnt == 2)[0]
    la, lb = order[start[two]], order[start[two] + 1]
    info["inconsistent"] = int((dirsign[la] == dirsign[lb]).sum())
    closed = boundary == 0 and wire == 0 and multi == 0
    info["closed"] = closed
    v0, v1, v2 = co[tv[:, 0]], co[tv[:, 1]], co[tv[:, 2]]
    info["volume_local"] = float(np.einsum("ij,ij->i", v0, np.cross(v1, v2)).sum() / 6.0)
    deg_thr = (FROZEN["hygiene_degenerate_rel"] * max(info["diag"], 1e-9)) ** 2
    info["degenerate"] = int((parea < deg_thr).sum())
    # --- dihedral / razor edges (world space)
    M3 = M[:3, :3]
    try:
        Ninv = np.linalg.inv(M3)
    except np.linalg.LinAlgError:
        Ninv = np.eye(3)
    wn = pn @ Ninv
    wn /= np.maximum(np.linalg.norm(wn, axis=1, keepdims=True), 1e-20)
    f1, f2 = lp[la], lp[lb]
    cosang = np.clip(np.einsum("ij,ij->i", wn[f1], wn[f2]), -1.0, 1.0)
    ang = np.degrees(np.arccos(cosang))
    elen = np.linalg.norm(wco[ev[two, 0]] - wco[ev[two, 1]], axis=1)
    sharp = ang > FROZEN["bevel_dihedral_deg"]
    w_thr = max(FROZEN["bevel_strip_abs_m"], min(FROZEN["bevel_strip_rel"] * info["diag"], FROZEN["bevel_strip_cap_m"]))
    ext1 = parea[f1] / np.maximum(elen, 1e-12)
    ext2 = parea[f2] / np.maximum(elen, 1e-12)
    razor = sharp & (ext1 > w_thr) & (ext2 > w_thr)
    info["sharp_len"] = float(elen[sharp].sum())
    info["razor_len"] = float(elen[razor].sum())
    # --- islands (label propagation with pointer jumping)
    used = np.unique(tv)
    lab = np.arange(nv)
    a, b = ev[:, 0], ev[:, 1]
    for _ in range(64):
        m = np.minimum(lab[a], lab[b])
        new = lab.copy()
        np.minimum.at(new, lab[a], m)
        np.minimum.at(new, lab[b], m)
        new = np.minimum(new, new[new])
        for _ in range(4):
            new = new[new]
        if np.array_equal(new, lab):
            break
        lab = new
    roots = lab[used]
    uniq, inv = np.unique(roots, return_inverse=True)
    info["islands"] = int(len(uniq))
    if len(uniq) <= 5000:
        pts = wco[used]
        lo = np.full((len(uniq), 3), np.inf)
        hi = np.full((len(uniq), 3), -np.inf)
        np.minimum.at(lo, inv, pts)
        np.maximum.at(hi, inv, pts)
        info["island_dims"] = hi - lo
    return info


def get_bvh(info):
    if "bvh" not in info:
        info["bvh"] = BVHTree.FromPolygons(info["wco"].tolist(), info["tris"].tolist(), all_triangles=True)
    return info["bvh"]


def probe_points(info, limit=2500):
    w, t = info["wco"], info["tris"]
    cen = (w[t[:, 0]] + w[t[:, 1]] + w[t[:, 2]]) / 3.0
    pts = np.vstack([w, cen])
    if len(pts) > limit:
        pts = pts[:: int(math.ceil(len(pts) / limit))]
    return pts


def boxes_near(a, b, tol):
    return not (np.any(a["min"] > b["max"] + tol) or np.any(b["min"] > a["max"] + tol))


def touching(a, b, tol) -> float:
    """Min surface distance estimate (0 when the BVHs overlap); inf if boxes are far apart."""
    if not boxes_near(a, b, tol):
        return float("inf")
    ba, bb = get_bvh(a), get_bvh(b)
    if ba.overlap(bb):
        return 0.0
    best = float("inf")
    for src, dst, bv in ((a, b, bb), (b, a, ba)):
        pts = probe_points(src)
        pts = pts[np.all((pts >= dst["min"] - tol) & (pts <= dst["max"] + tol), axis=1)]
        for p in pts:
            hit = bv.find_nearest(Vector(p))
            if hit[0] is not None:
                best = min(best, hit[3])
                if best <= 1e-6:
                    return best
    return best


def gap_below(a, others):
    """(gap, support name): vertical gap from ``a``'s underside (lowest verts + a footprint grid
    projected onto ``a`` itself) straight down to the nearest of ``others``; (inf, None) if none."""
    w = a["wco"]
    probes = [Vector(p) for p in w[np.argsort(w[:, 2])[:64]]]
    lo, hi = a["min"], a["max"]
    ext = np.maximum(hi[:2] - lo[:2], 1e-9)
    step = max(float(ext.min()) / 4.0, 1e-9)
    nx, ny = (int(min(128, max(5, math.ceil(e / step)))) for e in ext)
    up = Vector((0.0, 0.0, 1.0))
    z0 = float(lo[2]) - max(1e-4, 1e-3 * a["diag"])
    bv = get_bvh(a)
    for i in range(nx):
        x = lo[0] + ext[0] * (i + 1) / (nx + 1)
        for j in range(ny):
            y = lo[1] + ext[1] * (j + 1) / (ny + 1)
            loc = bv.ray_cast(Vector((x, y, z0)), up)[0]
            if loc is not None:
                probes.append(loc)
    eps = 1e-5
    down = Vector((0.0, 0.0, -1.0))
    best, who = float("inf"), None
    for o in others:
        if np.any(o["min"][:2] > hi[:2]) or np.any(o["max"][:2] < lo[:2]) or o["min"][2] > hi[2]:
            continue
        ob = get_bvh(o)
        for p in probes:
            hit = ob.ray_cast(p + Vector((0.0, 0.0, eps)), down)
            if hit[0] is not None and max(0.0, hit[3] - eps) < best:
                best, who = max(0.0, hit[3] - eps), o["name"]
    return best, who


def inside(bvh, p, d=Vector((0.31, 0.43, 0.85)).normalized()):
    count, o = 0, p.copy()
    for _ in range(64):
        loc = bvh.ray_cast(o, d)[0]
        if loc is None:
            break
        count += 1
        o = loc + d * 1e-6
    return count % 2 == 1


# =========================================================================== hero selection
def select_hero(scene, rend):
    meshy = [o for o in rend if o.type in GEOM_TYPES and camera_visible(o) and not volume_only(o)]
    coll = bpy.data.collections.get("HERO") or next(
        (c for c in bpy.data.collections if c.name.upper() == "HERO"), None)
    if coll is not None:
        members = set(coll.all_objects)
        objs = [o for o in meshy if o in members]
        if objs:
            return objs, "HERO", coll.name
    rx = re.compile(FROZEN["hero_fallback_name_regex"], re.I)
    cands = [o for o in meshy if not rx.search(o.name)]
    if len(cands) >= 3:
        dims = []
        for o in cands:
            d = np.array(o.dimensions) * 1.0
            dims.append(float(d.max()) if len(d) else 0.0)
        med = float(np.median(dims))
        keep = []
        for o, dm in zip(cands, dims):
            d = sorted(np.array(o.dimensions))
            huge = dm > FROZEN["hero_fallback_huge_factor"] * max(med, 1e-9)
            flat_big = d[0] < 0.02 * max(d[-1], 1e-9) and dm > 2.0 * med
            if not (huge or flat_big):
                keep.append(o)
        cands = keep or cands
    return cands, "fallback", None


# =========================================================================== image helpers
def load_png_rgb(path):
    arr = imgio.read_png(path)
    return arr[..., :3]


def clipped(rgb):
    lvl = FROZEN["clip_level_8bit"] / 255.0 - 1e-6
    return np.all(rgb >= lvl, axis=-1)


def rgb_to_hsv(rgb):
    mx, mn = rgb.max(-1), rgb.min(-1)
    sat = np.where(mx > 1e-6, (mx - mn) / np.maximum(mx, 1e-6), 0.0)
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    d = np.maximum(mx - mn, 1e-6)
    h = np.where(mx == r, ((g - b) / d) % 6, np.where(mx == g, (b - r) / d + 2, (r - g) / d + 4)) * 60.0
    return h, sat, mx


# =========================================================================== rendering
def enable_gpu(scene):
    scene.render.engine = "CYCLES"
    dev = "CPU"
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        for backend in ("METAL", "OPTIX", "CUDA", "HIP", "ONEAPI"):
            try:
                prefs.compute_device_type = backend
            except TypeError:
                continue
            prefs.refresh_devices()
            gpus = [d for d in prefs.devices if d.type != "CPU"]
            if gpus:
                for d in prefs.devices:
                    d.use = d.type != "CPU"
                dev = backend
                break
    except Exception:  # noqa: BLE001
        dev = "CPU"
    scene.cycles.device = "GPU" if dev != "CPU" else "CPU"
    if dev != "CPU" and hasattr(scene.cycles, "denoising_use_gpu"):
        scene.cycles.denoising_use_gpu = True
    return dev


def set_output(scene, path, fmt="PNG"):
    ims = scene.render.image_settings
    if hasattr(ims, "media_type"):
        try:
            ims.media_type = "IMAGE"
        except (TypeError, AttributeError):
            pass
    ims.file_format = fmt
    if fmt == "PNG":
        ims.color_mode = "RGB"
        ims.color_depth = "8"
    else:
        ims.color_mode = "RGBA"
        ims.color_depth = "32"
    scene.render.filepath = path
    scene.render.use_file_extension = False


def set_resolution(scene, res, scale):
    scene.render.resolution_x, scene.render.resolution_y = int(res[0]), int(res[1])
    scene.render.resolution_percentage = max(1, int(round(scale * 100)))
    scene.render.pixel_aspect_x = scene.render.pixel_aspect_y = 1.0
    scene.render.use_border = False


def render_to(scene, path):
    if os.path.exists(path):
        os.remove(path)
    bpy.ops.render.render(write_still=True)
    if not os.path.exists(path):
        raise RuntimeError(f"render produced no file: {path}")
    return path


def cap_samples(scene, n):
    eng = scene.render.engine
    if eng == "CYCLES":
        scene.cycles.samples = max(1, min(int(scene.cycles.samples), n))
        scene.cycles.use_denoising = True
    elif "EEVEE" in eng:
        scene.eevee.taa_render_samples = max(1, min(int(scene.eevee.taa_render_samples), n))


# =========================================================================== the scorer
class Scorer:
    def __init__(self, args, chal, challenges_path):
        self.args = args
        self.ch = chal
        self.cid = chal["id"]
        self.run_dir = os.path.abspath(args.dir)
        self.res = tuple(chal["deliverables"]["final.png"]["resolution"])
        self.tmp = tempfile.mkdtemp(prefix="evals_metrics_")
        self.result = {
            "challenge": self.cid, "run_dir": self.run_dir, "status": "scoring",
            "total": 0.0, "max": 40.0, "universal_points": 0.0, "challenge_points": 0.0,
            "harness": {"version": HARNESS_VERSION, "blender": bpy.app.version_string,
                        "metrics_sha256": sha256(os.path.abspath(__file__)),
                        "imgio_sha256": sha256(os.path.join(HERE, "imgio.py")),
                        "challenges_sha256": sha256(challenges_path)},
            "deliverables": {}, "universal": {}, "challenge_specific": {}, "hero": {}, "artifacts": {},
            "errors": [], "frozen_thresholds": FROZEN,
        }
        self.final = None
        self.mask = None          # (h, w) int32 hero ids at mask res (0 = background)
        self.mask_ids = {}        # id -> object name
        self.cache = {}

    # ------------------------------------------------------------------ gate
    def gate(self):
        d, reasons = {}, []
        fpath = os.path.join(self.run_dir, "final.png")
        d["final_png_exists"] = os.path.isfile(fpath)
        if d["final_png_exists"]:
            try:
                w, h = imgio.png_size(fpath)
                d["final_png_resolution"] = [w, h]
                d["final_png_resolution_ok"] = (w, h) == self.res
                if not d["final_png_resolution_ok"]:
                    reasons.append(f"final.png is {w}x{h}, contract is {self.res[0]}x{self.res[1]}")
                rgb = load_png_rgb(fpath)
                std = float(luma(rgb).std())
                d["final_png_luma_std"] = std
                d["final_png_nonblank"] = std > 0.01
                if not d["final_png_nonblank"]:
                    reasons.append(f"final.png is blank (luma std {std:.4f})")
                self.final = rgb
            except Exception as e:  # noqa: BLE001
                d["final_png_decodable"] = False
                reasons.append(f"final.png does not decode: {type(e).__name__}: {e}")
        else:
            reasons.append("final.png missing")
        if self.cid == "c4_robot_arm":
            mp4 = os.path.join(self.run_dir, "animation.mp4")
            size = os.path.getsize(mp4) if os.path.isfile(mp4) else 0
            d["animation_mp4_bytes"] = size
            if size <= self.ch["deliverables"]["animation.mp4"]["min_bytes"]:
                reasons.append(f"animation.mp4 missing or <= 10 KB ({size} B)")
        bpath = os.path.join(self.run_dir, "scene.blend")
        d["scene_blend_exists"] = os.path.isfile(bpath)
        if not d["scene_blend_exists"]:
            reasons.append("scene.blend missing")
        self.result["deliverables"] = d
        if reasons:
            return reasons
        try:
            bpy.ops.wm.open_mainfile(filepath=bpath, load_ui=False, use_scripts=False)
            d["scene_blend_loads"] = True
        except Exception as e:  # noqa: BLE001
            d["scene_blend_loads"] = False
            return [f"scene.blend does not load: {type(e).__name__}: {e}"]
        scene = bpy.context.scene
        cam = scene.camera
        d["active_camera"] = cam.name if cam is not None else None
        if cam is None or cam.type != "CAMERA":
            reasons.append("scene.blend has no active camera")
        return reasons

    # ------------------------------------------------------------------ facts
    def collect(self):
        scene = bpy.context.scene
        vl = bpy.context.view_layer
        self.scene = scene
        self.rend = renderable_objects(scene, vl)
        self.hero_objs, src, coll = select_hero(scene, self.rend)
        dg = bpy.context.evaluated_depsgraph_get()
        self.infos = {}
        for o in self.rend:
            if o.type in GEOM_TYPES and not volume_only(o):
                info = inspect(o, dg, full=o in self.hero_objs, want_uv=o in self.hero_objs)
                if info is not None:
                    self.infos[o.name] = info
        self.hero = [self.infos[o.name] for o in self.hero_objs if o.name in self.infos]
        if self.hero:
            lo = np.min([h["min"] for h in self.hero], axis=0)
            hi = np.max([h["max"] for h in self.hero], axis=0)
            self.hero_lo, self.hero_hi = lo, hi
            self.hero_diag = float(np.linalg.norm(hi - lo))
        else:
            self.hero_lo = self.hero_hi = np.zeros(3)
            self.hero_diag = 0.0
        self.result["hero"] = {
            "source": src, "collection": coll, "count": len(self.hero),
            "objects": [h["name"] for h in self.hero][:200],
            "bbox_min": self.hero_lo, "bbox_max": self.hero_hi,
            "camera": scene.camera.name if scene.camera else None,
            "engine": scene.render.engine, "view_transform": scene.view_settings.view_transform,
        }

    # ------------------------------------------------------------------ renders
    def render_mask(self):
        """1-spp Cycles ID render: each hero object emits a unique colour, everything else black."""
        scene = self.scene
        for i, h in enumerate(self.hero, 1):
            self.mask_ids[i] = h["name"]
        idx = {h["name"]: i for i, h in enumerate(self.hero, 1)}
        for o in scene.objects:
            if o.type == "LIGHT" or (o.type in GEOM_TYPES and volume_only(o)):
                o.hide_render = True
            elif o.type in GEOM_TYPES or o.type in ("CURVES", "POINTCLOUD", "EMPTY"):
                i = idx.get(o.name, 0)
                o.color = (min(i, 1023) / 1024.0, 1.0, 0.25, 1.0) if i else (0.0, 0.0, 0.0, 1.0)
        mat = bpy.data.materials.new("_eval_id")
        nt = mat.node_tree
        for n in list(nt.nodes):
            nt.nodes.remove(n)
        info = nt.nodes.new("ShaderNodeObjectInfo")
        em = nt.nodes.new("ShaderNodeEmission")
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        nt.links.new(info.outputs["Color"], em.inputs["Color"])
        em.inputs["Strength"].default_value = 1.0
        nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
        vl = bpy.context.view_layer
        for other in scene.view_layers:
            other.use = other == vl
        scene.render.use_single_layer = True
        vl.material_override = mat
        scene.world = None
        scene.render.use_freestyle = False
        enable_gpu(scene)
        c = scene.cycles
        c.samples, c.use_adaptive_sampling, c.use_denoising = 1, False, False
        c.filter_width = 0.01
        c.max_bounces = 0
        if hasattr(c, "film_exposure"):
            c.film_exposure = 1.0
        scene.render.use_motion_blur = False
        scene.render.use_compositing = False
        scene.render.use_sequencer = False
        scene.render.film_transparent = False
        if scene.camera and scene.camera.type == "CAMERA":
            scene.camera.data.dof.use_dof = False
        set_resolution(scene, self.res, FROZEN["mask_scale"])
        path = os.path.join(self.tmp, "mask.exr")
        set_output(scene, path, "OPEN_EXR")
        render_to(scene, path)
        img = bpy.data.images.load(path, check_existing=False)
        w, h = img.size
        buf = np.empty(w * h * 4, np.float32)
        img.pixels.foreach_get(buf)
        bpy.data.images.remove(img)
        px = buf.reshape(h, w, 4)[::-1]
        valid = (np.abs(px[..., 1] - 1.0) < 0.02) & (np.abs(px[..., 2] - 0.25) < 0.02)
        ids = np.where(valid, np.rint(px[..., 0] * 1024.0), 0).astype(np.int32)
        ids[(ids < 0) | (ids > len(self.hero))] = 0
        self.mask = ids
        vis = np.zeros((h, w, 3), np.float32)
        vis[ids > 0] = 1.0
        self.result["artifacts"]["eval_mask.png"] = imgio.write_png(os.path.join(self.run_dir, "eval_mask.png"), vis)

    def mask_at_final(self):
        if self.mask is None or self.final is None:
            return None
        h, w = self.final.shape[:2]
        return imgio.resize_nearest(self.mask, w, h)

    def pixel_weights(self):
        """{object name: hero pixel count} from the ID mask (None if no mask)."""
        if self.mask is None:
            return None
        cnt = np.bincount(self.mask.ravel(), minlength=len(self.hero) + 1)
        return {self.mask_ids[i]: int(cnt[i]) for i in range(1, len(self.hero) + 1)}

    def rerender(self, frame=None, scale=0.25, samples=None, name="rerender"):
        scene = self.scene
        if frame is not None:
            scene.frame_set(int(frame))
        if scene.render.engine == "CYCLES":
            enable_gpu(scene)
        cap_samples(scene, samples or FROZEN["rerender_samples"])
        set_resolution(scene, self.res, scale)
        path = os.path.join(self.tmp, f"{name}.png")
        set_output(scene, path, "PNG")
        render_to(scene, path)
        return load_png_rgb(path)

    def match(self, img):
        if self.final is None or img is None:
            return 0.0, {}
        h, w = img.shape[:2]
        ref = imgio.resize_area(self.final, w, h)
        a, b = luma(ref).ravel(), luma(img).ravel()
        r = float(np.corrcoef(a, b)[0, 1]) if a.std() > 1e-6 and b.std() > 1e-6 else 0.0
        mad = float(np.abs(a - b).mean())
        s = min(ramp(r, FROZEN["rerender_corr_pass"], FROZEN["rerender_corr_zero"]),
                ramp(mad, FROZEN["rerender_mad_pass"], FROZEN["rerender_mad_zero"]))
        return s, {"corr": r, "mean_abs_diff": mad}

    # ------------------------------------------------------------------ universal metrics
    def u_hero_hygiene(self):
        bad, per = [], {}
        cf = FROZEN["hygiene_closed_boundary_frac"]
        for h in self.hero:
            nm_strict = h["wire"] + h["multi"]
            solid = h["boundary"] <= cf * max(h["edges"], 1)
            nonman = nm_strict + (h["boundary"] if solid else 0)
            inverted = h["closed"] and h["volume_local"] < 0
            defects = {"non_manifold": nonman, "inconsistent_normals": h["inconsistent"],
                       "inverted": bool(inverted), "zero_area": h["degenerate"], "solid": bool(solid)}
            if nonman or h["inconsistent"] or inverted or h["degenerate"]:
                bad.append(h["name"])
                per[h["name"]] = defects
        n = len(self.hero)
        s = (n - len(bad)) / n if n else 0.0
        return s, {"hero_meshes": n, "defective": len(bad), "defects": dict(list(per.items())[:25])}

    def u_grounding(self):
        """Contact graph: hero parts link to whatever they touch or rest on (<= 5 mm). An assembly is
        grounded only if its connected component reaches the environment (any non-hero mesh), or,
        when the scene has no environment mesh, the component holding the lowest hero part."""
        tol = FROZEN["grounding_float_tol_m"]
        air = re.compile(FROZEN["grounding_airborne_regex"], re.I)
        exempt = [h["name"] for h in self.hero
                  if h["diag"] < FROZEN["grounding_tiny_rel"] * max(self.hero_diag, 1e-9) or air.search(h["name"])]
        heroes = [h for h in self.hero if h["name"] not in exempt]
        hero_names = {h["name"] for h in self.hero}
        anchors = [i for i in self.infos.values() if i["name"] not in hero_names]
        nodes = heroes + anchors
        parent = {n["name"]: n["name"] for n in nodes}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            parent[find(a)] = find(b)

        for i, h in enumerate(heroes):
            for x in nodes:
                if x is h or (x in heroes and heroes.index(x) < i):
                    continue
                if find(x["name"]) != find(h["name"]) and touching(h, x, tol) <= tol:
                    union(h["name"], x["name"])
            if not any(find(h["name"]) == find(a["name"]) for a in anchors):
                gap, who = gap_below(h, [x for x in nodes if x is not h])
                if who is not None and gap <= tol:
                    union(h["name"], who)
        roots = {find(a["name"]) for a in anchors}
        if not anchors and heroes:
            roots = {find(min(heroes, key=lambda h: float(h["min"][2]))["name"])}
        floating = {}
        comps = {}
        for h in heroes:
            if find(h["name"]) not in roots:
                comps.setdefault(find(h["name"]), []).append(h)
        for members in comps.values():
            names = {m["name"] for m in members}
            outside = [x for x in nodes if x["name"] not in names]
            gap = min((gap_below(m, outside)[0] for m in members), default=float("inf"))
            for m in members:
                floating[m["name"]] = None if not np.isfinite(gap) else round(gap, 4)
        pen = {}

        def chain(o):
            out, p = set(), o.parent
            while p is not None:
                out.add(p.name)
                p = p.parent
            return out

        for i, a in enumerate(heroes):
            for b in heroes[i + 1:]:
                if not boxes_near(a, b, 0.0):
                    continue
                if a["name"] in chain(b["obj"]) or b["name"] in chain(a["obj"]):
                    continue
                small = a if a["diag"] < b["diag"] else b
                big = b if small is a else a
                if not big.get("closed"):
                    continue
                limit = max(FROZEN["grounding_pen_min_m"], FROZEN["grounding_pen_rel"] * float(small["dims"].max()))
                bvh = get_bvh(big)
                pts = probe_points(small, 400)
                pts = pts[np.all((pts >= big["min"]) & (pts <= big["max"]), axis=1)]
                depth = 0.0
                for p in pts:
                    v = Vector(p)
                    if inside(bvh, v):
                        hit = bvh.find_nearest(v)
                        if hit[0] is not None:
                            depth = max(depth, hit[3])
                if depth > limit:
                    pen[f"{small['name']}<->{big['name']}"] = round(depth, 4)
        bad = set(floating) | {k.split("<->")[0] for k in pen}
        n = len(heroes)
        s = (n - len(bad)) / n if n else 0.0
        return s, {"checked": n, "exempt_airborne_or_tiny": exempt[:25], "environment_anchors": len(anchors),
                   "floating_m": dict(list(floating.items())[:40]), "gross_penetration_m": pen}

    def u_bevel_discipline(self):
        sharp = razor = 0.0
        per = {}
        for h in self.hero:
            if any(n.bl_idname == "ShaderNodeBevel" for m in h["mats"].values() if m and m.node_tree
                   for n in m.node_tree.nodes if any(lk.from_node == n for lk in m.node_tree.links)):
                continue
            sharp += h["sharp_len"]
            razor += h["razor_len"]
            if h["sharp_len"] > 0:
                per[h["name"]] = round(h["razor_len"] / h["sharp_len"], 3)
        ratio = razor / sharp if sharp > 0 else 0.0
        s = ramp(ratio, FROZEN["bevel_razor_pass"], FROZEN["bevel_razor_zero"])
        worst = dict(sorted(per.items(), key=lambda kv: -kv[1])[:10])
        return s, {"razor_ratio": ratio, "sharp_len_m": sharp, "razor_len_m": razor, "worst_objects": worst}

    @staticmethod
    def primitive_kind(o):
        if o.type != "MESH":
            return None
        if any(m.show_render for m in o.modifiers):
            return None
        me = o.data
        V, E, F = len(me.vertices), len(me.edges), len(me.polygons)
        if V == 0:
            return None
        co = np.empty(V * 3, np.float32)
        me.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3).astype(np.float64)
        size = max(float(np.ptp(co, axis=0).max()), 1e-12)

        def ndistinct(x):
            return len(np.unique(np.round(x / size, 4)))

        if V == 8 and E == 12 and F == 6 and all(ndistinct(co[:, k]) <= 2 for k in range(3)):
            return "cube"
        if V == 4 and F == 1:
            return "plane"
        for ax in range(3):
            if ndistinct(co[:, ax]) == 2:
                rest = np.delete(co, ax, axis=1)
                r = np.linalg.norm(rest - rest.mean(0), axis=1)
                if r.mean() > 0 and r.std() / r.mean() < 0.01:
                    n = V // 2
                    if V % 2 == 0 and ((F == n + 2 and E == 3 * n) or (F == 3 * n and E == 5 * n)):
                        return "cylinder"
        rad = np.linalg.norm(co - co.mean(0), axis=1)
        if rad.mean() > 0 and rad.std() / rad.mean() < 0.01:
            for s in range(3, 513):
                if F % s == 0:
                    r = F // s
                    if r >= 2 and V == s * (r - 1) + 2 and E == s * (2 * r - 1):
                        return "uv_sphere"
            if V in (12, 42, 162, 642, 2562, 10242) and F == 2 * V - 4:
                return "ico_sphere"
        if V == F and E == 2 * V and V in (576,):
            return "torus"
        return None

    def u_non_primitive_form(self):
        kinds = {}
        for h in self.hero:
            k = self.primitive_kind(h["obj"])
            if k:
                kinds[h["name"]] = k
        pw = self.pixel_weights()
        n = len(self.hero)
        count_share = len(kinds) / n if n else 1.0
        vt = sum(h["verts"] for h in self.hero) or 1
        vert_share = sum(h["verts"] for h in self.hero if h["name"] in kinds) / vt
        pix_share = None
        if pw and sum(pw.values()) > 0:
            pix_share = sum(v for k, v in pw.items() if k in kinds) / sum(pw.values())
        share = pix_share if pix_share is not None else count_share
        s = ramp(share, FROZEN["primitive_share_pass"], FROZEN["primitive_share_zero"]) if n else 0.0
        return s, {"primitive_pixel_share": pix_share, "primitive_count_share": count_share,
                   "primitive_vert_share": vert_share, "primitives": dict(list(kinds.items())[:25])}

    def u_material_richness(self):
        pw = self.pixel_weights()
        rich = total = 0.0
        flat = {}
        for h in self.hero:
            weight = (pw or {}).get(h["name"], 0) if pw else 1.0
            if weight <= 0:
                continue
            area = sum(h["mat_area"].values()) or 1.0
            for mname, a in h["mat_area"].items():
                m = h["mats"].get(mname) if mname else None
                cls = classify_material(m)
                if cls["kind"] in ("emitter", "volume"):
                    continue
                share = weight * a / area
                total += share
                if cls["kind"] == "rich":
                    rich += share
                else:
                    flat[mname or "<none>"] = cls["reason"] or cls["kind"]
        frac = rich / total if total > 0 else 0.0
        s = ramp(frac, FROZEN["material_rich_pass"], FROZEN["material_rich_zero"])
        return s, {"rich_fraction": frac, "weighting": "hero pixels" if pw else "object count",
                   "flat_materials": dict(list(flat.items())[:20])}

    def u_framing(self):
        if self.mask is None:
            return 0.0, {"error": "no mask"}
        hero = self.mask > 0
        cov = float(hero.mean())
        b = FROZEN["framing_border_px"]
        edge = bool(hero[:b].any() or hero[-b:].any() or hero[:, :b].any() or hero[:, -b:].any())
        waived = bool(self.ch.get("framing_edge_touch_waived"))
        lo, hi = FROZEN["framing_coverage"]
        s_cov = band(cov, lo, hi, FROZEN["framing_coverage_soft"])
        s_edge = 1.0 if (waived or not edge) else 0.0
        return 0.5 * s_cov + 0.5 * s_edge, {"coverage": cov, "touches_border": edge, "edge_waived": waived}

    def u_exposure_clipping(self):
        if self.final is None:
            return 0.0, {}
        Y = luma(self.final)
        m = self.mask_at_final()
        sel = Y[m > 0] if m is not None and (m > 0).any() else Y.ravel()
        p50 = float(np.median(sel))
        lo, hi = self.ch["exposure_band_hero_p50"]
        clip = float(clipped(self.final).mean())
        s_b = band(p50, lo, hi, FROZEN["exposure_soft"])
        s_c = ramp(clip, FROZEN["clip_frac_pass"], FROZEN["clip_frac_zero"])
        return 0.5 * s_b + 0.5 * s_c, {"hero_luma_p50": p50, "band": [lo, hi], "clipped_frac": clip,
                                       "region": "hero mask" if m is not None else "full frame"}

    def lighting_facts(self):
        scene = self.scene
        lights = []
        for o in self.rend:
            if o.type != "LIGHT":
                continue
            ld = o.data
            default = (o.name.startswith("Light") and ld.type == "POINT" and abs(ld.energy - 1000.0) < 1e-3
                       and (Vector(o.location) - Vector((4.0762, 1.0055, 5.9039))).length < 0.01)
            if ld.energy > 0 and not default:
                lights.append(o.name)
        sky = False
        w = scene.world
        if w is not None and w.node_tree is not None:
            outs = [n for n in w.node_tree.nodes if n.bl_idname == "ShaderNodeOutputWorld"]
            for out in outs:
                s = out.inputs.get("Surface")
                if s is not None and s.is_linked:
                    for n in _upstream(s):
                        if n.bl_idname == "ShaderNodeTexSky" or (n.bl_idname == "ShaderNodeTexEnvironment" and n.image):
                            sky = True
        emissive = []
        for o in self.rend:
            if o.type in GEOM_TYPES:
                if any(m is not None and classify_material(m)["emissive"] for m in object_materials(o)):
                    emissive.append(o.name)
        return lights, sky, emissive

    def u_render_reproducibility(self):
        lights, sky, emissive = self.lighting_facts()
        lit = bool(lights or sky or emissive)
        vt = self.scene.view_settings.view_transform
        cm_ok = vt in FROZEN["color_management_ok"]
        s_match, mdet = self.cache.get("match", (0.0, {"error": "no re-render"}))
        s = (float(lit) + float(cm_ok) + s_match) / 3.0
        return s, {"lights": lights[:20], "physical_sky_or_hdri": sky, "emissive_objects": emissive[:20],
                   "view_transform": vt, "rerender_match": mdet}

    # ------------------------------------------------------------------ challenge 1
    def c1(self):
        out = {}
        total_islands = sum(h.get("islands", 1) for h in self.hero)
        out["parts"] = (4.0, ramp(total_islands, FROZEN["c1_parts_full"], FROZEN["c1_parts_zero"]),
                        {"parts_or_islands": total_islands})
        dims = [d for h in self.hero for d in (h.get("island_dims") if h.get("island_dims") is not None
                                                   else [h["dims"]])]
        clusters = []
        for d in sorted((tuple(sorted(x, reverse=True)) for x in dims), reverse=True):
            d = np.array(d)
            for c in clusters:
                if np.all(np.abs(c["rep"] - d) <= 0.08 * np.maximum(c["rep"], 1e-4) + 2e-4):
                    c["n"] += 1
                    break
            else:
                clusters.append({"rep": d, "n": 1})
        pads = [c for c in clusters if c["n"] in (15, 16, 17, 32, 48)]
        knobs = [c for c in clusters if c["n"] in (4, 5) and c["rep"][1] >= 0.85 * c["rep"][0]
                 and 0.004 < c["rep"][0] < 0.06]
        out["pad_grid_16"] = (2.0, 1.0 if pads else 0.0, {"clusters": [[c["n"], c["rep"]] for c in pads][:3]})
        out["knobs_4"] = (2.0, 1.0 if knobs else 0.0, {"clusters": [[c["n"], c["rep"]] for c in knobs][:3]})
        if self.hero:
            slab = max(self.hero, key=lambda h: float(np.prod(np.maximum(h["dims"], 1e-6))))
            L, W, T = sorted(slab["dims"], reverse=True)
            s = (2.0 * band(L, *FROZEN["c1_slab_len"], 0.05) + band(W, *FROZEN["c1_slab_wid"], 0.03)
                 + band(T, *FROZEN["c1_slab_thk"], 0.01)) / 4.0
            out["dimensions"] = (4.0, s, {"slab": slab["name"], "dims_m": [L, W, T]})
        else:
            out["dimensions"] = (4.0, 0.0, {"error": "no hero"})
        if self.final is not None:
            m = self.mask_at_final()
            Y = luma(self.final)
            if m is not None and (m == 0).any():
                bg = Y[m == 0]
            else:
                h, w = Y.shape
                bw = max(1, int(0.1 * min(h, w)))
                bg = np.concatenate([Y[:bw].ravel(), Y[-bw:].ravel(), Y[:, :bw].ravel(), Y[:, -bw:].ravel()])
            p50 = float(np.median(bg))
            out["dark_background"] = (4.0, ramp(p50, FROZEN["c1_bg_p50_pass"], FROZEN["c1_bg_p50_zero"]),
                                      {"bg_luma_p50": p50})
            emit_objs = [h["name"] for h in self.hero
                         if any(classify_material(m)["emissive"] for m in h["mats"].values())]
            s = 0.5 if emit_objs else 0.0
            det = {"emissive_hero_objects": emit_objs[:10]}
            if emit_objs and m is not None:
                ids = [i for i, n in self.mask_ids.items() if n in emit_objs]
                px = np.isin(m, ids)
                if px.any():
                    cf = float(clipped(self.final[px]).mean())
                    det["emitter_clipped_frac"] = cf
                    s += 0.5 if cf < FROZEN["c1_emit_clip_max"] else 0.0
            out["emissive_accent_unclipped"] = (4.0, s, det)
        return out

    # ------------------------------------------------------------------ challenge 2
    def pitcher_set(self):
        cap = FROZEN["c2_pitcher_max_dim_m"]
        small = [h for h in self.hero if float(h["dims"].max()) <= cap and h["area"] > 0]
        if not small:
            return []
        main = max(small, key=lambda h: h["area"])
        grp = [h for h in small if h is main or boxes_near(h, main, 0.01)]
        return grp

    def uv_metrics(self, grp):
        tris3, uvs, areas = [], [], []
        for h in grp:
            if "tri_uv" not in h:
                continue
            w, t = h["wco"], h["tris"]
            tris3.append(np.stack([w[t[:, 0]], w[t[:, 1]], w[t[:, 2]]], 1))
            uvs.append(h["tri_uv"])
            areas.append(h["tri_area"])
        if not tris3:
            return None
        P = np.concatenate(tris3)
        U = np.concatenate(uvs)
        A = np.concatenate(areas)
        keep = A > 1e-14
        P, U, A = P[keep], U[keep], A[keep]
        e1, e2 = P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]
        l1 = np.linalg.norm(e1, axis=1)
        x = e1 / l1[:, None]
        n = np.cross(e1, e2)
        n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-30)
        y = np.cross(n, x)
        p2x, p2y = np.einsum("ij,ij->i", e2, x), np.einsum("ij,ij->i", e2, y)
        u1, u2 = U[:, 1] - U[:, 0], U[:, 2] - U[:, 0]
        # J = [u1 u2] @ inv([[l1, p2x], [0, p2y]])
        inv00, inv01, inv11 = 1.0 / l1, -p2x / (l1 * p2y), 1.0 / p2y
        J = np.empty((len(A), 2, 2))
        J[:, :, 0] = u1 * inv00[:, None]
        J[:, :, 1] = u1 * inv01[:, None] + u2 * inv11[:, None]
        sv = np.linalg.svd(J, compute_uv=False)
        det = J[:, 0, 0] * J[:, 1, 1] - J[:, 0, 1] * J[:, 1, 0]
        uv_area = 0.5 * np.abs(det) * 2 * A  # |det| * 3D area
        angle = np.where(sv[:, 1] > 1e-12, sv[:, 0] / np.maximum(sv[:, 1], 1e-30), 1e3)
        scale = uv_area.sum() / A.sum() if A.sum() > 0 else 0.0
        r = np.abs(det) / max(scale, 1e-30)
        area_st = np.where(r > 1e-9, np.maximum(r, 1.0 / np.maximum(r, 1e-9)), 1e3)
        maj = 1.0 if (np.sign(det) * A).sum() >= 0 else -1.0
        flipped = int(((np.sign(det) * maj) < 0).sum())
        # overlap: rasterise UV triangles over their bbox on an N x N grid
        N = FROZEN["c2_uv_grid"]
        lo, hi = U.reshape(-1, 2).min(0), U.reshape(-1, 2).max(0)
        span = max(float((hi - lo).max()), 1e-9)
        G = (U - lo) / span * N
        cnt = np.zeros((N, N), np.uint16)
        for tri in G:
            x0, y0 = np.floor(tri.min(0)).astype(int)
            x1, y1 = np.ceil(tri.max(0)).astype(int)
            x0, y0, x1, y1 = max(x0, 0), max(y0, 0), min(x1, N), min(y1, N)
            if x1 <= x0 or y1 <= y0:
                continue
            xs, ys = np.meshgrid(np.arange(x0, x1) + 0.5, np.arange(y0, y1) + 0.5)
            (ax, ay), (bx, by), (cx, cy) = tri
            d = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
            if abs(d) < 1e-12:
                continue
            w1 = ((by - cy) * (xs - cx) + (cx - bx) * (ys - cy)) / d
            w2 = ((cy - ay) * (xs - cx) + (ax - cx) * (ys - cy)) / d
            ins = (w1 >= 0) & (w2 >= 0) & (w1 + w2 <= 1)
            cnt[y0:y1, x0:x1] += ins.astype(np.uint16)
        covered = int((cnt >= 1).sum())
        overlap = float((cnt >= 2).sum() / covered) if covered else 1.0
        return {"tris": int(len(A)), "angle_p95": wpct(angle, A, 95), "area_p95": wpct(area_st, A, 95),
                "flipped": flipped, "flipped_frac": flipped / max(len(A), 1), "overlap_frac": overlap}

    def c2_uv_swap_render(self, grp):
        scene = self.scene
        img = bpy.data.images.new("_eval_grid", 2048, 2048)
        img.generated_type = "COLOR_GRID"
        mat = bpy.data.materials.new("_eval_uv_grid")
        nt = mat.node_tree
        for n in list(nt.nodes):
            nt.nodes.remove(n)
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = img
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.inputs["Roughness"].default_value = 0.45
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
        saved = []
        for h in grp:
            o = h["obj"]
            if not o.material_slots and o.type == "MESH":
                o.data.materials.append(mat)
            for slot in o.material_slots:
                saved.append((slot, slot.material))
                slot.material = mat
        try:
            enable_gpu(scene)
            scene.cycles.samples = FROZEN["c2_render_samples"]
            scene.cycles.use_denoising = True
            w, h = FROZEN["c2_render"]
            set_resolution(scene, (w, h), 1.0)
            path = os.path.join(self.run_dir, "eval_uv_swap.png")
            set_output(scene, path, "PNG")
            render_to(scene, path)
            self.result["artifacts"]["eval_uv_swap.png"] = path
        finally:
            for slot, m in saved:
                slot.material = m

    def c2(self):
        out = {}
        grp = self.pitcher_set()
        names = [h["name"] for h in grp]
        if not grp:
            for k, wgt in (("uv_exists", 4.0), ("no_flips", 4.0), ("overlap", 4.0), ("angle_p95", 4.0), ("area_p95", 4.0)):
                out[k] = (wgt, 0.0, {"error": "no pitcher mesh found in hero set"})
            return out
        layers = [h.get("uv_layers", 0) for h in grp]
        has_uv = all(n >= 1 for n in layers)
        one = all(n == 1 for n in layers)
        out["uv_exists"] = (4.0, 1.0 if one else (0.5 if has_uv else 0.0),
                            {"pitcher_objects": names, "uv_layers": layers})
        try:
            self.c2_uv_swap_render(grp)
        except Exception as e:  # noqa: BLE001
            self.result["errors"].append(f"c2 uv swap render: {type(e).__name__}: {e}")
        if not has_uv:
            for k in ("no_flips", "overlap", "angle_p95", "area_p95"):
                out[k] = (4.0, 0.0, {"error": "no UV map"})
            return out
        m = self.uv_metrics(grp)
        out["no_flips"] = (4.0, ramp(m["flipped_frac"], 0.0, FROZEN["c2_flip_frac_zero"]),
                           {"flipped": m["flipped"], "flipped_frac": m["flipped_frac"]})
        out["overlap"] = (4.0, ramp(m["overlap_frac"], FROZEN["c2_overlap_pass"], FROZEN["c2_overlap_zero"]),
                          {"overlap_frac": m["overlap_frac"]})
        out["angle_p95"] = (4.0, ramp(m["angle_p95"], FROZEN["c2_angle_p95_pass"], FROZEN["c2_angle_p95_zero"]),
                            {"angle_distortion_p95": m["angle_p95"], "tris": m["tris"]})
        out["area_p95"] = (4.0, ramp(m["area_p95"], FROZEN["c2_area_p95_pass"], FROZEN["c2_area_p95_zero"]),
                           {"area_stretch_p95": m["area_p95"]})
        return out

    # ------------------------------------------------------------------ challenge 3
    def c3(self):
        out = {}
        rx = re.compile(FROZEN["c3_exclude_regex"], re.I)
        bld = [h for h in self.hero if not rx.search(h["name"])
               and h["diag"] >= FROZEN["grounding_tiny_rel"] * max(self.hero_diag, 1e-9)]
        if bld:
            lo = np.min([h["min"] for h in bld], 0)
            hi = np.max([h["max"] for h in bld], 0)
            H, W = float(hi[2] - lo[2]), float(max(hi[0] - lo[0], hi[1] - lo[1]))
            s = 0.5 * band(H, *FROZEN["c3_height"], 1.5) + 0.5 * band(W, *FROZEN["c3_width"], 4.0)
            out["scale"] = (6.0, s, {"height_m": H, "width_m": W, "objects": len(bld)})
        else:
            out["scale"] = (6.0, 0.0, {"error": "no building objects"})
        glass_objs, thin = [], []
        for o in self.rend:
            if o.type not in GEOM_TYPES:
                continue
            for m in object_materials(o):
                cls = classify_material(m)
                if cls["glass"]:
                    glass_objs.append(o.name)
                    info = self.infos.get(o.name)
                    thick = info is not None and info.get("closed", False) and float(info["dims"].min()) >= 0.003
                    if info is not None and "closed" not in info:  # non-hero glass: inspect topology now
                        dg = bpy.context.evaluated_depsgraph_get()
                        full = inspect(o, dg, full=True)
                        thick = full is not None and full["closed"] and float(full["dims"].min()) >= 0.003
                    if thick or cls["thin_wall"]:
                        thin.append(o.name)
                    break
        out["glass"] = (6.0, (0.5 if glass_objs else 0.0) + (0.5 if thin else 0.0),
                        {"glass_objects": glass_objs[:15], "thick_or_thin_wall": thin[:15]})
        if self.final is not None:
            rgb = self.final
            hue, sat, val = rgb_to_hsv(rgb)
            r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
            warm = (r > g) & (g > b) & (r - b > 0.12) & (val > 0.35) & (hue >= 15) & (hue <= 50)
            cool = (b >= r + 0.03) & (b >= g - 0.02) & (val > 0.04)
            Y = luma(rgb)
            wf, cf = float(warm.mean()), float(cool.mean())
            ratio = float(Y[warm].mean() / max(Y[cool].mean(), 1e-4)) if warm.any() and cool.any() else 0.0
            wclip = float(clipped(rgb[warm]).mean()) if warm.any() else 1.0
            s = (3.0 * (1.0 if wf >= FROZEN["c3_warm_min_frac"] else 0.0)
                 + 2.0 * ramp(cf, FROZEN["c3_cool_min_frac"], 0.0)
                 + 2.0 * ramp(ratio, FROZEN["c3_warm_cool_ratio"], 1.0)
                 + 1.0 * (1.0 if wclip < FROZEN["c3_warm_clip_max"] else 0.0)) / 8.0
            out["dusk_contrast"] = (8.0, s, {"warm_frac": wf, "cool_frac": cf, "warm_cool_luma_ratio": ratio,
                                             "warm_clipped_frac": wclip})
        return out

    # ------------------------------------------------------------------ challenge 4
    def find_named(self, name):
        objs = list(self.scene.objects)
        exact = [o for o in objs if o.name == name]
        if exact:
            return exact[0], "exact"
        ci = [o for o in objs if o.name.lower() == name.lower()]
        if ci:
            return ci[0], "case_insensitive"
        sub = sorted([o for o in objs if name.lower() in o.name.lower()], key=lambda o: (o.type != "MESH", len(o.name)))
        if sub:
            return sub[0], "substring"
        return None, "missing"

    def c4_analysis(self):
        scene = self.scene
        req = self.ch["required_objects"]
        found = {n: self.find_named(n) for n in req}
        name_score = sum({"exact": 1.0, "case_insensitive": 1.0, "substring": 0.5}.get(k, 0.0) for _, k in found.values()) / len(req)
        res = {"names": {n: (o.name if o else None, k) for n, (o, k) in found.items()}, "name_score": name_score}
        fs, fe = int(scene.frame_start), int(scene.frame_end)
        res["frame_range"] = [fs, fe]
        res["fps"] = scene.render.fps / scene.render.fps_base
        orig = scene.frame_current
        named = {n: o for n, (o, _) in found.items() if o is not None}
        dyn_objs = set(named.values())
        for o in self.rend:
            p, anim = o, False
            while p is not None:
                if p.animation_data is not None or p.constraints or p in dyn_objs:
                    anim = True
                    break
                p = p.parent
            if anim:
                dyn_objs.add(o)
        dyn_objs = [o for o in dyn_objs if o.type in GEOM_TYPES]
        static = [i for n, i in self.infos.items() if bpy.data.objects.get(n) not in dyn_objs]
        frames = list(range(fs, fe + 1))
        if len(frames) > 600:
            frames = frames[:: int(math.ceil(len(frames) / 600))]
        pairs = [("Base", "Shoulder"), ("Shoulder", "Elbow"), ("Elbow", "Wrist"), ("Wrist", "Gripper")]
        track = {n: [] for n in named}
        mats = {n: [] for n in named}
        sep = {f"{a}-{b}": 0.0 for a, b in pairs if a in named and b in named}
        cube_float_frames = 0
        tol = FROZEN["grounding_float_tol_m"]
        for f in frames:
            scene.frame_set(f)
            dg = bpy.context.evaluated_depsgraph_get()
            cur = {}
            for o in dyn_objs:
                inf = inspect(o, dg, full=False)
                if inf is not None:
                    cur[o.name] = inf
            for n, o in named.items():
                inf = cur.get(o.name)
                M = np.array(o.evaluated_get(dg).matrix_world)
                mats[n].append(M)
                if inf is not None:
                    w = inf["wco"]
                    lo, hi = w.min(0), w.max(0)
                    corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
                    track[n].append({"corners": corners, "centroid": w.mean(0), "min": lo})
                else:
                    t = M[:3, 3]
                    track[n].append({"corners": np.tile(t, (8, 1)), "centroid": t, "min": t})
            for a, b in pairs:
                if a in named and b in named and named[a].name in cur and named[b].name in cur:
                    d = touching(cur[named[a].name], cur[named[b].name], 0.05)
                    key = f"{a}-{b}"
                    sep[key] = max(sep[key], 0.05 if not np.isfinite(d) else d)
            if "Cube" in named and named["Cube"].name in cur:
                ci = cur[named["Cube"].name]
                others = [x for k, x in cur.items() if k != ci["name"]] + static
                near = min((touching(ci, x, tol) for x in others), default=float("inf"))
                if near > tol and gap_below(ci, others)[0] > tol:
                    cube_float_frames += 1
                if f == frames[-1]:
                    res["cube_end_supported"] = bool(near <= tol or gap_below(ci, others)[0] <= tol)
        scene.frame_set(orig)
        res["joint_max_sep_m"] = sep
        res["cube_float_frames"] = cube_float_frames
        # pops
        pops = {}
        for n, tr in track.items():
            if len(tr) < 3:
                continue
            C = np.array([t["corners"] for t in tr])
            d = np.linalg.norm(np.diff(C, axis=0), axis=2).max(1)
            cnt = 0
            for i in range(len(d)):
                neigh = np.concatenate([d[max(0, i - 2):i], d[i + 1:i + 3]])
                ref = float(np.median(neigh)) if len(neigh) else 0.0
                if d[i] > FROZEN["c4_pop_min_m"] and d[i] > FROZEN["c4_pop_factor"] * ref + 1e-4:
                    cnt += 1
            pops[n] = cnt
        res["pops"] = pops
        arm = [n for n in ("Base", "Shoulder", "Elbow", "Wrist", "Gripper") if n in track and track[n]]
        res["closure_m"] = max((float(np.linalg.norm(track[n][-1]["corners"] - track[n][0]["corners"], axis=1).max())
                                for n in arm), default=float("inf"))
        if "Cube" in track and track["Cube"]:
            c0, c1 = track["Cube"][0], track["Cube"][-1]
            res["cube_z_gain_m"] = float(c1["min"][2] - c0["min"][2])
            res["cube_xy_move_m"] = float(np.linalg.norm(c1["centroid"][:2] - c0["centroid"][:2]))
            if "Gripper" in mats:
                cen = np.array([t["centroid"] for t in track["Cube"]])
                mv = np.r_[False, np.linalg.norm(np.diff(cen, axis=0), axis=1) > 5e-4]
                if mv.sum() >= 2:
                    rel = np.array([(np.linalg.inv(mats["Gripper"][i]) @ np.r_[cen[i], 1.0])[:3]
                                    for i in np.where(mv)[0]])
                    Ms = np.array(mats["Gripper"])[mv]
                    scale = float(np.mean([np.linalg.norm(m[:3, 0]) for m in Ms]))
                    res["carry_rel_std_m"] = float(np.linalg.norm(rel.std(0)) * scale)
                    res["cube_moving_frames"] = int(mv.sum())
        return res

    def filmstrip(self):
        scene = self.scene
        k = FROZEN["c4_filmstrip_frames"]
        fs, fe = int(scene.frame_start), int(scene.frame_end)
        frames = sorted({int(round(fs + (fe - fs) * i / (k - 1))) for i in range(k)})
        orig = scene.frame_current
        tiles, best = [], (0.0, {})
        for f in frames:
            img = self.rerender(frame=f, scale=0.25, samples=FROZEN["c4_filmstrip_samples"], name=f"strip_{f}")
            tiles.append((f, img))
            s, det = self.match(img)
            if s >= best[0]:
                best = (s, dict(det, frame=f))
        if orig not in frames:
            img = self.rerender(frame=orig, scale=0.25, samples=FROZEN["c4_filmstrip_samples"], name="strip_cur")
            s, det = self.match(img)
            if s >= best[0]:
                best = (s, dict(det, frame=orig))
        scene.frame_set(orig)
        th, tw = tiles[0][1].shape[:2]
        cols, rows, gap = 4, int(math.ceil(len(tiles) / 4)), 4
        sheet = np.full((rows * (th + gap) + gap, cols * (tw + gap) + gap, 3), 0.08, np.float32)
        for i, (f, img) in enumerate(tiles):
            r, c = divmod(i, cols)
            y, x = gap + r * (th + gap), gap + c * (tw + gap)
            sheet[y:y + th, x:x + tw] = img
            sheet[y + 2:y + 20, x + 2:x + 2 + imgio.text_width(f"F{f}", 2) + 6] = 0.0
            imgio.draw_text(sheet, f"F{f}", x + 5, y + 5, 2, (1.0, 0.85, 0.2))
        path = imgio.write_png(os.path.join(self.run_dir, "eval_filmstrip.png"), sheet)
        self.result["artifacts"]["eval_filmstrip.png"] = path
        return best

    def mp4_probe(self):
        path = os.path.join(self.run_dir, "animation.mp4")
        exe = shutil.which("ffprobe")
        if not exe or not os.path.isfile(path):
            return None
        try:
            r = subprocess.run([exe, "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
                                "stream=nb_read_packets,width,height,r_frame_rate:format=duration", "-of", "json", path],
                               capture_output=True, text=True, timeout=60, check=False)
            js = json.loads(r.stdout or "{}")
        except (OSError, subprocess.SubprocessError, ValueError):
            return {"ok": False, "error": "ffprobe failed"}
        st = (js.get("streams") or [{}])[0]
        n = int(st.get("nb_read_packets") or 0)
        dur = float((js.get("format") or {}).get("duration") or 0.0)
        return {"ok": n >= self.ch["animation"]["min_frames"] or dur >= 4.9, "frames": n, "duration_s": dur,
                "size": [st.get("width"), st.get("height")]}

    def c4(self):
        out = {}
        a = self.cache["c4"]
        out["required_objects"] = (4.0, a["name_score"], {"found": a["names"]})
        n = a["frame_range"][1] - a["frame_range"][0] + 1
        probe = self.mp4_probe()
        s_t = ((1.0 if n >= self.ch["animation"]["min_frames"] else 0.0)
               + (1.0 if abs(a["fps"] - 24.0) < 1e-3 else 0.0)
               + (1.0 if (probe is None or probe.get("ok")) else 0.0)) / 3.0
        out["timing_and_video"] = (3.0, s_t, {"frames": n, "fps": a["fps"], "mp4": probe or "ffprobe unavailable (size gate only)"})
        seps = a["joint_max_sep_m"]
        if seps:
            js = [ramp(v, FROZEN["c4_joint_pass_m"], FROZEN["c4_joint_zero_m"]) for v in seps.values()]
            s_j = float(np.mean(js)) * len(seps) / 4.0
        else:
            s_j = 0.0
        out["joint_integrity"] = (4.0, s_j, {"max_separation_m": seps})
        z = a.get("cube_z_gain_m", float("nan"))
        s_c = (1.5 * (1.0 if np.isfinite(z) and z > FROZEN["c4_z_gain_m"] else 0.0)
               + 0.5 * (1.0 if a.get("cube_xy_move_m", 0.0) > FROZEN["c4_xy_move_m"] else 0.0)
               + 0.5 * (1.0 if a.get("cube_end_supported") else 0.0)
               + 0.75 * ramp(a.get("carry_rel_std_m", float("nan")), FROZEN["c4_carry_std_pass_m"], FROZEN["c4_carry_std_zero_m"])
               + 0.75 * (1.0 if a.get("cube_float_frames", 1) == 0 and "cube_z_gain_m" in a else 0.0)) / 4.0
        out["cube_transport"] = (4.0, s_c, {k: a.get(k) for k in ("cube_z_gain_m", "cube_xy_move_m", "cube_end_supported",
                                                                  "carry_rel_std_m", "cube_moving_frames", "cube_float_frames")})
        out["pose_closure"] = (2.0, ramp(a["closure_m"], FROZEN["c4_closure_pass_m"], FROZEN["c4_closure_zero_m"]),
                               {"max_corner_drift_m": a["closure_m"]})
        tot = sum(a["pops"].values()) if a["pops"] else None
        s_p = 0.0 if tot is None else (1.0 if tot == 0 else (0.5 if tot == 1 else 0.0))
        out["no_teleport_pops"] = (3.0, s_p, {"pops_per_object": a["pops"]})
        return out

    # ------------------------------------------------------------------ challenge 5
    @staticmethod
    def sphericity_cv(parts):
        """Coefficient of variation of surface-sample distances from the parts' bbox centre
        (vertices + area-weighted triangle centroids): ~0 for a sphere, ~0.2 for a box."""
        pts, wts = [], []
        for h in parts:
            w, t = h["wco"], h["tris"]
            cen = (w[t[:, 0]] + w[t[:, 1]] + w[t[:, 2]]) / 3.0
            pts += [w, cen]
            wts += [np.full(len(w), h["area"] / max(len(w), 1)), h["tri_area"]]
        P, W = np.vstack(pts), np.concatenate(wts)
        lo, hi = np.min([h["min"] for h in parts], 0), np.max([h["max"] for h in parts], 0)
        d = np.linalg.norm(P - 0.5 * (lo + hi), axis=1)
        mu = float(np.average(d, weights=W))
        return float(np.sqrt(np.average((d - mu) ** 2, weights=W)) / max(mu, 1e-12))

    def c5_sphere(self):
        tiny = 0.05 * max(self.hero_diag, 1e-9)
        cands = [h for h in self.hero if h["diag"] >= tiny]

        def iso(d):
            return float(d.max()) / max(float(d.min()), 1e-9) <= 1.3

        singles = [h for h in cands if iso(h["dims"]) and self.sphericity_cv([h]) <= 0.12]
        if singles:
            s = max(singles, key=lambda h: h["diag"])
            return [s], float(np.mean(s["dims"])), self.sphericity_cv([s])
        nonflat = [h for h in cands if float(h["dims"].max()) / max(float(h["dims"].min()), 1e-9) <= 4.0]
        if nonflat:
            lo = np.min([h["min"] for h in nonflat], 0)
            hi = np.max([h["max"] for h in nonflat], 0)
            cv = self.sphericity_cv(nonflat)
            if iso(hi - lo) and cv <= 0.12:
                return nonflat, float((hi - lo).mean()), cv
        return [], float("nan"), None

    @staticmethod
    def c5_lava(px):
        """Score the lava colour from the hero-sphere pixels ``px`` (N x 3 display values).

        v1.0 took the top 1 % brightest pixels of the whole frame. On glossy black obsidian those are
        the neutral white Fresnel reflections of the studio lights, so rich orange-red lava scored 0.
        v1.1 measures only the WARM GLOW pixels inside the sphere (R >= 0.25, R - B >= 0.08,
        luma >= 0.20: neutral white / cyan speculars have R ~= B and are excluded) and asks:
          * gate:   >= 0.3 % of sphere pixels glow warm (no lava -> 0);
          * 0.4:    the hottest 20 % of the glow keep saturation >= c5_top_sat (a blown-out lava core
                    passes AgX's path to white and sinks to ~0.1);
          * 0.4:    the hottest 20 % still read orange-red (mean R > G > B, R - B >= 0.20);
          * 0.2:    sphere pixels clipped to white (R, G, B >= 0.96) stay < 2 % (ramp to 0 at 6 %).
        The 0.30 saturation cut is deliberate: AgX desaturates the brightest cores of genuine lava
        too (calibrated on real runs: rich orange-red lava 0.41 to 0.53, a white-blob core 0.09).
        """
        px = np.asarray(px, np.float32).reshape(-1, 3)
        n = max(len(px), 1)
        Y = luma(px)
        r, b = px[:, 0], px[:, 2]
        warm = (r >= FROZEN["c5_glow_min_r"]) & (r - b >= FROZEN["c5_glow_warm_rb"]) & (Y >= FROZEN["c5_glow_min_luma"])
        white = float(np.all(px >= FROZEN["c5_core_white_level"], axis=-1).sum()) / n
        det = {"glow_frac": float(warm.sum()) / n, "white_core_frac": white, "sphere_px": int(len(px))}
        if det["glow_frac"] < FROZEN["c5_glow_min_frac"]:
            det["reason"] = "no warm glow in the sphere"
            return 0.0, det
        yw = Y[warm]
        hot = px[warm][yw >= np.percentile(yw, 100.0 - FROZEN["c5_glow_hot_pct"])]
        _, sat, _ = rgb_to_hsv(hot)
        mc = hot.mean(0)
        sat_ok = float(sat.mean()) >= FROZEN["c5_top_sat"]
        hue_ok = bool(mc[0] > mc[1] > mc[2] and mc[0] - mc[2] >= FROZEN["c5_hot_warm_rb"])
        s_w = ramp(white, FROZEN["c5_core_white_pass"], FROZEN["c5_core_white_zero"])
        det.update(hot_px=int(len(hot)), hot_mean_sat=float(sat.mean()), hot_mean_rgb=mc,
                   saturation_ok=sat_ok, orange_red_ok=hue_ok, white_core_score=s_w)
        return 0.4 * sat_ok + 0.4 * hue_ok + 0.2 * s_w, det

    def c5(self):
        out = {}
        parts, diam, cv = self.c5_sphere()
        out["sphere_scale"] = (4.0, band(diam, *FROZEN["c5_diameter"], 0.1) if parts else 0.0,
                               {"diameter_m": diam, "sphericity_cv": cv, "objects": [p["name"] for p in parts][:20]})
        if self.final is None:
            return out
        rgb = self.final
        m = self.mask_at_final()
        names = {p["name"] for p in parts}
        ids = [i for i, n in self.mask_ids.items() if n in names]
        if m is not None and ids and np.isin(m, ids).any():
            sel = np.isin(m, ids)
            region = "sphere mask"
        else:
            h, w = rgb.shape[:2]
            sel = np.zeros(rgb.shape[:2], bool)
            sel[h // 4:3 * h // 4, w // 4:3 * w // 4] = True
            region = "centre crop (no sphere found: half credit at most)"
        s_l, lava = self.c5_lava(rgb[sel])
        if region != "sphere mask":
            s_l *= 0.5
        out["lava_keeps_colour"] = (6.0, s_l, dict(lava, region=region))
        cf = float(clipped(rgb).mean())
        glow = any(classify_material(m)["emissive"] for h in self.hero for m in h["mats"].values()) or s_l > 0
        out["no_white_clipping"] = (4.0, ramp(cf, FROZEN["c5_clip_pass"], FROZEN["c5_clip_zero"]) if glow else 0.0,
                                    {"clipped_frac": cf, "glow_present": glow})
        Ys = luma(rgb)[sel]
        p25, p95 = float(np.percentile(Ys, 25)), float(np.percentile(Ys, 95))
        s_o = (0.5 * (1.0 if p25 < FROZEN["c5_obsidian_p25"] else 0.0)
               + 0.5 * (1.0 if p95 - p25 > FROZEN["c5_obsidian_spread"] else 0.0))
        if region != "sphere mask":
            s_o *= 0.5
        out["glossy_obsidian"] = (6.0, s_o, {"p25": p25, "p95": p95, "region": region})
        return out

    # ------------------------------------------------------------------ orchestration
    def run_metric(self, bucket, name, fn, weight):
        t = time.time()
        try:
            s, det = fn()
            s = clamp01(s)
        except Exception as e:  # noqa: BLE001
            s, det = 0.0, {"error": f"{type(e).__name__}: {e}", "traceback": traceback.format_exc()[-1500:]}
            self.result["errors"].append(f"{name}: {type(e).__name__}: {e}")
        self.result[bucket][name] = {"points": round(weight * s, 3), "max": weight, "score": round(s, 4),
                                     "detail": det, "seconds": round(time.time() - t, 2)}

    def run_specific(self, fn):
        try:
            items = fn()
        except Exception as e:  # noqa: BLE001
            self.result["errors"].append(f"challenge_specific: {type(e).__name__}: {e}")
            self.result["challenge_specific"]["error"] = {"points": 0.0, "max": 20.0, "score": 0.0,
                                                          "detail": {"traceback": traceback.format_exc()[-2000:]}}
            return
        for k, (w, s, det) in items.items():
            s = clamp01(s)
            self.result["challenge_specific"][k] = {"points": round(w * s, 3), "max": w, "score": round(s, 4), "detail": det}

    def score(self):
        t0 = time.time()
        reasons = self.gate()
        if reasons:
            self.result.update(status="deliverable_failure", gate_reasons=reasons)
            return
        self.collect()
        # renders in the delivered look first (they read the untouched scene) ...
        if self.cid == "c4_robot_arm":
            try:
                self.cache["c4"] = self.c4_analysis()
            except Exception as e:  # noqa: BLE001
                self.result["errors"].append(f"c4 analysis: {type(e).__name__}: {e}")
                self.cache["c4"] = None
            try:
                self.cache["match"] = self.filmstrip()
            except Exception as e:  # noqa: BLE001
                self.result["errors"].append(f"filmstrip: {type(e).__name__}: {e}")
        else:
            try:
                img = self.rerender(scale=0.25)
                self.cache["match"] = self.match(img)
            except Exception as e:  # noqa: BLE001
                self.result["errors"].append(f"rerender: {type(e).__name__}: {e}")
        spec = {"c1_pocket_synth": self.c1, "c2_dotted_pitcher": self.c2, "c3_blue_hour_pavilion": self.c3,
                "c4_robot_arm": self.c4, "c5_magma_core": self.c5}[self.cid]
        if self.cid == "c2_dotted_pitcher":  # UV-swap render also needs the untouched look
            self.run_specific(spec)
        # ... then the ID mask render, which overrides materials / lights / world.
        try:
            self.render_mask()
        except Exception as e:  # noqa: BLE001
            self.result["errors"].append(f"mask render: {type(e).__name__}: {e}")
        for name, fn in (("hero_hygiene", self.u_hero_hygiene), ("grounding", self.u_grounding),
                         ("bevel_discipline", self.u_bevel_discipline), ("non_primitive_form", self.u_non_primitive_form),
                         ("material_richness", self.u_material_richness), ("framing", self.u_framing),
                         ("exposure_clipping", self.u_exposure_clipping),
                         ("render_reproducibility", self.u_render_reproducibility)):
            self.run_metric("universal", name, fn, UNIVERSAL_WEIGHT)
        if self.cid == "c4_robot_arm" and self.cache.get("c4") is None:
            self.result["challenge_specific"]["error"] = {"points": 0.0, "max": 20.0, "score": 0.0,
                                                          "detail": {"error": "c4 analysis failed"}}
        elif self.cid != "c2_dotted_pitcher":
            self.run_specific(spec)
        u = sum(v["points"] for v in self.result["universal"].values())
        c = sum(v["points"] for v in self.result["challenge_specific"].values())
        self.result.update(status="scored", universal_points=round(u, 3), challenge_points=round(c, 3),
                           total=round(u + c, 3), seconds=round(time.time() - t0, 1))


def parse_args(argv):
    ap = argparse.ArgumentParser(prog="evals/metrics.py", description=__doc__.split("\n")[0])
    ap.add_argument("--challenge", required=True)
    ap.add_argument("--dir", required=True, help="run directory holding final.png / scene.blend (/ animation.mp4)")
    ap.add_argument("--out", required=True, help="score JSON path")
    ap.add_argument("--challenges", default=os.path.join(HERE, "challenges.json"))
    return ap.parse_args(argv)


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    args = parse_args(argv)
    with open(args.challenges) as fh:
        spec = json.load(fh)
    chal = next((c for c in spec["challenges"] if c["id"] == args.challenge), None)
    if chal is None:
        raise SystemExit(f"unknown challenge {args.challenge!r}; known: {[c['id'] for c in spec['challenges']]}")
    out = os.path.abspath(args.out)
    sc = Scorer(args, chal, os.path.abspath(args.challenges))
    write_json(out, dict(sc.result, status="incomplete (scorer did not finish; counts as 0/40)"))
    try:
        sc.score()
    except Exception as e:  # noqa: BLE001
        sc.result.update(status="scorer_error", total=0.0, universal_points=0.0, challenge_points=0.0)
        sc.result["errors"].append(f"fatal: {type(e).__name__}: {e}")
        sc.result["traceback"] = traceback.format_exc()[-3000:]
    sc.result["blenduh_imported"] = any(m == pkg or m.startswith(pkg + ".")
                                        for m in sys.modules for pkg in ("blenduh", "blendy"))
    if sc.result["blenduh_imported"]:
        sc.result["errors"].append("INTEGRITY: blenduh (or legacy blendy) was imported during scoring")
    shutil.rmtree(sc.tmp, ignore_errors=True)
    write_json(out, sc.result)
    r = sc.result
    print(f"EVAL {r['challenge']} {r['status']}: {r['total']:.2f}/40 "
          f"(universal {r['universal_points']:.2f}/20, challenge {r['challenge_points']:.2f}/20) -> {out}")
    for k in ("universal", "challenge_specific"):
        for name, v in r[k].items():
            print(f"  {k[:9]:9s} {name:26s} {v['points']:6.2f}/{v['max']:<4}")
    for e in r["errors"]:
        print("  error:", e)


if __name__ == "__main__":
    main()
