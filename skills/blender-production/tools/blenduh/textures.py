"""blenduh.textures — Tool 2: metre-scaled procedural PBR patterns for Blender 5.x.

Everything here builds plain Shader Node graphs with verified Blender 5.3.1 APIs:

* Noise-family detail uses ``ShaderNodeTexNoise`` (FBM / ridged / hetero types; the old
  standalone fractal node no longer exists in 5.x).
* Every blend uses ``ShaderNodeMix`` through ``_compat.new_mix_node`` / ``_compat.mix_socket``
  with an explicitly set ``Factor`` (a Python-created Mix node defaults to Factor = 1.0).
* Node trees come from ``_compat.ensure_material_nodes`` (no deprecated material flags).

Scale convention: feature sizes are in **metres**. Object coordinates feed a Mapping node,
and each texture node gets ``Scale = 1 / feature_size_m``, so a 5 mm wood ring stays 5 mm on
any unit-scale object. Apply object scale first (``_compat.apply_scale``), because object space
ignores it. ``coords="UV"`` / ``"GENERATED"`` treat one coordinate unit as ``uv_size_m`` metres.
``uv_dot_grid`` works in UV space by design (``repeat_u`` x ``repeat_v`` cells per UV tile).

Public API (re-exported flat by ``import blenduh as B``):

* ``add_mapping_coords(mat, coord_type, scale_m, rotation_deg, scale_xyz)``
* ``add_edge_wear_mask(mat, radius, ao_distance, noise_scale_m, strength)``
* ``add_imperfections(mat, wear, smudge, dust, scale_m)``
* ``build_pbr_pattern(mat, pattern, **params)`` and ``pattern_params(pattern)``
* ``PATTERN_NAMES``
"""

from __future__ import annotations

import math

try:
    import bpy
except ImportError:  # pragma: no cover - only outside Blender
    bpy = None

from ._compat import (
    ensure_material_nodes,
    get_bsdf,
    mix_socket,
    new_mix_node,
    parse_color,
)

__all__ = [
    "PATTERN_NAMES",
    "add_mapping_coords",
    "add_edge_wear_mask",
    "add_imperfections",
    "build_pbr_pattern",
    "pattern_params",
]

PATTERN_NAMES = (
    "brushed_metal",
    "anodized_grain",
    "ceramic_glaze",
    "weathered_stone",
    "concrete",
    "wood_grain",
    "woven_fabric",
    "wet_surface",
    "frosted_glass",
    "obsidian_magma",
    "uv_dot_grid",
)

_COORD_OUTPUTS = {"OBJECT": "Object", "UV": "UV", "GENERATED": "Generated"}
_SEED_STEP = (17.3, 31.7, 47.1)

# ---------------------------------------------------------------------------
# Socket helpers
# ---------------------------------------------------------------------------


def _available(sock) -> bool:
    if hasattr(sock, "is_unavailable"):
        return not sock.is_unavailable
    return bool(getattr(sock, "enabled", True))


def _sock(sockets, key):
    """Socket by index, identifier ('A_Color', 'Orientation 2D', 'Fac'), or available name."""
    if isinstance(key, int):
        return sockets[key]
    for s in sockets:
        if s.identifier == key:
            return s
    for s in sockets:
        if s.name == key and _available(s):
            return s
    for s in sockets:
        if s.name == key:
            return s
    names = [f"{s.identifier}({s.name})" for s in sockets]
    raise KeyError(f"no socket {key!r}; available: {names}")


def _is_socket(value) -> bool:
    return bpy is not None and isinstance(value, bpy.types.NodeSocket)


def _rgb(color) -> tuple:
    """Linear RGB 3-tuple from hex (sRGB) or a linear 3/4-tuple."""
    return tuple(parse_color(color)[:3])


def _scale_rgb(color, k) -> tuple:
    c = _rgb(color)
    if isinstance(k, (int, float)):
        k = (k, k, k)
    return tuple(min(1.0, max(0.0, c[i] * k[i])) for i in range(3))


def _as_material(mat):
    if isinstance(mat, str):
        found = bpy.data.materials.get(mat)
        return found if found is not None else bpy.data.materials.new(mat)
    if bpy is not None and isinstance(mat, bpy.types.Material):
        return mat
    raise TypeError(f"expected a bpy.types.Material or material name, got {type(mat).__name__}")


# ---------------------------------------------------------------------------
# Tiny graph builder
# ---------------------------------------------------------------------------


class _Graph:
    """Node-graph sugar bound to one material tree. Enum props are set before linking."""

    def __init__(self, mat):
        self.mat = mat
        self.tree = ensure_material_nodes(mat)
        self.nodes = self.tree.nodes
        self.links = self.tree.links

    # -- core ------------------------------------------------------------
    def node(self, idname, inputs=None, label=None, **props):
        n = self.nodes.new(idname)
        for k, v in props.items():
            setattr(n, k, v)
        if label:
            n.label = label
        for k, v in (inputs or {}).items():
            self.set(n, k, v)
        return n

    def assign(self, sock, value):
        if _is_socket(value):
            self.links.new(value, sock)
            return sock
        stype = sock.type
        if stype == "RGBA":
            sock.default_value = parse_color(value)
        elif stype in ("VECTOR", "ROTATION") or (
                hasattr(sock, "default_value") and hasattr(sock.default_value, "__len__")
                and not isinstance(value, str)):
            n = len(sock.default_value)
            if isinstance(value, (int, float)):
                sock.default_value = tuple([float(value)] * n)
            else:
                vals = [float(x) for x in value]
                sock.default_value = tuple((vals + [0.0] * n)[:n])
        elif stype == "BOOLEAN":
            sock.default_value = bool(value)
        elif stype == "INT":
            sock.default_value = int(value)
        else:
            sock.default_value = float(value)
        return sock

    def set(self, node, key, value):
        return self.assign(_sock(node.inputs, key), value)

    def take_input(self, node, key):
        """Return what currently drives ``node.inputs[key]`` (socket or value), unlinking it."""
        sock = _sock(node.inputs, key)
        if sock.is_linked:
            link = sock.links[0]
            src = link.from_socket
            self.links.remove(link)
            return src
        if not hasattr(sock, "default_value"):
            return None
        v = sock.default_value
        return tuple(v) if hasattr(v, "__len__") else v

    # -- math ------------------------------------------------------------
    def m(self, op, a, b=None, c=None, clamp=False):
        n = self.node("ShaderNodeMath", operation=op, use_clamp=clamp)
        for i, v in enumerate((a, b, c)):
            if v is not None:
                self.set(n, i, v)
        return n.outputs[0]

    def clamp01(self, x):
        return self.m("ADD", x, 0.0, clamp=True)

    def v(self, op, a, b=None, c=None, scale=None):
        n = self.node("ShaderNodeVectorMath", operation=op)
        for i, val in enumerate((a, b, c)):
            if val is not None:
                self.set(n, i, val)
        if scale is not None:
            self.set(n, "Scale", scale)
        key = "Value" if op in ("DOT_PRODUCT", "LENGTH", "DISTANCE") else "Vector"
        return _sock(n.outputs, key)

    def mr(self, x, fmin, fmax, tmin=0.0, tmax=1.0, interp="LINEAR", clamp=True):
        n = self.node("ShaderNodeMapRange", data_type="FLOAT", interpolation_type=interp, clamp=clamp)
        for i, val in enumerate((x, fmin, fmax, tmin, tmax)):
            self.set(n, i, val)
        return _sock(n.outputs, "Result")

    def wsum(self, *terms, bias=0.0, clamp=False):
        """bias + sum(w * x) over (x, w) pairs."""
        acc = None
        for x, w in terms:
            acc = self.m("MULTIPLY_ADD", x, w, bias if acc is None else acc)
        if clamp:
            acc = self.clamp01(acc)
        return acc

    # -- mix -------------------------------------------------------------
    def _mix(self, data_type, fac, a, b, blend="MIX", clamp_result=False):
        f = 0.5 if _is_socket(fac) else float(fac)
        n = new_mix_node(self.tree, data_type=data_type, blend_type=blend, factor=f,
                         clamp_result=clamp_result)
        if _is_socket(fac):
            self.links.new(fac, mix_socket(n, "Factor"))
        self.assign(mix_socket(n, "A"), a)
        self.assign(mix_socket(n, "B"), b)
        return mix_socket(n, "Result")

    def mixf(self, fac, a, b):
        return self._mix("FLOAT", fac, a, b)

    def mixc(self, fac, a, b, blend="MIX", clamp_result=False):
        return self._mix("RGBA", fac, a, b, blend=blend, clamp_result=clamp_result)

    def mixv(self, fac, a, b):
        return self._mix("VECTOR", fac, a, b)

    def ramp(self, fac, stops):
        n = self.node("ShaderNodeValToRGB")
        cr = n.color_ramp
        while len(cr.elements) > len(stops):
            cr.elements.remove(cr.elements[-1])
        while len(cr.elements) < len(stops):
            cr.elements.new(0.5)
        for el, (pos, col) in zip(cr.elements, stops):
            el.position = float(pos)
            el.color = parse_color(col)
        self.set(n, "Fac", fac)
        return _sock(n.outputs, "Color")

    # -- textures (sizes in coordinate units, i.e. metres for blenduh coords) --
    def noise(self, vec, size, detail=2.0, rough=0.5, lac=2.0, distortion=0.0, ntype="FBM",
              normalize=True, offset=None, gain=None):
        n = self.node("ShaderNodeTexNoise", noise_type=ntype, noise_dimensions="3D",
                      normalize=normalize)
        self.set(n, "Vector", vec)
        for k, val in (("Scale", 1.0 / max(size, 1e-6)), ("Detail", detail), ("Roughness", rough),
                       ("Lacunarity", lac), ("Distortion", distortion)):
            self.set(n, k, val)
        if offset is not None:
            self.set(n, "Offset", offset)
        if gain is not None:
            self.set(n, "Gain", gain)
        return n

    def fac(self, noise_node):
        return _sock(noise_node.outputs, "Fac")

    def voronoi(self, vec, size, feature="F1", randomness=1.0, detail=0.0, rough=0.5):
        n = self.node("ShaderNodeTexVoronoi", feature=feature, distance="EUCLIDEAN",
                      voronoi_dimensions="3D")
        self.set(n, "Vector", vec)
        for k, val in (("Scale", 1.0 / max(size, 1e-6)), ("Detail", detail), ("Roughness", rough),
                       ("Randomness", randomness)):
            self.set(n, k, val)
        return n

    def bump(self, height, strength, distance, normal=None, filter_width=0.1):
        n = self.node("ShaderNodeBump")
        self.set(n, "Height", height)
        self.set(n, "Strength", strength)
        self.set(n, "Distance", distance)
        self.set(n, "Filter Width", filter_width)
        if normal is not None:
            self.set(n, "Normal", normal)
        return _sock(n.outputs, "Normal")

    def sep(self, vec):
        return self.node("ShaderNodeSeparateXYZ", inputs={"Vector": vec})

    def comb(self, x, y, z):
        return _sock(self.node("ShaderNodeCombineXYZ", inputs={"X": x, "Y": y, "Z": z}).outputs, "Vector")

    def red(self, color):
        n = self.node("ShaderNodeSeparateColor", mode="RGB", inputs={"Color": color})
        return _sock(n.outputs, "Red")

    def white1d(self, w):
        n = self.node("ShaderNodeTexWhiteNoise", noise_dimensions="1D", inputs={"W": w})
        return _sock(n.outputs, "Value")

    def stretch(self, vec, sizes):
        """Per-axis feature sizes (metres) -> vector in feature units (use texture Scale 1)."""
        return self.v("MULTIPLY", vec, tuple(1.0 / max(s, 1e-6) for s in sizes))


def _mapping(g, coord_type="OBJECT", scale_xyz=(1.0, 1.0, 1.0), rotation_deg=(0.0, 0.0, 0.0),
             location=(0.0, 0.0, 0.0)):
    key = str(coord_type).upper()
    if key not in _COORD_OUTPUTS:
        raise ValueError(f"coord_type must be one of {sorted(_COORD_OUTPUTS)}; got {coord_type!r}")
    tc = g.node("ShaderNodeTexCoord")
    mp = g.node("ShaderNodeMapping", vector_type="POINT")
    g.links.new(_sock(tc.outputs, _COORD_OUTPUTS[key]), _sock(mp.inputs, "Vector"))
    g.set(mp, "Location", tuple(float(c) for c in location))
    g.set(mp, "Rotation", tuple(math.radians(float(a)) for a in rotation_deg))
    g.set(mp, "Scale", tuple(float(s) for s in scale_xyz))
    return tc, mp, _sock(mp.outputs, "Vector")


# ---------------------------------------------------------------------------
# Automatic layout
# ---------------------------------------------------------------------------

_COL_W = 260
_ROW_GAP = 30


def _node_height(n) -> float:
    ins = sum(1 for s in n.inputs if _available(s) and not getattr(s, "hide", False))
    outs = sum(1 for s in n.outputs if _available(s) and not getattr(s, "hide", False))
    extra = 120 if n.bl_idname == "ShaderNodeValToRGB" else 0
    return 60 + 22 * (ins + outs) + extra


def _auto_layout(tree):
    """Column layout by longest path to the active Material Output (right to left)."""
    nodes = list(tree.nodes)
    outs = [n for n in nodes if n.bl_idname == "ShaderNodeOutputMaterial"]
    if not outs:
        return
    root = next((n for n in outs if n.is_active_output), outs[0])
    consumers = {n.name: [] for n in nodes}
    for link in tree.links:
        consumers.setdefault(link.from_node.name, []).append(link.to_node.name)
    depth: dict = {}

    def _depth(name, stack=()):
        if name in depth:
            return depth[name]
        if name == root.name:
            depth[name] = 0
            return 0
        best = None
        for c in consumers.get(name, ()):
            if c in stack:
                continue
            d = _depth(c, stack + (name,))
            if d is not None:
                best = d + 1 if best is None else max(best, d + 1)
        depth[name] = best
        return best

    for n in nodes:
        _depth(n.name)
    max_d = max((d for d in depth.values() if d is not None), default=0)
    # Chains that do not reach the output (e.g. a fresh coordinate block awaiting links) get
    # their own right-to-left columns to the left of the shader graph.
    loose: dict = {}

    def _loose(name, stack=()):
        if name in loose:
            return loose[name]
        best = 0
        for c in consumers.get(name, ()):
            if c in stack or depth.get(c) is not None:
                continue
            best = max(best, _loose(c, stack + (name,)) + 1)
        loose[name] = best
        return best

    columns: dict = {}
    for n in nodes:
        d = depth.get(n.name)
        if n.bl_idname == "ShaderNodeOutputMaterial" and n != root:
            d = 0
        if d is None:
            d = max_d + 1 + _loose(n.name)
        columns.setdefault(d, []).append(n)
    ox, oy = 0.0, 0.0
    for d, col in columns.items():
        heights = [_node_height(n) for n in col]
        total = sum(heights) + _ROW_GAP * (len(col) - 1)
        y = oy + total / 2.0
        for n, h in zip(col, heights):
            n.location = (ox - d * _COL_W, y)
            y -= h + _ROW_GAP


# ---------------------------------------------------------------------------
# Public: coordinates
# ---------------------------------------------------------------------------


def add_mapping_coords(mat, coord_type="OBJECT", scale_m=0.1, rotation_deg=(0.0, 0.0, 0.0),
                       scale_xyz=None, location=(0.0, 0.0, 0.0)):
    """Add Texture Coordinate -> Mapping and return ``(tex_coord, mapping, vector_socket)``.

    ``coord_type``: ``"OBJECT"`` (default; metres on unit-scale objects), ``"UV"`` or
    ``"GENERATED"``. With the default metre convention, ``Mapping.Scale = 1 / scale_m``, so
    one output unit equals ``scale_m`` metres: a texture with ``Scale = 1`` then has features
    about ``scale_m`` metres wide. ``scale_xyz`` overrides the scale per axis (for example
    ``(repeat_u, repeat_v, 1)`` for UV grids). ``rotation_deg`` is an XYZ Euler rotation in
    degrees and ``location`` an offset in output units (used for seeds). Nodes are laid out
    automatically.
    """
    mat = _as_material(mat)
    g = _Graph(mat)
    if scale_xyz is None:
        if scale_m is None or float(scale_m) <= 0.0:
            raise ValueError(f"scale_m must be > 0 metres; got {scale_m!r}")
        s = 1.0 / float(scale_m)
        scale_xyz = (s, s, s)
    elif isinstance(scale_xyz, (int, float)):
        scale_xyz = (float(scale_xyz),) * 3
    tc, mp, vec = _mapping(g, coord_type, scale_xyz, rotation_deg, location)
    _auto_layout(g.tree)
    return tc, mp, vec


def _coords(g, P, rotation_deg=(0.0, 0.0, 0.0)):
    """Pattern coordinates in metres (object space), or UV/Generated x uv_size_m."""
    ct = str(P["coords"]).upper()
    unit = 1.0 if ct == "OBJECT" else float(P["uv_size_m"])
    seed = float(P["seed"])
    loc = tuple(seed * k for k in _SEED_STEP)
    _, _, vec = _mapping(g, ct, (unit, unit, unit), rotation_deg, loc)
    return vec


def _object_normal(g):
    return _sock(g.node("ShaderNodeTexCoord").outputs, "Normal")


def _box_plane(g, vec, nrm):
    """2D planar coords (a, b, 0) picked by the dominant object-space normal axis."""
    sn = g.sep(nrm)
    ax = g.m("ABSOLUTE", _sock(sn.outputs, "X"))
    ay = g.m("ABSOLUTE", _sock(sn.outputs, "Y"))
    az = g.m("ABSOLUTE", _sock(sn.outputs, "Z"))
    is_z = g.m("MULTIPLY", g.m("GREATER_THAN", az, ax), g.m("GREATER_THAN", az, ay))
    is_y = g.m("MULTIPLY", g.m("GREATER_THAN", ay, ax), g.m("SUBTRACT", 1.0, is_z))
    sv = g.sep(vec)
    X, Y, Z = (_sock(sv.outputs, k) for k in ("X", "Y", "Z"))
    p_x = g.comb(Y, Z, 0.0)
    p_y = g.comb(X, Z, 0.0)
    p_z = g.comb(X, Y, 0.0)
    return g.mixv(is_z, g.mixv(is_y, p_x, p_y), p_z)


# ---------------------------------------------------------------------------
# Public: edge wear & imperfections
# ---------------------------------------------------------------------------


def _bevel_edge_max(radius: float) -> float:
    """Calibrated max of 1 - dot(Bevel, N) on a hard 90 deg edge (0.088/.165/.285 @ r=.01/.02/.05)."""
    return 0.293 * (1.0 - math.exp(-max(radius, 1e-5) / 0.022))


def _edge_wear(g, radius=0.015, ao_distance=0.12, noise_scale_m=0.05, strength=0.6):
    strength = min(1.0, max(0.0, float(strength)))
    geo = g.node("ShaderNodeNewGeometry")
    # Bevel curvature (Cycles; needs hard edges).
    bev = g.node("ShaderNodeBevel", samples=8, inputs={"Radius": float(radius)})
    dotn = g.v("DOT_PRODUCT", _sock(bev.outputs, "Normal"), _sock(geo.outputs, "Normal"))
    bevel_edge = g.mr(g.m("SUBTRACT", 1.0, dotn), 0.0, 0.7 * _bevel_edge_max(radius))
    # AO inside = thickness test (Cycles + EEVEE; works on pre-beveled/smooth meshes).
    aoi = g.node("ShaderNodeAmbientOcclusion", samples=16, inside=True, only_local=True,
                 inputs={"Distance": max(2.0 * float(radius), 0.01)})
    ao_edge = g.mr(g.m("SUBTRACT", 1.0, _sock(aoi.outputs, "AO")), 0.05, 0.35)
    edge = g.m("MAXIMUM", bevel_edge, ao_edge)
    # Noise breakup -> chips, not an airbrushed band.
    _, _, nvec = _mapping(g, "OBJECT", (1.0 / max(noise_scale_m, 1e-5),) * 3)
    nz = g.fac(g.noise(nvec, 1.0, detail=10.0, rough=0.7))
    score = g.m("MULTIPLY", edge, g.mr(nz, 0.35, 0.65, 0.0, 2.0))
    # Crevices (outside AO) never wear.
    ao = g.node("ShaderNodeAmbientOcclusion", samples=16, only_local=True,
                inputs={"Distance": float(ao_distance)})
    cavity = g.mr(_sock(ao.outputs, "AO"), 0.5, 1.0, 1.0, 0.0)
    score = g.m("MULTIPLY", score, g.m("SUBTRACT", 1.0, g.m("MULTIPLY", cavity, 0.8)))
    thr = 1.0 - strength * 0.8
    wear = g.mr(score, thr, thr + 0.08, 0.0, 1.0, interp="SMOOTHSTEP")
    return wear, cavity


def _metal_edge_mask(g, wear, radius=0.02):
    """Smooth bevel-edge polish line for metals: no noise chips, no cavity grime.

    Only the calibrated Bevel curvature term of ``_edge_wear``, mapped with a wide SMOOTHSTEP
    over ``0.03-0.35 x`` the hard-edge maximum (measured 5.3.1: hard edges p99 ~1.0, smooth
    pre-beveled edges ~0.12, flat faces 0) and scaled by ``0.35 + 0.65 * wear``. The
    AO-inside thickness term is left out on purpose: on thin metal plates (< 2 * radius) it
    flags whole flat faces, which is exactly the v1.1 blotching. Cycles-only (EEVEE's Bevel
    is a pass-through: no wear)."""
    geo = g.node("ShaderNodeNewGeometry")
    bev = g.node("ShaderNodeBevel", samples=8, inputs={"Radius": float(radius)})
    dotn = g.v("DOT_PRODUCT", _sock(bev.outputs, "Normal"), _sock(geo.outputs, "Normal"))
    edge = g.mr(g.m("SUBTRACT", 1.0, dotn), 0.03 * _bevel_edge_max(radius),
                0.35 * _bevel_edge_max(radius), interp="SMOOTHSTEP")
    return g.m("MULTIPLY", edge, 0.35 + 0.65 * min(1.0, max(0.0, float(wear))), clamp=True)


def add_edge_wear_mask(mat, radius=0.015, ao_distance=0.12, noise_scale_m=0.05, strength=0.6,
                       return_cavity=False):
    """Build a chipped edge-wear mask and return its float ``[0..1]`` output socket.

    ``edge = max(1 - dot(Bevel(radius).Normal, N), 1 - AO_inside(2 * radius))``, remapped with the
    measured 5.3.1 calibration. The Bevel term needs hard edges and is Cycles-only. The
    AO-inside thickness term works on pre-beveled meshes and in both Cycles and EEVEE, so the
    max of the two works everywhere. Noise of feature size ``noise_scale_m`` (metres) breaks
    the edge into chips. Crevices, found with an outside local AO of distance ``ao_distance``,
    are excluded. A SMOOTHSTEP threshold controlled by ``strength`` (0..1, higher = more wear)
    gives crisp chip boundaries. With ``return_cavity=True`` the call returns ``(wear, cavity)``.
    """
    mat = _as_material(mat)
    g = _Graph(mat)
    wear, cavity = _edge_wear(g, radius, ao_distance, noise_scale_m, strength)
    _auto_layout(g.tree)
    return (wear, cavity) if return_cavity else wear


def add_imperfections(mat, wear=0.0, smudge=0.0, dust=0.0, scale_m=0.1, wear_color=None,
                      dust_color=(0.40, 0.38, 0.35)):
    """Splice wear / smudge / dust layers onto a material's Principled BSDF in place.

    The existing Base Color, Roughness and Normal drivers (links or values) are kept and
    become the "A" side of each new blend:

    * ``wear`` (0..1): chipped edges from ``add_edge_wear_mask`` brighten Base Color (or show
      ``wear_color``), raise roughness by up to +0.22 and add a small bump step.
    * ``smudge`` (0..1): low- and mid-frequency handling marks add ``+/-0.12 * smudge``
      to Roughness.
    * ``dust`` (0..1): a desaturated matte layer on up-facing surfaces (world normal Z > 0.65),
      broken up by noise, pulls Roughness toward 0.85.

    Metallic surfaces (``Metallic`` > 0.5) get clean-metal versions instead, never blotches:
    ``wear`` is a smooth (chip-free, Cycles Bevel) edge mask that brightens Base Color toward
    the bare-metal Specular Tint and polishes roughness slightly (up to ``-0.04``), no bump;
    ``smudge`` is smooth multi-scale (>= 8 cm) low-contrast noise of ``+/-0.05 * smudge``
    on Roughness only.

    ``scale_m`` is the base feature size in metres. Returns ``{"bsdf", "wear", "smudge",
    "dust"}`` with the mask sockets (None for disabled layers).
    """
    mat = _as_material(mat)
    wear, smudge, dust = (min(1.0, max(0.0, float(x))) for x in (wear, smudge, dust))
    bsdf = get_bsdf(mat)
    result = {"bsdf": bsdf, "wear": None, "smudge": None, "dust": None}
    if wear <= 0.0 and smudge <= 0.0 and dust <= 0.0:
        return result
    g = _Graph(mat)
    color = g.take_input(bsdf, "Base Color")
    rough = g.take_input(bsdf, "Roughness")
    normal = None
    nsock = _sock(bsdf.inputs, "Normal")
    if nsock.is_linked:
        normal = g.take_input(bsdf, "Normal")
    height = None
    v = _mapping(g, "OBJECT", (1.0, 1.0, 1.0))[2] if (smudge > 0.0 or dust > 0.0) else None
    metallic = float(_sock(bsdf.inputs, "Metallic").default_value) > 0.5

    if metallic and wear > 0.0 and wear_color is None:
        mask = _metal_edge_mask(g, wear)
        # Bare metal under the finish: the conductor's edge (F82) Specular Tint, slightly
        # dimmed so a default white tint never paints chalky edges.
        bare = tuple(min(1.0, max(0.0, 0.95 * float(c)))
                     for c in _sock(bsdf.inputs, "Specular Tint").default_value[:3]) + (1.0,)
        color = g.mixc(g.m("MULTIPLY", mask, 0.45), color, bare)
        rough = g.m("MULTIPLY_ADD", mask, -0.04, rough, clamp=True)
        result["wear"] = mask
    elif wear > 0.0:
        mask, _cav = _edge_wear(g, radius=0.015, ao_distance=0.12,
                                noise_scale_m=max(0.01, scale_m * 0.5), strength=wear)
        if wear_color is not None:
            worn = parse_color(wear_color)
        else:
            worn = g.mixc(0.35, color, (1.0, 1.0, 1.0, 1.0), blend="SCREEN")
        color = g.mixc(mask, color, worn)
        rough_up = g.m("ADD", rough, 0.22, clamp=True)
        rough = g.mixf(mask, rough, rough_up)
        height = g.m("SUBTRACT", 1.0, mask)
        result["wear"] = mask

    if metallic and smudge > 0.0:
        big = max(scale_m * 6.0, 0.35)
        low = g.fac(g.noise(v, big, detail=1.0, rough=0.4))
        mid = g.fac(g.noise(g.v("ADD", v, (7.1, 3.3, 1.9)), max(scale_m * 2.0, 0.08), detail=1.0, rough=0.4))
        s = g.wsum((low, 0.65), (mid, 0.35))
        signed = g.mr(s, 0.15, 0.85, -1.0, 1.0)
        rough = g.m("MULTIPLY_ADD", signed, 0.05 * smudge, rough, clamp=True)
        result["smudge"] = s
    elif smudge > 0.0:
        low = g.fac(g.noise(v, scale_m * 6.0, detail=3.0, rough=0.5))
        mid = g.fac(g.noise(v, scale_m * 0.6, detail=4.0, rough=0.6))
        s = g.wsum((low, 0.6), (mid, 0.4))
        signed = g.mr(s, 0.3, 0.7, -1.0, 1.0)
        rough = g.m("MULTIPLY_ADD", signed, 0.12 * smudge, rough, clamp=True)
        result["smudge"] = s  # 0..1 handling-mark field (0.5 = neutral)

    if dust > 0.0:
        geo = g.node("ShaderNodeNewGeometry")
        nz = _sock(g.sep(_sock(geo.outputs, "Normal")).outputs, "Z")
        up = g.mr(nz, 0.55, 0.80, 0.0, 1.0, interp="SMOOTHSTEP")
        breakup = g.mr(g.fac(g.noise(v, scale_m * 0.8, detail=6.0, rough=0.6)), 0.35, 0.65, 0.25, 1.0)
        speck = g.mr(g.fac(g.noise(v, scale_m * 0.05, detail=3.0, rough=0.6)), 0.4, 0.7, 0.7, 1.0)
        dmask = g.m("MULTIPLY", g.m("MULTIPLY", g.m("MULTIPLY", up, breakup), speck), dust, clamp=True)
        color = g.mixc(dmask, color, parse_color(dust_color))
        rough = g.mixf(dmask, rough, 0.85)
        result["dust"] = dmask

    g.set(bsdf, "Base Color", color)
    g.set(bsdf, "Roughness", rough)
    if height is not None:
        g.set(bsdf, "Normal", g.bump(height, 0.3, 0.0004, normal=normal))
    elif normal is not None:
        g.set(bsdf, "Normal", normal)
    _auto_layout(g.tree)
    return result


# ---------------------------------------------------------------------------
# Pattern builders. Each gets (g, bsdf, P) and returns a dict of sockets.
# ---------------------------------------------------------------------------

_AXIS_ROT = {"X": (0.0, 0.0, 0.0), "Y": (0.0, 0.0, -90.0), "Z": (0.0, 90.0, 0.0)}
_AXIS_VEC = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}
_AXIS_ALT = {"X": "Y", "Y": "Z", "Z": "X"}


def _range(P, key):
    lo, hi = P[key]
    return float(lo), float(hi)


def _linear_brush_tangent(g, axis):
    """World tangent perpendicular to grooves running along object ``axis``.

    Cycles' anisotropic GGX is rougher along the tangent, so grooves along A need T = N x A.
    Faces whose normal is parallel to A fall back to N x (next axis).
    """
    geo = g.node("ShaderNodeNewGeometry")
    n = _sock(geo.outputs, "Normal")

    def world(vec):
        vt = g.node("ShaderNodeVectorTransform", vector_type="VECTOR", convert_from="OBJECT",
                    convert_to="WORLD", inputs={"Vector": vec})
        return _sock(vt.outputs, "Vector")

    c = g.v("CROSS_PRODUCT", n, world(_AXIS_VEC[axis]))
    c_alt = g.v("CROSS_PRODUCT", n, world(_AXIS_VEC[_AXIS_ALT[axis]]))
    fac = g.mr(g.v("LENGTH", c), 0.05, 0.15, 1.0, 0.0)
    return g.v("NORMALIZE", g.mixv(fac, c, c_alt))


def _b_brushed_metal(g, bsdf, P):
    s = float(P["scale_m"])
    axis = str(P["brush_axis"]).upper()
    base = _rgb(P["base_color"])
    r0 = float(P["roughness"])
    if axis in ("CIRCULAR", "RADIAL"):
        tc = g.node("ShaderNodeTexCoord")
        ov = _sock(tc.outputs, "Object")
        so = g.sep(ov)
        xy = g.comb(_sock(so.outputs, "X"), _sock(so.outputs, "Y"), 0.0)
        rad = g.v("LENGTH", xy)
        ang = g.sep(g.v("SCALE", g.v("NORMALIZE", xy), scale=2.0))
        seed_z = float(P["seed"]) * 13.17
        ax_, ay_ = _sock(ang.outputs, "X"), _sock(ang.outputs, "Y")
        micro_vec = g.comb(ax_, ay_, g.m("MULTIPLY_ADD", rad, 1.0 / s, seed_z))
        meso_vec = g.comb(g.m("MULTIPLY", ax_, 1.5), g.m("MULTIPLY", ay_, 1.5),
                          g.m("MULTIPLY_ADD", rad, 1.0 / (s * 6.0), seed_z))
        streak = g.mr(g.fac(g.noise(micro_vec, 1.0, detail=4.0, rough=0.6)), 0.3, 0.7)
        meso = g.fac(g.noise(meso_vec, 1.0, detail=6.0, rough=0.6))
        v = _coords(g, P)
        radial = g.v("ADD", g.v("MULTIPLY", ov, (1.0, 1.0, 0.0)), (1e-4, 0.0, 0.0))
        vt = g.node("ShaderNodeVectorTransform", vector_type="VECTOR", convert_from="OBJECT",
                    convert_to="WORLD", inputs={"Vector": radial})
        tangent = g.v("NORMALIZE", _sock(vt.outputs, "Vector"))
    elif axis in _AXIS_ROT:
        v = _coords(g, P, rotation_deg=_AXIS_ROT[axis])  # pattern X == brush axis
        gab = g.node("ShaderNodeTexGabor", gabor_type="2D")
        g.set(gab, "Vector", g.v("MULTIPLY", v, (0.2, 1.0, 1.0)))
        g.set(gab, "Scale", 1.0 / (4.0 * s))
        g.set(gab, "Frequency", 4.0)
        g.set(gab, "Anisotropy", 1.0)
        g.set(gab, "Orientation 2D", math.pi / 2.0)  # 0 varies along X; pi/2 = streaks along X
        streak = g.mr(_sock(gab.outputs, "Value"), 0.25, 0.75)
        meso = g.fac(g.noise(g.stretch(v, (s * 400.0, s * 4.0, s * 4.0)), 1.0, detail=6.0, rough=0.6))
        tangent = _linear_brush_tangent(g, axis)
    else:
        raise ValueError(f"brush_axis must be X, Y, Z or CIRCULAR; got {P['brush_axis']!r}")
    smudge = g.mr(g.fac(g.noise(v, 0.25, detail=4.0, rough=0.55)), 0.35, 0.7)
    lines = g.wsum((streak, 0.6), (meso, 0.4))
    rough = g.mr(lines, 0.0, 1.0, r0 - 0.07, r0 + 0.07)
    rough = g.m("MULTIPLY_ADD", smudge, 0.12, g.m("SUBTRACT", rough, 0.06), clamp=True)
    tarnish = _scale_rgb(base, (0.93, 0.87, 0.76))
    col = g.mixc(g.m("MULTIPLY", smudge, float(P["tarnish"])), base, tarnish)
    col = g.mixc(g.m("MULTIPLY", streak, 0.12), col, _scale_rgb(base, 1.08))
    height = g.wsum((streak, 0.7), (meso, 0.3))
    normal = g.bump(height, 0.08, max(0.0002, 0.3 * s))
    g.set(bsdf, "Base Color", col)
    g.set(bsdf, "Metallic", 1.0)
    g.set(bsdf, "Roughness", rough)
    g.set(bsdf, "Anisotropic", float(P["anisotropy"]))
    g.set(bsdf, "Tangent", tangent)
    g.set(bsdf, "Normal", normal)
    return {"vector": v, "base_color": col, "roughness": rough, "height": height, "normal": normal,
            "masks": {"streak": streak, "smudge": smudge}}


def _b_anodized_grain(g, bsdf, P):
    """Bead-blasted satin anodizing (Apple / Teenage Engineering): a ~0.35 mm micro-bead
    texture with a whisper of bump and a tight satin roughness band ``roughness -0.04/+0.05``
    (0.24-0.33 at the 0.28 default), so it reads as smooth satin metal, never sandblasted grit."""
    s = float(P["scale_m"])
    base = _rgb(P["base_color"])
    r0 = float(P["roughness"])
    v = _coords(g, P)
    bead = g.voronoi(v, s, "F1")
    bead_r = g.red(_sock(bead.outputs, "Color"))
    dimple = g.mr(_sock(bead.outputs, "Distance"), 0.0, 0.6)
    micro = g.fac(g.noise(v, s * 0.35, detail=3.0, rough=0.6))
    low = g.fac(g.noise(v, 0.3, detail=3.0, rough=0.5))
    mid = g.fac(g.noise(v, 0.04, detail=4.0, rough=0.6))
    smudge = g.mr(g.wsum((low, 0.6), (mid, 0.4)), 0.3, 0.7)
    # 0..1 satin variation: bead-to-bead sheen, a faint handling smudge, sub-bead micro grain.
    t = g.wsum((bead_r, 0.5), (smudge, 0.3), (micro, 0.2))
    rough = g.mr(t, 0.2, 0.8, max(0.0, r0 - 0.04), min(1.0, r0 + 0.05))
    dye = g.mr(g.fac(g.noise(v, 0.6, detail=2.0, rough=0.5)), 0.35, 0.65)
    col = g.mixc(g.m("MULTIPLY", dye, 0.12), base, _scale_rgb(base, 0.92))
    sparkle = g.mr(bead_r, 0.9, 0.97)
    col = g.mixc(g.m("MULTIPLY", sparkle, 0.05), col, _scale_rgb(base, 1.08))
    height = g.wsum((dimple, 0.75), (micro, 0.25))
    normal = g.bump(height, float(P["bump_strength"]), max(0.00005, 0.3 * s))
    g.set(bsdf, "Base Color", col)
    g.set(bsdf, "Metallic", 1.0)
    g.set(bsdf, "Roughness", rough)
    g.set(bsdf, "Normal", normal)
    return {"vector": v, "base_color": col, "roughness": rough, "height": height, "normal": normal,
            "masks": {"smudge": smudge, "sparkle": sparkle}}


def _b_ceramic_glaze(g, bsdf, P):
    s = float(P["scale_m"])
    base = _rgb(P["base_color"])
    r0 = float(P["roughness"])
    v = _coords(g, P)
    macro = g.fac(g.noise(v, s * 80.0, detail=3.0, rough=0.5))  # glaze pooling (~0.5 m)
    col = g.mixc(g.mr(macro, 0.3, 0.7, 0.0, 0.6), base, _scale_rgb(base, 0.55))
    vor = g.voronoi(v, s, "F1")
    dots = g.mr(_sock(vor.outputs, "Distance"), 0.0, 0.09, 1.0, 0.0)
    pick = g.m("GREATER_THAN", g.red(_sock(vor.outputs, "Color")), 1.0 - float(P["speckle_density"]))
    speck = g.m("MULTIPLY", dots, pick)
    col = g.mixc(speck, col, P["speckle_color"])
    peel = g.fac(g.noise(v, s * 2.0, detail=2.0, rough=0.4))
    rough = g.mr(macro, 0.3, 0.7, max(0.0, r0 - 0.04), r0 + 0.06)
    rough = g.m("MULTIPLY_ADD", speck, 0.35, rough, clamp=True)
    coat_r = g.mr(macro, 0.3, 0.7, 0.02, 0.06)
    g.set(bsdf, "Base Color", col)
    g.set(bsdf, "Roughness", rough)
    g.set(bsdf, "Coat Weight", float(P["coat_weight"]))
    g.set(bsdf, "Coat Roughness", coat_r)
    g.set(bsdf, "Coat IOR", 1.52)
    g.set(bsdf, "Coat Normal", g.bump(peel, 0.04, 0.001))
    normal = g.bump(speck, 0.25, 0.0005)
    g.set(bsdf, "Normal", normal)
    return {"vector": v, "base_color": col, "roughness": rough, "height": speck, "normal": normal,
            "masks": {"speckle": speck, "pooling": macro}}


def _b_weathered_stone(g, bsdf, P):
    s = float(P["scale_m"])
    base = _rgb(P["base_color"])
    dark = _rgb(P["dark_color"]) if P["dark_color"] is not None else _scale_rgb(base, 0.55)
    light = tuple(min(c * 1.15, 0.8) for c in base)
    rlo, rhi = _range(P, "roughness_range")
    v = _coords(g, P)
    warp = _sock(g.noise(v, s * 25.0, detail=3.0, rough=0.5).outputs, "Color")
    vw = g.v("ADD", v, g.v("SCALE", warp, scale=s * 8.0))
    period = s * 4.4
    wave = g.node("ShaderNodeTexWave", wave_type="BANDS", bands_direction="Z", wave_profile="SIN",
                  inputs={"Vector": vw, "Scale": math.pi / (10.0 * period), "Distortion": 4.0,
                          "Detail": 4.0, "Detail Scale": 1.5})
    strata = _sock(wave.outputs, "Fac")
    patch = g.fac(g.noise(v, s * 16.0, detail=5.0, rough=0.6))
    col = g.ramp(g.wsum((strata, 0.5), (patch, 0.5)), [(0.25, dark), (0.5, base), (0.75, light)])
    ridged = g.fac(g.noise(v, s * 7.5, detail=6.0, rough=0.55, ntype="RIDGED_MULTIFRACTAL",
                           normalize=False, offset=1.0, gain=2.0))
    # Measured in 5.3.1 (Detail 6, Offset 1, Gain 2): raw ridged spans ~0.84..2.12, median 1.43,
    # p95 1.85, p99 1.96. Keeping only the top ~7% crests gives thin crack lines.
    cracks = g.mr(ridged, 1.78, 1.95)
    pv = g.voronoi(v, s, "F1")
    pits = g.mr(_sock(pv.outputs, "Distance"), 0.0, 0.18, 1.0, 0.0, interp="SMOOTHSTEP")
    pits = g.m("MULTIPLY", pits, g.m("GREATER_THAN", g.red(_sock(pv.outputs, "Color")), 0.6))
    grain = g.fac(g.noise(v, s / 12.0, detail=8.0, rough=0.7))
    ao = g.node("ShaderNodeAmbientOcclusion", samples=16, only_local=True, inputs={"Distance": 0.08})
    cavity = g.mr(_sock(ao.outputs, "AO"), 0.4, 1.0, 1.0, 0.0)
    dirt = g.m("MAXIMUM", g.m("MAXIMUM", cavity, g.m("MULTIPLY", pits, 0.8)), g.m("MULTIPLY", cracks, 0.7))
    col = g.mixc(g.m("MULTIPLY", dirt, 0.6), col, _scale_rgb(dark, 0.45))
    col = g.mixc(g.m("MULTIPLY", grain, 0.25), col, (0.0, 0.0, 0.0), blend="OVERLAY")
    rough = g.mr(patch, 0.3, 0.7, rlo, rhi)
    rough = g.wsum((dirt, 0.1), (grain, 0.06), bias=g.m("SUBTRACT", rough, 0.03), clamp=True)
    height = g.wsum((strata, 0.3), (grain, 0.15), (pits, -0.6), (cracks, -0.5))
    bs = float(P["bump_strength"])
    n_micro = g.bump(grain, 0.25 * bs / 0.6, 0.002)
    normal = g.bump(height, bs, max(0.002, 0.1 * s), normal=n_micro)  # ~4.5 mm relief at s=45 mm
    g.set(bsdf, "Base Color", col)
    g.set(bsdf, "Roughness", rough)
    g.set(bsdf, "Normal", normal)
    return {"vector": v, "base_color": col, "roughness": rough, "height": height, "normal": normal,
            "masks": {"cavity": cavity, "pits": pits, "cracks": cracks, "dirt": dirt}}


def _b_concrete(g, bsdf, P):
    s = float(P["scale_m"])
    base = _rgb(P["base_color"])
    rlo, rhi = _range(P, "roughness_range")
    v = _coords(g, P)
    nrm = _object_normal(g)
    sn = g.sep(nrm)
    vertical = g.mr(g.m("ABSOLUTE", _sock(sn.outputs, "Z")), 0.5, 0.9, 1.0, 0.0)
    sv = g.sep(v)
    X, Y, Z = (_sock(sv.outputs, k) for k in ("X", "Y", "Z"))
    # macro blotches + large efflorescence
    blotch = g.mr(g.fac(g.noise(v, 0.5, detail=4.0, rough=0.55)), 0.35, 0.65)
    bloom = g.mr(g.fac(g.noise(v, 1.6, detail=2.0, rough=0.5)), 0.55, 0.75)
    col = g.mixc(g.m("MULTIPLY", blotch, 0.3), base, _scale_rgb(base, (0.78, 0.76, 0.72)))
    col = g.mixc(g.m("MULTIPLY", bloom, 0.25), col, _scale_rgb(base, 1.25))
    seam = None
    hole = None
    imprint = None
    if str(P["formwork"]).lower() == "board":
        bm = float(P["board_m"])
        zb = g.m("DIVIDE", Z, bm)
        board_id = g.m("FLOOR", zb)
        fz = g.m("FRACT", zb)
        edge_d = g.m("MULTIPLY", g.m("MINIMUM", fz, g.m("SUBTRACT", 1.0, fz)), bm)
        seam = g.m("MULTIPLY", g.mr(edge_d, 0.0, 0.003, 1.0, 0.0, interp="SMOOTHSTEP"), vertical)
        tone = g.mr(g.white1d(g.m("ADD", board_id, float(P["seed"]) * 7.0)), 0.0, 1.0, 0.92, 1.06)
        tone = g.mixf(vertical, 1.0, tone)
        col = g.v("SCALE", col, scale=tone)
        imprint = g.fac(g.noise(g.stretch(v, (0.4, 0.004, 0.004)), 1.0, detail=4.0, rough=0.6))
        col = g.mixc(g.m("MULTIPLY", g.m("MULTIPLY", imprint, vertical), 0.08), col,
                     _scale_rgb(base, 0.85))
        # tie holes on a staggered grid along the wall
        tie = float(P["tie_spacing_m"])
        tr = float(P["tie_radius_m"])
        sy_dom = g.m("GREATER_THAN", g.m("ABSOLUTE", _sock(sn.outputs, "Y")),
                     g.m("ABSOLUTE", _sock(sn.outputs, "X")))
        h = g.mixf(sy_dom, Y, X)
        cu = g.m("SUBTRACT", g.m("FRACT", g.m("DIVIDE", h, tie)), 0.5)
        cz = g.m("SUBTRACT", g.m("FRACT", g.m("DIVIDE", Z, tie)), 0.5)
        dist = g.m("MULTIPLY", g.v("LENGTH", g.comb(cu, cz, 0.0)), tie)
        hole = g.m("MULTIPLY", g.mr(dist, tr * 0.8, tr, 1.0, 0.0, interp="SMOOTHSTEP"), vertical)
        cone = g.m("MULTIPLY", g.mr(dist, tr, tr * 2.4, 0.5, 0.0), vertical)
        col = g.mixc(g.m("MAXIMUM", hole, g.m("MULTIPLY", cone, 0.5)), col, _scale_rgb(base, 0.45))
    # aggregate bugholes + sand speckle + micro grain
    pv = g.voronoi(v, s * 4.0, "F1")
    pits = g.m("MULTIPLY", g.mr(_sock(pv.outputs, "Distance"), 0.0, 0.12, 1.0, 0.0, interp="SMOOTHSTEP"),
               g.m("GREATER_THAN", g.red(_sock(pv.outputs, "Color")), 0.82))
    sand = g.voronoi(v, s * 1.5, "F1")
    sand_r = g.red(_sock(sand.outputs, "Color"))
    col = g.mixc(g.m("MULTIPLY", sand_r, 0.18), col, _scale_rgb(base, 1.15))
    grain = g.fac(g.noise(v, s * 0.5, detail=6.0, rough=0.65))
    ao = g.node("ShaderNodeAmbientOcclusion", samples=16, only_local=True, inputs={"Distance": 0.05})
    cavity = g.mr(_sock(ao.outputs, "AO"), 0.5, 1.0, 1.0, 0.0)
    dirt = g.m("MAXIMUM", g.m("MULTIPLY", cavity, 0.8), pits)
    if seam is not None:
        dirt = g.m("MAXIMUM", dirt, g.m("MULTIPLY", seam, 0.7))
    col = g.mixc(g.m("MULTIPLY", dirt, 0.6), col, _scale_rgb(base, 0.35))
    rough = g.mr(blotch, 0.0, 1.0, rlo, rhi)
    rough = g.wsum((grain, 0.08), (dirt, 0.05), (bloom, -0.05),
                   bias=g.m("SUBTRACT", rough, 0.04), clamp=True)
    terms = [(grain, 0.2), (pits, -0.8)]
    if seam is not None:
        terms += [(seam, -0.6), (hole, -1.0), (imprint, 0.15)]
    height = g.wsum(*terms)
    normal = g.bump(height, 0.5, 0.003)
    g.set(bsdf, "Base Color", col)
    g.set(bsdf, "Roughness", rough)
    g.set(bsdf, "Normal", normal)
    masks = {"cavity": cavity, "pits": pits, "blotch": blotch}
    if seam is not None:
        masks.update(seam=seam, tie_holes=hole)
    return {"vector": v, "base_color": col, "roughness": rough, "height": height, "normal": normal,
            "masks": masks}


def _b_wood_grain(g, bsdf, P):
    s = float(P["scale_m"])  # growth-ring period (m)
    axis = str(P["grain_axis"]).upper()
    if axis not in _AXIS_ROT:
        raise ValueError(f"grain_axis must be X, Y or Z; got {P['grain_axis']!r}")
    light = _rgb(P["base_color"])
    dark = _rgb(P["dark_color"])
    rlo, rhi = _range(P, "roughness_range")
    v = _coords(g, P, rotation_deg=_AXIS_ROT[axis])  # pattern X == grain direction
    dn = _sock(g.noise(g.stretch(v, (1.5, 0.25, 0.25)), 1.0, detail=3.0, rough=0.5).outputs, "Color")
    vd = g.v("ADD", v, g.v("SCALE", g.v("SUBTRACT", dn, (0.5, 0.5, 0.5)), scale=6.0 * s))
    rings = g.node("ShaderNodeTexWave", wave_type="RINGS", rings_direction="X", wave_profile="SAW",
                   inputs={"Vector": vd, "Scale": math.pi / (10.0 * s), "Distortion": 1.5,
                           "Detail": 3.0, "Detail Scale": 2.0})
    ring = g.m("POWER", _sock(rings.outputs, "Fac"), 2.2)
    fiber = g.fac(g.noise(g.stretch(v, (0.12, 0.12 * s, 0.12 * s)), 1.0, detail=6.0, rough=0.6))
    t = g.wsum((ring, 0.8), (fiber, 0.25), clamp=True)
    col = g.ramp(t, [(0.15, light), (0.75, dark)])
    macro = g.fac(g.noise(v, 0.6, detail=2.0, rough=0.5))
    col = g.mixc(g.mr(macro, 0.35, 0.65, 0.0, 0.25), col, _scale_rgb(dark, 0.75), blend="MULTIPLY")
    pores_n = g.fac(g.noise(g.stretch(v, (0.006, 0.00035, 0.00035)), 1.0, detail=1.0, rough=0.5))
    pores = g.mr(pores_n, 0.62, 0.70)
    # earlywood (low t) is porous and rougher; latewood is denser and glossier
    rough = g.mr(t, 0.0, 1.0, rhi, rlo)
    rough = g.wsum((pores, 0.08), (macro, 0.06), bias=g.m("SUBTRACT", rough, 0.03), clamp=True)
    coat = float(P["coat_weight"])
    if coat > 0.0:
        g.set(bsdf, "Coat Weight", coat)
        g.set(bsdf, "Coat Roughness", g.mr(macro, 0.3, 0.7, 0.04, 0.12))
    height = g.m("SUBTRACT", g.m("MULTIPLY", ring, 0.3), pores)
    normal = g.bump(height, 0.2, 0.0015)
    g.set(bsdf, "Base Color", col)
    g.set(bsdf, "Roughness", rough)
    g.set(bsdf, "Normal", normal)
    return {"vector": v, "base_color": col, "roughness": rough, "height": height, "normal": normal,
            "masks": {"rings": ring, "pores": pores, "fiber": fiber}}


def _b_woven_fabric(g, bsdf, P):
    s = float(P["scale_m"])  # thread pitch (m)
    T = 1.0 / s
    base = _rgb(P["base_color"])
    sec = (_rgb(P["secondary_color"]) if P["secondary_color"] is not None
           else _scale_rgb(base, (0.78, 0.82, 0.9)))
    r0 = float(P["roughness"])
    v = _coords(g, P)
    plane = v if str(P["coords"]).upper() == "UV" else _box_plane(g, v, _object_normal(g))
    sp = g.sep(plane)
    u = g.m("MULTIPLY", _sock(sp.outputs, "X"), T)
    w = g.m("MULTIPLY", _sock(sp.outputs, "Y"), T)
    fu, fw = g.m("FRACT", u), g.m("FRACT", w)
    cu, cw = g.m("FLOOR", u), g.m("FLOOR", w)
    parity = g.m("FLOORED_MODULO", g.m("ADD", cu, cw), 2.0)  # plain weave over/under
    su = g.m("SINE", g.m("MULTIPLY", fu, math.pi))
    sw = g.m("SINE", g.m("MULTIPLY", fw, math.pi))
    warp_h = g.m("MULTIPLY", su, g.m("POWER", sw, 0.5))
    weft_h = g.m("MULTIPLY", sw, g.m("POWER", su, 0.5))
    height = g.mixf(parity, warp_h, weft_h)
    fib_u = g.fac(g.noise(g.comb(g.m("MULTIPLY", u, 0.5), g.m("MULTIPLY", w, 8.0), 0.0), 1.0, detail=4.0))
    fib_w = g.fac(g.noise(g.comb(g.m("MULTIPLY", u, 8.0), g.m("MULTIPLY", w, 0.5), 0.0), 1.0, detail=4.0))
    fib = g.mixf(parity, fib_u, fib_w)
    tid = g.mixf(parity, cu, g.m("ADD", cw, 1000.0 + float(P["seed"])))
    dye = g.mr(g.white1d(tid), 0.0, 1.0, 0.85, 1.1)
    macro = g.mr(g.fac(g.noise(v, 0.5, detail=3.0, rough=0.5)), 0.3, 0.7, 0.9, 1.05)
    shade = g.m("MULTIPLY", g.m("MULTIPLY", dye, macro), g.mr(height, 0.0, 1.0, 0.65, 1.0))
    col = g.v("SCALE", g.mixc(parity, base, sec), scale=shade)
    rough = g.mr(fib, 0.3, 0.7, max(0.0, r0 - 0.08), min(1.0, r0 + 0.09))
    fuzz = g.fac(g.noise(v, s * 0.15, detail=2.0, rough=0.5))
    rough = g.m("MULTIPLY_ADD", fuzz, 0.04, g.m("SUBTRACT", rough, 0.02), clamp=True)
    bump_h = g.wsum((height, 1.0), (fib, 0.25))
    normal = g.bump(bump_h, 0.6, 0.25 * s)
    g.set(bsdf, "Base Color", col)
    g.set(bsdf, "Roughness", rough)
    g.set(bsdf, "Sheen Weight", float(P["sheen_weight"]))
    g.set(bsdf, "Sheen Roughness", float(P["sheen_roughness"]))
    g.set(bsdf, "Sheen Tint", P["sheen_tint"])
    g.set(bsdf, "Normal", normal)
    return {"vector": v, "base_color": col, "roughness": rough, "height": bump_h, "normal": normal,
            "masks": {"parity": parity, "fiber": fib}}


def _b_wet_surface(g, bsdf, P):
    s = float(P["scale_m"])  # aggregate size (m)
    base = _rgb(P["base_color"])
    wetness = min(1.0, max(0.0, float(P["wetness"])))
    v = _coords(g, P)
    agg = g.voronoi(v, s, "F1")
    stone = g.red(_sock(agg.outputs, "Color"))
    binder = g.mr(_sock(agg.outputs, "Distance"), 0.38, 0.52)
    col = g.mixc(stone, _scale_rgb(base, 0.6), _scale_rgb(base, 1.3))
    col = g.mixc(binder, col, _scale_rgb(base, 0.25))
    micro = g.fac(g.noise(v, s / 18.0, detail=6.0, rough=0.65))
    pn = g.fac(g.noise(v, float(P["puddle_size_m"]), detail=4.0, rough=0.55))
    lo = 1.0 - wetness
    wet = g.mr(pn, lo - 0.03, lo + 0.03, interp="SMOOTHSTEP")
    damp = g.mr(pn, lo - 0.12, lo, interp="SMOOTHSTEP")
    col = g.mixc(g.m("MULTIPLY", g.m("MAXIMUM", wet, damp), 0.55), col, (0.0, 0.0, 0.0), blend="MULTIPLY")
    dry_r = g.mr(micro, 0.3, 0.7, 0.82, 0.90)
    puddle_r = g.mr(micro, 0.3, 0.7, 0.03, 0.05)
    rough = g.mixf(g.m("MULTIPLY", damp, 0.75), dry_r, 0.38)
    rough = g.mixf(wet, rough, puddle_r)
    height = g.wsum((binder, -0.6), (micro, 0.4))
    strength = g.m("MULTIPLY", g.m("SUBTRACT", 1.0, wet), 0.5)
    normal = g.bump(height, strength, max(0.0005, 0.35 * s))
    g.set(bsdf, "Base Color", col)
    g.set(bsdf, "Roughness", rough)
    g.set(bsdf, "Coat Weight", wet)
    g.set(bsdf, "Coat Roughness", 0.02)
    g.set(bsdf, "Coat IOR", 1.33)
    g.set(bsdf, "Normal", normal)
    return {"vector": v, "base_color": col, "roughness": rough, "height": height, "normal": normal,
            "masks": {"wet": wet, "damp": damp, "binder": binder}}


def _b_frosted_glass(g, bsdf, P):
    s = float(P["scale_m"])  # sand-blast grain (m)
    r0 = float(P["roughness"])
    v = _coords(g, P)
    smudge = g.fac(g.noise(v, 0.25, detail=4.0, rough=0.55))
    mid = g.fac(g.noise(v, 0.03, detail=3.0, rough=0.5))
    rough = g.mr(g.wsum((smudge, 0.7), (mid, 0.3)), 0.3, 0.7, max(0.0, r0 - 0.1), min(1.0, r0 + 0.1))
    sand = g.fac(g.noise(v, s, detail=4.0, rough=0.7))
    normal = g.bump(sand, 0.08, max(0.0001, 0.75 * s))
    g.set(bsdf, "Base Color", P["tint"])
    g.set(bsdf, "Transmission Weight", 1.0)
    g.set(bsdf, "IOR", float(P["ior"]))
    g.set(bsdf, "Thin Wall", bool(P["thin_wall"]))
    g.set(bsdf, "Roughness", rough)
    g.set(bsdf, "Normal", normal)
    return {"vector": v, "base_color": None, "roughness": rough, "height": sand, "normal": normal,
            "masks": {"smudge": smudge}}


_HAIRLINE_STRENGTH = 0.25  # obsidian_magma secondary hairline heat vs. the primary fissures
# v3.0 obsidian_magma: 75-85% of the surface is unbroken jet-black glass. The v2.0 network
# (cs 0.16 m, 0.08 smoothstep glow tail, strong fine-warp jaggies) read as pale webby veins.
# AgX (5.3.1, measured): emission with linear R above ~1.8 rolls toward pale salmon / white
# whatever its G:R ratio, while R 1.0-1.6 stays saturated orange-red. The ramp's absolute level
# is therefore calibrated so the hottest core at the default strength 3.5 peaks at R ~= 1.6.
_MAGMA_RAMP = ((0.0, (0.10, 0.003, 0.0)),     # dark crimson (cooling crust edge)
               (0.45, (0.28, 0.018, 0.001)),  # deep crimson-red
               (1.0, (0.46, 0.085, 0.004)))   # molten orange (G = 0.185 R)
_MAGMA_DEFAULT_STRENGTH = 3.5
_MAGMA_VALLEY = (1.0, 0.6, 1.5)  # fracture valley width (x glow width), bump strength, filter px


def _b_obsidian_magma(g, bsdf, P):
    cs = float(P["crack_scale_m"])
    width = float(P["crack_width"])
    rlo, rhi = (P["obsidian_roughness"] if isinstance(P["obsidian_roughness"], (tuple, list))
                else (float(P["obsidian_roughness"]), float(P["obsidian_roughness"]) + 0.05))
    v = _coords(g, P)
    # Domain warp: two fBm layers (coarse tectonic bends + a little fine jaggedness, detail 6 /
    # roughness 0.65) blended by a VECTOR Mix, so Voronoi cells lose their soccer-ball polygons.
    # v3.0: the fine layer is only 20% of the warp (v2.0 35% wiggled fissures into webs).
    warp_a = _sock(g.noise(v, cs * 1.1, detail=6.0, rough=0.65).outputs, "Color")
    warp_b = _sock(g.noise(g.v("ADD", v, (3.7, 1.3, 5.9)), cs * 0.3, detail=6.0, rough=0.65).outputs,
                   "Color")
    warp = g.mixv(0.2, warp_a, warp_b)
    vw = g.v("ADD", v, g.v("SCALE", g.v("SUBTRACT", warp, (0.5, 0.5, 0.5)), scale=cs * 1.3))
    # Primary tectonic fissures: crisp molten core + a TIGHT glow shoulder (no wide pale tail),
    # width varying 0.6x-1.4x along their length.
    big = g.voronoi(vw, cs, "DISTANCE_TO_EDGE")
    d = _sock(big.outputs, "Distance")
    w_var = g.mr(g.fac(g.noise(v, cs * 0.6, detail=3.0, rough=0.5)), 0.3, 0.7, 0.6 * width, 1.4 * width)
    crack = g.mr(d, 0.0, w_var, 1.0, 0.0, interp="SMOOTHSTEP")
    core = g.mr(d, 0.0, g.m("MULTIPLY", w_var, 0.4), 1.0, 0.0, interp="SMOOTHSTEP")
    # Secondary hairlines: a coarser (cs / 2.2), differently warped lattice, only in sparse
    # isolated patches and at HAIRLINE_STRENGTH (25%) of the primary heat.
    vw2 = g.v("ADD", vw, g.v("SCALE", g.v("SUBTRACT", warp_b, (0.5, 0.5, 0.5)), scale=cs * 0.5))
    small = g.voronoi(vw2, cs / 2.2, "DISTANCE_TO_EDGE")
    patches = g.mr(g.fac(g.noise(v, cs * 1.2, detail=2.0, rough=0.5)), 0.60, 0.72)
    hair = g.m("MULTIPLY", g.mr(_sock(small.outputs, "Distance"), 0.0, width * 0.2, 1.0, 0.0,
                                interp="SMOOTHSTEP"), g.m("MULTIPLY", patches, _HAIRLINE_STRENGTH))
    heat_var = g.mr(g.fac(g.noise(v, cs * 1.5, detail=3.0, rough=0.5)), 0.3, 0.7, 0.55, 1.0)
    # Heat: the glow shoulder is squared (falls off fast) so only the cores carry real energy.
    shoulder = g.m("MULTIPLY", crack, crack)
    heat = g.m("MULTIPLY", g.wsum((shoulder, 0.45), (core, 0.55), (hair, 1.0)), heat_var, clamp=True)
    # Dark crimson -> deep red -> molten orange, scaled (``_MAGMA_RAMP``) so AgX keeps the
    # hottest cores orange-red at the default strength (never pale yellow-white).
    glow = g.ramp(heat, list(_MAGMA_RAMP))
    plate_r = g.mr(g.fac(g.noise(v, cs * 0.5, detail=3.0, rough=0.5)), 0.3, 0.7, rlo, rhi)
    crack_any = g.m("MAXIMUM", crack, hair)
    # Only the crusted crack cores go rough; the glow shoulder must not haze the glass plates.
    rough = g.mixf(g.mr(crack_any, 0.35, 0.9), plate_r, 0.75)
    col = g.mixc(crack_any, P["base_color"], (0.03, 0.02, 0.017))
    # Micro-conchoidal ripples: concentric shell-fracture rings around Voronoi impact points
    # (sin of the F1 distance), plus faint fBm, as a very low bump: plates stay clean glass.
    conch_v = g.voronoi(vw, cs * 0.45, "F1")
    rings = g.m("SINE", g.m("MULTIPLY", _sock(conch_v.outputs, "Distance"), 2.0 * math.pi * 3.0))
    conch = g.wsum((rings, 0.5), (g.fac(g.noise(v, cs * 0.3, detail=2.0, rough=0.4, distortion=0.6)), 0.5))
    n_micro = g.bump(conch, 0.035, 0.002)
    # Concave fracture: a valley over the glow width (``_MAGMA_VALLEY``) with a steep core, so
    # fissures read physically recessed (cut INTO the glass). Its walls stay inside the matte
    # crust zone and the bump is filtered, so grazing rims don't speckle the glass plates.
    vm, vs, vf = _MAGMA_VALLEY
    valley = g.mr(d, 0.0, g.m("MULTIPLY", w_var, vm), 1.0, 0.0, interp="SMOOTHSTEP")
    height = g.m("SUBTRACT", 0.0, g.wsum((valley, 0.6), (core, 0.4), (hair, 0.5)))
    normal = g.bump(height, vs, 0.004 * cs / 0.16, normal=n_micro, filter_width=vf)
    strength = g.m("MULTIPLY", heat, float(P["emission_strength"]))
    coat = float(P["coat_weight"])
    g.set(bsdf, "Base Color", col)
    g.set(bsdf, "Roughness", rough)
    g.set(bsdf, "IOR", 1.52)
    # Glass skin only on the plates: open molten fissures have no glossy coat and a matte,
    # non-specular crust whose specular fades out BEFORE its roughness rises, so grazing studio
    # rims never paint pale cyan / white webs over the glowing cracks (v2.0 tiles did).
    g.set(bsdf, "Coat Weight", coat)  # calibrated plate value (viewport / audits) ...
    g.set(bsdf, "Coat Weight", g.mixf(crack_any, coat, 0.0))  # ... driven to 0 in the cracks
    g.set(bsdf, "Specular IOR Level", 0.5)
    g.set(bsdf, "Specular IOR Level", g.mixf(g.mr(crack_any, 0.05, 0.35), 0.5, 0.0))
    g.set(bsdf, "Coat Roughness", 0.02)
    g.set(bsdf, "Coat IOR", 1.52)
    g.set(bsdf, "Emission Color", glow)
    g.set(bsdf, "Emission Strength", strength)
    g.set(bsdf, "Normal", normal)
    return {"vector": v, "base_color": col, "roughness": rough, "height": height, "normal": normal,
            "emission": glow, "emission_strength": strength,
            "masks": {"crack": crack_any, "heat": heat, "hairline": hair, "core": core}}


def _b_uv_dot_grid(g, bsdf, P):
    ru, rv = float(P["repeat_u"]), float(P["repeat_v"])
    r = float(P["dot_radius"])
    aa = float(P["edge_softness"])
    r0 = float(P["roughness"])
    shape = str(P["shape"]).lower()
    loc = tuple(float(P["seed"]) * k for k in (0.37, 0.61, 0.0))
    _, _, v = _mapping(g, P["coords"], (ru, rv, 1.0), (0.0, 0.0, 0.0), loc)
    cell = g.v("SUBTRACT", g.v("FRACTION", v), (0.5, 0.5, 0.0))
    if shape == "dots":
        flat = g.v("MULTIPLY", cell, (1.0, 1.0, 0.0))
        mask = g.mr(g.v("LENGTH", flat), r - aa, r + aa, 1.0, 0.0, interp="SMOOTHSTEP")
    elif shape in ("stripes", "checker"):
        sc = g.sep(cell)
        du = g.m("ABSOLUTE", _sock(sc.outputs, "X"))
        if shape == "stripes":
            mask = g.mr(du, r - aa, r + aa, 1.0, 0.0, interp="SMOOTHSTEP")
        else:
            dv = g.m("ABSOLUTE", _sock(sc.outputs, "Y"))
            su = g.mr(du, 0.25 - aa, 0.25 + aa, 1.0, 0.0, interp="SMOOTHSTEP")
            sv = g.mr(dv, 0.25 - aa, 0.25 + aa, 1.0, 0.0, interp="SMOOTHSTEP")
            mask = g.m("SUBTRACT", g.m("ADD", su, sv), g.m("MULTIPLY", g.m("MULTIPLY", su, sv), 2.0))
    else:
        raise ValueError(f"shape must be 'dots', 'stripes' or 'checker'; got {P['shape']!r}")
    ov = _sock(g.node("ShaderNodeTexCoord").outputs, "Object")
    drift = g.mr(g.fac(g.noise(ov, 0.15, detail=2.0, rough=0.5)), 0.3, 0.7)  # glaze tone drift
    body = g.mixc(g.m("MULTIPLY", drift, 0.35), P["base_color"], _scale_rgb(P["base_color"], 0.9))
    col = g.mixc(mask, body, P["dot_color"])
    micro = g.fac(g.noise(ov, 0.004, detail=3.0, rough=0.5))
    rough = g.wsum((mask, 0.04), (micro, 0.04), bias=r0 - 0.02, clamp=True)
    peel = g.fac(g.noise(ov, 0.012, detail=2.0, rough=0.4))
    coat = float(P["coat_weight"])
    if coat > 0.0:
        g.set(bsdf, "Coat Weight", coat)
        g.set(bsdf, "Coat Roughness", g.mr(peel, 0.3, 0.7, 0.02, 0.05))
        g.set(bsdf, "Coat IOR", 1.52)
        g.set(bsdf, "Coat Normal", g.bump(peel, 0.03, 0.001))
    height = g.wsum((mask, 1.0), (micro, 0.15))  # raised enamel pattern + micro glaze texture
    normal = g.bump(height, 0.2, 0.0002)
    g.set(bsdf, "Base Color", col)
    g.set(bsdf, "Roughness", rough)
    g.set(bsdf, "Normal", normal)
    return {"vector": v, "base_color": col, "roughness": rough, "height": height, "normal": normal,
            "masks": {"pattern": mask}}


# ---------------------------------------------------------------------------
# Pattern registry & public builder
# ---------------------------------------------------------------------------

_COMMON = {"coords": "OBJECT", "seed": 0.0, "uv_size_m": 1.0}

_PATTERNS = {
    "brushed_metal": (_b_brushed_metal, {
        "base_color": (0.56, 0.57, 0.58), "roughness": 0.24, "scale_m": 0.0015,
        "anisotropy": 0.65, "brush_axis": "X", "tarnish": 0.35}),
    "anodized_grain": (_b_anodized_grain, {
        "base_color": (0.20, 0.21, 0.23), "roughness": 0.28, "scale_m": 0.00035,
        "bump_strength": 0.012}),
    "ceramic_glaze": (_b_ceramic_glaze, {
        "base_color": (0.027, 0.107, 0.233), "roughness": 0.10, "coat_weight": 1.0,
        "scale_m": 0.006, "speckle_color": (0.007, 0.006, 0.005), "speckle_density": 0.18}),
    "weathered_stone": (_b_weathered_stone, {
        "base_color": (0.263, 0.214, 0.162), "dark_color": None, "roughness_range": (0.62, 0.88),
        "scale_m": 0.045, "bump_strength": 0.6}),
    "concrete": (_b_concrete, {
        "base_color": (0.22, 0.215, 0.20), "roughness_range": (0.72, 0.93), "scale_m": 0.004,
        "formwork": "board", "board_m": 0.15, "tie_spacing_m": 0.6, "tie_radius_m": 0.012}),
    "wood_grain": (_b_wood_grain, {
        "base_color": (0.342, 0.147, 0.051), "dark_color": (0.084, 0.027, 0.009),
        "roughness_range": (0.42, 0.68), "scale_m": 0.005, "coat_weight": 0.0, "grain_axis": "X"}),
    "woven_fabric": (_b_woven_fabric, {
        "base_color": (0.17, 0.03, 0.025), "secondary_color": None, "roughness": 0.86,
        "scale_m": 0.003, "sheen_weight": 0.8, "sheen_roughness": 0.45,
        "sheen_tint": (1.0, 0.92, 0.9)}),
    "wet_surface": (_b_wet_surface, {
        "base_color": (0.11, 0.105, 0.10), "wetness": 0.45, "scale_m": 0.008, "puddle_size_m": 0.8}),
    "frosted_glass": (_b_frosted_glass, {
        "roughness": 0.32, "ior": 1.5, "thin_wall": False, "tint": (0.92, 0.95, 0.95),
        "scale_m": 0.0004}),
    # v3.0: sparse bold tectonic plates (0.18 m) split by crisp primary fissures (0.05) on
    # deep #050507 obsidian (roughness 0.04-0.09); 75-85% of the surface stays jet-black glass.
    "obsidian_magma": (_b_obsidian_magma, {
        "crack_scale_m": 0.18, "crack_width": 0.05, "emission_strength": _MAGMA_DEFAULT_STRENGTH,
        "obsidian_roughness": (0.04, 0.09), "base_color": (0.0015, 0.0015, 0.0021),
        "coat_weight": 0.9}),
    "uv_dot_grid": (_b_uv_dot_grid, {
        "coords": "UV", "base_color": (0.80, 0.79, 0.76), "dot_color": "#1d3f9b",
        "repeat_u": 12.0, "repeat_v": 12.0, "dot_radius": 0.28, "coat_weight": 1.0,
        "roughness": 0.14, "shape": "dots", "edge_softness": 0.015}),
}

assert tuple(_PATTERNS) == PATTERN_NAMES


# Per-pattern parameter aliases (alias -> canonical name), resolved by build_pbr_pattern.
_PARAM_ALIASES = {"obsidian_magma": {"strength": "emission_strength"}}


def _resolve_aliases(key, params) -> dict:
    """Map aliases (``strength=`` -> ``emission_strength=``); conflicting values raise."""
    params = dict(params)
    for alias, canon in _PARAM_ALIASES.get(key, {}).items():
        if alias not in params:
            continue
        val = params.pop(alias)
        if canon in params and params[canon] is not None and val is not None \
                and float(params[canon]) != float(val):
            raise ValueError(f"build_pbr_pattern({key!r}): {alias}={val!r} conflicts with "
                             f"{canon}={params[canon]!r} (they are aliases)")
        if val is not None:
            params[canon] = val
    return params


def _pattern_key(pattern) -> str:
    key = str(pattern).strip().lower().replace("-", "_").replace(" ", "_")
    if key not in _PATTERNS:
        raise ValueError(f"unknown pattern {pattern!r}; valid: {list(PATTERN_NAMES)}")
    return key


def pattern_params(pattern) -> dict:
    """Default parameters of ``pattern`` (common keys: coords, seed, uv_size_m)."""
    key = _pattern_key(pattern)
    return {**_COMMON, **_PATTERNS[key][1]}


def _validate(key, P):
    for k, val in P.items():
        if k.endswith("_m") and val is not None and float(val) <= 0.0:
            raise ValueError(f"{key}: {k} must be > 0 metres; got {val!r}")
        if k.endswith("_range"):
            lo, hi = val
            if not 0.0 <= float(lo) <= float(hi) <= 1.0:
                raise ValueError(f"{key}: {k} must satisfy 0 <= lo <= hi <= 1; got {val!r}")
    if str(P["coords"]).upper() not in _COORD_OUTPUTS:
        raise ValueError(f"{key}: coords must be one of {sorted(_COORD_OUTPUTS)}; got {P['coords']!r}")


def _reset_tree(mat):
    tree = ensure_material_nodes(mat)
    tree.nodes.clear()
    out = tree.nodes.new("ShaderNodeOutputMaterial")
    out.name = out.label = "Material Output"
    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.name = "Principled BSDF"
    tree.links.new(_sock(bsdf.outputs, "BSDF"), _sock(out.inputs, "Surface"))
    return tree, bsdf


def build_pbr_pattern(mat, pattern, **params) -> dict:
    """Replace ``mat``'s node tree with a multi-scale procedural PBR network.

    Every pattern layers macro (0.3-2 m), meso (the material's identity) and micro (grain)
    bands into Base Color, a never-constant Roughness, and Bump (plus Coat / Sheen /
    Anisotropic / Transmission / Emission where the material calls for it). Sizes are in
    metres (see the module docstring). Unknown parameters raise ``TypeError`` listing the valid
    ones, and ``pattern_params(pattern)`` returns the defaults. Common parameters are
    ``coords`` ("OBJECT" | "UV" | "GENERATED"), ``seed`` (float offset) and ``uv_size_m``.

    Patterns: brushed_metal, anodized_grain, ceramic_glaze, weathered_stone, concrete,
    wood_grain, woven_fabric, wet_surface, frosted_glass, obsidian_magma, uv_dot_grid.
    ``obsidian_magma`` also accepts ``strength=`` as an alias of ``emission_strength=``.

    Returns ``{"pattern", "material", "bsdf", "vector", "base_color", "roughness", "height",
    "normal", "masks", "params", ...}``. The socket entries can feed bakes and audits. Layer
    ``add_imperfections`` on top afterwards.
    """
    key = _pattern_key(pattern)
    builder, defaults = _PATTERNS[key]
    params = _resolve_aliases(key, params)
    allowed = {**_COMMON, **defaults}
    unknown = sorted(set(params) - set(allowed))
    if unknown:
        raise TypeError(f"build_pbr_pattern({key!r}): unknown params {unknown}; valid: {sorted(allowed)}")
    P = {**allowed, **params}
    _validate(key, P)
    mat = _as_material(mat)
    tree, bsdf = _reset_tree(mat)
    g = _Graph(mat)
    res = builder(g, bsdf, P)
    _auto_layout(tree)
    mat["blenduh_pattern"] = key
    preview = P.get("base_color") or P.get("tint")
    if preview is not None:
        mat.diffuse_color = parse_color(preview)
    res.update(pattern=key, material=mat, bsdf=bsdf, params=P)
    return res


def obsidian_magma(mat, strength=None, **params) -> dict:
    """``build_pbr_pattern(mat, "obsidian_magma", ...)`` with ``strength=`` (alias of
    ``emission_strength=``, default 3.5): jet-black #050507 volcanic glass split by sparse,
    domain-warped crimson -> molten-orange tectonic fissures."""
    if strength is not None:
        params["strength"] = strength
    return build_pbr_pattern(mat, "obsidian_magma", **params)
