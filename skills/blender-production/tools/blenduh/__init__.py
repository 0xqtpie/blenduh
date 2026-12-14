"""blenduh — production Blender 5.x toolkit: ``import blenduh as B``.

One flat verb surface over the verified ``_compat`` foundation and the nine tools:

* geometry    rounded_box, chamfered_cylinder, lathe, loft, extrude_profile, pipe,
              fuse_organic, array, boolean_cut, place, emboss_text, audit_geometry
* textures    build_pbr_pattern, add_imperfections, add_edge_wear_mask, ...
* materials   material, light_rig, backdrop, compositor_post, audit_materials,
              audit_lighting, render_calibration_sheet
* uv_inspect  analyze_uvs, smart_unwrap_and_pack, render_uv_diagnostic, rasterize_uv_layout
* camera      camera, frame, animate_camera, render, review, deliver
* motion      set_pivot, parent_at, key, key_with_overshoot, stagger_keys,
              make_armature_chain, analyze_motion, check_joint_integrity,
              check_ground_contact_and_clipping, render_motion_filmstrip, render_mp4
* graphics    decal_canvas, DecalCanvas, apply_decal
* environment pine_tree, tree_line, terrain_patch, scatter, mist_volume, PINE_DETAIL_LEVELS
* ingest      import_asset, inspect_asset, SUPPORTED_FORMATS (glb/gltf/obj/fbx/usd*/stl/ply/blend)

``B.hero`` is an alias of ``B.hero_objects``. ``B.api_sheet()`` prints the one-line-per-verb
cheat sheet generated from the code itself. Because the verb ``B.camera`` shadows the
``blenduh.camera`` submodule attribute, the tool modules are reachable as ``B.tools.<name>``.
A missing tool module is skipped; a broken one raises.
"""

from __future__ import annotations

import importlib
import importlib.util
from types import SimpleNamespace

from . import _api, _compat
from ._compat import *  # noqa: F401,F403 - flat ergonomic verb surface
from ._compat import __all__ as _compat_all

__version__ = "0.3.0"

TOOL_MODULES = ("geometry", "textures", "materials", "uv_inspect", "camera", "motion",
                "graphics", "environment", "ingest")

__all__ = list(_compat_all)
tools = SimpleNamespace(_compat=_compat)
_mod = None

for _name in TOOL_MODULES:
    if importlib.util.find_spec(f"{__name__}.{_name}") is None:
        continue
    _mod = importlib.import_module(f"{__name__}.{_name}")
    setattr(tools, _name, _mod)
    for _verb in getattr(_mod, "__all__", ()):
        if _verb in __all__ and globals()[_verb] is not getattr(_mod, _verb):
            raise ImportError(f"blenduh: verb {_verb!r} exported by two modules")
        globals()[_verb] = getattr(_mod, _verb)
        if _verb not in __all__:
            __all__.append(_verb)

for _alias, _target in _api.ALIASES.items():
    globals()[_alias] = globals()[_target]
    __all__.append(_alias)


def api_sheet(width: int = 150) -> str:
    """One line per exported verb: live signature + first docstring line (never drifts)."""
    sheet = _api.api_sheet(width=width)
    listed = {e["name"] for _t, entries in _api.collect_verbs() for e in entries}
    exported = set(__all__)
    if listed != exported:  # pragma: no cover - guards the generator itself
        raise RuntimeError(f"api_sheet drift: missing={sorted(exported - listed)} "
                           f"extra={sorted(listed - exported)}")
    return sheet


__all__.append("api_sheet")

if _compat.bpy is not None:
    _compat.check_blender_version()

del importlib, _name, _mod, _alias, _target
