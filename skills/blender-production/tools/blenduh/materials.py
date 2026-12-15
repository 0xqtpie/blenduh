"""blenduh.materials — Tool 3: calibrated OpenPBR materials, lighting rigs, backdrops,
compositor post and material / lighting audits (verified on Blender 5.3.1).

* ``MATERIAL_PRESETS`` — 21 measured, linear Rec.709 Principled BSDF presets
  (``physicallybased.info`` conductor F0 + F82 edge tint, opaque dielectric albedo kept in
  ``0.02-0.85``). Roughness is ALWAYS driven by metre-scaled procedural breakup (via
  ``blenduh.textures`` when available, else an inline two-octave noise network), so no
  preset ships as flat CG plastic.
* ``material`` / ``create_material`` — build or rebuild in place (no ``.001``), assign to
  one object or many.
* ``light_rig`` — 8 empirically calibrated rigs (studio softbox, dramatic rim, window,
  three ``MULTIPLE_SCATTERING`` skies, night practical, ``hdri`` image-based lighting from a
  file or a packed procedural studio) that scale with the subject.
* ``backdrop`` — seamless cyclorama sweep or thick beveled slabs with their top at z = 0.
* ``compositor_post`` — zero-warning ``scene.compositor_effects`` bloom / dispersion /
  vignette / grade stack.
* ``audit_materials`` / ``audit_lighting`` — shared verdict contract.
* ``render_calibration_sheet`` — shaderball grid for CI / preset verification.

5.3.1 rules honoured here: never ``sky_type='NISHITA'`` or ``.dust_density``; light linking
lives on the light *object* (``obj.light_linking``); native ``use_temperature`` /
``temperature``; ``use_nodes`` is never touched; every light gets a non-zero size.
"""

from __future__ import annotations

import math
import os
import tempfile
import time

import warnings

import numpy as np

# np.median lazily imports numpy.ma, whose import calls numpy.finfo. Blender runs with
# flush-to-zero enabled, so finfo emits a spurious "smallest subnormal ... is zero"
# UserWarning. Import it once here with only that message silenced.
with warnings.catch_warnings():
    warnings.filterwarnings("ignore", message="The value of the smallest subnormal",
                            category=UserWarning)
    import numpy.ma  # noqa: F401

from . import _compat as C

try:
    import bpy
    from mathutils import Vector
except ImportError:  # pragma: no cover - only outside Blender
    bpy = None
    Vector = None

__all__ = [
    "MATERIAL_PRESETS", "LIGHT_RIG_PRESETS", "BACKDROP_KINDS",
    "create_material", "material", "light_rig", "backdrop", "compositor_post",
    "audit_materials", "audit_lighting", "render_calibration_sheet",
]

# ---------------------------------------------------------------------------
# 1. Calibrated OpenPBR preset library (linear Rec.709)
# ---------------------------------------------------------------------------
# Each preset:
#   cls             metal | dielectric | glass | emissive
#   props           node enums applied BEFORE sockets (subsurface_method unlocks sockets)
#   inputs          Principled BSDF socket defaults (exact 5.3.1 names)
#   roughness_range (min, max) the procedural breakup maps onto
#   pattern         blenduh.textures.build_pbr_pattern() pattern name (or None)
#   bump            inline micro-bump strength (0 = none)
#   tangent         True -> radial ShaderNodeTangent for anisotropic brushing
#   scale_m         default feature size in metres for the procedural breakup

_MG = {"distribution": "MULTI_GGX"}

MATERIAL_PRESETS: dict[str, dict] = {
    "anodized_aluminum": {
        "cls": "metal", "props": _MG, "pattern": "anodized_grain", "scale_m": 0.05,
        "inputs": {"Base Color": (0.360, 0.390, 0.430), "Metallic": 1.0, "Roughness": 0.28,
                   "Specular Tint": (0.910, 0.936, 0.959), "Anisotropic": 0.25,
                   "Coat Weight": 0.15, "Coat Roughness": 0.25, "Coat IOR": 1.60},
        # bead-blasted satin: anodized_grain maps its mid (0.28) to a tight 0.24-0.33 band
        "roughness_range": (0.235, 0.325), "bump": 0.012, "tangent": True,
    },
    "brushed_steel": {
        "cls": "metal", "props": _MG, "pattern": "brushed_metal", "scale_m": 0.04,
        "inputs": {"Base Color": (0.669, 0.639, 0.598), "Metallic": 1.0, "Roughness": 0.24,
                   "Specular Tint": (0.789, 0.823, 0.870), "Anisotropic": 0.72},
        "roughness_range": (0.18, 0.32), "bump": 0.01, "tangent": True,
    },
    "aged_brass": {
        "cls": "metal", "props": _MG, "pattern": None, "scale_m": 0.06,
        "inputs": {"Base Color": (0.760, 0.610, 0.310), "Metallic": 1.0, "Roughness": 0.34,
                   "Specular Tint": (0.952, 0.979, 1.000), "Anisotropic": 0.30},
        "roughness_range": (0.24, 0.48), "bump": 0.02, "tangent": True,
    },
    "brushed_copper": {
        "cls": "metal", "props": _MG, "pattern": "brushed_metal", "scale_m": 0.04,
        "inputs": {"Base Color": (0.932, 0.623, 0.522), "Metallic": 1.0, "Roughness": 0.24,
                   "Specular Tint": (0.982, 0.947, 0.945), "Anisotropic": 0.70},
        "roughness_range": (0.18, 0.32), "bump": 0.01, "tangent": True,
    },
    "mirror_chrome": {
        "cls": "metal", "props": _MG, "pattern": None, "scale_m": 0.08,
        "inputs": {"Base Color": (0.654, 0.685, 0.701), "Metallic": 1.0, "Roughness": 0.03,
                   "Specular Tint": (0.688, 0.728, 0.798)},
        "roughness_range": (0.015, 0.05), "bump": 0.0,
    },
    "painted_metal": {  # semi-gloss enamel over steel: a coated dielectric, NOT 0.5 metallic
        "cls": "dielectric", "props": _MG, "pattern": None, "scale_m": 0.08,
        "inputs": {"Base Color": (0.100, 0.170, 0.260), "Metallic": 0.0, "Roughness": 0.36,
                   "IOR": 1.50, "Coat Weight": 0.35, "Coat Roughness": 0.18, "Coat IOR": 1.50},
        "roughness_range": (0.28, 0.46), "bump": 0.01,
    },
    "glazed_ceramic": {
        "cls": "dielectric", "props": _MG, "pattern": "ceramic_glaze", "scale_m": 0.08,
        "inputs": {"Base Color": (0.725, 0.718, 0.695), "Metallic": 0.0, "Roughness": 0.38,
                   "IOR": 1.50, "Diffuse Roughness": 0.20, "Coat Weight": 1.0,
                   "Coat Roughness": 0.06, "Coat IOR": 1.52},
        "roughness_range": (0.32, 0.45), "bump": 0.0,
    },
    "matte_plaster": {
        "cls": "dielectric", "props": _MG, "pattern": None, "scale_m": 0.10,
        "inputs": {"Base Color": (0.760, 0.742, 0.708), "Metallic": 0.0, "Roughness": 0.88,
                   "IOR": 1.50, "Diffuse Roughness": 0.75, "Specular IOR Level": 0.35,
                   "Sheen Weight": 0.12, "Sheen Roughness": 0.80, "Sheen Tint": (0.85, 0.84, 0.82)},
        "roughness_range": (0.82, 0.94), "bump": 0.04,
    },
    "concrete": {
        "cls": "dielectric", "props": _MG, "pattern": "concrete", "scale_m": 0.12,
        "inputs": {"Base Color": (0.460, 0.450, 0.430), "Metallic": 0.0, "Roughness": 0.82,
                   "IOR": 1.52, "Diffuse Roughness": 0.60, "Specular IOR Level": 0.40},
        "roughness_range": (0.70, 0.92), "bump": 0.08,
    },
    "weathered_stone": {
        "cls": "dielectric", "props": _MG, "pattern": "weathered_stone", "scale_m": 0.15,
        "inputs": {"Base Color": (0.360, 0.330, 0.290), "Metallic": 0.0, "Roughness": 0.72,
                   "IOR": 1.52, "Diffuse Roughness": 0.55, "Specular IOR Level": 0.45},
        "roughness_range": (0.58, 0.88), "bump": 0.10,
    },
    "walnut_wood": {
        "cls": "dielectric", "props": _MG, "pattern": "wood_grain", "scale_m": 0.08,
        "inputs": {"Base Color": (0.135, 0.072, 0.038), "Metallic": 0.0, "Roughness": 0.48,
                   "IOR": 1.50, "Diffuse Roughness": 0.25, "Coat Weight": 0.75,
                   "Coat Roughness": 0.14, "Coat IOR": 1.50, "Coat Tint": (1.0, 0.96, 0.88)},
        "roughness_range": (0.38, 0.62), "bump": 0.02,
    },
    "linen_fabric": {
        "cls": "dielectric", "props": _MG, "pattern": "woven_fabric", "scale_m": 0.01,
        "inputs": {"Base Color": (0.640, 0.595, 0.525), "Metallic": 0.0, "Roughness": 0.88,
                   "IOR": 1.48, "Diffuse Roughness": 0.65, "Specular IOR Level": 0.25,
                   "Sheen Weight": 0.55, "Sheen Roughness": 0.65, "Sheen Tint": (0.94, 0.91, 0.86)},
        "roughness_range": (0.82, 0.94), "bump": 0.05,
    },
    "plastic_matte": {
        "cls": "dielectric", "props": _MG, "pattern": None, "scale_m": 0.05,
        "inputs": {"Base Color": (0.180, 0.180, 0.190), "Metallic": 0.0, "Roughness": 0.62,
                   "IOR": 1.46, "Diffuse Roughness": 0.20, "Specular IOR Level": 0.50},
        "roughness_range": (0.52, 0.74), "bump": 0.015,
    },
    "plastic_gloss": {
        "cls": "dielectric", "props": _MG, "pattern": None, "scale_m": 0.05,
        "inputs": {"Base Color": (0.620, 0.080, 0.060), "Metallic": 0.0, "Roughness": 0.12,
                   "IOR": 1.49, "Specular IOR Level": 0.50},
        "roughness_range": (0.08, 0.18), "bump": 0.0,
    },
    "rubber_matte": {
        "cls": "dielectric", "props": _MG, "pattern": None, "scale_m": 0.03,
        "inputs": {"Base Color": (0.032, 0.032, 0.034), "Metallic": 0.0, "Roughness": 0.68,
                   "IOR": 1.52, "Diffuse Roughness": 0.35, "Specular IOR Level": 0.45,
                   "Sheen Weight": 0.15, "Sheen Roughness": 0.75, "Sheen Tint": (0.55, 0.55, 0.58)},
        "roughness_range": (0.58, 0.78), "bump": 0.02,
    },
    "rubber_translucent": {  # smoky platinum silicone (synth pads): random-walk SSS, closed meshes
        "cls": "dielectric", "props": {"distribution": "MULTI_GGX", "subsurface_method": "RANDOM_WALK"},
        "pattern": None, "scale_m": 0.03,
        "inputs": {"Base Color": (0.140, 0.150, 0.170), "Metallic": 0.0, "Roughness": 0.42,
                   "IOR": 1.41, "Subsurface Weight": 0.65, "Subsurface Radius": (1.0, 0.80, 0.60),
                   "Subsurface Scale": 0.008, "Subsurface Anisotropy": 0.20},
        "roughness_range": (0.34, 0.50), "bump": 0.01,
    },
    "obsidian_gloss": {
        "cls": "dielectric", "props": _MG, "pattern": None, "scale_m": 0.06,
        "inputs": {"Base Color": (0.028, 0.029, 0.032), "Metallic": 0.0, "Roughness": 0.06,
                   "IOR": 1.49, "Coat Weight": 0.60, "Coat Roughness": 0.02, "Coat IOR": 1.50},
        "roughness_range": (0.03, 0.12), "bump": 0.0,
    },
    # v2.0: Transmission 1.0 (v1.1's 0.96 left a 4% diffuse base that hazed backlit glazing milky).
    "clear_glass": {  # architectural glazing: thin wall, shadow rays pass (light pools outside)
        "cls": "glass", "props": _MG, "pattern": None, "scale_m": 0.05,
        "inputs": {"Base Color": (0.984, 0.995, 0.995), "Metallic": 0.0, "Roughness": 0.012,
                   "IOR": 1.48, "Transmission Weight": 1.0, "Thin Wall": True,
                   "Transmission Dispersion Scale": 0.35, "Transmission Dispersion Abbe Number": 58.6},
        "roughness_range": (0.008, 0.016), "bump": 0.0, "shadow_transparent": True,
    },
    "frosted_glass": {
        "cls": "glass", "props": _MG, "pattern": "frosted_glass", "scale_m": 0.02,
        "inputs": {"Base Color": (0.955, 0.975, 0.975), "Metallic": 0.0, "Roughness": 0.26,
                   "IOR": 1.52, "Transmission Weight": 1.0},
        "roughness_range": (0.20, 0.34), "bump": 0.0,
    },
    "emissive": {  # glass-enveloped emitter; temp_k / color / strength kwargs
        "cls": "emissive", "props": _MG, "pattern": None, "scale_m": 0.05,
        "inputs": {"Base Color": (0.050, 0.045, 0.040), "Metallic": 0.0, "Roughness": 0.18,
                   "IOR": 1.50, "Coat Weight": 0.80, "Coat Roughness": 0.05},
        "roughness_range": (0.14, 0.24), "bump": 0.0,
        "emission": {"temp_k": 3000.0, "strength": 2.5},
    },
    # v3.0: 75-85% unbroken #050507 glass (roughness 0.04-0.09) split by sparse, bold, recessed
    # tectonic fissures with a dark-crimson -> molten-orange ramp that stays orange-red under
    # AgX at the default strength 3.5 (v2.0's webby veins washed out pale yellow-white).
    "obsidian_magma": {  # jet-black volcanic glass, warped crimson -> orange molten fissures
        "cls": "emissive", "props": _MG, "pattern": "obsidian_magma", "scale_m": 0.18,
        "inputs": {"Base Color": (0.0015, 0.0015, 0.0021), "Metallic": 0.0, "Roughness": 0.06,
                   "IOR": 1.52, "Coat Weight": 0.9, "Coat Roughness": 0.02, "Coat IOR": 1.52},
        "roughness_range": (0.04, 0.09), "bump": 0.05, "albedo_floor": 0.0015,
        "emission": {"temp_k": 1400.0, "strength": 3.5, "cracks": True},
    },
}

# Internal (not part of the public preset list): neutral backdrop / set paper.
_BACKDROP_PRESET = {
    "cls": "dielectric", "props": _MG, "pattern": None, "scale_m": 0.25,
    "inputs": {"Base Color": (0.40, 0.40, 0.41), "Metallic": 0.0, "Roughness": 0.60,
               "IOR": 1.50, "Diffuse Roughness": 0.30, "Specular IOR Level": 0.40},
    "roughness_range": (0.52, 0.70), "bump": 0.0,
}

_FACTOR_SOCKETS_SKIP = {"IOR", "Coat IOR", "Thin Film IOR", "Emission Strength",
                        "Transmission Dispersion Abbe Number", "Subsurface Scale",
                        "Thin Film Thickness"}
_SPECIAL_KWARGS = {"temp_k", "strength", "roughness_range", "bump", "pattern", "use_textures",
                   "shadow_transparent"}


def _lum(rgb) -> float:
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def _clamp_albedo(rgba, lo: float = 0.02, hi: float = 0.85):
    """Scale an opaque-dielectric albedo (hue preserved) into luminance ``[lo, hi]``."""
    r, g, b = (max(0.0, min(1.0, float(c))) for c in rgba[:3])
    y = _lum((r, g, b))
    if y <= 1e-9:
        return (lo, lo, lo, 1.0)
    k = 1.0
    if y < lo:
        k = lo / y
    elif y > hi:
        k = hi / y
    r, g, b = (min(1.0, c * k) for c in (r, g, b))
    return (r, g, b, 1.0)


def _find_socket(bsdf, name: str):
    for s in bsdf.inputs:
        if s.name == name and not s.is_unavailable:
            return s
    return None


def _socket_lookup(bsdf, key: str):
    """Resolve a kwarg (``coat_weight`` / ``Coat Weight``) to a Principled input name."""
    want = key.replace("_", " ").strip().lower()
    for s in bsdf.inputs:
        if not s.is_unavailable and s.name.lower() == want and hasattr(s, "default_value"):
            return s.name
    return None


def _set_input(bsdf, name: str, value):
    """Set a Principled input with explicit physical clamping (sockets never clamp)."""
    sock = _find_socket(bsdf, name)
    if sock is None:
        return C.set_bsdf_input(bsdf, name, value)  # raises a helpful KeyError
    if sock.type == "VALUE" and name not in _FACTOR_SOCKETS_SKIP:
        lo = -1.0 if name == "Anisotropic" else (-0.9 if name == "Subsurface Anisotropy" else 0.0)
        hi = 0.9 if name == "Subsurface Anisotropy" else 1.0
        value = max(lo, min(hi, float(value)))
    elif name in ("IOR", "Coat IOR", "Thin Film IOR"):
        value = max(1.0, min(4.0, float(value)))
    elif name == "Emission Strength":
        value = max(0.0, float(value))
    elif name == "Subsurface Scale":
        value = max(1e-5, float(value))
    return C.set_bsdf_input(bsdf, name, value)


def _blackbody_rgb(temp_k: float):
    """Approximate luminance-normalised blackbody RGB (for viewport colour only)."""
    table = {1400: (3.2, 0.42, 0.0), 1900: (2.639, 0.614, 0.0), 2700: (1.935, 0.804, 0.192),
             3200: (1.679, 0.866, 0.326), 4000: (1.414, 0.924, 0.534), 5000: (1.213, 0.961, 0.762),
             6500: (1.043, 0.984, 1.035), 9000: (0.904, 0.994, 1.343), 12000: (0.826, 0.995, 1.566)}
    ks = sorted(table)
    k = min(max(float(temp_k), ks[0]), ks[-1])
    lo = max(x for x in ks if x <= k)
    hi = min(x for x in ks if x >= k)
    t = 0.0 if hi == lo else (k - lo) / (hi - lo)
    rgb = [a + (b - a) * t for a, b in zip(table[lo], table[hi])]
    m = max(rgb)
    return tuple(c / m for c in rgb)


# --- inline procedural fallbacks (used when blenduh.textures is not available) ---------

def _coords(tree, scale_m: float, loc=(-1200, 0)):
    tc = tree.nodes.new("ShaderNodeTexCoord")
    tc.location = loc
    mp = tree.nodes.new("ShaderNodeMapping")
    mp.location = (loc[0] + 200, loc[1])
    inv = 1.0 / max(1e-4, float(scale_m))
    mp.inputs["Scale"].default_value = (inv, inv, inv)
    tree.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    return mp.outputs["Vector"]


def _inline_roughness_breakup(mat, bsdf, rmin: float, rmax: float, scale_m: float,
                              bump: float = 0.0):
    """Two-octave metre-scaled noise -> Map Range -> Roughness (+ optional micro bump).

    Macro blotches (1x scale_m) + micro grain (9x finer) keep the roughness inside the
    material's physical ``[rmin, rmax]`` band: never a flat scalar.
    """
    tree = mat.node_tree
    vec = _coords(tree, scale_m)
    macro = tree.nodes.new("ShaderNodeTexNoise")
    macro.name = "Blenduh_RoughMacro"
    macro.location = (-700, 150)
    macro.inputs["Scale"].default_value = 1.0
    macro.inputs["Detail"].default_value = 6.0
    macro.inputs["Roughness"].default_value = 0.55
    micro = tree.nodes.new("ShaderNodeTexNoise")
    micro.name = "Blenduh_RoughMicro"
    micro.location = (-700, -150)
    micro.inputs["Scale"].default_value = 9.0
    micro.inputs["Detail"].default_value = 4.0
    micro.inputs["Roughness"].default_value = 0.6
    tree.links.new(vec, macro.inputs["Vector"])
    tree.links.new(vec, micro.inputs["Vector"])
    mix = tree.nodes.new("ShaderNodeMath")
    mix.operation = "MULTIPLY_ADD"
    mix.location = (-480, 100)
    tree.links.new(micro.outputs["Fac"], mix.inputs[0])
    mix.inputs[1].default_value = 0.35
    blend = tree.nodes.new("ShaderNodeMath")
    blend.operation = "MULTIPLY"
    blend.location = (-480, 260)
    tree.links.new(macro.outputs["Fac"], blend.inputs[0])
    blend.inputs[1].default_value = 0.65
    tree.links.new(blend.outputs[0], mix.inputs[2])
    mr = tree.nodes.new("ShaderNodeMapRange")
    mr.name = "Blenduh_RoughnessRange"
    mr.location = (-280, 100)
    mr.clamp = True
    mr.inputs["From Min"].default_value = 0.30
    mr.inputs["From Max"].default_value = 0.70
    mr.inputs["To Min"].default_value = float(rmin)
    mr.inputs["To Max"].default_value = float(rmax)
    tree.links.new(mix.outputs[0], mr.inputs["Value"])
    tree.links.new(mr.outputs["Result"], bsdf.inputs["Roughness"])
    if bump > 0.0 and not bsdf.inputs["Normal"].is_linked:
        bp = tree.nodes.new("ShaderNodeBump")
        bp.name = "Blenduh_MicroBump"
        bp.location = (-280, -200)
        bp.inputs["Strength"].default_value = float(bump)
        bp.inputs["Distance"].default_value = 0.0005
        tree.links.new(micro.outputs["Fac"], bp.inputs["Height"])
        tree.links.new(bp.outputs["Normal"], bsdf.inputs["Normal"])
    return mr


def _inline_magma_cracks(mat, bsdf, scale_m: float, strength: float, temp_k: float):
    tree = mat.node_tree
    vec = _coords(tree, scale_m, loc=(-1200, -500))
    vor = tree.nodes.new("ShaderNodeTexVoronoi")
    vor.name = "Blenduh_MagmaCracks"
    vor.feature = "DISTANCE_TO_EDGE"
    vor.location = (-700, -500)
    vor.inputs["Scale"].default_value = 1.0
    tree.links.new(vec, vor.inputs["Vector"])
    mr = tree.nodes.new("ShaderNodeMapRange")
    mr.location = (-480, -500)
    mr.clamp = True
    mr.interpolation_type = "SMOOTHSTEP"
    mr.inputs["From Min"].default_value = 0.0
    mr.inputs["From Max"].default_value = 0.06
    mr.inputs["To Min"].default_value = float(strength)
    mr.inputs["To Max"].default_value = 0.0
    tree.links.new(vor.outputs["Distance"], mr.inputs["Value"])
    tree.links.new(mr.outputs["Result"], bsdf.inputs["Emission Strength"])
    bb = tree.nodes.new("ShaderNodeBlackbody")
    bb.location = (-480, -700)
    bb.inputs["Temperature"].default_value = float(temp_k)
    tree.links.new(bb.outputs["Color"], bsdf.inputs["Emission Color"])


def _shadow_transparent_mix(mat, bsdf, tint):
    """Glass surface -> Mix(Is Shadow Ray: Principled | Transparent BSDF) -> Output.

    Camera, reflection and refraction rays keep the full Principled glass; shadow rays pass
    straight through (tinted), so interior lights pool onto terraces through the panes and
    sunlit rooms are not shadow-black. Rebuild-safe: an existing mix is reused."""
    tree = mat.node_tree
    outs = [n for n in tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial"]
    out = next((n for n in outs if n.is_active_output), outs[0] if outs else None)
    if out is None:
        return None
    for nm in ("Blenduh_ShadowMix", "Blenduh_ShadowPath", "Blenduh_ShadowTransparent"):
        old = tree.nodes.get(nm)
        if old is not None:
            tree.nodes.remove(old)
    surf = out.inputs["Surface"]
    src = surf.links[0].from_socket if surf.is_linked else bsdf.outputs["BSDF"]
    lp = tree.nodes.new("ShaderNodeLightPath")
    lp.name = "Blenduh_ShadowPath"
    lp.location = (out.location.x - 220, out.location.y + 260)
    tr = tree.nodes.new("ShaderNodeBsdfTransparent")
    tr.name = "Blenduh_ShadowTransparent"
    tr.location = (out.location.x - 220, out.location.y - 200)
    tr.inputs["Color"].default_value = tuple(max(0.0, min(1.0, float(c))) for c in tint[:3]) + (1.0,)
    mix = tree.nodes.new("ShaderNodeMixShader")
    mix.name = "Blenduh_ShadowMix"
    mix.location = (out.location.x - 20, out.location.y)
    out.location = (out.location.x + 200, out.location.y)
    tree.links.new(lp.outputs["Is Shadow Ray"], mix.inputs["Fac"])
    tree.links.new(src, mix.inputs[1])
    tree.links.new(tr.outputs["BSDF"], mix.inputs[2])
    tree.links.new(mix.outputs["Shader"], surf)
    return mix


def _inline_imperfections(mat, bsdf, wear: float, smudge: float, dust: float):
    """Minimal fallback: smudge widens the roughness band, dust adds a grey sheen,
    wear polishes the low end. ``blenduh.textures.add_imperfections`` does the real thing."""
    mr = mat.node_tree.nodes.get("Blenduh_RoughnessRange")
    if mr is not None:
        lo = mr.inputs["To Min"].default_value
        hi = mr.inputs["To Max"].default_value
        mr.inputs["To Max"].default_value = min(1.0, hi + 0.25 * smudge)
        mr.inputs["To Min"].default_value = max(0.0, lo - 0.10 * wear)
    if dust > 0.0:
        _set_input(bsdf, "Sheen Weight", min(1.0, _find_socket(bsdf, "Sheen Weight").default_value + 0.4 * dust))
        _set_input(bsdf, "Sheen Roughness", 0.8)
        _set_input(bsdf, "Sheen Tint", (0.75, 0.73, 0.70))


def _textures_module():
    """Lazily import the sibling ``blenduh.textures`` tool (None if not installed yet)."""
    try:
        from . import textures  # noqa: WPS433 - deliberate lazy import
    except ImportError:
        return None
    if not hasattr(textures, "build_pbr_pattern"):
        return None
    return textures


def _call_tolerant(fn, *args, **kwargs):
    """Call ``fn``; on a TypeError from an unknown kwarg retry without the optional ones."""
    try:
        return fn(*args, **kwargs)
    except TypeError:
        if not kwargs:
            raise
        return fn(*args)


def _apply_calibration(bsdf, spec: dict, preset: str, color, overrides: dict, emission: dict,
                       rmin: float, rmax: float):
    """Apply a preset's enums, socket defaults, colour, overrides and albedo clamp to ``bsdf``.

    Idempotent: called once on the fresh BSDF and again after ``blenduh.textures`` rebuilt the
    tree. Linked sockets (pattern-driven Base Color / Roughness) keep their links; their
    ``default_value`` still records the calibrated value for viewport colour and audits.
    Returns the clamped base colour (RGBA).
    """
    cls = spec["cls"]
    for prop, val in spec.get("props", {}).items():  # enums BEFORE sockets
        setattr(bsdf, prop, val)
    for sock_name, val in spec["inputs"].items():
        _set_input(bsdf, sock_name, val)
    if color is not None:
        rgba = C.parse_color(color)
        if cls == "emissive" and not emission.get("cracks"):
            emission["color"] = rgba
        else:
            _set_input(bsdf, "Base Color", rgba)
    # User overrides: snake_case or exact socket names (coat_weight=..., thin_wall=True).
    for key, val in overrides.items():
        sname = _socket_lookup(bsdf, key)
        if sname is None:
            valid = sorted(s.name.lower().replace(" ", "_") for s in bsdf.inputs
                           if not s.is_unavailable and hasattr(s, "default_value"))
            raise KeyError(f"material({preset!r}): unknown override {key!r}. Valid: "
                           f"{sorted(_SPECIAL_KWARGS)} + Principled inputs {valid}")
        _set_input(bsdf, sname, val)
    base = tuple(_find_socket(bsdf, "Base Color").default_value)
    if cls == "metal":
        base = tuple(max(0.0, min(1.0, c)) for c in base[:3]) + (1.0,)
    elif cls in ("dielectric", "emissive"):
        base = _clamp_albedo(base, lo=float(spec.get("albedo_floor", 0.02)))
    _set_input(bsdf, "Base Color", base)
    _set_input(bsdf, "Roughness", 0.5 * (rmin + rmax))
    return base


def _texture_params(tex, pattern: str, cls: str, base, rmin: float, rmax: float,
                    user_scale_m, emission: dict, bsdf) -> dict:
    """Translate a calibrated preset into ``textures.build_pbr_pattern`` parameters.

    Only keys the pattern accepts are passed (``textures.pattern_params``), so the pattern is
    driven by the preset's albedo and roughness band instead of its own demo defaults.
    ``scale_m`` is forwarded only when the caller gave one: each pattern's own ``scale_m``
    is its micro-feature size (0.4 mm anodizing grain, 1.5 mm brush lines), which is not the
    preset's breakup size.
    """
    params = {}
    if user_scale_m is not None:
        params["scale_m"] = float(user_scale_m)
    getter = getattr(tex, "pattern_params", None)
    if getter is None:  # minimal stand-in module: only the SPEC-level scale_m contract
        return params
    try:
        allowed = getter(pattern)
    except (ValueError, KeyError):
        return params
    rgb = tuple(float(c) for c in base[:3])
    mid = 0.5 * (rmin + rmax)

    def val(name):
        s = _find_socket(bsdf, name)
        return None if s is None else s.default_value

    if cls == "glass":
        if "tint" in allowed:
            params["tint"] = rgb
        if "ior" in allowed and val("IOR") is not None:
            params["ior"] = float(val("IOR"))
        if "thin_wall" in allowed and val("Thin Wall") is not None:
            params["thin_wall"] = bool(val("Thin Wall"))
    elif "base_color" in allowed:
        params["base_color"] = rgb
    if "roughness_range" in allowed:
        params["roughness_range"] = (float(rmin), float(rmax))
    if "obsidian_roughness" in allowed:
        params["obsidian_roughness"] = (float(rmin), float(rmax))
    if "roughness" in allowed:
        params["roughness"] = float(mid)
    if "coat_weight" in allowed and val("Coat Weight") is not None:
        params["coat_weight"] = float(val("Coat Weight"))
    if "anisotropy" in allowed and val("Anisotropic") is not None:
        params["anisotropy"] = float(val("Anisotropic"))
    for key, sock in (("sheen_weight", "Sheen Weight"), ("sheen_roughness", "Sheen Roughness")):
        if key in allowed and val(sock) is not None:
            params[key] = float(val(sock))
    if "sheen_tint" in allowed and val("Sheen Tint") is not None:
        params["sheen_tint"] = tuple(float(c) for c in val("Sheen Tint")[:3])
    if "emission_strength" in allowed and emission.get("strength") is not None:
        params["emission_strength"] = float(emission["strength"])
    if "crack_scale_m" in allowed and user_scale_m is not None:
        params["crack_scale_m"] = params.pop("scale_m")
    return {k: v for k, v in params.items() if k in allowed}


_GLASS_MIN_BOUNCES = 8


def _ensure_glass_bounces(min_bounces: int = _GLASS_MIN_BOUNCES) -> None:
    """Raise Cycles transmission / transparent (and total) bounces of every scene to ``min_bounces``.

    Solid refracting glass needs >= 8 transmission bounces to exit a thick lens or bottle (fewer
    terminate paths black). Values already higher are kept; nothing is ever lowered.
    """
    for sc in bpy.data.scenes:
        cy = getattr(sc, "cycles", None)
        if cy is None:
            continue
        for attr in ("transmission_bounces", "transparent_max_bounces"):
            if getattr(cy, attr, min_bounces) < min_bounces:
                setattr(cy, attr, min_bounces)
        if getattr(cy, "max_bounces", min_bounces) < min_bounces:
            cy.max_bounces = min_bounces


def _build_material(name: str, spec: dict, preset: str, color=None, roughness=None,
                    wear=0.0, smudge=0.0, dust=0.0, scale_m=None, **overrides):
    if bpy is None:
        raise RuntimeError("blenduh.materials must run inside Blender.")
    overrides = dict(overrides)
    temp_k = overrides.pop("temp_k", None)
    strength = overrides.pop("strength", None)
    if spec["cls"] == "emissive" and "emission_strength" in overrides:
        # v3.0: ``strength=`` and ``emission_strength=`` are aliases on emissive presets (v2.0
        # set the Principled socket, which the pattern / Blackbody network then overwrote).
        alias = overrides.pop("emission_strength")
        if strength is not None and alias is not None and float(alias) != float(strength):
            raise ValueError(f"material({preset!r}): strength={strength!r} conflicts with "
                             f"emission_strength={alias!r} (they are aliases)")
        strength = alias if strength is None else strength
    rrange = overrides.pop("roughness_range", None)
    bump = float(overrides.pop("bump", spec.get("bump", 0.0)))
    pattern = overrides.pop("pattern", spec.get("pattern"))
    use_textures = bool(overrides.pop("use_textures", True))
    shadow_transparent = bool(overrides.pop("shadow_transparent", spec.get("shadow_transparent", False)))
    cls = spec["cls"]
    user_scale_m = None if scale_m is None else float(scale_m)
    scale_m = user_scale_m if user_scale_m is not None else float(spec.get("scale_m", 0.1))

    mat = bpy.data.materials.get(name)
    if mat is None:
        mat = bpy.data.materials.new(name)
    tree = C.ensure_material_nodes(mat)  # never touches deprecated use_nodes
    tree.nodes.clear()  # rebuild in place: assignments kept, no .001
    out = tree.nodes.new("ShaderNodeOutputMaterial")
    out.location = (300, 0)
    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (0, 0)
    tree.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    emission = dict(spec.get("emission") or {})
    if strength is not None and cls == "emissive":
        emission["strength"] = max(0.0, float(strength))  # BEFORE the pattern is built

    # Roughness band (optionally re-centred on a requested roughness).
    rmin, rmax = rrange if rrange is not None else spec["roughness_range"]
    if roughness is not None:
        half = 0.5 * (rmax - rmin)
        r = max(0.0, min(1.0, float(roughness)))
        rmin, rmax = max(0.0, r - half), min(1.0, r + half)

    base = _apply_calibration(bsdf, spec, preset, color, overrides, emission, rmin, rmax)

    # Procedural breakup from blenduh.textures FIRST (it rebuilds the whole tree), seeded with
    # the calibrated albedo / roughness band, then the preset calibration is re-applied on top
    # so Specular Tint, Coat, IOR, Sheen, SSS and user overrides are never lost.
    tex = _textures_module() if use_textures else None
    source = "inline"
    if tex is not None and pattern:
        params = _texture_params(tex, pattern, cls, base, rmin, rmax, user_scale_m, emission, bsdf)
        _call_tolerant(tex.build_pbr_pattern, mat, pattern, **params)
        source = "textures"
        bsdf = C.get_bsdf(mat)
        base = _apply_calibration(bsdf, spec, preset, color, overrides, emission, rmin, rmax)

    # Emission (Blackbody-driven unless an explicit colour was given).
    if cls == "emissive":
        t_k = float(temp_k if temp_k is not None else emission.get("temp_k", 3000.0))
        strg = max(0.0, float(strength if strength is not None else emission.get("strength", 2.5)))
        mat["blenduh_temp_k"] = t_k
        if not emission.get("cracks"):
            if "color" in emission:
                _set_input(bsdf, "Emission Color", emission["color"])
            else:
                bb = tree.nodes.new("ShaderNodeBlackbody")
                bb.name = "Blenduh_Blackbody"
                bb.location = (-280, -400)
                bb.inputs["Temperature"].default_value = t_k
                tree.links.new(bb.outputs["Color"], bsdf.inputs["Emission Color"])
            _set_input(bsdf, "Emission Strength", strg)
        emission["strength"] = strg
        emission["temp_k"] = t_k

    # Anisotropic brushing direction (radial around local Z: seam-free on turned parts).
    if spec.get("tangent") and not bsdf.inputs["Tangent"].is_linked:
        tg = tree.nodes.new("ShaderNodeTangent")
        tg.location = (-280, -600)
        tg.direction_type = "RADIAL"
        tg.axis = "Z"
        tree.links.new(tg.outputs["Tangent"], bsdf.inputs["Tangent"])

    # Glass safety: EEVEE refraction (never opaque black) + thin-wall handling.
    if cls == "glass":
        mat.use_raytrace_refraction = True
        thin = bool(_find_socket(bsdf, "Thin Wall").default_value)
        mat.thickness_mode = "SLAB" if thin else "SPHERE"
        _ensure_glass_bounces()

    # Inline roughness breakup when blenduh.textures did not drive Roughness.
    if not bsdf.inputs["Roughness"].is_linked:
        _inline_roughness_breakup(mat, bsdf, rmin, rmax, scale_m, bump=bump)
    if cls == "emissive" and emission.get("cracks") and not bsdf.inputs["Emission Strength"].is_linked:
        _inline_magma_cracks(mat, bsdf, scale_m, emission["strength"], emission["temp_k"])

    wear, smudge, dust = (max(0.0, min(1.0, float(v))) for v in (wear, smudge, dust))
    imperf = "none"
    if wear or smudge or dust:
        if tex is not None and hasattr(tex, "add_imperfections"):
            tex.add_imperfections(mat, wear=wear, smudge=smudge, dust=dust, scale_m=scale_m)
            imperf = "textures"
            bsdf = C.get_bsdf(mat)
        else:
            _inline_imperfections(mat, bsdf, wear, smudge, dust)
            imperf = "inline"

    vb = _find_socket(bsdf, "Base Color").default_value
    if shadow_transparent:
        tw = float(_find_socket(bsdf, "Transmission Weight").default_value)
        _shadow_transparent_mix(mat, bsdf, tuple(float(c) * (0.92 if tw > 0.3 else 1.0) for c in vb[:3]))
    mat["blenduh_shadow_transparent"] = shadow_transparent
    if cls == "emissive":
        ec = emission.get("color") or _blackbody_rgb(emission["temp_k"]) + (1.0,)
        mat.diffuse_color = (ec[0], ec[1], ec[2], 1.0)
    else:
        mat.diffuse_color = (vb[0], vb[1], vb[2], 1.0)
    mat.roughness = 0.5 * (rmin + rmax)
    mat.metallic = 1.0 if cls == "metal" else 0.0
    mat["blenduh_preset"] = preset
    mat["blenduh_class"] = cls
    mat["blenduh_roughness_range"] = (float(rmin), float(rmax))
    mat["blenduh_texture_source"] = source
    mat["blenduh_imperfections"] = imperf
    return mat


def create_material(name: str, preset: str, color=None, roughness=None, wear: float = 0.0,
                    smudge: float = 0.0, dust: float = 0.0, scale_m=None, thin_wall=None, ior=None,
                    **overrides):
    """Create (or rebuild in place, never ``.001``) a calibrated OpenPBR material.

    ``preset`` in ``MATERIAL_PRESETS``. ``color`` = hex sRGB or linear tuple (opaque
    dielectric albedo is clamped to luminance 0.02-0.85, metals to F0 <= 1).
    ``roughness`` re-centres the preset's physical roughness band; roughness is always
    driven by metre-scaled procedural breakup (``blenduh.textures`` if present, else
    inline noise). ``wear``/``smudge``/``dust`` in 0..1 add imperfections. Overrides:
    any Principled input as snake_case (``coat_weight=0.5``, ``thin_wall=True``) plus
    ``temp_k``/``strength`` (emissive; ``emission_strength`` is an alias there, e.g.
    ``material(obj, "obsidian_magma", strength=5.0)``), ``roughness_range=(lo, hi)``, ``bump``,
    ``pattern``, ``use_textures=False``, ``shadow_transparent`` (``clear_glass`` default
    True: shadow rays pass through a Transparent BSDF so light pools through windows).
    ``clear_glass`` is thin-wall glazing by default (flat windows: no double refraction).
    ``thin_wall`` / ``ior`` (``None`` = preset value) set the Principled ``Thin Wall`` / ``IOR``
    sockets explicitly: ``thin_wall=False, ior=1.52`` makes ``clear_glass`` solid volumetric
    glass (lenses, ice, crystal, bottles). Glass presets raise Cycles ``transmission_bounces``
    and ``transparent_max_bounces`` to >= 8 (never lowered).
    """
    if thin_wall is not None:
        overrides["thin_wall"] = bool(thin_wall)
    if ior is not None:
        overrides["ior"] = float(ior)
    key = (preset or "").lower()
    if key not in MATERIAL_PRESETS:
        raise KeyError(f"Unknown material preset {preset!r}. Valid: {sorted(MATERIAL_PRESETS)}")
    return _build_material(name, MATERIAL_PRESETS[key], key, color=color, roughness=roughness,
                           wear=wear, smudge=smudge, dust=dust, scale_m=scale_m, **overrides)


def _assign(obj, mat) -> bool:
    data = getattr(obj, "data", None)
    if data is None or not hasattr(data, "materials"):
        return False
    if len(data.materials) == 0:
        data.materials.append(mat)
    else:
        data.materials[0] = mat
    if obj.material_slots:
        obj.material_slots[0].link = "DATA"
    return True


def material(target, preset: str, name=None, color=None, roughness=None, wear: float = 0.0,
             smudge: float = 0.0, dust: float = 0.0, scale_m=None, thin_wall=None, ior=None,
             **overrides):
    """Create a calibrated material and (optionally) assign it.

    ``target``: an Object (assigned to slot 0), a list/tuple of Objects (one shared
    material assigned to each object's slot 0), or a string (the material name; nothing
    is assigned). Returns the ``bpy.types.Material``. See ``create_material`` for kwargs.
    """
    if isinstance(target, str):
        return create_material(name or target, preset, color=color, roughness=roughness, wear=wear,
                               smudge=smudge, dust=dust, scale_m=scale_m, thin_wall=thin_wall,
                               ior=ior, **overrides)
    objs = list(target) if isinstance(target, (list, tuple)) else [target]
    objs = [o for o in objs if o is not None]
    if not objs:
        raise ValueError("material(): target is an empty list.")
    if name is None:
        name = f"{objs[0].name}_{preset}" if len(objs) == 1 else f"{preset}_{objs[0].name}_shared"
    mat = create_material(name, preset, color=color, roughness=roughness, wear=wear, smudge=smudge,
                          dust=dust, scale_m=scale_m, thin_wall=thin_wall, ior=ior, **overrides)
    assigned = [o.name for o in objs if _assign(o, mat)]
    if not assigned:
        raise TypeError(f"material(): none of {[o.name for o in objs]} can hold materials.")
    return mat


# ---------------------------------------------------------------------------
# 2. Lighting rigs
# ---------------------------------------------------------------------------

LIGHT_RIG_PRESETS = ("softbox_product", "dramatic_rim", "window_light", "daylight_arch",
                     "golden_hour", "blue_hour", "night_practical", "hdri")

# Scattering-sky recipes (5.3.1 strength 1.0, calibrated view exposure).
_SKY_RECIPES = {
    "daylight_arch": dict(elevation=48.0, air=1.0, aerosol=1.0, ozone=1.0, sun_disc=True,
                          sun_size=0.545, exposure=-4.3, rot_offset=180.0),
    "golden_hour": dict(elevation=5.0, air=1.2, aerosol=3.0, ozone=1.0, sun_disc=True,
                        sun_size=0.8, exposure=-3.0, rot_offset=210.0),
    # Deep civil twilight: sun 5.5 deg below the horizon, heavy ozone (Chappuis absorption
    # deepens the zenith to navy-cobalt), modest +0.6 EV so the sky stays moody and warm
    # 2700 K practicals read saturated amber against it (v1: -3 deg / +2 EV read as daytime).
    "blue_hour": dict(elevation=-5.5, air=1.2, aerosol=1.5, ozone=2.2, sun_disc=False,
                      sun_size=0.545, exposure=0.6, rot_offset=180.0),
}

# v3.0 blue_hour photographic grade (applied after the physical sky, before Background):
# the raw ozone-2.2 sky rendered fully saturated cobalt (sRGB R = 0). A Hue/Saturation pass
# at ``saturation`` mutes it to a slate-indigo zenith and a pale-blue horizon, and
# ``horizon_warmth`` blends toward a warm tint of the same luminance in the lowest ~20 deg of
# sky (the faint peach twilight band). ``saturation=1, horizon_warmth=0`` is the raw physical sky.
_BLUE_HOUR_SATURATION = 0.72
_BLUE_HOUR_WARMTH = 0.20
_BLUE_HOUR_WARM_TINT = (1.22, 0.95, 0.72)  # Rec.709 luminance ~= 1.0 (x sky luminance)
_BLUE_HOUR_BAND = (0.0, 0.35)  # view-direction Z: full warmth at the horizon -> none at ~20 deg

# v3.0 ``hdri`` image-based lighting. Without ``path`` a procedural float32 2:1
# equirectangular studio is generated with numpy and packed into the .blend (reused on
# reruns, never duplicated). Panel azimuths use the rig convention (0 = camera side -Y,
# +az = camera-left -X); the key sits at the default ``key_azimuth`` (40 deg).
_HDRI_IMAGE = "Blenduh_StudioIBL"
_HDRI_SIZE = (1024, 512)
_HDRI_VERSION = 3
_HDRI_FALLBACKS = ("studio_soft",)
_HDRI_OPTIONS = ("path", "strength", "rotation_deg", "background_visible", "background_color", "fallback")
_HDRI_KEY_AZ = 40.0
_HDRI_LINEAR_EXT = (".exr", ".hdr")
_HDRI_EXT = (".exr", ".hdr", ".png", ".jpg", ".jpeg")
_HDRI_BG_DEFAULT = (0.012, 0.012, 0.014)  # camera backdrop when the HDRI is hidden
# (name, azimuth, elevation, half-width deg, half-height deg, radiance, linear RGB)
_HDRI_PANELS = (
    ("key", 40.0, 35.0, 17.0, 13.0, 10.0, (1.00, 0.86, 0.71)),     # warm ~4500 K softbox
    ("fill", -70.0, 12.0, 28.0, 20.0, 1.4, (0.78, 0.88, 1.00)),   # cool broad fill panel
    ("rim", 160.0, 22.0, 4.0, 24.0, 4.0, (0.96, 0.98, 1.00)),     # narrow back strip
)
_HDRI_DOME = ((0.46, 0.48, 0.52), (0.14, 0.14, 0.15))  # cyclorama zenith, horizon
_HDRI_FLOOR = (0.022, 0.021, 0.020)

_LIGHT_PREFIX = "BlenduhLight_"
_REF_DIAG = 1.0  # rig numbers are authored for a subject whose bbox diagonal is 1 m
# Studio gain: the Research-06 softbox watts (key 90 / rim 160 / top 40) were tuned for a
# high-key 0.18-grey set. Measured in 5.3.1 on a white Lambert ball they give irradiance
# p50 3.1 / p95 6.8 vs. the calibrated daylight sky's 1.2 / 2.4, which blows 0.75-albedo
# plaster/concrete to white. -1.5 EV puts the studio key at the daylight reference level
# (ratios between key/fill/rim/top are unchanged).
_STUDIO_GAIN = 2.0 ** -1.5
# dramatic_rim: -1.8 EV vs. v1 (measured ~2 stops hot on glossy black glass in the blind A/B):
# a true low-key studio where glossy black stays black and only the silhouette rims light.
_RIM_GAIN = 2.0 ** -1.8
_RIM_WORLD_STRENGTH = 0.015
# v2.0 soft-gradient strips: the radial falloff keeps the strip's centre-line radiance and
# fades to 0 at its ends, so watts are raised to keep the rim highlights' peak and length.
_RIM_GRADIENT_GAIN = 1.6
# v2.0 overhead sheen card (softbox_product): a large gradient card placed where flat
# horizontal top plates mirror the camera, so anodized / brushed tops read silver, not black.
# v3.0: the v2.0 card (40 W, 1.8 x 1.1 at 2.3, smoothstep falloff, centred ON the mirror ray)
# put its hot core straight onto chamfers / the plate under the knobs. The card now sits
# further back (2.8), is wider (2.6 x 1.6, a longer roll-off), is lifted ``_SHEEN_LIFT_DEG``
# above the mirror ray (the plate centre mirrors the card just below its core), uses a
# windowed Gaussian falloff (no hard rim, no hot plateau), and its peak radiance
# W / (area * pi) is ``_SHEEN_PEAK_SCALE`` of v2.0's.
_SHEEN_V2_WATTS, _SHEEN_V2_SIZE = 40.0, (1.8, 1.1)  # v2.0 reference card (peak-radiance anchor)
_SHEEN_SIZE = (2.6, 1.6)     # x subject diag: long side horizontal (wider soft roll-off)
_SHEEN_DIST = 2.8            # x subject diag, from the top-plate centre
_SHEEN_LIFT_DEG = 3.0        # card centre sits this far ABOVE the camera's mirror ray
_SHEEN_PEAK_SCALE = 0.62     # peak radiance vs v2.0 (38% softer)
_SHEEN_SIGMA = 0.55          # Gaussian falloff sigma in card half-widths (r = 1 at the edge)
_SHEEN_WATTS = (_SHEEN_V2_WATTS * _SHEEN_PEAK_SCALE * (_SHEEN_SIZE[0] * _SHEEN_SIZE[1])
                / (_SHEEN_V2_SIZE[0] * _SHEEN_V2_SIZE[1]))
_SHEEN_ELEVATION = (6.0, 65.0)
_SHEEN_DEFAULT_CAM_EL = 20.0  # assumed product camera elevation when the scene has no camera


def _subject_objects(subject):
    if subject is None:
        return list(C.hero_objects())
    if isinstance(subject, (list, tuple, set)):
        return [o for o in subject if o is not None]
    return [subject]


def _subject_frame(objs):
    """Return (center Vector, diag float, lo Vector, hi Vector); 1 m cube fallback."""
    lo = hi = None
    if objs:
        try:
            lo, hi = C.evaluated_world_bounds(objs)
        except Exception:
            lo = hi = None
    if lo is None:
        lo, hi = Vector((-0.5, -0.5, 0.0)), Vector((0.5, 0.5, 1.0))
    diag = max((hi - lo).length, 0.02)
    return (lo + hi) * 0.5, diag, lo, hi


def _remove_rig(prefix: str) -> int:
    n = 0
    for ob in [o for o in bpy.data.objects if o.name.startswith(prefix)]:
        mats = []
        if ob.type == "MESH":
            mats = [m for m in ob.data.materials if m is not None]
        C.remove_if_exists(ob.name, "OBJECT")
        for m in mats:
            if m.users == 0:
                bpy.data.materials.remove(m)
        n += 1
    for coll in [c for c in bpy.data.collections if c.name.startswith(prefix)]:
        bpy.data.collections.remove(coll)
    for ld in [l for l in bpy.data.lights if l.name.startswith(prefix) and l.users == 0]:
        bpy.data.lights.remove(ld)
    return n


def _aim(obj, target):
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()


def _add_light(coll, name, kind, location, target, energy, kelvin=None, color=None,
               size=0.25, size_y=None, shape="RECTANGLE", spread_deg=None, soft=None,
               sun_angle_deg=None):
    ld = bpy.data.lights.new(name, kind)
    ld.energy = float(energy)
    if kelvin is not None:
        ld.use_temperature = True  # native 5.x blackbody, luminance-normalised
        ld.temperature = float(kelvin)
        ld.color = (1.0, 1.0, 1.0) if color is None else tuple(C.parse_color(color)[:3])
    else:
        ld.use_temperature = False
        ld.color = (1.0, 1.0, 1.0) if color is None else tuple(C.parse_color(color)[:3])
    # Never a 0-size razor light (5.3.1 defaults shadow_soft_size to 0.0 on every type).
    soft_r = float(soft) if soft is not None else max(0.02, 0.25 * float(size))
    C._try_set(ld, "shadow_soft_size", max(0.005, soft_r))
    if kind == "AREA":
        ld.shape = shape
        ld.size = max(0.005, float(size))
        if shape in ("RECTANGLE", "ELLIPSE"):
            ld.size_y = max(0.005, float(size_y if size_y is not None else size))
        if spread_deg is not None:
            ld.spread = math.radians(max(1.0, min(180.0, float(spread_deg))))
    elif kind == "SPOT":
        ld.spot_size = math.radians(55.0)
        ld.spot_blend = 0.35
    elif kind == "SUN":
        ld.angle = math.radians(float(sun_angle_deg if sun_angle_deg is not None else 1.5))
    ob = bpy.data.objects.new(name, ld)
    coll.objects.link(ob)
    ob.location = Vector(location)
    if target is not None:
        _aim(ob, target)
    ob.visible_camera = False  # softboxes stay out of frame but keep glossy reflections
    return ob


def _link_to_subject(light_obj, objs, prefix, blockers=False):
    """Light linking on the light OBJECT (5.x): this light only illuminates ``objs``.

    ``blockers=True`` also sets shadow linking (``blocker_collection``): only ``objs`` cast
    shadows from this light, so a backdrop wall between it and the hero cannot occlude it."""
    if not objs:
        return None
    cname = f"{prefix}{light_obj.name[len(prefix):]}_Receivers"
    old = bpy.data.collections.get(cname)
    if old is not None:
        bpy.data.collections.remove(old)
    coll = bpy.data.collections.new(cname)
    for o in objs:
        if o.name not in coll.objects:
            coll.objects.link(o)
    light_obj.light_linking.receiver_collection = coll
    if blockers:
        light_obj.light_linking.blocker_collection = coll
    for item in coll.collection_objects:
        item.light_linking.link_state = "INCLUDE"
    return coll


def _gradient_softbox(light_obj, inner: float = 0.0, outer: float = 1.0, sigma=None):
    """Give an AREA light a soft radial studio falloff (Cycles light node tree).

    ``Geometry.Parametric`` is the (u, v) position on the area light in 0..1, so
    ``r = |2 * (u, v) - 1|`` is 0 at the centre and 1 at the edge midpoints. Emission
    Strength = SMOOTHSTEP map of ``r`` from ``inner`` (1.0) to ``outer`` (0.0): a smooth
    centre-to-edge gradient instead of a hard uniform white rectangle in reflections.
    ``sigma`` (v3.0) makes it a windowed Gaussian: ``exp(-r^2 / (2 sigma^2))`` feeds the
    MapRange's To Min, so Strength = Gaussian x smoothstep window (value AND slope reach 0
    at the edge: no bright rim, no flat hot plateau). Rebuild-safe (previous
    ``Blenduh_Grad*`` nodes are replaced). EEVEE ignores light node trees and shows the
    uniform card. Returns the MapRange node."""
    ld = light_obj.data
    tree = C.ensure_light_nodes(ld)
    nodes, link = tree.nodes, tree.links.new
    for n in [n for n in nodes if n.name.startswith("Blenduh_Grad")]:
        nodes.remove(n)
    em = next((n for n in nodes if n.bl_idname == "ShaderNodeEmission"), None)
    if em is None:
        em = nodes.new("ShaderNodeEmission")
    out = next((n for n in nodes if n.bl_idname == "ShaderNodeOutputLight"), None)
    if out is None:
        out = nodes.new("ShaderNodeOutputLight")
    if not out.inputs["Surface"].is_linked:
        link(em.outputs["Emission"], out.inputs["Surface"])
    geo = nodes.new("ShaderNodeNewGeometry")
    geo.name = "Blenduh_GradGeometry"
    geo.location = (em.location.x - 800, em.location.y)
    ctr = nodes.new("ShaderNodeVectorMath")
    ctr.name = "Blenduh_GradCentre"
    ctr.operation = "MULTIPLY_ADD"
    ctr.location = (em.location.x - 600, em.location.y)
    ctr.inputs[1].default_value = (2.0, 2.0, 0.0)
    ctr.inputs[2].default_value = (-1.0, -1.0, 0.0)
    ln = nodes.new("ShaderNodeVectorMath")
    ln.name = "Blenduh_GradRadius"
    ln.operation = "LENGTH"
    ln.location = (em.location.x - 400, em.location.y)
    mr = nodes.new("ShaderNodeMapRange")
    mr.name = "Blenduh_GradFalloff"
    mr.data_type = "FLOAT"
    mr.interpolation_type = "SMOOTHSTEP"
    mr.clamp = True
    mr.location = (em.location.x - 200, em.location.y)
    mr.inputs["From Min"].default_value = float(inner)
    mr.inputs["From Max"].default_value = float(outer)
    mr.inputs["To Min"].default_value = 1.0
    mr.inputs["To Max"].default_value = 0.0
    link(geo.outputs["Parametric"], ctr.inputs[0])
    link(ctr.outputs["Vector"], ln.inputs[0])
    link(ln.outputs["Value"], mr.inputs["Value"])
    if sigma is not None:
        sq = nodes.new("ShaderNodeMath")
        sq.name = "Blenduh_GradRadiusSq"
        sq.operation = "MULTIPLY"
        sq.location = (em.location.x - 400, em.location.y - 200)
        gs = nodes.new("ShaderNodeMath")
        gs.name = "Blenduh_GradGaussScale"
        gs.operation = "MULTIPLY"
        gs.location = (em.location.x - 300, em.location.y - 200)
        gs.inputs[1].default_value = -1.0 / (2.0 * max(1e-3, float(sigma)) ** 2)
        ex = nodes.new("ShaderNodeMath")
        ex.name = "Blenduh_GradGaussian"
        ex.operation = "EXPONENT"
        ex.location = (em.location.x - 200, em.location.y - 200)
        link(ln.outputs["Value"], sq.inputs[0])
        link(ln.outputs["Value"], sq.inputs[1])
        link(sq.outputs["Value"], gs.inputs[0])
        link(gs.outputs["Value"], ex.inputs[0])
        link(ex.outputs["Value"], mr.inputs["To Min"])  # Gaussian x smoothstep window
    link(mr.outputs["Result"], em.inputs["Strength"])
    light_obj["blenduh_gradient"] = (float(inner), float(outer))
    if sigma is not None:
        light_obj["blenduh_gradient_sigma"] = float(sigma)
    elif "blenduh_gradient_sigma" in light_obj:
        del light_obj["blenduh_gradient_sigma"]
    return mr


def _sheen_card_direction(scene, top_point):
    """Unit vector from the top-plate centre to the sheen card centre.

    A flat horizontal plate mirrors the camera ray ``d`` to ``(d.x, d.y, -d.z)``; the card is
    centred ``_SHEEN_LIFT_DEG`` above that ray (elevation clamped to ``_SHEEN_ELEVATION`` so it
    stays an overhead card), so the plate mirrors its soft lower roll-off, not its core. Without a scene camera a ``_SHEEN_DEFAULT_CAM_EL`` product camera on -Y is assumed."""
    el = math.radians(_SHEEN_DEFAULT_CAM_EL)
    horiz = Vector((0.0, 1.0, 0.0))
    cam = getattr(scene, "camera", None)
    if cam is not None:
        d = Vector(top_point) - cam.matrix_world.translation
        h = Vector((d.x, d.y, 0.0))
        if h.length > 1e-6:
            horiz = h.normalized()
            el = math.atan2(max(-d.z, 0.0), h.length)
    lo, hi = (math.radians(a) for a in _SHEEN_ELEVATION)
    el = max(lo, min(hi, el + math.radians(_SHEEN_LIFT_DEG)))
    return Vector((horiz.x * math.cos(el), horiz.y * math.cos(el), math.sin(el)))


def _sheen_card_fit(scene, top_pt, card_dir, dist, objs, margin=0.9):
    """Distance (m) at which the sheen card stays in front of set geometry.

    Ray-casts from the top-plate centre along ``card_dir``; if a non-hero surface (sweep wall,
    ceiling, prop) is hit before ``dist``, returns ``margin`` x that hit distance. A card behind
    a backdrop wall still lights the hero through shadow linking, but every BSDF-sampled glossy
    ray hits the wall, so its reflection collapses. Returns ``dist`` when nothing is in the way."""
    try:
        dg = bpy.context.evaluated_depsgraph_get()
    except Exception:  # pragma: no cover - no depsgraph (should not happen in Blender)
        return dist
    hero = {o.name for o in objs}
    origin = Vector(top_pt) + Vector(card_dir) * 1e-4
    travelled = 0.0
    for _ in range(16):
        hit, loc, _n, _i, ob, _m = scene.ray_cast(dg, origin, Vector(card_dir), distance=dist - travelled)
        if not hit:
            return dist
        step = (loc - origin).length
        travelled += step
        name = getattr(getattr(ob, "original", ob), "name", "")
        if name not in hero:
            return max(0.2 * dist, margin * travelled)
        origin = loc + Vector(card_dir) * 1e-4
        travelled += 1e-4
    return dist


def _negative_fill(coll, name, location, target, size_xy):
    me = bpy.data.meshes.new(name)
    hx, hy = 0.5 * size_xy[0], 0.5 * size_xy[1]
    me.from_pydata([(-hx, -hy, 0), (hx, -hy, 0), (hx, hy, 0), (-hx, hy, 0)], [], [(0, 1, 2, 3)])
    me.update()
    ob = bpy.data.objects.new(name, me)
    coll.objects.link(ob)
    ob.location = Vector(location)
    ob.rotation_euler = (Vector(location) - Vector(target)).to_track_quat("Z", "Y").to_euler()
    m = bpy.data.materials.get(name + "_Mat") or bpy.data.materials.new(name + "_Mat")
    bsdf = C.get_bsdf(m)
    C.set_bsdf_input(bsdf, "Base Color", (0.004, 0.004, 0.004, 1.0))
    C.set_bsdf_input(bsdf, "Roughness", 0.9)
    me.materials.append(m)
    ob.visible_camera = False  # invisible to camera, still darkens reflections + bounce
    ob["blenduh_role"] = "backdrop"  # never treated as hero geometry
    ob["blenduh_rig"] = True
    return ob


def _reset_world(scene):
    world = scene.world
    if world is None:
        world = bpy.data.worlds.new("World")
        scene.world = world
    tree = C.ensure_world_nodes(world)
    tree.nodes.clear()
    for key in [k for k in world.keys() if k.startswith(("blenduh_sky_", "blenduh_hdri_"))]:
        del world[key]
    out = tree.nodes.new("ShaderNodeOutputWorld")
    out.location = (600, 0)
    return world, tree, out


def _world_flat(scene, color, strength=1.0):
    world, tree, out = _reset_world(scene)
    bg = tree.nodes.new("ShaderNodeBackground")
    bg.inputs["Color"].default_value = C.parse_color(color)
    bg.inputs["Strength"].default_value = float(strength)
    tree.links.new(bg.outputs["Background"], out.inputs["Surface"])
    world["blenduh_world"] = "flat"
    return world


def _world_studio_split(scene, camera_color=(0.012, 0.012, 0.014), light_strength=0.2,
                        zenith=(0.9, 0.9, 0.92), horizon=(0.35, 0.35, 0.37), floor=(0.04, 0.04, 0.04)):
    """Camera sees a dark backdrop; lighting + reflections see a soft vertical dome."""
    world, tree, out = _reset_world(scene)
    n, link = tree.nodes, tree.links.new
    tc = n.new("ShaderNodeTexCoord")
    tc.location = (-1000, 0)
    sep = n.new("ShaderNodeSeparateXYZ")
    sep.location = (-800, 0)
    mr = n.new("ShaderNodeMapRange")
    mr.location = (-600, 0)
    mr.inputs["From Min"].default_value = -1.0
    mr.inputs["From Max"].default_value = 1.0
    ramp = n.new("ShaderNodeValToRGB")
    ramp.location = (-400, 0)
    els = ramp.color_ramp.elements
    els[0].position, els[0].color = 0.40, (*floor, 1.0)
    els[1].position, els[1].color = 0.95, (*zenith, 1.0)
    mid = els.new(0.52)
    mid.color = (*horizon, 1.0)
    bg_light = n.new("ShaderNodeBackground")
    bg_light.name = "Blenduh_DomeLight"
    bg_light.location = (-100, 100)
    bg_light.inputs["Strength"].default_value = float(light_strength)
    bg_cam = n.new("ShaderNodeBackground")
    bg_cam.name = "Blenduh_CameraBackdrop"
    bg_cam.location = (-100, -150)
    bg_cam.inputs["Color"].default_value = (*camera_color, 1.0)
    bg_cam.inputs["Strength"].default_value = 1.0
    lp = n.new("ShaderNodeLightPath")
    lp.location = (-100, 350)
    mix = n.new("ShaderNodeMixShader")
    mix.location = (250, 0)
    link(tc.outputs["Generated"], sep.inputs[0])
    link(sep.outputs["Z"], mr.inputs["Value"])
    link(mr.outputs["Result"], ramp.inputs["Fac"])
    link(ramp.outputs["Color"], bg_light.inputs["Color"])
    link(lp.outputs["Is Camera Ray"], mix.inputs["Fac"])
    link(bg_light.outputs[0], mix.inputs[1])  # Fac=0 -> lighting dome
    link(bg_cam.outputs[0], mix.inputs[2])    # Fac=1 -> camera backdrop
    link(mix.outputs[0], out.inputs["Surface"])
    world["blenduh_world"] = "studio_split"
    return world


def _world_sky(scene, elevation, rotation, air, aerosol, ozone, sun_disc, sun_size, strength=1.0):
    world, tree, out = _reset_world(scene)
    sky = tree.nodes.new("ShaderNodeTexSky")
    sky.location = (-300, 0)
    sky.sky_type = "MULTIPLE_SCATTERING"  # 5.x: never 'NISHITA'
    sky.sun_elevation = math.radians(float(elevation))
    sky.sun_rotation = math.radians(float(rotation) % 360.0)
    sky.altitude = 100.0
    sky.air_density = float(air)
    sky.aerosol_density = float(aerosol)  # 5.x name (4.x dust_density is gone)
    sky.ozone_density = float(ozone)
    sky.sun_disc = bool(sun_disc)
    sky.sun_size = math.radians(float(sun_size))
    sky.sun_intensity = 1.0
    bg = tree.nodes.new("ShaderNodeBackground")
    bg.location = (0, 0)
    bg.inputs["Strength"].default_value = float(strength)
    tree.links.new(sky.outputs["Color"], bg.inputs["Color"])
    tree.links.new(bg.outputs["Background"], out.inputs["Surface"])
    world["blenduh_world"] = "sky"
    return world, sky


def _sky_grade(scene, sky, saturation=_BLUE_HOUR_SATURATION, horizon_warmth=_BLUE_HOUR_WARMTH):
    """Insert Sky -> Hue/Saturation -> warm horizon blend -> Background (world tree).

    ``saturation`` in 0..2 (1 = raw physical sky), ``horizon_warmth`` in 0..1 (0 = none).
    The horizon blend is a VECTOR Mix from the graded sky toward ``_BLUE_HOUR_WARM_TINT`` x
    the sky's own luminance (same brightness, warm hue), with factor ``horizon_warmth`` x a
    smoothstep band on the view direction's Z, so it reads at any saturation. Returns
    ``{"hue_sat", "tint_mix", "band"}`` nodes."""
    sat = max(0.0, min(2.0, float(saturation)))
    warm = max(0.0, min(1.0, float(horizon_warmth)))
    tree = scene.world.node_tree
    n, link = tree.nodes, tree.links.new
    bg = next(nd for nd in n if nd.bl_idname == "ShaderNodeBackground")
    hs = n.new("ShaderNodeHueSaturation")
    hs.name = "Blenduh_SkySaturation"
    hs.location = (-150, 250)
    hs.inputs["Hue"].default_value = 0.5
    hs.inputs["Saturation"].default_value = sat
    hs.inputs["Value"].default_value = 1.0
    hs.inputs["Fac"].default_value = 1.0
    link(sky.outputs["Color"], hs.inputs["Color"])
    bw = n.new("ShaderNodeRGBToBW")
    bw.location = (50, 100)
    link(hs.outputs["Color"], bw.inputs["Color"])
    warm_col = n.new("ShaderNodeVectorMath")
    warm_col.name = "Blenduh_SkyWarmColour"
    warm_col.operation = "SCALE"
    warm_col.location = (200, 100)
    warm_col.inputs[0].default_value = _BLUE_HOUR_WARM_TINT
    link(bw.outputs["Val"], warm_col.inputs["Scale"])
    tc = n.new("ShaderNodeTexCoord")
    tc.location = (-500, -250)
    sep = n.new("ShaderNodeSeparateXYZ")
    sep.location = (-300, -250)
    band = n.new("ShaderNodeMapRange")
    band.name = "Blenduh_SkyHorizonBand"
    band.location = (-100, -250)
    band.data_type = "FLOAT"
    band.interpolation_type = "SMOOTHSTEP"
    band.clamp = True
    band.inputs["From Min"].default_value = _BLUE_HOUR_BAND[0]
    band.inputs["From Max"].default_value = _BLUE_HOUR_BAND[1]
    band.inputs["To Min"].default_value = warm
    band.inputs["To Max"].default_value = 0.0
    link(tc.outputs["Generated"], sep.inputs["Vector"])
    link(sep.outputs["Z"], band.inputs["Value"])
    mix = C.new_mix_node(tree, data_type="VECTOR", factor=0.0, location=(380, 0))
    mix.name = "Blenduh_SkyHorizonWarmth"
    link(band.outputs["Result"], C.mix_socket(mix, "Factor"))
    link(hs.outputs["Color"], C.mix_socket(mix, "A"))
    link(warm_col.outputs["Vector"], C.mix_socket(mix, "B"))
    link(C.mix_socket(mix, "Result"), bg.inputs["Color"])
    bg.location = (600, 0)
    scene.world["blenduh_sky_saturation"] = sat
    scene.world["blenduh_sky_horizon_warmth"] = warm
    return {"hue_sat": hs, "tint_mix": mix, "band": band}


def _studio_ibl_pixels(width: int, height: int) -> np.ndarray:
    """Procedural HDR studio as a bottom-up ``(H, W, 4)`` float32 equirectangular array.

    Blender's equirect lookup maps direction ``d`` to ``u = 0.5 - atan2(d.y, d.x) / 2pi``,
    ``v = 0.5 + asin(d.z) / pi``; this inverts it per pixel centre. Layers: soft
    overhead cyclorama dome (bright zenith -> dim horizon), dark studio floor below the
    horizon, then soft-edged warm key / cool fill / narrow rim panels (radiance in
    ``_HDRI_PANELS``, each with a gentle centre hot-spot and a smoothstep edge)."""
    u = (np.arange(width, dtype=np.float64) + 0.5) / width
    v = (np.arange(height, dtype=np.float64) + 0.5) / height
    phi = (0.5 - u) * 2.0 * math.pi
    theta = (v - 0.5) * math.pi
    ct, st = np.cos(theta)[:, None], np.sin(theta)[:, None]
    dx = ct * np.cos(phi)[None, :]
    dy = ct * np.sin(phi)[None, :]
    el = np.degrees(np.broadcast_to(np.arcsin(np.clip(st, -1.0, 1.0)), dx.shape))
    az = np.degrees(np.arctan2(-dx, -dy))  # rig convention: 0 = -Y, +az = -X

    def smooth(x):
        x = np.clip(x, 0.0, 1.0)
        return x * x * (3.0 - 2.0 * x)

    zen, hor = (np.array(c, dtype=np.float64) for c in _HDRI_DOME)
    up = smooth(np.clip(el, 0.0, 90.0) / 90.0) ** 0.8
    rgb = hor[None, None, :] + (zen - hor)[None, None, :] * up[..., None]
    floor_w = smooth((-el + 3.0) / 6.0)[..., None]  # 0 above +3 deg -> 1 below -3 deg
    rgb = rgb * (1.0 - floor_w) + np.array(_HDRI_FLOOR)[None, None, :] * floor_w
    for _name, paz, pel, hw, hh, rad, col in _HDRI_PANELS:
        daz = (az - paz + 180.0) % 360.0 - 180.0
        x = np.abs(daz) * np.cos(np.radians(pel)) / hw  # ~angular units on the sphere
        y = np.abs(el - pel) / hh
        mask = (1.0 - smooth((x - 0.7) / 0.3)) * (1.0 - smooth((y - 0.7) / 0.3))
        hot = 0.8 + 0.2 * (1.0 - np.clip(x * x + y * y, 0.0, 1.0))
        rgb = rgb + (mask * hot * rad)[..., None] * np.array(col)[None, None, :]
    out = np.ones((height, width, 4), dtype=np.float32)
    out[..., :3] = rgb.astype(np.float32)
    return out


def _studio_ibl_image():
    """The packed procedural studio IBL image (created once, reused on reruns)."""
    w, h = _HDRI_SIZE
    img = bpy.data.images.get(_HDRI_IMAGE)
    if img is not None and (tuple(img.size) != (w, h) or not img.is_float
                            or img.get("blenduh_ibl_version") != _HDRI_VERSION):
        bpy.data.images.remove(img)
        img = None
    if img is None:
        img = bpy.data.images.new(_HDRI_IMAGE, w, h, alpha=False, float_buffer=True)
        img.colorspace_settings.name = "Linear Rec.709"
        img.pixels.foreach_set(_studio_ibl_pixels(w, h).ravel())
        img.pack()  # float buffer -> packed lossless OpenEXR inside the .blend
        img["blenduh_ibl_version"] = _HDRI_VERSION
    img.colorspace_settings.name = "Linear Rec.709"
    return img


def _load_hdri(path):
    """``bpy.data.images.load(check_existing=True)`` + the right colour space."""
    full = os.path.abspath(os.path.expanduser(os.fspath(path)))
    ext = os.path.splitext(full)[1].lower()
    if ext not in _HDRI_EXT:
        raise ValueError(f"light_rig('hdri'): unsupported image type {ext!r} ({full}); "
                         f"use one of {list(_HDRI_EXT)}")
    if not os.path.isfile(full):
        raise FileNotFoundError(f"light_rig('hdri'): no such file {full!r}")
    img = bpy.data.images.load(full, check_existing=True)
    img.colorspace_settings.name = "Linear Rec.709" if ext in _HDRI_LINEAR_EXT else "sRGB"
    return img


def _world_hdri(scene, image, strength=1.0, rotation_deg=0.0, background_visible=True,
                background_color=None):
    """TexCoord -> Mapping (Z rot) -> Environment -> Background [-> Mix(Is Camera Ray)].

    The camera sees the HDRI unless ``background_visible=False`` or a ``background_color``
    is given: then a Light Path ``Is Camera Ray`` mix shows that flat colour (default
    ``_HDRI_BG_DEFAULT``) to the camera while every other ray keeps the full IBL lighting
    and reflections."""
    world, tree, out = _reset_world(scene)
    n, link = tree.nodes, tree.links.new
    tc = n.new("ShaderNodeTexCoord")
    tc.location = (-1000, 0)
    mp = n.new("ShaderNodeMapping")
    mp.name = "Blenduh_HDRIMapping"
    mp.vector_type = "POINT"
    mp.location = (-800, 0)
    mp.inputs["Rotation"].default_value = (0.0, 0.0, math.radians(float(rotation_deg)))
    env = n.new("ShaderNodeTexEnvironment")
    env.name = "Blenduh_HDRI"
    env.location = (-550, 0)
    env.image = image
    env.interpolation = "Linear"
    env.projection = "EQUIRECTANGULAR"
    bg = n.new("ShaderNodeBackground")
    bg.name = "Blenduh_HDRILight"
    bg.location = (-250, 100)
    bg.inputs["Strength"].default_value = max(0.0, float(strength))
    link(tc.outputs["Generated"], mp.inputs["Vector"])
    link(mp.outputs["Vector"], env.inputs["Vector"])
    link(env.outputs["Color"], bg.inputs["Color"])
    hidden = (not background_visible) or background_color is not None
    if hidden:
        col = C.parse_color(background_color if background_color is not None else _HDRI_BG_DEFAULT)
        cam_bg = n.new("ShaderNodeBackground")
        cam_bg.name = "Blenduh_CameraBackdrop"
        cam_bg.location = (-250, -150)
        cam_bg.inputs["Color"].default_value = col
        cam_bg.inputs["Strength"].default_value = 1.0
        lp = n.new("ShaderNodeLightPath")
        lp.location = (-250, 350)
        mix = n.new("ShaderNodeMixShader")
        mix.name = "Blenduh_HDRICameraMix"
        mix.location = (250, 0)
        link(lp.outputs["Is Camera Ray"], mix.inputs["Fac"])
        link(bg.outputs["Background"], mix.inputs[1])      # Fac=0 -> IBL light + reflections
        link(cam_bg.outputs["Background"], mix.inputs[2])  # Fac=1 -> camera backdrop
        link(mix.outputs["Shader"], out.inputs["Surface"])
    else:
        link(bg.outputs["Background"], out.inputs["Surface"])
    world["blenduh_world"] = "hdri"
    world["blenduh_hdri_image"] = image.name
    world["blenduh_hdri_rotation_deg"] = float(rotation_deg)
    world["blenduh_hdri_background_visible"] = not hidden
    return world, env


def _polar(center, k, az_deg, dist, z):
    """Position at azimuth ``az_deg`` (0 = camera side -Y, +az = camera-left -X)."""
    a = math.radians(az_deg)
    return Vector((center.x - math.sin(a) * dist * k, center.y - math.cos(a) * dist * k, center.z + z * k))


def _build_rig(scene, preset, objs, key_azimuth, key_fill_stops, exposure_offset, coll_name,
               prefix, options, preserve_exposure=False):
    center, diag, lo, hi = _subject_frame(objs)
    k = diag / _REF_DIAG
    w = k * k  # watts scale with subject size squared (irradiance at subject constant)
    coll = C.ensure_collection(coll_name)
    removed = _remove_rig(prefix)
    lights, receivers, sky, hdri_info = [], [], None, None
    kept_exposure = float(scene.view_settings.exposure)
    fill_ratio = 2.0 ** (-float(key_fill_stops))
    az = float(key_azimuth)
    P = prefix
    exposure = 0.0
    world_kind = None

    if preset == "softbox_product":
        w = w * _STUDIO_GAIN
        key = _add_light(coll, P + "Key", "AREA", _polar(center, k, az, 2.97, 1.6), center,
                         90.0 * w, kelvin=4800, size=1.4 * k, size_y=1.0 * k, spread_deg=75.0)
        fill = _add_light(coll, P + "Fill", "AREA", _polar(center, k, -(az + 20.0), 3.22, 0.3), center,
                          90.0 * w * fill_ratio, kelvin=7000, size=2.2 * k, size_y=2.2 * k,
                          spread_deg=140.0)
        rim = _add_light(coll, P + "Rim", "AREA", _polar(center, k, -(az + 105.0), 2.72, 1.4), center,
                         160.0 * w, kelvin=6500, size=0.25 * k, size_y=2.0 * k, spread_deg=35.0)
        # v2.0 overhead grazing sheen card: a big soft-gradient card on the camera's mirror ray
        # off flat top plates, hero-linked so the backdrop stays dark (v1.1's overhead disk sat
        # straight above, outside that mirror ray, so flat anodized tops reflected black).
        top_pt = Vector((center.x, center.y, hi.z))
        card_dir = _sheen_card_direction(scene, top_pt)
        # v3.0: as far back as the set allows (in front of any sweep wall); a pulled-in card
        # shrinks with its distance (same angular size) at the same peak radiance (watts ~ area).
        fit = _sheen_card_fit(scene, top_pt, card_dir, _SHEEN_DIST * k, objs) / (_SHEEN_DIST * k)
        top = _add_light(coll, P + "Top", "AREA", top_pt + card_dir * (_SHEEN_DIST * k * fit), top_pt,
                         _SHEEN_WATTS * w * fit * fit * float(options.get("sheen_strength", 1.0)),
                         kelvin=5600, size=_SHEEN_SIZE[0] * k * fit, size_y=_SHEEN_SIZE[1] * k * fit,
                         spread_deg=100.0)
        _gradient_softbox(top, inner=0.0, outer=1.0, sigma=_SHEEN_SIGMA)
        top["blenduh_role"] = "sheen_card"
        top["blenduh_sheen_fit"] = float(fit)
        flag = _negative_fill(coll, P + "NegFill", _polar(center, k, -(az + 120.0), 2.5, 0.2), center,
                              (1.6 * k, 2.0 * k))
        for L, block in ((rim, False), (top, True)):
            rc = _link_to_subject(L, objs, P, blockers=block)
            if rc is not None:
                receivers.append(rc)
        lights += [key, fill, rim, top, flag]
        _world_studio_split(scene, light_strength=float(options.get("dome_strength", 0.2)))
        world_kind = "studio_split"
        exposure = 0.0

    elif preset == "dramatic_rim":
        # Narrow grazing strips BEHIND / beside the subject (azimuth +/-130 deg, elevation
        # ~28 / ~22 deg): on glossy black glass their reflections land on the silhouette (a
        # light at azimuth a mirrors at ~a/2 from the view axis), so the centre stays jet-black.
        w = w * _RIM_GAIN
        g_rim = _RIM_GRADIENT_GAIN
        split = bool(options.get("split", True))
        rim_a = _add_light(coll, P + "RimCool", "AREA", _polar(center, k, 130.0, 2.55, 1.36), center,
                           500.0 * w * g_rim, kelvin=None if split else 6500,
                           color=(0.10, 0.75, 1.0) if split else None,
                           size=0.18 * k, size_y=2.0 * k, spread_deg=45.0)
        rim_b = _add_light(coll, P + "KickerWarm", "AREA", _polar(center, k, -130.0, 2.55, 1.03), center,
                           450.0 * w * g_rim, kelvin=2200 if split else 6500,
                           size=0.18 * k, size_y=2.0 * k, spread_deg=45.0)
        key = _add_light(coll, P + "Key", "AREA", _polar(center, k, az + 30.0, 2.2, 0.25), center,
                         15.0 * w * g_rim, kelvin=4200, size=1.2 * k, size_y=0.8 * k, spread_deg=50.0)
        # v2.0: soft centre-to-edge studio gradients on all three cards (v1.1's hard uniform
        # white rectangles read as pasted-on panels in glossy black volcanic glass).
        _gradient_softbox(key, inner=0.0, outer=1.0)
        for L in (rim_a, rim_b):
            _gradient_softbox(L, inner=0.0, outer=1.0)
            rc = _link_to_subject(L, objs, P)
            if rc is not None:
                receivers.append(rc)
        lights += [rim_a, rim_b, key]
        _world_flat(scene, (0.90, 0.93, 1.0), float(options.get("world_strength", _RIM_WORLD_STRENGTH)))
        world_kind = "flat_dark"
        exposure = 0.0

    elif preset == "window_light":
        el = math.radians(25.0)
        a = math.radians(az)
        sun_dir = Vector((-math.sin(a) * math.cos(el), -math.cos(a) * math.cos(el), math.sin(el)))
        sun = _add_light(coll, P + "Sun", "SUN", center + sun_dir * 4.0 * k, center, 2.5,
                         kelvin=4300, sun_angle_deg=2.0, soft=0.05 * k)
        window = _add_light(coll, P + "Window", "AREA", _polar(center, k, az + 50.0, 2.6, 0.9), center,
                            220.0 * w, kelvin=6200, size=2.0 * k, size_y=1.6 * k, spread_deg=120.0)
        bounce = _add_light(coll, P + "Bounce", "AREA", _polar(center, k, -(az + 60.0), 2.8, 0.2), center,
                            220.0 * w * fill_ratio, kelvin=7500, size=2.5 * k, size_y=2.0 * k,
                            spread_deg=160.0)
        lights += [sun, window, bounce]
        _world_flat(scene, (0.030, 0.029, 0.027), 1.0)
        world_kind = "flat_interior"
        exposure = 0.0

    elif preset in _SKY_RECIPES:
        r = _SKY_RECIPES[preset]
        rot = float(options.get("sun_rotation_deg", az + r["rot_offset"]))
        _, sky = _world_sky(scene, options.get("sun_elevation_deg", r["elevation"]), rot,
                            r["air"], r["aerosol"], r["ozone"], r["sun_disc"], r["sun_size"])
        if preset == "blue_hour":
            _sky_grade(scene, sky, saturation=options.get("saturation", _BLUE_HOUR_SATURATION),
                       horizon_warmth=options.get("horizon_warmth", _BLUE_HOUR_WARMTH))
        world_kind = "sky"
        exposure = r["exposure"]

    elif preset == "hdri":
        unknown = sorted(set(options) - set(_HDRI_OPTIONS))
        if unknown:
            raise TypeError(f"light_rig('hdri'): unknown options {unknown}; valid: {list(_HDRI_OPTIONS)}")
        path = options.get("path")
        fallback = options.get("fallback", "studio_soft")
        rot = float(options.get("rotation_deg", 0.0))
        source, error = None, None
        image = None
        if path is not None:
            try:
                image = _load_hdri(path)
                source = image.filepath
            except (OSError, RuntimeError, ValueError) as exc:
                if fallback not in _HDRI_FALLBACKS:
                    raise
                error = f"{type(exc).__name__}: {exc}"
                print(f"blenduh: light_rig('hdri') could not load {path!r} ({error}); "
                      f"using the procedural {fallback!r} studio")
        if image is None:
            if fallback not in _HDRI_FALLBACKS:
                raise ValueError(f"light_rig('hdri') needs path= or fallback in {list(_HDRI_FALLBACKS)}; "
                                 f"got fallback={fallback!r}")
            image = _studio_ibl_image()
            source = f"procedural:{fallback}"
            rot += az - _HDRI_KEY_AZ  # the procedural key follows key_azimuth
        bg_col = options.get("background_color")
        _, env = _world_hdri(scene, image, strength=float(options.get("strength", 1.0)),
                             rotation_deg=rot,
                             background_visible=bool(options.get("background_visible", True)),
                             background_color=bg_col)
        hdri_info = {"image": image.name, "source": source, "error": error, "rotation_deg": rot,
                     "packed": image.packed_file is not None, "environment": env,
                     "background_visible": bool(scene.world.get("blenduh_hdri_background_visible"))}
        world_kind = "hdri"
        exposure = 0.0

    elif preset == "night_practical":
        practical = _add_light(coll, P + "Practical", "AREA", _polar(center, k, az + 10.0, 1.3, 0.55),
                               center, 30.0 * w, kelvin=2700, size=0.35 * k, shape="DISK",
                               spread_deg=150.0)
        moon = _add_light(coll, P + "MoonRim", "AREA", _polar(center, k, -(az + 120.0), 2.6, 1.3), center,
                          120.0 * w, kelvin=9000, size=0.4 * k, size_y=1.8 * k, spread_deg=45.0)
        rc = _link_to_subject(moon, objs, P)
        if rc is not None:
            receivers.append(rc)
        lights += [practical, moon]
        _world_flat(scene, (0.020, 0.028, 0.060), 1.0)
        world_kind = "flat_night"
        exposure = 0.0
    else:
        raise KeyError(f"Unknown light rig {preset!r}. Valid: {list(LIGHT_RIG_PRESETS)}")

    base_exposure = kept_exposure if preserve_exposure else float(exposure)
    scene.view_settings.exposure = base_exposure + float(exposure_offset)
    scene["blenduh_light_rig"] = preset
    return {
        "preset": preset,
        "lights": lights,
        "light_names": [o.name for o in lights],
        "world": scene.world,
        "world_kind": world_kind,
        "sky": sky,
        "exposure": scene.view_settings.exposure,
        "exposure_preserved": bool(preserve_exposure),
        "preset_exposure": float(exposure),
        "subject": [o.name for o in objs],
        "subject_bounds": (tuple(lo), tuple(hi)),
        "center": tuple(center),
        "scale": k,
        "receivers": receivers,
        "removed_previous": removed,
        "collection": coll.name,
        "hdri": hdri_info,
    }


def light_rig(preset: str, subject=None, key_azimuth: float = 40.0, key_fill_stops: float = 2.0,
              exposure_offset: float = 0.0, collection: str = "LIGHTS", preserve_exposure: bool = False,
              **options) -> dict:
    """Build a physically calibrated lighting rig around ``subject``.

    Presets: ``softbox_product`` (4800 K key, cool fill ``key_fill_stops`` under, hero-linked
    rim strip, hero-linked overhead windowed-Gaussian sheen card just above the camera's mirror
    ray off flat top plates so anodized / brushed tops read satin without clipping chamfers,
    negative-fill flag, split studio world),
    ``dramatic_rim`` (low-key studio, world 0.015: narrow linked teal/orange soft-gradient
    grazing rims at +/-130 deg that keep glossy black glass jet-black in the centre + dim
    raking key; ``split=False`` for neutral), ``window_light`` (warm raking sun + big window softbox + cool bounce),
    ``daylight_arch`` / ``golden_hour`` / ``blue_hour`` (``MULTIPLE_SCATTERING`` sky at
    48 / 5 / -5.5 deg with calibrated exposure -4.3 / -3.0 / +0.6; blue hour is a muted
    slate-indigo twilight, ozone 2.2, graded by ``saturation=0.72`` (1 = raw physical sky) and
    ``horizon_warmth=0.20`` (0..1 warm band in the lowest ~20 deg)), ``night_practical``
    (deep-blue night + warm practical) and ``hdri`` (image-based lighting: ``path=`` .exr /
    .hdr (linear) or .png / .jpg (sRGB), ``strength=1.0``, ``rotation_deg=0.0`` (Mapping Z),
    ``background_visible=True`` (False: an Is Camera Ray mix shows ``background_color`` or
    a dark studio grey to the camera while IBL lighting and reflections stay),
    ``background_color=None``, ``fallback="studio_soft"`` (``path=None`` or an unloadable
    file -> a packed numpy float32 studio: cyclorama dome, warm key softbox following
    ``key_azimuth``, cool fill, rim strip, dark floor; ``fallback=None`` raises); the result's
    ``"hdri"`` entry reports image, source and any load error). Sizes, distances and watts
    scale from the subject's evaluated bounds
    (``subject`` may be an object, a list, or None -> ``hero_objects()`` -> 1 m cube).
    Re-running replaces the previous ``BlenduhLight_*`` rig. ``key_azimuth`` is measured
    from the camera side (-Y) toward camera-left; sky sun rotation follows it.
    Gradient cards use Cycles light node trees (EEVEE shows them as uniform cards).
    ``preserve_exposure=True`` keeps the scene's current view exposure (+ ``exposure_offset``)
    instead of resetting it to the preset baseline.
    Options: ``sun_rotation_deg``, ``sun_elevation_deg``, ``dome_strength``,
    ``sheen_strength`` (softbox_product), ``split``, ``world_strength`` (dramatic_rim),
    ``saturation``, ``horizon_warmth`` (blue_hour), the ``hdri`` keys above.
    """
    key = (preset or "").lower()
    if key not in LIGHT_RIG_PRESETS:
        raise KeyError(f"Unknown light rig {preset!r}. Valid: {list(LIGHT_RIG_PRESETS)}")
    scene = bpy.context.scene
    prefix = options.pop("_prefix", _LIGHT_PREFIX)
    objs = _subject_objects(subject)
    return _build_rig(scene, key, objs, key_azimuth, key_fill_stops, exposure_offset, collection,
                      prefix, options, preserve_exposure=bool(preserve_exposure))


# ---------------------------------------------------------------------------
# 3. Backdrops / set slabs
# ---------------------------------------------------------------------------

BACKDROP_KINDS = ("sweep", "table", "terrace", "ground")
_DEFAULT_BACKDROP_COLOR = "#14161a"


def _sweep_mesh(name, width, depth, height, radius, back_y, segments=24):
    import bmesh
    y0 = back_y - radius
    # Floor -> quarter-round cove (dense, smooth-shaded: no visible horizon seam) -> wall.
    prof = [(back_y - depth, 0.0), (y0, 0.0)]
    for i in range(1, segments + 1):
        a = -math.pi / 2 + (math.pi / 2) * i / segments
        prof.append((y0 + radius * math.cos(a), radius + radius * math.sin(a)))
    prof.append((back_y, height))
    bm = bmesh.new()
    left = [bm.verts.new((-width / 2, y, z)) for y, z in prof]
    right = [bm.verts.new((width / 2, y, z)) for y, z in prof]
    # (+X) x (+Y/+Z) winding -> floor normals +Z, wall normals -Y: facing the subject.
    for i in range(len(prof) - 1):
        bm.faces.new((left[i], right[i], right[i + 1], left[i + 1]))
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    return me


def _slab_mesh(name, sx, sy, thickness):
    import bmesh
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co.x *= sx
        v.co.y *= sy
        v.co.z = v.co.z * thickness - thickness / 2.0  # top face exactly at local z = 0
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    return me


def backdrop(kind: str = "sweep", color=_DEFAULT_BACKDROP_COLOR, size=None, subject=None,
             material_preset=None, collection: str = "SET", name=None):
    """Create a studio backdrop / set slab sized around ``subject`` (idempotent by name).

    ``"sweep"``: seamless cyclorama (floor -> dense quarter-round cove -> wall, smooth
    shaded, solidified) with the floor at z = 0. ``"table"`` / ``"terrace"`` /
    ``"ground"``: thick beveled slabs whose top rests exactly at z = 0 (never a
    zero-thickness plane). ``size`` = width in metres (or ``(w, d, h)`` for the sweep).
    ``material_preset`` (any ``MATERIAL_PRESETS`` key) else a neutral roughness-varied
    paper/set material tinted ``color`` (albedo clamped to >= 0.02).
    """
    kind = (kind or "").lower()
    if kind not in BACKDROP_KINDS:
        raise KeyError(f"Unknown backdrop kind {kind!r}. Valid: {list(BACKDROP_KINDS)}")
    objs = _subject_objects(subject)
    center, diag, lo, hi = _subject_frame(objs)
    s = max(diag, 0.2)
    name = name or f"Backdrop_{kind.capitalize()}"
    C.remove_if_exists(name, "OBJECT")
    C.remove_if_exists(name, "MESH")

    dims = None
    if kind == "sweep":
        if isinstance(size, (list, tuple)):
            width, depth, height = (float(v) for v in size)
        else:
            width = float(size) if size is not None else 8.0 * s
            depth, height = 0.75 * width, 0.5 * width
        radius = min(0.19 * width, 0.9 * height, 0.6 * depth)
        back_y = center.y + 0.375 * depth
        me = _sweep_mesh(name, width, depth, height, radius, back_y)
        ob = bpy.data.objects.new(name, me)
        sol = ob.modifiers.new("Thickness", "SOLIDIFY")
        sol.thickness = 0.01 * width
        sol.offset = -1.0  # grow away from the subject side
        sol.use_even_offset = True
        ob.location = (center.x, 0.0, 0.0)
        dims = (width, depth, height)
    else:
        footprint = max(hi.x - lo.x, hi.y - lo.y, 0.1)
        if kind == "table":
            w_default, thick = max(3.0 * footprint, 0.6), max(0.03, 0.04 * s)
            aspect = 0.6
        elif kind == "terrace":
            w_default, thick = max(8.0 * footprint, 4.0), max(0.12, 0.08 * s)
            aspect = 0.8
        else:  # ground
            w_default, thick = max(30.0 * footprint, 20.0), 0.10
            aspect = 1.0
        width = float(size if size is not None and not isinstance(size, (list, tuple)) else w_default)
        if isinstance(size, (list, tuple)):
            width, depth = float(size[0]), float(size[1])
            thick = float(size[2]) if len(size) > 2 else thick
        else:
            depth = width * aspect
        me = _slab_mesh(name, width, depth, thick)
        ob = bpy.data.objects.new(name, me)
        bev = ob.modifiers.new("Bevel", "BEVEL")
        bev.width = min(0.25 * thick, 0.02 * width)
        bev.segments = 3
        bev.limit_method = "ANGLE"
        bev.harden_normals = False
        C._try_set(bev, "face_strength_mode", "FSTR_AFFECTED")
        ob.location = (center.x, center.y, 0.0)
        dims = (width, depth, thick)

    C.link_to_collection(ob, collection)
    if kind == "sweep":
        C.set_smooth_shading(ob)
    else:
        C.set_smooth_shading(ob, auto_smooth_angle_deg=30.0, weighted_normals=True)
    ob["blenduh_role"] = "backdrop"
    ob["blenduh_backdrop"] = kind

    mat_name = f"{name}_Mat"
    if material_preset:
        kw = {} if color == _DEFAULT_BACKDROP_COLOR else {"color": color}
        mat = create_material(mat_name, material_preset, scale_m=None, **kw)
    else:
        mat = _build_material(mat_name, _BACKDROP_PRESET, "backdrop", color=color,
                              scale_m=0.25 * s)
    ob.data.materials.clear()
    ob.data.materials.append(mat)
    ob["blenduh_dims"] = dims
    return ob


# ---------------------------------------------------------------------------
# 4. Compositor post (zero-warning scene.compositor_effects)
# ---------------------------------------------------------------------------

def compositor_post(scene=None, bloom: float = 0.10, bloom_threshold: float = 1.0,
                    dispersion: float = 0.002, vignette: float = 0.12, contrast: float = 0.0,
                    warm_highlights: bool = False) -> dict:
    """Build the ``BlenduhPost`` compositor effect (Blender 5.3 ``compositor_effects``).

    Chain: Glare ``Bloom`` (Quality High, threshold ``bloom_threshold`` so diffuse whites
    never bloom, Strength ``bloom``; skipped at 0) -> Lens Distortion ``Radial`` with
    ``Dispersion`` and ``Fit=True`` (skipped at 0) -> optional filmlike S-curve
    (``contrast`` in -1..1) -> optional warm-highlight / cool-shadow Lift/Gamma/Gain ->
    resolution-independent ImageCoordinates vignette (``vignette`` = corner darkening).
    Re-running replaces the effect (idempotent). Returns ``{tree, nodes, chain}``.
    """
    scene = C._scene(scene)
    tree, gin, gout = C.get_or_create_compositor_tree(scene, "BlenduhPost")
    nodes, links = tree.nodes, tree.links
    for l in list(links):
        links.remove(l)
    curr = gin.outputs["Image"]
    x = -150
    made, chain = {}, []

    bloom = max(0.0, min(1.0, float(bloom)))
    if bloom > 0.0:
        g = nodes.new("CompositorNodeGlare")
        g.location = (x, 0)
        C.socket_by_id(g, "Type").default_value = "Bloom"
        C.socket_by_id(g, "Quality").default_value = "High"
        C.socket_by_id(g, "Highlights Threshold").default_value = max(0.5, float(bloom_threshold))
        C.socket_by_id(g, "Highlights Smoothness").default_value = 0.25
        C.socket_by_id(g, "Clamp Highlights").default_value = True
        C.socket_by_id(g, "Maximum Highlights").default_value = 12.0
        C.socket_by_id(g, "Strength").default_value = bloom
        C.socket_by_id(g, "Size").default_value = 0.65
        links.new(curr, C.socket_by_id(g, "Image"))
        curr = C.socket_by_id(g, "Image", is_output=True)
        made["glare"] = g
        chain.append("bloom")
        x += 220

    dispersion = max(0.0, min(0.01, float(dispersion)))  # > 0.01 screams 2015 CGI
    if dispersion > 0.0:
        ld = nodes.new("CompositorNodeLensdist")
        ld.location = (x, 0)
        C.socket_by_id(ld, "Type").default_value = "Radial"
        C.socket_by_id(ld, "Distortion").default_value = 0.0
        C.socket_by_id(ld, "Dispersion").default_value = dispersion
        C.socket_by_id(ld, "Jitter").default_value = False
        C.socket_by_id(ld, "Fit").default_value = True
        links.new(curr, C.socket_by_id(ld, "Image"))
        curr = C.socket_by_id(ld, "Image", is_output=True)
        made["lensdist"] = ld
        chain.append("dispersion")
        x += 220

    contrast = max(-1.0, min(1.0, float(contrast)))
    if abs(contrast) > 1e-6:
        cr = nodes.new("CompositorNodeCurveRGB")
        cr.location = (x, 0)
        cr.mapping.tone = "FILMLIKE"
        comb = cr.mapping.curves[3]
        d = 0.06 * contrast
        comb.points.new(0.25, 0.25 - d)
        comb.points.new(0.75, 0.75 + d)
        cr.mapping.update()
        links.new(curr, C.socket_by_id(cr, "Image"))
        curr = C.socket_by_id(cr, "Image", is_output=True)
        made["curve"] = cr
        chain.append("contrast")
        x += 240

    if warm_highlights:
        cb = nodes.new("CompositorNodeColorBalance")
        cb.location = (x, 0)
        C.socket_by_id(cb, "Type").default_value = "Lift/Gamma/Gain"
        C.socket_by_id(cb, "Fac").default_value = 1.0
        C.socket_by_id(cb, "Color Lift").default_value = (0.985, 0.995, 1.02, 1.0)   # cool shadows
        C.socket_by_id(cb, "Color Gain").default_value = (1.025, 1.005, 0.975, 1.0)  # warm highlights
        links.new(curr, C.socket_by_id(cb, "Image"))
        curr = C.socket_by_id(cb, "Image", is_output=True)
        made["color_balance"] = cb
        chain.append("warm_highlights")
        x += 240

    vignette = max(0.0, min(0.6, float(vignette)))
    if vignette > 0.0:
        ic = nodes.new("CompositorNodeImageCoordinates")
        ic.location = (x, -300)
        links.new(curr, ic.inputs["Image"])
        sub = nodes.new("ShaderNodeVectorMath")
        sub.operation = "SUBTRACT"
        sub.location = (x + 180, -300)
        sub.inputs[1].default_value = (0.5, 0.5, 0.0)
        links.new(ic.outputs["Normalized"], sub.inputs[0])
        vlen = nodes.new("ShaderNodeVectorMath")
        vlen.operation = "LENGTH"
        vlen.location = (x + 360, -300)
        links.new(sub.outputs["Vector"], vlen.inputs[0])
        vmr = nodes.new("ShaderNodeMapRange")
        vmr.interpolation_type = "SMOOTHSTEP"
        vmr.clamp = True
        vmr.location = (x + 540, -300)
        vmr.inputs["From Min"].default_value = 0.35
        vmr.inputs["From Max"].default_value = 0.78
        vmr.inputs["To Min"].default_value = 1.0
        vmr.inputs["To Max"].default_value = 1.0 - vignette
        links.new(vlen.outputs["Value"], vmr.inputs["Value"])
        vmix = C.new_mix_node(tree, data_type="RGBA", blend_type="MULTIPLY", factor=1.0,
                              location=(x + 720, 0))
        links.new(curr, C.mix_socket(vmix, "A_Color"))
        links.new(vmr.outputs["Result"], C.mix_socket(vmix, "B_Color"))
        curr = C.mix_socket(vmix, "Result_Color")
        made["vignette"] = vmix
        chain.append("vignette")
        x += 900

    gout.location = (x + 100, 0)
    links.new(curr, gout.inputs["Image"])
    scene.render.use_compositing = True
    return {"tree": tree, "nodes": made, "chain": chain, "effect": "BlenduhPost"}


# ---------------------------------------------------------------------------
# 5. Audits
# ---------------------------------------------------------------------------

def _principled_of(mat):
    """The Principled BSDF feeding the output (read-only: never creates nodes)."""
    tree = mat.node_tree
    if tree is None:
        return None
    outs = [n for n in tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial"]
    out = next((n for n in outs if n.is_active_output), outs[0] if outs else None)
    if out is not None and out.inputs["Surface"].is_linked:
        src = out.inputs["Surface"].links[0].from_node
        if src.bl_idname == "ShaderNodeBsdfPrincipled":
            return src
    return next((n for n in tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)


def _sock_val(bsdf, name, default=0.0):
    s = _find_socket(bsdf, name)
    if s is None:
        return default, False
    v = s.default_value
    try:
        v = tuple(v)
    except TypeError:
        pass
    return v, s.is_linked


def _open_or_flat(obj) -> dict:
    """Evaluated mesh: boundary-edge count + min bbox extent (zero-thickness check)."""
    dg = bpy.context.evaluated_depsgraph_get()
    ob = obj.evaluated_get(dg)
    me = ob.to_mesh()
    try:
        ne = len(me.edges)
        nl = len(me.loops)
        boundary = 0
        if ne and nl:
            ei = np.empty(nl, dtype=np.int64)
            me.loops.foreach_get("edge_index", ei)
            boundary = int((np.bincount(ei, minlength=ne) == 1).sum())
        n = len(me.vertices)
        extent = 0.0
        if n:
            co = np.empty(n * 3)
            me.vertices.foreach_get("co", co)
            co = co.reshape(n, 3) * np.array(obj.matrix_world.to_scale())
            extent = float((co.max(0) - co.min(0)).min())
    finally:
        ob.to_mesh_clear()
    return {"boundary_edges": boundary, "min_extent": extent}


def audit_materials(targets=None) -> dict:
    """Per-material verdict for the visible hero objects (default ``hero_objects()``).

    FAIL ``MAT_MISSING`` (hero mesh without material), ``MAT_ILLEGAL_ALBEDO`` (opaque
    dielectric Base Color luminance > 0.88 or < 0.012), ``MAT_MID_METALLIC`` (unlinked
    0.1 < Metallic < 0.9), ``MAT_ZERO_THICK_GLASS`` (Transmission > 0.3 on an open /
    zero-thickness mesh without Thin Wall). WARN ``MAT_FLAT_ROUGHNESS`` (non-emissive,
    unlinked constant Roughness in 0.25..0.75: the flat CG plastic trap) and
    ``MAT_SINGLE_HERO`` (several hero objects sharing one material).
    """
    objs = _subject_objects(targets)
    objs = [o for o in objs if o.type in {"MESH", "CURVE", "SURFACE", "META", "FONT"}
            and not o.hide_render and o.visible_get()]
    fails, warns = [], []
    per_mat, mat_users = {}, {}
    checked = set()
    for obj in objs:
        mats = [s.material for s in obj.material_slots if s.material is not None]
        if not mats:
            fails.append({"code": "MAT_MISSING", "object": obj.name, "value": 0, "limit": ">= 1",
                          "fix": f"B.material(bpy.data.objects[{obj.name!r}], 'plastic_matte')"})
            continue
        for mat in mats:
            mat_users.setdefault(mat.name, []).append(obj.name)
            bsdf = _principled_of(mat)
            emissive = False
            info = {"objects": mat_users[mat.name], "principled": bsdf is not None}
            if bsdf is not None:
                es, es_l = _sock_val(bsdf, "Emission Strength", 0.0)
                ec, ec_l = _sock_val(bsdf, "Emission Color", (0, 0, 0, 1))
                emissive = es_l or (es > 0.0 and (ec_l or max(ec[:3]) > 0.0))
                tw, tw_l = _sock_val(bsdf, "Transmission Weight", 0.0)
                transmissive = tw_l or tw > 0.3
                thin, thin_l = _sock_val(bsdf, "Thin Wall", False)
                met, met_l = _sock_val(bsdf, "Metallic", 0.0)
                rough, rough_l = _sock_val(bsdf, "Roughness", 0.5)
                base, base_l = _sock_val(bsdf, "Base Color", (0.8, 0.8, 0.8, 1))
                y = _lum(base) if not base_l else None
                info.update(emissive=bool(emissive), transmission=float(tw), metallic=float(met),
                            metallic_linked=met_l, roughness=float(rough), roughness_linked=rough_l,
                            albedo_lum=y, thin_wall=bool(thin))
                # zero-thickness glass is per object (same material can be fine elsewhere)
                if transmissive and not (thin or thin_l):
                    geo = _open_or_flat(obj) if obj.type == "MESH" else {"boundary_edges": 0, "min_extent": 1.0}
                    if geo["boundary_edges"] > 0 or geo["min_extent"] < 1e-4:
                        fails.append({"code": "MAT_ZERO_THICK_GLASS", "object": obj.name,
                                      "value": geo["boundary_edges"], "limit": "closed + thick or Thin Wall",
                                      "fix": f"B.material(obj, '{C.get_tag(mat, 'preset', 'clear_glass')}', thin_wall=True) or Solidify"})
                if mat.name in checked:
                    continue
                checked.add(mat.name)
                if not met_l and 0.1 < met < 0.9:
                    fails.append({"code": "MAT_MID_METALLIC", "object": mat.name, "value": round(met, 3),
                                  "limit": "0 or 1", "fix": "Metallic is binary: use 0.0 or 1.0 (or a mask texture)"})
                opaque_dielectric = (met < 0.5 or met_l) and not transmissive and not emissive
                if opaque_dielectric and y is not None and (y > 0.88 or y < 0.012):
                    fails.append({"code": "MAT_ILLEGAL_ALBEDO", "object": mat.name, "value": round(y, 4),
                                  "limit": "0.012..0.88",
                                  "fix": "Use real-world albedo 0.02-0.85 (B.material clamps it)"})
                if not emissive and not rough_l and 0.25 <= rough <= 0.75:
                    warns.append({"code": "MAT_FLAT_ROUGHNESS", "object": mat.name, "value": round(rough, 3),
                                  "limit": "textured",
                                  "fix": "B.material(obj, '<preset>', smudge=0.15) (procedural roughness breakup)"})
            per_mat[mat.name] = info
    if len(objs) >= 2 and len(mat_users) == 1:
        only = next(iter(mat_users))
        warns.append({"code": "MAT_SINGLE_HERO", "object": only, "value": len(objs), "limit": ">= 2 materials",
                      "fix": "Give parts contrasting materials (metal vs rubber vs glass)"})
    stats = {"objects": len(objs), "materials": per_mat, "unique_materials": len(mat_users)}
    return C.make_verdict(fails, warns, stats)


def _world_info(scene) -> dict:
    """Estimate how much light the world contributes (camera-only branches excluded)."""
    world = scene.world
    info = {"kind": "none", "light_lum": 0.0, "sky": False, "sun_elevation_deg": None}
    if world is None or world.node_tree is None:
        return info
    tree = world.node_tree
    sky = next((n for n in tree.nodes if n.bl_idname == "ShaderNodeTexSky"), None)
    if sky is not None:
        info.update(kind="sky", sky=True, light_lum=10.0,
                    sun_elevation_deg=math.degrees(sky.sun_elevation),
                    sky_type=sky.sky_type)
        return info
    camera_only = set()
    for mix in (n for n in tree.nodes if n.bl_idname == "ShaderNodeMixShader"):
        fac = mix.inputs[0]
        if fac.is_linked and fac.links[0].from_node.bl_idname == "ShaderNodeLightPath" \
                and fac.links[0].from_socket.name == "Is Camera Ray" and mix.inputs[2].is_linked:
            camera_only.add(mix.inputs[2].links[0].from_node.name)
    best = 0.0
    for bg in (n for n in tree.nodes if n.bl_idname == "ShaderNodeBackground"):
        if bg.name in camera_only:
            continue
        strength = bg.inputs["Strength"].default_value
        col = bg.inputs["Color"]
        if col.is_linked:
            src = col.links[0].from_node
            if src.bl_idname == "ShaderNodeValToRGB":
                lum = float(np.mean([_lum(e.color) for e in src.color_ramp.elements]))
            elif src.bl_idname == "ShaderNodeTexEnvironment":
                lum = 0.5
                info["kind"] = "hdri"
            else:
                lum = 0.5
        else:
            lum = _lum(col.default_value)
        best = max(best, lum * strength)
    if info["kind"] == "none":
        info["kind"] = "background"
    info["light_lum"] = best
    return info


def audit_lighting(scene=None, subject=None) -> dict:
    """Lighting verdict: light count vs world, hard 0-size lights, factory 1000 W point,
    world washout, key/fill ratio and exposure sanity (incl. calibrated sky exposures)."""
    scene = C._scene(scene)
    lights = [o for o in scene.objects if o.type == "LIGHT" and not o.hide_render]
    world = _world_info(scene)
    exposure = float(scene.view_settings.exposure)
    fails, warns = [], []

    if not lights and not world["sky"] and world["light_lum"] < 0.1:
        fails.append({"code": "LIGHT_NONE", "object": scene.name, "value": round(world["light_lum"], 4),
                      "limit": ">= 1 light or bright world", "fix": "B.light_rig('softbox_product', subject=hero)"})
    elif not lights and not world["sky"]:
        warns.append({"code": "LIGHT_WORLD_ONLY", "object": scene.name, "value": round(world["light_lum"], 3),
                      "limit": "key light", "fix": "Add a shaped key: B.light_rig('softbox_product')"})

    for o in lights:
        ld = o.data
        if ld.type in ("POINT", "SPOT") and getattr(ld, "shadow_soft_size", 0.0) < 0.005:
            warns.append({"code": "LIGHT_HARD_ZERO_SIZE", "object": o.name,
                          "value": round(ld.shadow_soft_size, 4), "limit": ">= 0.005 m",
                          "fix": f"bpy.data.objects[{o.name!r}].data.shadow_soft_size = 0.1"})
        elif ld.type == "AREA" and ld.size < 0.005:
            warns.append({"code": "LIGHT_HARD_ZERO_SIZE", "object": o.name, "value": round(ld.size, 4),
                          "limit": ">= 0.005 m", "fix": "Give the area light a real size"})
    if len(lights) == 1 and lights[0].data.type == "POINT" and abs(lights[0].data.energy - 1000.0) < 1e-3:
        warns.append({"code": "LIGHT_DEFAULT_POINT", "object": lights[0].name, "value": 1000.0,
                      "limit": "shaped rig", "fix": "Replace the factory light: B.light_rig('softbox_product')"})

    if not world["sky"] and world["light_lum"] > 1.0:
        fails.append({"code": "LIGHT_WORLD_WASHOUT", "object": scene.world.name if scene.world else "-",
                      "value": round(world["light_lum"], 3), "limit": "<= 1.0",
                      "fix": "Lower world strength (0.1-0.3) and light with shaped sources"})
    elif not world["sky"] and lights and world["light_lum"] > 0.6:
        warns.append({"code": "LIGHT_WORLD_WASHOUT", "object": scene.world.name if scene.world else "-",
                      "value": round(world["light_lum"], 3), "limit": "<= 0.6",
                      "fix": "A flat bright world kills contrast; use the split studio dome (0.2)"})

    # Key/fill: approximate irradiance at the subject centre from each unlinked light.
    objs = _subject_objects(subject)
    center = _subject_frame(objs)[0]
    irr = []
    for o in lights:
        ld = o.data
        if o.light_linking.receiver_collection is not None or ld.type == "SUN":
            continue
        off = o.matrix_world.translation - center
        d2 = max(off.length_squared, 1e-4)
        e = ld.energy * (2.0 ** getattr(ld, "exposure", 0.0)) / (4.0 * math.pi * d2)
        horiz = Vector((off.x, off.y, 0.0))
        side = horiz.length > 0.5 * off.length  # elevation < 60 deg: a side light, not a top
        irr.append((e, o.name, horiz, side))
    irr.sort(key=lambda t: -t[0])
    ratio, fill_name = None, None
    if irr:
        key_e, key_name, key_h, _ = irr[0]
        # Fill = strongest SIDE light > 45 deg around from the key (tops/rims don't count).
        opp = [t for t in irr[1:] if t[3] and key_h.length > 1e-6
               and key_h.normalized().dot(t[2].normalized()) < math.cos(math.radians(45.0))]
        if opp and opp[0][0] > 0:
            ratio, fill_name = key_e / opp[0][0], opp[0][1]
            if ratio < 1.5:
                warns.append({"code": "LIGHT_FLAT_RATIO", "object": key_name, "value": round(ratio, 2),
                              "limit": ">= 1.5 (key:fill)",
                              "fix": f"Drop {fill_name} 1.5-2.5 stops below the key"})

    if world["sky"]:
        el = world["sun_elevation_deg"]
        expect = -4.3 if el >= 20 else (-3.0 if el >= 0 else 0.6)
        if abs(exposure - expect) > 2.0:
            warns.append({"code": "LIGHT_EXPOSURE_SKY", "object": scene.name, "value": round(exposure, 2),
                          "limit": f"{expect:+.1f} +/- 2 EV (sun {el:.0f} deg)",
                          "fix": f"scene.view_settings.exposure = {expect}"})
    elif abs(exposure) > 4.0:
        warns.append({"code": "LIGHT_EXPOSURE_EXTREME", "object": scene.name, "value": round(exposure, 2),
                      "limit": "-4..+4 EV", "fix": "Fix light levels instead of extreme view exposure"})

    stats = {"lights": len(lights), "light_names": [o.name for o in lights], "world": world,
             "exposure": exposure, "key_fill_ratio": ratio, "fill_light": fill_name,
             "rig": C.get_tag(scene, "light_rig")}
    return C.make_verdict(fails, warns, stats)


# ---------------------------------------------------------------------------
# 6. Shaderball calibration sheet
# ---------------------------------------------------------------------------

_TILE_PX = {"draft": 256, "review": 384, "final": 512}


def _shaderball(name, coll):
    import bmesh
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=64, v_segments=32, radius=0.5)
    for v in bm.verts:
        v.co.z += 0.5
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    coll.objects.link(ob)
    C.set_smooth_shading(ob)
    return ob


def render_calibration_sheet(preset_names=None, output_path=None, quality: str = "draft",
                             light_preset: str = "softbox_product") -> dict:
    """Render a labelled shaderball grid of material presets (CI / preset verification).

    Builds an isolated temporary scene (the user's scene, rig and backdrop are untouched),
    renders one sphere per preset on a sweep under ``light_preset``, composes a labelled
    grid with a 3-char view token, saves ``output_path`` (PNG) and cleans up. Returns
    ``{path, presets, token, tile_px, seconds, tiles: {preset: {mean, p50}}}``.
    """
    names = list(preset_names) if preset_names else list(MATERIAL_PRESETS)
    bad = [n for n in names if n not in MATERIAL_PRESETS]
    if bad:
        raise KeyError(f"Unknown presets {bad}. Valid: {sorted(MATERIAL_PRESETS)}")
    tier = (quality or "draft").lower()
    if tier not in C.QUALITY_TIERS:
        raise ValueError(f"quality must be one of {list(C.QUALITY_TIERS)}")
    if output_path is None:
        output_path = os.path.join(tempfile.mkdtemp(prefix="blenduh_calib_"), "calibration_sheet.png")
    output_path = os.path.abspath(output_path)
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    tile = _TILE_PX[tier]

    win = bpy.context.window
    prev_scene = bpy.context.scene
    user_engine = prev_scene.render.engine
    scn = bpy.data.scenes.new("BlenduhCalib")
    scn.world = bpy.data.worlds.new("BlenduhCalib_World")
    pre = "BlenduhCalib_"
    t0 = time.time()
    tiles, labels, tile_stats = [], [], {}
    try:
        if win is not None:
            win.scene = scn
        eng = user_engine if user_engine in ("CYCLES", "BLENDER_EEVEE") else "CYCLES"
        C.configure_render_engine(scn, engine=eng, quality=tier, resolution=(tile, tile))
        C.configure_color_management(scn, look="AgX - Medium High Contrast")
        hero_coll = C.ensure_collection(pre + "HERO")
        ball = _shaderball(pre + "Ball", hero_coll)
        backdrop("sweep", color="#2a2c30", subject=ball, collection=pre + "SET", name=pre + "Sweep")
        light_rig(light_preset, subject=ball, collection=pre + "LIGHTS", _prefix=pre + "Light_")
        cam_data = bpy.data.cameras.new(pre + "Cam")
        cam_data.lens = 70.0
        cam = bpy.data.objects.new(pre + "Cam", cam_data)
        hero_coll.objects.link(cam)
        cam.location = Vector((0.0, -3.6, 1.15))
        _aim(cam, (0.0, 0.0, 0.5))
        scn.camera = cam
        for i, pname in enumerate(names):
            mat = create_material(f"{pre}{pname}", pname, use_textures=True)
            if ball.data.materials:
                ball.data.materials[0] = mat
            else:
                ball.data.materials.append(mat)
            path = os.path.join(os.path.dirname(output_path), f".calib_{i:02d}_{pname}.png")
            scn.render.filepath = path
            if win is not None:
                bpy.ops.render.render(write_still=True)
            else:  # pragma: no cover - no window (unusual)
                with bpy.context.temp_override(scene=scn, view_layer=scn.view_layers[0]):
                    bpy.ops.render.render(write_still=True)
            img = C.load_image_rgba_u8(path)
            lum = (0.2126 * img[..., 0] + 0.7152 * img[..., 1] + 0.0722 * img[..., 2]) / 255.0
            tile_stats[pname] = {"mean": float(lum.mean()), "p50": float(np.median(lum))}
            tiles.append(img)
            labels.append(pname.upper().replace("_", " "))
            try:
                os.remove(path)
            except OSError:
                pass
        token = C.generate_view_token()
        cols = min(len(tiles), 7 if len(tiles) > 12 else 4)
        grid = C.compose_grid(tiles, cols=cols, labels=labels, token=token,
                              header=f"BLENDUH MATERIAL CALIBRATION  {len(tiles)} PRESETS  {light_preset.upper()}")
        C.save_rgba_u8_png(grid, output_path)
    finally:
        if win is not None:
            win.scene = prev_scene
        for ob in [o for o in bpy.data.objects if o.name.startswith(pre)]:
            C.remove_if_exists(ob.name, "OBJECT")  # also frees its unused mesh/light/camera
        for attr in ("meshes", "lights", "cameras"):
            dcoll = getattr(bpy.data, attr)
            for d in [d for d in dcoll if d.name.startswith(pre) and d.users == 0]:
                dcoll.remove(d)
        for m in [m for m in bpy.data.materials if m.name.startswith(pre) and m.users == 0]:
            bpy.data.materials.remove(m)
        for c in [c for c in bpy.data.collections if c.name.startswith(pre)]:
            bpy.data.collections.remove(c)
        world = scn.world
        bpy.data.scenes.remove(scn)
        if world is not None and world.users == 0:
            bpy.data.worlds.remove(world)
    return {"path": output_path, "presets": names, "token": token, "tile_px": tile,
            "seconds": round(time.time() - t0, 2), "tiles": tile_stats, "light_preset": light_preset}
