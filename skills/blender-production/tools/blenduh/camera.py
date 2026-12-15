"""blenduh.camera — Tool 5: cinematography, auto-framing, unified render / review / deliver.

Verified against Blender 5.3.1. Hard rules baked in (see research/07, 12, 14):

* FOV comes from ``cam.data.view_frame(scene=scene)`` (aspect- and sensor-fit-exact);
  ``angle_x`` / ``angle_y`` ignore the render aspect and are never used.
* ``shift_x`` / ``shift_y`` are normalised to the FITTED frame dimension (the longest
  side under ``sensor_fit='AUTO'``), so vertical shift is scaled by the aspect ratio.
* Architectural framing keeps the camera level (pitch 0) and recentres with ``shift_y``
  (2-point perspective: verticals stay exactly parallel).
* ``dof.focus_object`` is cleared before any numeric ``dof.focus_distance``.
* Camera animation uses slotted actions: ``OBJECT`` slot (location / rotation) and
  ``CAMERA`` slot (lens / focus) on ONE shared action, via
  ``_compat.get_or_create_channelbag``. Handheld noise uses ``blend_type='ADD'``.
* Renders are written by ``render.render(write_still=True)`` (one AgX pass); composited
  sheets go through ``_compat.save_rgba_u8_png`` — never ``img.save_render()``.

Public verbs: ``camera``, ``frame``, ``animate_camera``, ``render_hero_mask``,
``analyze_render_image``, ``render``, ``review``, ``deliver``.
"""

from __future__ import annotations

import datetime as _dt
import json
import math
import os
import time

import numpy as np

try:
    import bpy
    from bpy_extras.object_utils import world_to_camera_view
    from mathutils import Matrix, Vector
except ImportError:  # pragma: no cover - only outside Blender
    bpy = None
    Matrix = Vector = world_to_camera_view = None

from . import _compat as C

__all__ = [
    "CAMERA_PRESETS",
    "camera",
    "frame",
    "animate_camera",
    "render_hero_mask",
    "analyze_render_image",
    "render",
    "review",
    "deliver",
]

# Curated starting points (research/07 §7.1). ``camera(**preset)`` + ``frame(**preset)``.
CAMERA_PRESETS = {
    "PRODUCT_HERO": {"lens_mm": 85.0, "azimuth_deg": 35.0, "elevation_deg": 18.0, "fill_ratio": 0.72},
    "ARCHITECTURAL": {"lens_mm": 24.0, "azimuth_deg": 30.0, "elevation_deg": 0.0, "fill_ratio": 0.78,
                      "architectural_shift": True},
    "CINEMA_ESTABLISHING": {"lens_mm": 35.0, "azimuth_deg": 38.0, "elevation_deg": 14.0, "fill_ratio": 0.65},
    "PORTRAIT_HERO": {"lens_mm": 85.0, "azimuth_deg": 25.0, "elevation_deg": 8.0, "fill_ratio": 0.74},
    "MACRO_DETAIL": {"lens_mm": 105.0, "azimuth_deg": 22.0, "elevation_deg": 12.0, "fill_ratio": 0.80},
    "STANDARD_50MM": {"lens_mm": 50.0, "azimuth_deg": 35.0, "elevation_deg": 20.0, "fill_ratio": 0.72},
}

_NON_GEOMETRY = {"CAMERA", "LIGHT", "LIGHT_PROBE", "LIGHTPROBE", "SPEAKER"}
_MESHABLE = {"MESH", "CURVE", "SURFACE", "FONT", "META"}
_RENDERABLE = {"MESH", "CURVE", "SURFACE", "FONT", "META", "CURVES", "POINTCLOUD", "VOLUME",
               "GREASEPENCIL"}
_STD_STOPS = (5.6, 6.3, 7.1, 8.0, 9.0, 10.0, 11.0, 13.0, 14.0, 16.0)
_FSTOP_MIN, _FSTOP_MAX = 5.6, 16.0
_EDGE_MARGIN = 0.04
_AUDIT_CAMERAS = ("BlenduhAuditDetail", "BlenduhAuditOverview")


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------

class _Saved:
    """Record attribute values before changing them; ``restore()`` undoes in reverse."""

    def __init__(self):
        self._items = []

    @staticmethod
    def _freeze(value):
        if value is None or isinstance(value, (bool, int, float, str)):
            return value
        if bpy is not None and isinstance(value, bpy.types.ID):
            return value
        try:
            return tuple(value)
        except TypeError:
            return value

    def set(self, obj, attr: str, value) -> bool:
        try:
            old = self._freeze(getattr(obj, attr))
        except AttributeError:
            return False
        try:
            setattr(obj, attr, value)
        except (AttributeError, TypeError, ValueError):
            return False
        self._items.append((obj, attr, old))
        return True

    def restore(self) -> None:
        for obj, attr, old in reversed(self._items):
            try:
                setattr(obj, attr, old)
            except (AttributeError, TypeError, ValueError, ReferenceError):
                pass
        self._items.clear()


def _jsonable(v):
    """Recursively convert numpy / mathutils / bpy values into JSON-safe Python."""
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_jsonable(x) for x in v]
    if isinstance(v, (bool, np.bool_)):
        return bool(v)
    if isinstance(v, (int, np.integer)):
        return int(v)
    if isinstance(v, (float, np.floating)):
        f = float(v)
        return f if math.isfinite(f) else None
    if isinstance(v, np.ndarray):
        return _jsonable(v.tolist())
    if v is None or isinstance(v, str):
        return v
    if bpy is not None and isinstance(v, bpy.types.ID):
        return v.name
    try:
        return [_jsonable(x) for x in v]
    except TypeError:
        return str(v)


def _r(x, n=4):
    return None if x is None else round(float(x), n)


def _scene():
    return bpy.context.scene


def _resolve_targets(targets) -> list:
    """Object / Collection / name / iterable / None (-> HERO objects) -> list of Objects."""
    if targets is None:
        return list(C.hero_objects())
    if isinstance(targets, str):
        obj = bpy.data.objects.get(targets)
        if obj is not None:
            return [obj]
        coll = bpy.data.collections.get(targets)
        if coll is not None:
            return [o for o in coll.all_objects if o.type not in _NON_GEOMETRY]
        raise ValueError(f"No object or collection named {targets!r}.")
    if isinstance(targets, bpy.types.Object):
        return [targets]
    if isinstance(targets, bpy.types.Collection):
        return [o for o in targets.all_objects if o.type not in _NON_GEOMETRY]
    out, seen = [], set()
    for t in targets:
        for o in _resolve_targets(t):
            if o.name not in seen:
                seen.add(o.name)
                out.append(o)
    return out


def _directions26() -> np.ndarray:
    d = np.array([(x, y, z) for x in (-1, 0, 1) for y in (-1, 0, 1) for z in (-1, 0, 1)
                  if (x, y, z) != (0, 0, 0)], dtype=np.float64)
    return d / np.linalg.norm(d, axis=1, keepdims=True)


_DIRS26 = _directions26()


def _collect_points(objs, max_verts: int = 8192, depsgraph=None) -> np.ndarray:
    """Evaluated world-space vertices (stride-subsampled <= max_verts per object, keeping
    the 26-direction extreme vertices so subsampling never shrinks the silhouette), with an
    8-corner ``bound_box`` fallback for non-mesh / empty geometry."""
    dg = depsgraph or bpy.context.evaluated_depsgraph_get()
    chunks = []
    for obj in objs:
        if obj.type in _NON_GEOMETRY:
            continue
        ob = obj.evaluated_get(dg)
        mw = np.array(ob.matrix_world, dtype=np.float64)
        pts = None
        if ob.type in _MESHABLE:
            try:
                mesh = ob.to_mesh()
            except RuntimeError:
                mesh = None
            if mesh is not None:
                n = len(mesh.vertices)
                if n:
                    co = np.empty(n * 3, dtype=np.float64)
                    mesh.vertices.foreach_get("co", co)
                    pts = co.reshape(n, 3)
                ob.to_mesh_clear()
        if pts is None:
            if ob.type == "EMPTY":
                pts = np.zeros((1, 3))
            else:
                pts = np.array([tuple(c) for c in ob.bound_box], dtype=np.float64)
        world = pts @ mw[:3, :3].T + mw[:3, 3]
        if len(world) > max_verts:
            step = int(math.ceil(len(world) / float(max_verts - len(_DIRS26))))
            keep = set(range(0, len(world), step))
            keep.update(np.argmax(world @ _DIRS26.T, axis=0).tolist())
            world = world[sorted(keep)]
        chunks.append(world)
    if not chunks:
        raise ValueError("frame: no framable geometry in targets "
                         "(link your subject to the HERO collection or pass targets=[obj]).")
    return np.concatenate(chunks, axis=0)


def _basis(az_deg: float, el_deg: float, level: bool = False):
    """Camera basis ``(right, up, forward, v_to_cam)`` for an orbit at (azimuth, elevation).

    azimuth 0 = camera on -Y looking +Y; +az orbits counter-clockwise toward +X.
    ``level=True`` forces pitch 0 (architectural 2-point perspective).
    """
    az, el = math.radians(az_deg), math.radians(0.0 if level else el_deg)
    v = np.array([math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el)])
    f = -v / np.linalg.norm(v)
    ref = np.array([0.0, 0.0, 1.0])
    if abs(float(f @ ref)) > 0.9999:  # pole guard (straight up/down)
        ref = np.array([0.0, 1.0, 0.0])
    r = np.cross(f, ref)
    r /= np.linalg.norm(r)
    u = np.cross(r, f)
    u /= np.linalg.norm(u)
    return r, u, f, v


def _frustum(cam, scene):
    """Aspect-exact ``(tan_half_x, tan_half_y, horizontal_fit, aspect)`` from view_frame."""
    tr, br, bl, tl = cam.data.view_frame(scene=scene)
    r = scene.render
    aspect = (r.resolution_x * r.pixel_aspect_x) / float(r.resolution_y * r.pixel_aspect_y)
    fit = cam.data.sensor_fit
    hfit = fit == "HORIZONTAL" or (fit == "AUTO" and aspect >= 1.0)
    if cam.data.type == "ORTHO":
        return (tr.x - tl.x) / 2.0, (tr.y - br.y) / 2.0, hfit, aspect
    z = abs(tr.z)
    return (tr.x - tl.x) / (2.0 * z), (tr.y - br.y) / (2.0 * z), hfit, aspect


def _spans(d, x, y, z, tx, ty):
    depth = d + z
    u = x / (depth * tx)
    v = y / (depth * ty)
    umax, umin, vmax, vmin = u.max(), u.min(), v.max(), v.min()
    return (umax - umin) / 2.0, (vmax - vmin) / 2.0, (umax + umin) / 2.0, (vmax + vmin) / 2.0


def _solve_distance(x, y, z, tx, ty, fill, iterations: int = 32):
    """32-step monotonic bisection: smallest d with max(span_x, span_y) <= fill."""
    scale = max(1e-6, float(np.max(np.abs(np.concatenate([x, y, z])))))
    lo = float(-z.min()) + 1e-6 * scale
    lo = max(lo, 1e-6)
    hi = float(np.max(np.concatenate([np.abs(x) / (fill * tx) - z, np.abs(y) / (fill * ty) - z])))
    hi = max(hi, lo * 2.0 + 1e-6)
    for _ in range(64):  # closed form is an upper bound; guard anyway
        if max(_spans(hi, x, y, z, tx, ty)[:2]) <= fill:
            break
        hi *= 2.0
    for _ in range(int(iterations)):
        mid = 0.5 * (lo + hi)
        if max(_spans(mid, x, y, z, tx, ty)[:2]) > fill:
            lo = mid
        else:
            hi = mid
    return hi


def _safe_fstop(depth_extent, focus_distance, lens_mm, sensor_width):
    """Thin-lens minimum f-number keeping ``depth_extent`` sharp, clamped to f/5.6..f/16."""
    f = lens_mm / 1000.0
    c = (sensor_width / 1000.0) / 1200.0
    s = max(focus_distance, f * 1.01)
    need = depth_extent * f * f / (2.0 * c * s * s)
    n = next((st for st in _STD_STOPS if st >= need), _FSTOP_MAX)
    n = min(max(n, _FSTOP_MIN), _FSTOP_MAX)
    # Achieved sharp band at n (approximate, f << s << H).
    band = 2.0 * n * c * s * s / (f * f)
    return float(n), float(need), float(band)


def _set_matrix(cam, r, u, f, pos):
    cam.matrix_world = Matrix((
        (r[0], u[0], -f[0], pos[0]),
        (r[1], u[1], -f[1], pos[1]),
        (r[2], u[2], -f[2], pos[2]),
        (0.0, 0.0, 0.0, 1.0),
    ))


def _orbit_angles(cam, center) -> tuple[float, float, float]:
    """Return the camera's (azimuth_deg, elevation_deg, distance) around ``center``."""
    v = np.array(cam.matrix_world.translation) - np.asarray(center, dtype=np.float64)
    d = float(np.linalg.norm(v))
    if d < 1e-9:
        return 35.0, 20.0, 0.0
    az = math.degrees(math.atan2(v[0], -v[1]))
    el = math.degrees(math.asin(max(-1.0, min(1.0, v[2] / d))))
    return az, el, d


# ---------------------------------------------------------------------------
# 1. camera()
# ---------------------------------------------------------------------------

def camera(name: str = "HeroCamera", lens_mm: float = 85.0, fstop: float | None = None,
           sensor_width: float = 36.0, clip_start: float = 0.02, clip_end: float = 500.0,
           collection: str = "CAMERAS", architectural_shift: bool = False):
    """Create (or idempotently reconfigure) a full-frame camera and make it ``scene.camera``.

    36 mm sensor (``sensor_fit='AUTO'``, 3:2 height), 7 clean aperture blades, shift reset.
    ``fstop`` enables DOF at that aperture (``None`` = DOF off until ``frame(auto_dof=True)``).
    ``architectural_shift=True`` is remembered as the default for ``frame()``.
    Reruns reuse the same object/data (never ``.001``).
    """
    C.check_blender_version()
    scene = _scene()
    obj = bpy.data.objects.get(name)
    if obj is not None and obj.type != "CAMERA":
        C.remove_if_exists(name, "OBJECT")
        obj = None
    if obj is None:
        data = bpy.data.cameras.get(name)
        if data is None or data.users:  # never steal data another object uses
            data = bpy.data.cameras.new(name)
        obj = bpy.data.objects.new(name, data)
    cd = obj.data
    cd.type = "PERSP"
    cd.lens_unit = "MILLIMETERS"
    cd.lens = float(lens_mm)
    cd.sensor_fit = "AUTO"
    cd.sensor_width = float(sensor_width)
    cd.sensor_height = float(sensor_width) * (24.0 / 36.0)
    cd.clip_start = float(clip_start)
    cd.clip_end = float(clip_end)
    cd.shift_x = cd.shift_y = 0.0
    dof = cd.dof
    dof.focus_object = None
    dof.aperture_blades = 7
    dof.aperture_ratio = 1.0
    dof.aperture_rotation = 0.0
    if fstop is not None:
        dof.use_dof = True
        dof.aperture_fstop = float(fstop)
        obj["blenduh_fstop"] = float(fstop)
    else:
        dof.use_dof = False
        for k in ("blenduh_fstop", "blendy_fstop"):  # also clear the legacy pre-rename tag
            if k in obj:
                del obj[k]
    obj["blenduh_architectural"] = bool(architectural_shift)
    obj.rotation_mode = "XYZ"
    obj.scale = (1.0, 1.0, 1.0)
    C.link_to_collection(obj, collection)
    scene.camera = obj
    return obj


# ---------------------------------------------------------------------------
# 2. frame()
# ---------------------------------------------------------------------------

def _frame_points(cam, pts, azimuth_deg=35.0, elevation_deg=20.0, fill_ratio=0.72,
                  rule_of_thirds=(0.0, 0.0), keep_above_ground=True, auto_dof=True,
                  architectural_shift=False, ground_z=None, eye_height=None, scene=None,
                  center=None) -> dict:
    scene = scene or _scene()
    if cam is None or cam.type != "CAMERA":
        raise TypeError("frame: cam must be a CAMERA object (create one with B.camera()).")
    fill = float(fill_ratio)
    if not fill > 0.0:
        raise ValueError("frame: fill_ratio must be > 0")
    cd = cam.data
    tx, ty, hfit, aspect = _frustum(cam, scene)
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    ctr = (lo + hi) / 2.0 if center is None else np.asarray(center, dtype=np.float64)
    ground = float(lo[2]) if ground_z is None else float(ground_z)
    height = float(hi[2] - ground)
    radius = float(np.max(np.linalg.norm(pts - ctr, axis=1)))
    level = bool(architectural_shift)
    el = float(elevation_deg)

    for _ in range(12):  # keep-above-ground refinement (usually 1 pass)
        r, u, f, _v = _basis(azimuth_deg, el, level=level)
        anchor = ctr.copy()
        if level:
            eye = eye_height if eye_height is not None else ground + min(1.6, 0.35 * max(height, 1e-6))
            if keep_above_ground:
                eye = max(eye, ground + 0.02)
            anchor[2] = eye
        rel = pts - anchor
        x, y, z = rel @ r, rel @ u, rel @ f
        if cd.type == "ORTHO":
            ratio = ty / tx
            hx = max((x.max() - x.min()) / (2.0 * fill), (y.max() - y.min()) / (2.0 * fill * ratio))
            cd.ortho_scale = 2.0 * hx if hfit else 2.0 * hx * ratio
            tx, ty = hx, hx * ratio
            d = float(-z.min() + max(1.0, 2.0 * radius))
        else:
            d = _solve_distance(x, y, z, tx, ty, fill)
        pos = anchor - d * f
        if level or not keep_above_ground or pos[2] >= ground + 0.02 - 1e-9:
            break
        # Raise the elevation just enough to lift the camera above the ground plane.
        need = (ground + 0.02 + 1e-4 - anchor[2]) / max(d, 1e-9)
        el = max(el + 0.25, math.degrees(math.asin(max(-1.0, min(1.0, need)))))

    if cd.type == "ORTHO":
        u_, v_ = x / tx, y / ty
        span_x, span_y = (u_.max() - u_.min()) / 2, (v_.max() - v_.min()) / 2
        mid_u, mid_v = (u_.max() + u_.min()) / 2, (v_.max() + v_.min()) / 2
    else:
        span_x, span_y, mid_u, mid_v = _spans(d, x, y, z, tx, ty)

    # Rule-of-thirds offset with clip guard (4 % breathing room).
    ox, oy = float(rule_of_thirds[0]), float(rule_of_thirds[1])
    max_ox = max(0.0, 0.5 - _EDGE_MARGIN - span_x / 2.0)
    max_oy = max(0.0, 0.5 - _EDGE_MARGIN - span_y / 2.0)
    ox_c, oy_c = max(-max_ox, min(max_ox, ox)), max(-max_oy, min(max_oy, oy))
    dndc_x, dndc_y = ox_c - mid_u / 2.0, oy_c - mid_v / 2.0
    # shift is normalised to the fitted dimension: 1.0 shift = fitted width (tan units).
    fit_len = 2.0 * (tx if hfit else ty)
    shift_x = (-2.0 * dndc_x) * tx / fit_len
    shift_y = (-2.0 * dndc_y) * ty / fit_len
    cd.shift_x, cd.shift_y = float(shift_x), float(shift_y)
    _set_matrix(cam, r, u, f, pos)

    # Achieved projection (half-frustum units -> NDC [0, 1]) including the shift.
    ou, ov = shift_x * fit_len / tx, shift_y * fit_len / ty
    if cd.type == "ORTHO":
        uu, vv, depth = x / tx, y / ty, d + z
    else:
        depth = d + z
        uu, vv = x / (depth * tx), y / (depth * ty)
    ndc_x, ndc_y = 0.5 + (uu - ou) / 2.0, 0.5 + (vv - ov) / 2.0
    eps = 1e-6
    clipped = bool(ndc_x.min() < -eps or ndc_x.max() > 1 + eps or ndc_y.min() < -eps
                   or ndc_y.max() > 1 + eps or depth.min() <= 0.0)

    # Clip planes: never slice the front of the subject, keep the depth ratio sane.
    d_front = float(depth.min())
    cs = cd.clip_start
    if d_front > 0:
        cs = min(cs, max(0.0005, d_front * 0.25))
    ce = max(cd.clip_end, (d + radius) * 4.0)
    if ce / cs > 1e6:
        cs = min(max(cs, ce / 1e6), max(0.0005, d_front * 0.5))
    cd.clip_start, cd.clip_end = float(cs), float(ce)

    focus = float(d + float((ctr - anchor) @ f))
    fstop = cd.dof.aperture_fstop if cd.dof.use_dof else None
    dof_info = {}
    if auto_dof and cd.type != "ORTHO":
        cd.dof.focus_object = None  # focus_object would override the numeric distance
        cd.dof.use_dof = True
        cd.dof.focus_distance = focus
        n, need, band = _safe_fstop(float(z.max() - z.min()), focus, cd.lens, cd.sensor_width)
        cd.dof.aperture_fstop = n
        fstop = n
        dof_info = {"fstop_needed": _r(need, 2), "sharp_band_m": _r(band, 5),
                    "subject_depth_m": _r(float(z.max() - z.min()), 5)}
    elif cd.dof.use_dof and cd.dof.focus_object is None:
        cd.dof.focus_distance = focus

    cam["blenduh_center"] = [float(c) for c in ctr]
    cam["blenduh_fill"] = fill
    cam["blenduh_distance"] = float(d)

    return {
        "distance": float(d),
        "fill_x": float((ndc_x.max() - ndc_x.min())),
        "fill_y": float((ndc_y.max() - ndc_y.min())),
        "clipped_edge": clipped,
        "focus_distance": focus,
        "fstop": None if fstop is None else float(fstop),
        "shift": (float(shift_x), float(shift_y)),
        "ndc_center": (float((ndc_x.max() + ndc_x.min()) / 2), float((ndc_y.max() + ndc_y.min()) / 2)),
        "ndc_bounds": (float(ndc_x.min()), float(ndc_x.max()), float(ndc_y.min()), float(ndc_y.max())),
        "rule_of_thirds": (ox_c, oy_c),
        "rule_of_thirds_clamped": (abs(ox_c - ox) > 1e-9 or abs(oy_c - oy) > 1e-9),
        "location": tuple(float(c) for c in pos),
        "center": tuple(float(c) for c in ctr),
        "azimuth_deg": float(azimuth_deg),
        "elevation_deg": 0.0 if level else float(el),
        "camera_elevation_deg": float(el),
        "pitch_deg": float(math.degrees(math.asin(max(-1.0, min(1.0, f[2]))))),
        "architectural_shift": level,
        "shift_excessive": abs(shift_y) > 0.45 or abs(shift_x) > 0.45,
        "lens_mm": float(cd.lens),
        "aspect": float(aspect),
        "horizontal_fit": bool(hfit),
        "tan_half": (float(tx), float(ty)),
        "clip": (float(cd.clip_start), float(cd.clip_end)),
        "n_points": int(len(pts)),
        **dof_info,
    }


def frame(cam, targets=None, azimuth_deg: float = 35.0, elevation_deg: float = 20.0,
          fill_ratio: float = 0.72, rule_of_thirds=(0.0, 0.0), keep_above_ground: bool = True,
          auto_dof: bool = True, architectural_shift: bool | None = None, *, ground_z=None,
          eye_height=None, fill=None) -> dict:
    """Aspect-exact auto-framing of ``targets`` (default: HERO objects).

    Builds the orbit basis at (``azimuth_deg``, ``elevation_deg``) — or a level, pitch-0
    camera at ``eye_height`` when ``architectural_shift`` (2-point perspective) — reads the
    true FOV from ``view_frame(scene)``, bisects (32 steps) the distance where the projected
    evaluated-vertex extent fills ``fill_ratio`` of the frame, then recentres plus applies the
    ``rule_of_thirds`` NDC offset (e.g. ``(1/6, 0)`` = right third) via ``shift_x/shift_y``
    (fitted-dimension normalised, clamped so nothing crops). Guards clip planes, keeps the
    camera ``>= ground + 2 cm``, and (``auto_dof``) sets a thin-lens-safe f/5.6..f/16 focused
    on the subject centre. Frame AFTER setting the render resolution / aspect. ``fill=`` is a
    short alias of ``fill_ratio`` (``B.frame(cam, B.hero(), fill=0.68)``).

    Returns ``{distance, fill_x, fill_y, clipped_edge, focus_distance, fstop, shift, ...}``.
    """
    if architectural_shift is None:
        architectural_shift = bool(C.get_tag(cam, "architectural", False)) if cam is not None else False
    if fill is not None:
        fill_ratio = fill
    objs = _resolve_targets(targets)
    pts = _collect_points(objs)
    return _frame_points(cam, pts, azimuth_deg, elevation_deg, fill_ratio, rule_of_thirds,
                         keep_above_ground, auto_dof, architectural_shift, ground_z, eye_height)


# ---------------------------------------------------------------------------
# 3. animate_camera()
# ---------------------------------------------------------------------------

_EASINGS = ("LINEAR", "EASE_IN", "EASE_OUT", "EASE_IN_OUT")


def _hermite_sample(frames_k, vals_k, frames_out, easing):
    """Piecewise cubic Hermite (Catmull-Rom tangents) through keys; eased ends get zero
    tangents (``EASE_IN_OUT`` on two keys == smoothstep). LINEAR = piecewise linear."""
    fk = np.asarray(frames_k, dtype=np.float64)
    vk = np.asarray(vals_k, dtype=np.float64)
    n = len(fk)
    if n == 1:
        return np.repeat(vk[:1], len(frames_out), axis=0)
    m = np.zeros_like(vk)
    for i in range(n):
        if easing == "LINEAR":
            continue
        if i == 0:
            m[i] = 0.0 if easing in ("EASE_IN", "EASE_IN_OUT") else (vk[1] - vk[0]) / (fk[1] - fk[0])
        elif i == n - 1:
            m[i] = 0.0 if easing in ("EASE_OUT", "EASE_IN_OUT") else (vk[-1] - vk[-2]) / (fk[-1] - fk[-2])
        else:
            m[i] = (vk[i + 1] - vk[i - 1]) / (fk[i + 1] - fk[i - 1])
    out = []
    for fr in frames_out:
        i = int(np.clip(np.searchsorted(fk, fr, side="right") - 1, 0, n - 2))
        h = fk[i + 1] - fk[i]
        t = float(np.clip((fr - fk[i]) / h, 0.0, 1.0))
        if easing == "LINEAR":
            out.append(vk[i] + (vk[i + 1] - vk[i]) * t)
            continue
        t2, t3 = t * t, t * t * t
        out.append((2 * t3 - 3 * t2 + 1) * vk[i] + (t3 - 2 * t2 + t) * h * m[i]
                   + (-2 * t3 + 3 * t2) * vk[i + 1] + (t3 - t2) * h * m[i + 1])
    return np.array(out)


def _write_fcurve(fcurves, data_path, index, frames, values):
    old = fcurves.find(data_path, index=index)
    if old is not None:
        fcurves.remove(old)
    fc = fcurves.new(data_path, index=index)
    kps = fc.keyframe_points
    kps.add(len(frames))  # batch all keys BEFORE touching handles/interpolation
    co = np.empty(len(frames) * 2, dtype=np.float32)
    co[0::2] = frames
    co[1::2] = values
    kps.foreach_set("co", co)
    for kp in kps:
        kp.interpolation = "BEZIER"
        kp.handle_left_type = "AUTO_CLAMPED"
        kp.handle_right_type = "AUTO_CLAMPED"
    fc.update()
    return fc


def animate_camera(cam, target=None, keys=None, orbit_sweep_deg: float | None = 45.0,
                   elevation_deg: float = 20.0, frame_start: int = 1, frame_end: int = 120,
                   easing: str = "EASE_IN_OUT", handheld: float = 0.0, *,
                   fill_ratio: float | None = None) -> dict:
    """Spherical camera moves baked into Blender 5.x slotted-action F-curves.

    * ``keys=[{"frame": 1, "azimuth": 25, "elevation": 18, "distance": 0.6, "lens": 85}, ...]``
      — explicit spherical keys (missing fields inherit the previous key / current camera),
      interpolated by Catmull-Rom Hermite in (azimuth, elevation, distance, lens).
    * otherwise an eased arc orbit of ``orbit_sweep_deg`` (default 45°, not a cliché 360°)
      centred on the camera's current azimuth around ``target`` (default HERO), at a radius
      that keeps the subject unclipped at every sampled azimuth.

    Waypoints are sampled (<= 3° / 6 frames apart, so the path stays a true arc) into
    ``location`` / ``rotation_euler`` on the ``OBJECT`` slot and ``lens`` /
    ``dof.focus_distance`` on the ``CAMERA`` slot of ONE action, AUTO_CLAMPED Bezier.
    ``handheld`` (0..1+, 1 = 0.35° / 8 mm breathing) adds ``FModifierNoise`` with
    ``blend_type='ADD'`` so the move survives.
    """
    scene = _scene()
    if cam is None or cam.type != "CAMERA":
        raise TypeError("animate_camera: cam must be a CAMERA object.")
    easing = (easing or "EASE_IN_OUT").upper()
    if easing not in _EASINGS:
        raise ValueError(f"easing must be one of {_EASINGS}; got {easing!r}")
    fs, fe = int(frame_start), int(frame_end)
    if fe < fs:
        raise ValueError("animate_camera: frame_end must be >= frame_start")

    pts = _collect_points(_resolve_targets(target))
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    ctr = (lo + hi) / 2.0
    cur_az, cur_el, cur_d = _orbit_angles(cam, ctr)
    if cur_d < 1e-6:
        cur_az, cur_el = 35.0, float(elevation_deg)
    cd = cam.data
    tx, ty, _hfit, _aspect = _frustum(cam, scene)
    fill = float(fill_ratio if fill_ratio is not None else C.get_tag(cam, "fill", 0.72))

    def required_distance(az, el):
        r, u, f, _v = _basis(az, el)
        rel = pts - ctr
        return _solve_distance(rel @ r, rel @ u, rel @ f, tx, ty, fill)

    if keys:
        ks = sorted((dict(k) for k in keys), key=lambda k: float(k["frame"]))
        rows, frames_k = [], []
        prev = {"azimuth": cur_az, "elevation": float(elevation_deg), "distance": None,
                "lens": float(cd.lens)}
        for k in ks:
            row = {key: float(k.get(key, prev[key])) if (k.get(key, prev[key]) is not None) else None
                   for key in ("azimuth", "elevation", "distance", "lens")}
            if row["distance"] is None:
                row["distance"] = max(cur_d, required_distance(row["azimuth"], row["elevation"])) \
                    if cur_d > 1e-6 else required_distance(row["azimuth"], row["elevation"])
            prev = row
            rows.append([row["azimuth"], row["elevation"], row["distance"], row["lens"]])
            frames_k.append(float(k["frame"]))
        mode = "keys"
    else:
        sweep = 45.0 if orbit_sweep_deg is None else float(orbit_sweep_deg)
        el = float(elevation_deg)
        a0, a1 = cur_az - sweep / 2.0, cur_az + sweep / 2.0
        samples = np.linspace(a0, a1, 9)
        dist = max(required_distance(a, el) for a in samples)
        rows = [[a0, el, dist, float(cd.lens)], [a1, el, dist, float(cd.lens)]]
        frames_k = [float(fs), float(fe)]
        mode = "orbit"

    rows = np.array(rows, dtype=np.float64)
    span_deg = float(np.sum(np.abs(np.diff(rows[:, 0]))) + np.sum(np.abs(np.diff(rows[:, 1]))))
    k0, k1 = int(round(frames_k[0])), int(round(frames_k[-1]))
    n_seg = max(1, int(math.ceil(span_deg / 3.0)))
    step = int(max(1, min(6, math.floor((k1 - k0) / n_seg) if k1 > k0 else 1)))
    frames = sorted(set(range(k0, k1 + 1, step)) | {int(round(f)) for f in frames_k} | {k1})
    frames = np.array(frames, dtype=np.float64)
    vals = _hermite_sample(frames_k, rows, frames, easing)

    locs, rots, lens, focus = [], [], [], []
    prev_eul = None
    for az, el, dist, ln in vals:
        r, u, f, v = _basis(az, el)
        pos = ctr + dist * v
        m3 = Matrix(((r[0], u[0], -f[0]), (r[1], u[1], -f[1]), (r[2], u[2], -f[2])))
        eul = m3.to_euler("XYZ", prev_eul) if prev_eul is not None else m3.to_euler("XYZ")
        prev_eul = eul
        locs.append(pos)
        rots.append(tuple(eul))
        lens.append(ln)
        focus.append(dist)
    locs, rots = np.array(locs), np.array(rots)

    cam.rotation_mode = "XYZ"
    action_name = f"{cam.name}Action"
    cb_obj = C.get_or_create_channelbag(cam, action_name=action_name)
    cb_cam = C.get_or_create_channelbag(cd, action_name=action_name)
    obj_curves = []
    for i in range(3):
        obj_curves.append(_write_fcurve(cb_obj.fcurves, "location", i, frames, locs[:, i]))
    for i in range(3):
        obj_curves.append(_write_fcurve(cb_obj.fcurves, "rotation_euler", i, frames, rots[:, i]))
    cam_curves = [_write_fcurve(cb_cam.fcurves, "lens", 0, frames, np.array(lens))]
    if cd.dof.use_dof:
        cd.dof.focus_object = None  # numeric rack focus requires no focus_object
        cam_curves.append(_write_fcurve(cb_cam.fcurves, "dof.focus_distance", 0, frames, np.array(focus)))
    else:
        old = cb_cam.fcurves.find("dof.focus_distance", index=0)
        if old is not None:
            cb_cam.fcurves.remove(old)

    noise = []
    if handheld and handheld > 0.0:
        h = float(handheld)
        mean_d = float(np.mean(vals[:, 2]))
        rot = math.radians(0.35) * h
        loc = 0.008 * h * min(1.0, mean_d / 2.0)
        spec = [("rotation_euler", 0, rot, 28.0, 1.7), ("rotation_euler", 1, rot * 0.45, 36.4, 13.3),
                ("rotation_euler", 2, rot * 0.85, 30.8, 29.1), ("location", 0, loc, 39.2, 41.9),
                ("location", 1, loc * 0.5, 44.8, 53.7), ("location", 2, loc * 0.8, 33.6, 71.3)]
        for path, idx, strength, scale, phase in spec:
            fc = cb_obj.fcurves.find(path, index=idx)
            for mod in [m for m in fc.modifiers if m.type == "NOISE"]:
                fc.modifiers.remove(mod)
            mod = fc.modifiers.new(type="NOISE")
            mod.blend_type = "ADD"  # default REPLACE would wipe the whole move
            mod.scale = scale
            mod.strength = strength
            mod.phase = phase
            mod.depth = 2
            C._try_set(mod, "roughness", 0.35)
            noise.append(f"{path}[{idx}]")

    scene.frame_set(scene.frame_current)
    ad_o, ad_c = cam.animation_data, cd.animation_data
    return {
        "mode": mode,
        "action": ad_o.action.name,
        "object_slot": ad_o.action_slot.identifier,
        "camera_slot": ad_c.action_slot.identifier,
        "shared_action": ad_o.action == ad_c.action,
        "frames": (int(frames[0]), int(frames[-1])),
        "n_samples": int(len(frames)),
        "step": step,
        "easing": easing,
        "center": tuple(float(c) for c in ctr),
        "azimuth_deg": (float(vals[0, 0]), float(vals[-1, 0])),
        "elevation_deg": (float(vals[0, 1]), float(vals[-1, 1])),
        "distance": (float(vals[:, 2].min()), float(vals[:, 2].max())),
        "lens_mm": (float(vals[:, 3].min()), float(vals[:, 3].max())),
        "object_fcurves": [f"{fc.data_path}[{fc.array_index}]" for fc in obj_curves],
        "camera_fcurves": [f"{fc.data_path}[{fc.array_index}]" for fc in cam_curves],
        "handheld": float(handheld or 0.0),
        "noise_modifiers": noise,
    }


# ---------------------------------------------------------------------------
# 4. render_hero_mask()
# ---------------------------------------------------------------------------

def _active_material_output(tree):
    outs = [n for n in tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial"]
    return next((n for n in outs if n.is_active_output), outs[0] if outs else None)


def _volume_only_material(mat) -> bool:
    """True when ``mat``'s active Material Output has a linked Volume and no linked Surface."""
    tree = getattr(mat, "node_tree", None)
    if tree is None:
        return False
    out = _active_material_output(tree)
    if out is None:
        return False
    vol, surf = out.inputs.get("Volume"), out.inputs.get("Surface")
    return bool(vol is not None and vol.is_linked and not (surf is not None and surf.is_linked))


def _is_volume_only(obj) -> bool:
    """Mist / smoke / fog containers: a ``VOLUME`` object, an object tagged
    ``obj["blenduh_volume"] = True``, or a mesh whose every assigned material is volume-only.

    A clay ``material_override`` or the hero mask's white emission would turn these into opaque
    blocks, so they are hidden from both renders."""
    if obj.type == "VOLUME":
        return True
    if bool(C.get_tag(obj, "volume", False)):
        return True
    if obj.type not in _MESHABLE:
        return False
    mats = [s.material for s in obj.material_slots if s.material is not None]
    return bool(mats) and all(_volume_only_material(m) for m in mats)


def _hide_volume_only(saved, scene) -> list:
    """``hide_render = True`` (recorded in ``saved`` for restore) on every volume-only object."""
    hidden = []
    for o in scene.objects:
        if o.type in _RENDERABLE and not o.hide_render and _is_volume_only(o):
            if saved.set(o, "hide_render", True):
                hidden.append(o.name)
    return hidden


_UV_TEX_NODES = ("ShaderNodeTexImage", "ShaderNodeTexEnvironment")


def _tree_samples_uv(tree, seen=None) -> bool:
    seen = set() if seen is None else seen
    if tree is None or tree.name in seen:
        return False
    seen.add(tree.name)
    for n in tree.nodes:
        idn = n.bl_idname
        if idn == "ShaderNodeTexCoord" and n.outputs["UV"].is_linked:
            return True
        if idn == "ShaderNodeUVMap" and any(o.is_linked for o in n.outputs):
            return True
        if idn == "ShaderNodeTexImage" and not n.inputs["Vector"].is_linked:
            return True  # an unlinked image Vector defaults to the active UV map
        if idn == "ShaderNodeNormalMap" and n.space == "TANGENT" and n.outputs["Normal"].is_linked:
            return True  # tangent-space normal maps need UV tangents
        if idn == "ShaderNodeTangent" and n.direction_type == "UV_MAP" and n.outputs["Tangent"].is_linked:
            return True
        if idn == "ShaderNodeGroup" and _tree_samples_uv(getattr(n, "node_tree", None), seen):
            return True
    return False


def samples_uv(obj) -> bool:
    """True when ``obj`` actually needs its UVs: tagged ``obj["blenduh_require_uv"]``, or one of
    its materials reads a UV coordinate (linked Texture Coordinate ``UV`` / UV Map output, an
    Image Texture with an unlinked Vector, tangent-space normal map or UV tangent).
    Object-space procedural materials (every ``B.material`` preset by default) do not."""
    if bool(C.get_tag(obj, "require_uv", False)):
        return True
    return any(_tree_samples_uv(getattr(s.material, "node_tree", None))
               for s in obj.material_slots if s.material is not None)


def _emission_material(name, rgba, strength=1.0):
    C.remove_if_exists(name, "MATERIAL")
    mat = bpy.data.materials.new(name)
    tree = C.ensure_material_nodes(mat)
    for n in list(tree.nodes):
        if n.bl_idname != "ShaderNodeOutputMaterial":
            tree.nodes.remove(n)
    out = next((n for n in tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial"), None)
    if out is None:
        out = tree.nodes.new("ShaderNodeOutputMaterial")
    em = tree.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = rgba
    em.inputs["Strength"].default_value = float(strength)
    tree.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def _mask_resolution(scene, width=320):
    r = scene.render
    aspect = (r.resolution_x * r.pixel_aspect_x) / float(r.resolution_y * r.pixel_aspect_y)
    w = int(width)
    return (w, max(2, int(round(w / aspect))))


def render_hero_mask(output_path, targets=None, camera=None, resolution=(320, 180)) -> np.ndarray:
    """Fast white-on-black HERO coverage mask, returned as float32 ``(H, W)`` in [0, 1].

    Temporarily: white emission ``material_override`` on everything, every non-HERO
    renderable object set to ``is_holdout`` (renders black and still occludes the hero),
    volume-only objects (mist / smoke cubes, see ``_is_volume_only``) hidden, black world,
    ``Standard`` view, no compositor / DOF / motion blur, 1-sample Cycles with transparent
    film. The coverage is read from alpha and saved as a white-on-black PNG. EVERYTHING
    (engine, sampling, resolution, colour management, world, override, camera, holdouts,
    hide_render, output settings) is restored in ``finally:``.
    """
    scene = _scene()
    vl = bpy.context.view_layer
    hero = set(o.name for o in _resolve_targets(targets) if not _is_volume_only(o))
    cam = camera or scene.camera
    if cam is None:
        raise RuntimeError("render_hero_mask: no camera (create one with B.camera() + B.frame()).")
    output_path = os.path.abspath(os.fspath(output_path))
    if not output_path.lower().endswith(".png"):
        output_path += ".png"
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    saved = _Saved()
    white = black_world = None
    try:
        r = scene.render
        saved.set(scene, "camera", cam)
        saved.set(r, "engine", "CYCLES")
        cy = scene.cycles
        saved.set(cy, "samples", 1)
        saved.set(cy, "use_adaptive_sampling", False)
        saved.set(cy, "use_denoising", False)
        saved.set(cy, "max_bounces", 0)
        saved.set(r, "resolution_x", int(resolution[0]))
        saved.set(r, "resolution_y", int(resolution[1]))
        saved.set(r, "resolution_percentage", 100)
        saved.set(r, "film_transparent", True)
        saved.set(r, "use_compositing", False)
        saved.set(r, "use_motion_blur", False)
        saved.set(r, "use_border", False)
        saved.set(r, "filepath", output_path)
        saved.set(r, "use_file_extension", True)
        img = r.image_settings
        if hasattr(img, "media_type"):
            saved.set(img, "media_type", "IMAGE")
        saved.set(img, "file_format", "PNG")
        saved.set(img, "color_mode", "RGBA")
        saved.set(img, "color_depth", "8")
        vs = scene.view_settings
        saved.set(vs, "view_transform", "Standard")
        saved.set(vs, "look", "None")
        saved.set(vs, "exposure", 0.0)
        saved.set(vs, "gamma", 1.0)
        saved.set(cam.data.dof, "use_dof", False)

        black_world = bpy.data.worlds.new("_BlenduhMaskWorld")
        bg = next((n for n in C.ensure_world_nodes(black_world).nodes
                   if n.bl_idname == "ShaderNodeBackground"), None)
        if bg is not None:
            bg.inputs["Color"].default_value = (0.0, 0.0, 0.0, 1.0)
            bg.inputs["Strength"].default_value = 0.0
        saved.set(scene, "world", black_world)
        white = _emission_material("_BlenduhMaskWhite", (1.0, 1.0, 1.0, 1.0), 1.0)
        saved.set(vl, "material_override", white)
        _hide_volume_only(saved, scene)
        for o in scene.objects:
            if o.type in _RENDERABLE:
                saved.set(o, "is_holdout", o.name not in hero)

        bpy.ops.render.render(write_still=True)
        arr = C.load_image_rgba_u8(output_path)
    finally:
        saved.restore()
        if white is not None:
            bpy.data.materials.remove(white)
        if black_world is not None:
            bpy.data.worlds.remove(black_world)

    lum = arr[..., :3].astype(np.float32).max(axis=2) / 255.0
    mask = np.clip(arr[..., 3].astype(np.float32) / 255.0, 0.0, 1.0) * (lum > 0.5)
    out = np.zeros(arr.shape[:2] + (4,), dtype=np.uint8)
    out[..., :3] = np.rint(mask * 255.0).astype(np.uint8)[..., None]
    out[..., 3] = 255
    C.save_rgba_u8_png(out, output_path)
    return mask.astype(np.float32)


# ---------------------------------------------------------------------------
# 5. analyze_render_image()
# ---------------------------------------------------------------------------

def _load_mask(hero_mask):
    if hero_mask is None:
        return None
    if isinstance(hero_mask, (str, os.PathLike)):
        a = C.load_image_rgba_u8(hero_mask)
        return a[..., :3].astype(np.float32).max(axis=2) / 255.0
    m = np.asarray(hero_mask)
    if m.ndim == 3:
        m = m[..., :3].max(axis=2) if m.shape[2] >= 3 else m[..., 0]
    m = m.astype(np.float32)
    if m.size and m.max() > 1.0:
        m = m / 255.0
    return m


def _pct(a, qs):
    """Linear-interpolated percentiles via one sort (== np.percentile 'linear').

    np.percentile lazily imports numpy.ma through np.unique, whose import emits
    "smallest subnormal ... is zero" UserWarnings under Blender's flush-to-zero FPU mode.
    """
    v = np.sort(np.asarray(a, dtype=np.float64).ravel())
    if v.size == 0:
        return [0.0 for _ in qs]
    out = []
    for q in qs:
        pos = (float(q) / 100.0) * (v.size - 1)
        i = int(math.floor(pos))
        j = min(i + 1, v.size - 1)
        out.append(float(v[i] + (v[j] - v[i]) * (pos - i)))
    return out


def _srgb_to_lin(a):
    return np.where(a <= 0.04045, a / 12.92, np.power((a + 0.055) / 1.055, 2.4))


def _stops(actual, target):
    a, t = C.srgb_to_linear(max(actual, 1e-4)), C.srgb_to_linear(target)
    return math.log2(t / a)


_HERO_SMALL_MAX_DIM = 3.0   # m: larger heroes are architecture / environments (exempt)
_HERO_SMALL_FAIL = (0.30, 0.045)
_HERO_SMALL_WARN = (0.36, 0.06)


def _hero_small_issue(any_hero, border, frac, h_frac, w_frac, hero_max_dim):
    """``("FAIL"|"WARN", issue)`` when a studio-scale hero is too small in frame, else None."""
    if not any_hero or border:
        return None
    if hero_max_dim is not None and float(hero_max_dim) >= _HERO_SMALL_MAX_DIM:
        return None
    span = max(h_frac, w_frac)
    if span < _HERO_SMALL_FAIL[0] and frac < _HERO_SMALL_FAIL[1]:
        level, lim = "FAIL", _HERO_SMALL_FAIL
    elif span < _HERO_SMALL_WARN[0] and frac < _HERO_SMALL_WARN[1]:
        level, lim = "WARN", _HERO_SMALL_WARN
    else:
        return None
    return level, {
        "code": "IMG_HERO_SMALL", "value": _r(span, 3),
        "limit": f"max(h, w) >= {lim[0]:.2f} or area >= {lim[1]:.1%}",
        "message": f"hero is small in frame: {h_frac:.0%} height x {w_frac:.0%} width, {frac:.1%} of pixels",
        "fix": (f"hero fills only {h_frac:.0%}h/{w_frac:.0%}w -> tighten B.frame(cam, B.hero(), fill=0.68) "
                f"or increase lens_mm"),
    }


# A hero whose p50 is below min_p50_lum but whose p95 (highlights / rim / glow) reaches this
# is a legitimate low-key subject: WARN IMG_LOW_KEY instead of FAIL IMG_SUBJECT_DARK.
LOW_KEY_MIN_P95 = 0.24


def analyze_render_image(image_path, hero_mask=None, min_p50_lum: float = 0.14,
                         max_p50_lum: float = 0.72, max_clipped_pct: float = 3.5,
                         max_crushed_pct: float = 15.0, allow_edge_touch: bool = False, *,
                         hero_mask_path=None, hero_max_dim=None) -> dict:
    """Pixel-level QA of a rendered (display-referred sRGB) image -> shared verdict.

    Stats: display + linear luminance p05/p50/p95, clipped-white % (all channels >= 252),
    crushed-black % (max channel <= 4), saturation (mean, p95, top-1 % brightest-by-value vs
    midtones — blown emissives), dynamic range (p95 - p05). With ``hero_mask`` (array
    ``(h, w)`` or a mask PNG path; resized to the image): ``hero_fill_pct``, bbox fill,
    ``hero_touches_border``, ``hero_p50_lum``, ``bg_p50_lum``, ``hero_bg_separation``.

    Also ``hero_frac`` (mask area fraction) and ``hero_height_frac`` / ``hero_width_frac``
    (mask bbox spans). ``IMG_HERO_SMALL`` flags a product / studio hero that does not
    command the frame — not edge-touching and (when known) ``hero_max_dim`` < 3 m, so wide
    architecture / environments are exempt: FAIL when max(h, w) span < 0.30 and area < 4.5 %,
    WARN when < 0.36 and < 6 %. It replaces the softer ``IMG_HERO_TOO_SMALL`` band it covers.

    ``IMG_SUBJECT_DARK`` FAILs only a genuinely unlit subject: p50 < 0.025, or p50 <
    ``min_p50_lum`` with p95 < 0.24. A dark hero whose highlights / rim / glow read
    (p95 >= 0.24) is a legitimate low-key subject -> non-blocking WARN ``IMG_LOW_KEY``.

    Codes: IMG_SUBJECT_DARK, IMG_LOW_KEY, IMG_SUBJECT_BRIGHT, IMG_HIGHLIGHTS_CLIPPED,
    IMG_HERO_CROPPED, IMG_HERO_SMALL, IMG_HERO_TOO_SMALL, IMG_LOW_CONTRAST, IMG_FLAT_SILHOUETTE
    (+ IMG_BLANK, IMG_SHADOWS_CRUSHED, IMG_SATURATED_HIGHLIGHTS).
    """
    if hero_mask is None and hero_mask_path is not None:
        hero_mask = hero_mask_path
    arr = C.load_image_rgba_u8(image_path)
    H, W = arr.shape[:2]
    # float64 + _pct on purpose: numpy's float32 finfo / numpy.ma import warn under
    # Blender's flush-to-zero FPU mode ("smallest subnormal ... is zero").
    rgb = arr[..., :3].astype(np.float64) / 255.0
    w709 = np.array([0.2126, 0.7152, 0.0722], dtype=np.float64)
    lum = rgb @ w709
    lin = _srgb_to_lin(rgb) @ w709
    mx, mn = rgb.max(axis=2), rgb.min(axis=2)
    sat = np.where(mx > 1e-4, (mx - mn) / np.maximum(mx, 1e-4), 0.0)
    u8 = arr[..., :3]
    clipped_pct = 100.0 * float(np.mean(u8.min(axis=2) >= 252))
    channel_clipped_pct = 100.0 * float(np.mean(u8.max(axis=2) >= 252))
    crushed_pct = 100.0 * float(np.mean(u8.max(axis=2) <= 4))
    p05, p50, p95, p99 = (float(v) for v in _pct(lum, [5, 50, 95, 99]))
    lp05, lp50, lp95 = (float(v) for v in _pct(lin, [5, 50, 95]))
    p40, p60 = _pct(lum, [40, 60])
    v99 = _pct(mx, [99])[0]  # HSV value: a blown red emissive has low luma but V=1
    bright = mx >= v99
    mid = (lum >= p40) & (lum <= p60)
    bright_sat = float(sat[bright].mean()) if bright.any() else 0.0
    mid_sat = float(sat[mid].mean()) if mid.any() else 0.0
    stats = {
        "path": os.path.abspath(os.fspath(image_path)), "size": (W, H),
        "lum_p05": _r(p05), "lum_p50": _r(p50), "lum_p95": _r(p95), "lum_p99": _r(p99),
        "lum_std": _r(float(lum.std())),
        "linear_p05": _r(lp05), "linear_p50": _r(lp50), "linear_p95": _r(lp95),
        "dynamic_range": _r(p95 - p05),
        "clipped_pct": _r(clipped_pct, 3), "channel_clipped_pct": _r(channel_clipped_pct, 3),
        "crushed_pct": _r(crushed_pct, 3),
        "sat_mean": _r(float(sat.mean())), "sat_p95": _r(_pct(sat, [95])[0]),
        "sat_top1pct_bright": _r(bright_sat), "sat_midtones": _r(mid_sat), "value_p99": _r(v99),
    }
    fails, warns = [], []

    mask = _load_mask(hero_mask)
    subject_p50, subject_p95, subject_name = p50, p95, "frame"
    if mask is not None:
        mh, mw = mask.shape[:2]
        m_bin = mask > 0.5
        any_hero = bool(m_bin.any())
        border = bool(m_bin[0, :].any() or m_bin[-1, :].any() or m_bin[:, 0].any() or m_bin[:, -1].any())
        if (mh, mw) != (H, W):
            m8 = np.clip(np.rint(mask * 255.0), 0, 255).astype(np.uint8)
            big = C.resize_rgba_u8(np.repeat(m8[..., None], 3, axis=2), W, H)
            m_img = big[..., 0] > 127
        else:
            m_img = m_bin
        fill_pct = 100.0 * float(m_bin.mean())
        if any_hero:
            rows, cols = np.where(m_bin.any(axis=1))[0], np.where(m_bin.any(axis=0))[0]
            bbox_w = (cols[-1] - cols[0] + 1) / float(mw)
            bbox_h = (rows[-1] - rows[0] + 1) / float(mh)
        else:
            bbox_w = bbox_h = 0.0
        bbox_fill = max(bbox_w, bbox_h)
        hero_lum = lum[m_img] if m_img.any() else np.array([0.0])
        bg_lum = lum[~m_img] if (~m_img).any() else np.array([0.0])
        hp05, hp50, hp95 = (float(v) for v in _pct(hero_lum, [5, 50, 95]))
        bp50 = _pct(bg_lum, [50])[0]
        sep = hp50 - bp50
        stats.update({
            "hero_fill_pct": _r(fill_pct, 3), "hero_bbox_fill": _r(bbox_fill),
            "hero_bbox_wh": (_r(bbox_w), _r(bbox_h)), "hero_touches_border": border,
            "hero_p05_lum": _r(hp05), "hero_p50_lum": _r(hp50), "hero_p95_lum": _r(hp95),
            "bg_p50_lum": _r(bp50), "hero_bg_separation": _r(sep),
            "hero_bg_separation_abs": _r(abs(sep)), "mask_size": (mw, mh),
            "hero_frac": _r(fill_pct / 100.0, 5), "hero_height_frac": _r(bbox_h),
            "hero_width_frac": _r(bbox_w),
            "hero_max_dim_m": None if hero_max_dim is None else _r(hero_max_dim),
        })
        small = _hero_small_issue(any_hero, border, fill_pct / 100.0, bbox_h, bbox_w, hero_max_dim)
        if small is not None:
            (fails if small[0] == "FAIL" else warns).append(small[1])
        if not any_hero or fill_pct < 0.5 or (bbox_fill < 0.20 and small is None):
            fails.append({"code": "IMG_HERO_TOO_SMALL", "value": _r(bbox_fill, 3), "limit": ">= 0.20",
                          "message": f"hero spans {bbox_fill:.2f} of frame ({fill_pct:.1f}% px)",
                          "fix": "B.frame(cam, fill_ratio=0.72) or move the camera closer"})
        elif bbox_fill < 0.40 and small is None:
            warns.append({"code": "IMG_HERO_TOO_SMALL", "value": _r(bbox_fill, 3), "limit": ">= 0.40",
                          "message": f"hero spans only {bbox_fill:.2f} of frame",
                          "fix": "B.frame(cam, fill_ratio=0.72)"})
        if border and not allow_edge_touch:
            fails.append({"code": "IMG_HERO_CROPPED", "value": True, "limit": "inside frame",
                          "message": "hero touches the frame border",
                          "fix": "B.frame(cam, fill_ratio<=0.8) or allow_edge_touch=True if intended"})
        if any_hero:
            subject_p50, subject_p95, subject_name = hp50, hp95, "HERO"
            if abs(sep) < 0.06:
                warns.append({"code": "IMG_FLAT_SILHOUETTE", "value": _r(sep, 3), "limit": "|sep| >= 0.06",
                              "message": f"hero p50 {hp50:.2f} vs bg {bp50:.2f}: subject merges with background",
                              "fix": "darken/lighten backdrop, add rim light, or B.light_rig('dramatic_rim')"})

    if float(lum.std()) < 0.004 and (mask is None or not mask.any()):
        fails.append({"code": "IMG_BLANK", "value": _r(float(lum.std()), 5), "limit": "> 0.004",
                      "message": "image is a flat single value", "fix": "check camera, lights and hide_render"})
    stats["subject_p95_lum"] = _r(subject_p95)
    if subject_p50 < 0.025 or (subject_p50 < min_p50_lum and subject_p95 < LOW_KEY_MIN_P95):
        # Genuinely unlit: neither midtones nor highlights / rim / emissive edges read.
        st = _stops(subject_p50, 0.40)
        fails.append({"code": "IMG_SUBJECT_DARK", "value": _r(subject_p50, 3),
                      "limit": f"{min_p50_lum}..{max_p50_lum} (or p95 >= {LOW_KEY_MIN_P95})",
                      "message": f"{subject_name} p50 lum {subject_p50:.2f}, p95 {subject_p95:.2f} "
                                 f"(want {min_p50_lum:.2f}..{max_p50_lum:.2f})",
                      "fix": f"increase key light +{st:.1f} stops (or view exposure +{st:.1f})"})
    elif subject_p50 < min_p50_lum:
        # Legitimate low-key hero (black glass, dark jade, espresso): highlights read.
        warns.append({"code": "IMG_LOW_KEY", "value": _r(subject_p50, 3),
                      "limit": f"p50 >= {min_p50_lum} or p95 >= {LOW_KEY_MIN_P95}",
                      "message": f"{subject_name} low-key (p50 {subject_p50:.2f}, p95 {subject_p95:.2f})",
                      "fix": "OK if intentionally dark/moody; otherwise lift key light slightly"})
    elif subject_p50 > max_p50_lum:
        st = _stops(subject_p50, 0.45)
        fails.append({"code": "IMG_SUBJECT_BRIGHT", "value": _r(subject_p50, 3),
                      "limit": f"{min_p50_lum}..{max_p50_lum}",
                      "message": f"{subject_name} p50 lum {subject_p50:.2f} (want {min_p50_lum:.2f}..{max_p50_lum:.2f})",
                      "fix": f"reduce key light {st:.1f} stops (or view exposure {st:.1f})"})
    if clipped_pct > max_clipped_pct:
        fails.append({"code": "IMG_HIGHLIGHTS_CLIPPED", "value": _r(clipped_pct, 2),
                      "limit": f"<= {max_clipped_pct}%",
                      "message": f"{clipped_pct:.1f}% pixels clipped white",
                      "fix": "lower key/emission strength or view exposure; keep AgX"})
    elif clipped_pct > max_clipped_pct / 2.0:
        warns.append({"code": "IMG_HIGHLIGHTS_CLIPPED", "value": _r(clipped_pct, 2),
                      "limit": f"<= {max_clipped_pct / 2.0}%",
                      "message": f"{clipped_pct:.1f}% pixels clipped white",
                      "fix": "lower emission / key strength slightly"})
    if crushed_pct > max_crushed_pct:
        warns.append({"code": "IMG_SHADOWS_CRUSHED", "value": _r(crushed_pct, 2),
                      "limit": f"<= {max_crushed_pct}%",
                      "message": f"{crushed_pct:.1f}% pixels crushed black",
                      "fix": "add fill/bounce light or lift world strength"})
    dr = p95 - p05
    if dr < 0.08:
        fails.append({"code": "IMG_LOW_CONTRAST", "value": _r(dr, 3), "limit": ">= 0.30",
                      "message": f"p95-p05 = {dr:.2f}: image is flat", "fix": "stronger key:fill ratio (2:1..4:1)"})
    elif dr < 0.30:
        warns.append({"code": "IMG_LOW_CONTRAST", "value": _r(dr, 3), "limit": ">= 0.30",
                      "message": f"p95-p05 = {dr:.2f}", "fix": "stronger key:fill ratio, darker backdrop"})
    if v99 > 0.85 and bright_sat > mid_sat + 0.25 and bright_sat > 0.5:
        warns.append({"code": "IMG_SATURATED_HIGHLIGHTS", "value": _r(bright_sat, 3),
                      "limit": f"<= midtones {mid_sat:.2f} + 0.25",
                      "message": f"brightest 1% saturation {bright_sat:.2f} vs midtones {mid_sat:.2f}",
                      "fix": "emission strength 1.5..4.5, bloom threshold >= 0.95"})
    return C.make_verdict(fails, warns, stats)


# ---------------------------------------------------------------------------
# 6. render()
# ---------------------------------------------------------------------------

def _clay_material():
    name = "_BlenduhClay"
    C.remove_if_exists(name, "MATERIAL")
    mat = bpy.data.materials.new(name)
    bsdf = C.get_bsdf(mat)
    C.set_bsdf_input(bsdf, "Base Color", "#8a8a8a")
    C.set_bsdf_input(bsdf, "Roughness", 0.62)
    C.set_bsdf_input(bsdf, "Metallic", 0.0)
    try:
        C.set_bsdf_input(bsdf, "Specular IOR Level", 0.35)
    except KeyError:
        pass
    mat.diffuse_color = (0.25, 0.25, 0.25, 1.0)
    return mat


def _aspect_resolution(scene, quality, resolution):
    """Tier resolution with the scene's current aspect preserved (portrait stays portrait)."""
    key = (quality or "review").lower()
    if key not in C.QUALITY_TIERS:
        raise ValueError(f"quality must be one of {list(C.QUALITY_TIERS)}; got {quality!r}")
    if resolution is not None:
        return int(resolution[0]), int(resolution[1])
    (tw, th), _s, _a = C.QUALITY_TIERS[key]
    r = scene.render
    aspect = (r.resolution_x * r.pixel_aspect_x) / float(r.resolution_y * r.pixel_aspect_y)
    if abs(aspect - tw / float(th)) < 0.01:
        return tw, th
    long_edge = max(tw, th)
    if aspect >= 1.0:
        w, h = long_edge, long_edge / aspect
    else:
        w, h = long_edge * aspect, long_edge
    return int(round(w / 2.0) * 2), int(round(h / 2.0) * 2)


def _hero_max_dim(objs):
    """Largest world AABB side of the (non-volume) hero, or None when it has no geometry."""
    objs = [o for o in objs or [] if not _is_volume_only(o)]
    if not objs:
        return None
    try:
        pts = _collect_points(objs, max_verts=2048)
    except ValueError:
        return None
    return float(np.max(pts.max(axis=0) - pts.min(axis=0)))


def render(output_path, quality: str = "review", camera=None, clay: bool = False, engine=None,
           resolution=None, samples=None, analyze: bool = True, targets=None, *,
           allow_edge_touch: bool = False, mask_path=None, denoise=None) -> dict:
    """The single render owner: configure, render, time, mask, analyse.

    ``_compat.configure_render_engine`` sets the tier (draft 640x360/24 spp, review
    960x540/48, final 1920x1080/128 — Metal GPU + GPU OIDN), keeping the scene's aspect.
    ``engine=None`` keeps a Cycles/EEVEE scene engine (else Cycles). ``clay=True`` applies a
    neutral matte clay ``view_layer.material_override`` and hides volume-only objects (mist /
    smoke would otherwise become opaque clay blocks); both are restored in ``finally:``. The
    still is written by ``write_still`` (one AgX pass). With ``analyze`` a hero mask is
    rendered (``<name>_mask.png``) and ``analyze_render_image`` runs. ``denoise=False`` skips
    the Cycles denoiser for this render only (``None`` = tier default).
    """
    scene = _scene()
    vl = bpy.context.view_layer
    cam = camera or scene.camera
    if cam is None:
        raise RuntimeError("render: scene has no camera -> cam = B.camera(); B.frame(cam)")
    output_path = os.path.abspath(os.fspath(output_path))
    if not output_path.lower().endswith(".png"):
        output_path += ".png"
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    if engine is None:
        engine = scene.render.engine if scene.render.engine in ("CYCLES", "BLENDER_EEVEE") else "CYCLES"
    res = _aspect_resolution(scene, quality, resolution)
    info = C.configure_render_engine(scene, engine=engine, quality=quality, resolution=res, samples=samples)

    saved = _Saved()
    clay_mat = None
    hidden_volumes = []
    t0 = time.perf_counter()
    try:
        saved.set(scene, "camera", cam)
        saved.set(scene.render, "filepath", output_path)
        saved.set(scene.render, "use_file_extension", True)
        if denoise is not None and scene.render.engine == "CYCLES":
            saved.set(scene.cycles, "use_denoising", bool(denoise))
        if clay:
            clay_mat = _clay_material()
            saved.set(vl, "material_override", clay_mat)
            hidden_volumes = _hide_volume_only(saved, scene)
        bpy.ops.render.render(write_still=True)
    finally:
        saved.restore()
        if clay_mat is not None:
            bpy.data.materials.remove(clay_mat)
    render_s = time.perf_counter() - t0
    if not os.path.isfile(output_path):
        raise RuntimeError(f"render: Blender did not write {output_path}")

    result = {
        "path": output_path, "time_s": round(render_s, 3), "camera": cam.name,
        "clay": bool(clay), "clay_hidden_volumes": hidden_volumes,
        "quality": info["quality"], "engine": info["engine"],
        "device": info["device"], "backend": info["backend"],
        "resolution": tuple(info["resolution"]), "samples": info["samples"],
        "denoise": (bool(denoise) if denoise is not None else
                    bool(getattr(scene.cycles, "use_denoising", False)) if info["engine"] == "CYCLES" else None),
        "mask_path": None, "analysis": None, "ok": True,
    }
    if analyze:
        hero = _resolve_targets(targets)
        mask = None
        if hero:
            mp = mask_path or os.path.splitext(output_path)[0] + "_mask.png"
            t1 = time.perf_counter()
            mask = render_hero_mask(mp, targets=hero, camera=cam,
                                    resolution=_mask_resolution(scene, 320))
            result["mask_path"] = mp
            result["mask_time_s"] = round(time.perf_counter() - t1, 3)
        verdict = analyze_render_image(output_path, hero_mask=mask, allow_edge_touch=allow_edge_touch,
                                       hero_max_dim=_hero_max_dim(hero))
        verdict["stats"]["render_time_s"] = result["time_s"]
        result["analysis"] = verdict
        result["ok"] = verdict["ok"]
    return result


# ---------------------------------------------------------------------------
# Audit orchestration (sibling tools imported lazily)
# ---------------------------------------------------------------------------

def _concat_verdicts(items) -> dict:
    fails, warns, stats = [], [], {}
    for name, v in items:
        if not v:
            continue
        for f in v.get("fails", []):
            fails.append({"object": name, **f})
        for w in v.get("warns", []):
            warns.append({"object": name, **w})
        stats[name] = v.get("stats", {})
    return C.make_verdict(fails, warns, stats)


def _run_audits(scene, targets, image_verdict, include_uv=False, include_motion=False, extra=None):
    """Run every available audit. Sibling tools are imported lazily so this module works
    standalone and picks up geometry / materials / uv_inspect / motion once merged."""
    parts, ran, skipped, errors = {}, [], [], []

    def guarded(section, fn, *a, **k):
        try:
            v = fn(*a, **k)
            ran.append(section)
            return v
        except Exception as e:  # a broken sibling audit must not hide the others
            errors.append({"section": section, "error": f"{type(e).__name__}: {e}"})
            return C.make_verdict(warns=[{"code": "AUDIT_ERROR", "object": section,
                                          "message": f"{type(e).__name__}: {e}"[:160],
                                          "fix": "fix the audit error, then re-run review()"}])

    try:
        from .geometry import audit_geometry
    except ImportError:
        audit_geometry = None
        skipped.append("geometry")
    if audit_geometry is not None:
        parts["geometry"] = guarded("geometry", audit_geometry, targets=targets)

    try:
        from .materials import audit_materials
    except ImportError:
        audit_materials = None
        skipped.append("materials")
    if audit_materials is not None:
        parts["materials"] = guarded("materials", audit_materials, targets=targets)

    try:
        from .materials import audit_lighting
    except ImportError:
        audit_lighting = None
        skipped.append("lighting")
    if audit_lighting is not None:
        parts["lighting"] = guarded("lighting", audit_lighting, scene=scene, subject=targets)

    hero = [o for o in _resolve_targets(targets)]
    # Smart UV gating: include_uv=True audits every hero mesh; otherwise only meshes whose
    # materials actually sample UVs (or are tagged blenduh_require_uv) can FAIL on UVs, so an
    # object-space procedural part (knurled knob, screw, slab) never costs an unwrap pass.
    meshes = [o for o in hero if o.type == "MESH" and not _is_volume_only(o)]
    uv_objs = meshes if include_uv else [o for o in meshes if samples_uv(o)]
    uv_skipped = [o.name for o in meshes if o not in uv_objs]
    if uv_objs:
        try:
            from .uv_inspect import analyze_uvs
        except ImportError:
            analyze_uvs = None
            skipped.append("uv")
        if analyze_uvs is not None:
            items = [(o.name, guarded(f"uv:{o.name}", analyze_uvs, o)) for o in uv_objs]
            parts["uv"] = _concat_verdicts(items)

    if include_motion:
        try:
            from .motion import analyze_motion
        except ImportError:
            analyze_motion = None
            skipped.append("motion")
        if analyze_motion is not None:
            animated = [o for o in hero + ([scene.camera] if scene.camera else [])
                        if o.animation_data is not None and o.animation_data.action is not None]
            items = [(o.name, guarded(f"motion:{o.name}", analyze_motion, o)) for o in animated]
            parts["motion"] = _concat_verdicts(items)

    parts["image"] = image_verdict
    if extra:
        parts.update(extra)
    merged = C.merge_verdicts(parts)
    return merged, {"ran": ran, "skipped": skipped, "errors": errors,
                    "uv_audited": [o.name for o in uv_objs], "uv_skipped_object_space": uv_skipped}


def _summary_line(verdict) -> str:
    codes = []
    for it in verdict["fails"] + verdict["warns"]:
        c = it.get("code", "?")
        if c not in codes:
            codes.append(c)
    head = f"{len(verdict['fails'])} FAIL  {len(verdict['warns'])} WARN"
    return head + ("   " + " ".join(codes[:5]) if codes else "   OK")


def _write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(_jsonable(data), fh, indent=2, sort_keys=False)
    os.replace(tmp, path)


def _public(report):
    """The returned copy never carries the view token (it must be read off the sheet)."""
    out = dict(report)
    if "token" in out:
        out["token"] = "<burned into sheet.png>"
    return out


# ---------------------------------------------------------------------------
# DETAIL targeting: decal-aware / explicit crops of the hero view
# ---------------------------------------------------------------------------

_CROP_FILL = 0.80          # target occupies this much of the DETAIL frame (limiting axis)
_CROP_ZOOM = (1.25, 16.0)  # hero-view magnification range of a DETAIL crop
_FOCUS_SPAN = 0.5          # a decal wider/taller than this (NDC) is cropped to its densest ink
# Draft review CLAY / OVERVIEW: half resolution (a quarter of the pixels), no denoiser, and
# 4x samples per pixel = the same total sample budget as a full panel. Measured on Metal:
# GPU OIDN start-up, not sampling, dominates a 320 px render, so this is ~25-40 % faster per
# panel and, after the box-filter downsample into the sheet quadrant, as clean as denoised.
_DRAFT_FAST = {"res_scale": 0.5, "spp_scale": 4.0, "denoise": False}


def _set_resolution(scene, res):
    r = scene.render
    r.resolution_x, r.resolution_y = int(res[0]), int(res[1])


def _project(scene, cam, pts):
    """World points -> ``(N, 3)`` camera-view coords (x, y in [0, 1] frame NDC incl. shift, z depth)."""
    return np.array([tuple(world_to_camera_view(scene, cam, Vector(tuple(float(c) for c in p))))
                     for p in pts], dtype=np.float64)


def _ndc_box(scene, cam, pts):
    """Clipped NDC bbox ``(x0, x1, y0, y1)`` of world points, or None when behind / off-frame."""
    q = _project(scene, cam, pts)
    if q.size == 0 or (q[:, 2] <= 0.0).any():
        return None
    x0, x1, y0, y1 = q[:, 0].min(), q[:, 0].max(), q[:, 1].min(), q[:, 1].max()
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    if not (0.0 <= cx <= 1.0 and 0.0 <= cy <= 1.0):
        return None
    return (max(0.0, x0), min(1.0, x1), max(0.0, y0), min(1.0, y1))


def _decal_regions(obj):
    if not C.get_tag(obj, "has_decal", False):
        return []
    raw = C.get_tag(obj, "decal_regions", "[]")
    try:
        regions = json.loads(raw) if isinstance(raw, str) else []
    except ValueError:
        return []
    out = []
    for e in regions:
        if not isinstance(e, dict) or not e.get("ink_corners"):
            continue
        mat = e.get("material")
        if mat and bpy.data.materials.get(mat) is None:  # material replaced since: stale tag
            continue
        out.append(e)
    return out


def _decal_candidates(scene, cam, hero_objs):
    """Every decal on a hero mesh that is in front of, inside and facing the hero camera."""
    cam_pos = np.array(cam.matrix_world.translation, dtype=np.float64)
    cands = []
    for obj in hero_objs:
        if obj.type != "MESH":
            continue
        mw = np.array(obj.matrix_world, dtype=np.float64)
        nrm_m = np.linalg.inv(mw[:3, :3]).T if abs(np.linalg.det(mw[:3, :3])) > 1e-12 else mw[:3, :3]
        for e in _decal_regions(obj):
            world = np.asarray(e["ink_corners"], dtype=np.float64) @ mw[:3, :3].T + mw[:3, 3]
            ctr = world.mean(axis=0)
            if e.get("normal"):
                n = nrm_m @ np.asarray(e["normal"], dtype=np.float64)
                if float(n @ (cam_pos - ctr)) <= 0.0:  # printed on a face turned away
                    continue
            box = _ndc_box(scene, cam, world)
            if box is None:
                continue
            used = "ink"
            if max(box[1] - box[0], box[3] - box[2]) > _FOCUS_SPAN and e.get("focus_corners"):
                fworld = np.asarray(e["focus_corners"], dtype=np.float64) @ mw[:3, :3].T + mw[:3, 3]
                fbox = _ndc_box(scene, cam, fworld)
                if fbox is not None:
                    world, box, used = fworld, fbox, "focus"
            area = (box[1] - box[0]) * (box[3] - box[2])
            cands.append({"object": obj.name, "decal": e.get("name"), "mode": e.get("mode", "ink"),
                          "face": e.get("face", ""), "region_used": used, "ndc_box": box,
                          "ndc_area": float(area), "points": world})
    # silk-screen ink before emissive screens, then the largest on-screen decal
    cands.sort(key=lambda c: (c["mode"] != "ink", -c["ndc_area"]))
    return cands


def _explicit_detail_points(target, hero_pts):
    """``detail_target`` (xyz / Object / name) -> world points to crop to."""
    if isinstance(target, str):
        obj = bpy.data.objects.get(target)
        if obj is None:
            raise ValueError(f"review: detail_target {target!r} is not an object name")
        target = obj
    if bpy is not None and isinstance(target, bpy.types.Object):
        return _collect_points([target], max_verts=2048), target.name
    p = np.asarray(target, dtype=np.float64).reshape(-1)
    if p.size != 3 or not np.isfinite(p).all():
        raise ValueError(f"review: detail_target must be (x, y, z), an Object or its name; got {target!r}")
    diag = float(np.linalg.norm(np.ptp(hero_pts, axis=0))) if hero_pts is not None else 0.5
    rad = max(1e-3, 0.06 * diag)
    corners = np.array([[sx, sy, sz] for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)], dtype=np.float64)
    return p + rad * corners, "point"


def _crop_camera(scene, hero_cam, box, name):
    """A DETAIL camera that is an exact zoomed crop of ``hero_cam``: same position and
    orientation (so the same occluders, reflections and glare), longer lens / smaller
    ortho scale, shift recentred on ``box`` (hero-frame NDC). Returns ``(cam, info)``."""
    hd = hero_cam.data
    tx, ty, hfit, aspect = _frustum(hero_cam, scene)
    bw, bh = max(1e-4, box[1] - box[0]), max(1e-4, box[3] - box[2])
    zoom = min(_CROP_ZOOM[1], max(_CROP_ZOOM[0], _CROP_FILL / max(bw, bh)))
    cx, cy = (box[0] + box[1]) / 2.0, (box[2] + box[3]) / 2.0
    det = camera(name, lens_mm=hd.lens, sensor_width=hd.sensor_width,
                 clip_start=hd.clip_start, clip_end=hd.clip_end)
    cd = det.data
    cd.sensor_fit = hd.sensor_fit
    cd.sensor_height = hd.sensor_height
    cd.type = hd.type
    if hd.type == "ORTHO":
        cd.ortho_scale = hd.ortho_scale / zoom
    else:
        cd.lens = hd.lens * zoom
    # shift is in units of the fitted frame side; the crop centre's offset from the optical
    # axis is (shift0 + ndc - 0.5) fitted widths in the hero frame -> x zoom in the crop.
    if hfit:
        sx, sy = hd.shift_x + (cx - 0.5), hd.shift_y + (cy - 0.5) / aspect
    else:
        sx, sy = hd.shift_x + (cx - 0.5) * aspect, hd.shift_y + (cy - 0.5)
    cd.shift_x, cd.shift_y = float(sx * zoom), float(sy * zoom)
    cd.dof.use_dof = False
    det.matrix_world = hero_cam.matrix_world.copy()
    return det, {"zoom": float(zoom), "lens_mm": float(cd.lens), "shift": (float(cd.shift_x), float(cd.shift_y)),
                 "hero_ndc_box": tuple(float(v) for v in box), "hero_ndc_center": (float(cx), float(cy)),
                 "crop_of": hero_cam.name}


# ---------------------------------------------------------------------------
# 7. review()
# ---------------------------------------------------------------------------

def review(out_dir, targets=None, clay: bool = False, quality: str = "review",
           include_uv: bool = False, include_motion: bool = False,
           allow_edge_touch: bool = False, detail_target=None) -> dict:
    """4-panel look-dev review with a burned-in 3-char view token.

    Panels: (1) HERO from ``scene.camera`` (clay if ``clay=True``), (2) CLAY hero (neutral
    ``material_override``: form / light / silhouette), (3) DETAIL 100%, (4) OVERVIEW — a
    35 mm, 55° elevated orbit showing grounding, backdrop, layout and scale. Composited by
    ``_compat.compose_review_sheet`` -> ``out_dir/sheet.png`` (+ ``hero.png``).

    DETAIL target, first match wins: ``detail_target=(x, y, z)`` / ``Object`` / name; else the
    largest on-camera, camera-facing decal a hero carries (``apply_decal`` tags
    ``obj["blenduh_decal_regions"]``; a decal spanning > half the frame is cropped to its
    densest ink); both render as an exact zoomed crop of the HERO camera (same viewpoint, so
    the same glare / occluding knobs). Otherwise a 100 mm close-up on the hero's top-front
    edge (bevels, materials, DOF off). ``report["detail_target"]`` says which was used.

    ``quality="draft"`` renders CLAY and OVERVIEW at 50 % resolution without the denoiser
    (whose GPU start-up dominates small renders) at the same total sample budget (4x spp on a
    quarter of the pixels); the sheet quadrants are smaller than that anyway. HERO and DETAIL
    stay at the full draft tier. ``review`` / ``final`` render every panel at the tier.

    Runs every available audit (geometry, materials, lighting, UV, optional motion — sibling
    tools are imported lazily — plus ``analyze_render_image``), merges them, writes
    ``out_dir/report.json`` (``token``, ``accepted: False``, ``defects: []``, ``verdict``,
    ``sheet_path``), prints the <= 15-line verdict block (never the token) and returns the
    report (with the token masked).

    UV gating: ``include_uv=False`` audits only hero meshes whose materials sample UVs (or
    tagged ``obj["blenduh_require_uv"]``, see ``samples_uv``); ``include_uv=True`` audits
    every hero mesh. Volume-only objects are hidden in every CLAY render and hero mask.
    """
    scene = _scene()
    out_dir = os.path.abspath(os.fspath(out_dir))
    os.makedirs(out_dir, exist_ok=True)
    hero_objs = _resolve_targets(targets)
    hero_cam = scene.camera
    framing = None
    if hero_cam is None:
        hero_cam = camera("HeroCamera")
        framing = frame(hero_cam, hero_objs or None)

    paths = {k: os.path.join(out_dir, f"{k}.png") for k in ("hero", "clay", "detail", "overview")}
    renders, panel_framing = {}, {}
    detail_info = {"kind": "none"}
    orig_cam = scene.camera
    t_start = time.perf_counter()
    try:
        renders["hero"] = render(paths["hero"], quality=quality, camera=hero_cam, clay=clay,
                                 analyze=True, targets=hero_objs or None,
                                 allow_edge_touch=allow_edge_touch)
        # Asymmetric draft: diagnostic CLAY / OVERVIEW panels at half resolution + samples.
        fast = {}
        if str(quality).lower() == "draft":
            hw_, hh_ = renders["hero"]["resolution"]
            k_ = _DRAFT_FAST["res_scale"]
            fast = {"resolution": (max(2, int(round(hw_ * k_ / 2.0)) * 2), max(2, int(round(hh_ * k_ / 2.0)) * 2)),
                    "samples": max(8, int(round(renders["hero"]["samples"] * _DRAFT_FAST["spp_scale"]))),
                    "denoise": _DRAFT_FAST["denoise"]}
        if clay:
            C.save_rgba_u8_png(C.load_image_rgba_u8(paths["hero"]), paths["clay"])
            renders["clay"] = {"path": paths["clay"], "time_s": 0.0, "reused": "hero"}
        else:
            renders["clay"] = render(paths["clay"], quality=quality, camera=hero_cam, clay=True,
                                     analyze=False, **fast)
        hero_res = tuple(renders["hero"]["resolution"])
        _set_resolution(scene, hero_res)  # crop projection + DETAIL use the hero frame exactly

        if hero_objs:
            pts = _collect_points(hero_objs)
            lo, hi = pts.min(axis=0), pts.max(axis=0)
            ctr = (lo + hi) / 2.0
            h_az, h_el, _hd = _orbit_angles(hero_cam, ctr)
            h_el = max(5.0, min(60.0, h_el))
            r, u, f, _v = _basis(h_az, h_el)
            corners = np.array([[sx, sy, sz] for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)])
            # DETAIL: explicit target > on-camera decal > top-front edge of the hero.
            crop_box = None
            if detail_target is not None:
                tpts, tname = _explicit_detail_points(detail_target, pts)
                crop_box = _ndc_box(scene, hero_cam, tpts)
                detail_info = {"kind": "explicit", "target": tname}
                if crop_box is None:
                    detail_info.update(kind="hero_edge", fallback="detail_target is off-camera")
            else:
                cands = _decal_candidates(scene, hero_cam, hero_objs)
                if cands:
                    c0 = cands[0]
                    crop_box = c0["ndc_box"]
                    detail_info = {"kind": "decal", "object": c0["object"], "decal": c0["decal"],
                                   "mode": c0["mode"], "face": c0["face"], "region_used": c0["region_used"],
                                   "candidates": [f"{c['object']}:{c['decal']}" for c in cands]}
                elif any(_decal_regions(o) for o in hero_objs):
                    detail_info = {"kind": "hero_edge", "fallback": "decals off-camera or facing away"}
                else:
                    detail_info = {"kind": "hero_edge"}
            if crop_box is not None:
                det, crop = _crop_camera(scene, hero_cam, crop_box, _AUDIT_CAMERAS[0])
                detail_info.update(crop)
                panel_framing["detail"] = {"mode": "crop", **crop}
            else:
                # top-front edge of the hero (where bevels and material response read).
                yn = (pts @ u - (pts @ u).min()) / max(1e-9, np.ptp(pts @ u))
                fn = ((-pts @ f) - (-pts @ f).min()) / max(1e-9, np.ptp(pts @ f))
                anchor = pts[int(np.argmax(yn + 0.6 * fn))]
                diag = float(np.linalg.norm(hi - lo))
                rad = 0.18 * diag
                box = np.clip(anchor + rad * corners, lo, hi)
                det = camera(_AUDIT_CAMERAS[0], lens_mm=100.0, clip_start=0.001)
                panel_framing["detail"] = _frame_points(det, box, h_az - 12.0, h_el + 8.0, 0.85,
                                                        auto_dof=False, ground_z=float(lo[2]))
                det.data.dof.use_dof = False
            renders["detail"] = render(paths["detail"], quality=quality, camera=det, analyze=False,
                                       resolution=hero_res)
            # OVERVIEW: elevated wide context (hero AABB inflated 2.2x around its centre).
            ext = (hi - lo) / 2.0 * 2.2 + 1e-3
            ctx = np.array([ctr + ext * c for c in corners])
            ctx[:, 2] = np.maximum(ctx[:, 2], lo[2])
            ov = camera(_AUDIT_CAMERAS[1], lens_mm=35.0, clip_start=0.005)
            panel_framing["overview"] = _frame_points(ov, ctx, h_az + 35.0, 55.0, 0.8,
                                                      auto_dof=False, ground_z=float(lo[2]))
            ov.data.dof.use_dof = False
            renders["overview"] = render(paths["overview"], quality=quality, camera=ov, analyze=False, **fast)
        else:
            renders["detail"] = renders["overview"] = None
    finally:
        for nm in _AUDIT_CAMERAS:
            C.remove_if_exists(nm, "OBJECT")
            C.remove_if_exists(nm, "CAMERA")
        scene.camera = orig_cam if orig_cam is not None else hero_cam
        if renders.get("hero"):
            _set_resolution(scene, renders["hero"]["resolution"])

    image_verdict = renders["hero"]["analysis"]
    merged, audit_info = _run_audits(scene, targets, image_verdict, include_uv, include_motion)

    tiles = {k: (C.load_image_rgba_u8(paths[k]) if renders.get(k) else None)
             for k in ("hero", "clay", "detail", "overview")}
    if tiles["hero"] is not None:  # fast draft panels: upscale to the hero size (aspect kept)
        hh_, hw_ = tiles["hero"].shape[:2]
        for k in ("clay", "overview"):
            t_ = tiles[k]
            if t_ is not None and t_.shape[0] < hh_ and abs(t_.shape[1] / t_.shape[0] - hw_ / hh_) < 0.02:
                tiles[k] = C.resize_rgba_u8(t_, hw_, hh_)
    token = C.generate_view_token()
    sheet = C.compose_review_sheet(tiles["hero"], tiles["clay"], tiles["detail"], tiles["overview"],
                                   token=token, verdict_summary="REVIEW  " + _summary_line(merged))
    sheet_path = C.save_rgba_u8_png(sheet, os.path.join(out_dir, "sheet.png"))

    report = {
        "kind": "review",
        "token": token,
        "accepted": False,
        "defects": [],
        "verdict": merged,
        "ok": merged["ok"],
        "sheet_path": sheet_path,
        "hero_path": paths["hero"],
        "panels": {k: (renders[k]["path"] if renders.get(k) else None) for k in paths},
        "render_times_s": {k: (renders[k].get("time_s") if renders.get(k) else None) for k in paths},
        "panel_render": {k: ({"resolution": renders[k].get("resolution"), "samples": renders[k].get("samples"),
                              "denoise": renders[k].get("denoise")}
                             if renders.get(k) and "resolution" in renders[k] else None) for k in paths},
        "draft_fast_panels": sorted(k for k in ("clay", "overview") if fast and renders.get(k)
                                    and "resolution" in renders[k]),
        "detail_target": detail_info,
        "total_time_s": round(time.perf_counter() - t_start, 3),
        "quality": quality, "clay": bool(clay),
        "render": {k: renders["hero"][k] for k in ("engine", "device", "backend", "resolution", "samples")},
        "camera": hero_cam.name,
        "framing": framing, "panel_framing": panel_framing,
        "audits": audit_info,
        "sheet_size": (int(sheet.shape[1]), int(sheet.shape[0])),
        "out_dir": out_dir,
        "blender_version": C.blender_version(),
        "created": _dt.datetime.now().isoformat(timespec="seconds"),
    }
    _write_json(os.path.join(out_dir, "report.json"), report)
    print(C.format_verdict_block("REVIEW", merged, sheet_path=sheet_path, token=token, out_dir=out_dir))
    return _public(_jsonable(report))


# ---------------------------------------------------------------------------
# 8. deliver()
# ---------------------------------------------------------------------------

def deliver(out_dir, targets=None, quality: str = "final", save_blend: bool = True,
            allow_edge_touch: bool = False, render_mp4: bool = False,
            include_uv: bool = False, samples=None, resolution=None) -> dict:
    """Final delivery: ``out_dir/final.png`` at ``quality`` (default ``final``: 1920x1080,
    128 spp Metal Cycles + GPU OIDN), optional ``out_dir/scene.blend`` (saved as a copy),
    optional ``animation.mp4`` (via ``motion.render_mp4`` when available), full audits,
    ``out_dir/deliver_report.json``, and the <= 15-line verdict block. UV gates run on hero
    meshes that sample UVs (``include_uv=True``: on every hero mesh), as in ``review``.

    ``samples=n`` / ``resolution=(w, h)`` override the tier for ``final.png`` (e.g.
    ``samples=256`` for grainy glass/volumes); ``samples`` also drives the MP4. The
    effective values are recorded in ``deliver_report.json["render"]``."""
    scene = _scene()
    out_dir = os.path.abspath(os.fspath(out_dir))
    os.makedirs(out_dir, exist_ok=True)
    if scene.camera is None:
        cam = camera("HeroCamera")
        frame(cam, targets)
    t0 = time.perf_counter()
    final = render(os.path.join(out_dir, "final.png"), quality=quality, analyze=True,
                   targets=targets, allow_edge_touch=allow_edge_touch,
                   samples=samples, resolution=resolution)
    extra_warns = []
    mp4_path = None
    mp4_info = None
    if render_mp4:
        try:
            from .motion import render_mp4 as _render_mp4
        except ImportError:
            _render_mp4 = None
            extra_warns.append({"code": "DELIVER_NO_MP4", "message": "motion.render_mp4 unavailable",
                                "fix": "merge blenduh.motion or render frames manually"})
        if _render_mp4 is not None:
            mp4_path = os.path.join(out_dir, "animation.mp4")
            try:
                mp4_info = _render_mp4(scene, mp4_path, quality="review", engine="AUTO",
                                       samples=samples)
            except Exception as e:
                extra_warns.append({"code": "DELIVER_MP4_ERROR", "message": f"{type(e).__name__}: {e}"[:160]})
                mp4_path = None
    blend_path = None
    if save_blend:
        blend_path = os.path.join(out_dir, "scene.blend")
        bpy.ops.wm.save_as_mainfile(filepath=blend_path, copy=True, check_existing=False)

    extra = {"deliver": C.make_verdict(warns=extra_warns)} if extra_warns else None
    merged, audit_info = _run_audits(scene, targets, final["analysis"], include_uv=include_uv,
                                     include_motion=True, extra=extra)
    report = {
        "kind": "deliver",
        "verdict": merged,
        "ok": merged["ok"],
        "final_path": final["path"],
        "mask_path": final.get("mask_path"),
        "blend_path": blend_path,
        "mp4_path": mp4_path,
        "render": {k: final[k] for k in ("engine", "device", "backend", "resolution", "samples", "time_s")},
        "requested": {"samples": samples,
                      "resolution": tuple(int(v) for v in resolution) if resolution is not None else None},
        "mp4": ({k: mp4_info.get(k) for k in ("engine", "samples", "resolution", "frame_count", "bytes")}
                if mp4_info else None),
        "quality": quality,
        "audits": audit_info,
        "total_time_s": round(time.perf_counter() - t0, 3),
        "out_dir": out_dir,
        "blender_version": C.blender_version(),
        "created": _dt.datetime.now().isoformat(timespec="seconds"),
    }
    _write_json(os.path.join(out_dir, "deliver_report.json"), report)
    print(C.format_verdict_block("DELIVER", merged, sheet_path=final["path"], out_dir=out_dir))
    return _jsonable(report)
