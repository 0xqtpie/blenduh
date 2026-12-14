"""blenduh._compat — verified Blender 5.3.1 foundation layer.

Shared runtime helpers used by every blenduh tool module:

* version gate (Blender >= 5.0, fail loudly below),
* idempotent scene / collection / datablock management (reruns never make ``.001``),
* Cycles (Metal/OptiX/CUDA/HIP) + EEVEE render configuration and AgX color management,
* zero-DeprecationWarning node / material / compositor / GeoNodes / slotted-action helpers,
* exact evaluated world-space bounds and sRGB hex color parsing,
* the shared verdict contract, the 3-char visual proof token, and a pure-numpy
  RGBA canvas (5x7 bitmap font, resize, grids, review sheets, PNG I/O without double-AgX).

Dependencies: stdlib + ``bpy`` / ``bmesh`` / ``mathutils`` / ``bpy_extras`` / ``numpy`` only.
The numpy canvas helpers work outside Blender too (``bpy`` is imported lazily-tolerant).
"""

from __future__ import annotations

import math
import os
import random
import secrets
import warnings
from contextlib import contextmanager

import numpy as np

# Blender enables CPU flush-to-zero / denormals-are-zero, so numpy's ``finfo`` probe of the
# smallest subnormal reads 0.0 and emits a spurious UserWarning on first use. Silence exactly
# that message (nothing else) for every module that imports blenduh.
_SUBNORMAL_WARNING = r"The value of the smallest subnormal for <class 'numpy\.float(32|64)'> type is zero\."
warnings.filterwarnings("ignore", message=_SUBNORMAL_WARNING, category=UserWarning)

try:  # Allow the pure-numpy helpers to be imported/tested outside Blender.
    import bpy
    from mathutils import Matrix, Vector
except ImportError:  # pragma: no cover - only outside Blender
    bpy = None
    Matrix = Vector = None

__all__ = [
    # version & custom-property tags
    "BLENDER_MIN_VERSION", "blender_version", "check_blender_version", "TAG_PREFIX", "get_tag", "has_tag",
    # scene & collections
    "ensure_collection", "remove_if_exists", "link_to_collection", "hero_objects", "new_scene",
    "STANDARD_COLLECTIONS",
    # render & color
    "QUALITY_TIERS", "configure_render_engine", "configure_color_management",
    # nodes / materials / compositor / geonodes / animation
    "ensure_material_nodes", "ensure_world_nodes", "ensure_light_nodes", "get_bsdf",
    "set_bsdf_input", "mix_socket", "new_mix_node", "socket_by_id", "set_gn_input",
    "get_or_create_compositor_tree", "get_or_create_channelbag",
    # mesh & transforms
    "set_smooth_shading", "apply_scale", "evaluated_world_bounds",
    # color
    "srgb_to_linear", "linear_to_srgb", "parse_color",
    # verdicts & token
    "make_verdict", "merge_verdicts", "format_verdict_block", "generate_view_token",
    "TOKEN_ALPHABET",
    # numpy canvas
    "load_image_rgba_u8", "save_rgba_u8_png", "draw_rect_u8", "draw_text_u8", "text_size",
    "resize_rgba_u8", "fit_rgba_u8", "compose_grid", "compose_review_sheet",
]

# ---------------------------------------------------------------------------
# 0. Custom-property tags (``blenduh_*``; legacy ``blendy_*`` still read)
# ---------------------------------------------------------------------------

TAG_PREFIX = "blenduh_"
_LEGACY_TAG_PREFIX = "blendy_"  # pre-rename .blend files: read-only fallback, never written


def get_tag(idblock, key: str, default=None):
    """Read custom property ``blenduh_<key>`` from ``idblock``, falling back to the legacy
    ``blendy_<key>`` so older ``.blend`` files stay readable. Always write ``blenduh_*``."""
    if idblock is None:
        return default
    val = idblock.get(TAG_PREFIX + key)
    if val is None:
        val = idblock.get(_LEGACY_TAG_PREFIX + key)
    return default if val is None else val


def has_tag(idblock, key: str) -> bool:
    """True when ``idblock`` carries ``blenduh_<key>`` or the legacy ``blendy_<key>``."""
    return idblock is not None and (TAG_PREFIX + key in idblock or _LEGACY_TAG_PREFIX + key in idblock)


# ---------------------------------------------------------------------------
# 1. Version gate
# ---------------------------------------------------------------------------

BLENDER_MIN_VERSION = (5, 0, 0)


def blender_version() -> tuple[int, int, int]:
    """Return the running Blender version as ``(major, minor, patch)``."""
    if bpy is None:
        raise RuntimeError("blenduh must run inside Blender (bpy is not importable).")
    v = tuple(bpy.app.version)
    return (int(v[0]), int(v[1]), int(v[2]))


def check_blender_version() -> tuple[int, int, int]:
    """Raise ``RuntimeError`` on Blender < 5.0; return the version otherwise."""
    v = blender_version()
    if v < BLENDER_MIN_VERSION:
        need = ".".join(map(str, BLENDER_MIN_VERSION))
        have = ".".join(map(str, v))
        raise RuntimeError(
            f"blenduh requires Blender >= {need} (verified on 5.3.1); running {have}. "
            "Install Blender 5.x — 4.x APIs (action.fcurves, scene.node_tree, use_auto_smooth) "
            "are intentionally unsupported."
        )
    return v


@contextmanager
def _quiet_deprecations():
    """Silence DeprecationWarning for unavoidable legacy fallbacks only."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        yield


def _scene(scene=None):
    return scene if scene is not None else bpy.context.scene


# ---------------------------------------------------------------------------
# 2. Scene & collection management
# ---------------------------------------------------------------------------

STANDARD_COLLECTIONS = ("HERO", "SET", "LIGHTS", "CAMERAS")

_KIND_TO_DATA = {
    "OBJECT": "objects",
    "MESH": "meshes",
    "MATERIAL": "materials",
    "LIGHT": "lights",
    "CAMERA": "cameras",
    "ACTION": "actions",
    "NODE_GROUP": "node_groups",
    "CURVE": "curves",
    "ARMATURE": "armatures",
    "IMAGE": "images",
    "COLLECTION": "collections",
    "WORLD": "worlds",
    "TEXTURE": "textures",
}


def ensure_collection(name: str, parent=None):
    """Return collection ``name``, creating it and linking it under ``parent``.

    ``parent`` may be a Collection, a collection name, or None (scene root collection).
    Re-linking is idempotent; an existing collection is reused, never duplicated.
    """
    scene = bpy.context.scene
    if isinstance(parent, str):
        parent = ensure_collection(parent)
    if parent is None:
        parent = scene.collection
    coll = bpy.data.collections.get(name)
    if coll is None:
        coll = bpy.data.collections.new(name)
    if coll.name not in parent.children:
        # Avoid linking a collection under itself/its children (would raise RuntimeError).
        if coll != parent:
            parent.children.link(coll)
    return coll


def remove_if_exists(name: str, kind: str = "OBJECT") -> bool:
    """Remove datablock ``name`` of ``kind`` so reruns recreate it without ``.001``.

    ``kind`` in OBJECT, MESH, MATERIAL, LIGHT, CAMERA, ACTION, NODE_GROUP, CURVE,
    ARMATURE, IMAGE (plus COLLECTION, WORLD, TEXTURE). Removing an OBJECT also removes its
    object data (mesh/curve/light/...) when nothing else uses it, so a rerun that
    recreates both under the same names stays collision-free. Returns True if removed.
    """
    key = kind.upper()
    if key not in _KIND_TO_DATA:
        raise ValueError(f"remove_if_exists: unknown kind {kind!r}; valid: {sorted(_KIND_TO_DATA)}")
    coll = getattr(bpy.data, _KIND_TO_DATA[key])
    block = coll.get(name)
    if block is None:
        return False
    if key == "OBJECT":
        data = block.data
        coll.remove(block, do_unlink=True)
        if data is not None and data.users == 0 and not data.use_fake_user:
            for attr in ("meshes", "curves", "lights", "cameras", "armatures", "lattices",
                         "metaballs", "grease_pencils", "volumes", "pointclouds", "hair_curves"):
                dcoll = getattr(bpy.data, attr, None)
                if dcoll is not None and dcoll.get(data.name) == data:
                    dcoll.remove(data)
                    break
        return True
    if key == "IMAGE":
        coll.remove(block)
        return True
    coll.remove(block, do_unlink=True)
    return True


def link_to_collection(obj, collection_name: str = "HERO", exclusive: bool = True):
    """Link ``obj`` into ``collection_name`` (created under the scene root if missing).

    With ``exclusive=True`` the object is unlinked from every other collection so it lives
    in exactly one place (no duplicate entries in hero queries / outliner).
    """
    coll = ensure_collection(collection_name)
    if obj.name not in coll.objects:
        coll.objects.link(obj)
    if exclusive:
        for other in list(obj.users_collection):
            if other != coll:
                other.objects.unlink(obj)
    return coll


_GEOMETRY_TYPES = {"MESH", "CURVE", "ARMATURE"}
_FALLBACK_TYPES = {"MESH", "CURVE", "ARMATURE", "SURFACE", "META", "FONT", "CURVES",
                   "POINTCLOUD", "VOLUME", "GREASEPENCIL"}


def _is_backdrop(obj) -> bool:
    if get_tag(obj, "role") == "backdrop" or get_tag(obj, "backdrop"):
        return True
    low = obj.name.lower()
    return low.startswith(("backdrop", "cyclorama", "ground", "floor", "sweep"))


def hero_objects(scene=None) -> list:
    """Return the hero objects (MESH / CURVE / ARMATURE) in the ``HERO`` collection.

    If ``HERO`` is missing or holds no such objects, fall back to every geometry object
    in the scene that is not a camera, light, empty, or backdrop (``blenduh_role ==
    'backdrop'`` or names like Backdrop*/Ground*/Floor*/Sweep*/Cyclorama*).
    """
    scene = _scene(scene)
    scene_objs = set(scene.objects)
    hero = bpy.data.collections.get("HERO")
    if hero is not None:
        objs = [o for o in hero.all_objects if o.type in _GEOMETRY_TYPES and o in scene_objs]
        if objs:
            return sorted(objs, key=lambda o: o.name)
    objs = [o for o in scene.objects if o.type in _FALLBACK_TYPES and not _is_backdrop(o)]
    return sorted(objs, key=lambda o: o.name)


def _wipe_scene_data(scene) -> None:
    """Remove all objects/data so the factory cube/camera/light never leak into a build."""
    if hasattr(scene, "compositor_effects") and len(scene.compositor_effects):
        scene.compositor_effects.clear()
    for child in list(scene.collection.children):
        scene.collection.children.unlink(child)
    ids = []
    for attr in ("objects", "meshes", "materials", "lights", "cameras", "actions",
                 "node_groups", "curves", "armatures", "collections", "textures",
                 "lattices", "metaballs", "grease_pencils", "particles", "volumes",
                 "pointclouds", "hair_curves", "fonts"):
        coll = getattr(bpy.data, attr, None)
        if coll is not None:
            ids.extend(coll)
    # Images except the render/viewer results (those are runtime-owned).
    ids.extend(i for i in bpy.data.images if i.type not in {"RENDER_RESULT", "COMPOSITING"})
    if ids:
        bpy.data.batch_remove(ids)
    for other in list(bpy.data.scenes):
        if other != scene:
            bpy.data.scenes.remove(other)
    # Every world goes, the active one included: a previous light rig's sky / HDRI dome,
    # volume or AO settings must never survive into a fresh build.
    scene.world = None
    for w in list(bpy.data.worlds):
        bpy.data.worlds.remove(w)
    try:
        bpy.data.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)
    except TypeError:  # pragma: no cover - signature drift guard
        bpy.data.orphans_purge()


WORLD_BACKGROUND = (0.05, 0.05, 0.055, 1.0)


def _fresh_world(scene, name: str = "World", color=WORLD_BACKGROUND, strength: float = 1.0):
    """Give ``scene`` a brand-new world: exactly Background -> World Output, dark neutral."""
    world = bpy.data.worlds.new(name)
    scene.world = world
    world.color = tuple(color[:3])
    tree = ensure_world_nodes(world)
    tree.nodes.clear()
    out = tree.nodes.new("ShaderNodeOutputWorld")
    out.location = (200, 0)
    bg = tree.nodes.new("ShaderNodeBackground")
    bg.location = (0, 0)
    bg.inputs["Color"].default_value = tuple(color)
    bg.inputs["Strength"].default_value = float(strength)
    tree.links.new(bg.outputs["Background"], out.inputs["Surface"])
    return world


def new_scene(engine: str = "CYCLES", look: str = "AgX - Medium High Contrast",
              exposure: float = 0.0, fps: int = 24, frame_start: int = 1,
              frame_end: int = 120, seed: int = 42, quality: str = "review",
              device: str = "AUTO") -> dict:
    """Wipe the factory scene and set up a clean, deterministic blenduh scene.

    Removes every object & datablock (factory cube/camera/light, orphans), sets metric
    units (1 BU = 1 m, Z-up), timeline, ``HERO``/``SET``/``LIGHTS``/``CAMERAS`` collections,
    a fresh dark-neutral world (every previous world, sky dome and ``compositor_effects``
    entry is removed), the render engine (Cycles GPU+OIDN+light tree or EEVEE), AgX color
    management, and ``random.seed(seed)`` for reproducible procedural choices.
    """
    check_blender_version()
    scene = bpy.context.scene
    _wipe_scene_data(scene)
    scene.name = "Scene"

    us = scene.unit_settings
    us.system = "METRIC"
    us.scale_length = 1.0
    us.length_unit = "METERS"
    us.mass_unit = "KILOGRAMS"
    us.system_rotation = "DEGREES"

    scene.render.fps = int(fps)
    scene.render.fps_base = 1.0
    scene.frame_start = int(frame_start)
    scene.frame_end = int(frame_end)
    scene.frame_set(int(frame_start))

    colls = {name: ensure_collection(name) for name in STANDARD_COLLECTIONS}

    world = _fresh_world(scene)

    render = configure_render_engine(scene, engine=engine, device=device, quality=quality)
    color = configure_color_management(scene, view_transform="AgX", look=look, exposure=exposure)

    random.seed(seed)
    try:
        np.random.seed(seed)
    except Exception:  # pragma: no cover
        pass
    scene["blenduh_seed"] = int(seed)

    return {
        "scene": scene,
        "collections": colls,
        "world": world,
        "render": render,
        "color": color,
        "fps": scene.render.fps,
        "frame_range": (scene.frame_start, scene.frame_end),
        "seed": int(seed),
        "blender_version": blender_version(),
    }


# ---------------------------------------------------------------------------
# 3. Render engine & color management
# ---------------------------------------------------------------------------

# tier -> ((res_x, res_y), samples, adaptive_threshold)
QUALITY_TIERS = {
    "draft": ((640, 360), 24, 0.05),
    "review": ((960, 540), 48, 0.02),
    "final": ((1920, 1080), 128, 0.01),
}

_ENGINE_ALIASES = {
    "CYCLES": "CYCLES",
    "EEVEE": "BLENDER_EEVEE",
    "BLENDER_EEVEE": "BLENDER_EEVEE",
    "BLENDER_EEVEE_NEXT": "BLENDER_EEVEE",
    "WORKBENCH": "BLENDER_WORKBENCH",
    "BLENDER_WORKBENCH": "BLENDER_WORKBENCH",
}

_GPU_BACKENDS = ("METAL", "OPTIX", "CUDA", "HIP", "ONEAPI")


def _try_set(obj, attr: str, value) -> bool:
    """Set ``obj.attr = value``; return False instead of raising on enum/attr drift."""
    try:
        setattr(obj, attr, value)
        return True
    except (AttributeError, TypeError, ValueError):
        return False


def _enable_cycles_gpu(device: str = "AUTO") -> dict:
    """Try GPU backends in order; enable only matching devices; report what stuck.

    ``compute_device_type`` is a dynamic enum whose ``enum_items`` introspection returns
    an empty list headless, so backends are *try-set* rather than introspected.
    """
    info = {"device": "CPU", "backend": "NONE", "devices": []}
    if device.upper() == "CPU":
        return info
    addon = bpy.context.preferences.addons.get("cycles")
    if addon is None:
        return info
    prefs = addon.preferences
    order = _GPU_BACKENDS
    if device.upper() in _GPU_BACKENDS:
        order = (device.upper(),) + tuple(b for b in _GPU_BACKENDS if b != device.upper())
    for backend in order:
        if not _try_set(prefs, "compute_device_type", backend):
            continue
        try:
            prefs.refresh_devices()  # REQUIRED: prefs.devices is empty before this
        except Exception:
            continue
        names = []
        for dev in prefs.devices:
            dev.use = dev.type == backend
            if dev.use:
                names.append(dev.name)
        if names and prefs.has_active_device():
            info.update(device="GPU", backend=backend, devices=names)
            return info
    _try_set(prefs, "compute_device_type", "NONE")
    return info


def configure_render_engine(scene=None, engine: str = "CYCLES", device: str = "AUTO",
                            quality: str = "review", transparent: bool = False,
                            resolution=None, samples=None) -> dict:
    """Configure the render engine from a quality tier (draft/review/final).

    CYCLES: GPU (Metal/OptiX/CUDA/HIP try-set + ``refresh_devices`` + ``has_active_device``
    guard) or CPU fallback, adaptive sampling, OIDN denoise (GPU denoise when on GPU),
    light tree, indirect clamp 10, bounce caps (8/4/4/8/2/8).
    BLENDER_EEVEE: ray tracing + shadows + ``taa_render_samples``.
    ``resolution=(w, h)`` / ``samples=n`` override the tier (test harness use only).
    Output defaults to 8-bit PNG (RGBA when ``transparent`` else RGB).
    """
    scene = _scene(scene)
    tier_key = (quality or "review").lower()
    if tier_key not in QUALITY_TIERS:
        raise ValueError(f"quality must be one of {list(QUALITY_TIERS)}; got {quality!r}")
    (res_x, res_y), tier_samples, adaptive = QUALITY_TIERS[tier_key]
    if resolution is not None:
        res_x, res_y = int(resolution[0]), int(resolution[1])
    n_samples = int(samples) if samples is not None else tier_samples

    eng = _ENGINE_ALIASES.get(engine.upper())
    if eng is None:
        raise ValueError(f"engine must be one of {sorted(set(_ENGINE_ALIASES))}; got {engine!r}")
    scene.render.engine = eng

    r = scene.render
    r.resolution_x, r.resolution_y = res_x, res_y
    r.resolution_percentage = 100
    r.pixel_aspect_x = r.pixel_aspect_y = 1.0
    r.film_transparent = bool(transparent)
    r.use_compositing = True
    img = r.image_settings
    if hasattr(img, "media_type"):
        _try_set(img, "media_type", "IMAGE")
    img.file_format = "PNG"
    img.color_mode = "RGBA" if transparent else "RGB"
    img.color_depth = "8"

    info = {
        "engine": eng, "quality": tier_key, "resolution": (res_x, res_y),
        "samples": n_samples, "transparent": bool(transparent), "device": "CPU",
        "backend": "NONE", "devices": [],
    }

    if eng == "CYCLES":
        cy = scene.cycles
        gpu = _enable_cycles_gpu(device)
        info.update(gpu)
        cy.device = "GPU" if gpu["device"] == "GPU" else "CPU"
        cy.samples = n_samples
        cy.use_adaptive_sampling = True
        cy.adaptive_threshold = adaptive
        cy.use_denoising = True
        _try_set(cy, "denoiser", "OPENIMAGEDENOISE")
        _try_set(cy, "denoising_input_passes", "RGB_ALBEDO_NORMAL")
        _try_set(cy, "denoising_use_gpu", gpu["device"] == "GPU")
        _try_set(cy, "use_light_tree", True)
        cy.sample_clamp_direct = 0.0
        cy.sample_clamp_indirect = 10.0
        cy.max_bounces = 8
        cy.diffuse_bounces = 4
        cy.glossy_bounces = 4
        cy.transmission_bounces = 8
        cy.volume_bounces = 2
        cy.transparent_max_bounces = 8
        info["denoiser"] = getattr(cy, "denoiser", None)
    elif eng == "BLENDER_EEVEE":
        ee = scene.eevee
        ee.taa_render_samples = n_samples
        _try_set(ee, "use_raytracing", True)
        _try_set(ee, "use_shadows", True)
        info["device"] = "GPU"
        info["backend"] = "EEVEE"
    return info


def configure_color_management(scene=None, view_transform: str = "AgX",
                               look: str = "AgX - Medium High Contrast",
                               exposure: float = 0.0, gamma: float = 1.0) -> dict:
    """Set sRGB display + view transform + look + exposure/gamma.

    ``look`` is a dynamic enum that depends on the view transform: under AgX a bare
    Filmic-style name (``'Medium High Contrast'``) is retried with the ``'AgX - '`` prefix;
    any look that the transform does not offer falls back to ``'None'`` (reported).
    """
    scene = _scene(scene)
    ds, vs = scene.display_settings, scene.view_settings
    _try_set(ds, "display_device", "sRGB")
    if not _try_set(vs, "view_transform", view_transform):
        raise ValueError(f"Unknown view_transform {view_transform!r} in this Blender build.")
    requested = look or "None"
    applied = None
    candidates = [requested]
    if view_transform == "AgX" and requested != "None" and not requested.startswith("AgX - "):
        candidates.append("AgX - " + requested)
    for cand in candidates:
        if _try_set(vs, "look", cand):
            applied = cand
            break
    if applied is None:
        vs.look = "None"
        applied = "None"
    vs.exposure = float(exposure)
    vs.gamma = float(gamma)
    _try_set(vs, "use_curve_mapping", False)
    return {
        "display_device": ds.display_device,
        "view_transform": vs.view_transform,
        "look": vs.look,
        "look_requested": requested,
        "look_fallback": applied != requested,
        "exposure": vs.exposure,
        "gamma": vs.gamma,
    }


# ---------------------------------------------------------------------------
# 4. Nodes, materials, compositor, geometry nodes, slotted actions
# ---------------------------------------------------------------------------

def _ensure_node_tree(idblock):
    """Return ``idblock.node_tree``; only touch the deprecated ``use_nodes`` if it is None."""
    tree = idblock.node_tree
    if tree is None:
        # Datablocks created in 5.x always have a node_tree; this branch only runs for
        # legacy data loaded from old files. Silence the 6.0 deprecation just here.
        with _quiet_deprecations():
            idblock.use_nodes = True
        tree = idblock.node_tree
    if tree is None:
        raise RuntimeError(f"{idblock!r} has no node_tree and cannot be given one.")
    return tree


def ensure_material_nodes(mat):
    """Return the material's ShaderNodeTree without touching ``mat.use_nodes``."""
    return _ensure_node_tree(mat)


def ensure_world_nodes(world):
    """Return the world's ShaderNodeTree without touching ``world.use_nodes``."""
    return _ensure_node_tree(world)


def ensure_light_nodes(light):
    """Return the light's ShaderNodeTree without touching ``light.use_nodes``."""
    return _ensure_node_tree(light)


def _material_output(tree):
    outs = [n for n in tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial"]
    for n in outs:
        if n.is_active_output:
            return n
    if outs:
        return outs[0]
    out = tree.nodes.new("ShaderNodeOutputMaterial")
    out.location = (300, 0)
    return out


def get_bsdf(mat):
    """Return the material's Principled BSDF (the one wired to the output if several).

    Creates one and links it to the active Material Output if none exists.
    """
    tree = ensure_material_nodes(mat)
    out = _material_output(tree)
    surf = out.inputs["Surface"]
    if surf.is_linked:
        src = surf.links[0].from_node
        if src.bl_idname == "ShaderNodeBsdfPrincipled":
            return src
    existing = [n for n in tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"]
    if existing:
        bsdf = existing[0]
    else:
        bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.location = (out.location.x - 300, out.location.y)
    if not surf.is_linked:
        tree.links.new(bsdf.outputs["BSDF"], surf)
    return bsdf


def _coerce_socket_value(sock, value):
    stype = sock.type
    if stype == "RGBA":
        return parse_color(value)
    if stype == "VECTOR" or (hasattr(sock.default_value, "__len__") and not isinstance(value, str)):
        if isinstance(value, (int, float)):
            n = len(sock.default_value)
            return tuple([float(value)] * n)
        return tuple(float(v) for v in value)
    if stype == "BOOLEAN":
        return bool(value)
    if stype == "INT":
        return int(value)
    if stype == "VALUE":
        return float(value)
    return value


def set_bsdf_input(bsdf, name: str, value):
    """Strictly set a Principled BSDF input by name (or identifier).

    Raises ``KeyError`` listing valid socket names on a typo, and ``ValueError`` when the
    socket exists but is unavailable (e.g. ``Subsurface IOR`` needs
    ``bsdf.subsurface_method = 'RANDOM_WALK_SKIN'`` first). Colors accept hex strings
    (sRGB -> linear) or 3/4-tuples (linear). Returns the socket.
    """
    match = None
    for sock in bsdf.inputs:  # iterate: inputs[name] skips unavailable sockets
        if sock.name == name or sock.identifier == name:
            if not sock.is_unavailable:
                match = sock
                break
            match = match or sock
    if match is None:
        valid = sorted({s.name for s in bsdf.inputs if not s.is_unavailable})
        raise KeyError(f"{bsdf.name}: no input {name!r}. Valid inputs: {valid}")
    if match.is_unavailable:
        if match.name == "Subsurface IOR":
            raise ValueError(
                "'Subsurface IOR' is unavailable with subsurface_method="
                f"{getattr(bsdf, 'subsurface_method', '?')!r}. Set "
                "bsdf.subsurface_method = 'RANDOM_WALK_SKIN' first, then set the input."
            )
        raise ValueError(f"{bsdf.name}: input {match.name!r} is unavailable in the current node mode.")
    if not hasattr(match, "default_value"):
        raise ValueError(f"{bsdf.name}: input {match.name!r} has no default_value (shader socket).")
    match.default_value = _coerce_socket_value(match, value)
    return match


def socket_by_id(node, identifier: str, is_output: bool = False):
    """Return a node socket by its unique ``identifier`` (falls back to a unique name).

    Use this instead of ``node.inputs['A']`` on nodes with duplicate display names
    (ShaderNodeMix, CompositorNodeColorBalance, Glare, Gabor...). Unavailable sockets are
    still returned when addressed by identifier. Raises ``KeyError`` listing identifiers.
    """
    socks = node.outputs if is_output else node.inputs
    for s in socks:
        if s.identifier == identifier:
            return s
    named = [s for s in socks if s.name == identifier and not s.is_unavailable]
    if len(named) == 1:
        return named[0]
    side = "output" if is_output else "input"
    ids = [f"{s.identifier}({s.name})" for s in socks]
    raise KeyError(f"{node.name}: no {side} socket identifier {identifier!r}. Available: {ids}")


_MIX_SUFFIX = {"FLOAT": "Float", "VECTOR": "Vector", "RGBA": "Color", "ROTATION": "Rotation"}


def mix_socket(mix_node, role: str):
    """Return a ShaderNodeMix socket by identifier (``'Factor_Float'``, ``'A_Color'`` ...).

    ``role`` may be a full identifier or a short role (``'Factor'``, ``'A'``, ``'B'``,
    ``'Result'``) resolved against ``mix_node.data_type``.
    """
    if "_" not in role:
        suffix = _MIX_SUFFIX.get(mix_node.data_type, "Color")
        if role == "Factor":
            vec_nonuniform = (mix_node.data_type == "VECTOR"
                              and getattr(mix_node, "factor_mode", "UNIFORM") == "NON_UNIFORM")
            role = "Factor_Vector" if vec_nonuniform else "Factor_Float"
        else:
            role = f"{role}_{suffix}"
    return socket_by_id(mix_node, role, is_output=role.startswith("Result"))


def new_mix_node(tree, data_type: str = "RGBA", blend_type: str = "MIX", factor: float = 0.5,
                 clamp_result: bool = False, location=(0, 0)):
    """Create a ShaderNodeMix and ALWAYS set its Factor explicitly (default is 1.0!)."""
    node = tree.nodes.new("ShaderNodeMix")
    node.data_type = data_type
    if data_type == "RGBA":
        node.blend_type = blend_type
        node.clamp_result = clamp_result
    node.location = location
    mix_socket(node, "Factor").default_value = (
        (factor,) * 3 if mix_socket(node, "Factor").identifier == "Factor_Vector" else float(factor)
    )
    return node


def _gn_input_items(group):
    return [it for it in group.interface.items_tree
            if getattr(it, "item_type", "SOCKET") == "SOCKET" and it.in_out == "INPUT"]


def set_gn_input(mod, socket_name: str, value):
    """Set a Geometry Nodes modifier input by interface name or identifier.

    Blender 5.3 removed IDProperty access (``mod['Socket_2']``); this writes
    ``getattr(mod.properties.inputs, identifier).value``. Colors accept hex strings.
    Raises ``KeyError`` listing valid input names.
    """
    group = mod.node_group
    if group is None:
        raise ValueError(f"Modifier {mod.name!r} has no node_group assigned.")
    items = _gn_input_items(group)
    item = next((it for it in items if it.identifier == socket_name), None)
    if item is None:
        item = next((it for it in items if it.name == socket_name), None)
    if item is None:
        raise KeyError(f"{group.name}: no input {socket_name!r}. Valid: {[it.name for it in items]}")
    if getattr(item, "socket_type", "") == "NodeSocketColor":
        value = parse_color(value)
    elif getattr(item, "socket_type", "") in ("NodeSocketVector",) and not isinstance(value, (int, float)):
        value = tuple(float(v) for v in value)
    props = getattr(mod, "properties", None)
    if props is not None and hasattr(props, "inputs"):
        getattr(props.inputs, item.identifier).value = value
    else:  # Blender 5.0-5.2 IDProperty API
        mod[item.identifier] = value
    return item


def get_or_create_compositor_tree(scene=None, name: str = "BlenduhPost"):
    """Return ``(tree, group_input, group_output)`` for a fresh compositor effect.

    Blender 5.3+: zero-warning ``scene.compositor_effects.new(name)``; any existing effect
    and node group called ``name`` are removed first (idempotent reruns, no ``.001``).
    Blender 5.0-5.2: ``scene.compositing_node_group`` (deprecation silenced).
    The tree gets ``Image`` color input/output sockets with a pass-through link that
    callers re-route through their nodes.
    """
    scene = _scene(scene)
    scene.render.use_compositing = True
    has_effects = hasattr(scene, "compositor_effects")
    if has_effects:
        for eff in list(scene.compositor_effects):
            if eff.name == name or (eff.node_group is not None and eff.node_group.name == name):
                scene.compositor_effects.remove(eff)
    old = bpy.data.node_groups.get(name)
    if old is not None:
        bpy.data.node_groups.remove(old)

    tree = bpy.data.node_groups.new(name, "CompositorNodeTree")
    tree.interface.new_socket(name="Image", in_out="INPUT", socket_type="NodeSocketColor")
    tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    gin = tree.nodes.new("NodeGroupInput")
    gin.location = (-400, 0)
    gout = tree.nodes.new("NodeGroupOutput")
    gout.location = (400, 0)
    tree.links.new(gin.outputs["Image"], gout.inputs["Image"])

    if has_effects:
        eff = scene.compositor_effects.new(name)
        eff.node_group = tree
        eff.enable_for_render = True
        _try_set(eff, "enable_for_preview", True)
    else:  # Blender 5.0-5.2
        with _quiet_deprecations():
            scene.compositing_node_group = tree
    return tree, gin, gout


def get_or_create_channelbag(datablock, action_name: str | None = None):
    """Return the slotted-action ActionChannelbag that animates ``datablock``.

    Reuses the datablock's current action (or ``action_name`` / a new
    ``'<name>Action'``), finds-or-creates a slot for this ID type, ALWAYS binds
    ``anim_data.action_slot = slot`` (otherwise the object silently does not animate),
    and ensures the single layer / keyframe strip via
    ``bpy_extras.anim_utils.action_ensure_channelbag_for_slot``. Works for objects,
    object data (camera/light/mesh) and node trees (``mat.node_tree``).
    """
    from bpy_extras import anim_utils

    ad = datablock.animation_data or datablock.animation_data_create()
    action = None
    if action_name:
        action = bpy.data.actions.get(action_name) or bpy.data.actions.new(action_name)
    elif ad.action is not None:
        action = ad.action
    else:
        base = f"{datablock.name}Action"
        action = bpy.data.actions.get(base) or bpy.data.actions.new(base)
    if ad.action != action:
        ad.action = action

    id_type = datablock.id_type
    slot = ad.action_slot
    if slot is not None and (slot not in list(action.slots) or slot.target_id_type not in (id_type, "UNSPECIFIED")):
        slot = None
    if slot is None:
        want = datablock.name
        for s in action.slots:
            if s.target_id_type in (id_type, "UNSPECIFIED") and s.name_display == want:
                slot = s
                break
    if slot is None:
        slot = action.slots.new(id_type=id_type, name=datablock.name)
    if ad.action_slot != slot:
        ad.action_slot = slot
    return anim_utils.action_ensure_channelbag_for_slot(action, slot)


# ---------------------------------------------------------------------------
# Mesh shading, transforms, bounds
# ---------------------------------------------------------------------------

def set_smooth_shading(obj, auto_smooth_angle_deg: float | None = None,
                       weighted_normals: bool = False):
    """Smooth-shade a mesh with the 5.x data API (no ``use_auto_smooth``, no ops).

    ``auto_smooth_angle_deg`` marks edges sharper than the angle as sharp
    (``mesh.set_sharp_from_angle``). ``weighted_normals`` adds/reuses a WeightedNormal
    modifier (``keep_sharp=True``, ``use_face_influence=True``) at the end of the stack.
    """
    if obj.type != "MESH":
        raise TypeError(f"set_smooth_shading needs a MESH object, got {obj.type} ({obj.name}).")
    mesh = obj.data
    mesh.shade_smooth()
    if auto_smooth_angle_deg is not None:
        mesh.set_sharp_from_angle(angle=math.radians(float(auto_smooth_angle_deg)))
    if weighted_normals:
        mod = next((m for m in obj.modifiers if m.type == "WEIGHTED_NORMAL"), None)
        if mod is None:
            mod = obj.modifiers.new("WeightedNormal", "WEIGHTED_NORMAL")
        mod.keep_sharp = True
        mod.use_face_influence = True
        mod.mode = "FACE_AREA"
    mesh.update()
    return obj


def apply_scale(obj):
    """Apply object scale only (location/rotation untouched), safe headless.

    Uses ``transform_apply(location=False, rotation=False, scale=True,
    isolate_users=True)`` inside ``temp_override`` so multi-user meshes are made single-user
    instead of failing, and origins stay where they are. No-op when scale is (1, 1, 1).
    """
    if all(abs(s - 1.0) < 1e-9 for s in obj.scale):
        return obj
    ctx = bpy.context
    view_layer = ctx.view_layer
    prev_active = view_layer.objects.active
    prev_sel = [o for o in view_layer.objects if o.select_get()]
    try:
        for o in prev_sel:
            o.select_set(False)
        obj.select_set(True)
        view_layer.objects.active = obj
        with ctx.temp_override(active_object=obj, object=obj, selected_objects=[obj],
                               selected_editable_objects=[obj]):
            bpy.ops.object.transform_apply(location=False, rotation=False, scale=True,
                                           isolate_users=True)
    finally:
        obj.select_set(False)
        for o in prev_sel:
            if o.name in view_layer.objects:
                o.select_set(True)
        if prev_active is not None and prev_active.name in view_layer.objects:
            view_layer.objects.active = prev_active
    return obj


_MESHABLE = {"MESH", "CURVE", "SURFACE", "FONT", "META"}


def evaluated_world_bounds(objs, depsgraph=None):
    """Exact world-space AABB ``(min Vector, max Vector)`` of evaluated geometry.

    Uses evaluated mesh vertices (modifiers, geometry nodes, curve bevels included)
    transformed by the evaluated world matrix; falls back to ``bound_box`` corners for
    empties / lights / cameras / geometry without vertices.
    """
    if not isinstance(objs, (list, tuple, set)):
        objs = [objs]
    objs = [o for o in objs if o is not None]
    if not objs:
        raise ValueError("evaluated_world_bounds: no objects given.")
    dg = depsgraph or bpy.context.evaluated_depsgraph_get()
    mins, maxs = [], []
    for obj in objs:
        ob = obj.evaluated_get(dg)
        mw = np.array(ob.matrix_world, dtype=np.float64)
        pts = None
        if ob.type in _MESHABLE:
            mesh = None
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
            pts = np.array([tuple(c) for c in ob.bound_box], dtype=np.float64)
        world = pts @ mw[:3, :3].T + mw[:3, 3]
        mins.append(world.min(axis=0))
        maxs.append(world.max(axis=0))
    lo = np.min(mins, axis=0)
    hi = np.max(maxs, axis=0)
    return Vector(lo.tolist()), Vector(hi.tolist())


# ---------------------------------------------------------------------------
# Color
# ---------------------------------------------------------------------------

def srgb_to_linear(c: float) -> float:
    """sRGB-encoded [0, 1] component -> linear Rec.709 (IEC 61966-2-1)."""
    c = float(c)
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def linear_to_srgb(c: float) -> float:
    """Linear Rec.709 component -> sRGB-encoded [0, 1]."""
    c = max(0.0, float(c))
    if c <= 0.0031308:
        return c * 12.92
    return 1.055 * (c ** (1.0 / 2.4)) - 0.055


def parse_color(color) -> tuple[float, float, float, float]:
    """Return linear RGBA from ``'#rgb'``/``'#rrggbb'``/``'#rrggbbaa'`` (sRGB hex) or a
    3/4-tuple of linear floats. Alpha is never gamma-converted.
    """
    if isinstance(color, str):
        h = color.strip().lstrip("#")
        if len(h) == 3:
            h = "".join(ch * 2 for ch in h)
        if len(h) not in (6, 8) or any(ch not in "0123456789abcdefABCDEF" for ch in h):
            raise ValueError(f"parse_color: invalid hex color {color!r} (want #rgb, #rrggbb, #rrggbbaa)")
        vals = [int(h[i:i + 2], 16) / 255.0 for i in range(0, len(h), 2)]
        rgb = tuple(srgb_to_linear(v) for v in vals[:3])
        a = vals[3] if len(vals) == 4 else 1.0
        return (rgb[0], rgb[1], rgb[2], a)
    try:
        vals = [float(v) for v in color]
    except TypeError:
        raise ValueError(f"parse_color: unsupported color {color!r}") from None
    if len(vals) == 3:
        return (vals[0], vals[1], vals[2], 1.0)
    if len(vals) == 4:
        return (vals[0], vals[1], vals[2], vals[3])
    raise ValueError(f"parse_color: expected 3 or 4 components, got {len(vals)} in {color!r}")


# ---------------------------------------------------------------------------
# 5. Verdicts & visual proof token
# ---------------------------------------------------------------------------

def make_verdict(fails=None, warns=None, stats=None) -> dict:
    """Build the shared audit verdict ``{ok, fails, warns, stats}``."""
    fails = list(fails or [])
    warns = list(warns or [])
    return {"ok": len(fails) == 0, "fails": fails, "warns": warns, "stats": dict(stats or {})}


def merge_verdicts(parts: dict) -> dict:
    """Merge named verdicts; each issue gets a ``section`` key, stats nest by section."""
    fails, warns, stats = [], [], {}
    for section, v in parts.items():
        if not v:
            continue
        for f in v.get("fails", []):
            fails.append({"section": section, **f})
        for w in v.get("warns", []):
            warns.append({"section": section, **w})
        stats[section] = v.get("stats", {})
    return make_verdict(fails, warns, stats)


def _fmt_num(v):
    if isinstance(v, float):
        return f"{v:.4g}"
    return str(v)


def _issue_line(level: str, item: dict, width: int = 120) -> str:
    code = str(item.get("code", "UNKNOWN"))
    msg = item.get("message") or item.get("msg")
    if not msg:
        bits = []
        if "value" in item:
            bits.append(_fmt_num(item["value"]))
        if "limit" in item:
            bits.append(f"(limit {_fmt_num(item['limit'])})")
        msg = " ".join(bits)
    obj = item.get("object")
    body = f"{obj}: {msg}" if obj else str(msg)
    line = f"  {level} {code:<18} {body}"
    fix = item.get("fix")
    if fix:
        line = f"{line:<70} -> {fix}"
    if len(line) > width:
        line = line[:width - 3] + "..."
    return line


def format_verdict_block(title: str, verdict: dict, sheet_path=None, token=None,
                         out_dir=None, max_lines: int = 15) -> str:
    """Compact (<= 15 lines) stdout verdict block for review()/deliver().

    The view token is NEVER echoed: it is burned into the sheet so the agent must open the
    image to read it. Passing ``token`` only switches the NEXT hint to the accept flow.
    """
    fails = verdict.get("fails", [])
    warns = verdict.get("warns", [])
    head = f"BLENDUH {title}"
    if out_dir:
        head += f" {out_dir}"
    head += f"   {len(fails)} FAIL  {len(warns)} WARN"
    if sheet_path:
        head += f"   sheet: {sheet_path}"
    if not fails and not warns:
        head += "   OK"

    tail = []
    if sheet_path and token:
        tail.append(f"NEXT: open {sheet_path}, read the 3-char token in the corner, then run:")
        tail.append(f"      blender_cli.py accept {out_dir or '<out_dir>'} <TOKEN> "
                    "--defects \"1. ...; 2. ...; 3. ...\"")
    elif sheet_path:
        tail.append(f"NEXT: open {sheet_path} and inspect it before iterating.")

    budget = max(1, max_lines - 1 - len(tail))
    issues = [("FAIL", f) for f in fails] + [("WARN", w) for w in warns]
    body = [_issue_line(lvl, it) for lvl, it in issues]
    if len(body) > budget:
        hidden = len(body) - (budget - 1)
        body = body[:budget - 1] + [f"  ... +{hidden} more (see report.json)"]
    return "\n".join([head] + body + tail)


# Proof-token glyphs: every pair is distinct in the 5x7 font at a glance. Excluded because
# they read as each other in a small bitmap: 0/O, 1/I, 5/S, 2/Z.
TOKEN_ALPHABET = "ABCDEFGHJKLMNPQRTUVWXY346789"


def generate_view_token(seed=None) -> str:
    """Return a 3-char proof token from ``TOKEN_ALPHABET`` (no 0/O/1/I/5/S/2/Z). Uses
    ``secrets`` unless seeded, so the global ``random.seed`` set by ``new_scene`` never
    makes tokens predictable."""
    if seed is None:
        return "".join(secrets.choice(TOKEN_ALPHABET) for _ in range(3))
    rng = random.Random(seed)
    return "".join(rng.choice(TOKEN_ALPHABET) for _ in range(3))


# ---------------------------------------------------------------------------
# Pure-numpy RGBA canvas: PNG I/O
# ---------------------------------------------------------------------------

def load_image_rgba_u8(path) -> np.ndarray:
    """Load an image file as top-down ``(H, W, 4)`` uint8 (stored sRGB bytes, no view
    transform applied). The temporary image datablock is removed."""
    path = os.path.abspath(os.fspath(path))
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
    img = bpy.data.images.load(path, check_existing=False)
    try:
        w, h = img.size
        if w == 0 or h == 0:
            raise RuntimeError(f"Could not decode image {path}")
        if img.is_float:
            img.colorspace_settings.name = "Linear Rec.709"
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        arr = buf.reshape(h, w, 4)
        if img.is_float:  # linear float data (EXR/HDR) -> sRGB bytes for display
            rgb = np.clip(arr[..., :3], 0.0, None)
            arr = arr.copy()
            arr[..., :3] = np.where(rgb <= 0.0031308, rgb * 12.92,
                                    1.055 * np.power(rgb, 1.0 / 2.4) - 0.055)
        out = np.clip(np.rint(arr * 255.0), 0, 255).astype(np.uint8)
        return np.ascontiguousarray(out[::-1])
    finally:
        bpy.data.images.remove(img)


def _as_rgba_u8(arr) -> np.ndarray:
    a = np.asarray(arr)
    if a.dtype != np.uint8:
        if np.issubdtype(a.dtype, np.floating):
            a = np.clip(np.rint(a * 255.0), 0, 255).astype(np.uint8)
        else:
            a = np.clip(a, 0, 255).astype(np.uint8)
    if a.ndim == 2:
        a = np.repeat(a[..., None], 3, axis=2)
    if a.shape[2] == 3:
        a = np.concatenate([a, np.full(a.shape[:2] + (1,), 255, np.uint8)], axis=2)
    if a.ndim != 3 or a.shape[2] != 4:
        raise ValueError(f"expected (H, W[, 3|4]) image, got shape {a.shape}")
    return a


def save_rgba_u8_png(arr_u8, path) -> str:
    """Write a top-down uint8 RGBA/RGB array to PNG byte-exactly (no view transform).

    Flips to Blender's bottom-up row order, writes a float32 buffer into a temporary
    byte image tagged ``sRGB``, and saves with ``filepath_raw`` + ``img.save()``
    (never ``save_render``, which would apply AgX a second time). Returns the path.
    """
    a = _as_rgba_u8(arr_u8)
    h, w = a.shape[:2]
    path = os.path.abspath(os.fspath(path))
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    img = bpy.data.images.new("_blenduh_tmp_png", width=w, height=h, alpha=True, float_buffer=False)
    try:
        img.colorspace_settings.name = "sRGB"
        _try_set(img, "alpha_mode", "STRAIGHT")
        flat = (a[::-1].astype(np.float32) / 255.0).ravel()
        img.pixels.foreach_set(flat)
        img.filepath_raw = path
        img.file_format = "PNG"
        img.save()
    finally:
        bpy.data.images.remove(img)
    return path


# ---------------------------------------------------------------------------
# Pure-numpy RGBA canvas: drawing
# ---------------------------------------------------------------------------

def draw_rect_u8(canvas: np.ndarray, x: int, y: int, w: int, h: int, color) -> np.ndarray:
    """Fill (alpha-blend if color alpha < 255) a rectangle on a top-down RGBA canvas."""
    H, W = canvas.shape[:2]
    x0, y0 = max(0, int(x)), max(0, int(y))
    x1, y1 = min(W, int(x) + int(w)), min(H, int(y) + int(h))
    if x1 <= x0 or y1 <= y0:
        return canvas
    col = tuple(int(c) for c in color) + ((255,) if len(color) == 3 else ())
    a = col[3] / 255.0
    region = canvas[y0:y1, x0:x1]
    if a >= 1.0:
        region[..., :3] = col[:3]
        region[..., 3] = 255
    elif a > 0.0:
        src = np.array(col[:3], dtype=np.float32)
        region[..., :3] = np.rint(region[..., :3] * (1.0 - a) + src * a).astype(np.uint8)
        region[..., 3] = np.maximum(region[..., 3], col[3])
    return canvas


# 5x7 bitmap font: 7 rows of 5 bits ('#' = on). Lowercase input maps to uppercase.
_FONT_SRC = {
    "A": (".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "B": ("####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."),
    "C": (".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."),
    "D": ("####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."),
    "E": ("#####", "#....", "#....", "####.", "#....", "#....", "#####"),
    "F": ("#####", "#....", "#....", "####.", "#....", "#....", "#...."),
    "G": (".###.", "#...#", "#....", "#.###", "#...#", "#...#", ".####"),
    "H": ("#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "I": (".###.", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."),
    "J": ("..###", "...#.", "...#.", "...#.", "...#.", "#..#.", ".##.."),
    "K": ("#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"),
    "L": ("#....", "#....", "#....", "#....", "#....", "#....", "#####"),
    "M": ("#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"),
    "N": ("#...#", "#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#"),
    "O": (".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
    "P": ("####.", "#...#", "#...#", "####.", "#....", "#....", "#...."),
    "Q": (".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"),
    "R": ("####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"),
    "S": (".####", "#....", "#....", ".###.", "....#", "....#", "####."),
    "T": ("#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."),
    "U": ("#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
    "V": ("#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."),
    "W": ("#...#", "#...#", "#...#", "#.#.#", "#.#.#", "#.#.#", ".#.#."),
    "X": ("#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"),
    "Y": ("#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."),
    "Z": ("#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"),
    "0": (".###.", "#...#", "#..##", "#.#.#", "##..#", "#...#", ".###."),
    "1": ("..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."),
    "2": (".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#####"),
    "3": ("#####", "...#.", "..#..", "...#.", "....#", "#...#", ".###."),
    "4": ("...#.", "..##.", ".#.#.", "#..#.", "#####", "...#.", "...#."),
    "5": ("#####", "#....", "####.", "....#", "....#", "#...#", ".###."),
    "6": ("..##.", ".#...", "#....", "####.", "#...#", "#...#", ".###."),
    "7": ("#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."),
    "8": (".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."),
    "9": (".###.", "#...#", "#...#", ".####", "....#", "...#.", ".##.."),
    " ": (".....",) * 7,
    ".": (".....", ".....", ".....", ".....", ".....", ".##..", ".##.."),
    ",": (".....", ".....", ".....", ".....", ".##..", "..#..", ".#..."),
    ":": (".....", ".##..", ".##..", ".....", ".##..", ".##..", "....."),
    ";": (".....", ".##..", ".##..", ".....", ".##..", "..#..", ".#..."),
    "-": (".....", ".....", ".....", "#####", ".....", ".....", "....."),
    "_": (".....", ".....", ".....", ".....", ".....", ".....", "#####"),
    "/": (".....", "....#", "...#.", "..#..", ".#...", "#....", "....."),
    "\\": (".....", "#....", ".#...", "..#..", "...#.", "....#", "....."),
    "%": ("##...", "##..#", "...#.", "..#..", ".#...", "#..##", "...##"),
    "(": ("...#.", "..#..", ".#...", ".#...", ".#...", "..#..", "...#."),
    ")": (".#...", "..#..", "...#.", "...#.", "...#.", "..#..", ".#..."),
    "[": (".###.", ".#...", ".#...", ".#...", ".#...", ".#...", ".###."),
    "]": (".###.", "...#.", "...#.", "...#.", "...#.", "...#.", ".###."),
    "<": ("...#.", "..#..", ".#...", "#....", ".#...", "..#..", "...#."),
    ">": (".#...", "..#..", "...#.", "....#", "...#.", "..#..", ".#..."),
    "+": (".....", "..#..", "..#..", "#####", "..#..", "..#..", "....."),
    "=": (".....", ".....", "#####", ".....", "#####", ".....", "....."),
    "!": ("..#..", "..#..", "..#..", "..#..", "..#..", ".....", "..#.."),
    "?": (".###.", "#...#", "....#", "...#.", "..#..", ".....", "..#.."),
    "#": (".#.#.", ".#.#.", "#####", ".#.#.", "#####", ".#.#.", ".#.#."),
    "|": ("..#..", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."),
    "'": ("..#..", "..#..", ".#...", ".....", ".....", ".....", "....."),
    "\"": (".#.#.", ".#.#.", ".....", ".....", ".....", ".....", "....."),
    "*": (".....", "..#..", "#.#.#", ".###.", "#.#.#", "..#..", "....."),
    "&": (".##..", "#..#.", "#.#..", ".#...", "#.#.#", "#..#.", ".##.#"),
    "@": (".###.", "#...#", "#.###", "#.#.#", "#.###", "#....", ".###."),
    "~": (".....", ".....", ".#...", "#.#.#", "...#.", ".....", "....."),
    "^": ("..#..", ".#.#.", "#...#", ".....", ".....", ".....", "....."),
    "°": (".##..", "#..#.", "#..#.", ".##..", ".....", ".....", "....."),
}
_GLYPH_W, _GLYPH_H = 5, 7
_FONT = {ch: np.array([[c == "#" for c in row] for row in rows], dtype=bool)
         for ch, rows in _FONT_SRC.items()}


def text_size(text: str, scale: int = 2) -> tuple[int, int]:
    """Pixel ``(w, h)`` of ``text`` (multi-line aware) in the 5x7 font at ``scale``."""
    lines = str(text).split("\n")
    cols = max((len(line) for line in lines), default=0)
    adv = (_GLYPH_W + 1) * scale
    w = max(0, cols * adv - scale)
    h = len(lines) * (_GLYPH_H + 2) * scale - 2 * scale
    return w, h


def draw_text_u8(canvas: np.ndarray, text: str, x: int, y: int, color=(255, 255, 255, 255),
                 scale: int = 2, bg=(0, 0, 0, 195), pad: int = 4) -> tuple[int, int, int, int]:
    """Stamp ``text`` with the built-in 5x7 bitmap font onto a top-down RGBA canvas.

    ``(x, y)`` is the top-left of the text (the optional ``bg`` pill extends ``pad`` px
    around it). Unknown characters render as ``?``. Returns the pill box ``(x, y, w, h)``.
    """
    scale = max(1, int(scale))
    tw, th = text_size(text, scale)
    if bg is not None:
        draw_rect_u8(canvas, x - pad, y - pad, tw + 2 * pad, th + 2 * pad, bg)
    H, W = canvas.shape[:2]
    col = tuple(int(c) for c in color) + ((255,) if len(color) == 3 else ())
    a = col[3] / 255.0
    src = np.array(col[:3], dtype=np.float32)
    adv = (_GLYPH_W + 1) * scale
    line_h = (_GLYPH_H + 2) * scale
    for li, line in enumerate(str(text).split("\n")):
        for ci, ch in enumerate(line):
            if ch == " ":
                continue
            g = _FONT.get(ch)
            if g is None:
                g = _FONT.get(ch.upper(), _FONT["?"])
            mask = np.kron(g, np.ones((scale, scale), dtype=bool))
            gx, gy = int(x) + ci * adv, int(y) + li * line_h
            x0, y0 = max(0, gx), max(0, gy)
            x1, y1 = min(W, gx + mask.shape[1]), min(H, gy + mask.shape[0])
            if x1 <= x0 or y1 <= y0:
                continue
            m = mask[y0 - gy:y1 - gy, x0 - gx:x1 - gx]
            region = canvas[y0:y1, x0:x1]
            if a >= 1.0:
                region[m, :3] = col[:3]
            else:
                region[m, :3] = np.rint(region[m, :3] * (1 - a) + src * a).astype(np.uint8)
            region[m, 3] = np.maximum(region[m, 3], col[3])
    return (int(x) - pad, int(y) - pad, tw + 2 * pad, th + 2 * pad)


# ---------------------------------------------------------------------------
# Pure-numpy RGBA canvas: resize & layout
# ---------------------------------------------------------------------------

def _resample_matrix(src: int, dst: int) -> np.ndarray:
    """(dst, src) weights: area-average (box) when shrinking, bilinear when enlarging."""
    if dst == src:
        return np.eye(src, dtype=np.float32)
    if dst < src:
        s = src / dst
        a = np.arange(dst, dtype=np.float64)[:, None] * s
        b = a + s
        j = np.arange(src, dtype=np.float64)[None, :]
        wts = np.clip(np.minimum(b, j + 1) - np.maximum(a, j), 0.0, None) / s
        return wts.astype(np.float32)
    pos = (np.arange(dst, dtype=np.float64) + 0.5) * (src / dst) - 0.5
    pos = np.clip(pos, 0, src - 1)
    i0 = np.floor(pos).astype(int)
    i1 = np.minimum(i0 + 1, src - 1)
    f = pos - i0
    wts = np.zeros((dst, src), dtype=np.float64)
    rows = np.arange(dst)
    np.add.at(wts, (rows, i0), 1.0 - f)
    np.add.at(wts, (rows, i1), f)
    return wts.astype(np.float32)


def resize_rgba_u8(arr: np.ndarray, new_w: int, new_h: int) -> np.ndarray:
    """Resize a top-down RGBA uint8 image (box filter down, bilinear up)."""
    a = _as_rgba_u8(arr)
    h, w = a.shape[:2]
    new_w, new_h = max(1, int(new_w)), max(1, int(new_h))
    if (w, h) == (new_w, new_h):
        return a.copy()
    wy = _resample_matrix(h, new_h)
    wx = _resample_matrix(w, new_w)
    f = a.astype(np.float32)
    tmp = np.tensordot(wy, f, axes=([1], [0]))          # (new_h, w, 4)
    out = np.tensordot(tmp, wx, axes=([1], [1]))         # (new_h, 4, new_w)
    out = np.transpose(out, (0, 2, 1))
    return np.clip(np.rint(out), 0, 255).astype(np.uint8)


def fit_rgba_u8(arr, box_w: int, box_h: int, bg=(22, 22, 26, 255)) -> np.ndarray:
    """Letterbox-fit an image into ``(box_w, box_h)`` preserving aspect ratio."""
    out = np.empty((box_h, box_w, 4), dtype=np.uint8)
    out[:] = bg
    if arr is None:
        return out
    a = _as_rgba_u8(arr)
    h, w = a.shape[:2]
    s = min(box_w / w, box_h / h)
    nw, nh = max(1, round(w * s)), max(1, round(h * s))
    r = resize_rgba_u8(a, nw, nh)
    ox, oy = (box_w - nw) // 2, (box_h - nh) // 2
    out[oy:oy + nh, ox:ox + nw] = r
    return out


_GUTTER = 4
_BG = (22, 22, 26, 255)
_LABEL_BG = (15, 15, 20, 200)
_TOKEN_FG = (255, 214, 10, 255)
_TOKEN_BG = (0, 0, 0, 235)


def _draw_token(canvas: np.ndarray, token: str, scale: int) -> None:
    tw, th = text_size(token, scale)
    pad = max(4, scale * 2)
    H, W = canvas.shape[:2]
    x = W - tw - pad - max(6, scale * 2)
    y = H - th - pad - max(6, scale * 2)
    draw_rect_u8(canvas, x - pad - 2, y - pad - 2, tw + 2 * pad + 4, th + 2 * pad + 4, (255, 214, 10, 255))
    draw_text_u8(canvas, token, x, y, color=_TOKEN_FG, scale=scale, bg=_TOKEN_BG, pad=pad)


def compose_grid(tiles, cols: int, tile_size=None, labels=None, token=None, header=None) -> np.ndarray:
    """Compose tiles into a labeled grid with 4 px gutters.

    ``tiles``: list of RGBA/RGB uint8 arrays (``None`` = empty slot). ``tile_size``
    ``(w, h)`` defaults to the first tile's size; tiles are letterbox-fitted. Optional
    per-tile ``labels`` (top-left pills), a ``header`` bar, and a high-contrast ``token``
    burned into the bottom-right corner.
    """
    tiles = list(tiles)
    if not tiles:
        raise ValueError("compose_grid: no tiles")
    cols = max(1, int(cols))
    rows = math.ceil(len(tiles) / cols)
    if tile_size is None:
        first = next((t for t in tiles if t is not None), None)
        if first is None:
            raise ValueError("compose_grid: tile_size required when all tiles are None")
        tile_size = (first.shape[1], first.shape[0])
    tw, th = int(tile_size[0]), int(tile_size[1])
    scale = max(2, th // 240)
    header_h = (text_size("X", scale)[1] + 4 * scale + 4) if header else 0
    W = cols * tw + (cols + 1) * _GUTTER
    H = header_h + rows * th + (rows + 1) * _GUTTER
    canvas = np.empty((H, W, 4), dtype=np.uint8)
    canvas[:] = _BG
    if header:
        draw_text_u8(canvas, str(header), _GUTTER + 2 * scale, 2 * scale + 2, scale=scale, bg=None)
    for i, t in enumerate(tiles):
        r, c = divmod(i, cols)
        x = _GUTTER + c * (tw + _GUTTER)
        y = header_h + _GUTTER + r * (th + _GUTTER)
        canvas[y:y + th, x:x + tw] = fit_rgba_u8(t, tw, th)
        if labels and i < len(labels) and labels[i]:
            p = max(3, scale * 2)
            draw_text_u8(canvas, str(labels[i]), x + p + 4, y + p + 4, scale=scale, bg=_LABEL_BG, pad=p)
    if token:
        _draw_token(canvas, str(token), max(3, scale + 2))
    return canvas


def compose_review_sheet(hero, clay, detail, overview, token=None, verdict_summary=None,
                         hero_height: int | None = None) -> np.ndarray:
    """Asymmetric 4-panel look-dev sheet.

    Large HERO on the left (~3/4 width); CLAY, DETAIL 100% and OVERVIEW stacked in a
    right column at the hero's aspect ratio; footer strip with an optional verdict summary
    and the high-contrast 3-char view token in the bottom-right corner.
    """
    ref = next((t for t in (hero, clay, detail, overview) if t is not None), None)
    if ref is None:
        raise ValueError("compose_review_sheet: all panels are None")
    aspect = ref.shape[1] / ref.shape[0] if hero is None else hero.shape[1] / hero.shape[0]
    hh = int(hero_height or min(1080, max(360, (hero if hero is not None else ref).shape[0])))
    hw = int(round(hh * aspect))
    sh = (hh - 2 * _GUTTER) // 3
    sw = int(round(sh * aspect))
    scale = max(2, hh // 270)
    footer_h = text_size("X", max(3, scale + 2))[1] + 4 * max(4, scale * 2) + 8
    W = _GUTTER + hw + _GUTTER + sw + _GUTTER
    H = _GUTTER + hh + _GUTTER + footer_h
    canvas = np.empty((H, W, 4), dtype=np.uint8)
    canvas[:] = _BG

    def _label(x, y, text, s):
        p = max(3, s * 2)
        draw_text_u8(canvas, text, x + p + 4, y + p + 4, scale=s, bg=_LABEL_BG, pad=p)

    x0, y0 = _GUTTER, _GUTTER
    canvas[y0:y0 + hh, x0:x0 + hw] = fit_rgba_u8(hero, hw, hh)
    _label(x0, y0, "HERO", scale)
    xs = x0 + hw + _GUTTER
    side_scale = max(2, scale - 1)
    for i, (tile, name) in enumerate(((clay, "CLAY"), (detail, "DETAIL 100%"), (overview, "OVERVIEW"))):
        ys = y0 + i * (sh + _GUTTER)
        canvas[ys:ys + sh, xs:xs + sw] = fit_rgba_u8(tile, sw, sh)
        _label(xs, ys, name, side_scale)

    fy = y0 + hh + _GUTTER
    if verdict_summary:
        text = str(verdict_summary).split("\n")[0]
        tok_scale = max(3, scale + 2)
        tok_w = (text_size(str(token), tok_scale)[0] + 4 * max(4, tok_scale * 2) + 24) if token else 0
        max_chars = max(8, (W - tok_w - _GUTTER - 16) // ((_GLYPH_W + 1) * scale))
        if len(text) > max_chars:
            text = text[:max_chars - 3] + "..."
        th = text_size(text, scale)[1]
        draw_text_u8(canvas, text, _GUTTER + 8, fy + (footer_h - th) // 2, scale=scale, bg=None)
    if token:
        _draw_token(canvas, str(token), max(3, scale + 2))
    return canvas
