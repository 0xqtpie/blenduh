"""blenduh.environment — organic environment & atmosphere for Blender 5.x (verified on 5.3.1).

Set dressing that keeps architectural / product shots from sitting on a stark flat horizon:

* ``pine_tree``      one lacy, photographic conifer: slender curved bark trunk tapering into a
                     pointed leader, bare lower 18-25 %, then 8-14 separated whorls of drooping
                     boughs clad in toothed, see-through needle sprays, so twilight sky filters
                     between tiers and sprays (~1.5-4.5 k tris). Two materials: rough dark
                     bark + deep matte needles. Origin at z = 0.
* ``tree_line``      a staggered, multi-depth arc of varied pines behind a set.
* ``terrain_patch``  rolling ground that is exactly flat (z = 0) inside ``flat_radius``.
* ``scatter``        Geometry Nodes Poisson-disk scatter (slope + proximity masks, random yaw /
                     scale, optional realize) with the source assets hidden in an excluded
                     helper collection.
* ``mist_volume``    a BOUNDED mist / smoke domain (never a World volume): exponential height
                     falloff, 3D noise wisps, a smooth ellipsoidal edge mask that reaches 0 before
                     every wall (no box edges), optional clear ``exclude_box`` and a heat-lit
                     emission mode. Tagged ``obj["blenduh_volume"] = True``.

Conventions: metres, Z-up, deterministic for a given ``seed``; every builder is idempotent by
name (reruns replace their own datablocks and never leave ``.001`` copies). Geometry is built
with numpy + ``foreach_set`` (no operators), so it runs headless and fast.
Dependencies: stdlib + ``bpy`` / ``mathutils`` / ``numpy`` only.
"""

from __future__ import annotations

import math
import re

import numpy as np

from . import _compat as C

try:
    import bpy
    from mathutils import Vector
except ImportError:  # pragma: no cover - only outside Blender
    bpy = None
    Vector = None

__all__ = ["pine_tree", "tree_line", "terrain_patch", "scatter", "mist_volume",
           "PINE_DETAIL_LEVELS"]

_TAU = 2.0 * math.pi
_GOLDEN_ANGLE = math.pi * (3.0 - math.sqrt(5.0))

# ---------------------------------------------------------------------------
# Shared helpers: noise, mesh assembly, node wiring
# ---------------------------------------------------------------------------


class _Noise:
    """Smooth, seeded, unit-variance 3D noise (sum of random-direction sinusoids per octave).

    Pure numpy, isotropic on average and deterministic for a seed. ``__call__(p, freq)`` takes
    ``p`` of shape ``(N, 3)`` (or ``(N, 2)``) in metres and a base frequency in cycles / metre.
    """

    def __init__(self, seed: int, octaves: int = 4, waves: int = 7, lacunarity: float = 2.03,
                 gain: float = 0.52):
        rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
        d = rng.normal(size=(octaves, waves, 3))
        self.dirs = d / np.linalg.norm(d, axis=2, keepdims=True)
        self.phase = rng.uniform(0.0, _TAU, size=(octaves, waves))
        self.octaves, self.waves = octaves, waves
        self.lac, self.gain = lacunarity, gain

    def __call__(self, p, freq: float = 1.0, octaves: int | None = None) -> np.ndarray:
        p = np.asarray(p, dtype=np.float64)
        if p.shape[1] == 2:
            p = np.column_stack([p, np.zeros(len(p))])
        n_oct = self.octaves if octaves is None else max(1, min(int(octaves), self.octaves))
        out = np.zeros(len(p))
        amp, var = 1.0, 0.0
        for o in range(n_oct):
            f = _TAU * float(freq) * (self.lac ** o)
            out += amp * np.sin((p @ self.dirs[o].T) * f + self.phase[o]).sum(axis=1)
            var += amp * amp * self.waves * 0.5
            amp *= self.gain
        return out / math.sqrt(var)


class _MeshBuf:
    """Accumulate vertex / polygon chunks, then write one mesh with ``foreach_set``."""

    def __init__(self):
        self.co, self.loops, self.sizes, self.mat, self.smooth = [], [], [], [], []
        self.nv = 0

    def add(self, co, faces, mat: int = 0, smooth: bool = True) -> int:
        """``faces`` is an int array ``(F, k)`` (uniform size) or a list of index sequences
        local to ``co``. Returns the vertex offset of this chunk."""
        co = np.asarray(co, dtype=np.float64).reshape(-1, 3)
        off = self.nv
        self.co.append(co)
        self.nv += len(co)
        if isinstance(faces, np.ndarray):
            if faces.size:
                self.loops.append((faces.astype(np.int64) + off).ravel())
                self.sizes.append(np.full(len(faces), faces.shape[1], dtype=np.int64))
                nf = len(faces)
            else:
                nf = 0
        else:
            faces = [tuple(f) for f in faces]
            nf = len(faces)
            if nf:
                self.loops.append(np.fromiter((i + off for f in faces for i in f), dtype=np.int64))
                self.sizes.append(np.fromiter((len(f) for f in faces), dtype=np.int64, count=nf))
        if nf:
            self.mat.append(np.full(nf, int(mat), dtype=np.int64))
            self.smooth.append(np.full(nf, bool(smooth)))
        return off

    def add_polys(self, co, polys, mat: int = 0, smooth: bool = True, absolute: bool = False) -> int:
        """Add ``co`` plus several uniform-size face arrays (e.g. quads AND tris) in one chunk.

        Indices are local to ``co`` unless ``absolute`` (then they already index the buffer).
        Returns the vertex offset of ``co``."""
        co = np.asarray(co, dtype=np.float64).reshape(-1, 3)
        off = self.nv
        if len(co):
            self.co.append(co)
            self.nv += len(co)
        shift = 0 if absolute else off
        for f in polys:
            f = np.asarray(f, dtype=np.int64)
            if not f.size:
                continue
            self.loops.append((f + shift).ravel())
            self.sizes.append(np.full(len(f), f.shape[1], dtype=np.int64))
            self.mat.append(np.full(len(f), int(mat), dtype=np.int64))
            self.smooth.append(np.full(len(f), bool(smooth)))
        return off

    def merge(self, other: "_MeshBuf") -> None:
        """Append every chunk of ``other`` (indices re-based)."""
        off = self.nv
        self.co += other.co
        self.loops += [lp + off for lp in other.loops]
        self.sizes += other.sizes
        self.mat += other.mat
        self.smooth += other.smooth
        self.nv += other.nv

    @property
    def vertices(self) -> np.ndarray:
        return np.concatenate(self.co) if self.co else np.zeros((0, 3))

    def to_mesh(self, name: str):
        me = bpy.data.meshes.new(name)
        co = self.vertices
        loops = np.concatenate(self.loops) if self.loops else np.zeros(0, dtype=np.int64)
        sizes = np.concatenate(self.sizes) if self.sizes else np.zeros(0, dtype=np.int64)
        starts = np.zeros(len(sizes), dtype=np.int64)
        if len(sizes) > 1:
            starts[1:] = np.cumsum(sizes)[:-1]
        me.vertices.add(len(co))
        me.vertices.foreach_set("co", co.astype(np.float32).ravel())
        me.loops.add(len(loops))
        me.loops.foreach_set("vertex_index", loops.astype(np.int32))
        me.polygons.add(len(sizes))
        me.polygons.foreach_set("loop_start", starts.astype(np.int32))
        me.update(calc_edges=True)
        if len(sizes):
            me.polygons.foreach_set("material_index", np.concatenate(self.mat).astype(np.int32))
            smooth = np.concatenate(self.smooth)
            sharp = me.attributes.get("sharp_face") or me.attributes.new("sharp_face", "BOOLEAN", "FACE")
            sharp.data.foreach_set("value", ~smooth)
        me.update()
        return me


def _grid_faces(rows: int, cols: int, cyclic: bool = True) -> np.ndarray:
    """Quad indices for a ``rows x cols`` vertex grid (row-major), optionally cyclic in cols."""
    r = np.arange(rows - 1)[:, None]
    c = np.arange(cols if cyclic else cols - 1)[None, :]
    c1 = (c + 1) % cols
    a = r * cols + c
    b = r * cols + c1
    return np.stack([a, b, b + cols, a + cols], axis=-1).reshape(-1, 4)


def _smoothstep(e0, e1, x):
    t = np.clip((np.asarray(x, dtype=np.float64) - e0) / max(e1 - e0, 1e-12), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _new_object(name: str, mesh, collection: str):
    obj = bpy.data.objects.new(name, mesh)
    C.link_to_collection(obj, collection)
    return obj


def _feed(tree, sock, value):
    if isinstance(value, bpy.types.NodeSocket):
        link = tree.links.new(value, sock)
        if not link.is_valid:  # pragma: no cover - guards node-graph drift
            raise RuntimeError(f"invalid link {value.node.name}.{value.identifier} -> "
                               f"{sock.node.name}.{sock.identifier}")
    elif value is not None:
        sock.default_value = value


class _Nodes:
    """Tiny node-graph builder that auto-lays out nodes left-to-right."""

    def __init__(self, tree, x0: float = -1600.0):
        self.tree, self.x, self.y = tree, x0, 0.0

    def new(self, idname: str, **props):
        n = self.tree.nodes.new(idname)
        for k, v in props.items():
            setattr(n, k, v)  # enum props before touching sockets
        n.location = (self.x, self.y)
        self.y -= 190.0
        if self.y < -1400.0:
            self.y, self.x = 0.0, self.x + 220.0
        return n

    def link(self, a, b):
        _feed(self.tree, b, a)

    def math(self, op: str, a, b=None, clamp: bool = False):
        n = self.new("ShaderNodeMath", operation=op, use_clamp=clamp)
        _feed(self.tree, n.inputs[0], a)
        if b is not None:
            _feed(self.tree, n.inputs[1], b)
        return n.outputs[0]

    def map_range(self, value, from_min, from_max, to_min=0.0, to_max=1.0, interp="SMOOTHSTEP",
                  clamp=True):
        n = self.new("ShaderNodeMapRange", data_type="FLOAT", interpolation_type=interp, clamp=clamp)
        for ident, v in (("Value", value), ("From Min", from_min), ("From Max", from_max),
                         ("To Min", to_min), ("To Max", to_max)):
            _feed(self.tree, C.socket_by_id(n, ident), v)
        return C.socket_by_id(n, "Result", is_output=True)


# ---------------------------------------------------------------------------
# Materials (shared, get-or-create; rebuilt only if missing or outdated)
# ---------------------------------------------------------------------------

_MAT_VERSION = 1


def _fresh_material(name: str, kind: str):
    mat = bpy.data.materials.get(name)
    if mat is not None and mat.get("blenduh_env_material") == f"{kind}:{_MAT_VERSION}":
        return mat, False
    if mat is not None:
        C.remove_if_exists(name, "MATERIAL")
    mat = bpy.data.materials.new(name)
    mat["blenduh_env_material"] = f"{kind}:{_MAT_VERSION}"
    return mat, True


def _bark_material():
    mat, fresh = _fresh_material("BlenduhPineBark", "bark")
    if not fresh:
        return mat
    tree = C.ensure_material_nodes(mat)
    bsdf = C.get_bsdf(mat)
    N = _Nodes(tree)
    tc = N.new("ShaderNodeTexCoord")
    stretch = N.new("ShaderNodeMapping")  # vertical bark furrows: squash Z frequency
    stretch.inputs["Scale"].default_value = (7.0, 7.0, 0.9)
    N.link(tc.outputs["Object"], stretch.inputs["Vector"])
    furrow = N.new("ShaderNodeTexNoise", noise_dimensions="3D")
    furrow.inputs["Scale"].default_value = 3.0
    furrow.inputs["Detail"].default_value = 6.0
    furrow.inputs["Roughness"].default_value = 0.62
    furrow.inputs["Distortion"].default_value = 0.4
    N.link(stretch.outputs["Vector"], furrow.inputs["Vector"])
    blotch = N.new("ShaderNodeTexNoise", noise_dimensions="3D")
    blotch.inputs["Scale"].default_value = 1.6
    blotch.inputs["Detail"].default_value = 3.0
    N.link(tc.outputs["Object"], blotch.inputs["Vector"])
    mix = C.new_mix_node(tree, "RGBA", "MIX", factor=0.5, location=(N.x, N.y))
    N.link(N.map_range(blotch.outputs["Fac"], 0.35, 0.68), C.mix_socket(mix, "Factor"))
    C.mix_socket(mix, "A").default_value = C.parse_color((0.032, 0.024, 0.019))
    C.mix_socket(mix, "B").default_value = C.parse_color((0.072, 0.044, 0.030))
    darken = C.new_mix_node(tree, "RGBA", "MULTIPLY", factor=0.55, location=(N.x, N.y - 200))
    N.link(C.mix_socket(mix, "Result"), C.mix_socket(darken, "A"))
    N.link(furrow.outputs["Color"], C.mix_socket(darken, "B"))
    N.link(C.mix_socket(darken, "Result"), bsdf.inputs["Base Color"])
    N.link(N.map_range(furrow.outputs["Fac"], 0.3, 0.7, 0.97, 0.84, "LINEAR"), bsdf.inputs["Roughness"])
    bump = N.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.75
    bump.inputs["Distance"].default_value = 0.02
    N.link(furrow.outputs["Fac"], bump.inputs["Height"])
    N.link(bump.outputs["Normal"], bsdf.inputs["Normal"])
    C.set_bsdf_input(bsdf, "Specular IOR Level", 0.3)
    return mat


def _needle_material():
    mat, fresh = _fresh_material("BlenduhPineNeedles", "needles")
    if not fresh:
        return mat
    tree = C.ensure_material_nodes(mat)
    bsdf = C.get_bsdf(mat)
    N = _Nodes(tree)
    tc = N.new("ShaderNodeTexCoord")
    info = N.new("ShaderNodeObjectInfo")  # per-tree tint variation
    patch = N.new("ShaderNodeTexNoise", noise_dimensions="3D")
    patch.inputs["Scale"].default_value = 0.9
    patch.inputs["Detail"].default_value = 4.0
    N.link(tc.outputs["Object"], patch.inputs["Vector"])
    fine = N.new("ShaderNodeTexNoise", noise_dimensions="3D")
    fine.inputs["Scale"].default_value = 9.0
    fine.inputs["Detail"].default_value = 2.0
    N.link(tc.outputs["Object"], fine.inputs["Vector"])
    fac = N.math("ADD", N.map_range(patch.outputs["Fac"], 0.32, 0.7, 0.0, 0.75),
                 N.math("MULTIPLY", info.outputs["Random"], 0.35))
    mix = C.new_mix_node(tree, "RGBA", "MIX", factor=0.5, location=(N.x, N.y))
    N.link(fac, C.mix_socket(mix, "Factor"))
    C.mix_socket(mix, "A").default_value = C.parse_color((0.010, 0.026, 0.011))  # deep conifer
    C.mix_socket(mix, "B").default_value = C.parse_color((0.026, 0.038, 0.014))  # olive / sunlit
    N.link(C.mix_socket(mix, "Result"), bsdf.inputs["Base Color"])
    N.link(N.map_range(fine.outputs["Fac"], 0.3, 0.7, 0.62, 0.84, "LINEAR"), bsdf.inputs["Roughness"])
    C.set_bsdf_input(bsdf, "Specular IOR Level", 0.28)  # matte needles: no plastic sheen
    C.set_bsdf_input(bsdf, "Diffuse Roughness", 0.5)
    return mat


def _ground_material():
    mat, fresh = _fresh_material("BlenduhTerrainGround", "ground")
    if not fresh:
        return mat
    tree = C.ensure_material_nodes(mat)
    bsdf = C.get_bsdf(mat)
    N = _Nodes(tree)
    tc = N.new("ShaderNodeTexCoord")
    big = N.new("ShaderNodeTexNoise", noise_dimensions="3D")
    big.inputs["Scale"].default_value = 0.12
    big.inputs["Detail"].default_value = 5.0
    N.link(tc.outputs["Object"], big.inputs["Vector"])
    fine = N.new("ShaderNodeTexNoise", noise_dimensions="3D")
    fine.inputs["Scale"].default_value = 3.0
    fine.inputs["Detail"].default_value = 4.0
    N.link(tc.outputs["Object"], fine.inputs["Vector"])
    mix = C.new_mix_node(tree, "RGBA", "MIX", factor=0.5, location=(N.x, N.y))
    N.link(N.map_range(big.outputs["Fac"], 0.38, 0.66), C.mix_socket(mix, "Factor"))
    C.mix_socket(mix, "A").default_value = C.parse_color((0.030, 0.040, 0.016))  # dull grass
    C.mix_socket(mix, "B").default_value = C.parse_color((0.052, 0.042, 0.030))  # earth
    N.link(C.mix_socket(mix, "Result"), bsdf.inputs["Base Color"])
    N.link(N.map_range(fine.outputs["Fac"], 0.3, 0.7, 0.82, 0.96, "LINEAR"), bsdf.inputs["Roughness"])
    bump = N.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.35
    bump.inputs["Distance"].default_value = 0.03
    N.link(fine.outputs["Fac"], bump.inputs["Height"])
    N.link(bump.outputs["Normal"], bsdf.inputs["Normal"])
    C.set_bsdf_input(bsdf, "Specular IOR Level", 0.3)
    return mat


# ---------------------------------------------------------------------------
# 1. pine_tree
# ---------------------------------------------------------------------------

PINE_DETAIL_LEVELS = {
    "low": dict(trunk_sides=6, trunk_rings=10, branch_sides=3, branch_segs=3, per_whorl=(4, 5),
                teeth=3, spray_spacing=0.33, pendants=1, tri_budget=2300, stubs=1),
    "medium": dict(trunk_sides=8, trunk_rings=16, branch_sides=3, branch_segs=3, per_whorl=(4, 6),
                   teeth=5, spray_spacing=0.24, pendants=2, tri_budget=4100, stubs=3),
    "high": dict(trunk_sides=10, trunk_rings=24, branch_sides=4, branch_segs=6, per_whorl=(5, 7),
                 teeth=7, spray_spacing=0.17, pendants=3, tri_budget=11000, stubs=4),
}

_BARK, _NEEDLE = 0, 1
_Z = np.array([0.0, 0.0, 1.0])


class _Spine:
    """Seeded curved trunk axis: lean that grows with height + a gentle S-wobble."""

    def __init__(self, height, rng):
        self.h = float(height)
        a = rng.uniform(0.0, _TAU)
        self.lean_dir = np.array([math.cos(a), math.sin(a), 0.0])
        self.perp = np.array([-math.sin(a), math.cos(a), 0.0])
        self.lean = self.h * rng.uniform(0.015, 0.04)
        self.wob = self.h * rng.uniform(0.007, 0.014)
        self.wob_f = rng.uniform(1.1, 2.0)
        self.wob_p = rng.uniform(0.0, _TAU)

    def __call__(self, t):
        t = np.atleast_1d(np.asarray(t, dtype=np.float64))
        lateral = (self.lean * t ** 1.7)[:, None] * self.lean_dir
        lateral += (self.wob * t * np.sin(t * math.pi * self.wob_f + self.wob_p))[:, None] * self.perp
        lateral[:, 2] = t * self.h
        return lateral


def _tube(buf, path, radii, sides, mat, rng=None, noise=None, bark_amp=0.0, cap_tip=True,
          cap_base=False, horizontal_rings=False):
    """Sweep a tapered circular tube along ``path`` (N,3) with ``radii`` (N,)."""
    path = np.asarray(path, dtype=np.float64)
    n = len(path)
    tang = np.gradient(path, axis=0)
    tang /= np.linalg.norm(tang, axis=1, keepdims=True) + 1e-12
    ang = np.linspace(0.0, _TAU, sides, endpoint=False) + (rng.uniform(0, _TAU) if rng is not None else 0.0)
    cs, sn = np.cos(ang), np.sin(ang)
    if horizontal_rings:
        u = np.tile([1.0, 0.0, 0.0], (n, 1))
        v = np.tile([0.0, 1.0, 0.0], (n, 1))
    else:
        ref = np.where((np.abs(tang[:, 2]) < 0.95)[:, None], _Z, np.array([1.0, 0.0, 0.0]))
        u = np.cross(tang, ref)
        u /= np.linalg.norm(u, axis=1, keepdims=True)
        v = np.cross(tang, u)
    r = np.asarray(radii, dtype=np.float64)[:, None, None]
    rings = path[:, None, :] + r * (cs[None, :, None] * u[:, None, :] + sn[None, :, None] * v[:, None, :])
    if noise is not None and bark_amp > 0.0:
        flat = rings.reshape(-1, 3)
        d = noise(flat * np.array([1.0, 1.0, 0.18]), freq=2.2, octaves=3)
        center = np.repeat(path, sides, axis=0)
        flat[:] = center + (flat - center) * (1.0 + bark_amp * d)[:, None]
    co = rings.reshape(-1, 3)
    tris = []
    if cap_tip:
        tip = path[-1] + tang[-1] * radii[-1] * 2.5
        co = np.vstack([co, tip[None]])
        last = (n - 1) * sides
        j = np.arange(sides)
        tris.append(np.column_stack([last + j, last + (j + 1) % sides, np.full(sides, n * sides)]))
    polys = [_grid_faces(n, sides, cyclic=True)] + tris
    off = buf.add_polys(co, polys, mat=mat, smooth=True)
    if cap_base:  # n-gon bottom cap, facing down
        buf.add_polys(np.zeros((0, 3)), [np.arange(sides)[::-1][None] + off], mat=mat, smooth=True,
                      absolute=True)
    return co


def _sprays(buf, origins, dirs, lengths, widths, hang, droop, teeth, rng, roll=0.0, side_hint=None):
    """Batch of toothed needle sprays (vectorised: one numpy pass per bough).

    Each spray is a drooping midrib carrying ``teeth`` saw-tooth needle clumps per side; the
    notches between teeth reach the midrib, so the spray is feathery and see-through rather
    than a solid leaf. Teeth splay forward / outward and hang below the midrib (``hang``), so a
    spray keeps a ragged silhouette from the side too. ``origins`` / ``dirs`` (n,3); ``lengths``
    / ``widths`` (tooth reach) / ``hang`` / ``droop`` (n,). ``roll`` (scalar or (n,), radians)
    twists each spray about its midrib; ``side_hint`` (n,3) sets the spray plane for pendant
    (near-vertical) sprays. Topology: ``teeth + 1`` midrib verts + ``2 * teeth`` tips and
    ``2 * teeth`` triangles sharing the midrib edges (consistent winding, normals up / out).
    """
    n, k = len(origins), int(teeth)
    if n == 0:
        return
    d = dirs / (np.linalg.norm(dirs, axis=1, keepdims=True) + 1e-12)
    side = np.cross(d, _Z) if side_hint is None else np.cross(d, np.cross(side_hint, d))
    bad = np.linalg.norm(side, axis=1) < 1e-4
    side[bad] = np.array([1.0, 0.0, 0.0])
    side /= np.linalg.norm(side, axis=1, keepdims=True)
    up = np.cross(side, d)
    up /= np.linalg.norm(up, axis=1, keepdims=True)
    roll = np.broadcast_to(np.asarray(roll, dtype=np.float64), (n,))
    side, up = (np.cos(roll)[:, None] * side + np.sin(roll)[:, None] * up,
                np.cos(roll)[:, None] * up - np.sin(roll)[:, None] * side)
    L = lengths[:, None]
    jm = np.linspace(0.0, 1.0, k + 1)[None, :]                           # midrib stations
    mid = (origins[:, None, :] + d[:, None, :] * (L * jm)[..., None]
           - _Z * (droop[:, None] * L * jm * jm)[..., None])             # (n, k+1, 3)
    jt = (np.arange(k)[None, :] + 0.5) / k                               # tooth stations
    env = 0.5 + 0.5 * np.sin(np.pi * np.clip(0.15 + 0.85 * jt, 0.0, 1.0))  # widest mid-spray
    base = 0.5 * (mid[:, :-1] + mid[:, 1:])                              # (n, k, 3)
    tips = []
    for sgn in (1.0, -1.0):
        reach = widths[:, None] * env * rng.uniform(0.6, 1.35, (n, k))   # ragged tooth lengths
        fwd = rng.uniform(0.6, 1.25, (n, k))                             # teeth sweep forward
        hng = hang[:, None] * rng.uniform(0.5, 1.3, (n, k))
        tips.append(base + (d[:, None, :] * (fwd * reach)[..., None]
                            + sgn * side[:, None, :] * reach[..., None]
                            - up[:, None, :] * (hng * reach)[..., None]))
    co = np.concatenate([mid, tips[0], tips[1]], axis=1)                 # (n, 3k+1, 3)
    i = np.arange(k)
    left = np.stack([i + 1, i, k + 1 + i], 1)                            # normal ~ +up
    right = np.stack([i, i + 1, 2 * k + 1 + i], 1)
    tri = np.concatenate([left, right], 0)
    offs = (np.arange(n) * (3 * k + 1))[:, None, None]
    buf.add_polys(co.reshape(-1, 3), [(tri[None] + offs).reshape(-1, 3)], mat=_NEEDLE, smooth=True)


def _build_pine(height, crown_radius, seed, detail, openness=0.45, bare_trunk=None):
    P = PINE_DETAIL_LEVELS[detail]
    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    noise = _Noise(int(seed) * 7 + 3)
    h = float(height)
    s = h / 7.0                                   # linear size factor (sprays scale with the tree)
    cr = float(crown_radius)
    op = float(np.clip(openness, 0.0, 1.0))
    spine = _Spine(h, rng)
    buf = _MeshBuf()

    # --- trunk: slender, tapering all the way into the leader spire; base ring exactly at z = 0
    r0 = h * 0.0125
    t_tr = np.linspace(0.0, 1.0, P["trunk_rings"]) ** 1.1
    flare = 1.0 + 0.45 * np.exp(-t_tr * h / 0.3)

    def trunk_r(t):
        return r0 * np.maximum(1.0 - np.asarray(t), 0.035) ** 0.95

    _tube(buf, spine(t_tr), trunk_r(t_tr) * flare, P["trunk_sides"], _BARK, rng=rng, noise=noise,
          bark_amp=0.07, cap_tip=True, cap_base=True, horizontal_rings=True)

    # --- bare lower trunk (18-25 % of the height) with a few dead twig stubs, like real pines
    bare = float(bare_trunk) if bare_trunk is not None else rng.uniform(0.18, 0.25)
    bare = float(np.clip(bare, 0.05, 0.6))
    for _ in range(P["stubs"]):
        tb = rng.uniform(0.35, 0.95) * bare
        a = rng.uniform(0.0, _TAU)
        Ls = rng.uniform(0.12, 0.32) * s
        sj = np.linspace(0.0, 1.0, 3)
        origin = spine(tb)[0]
        dirv = np.array([math.cos(a), math.sin(a), rng.uniform(-0.5, 0.15)])
        pts = origin + np.outer(sj * Ls, dirv / np.linalg.norm(dirv))
        _tube(buf, pts, (0.35 * float(trunk_r(tb)) + 0.004) * (1.0 - 0.8 * sj), 3, _BARK, rng=rng)

    # --- whorls: 8-14 separated tiers with real sky gaps between them
    top_t = 0.93
    n_whorls = int(np.clip(round(5.0 + 0.75 * h), 8, 14))
    # the lowest whorl attaches above the bare line; the crown is remapped below so its lowest
    # drooping needles end exactly on the bare line
    attach0 = bare + 0.26 * cr / h
    trunk_buf, buf = buf, _MeshBuf()
    span = top_t - attach0
    gap = span / n_whorls
    whorl_t = attach0 + gap * (np.arange(n_whorls) + 0.5 + rng.uniform(-0.22, 0.22, n_whorls))
    whorl_t[0] = attach0 + gap * rng.uniform(0.0, 0.15)
    asym_dir = rng.uniform(0.0, _TAU)
    asym_amt = rng.uniform(0.1, 0.24)
    spray_w = 0.22 * s * (1.25 - 0.5 * op)        # needle-tooth reach
    # spray spacing grows with tree size and whorl count -> polycount stays in budget
    spacing = P["spray_spacing"] * s * (0.75 + 0.7 * op) * (n_whorls / 10.0)
    plan = []  # (u, azimuth, length, t, elevation, sag, curl) per primary bough
    for w, tw in enumerate(whorl_t):
        u = (tw - attach0) / span                 # 0 at the lowest whorl, 1 at the leader
        nb = int(rng.integers(P["per_whorl"][0], P["per_whorl"][1] + 1))
        if u > 0.8:
            nb = max(3, nb - 1)
        a0 = w * _GOLDEN_ANGLE + rng.uniform(0.0, _TAU)
        profile = (1.0 - u) ** 0.82 * (0.78 + 0.22 * _smoothstep(0.0, 0.18, u))
        for b in range(nb):
            if rng.random() < 0.06 + 0.12 * op * (1.0 - u):
                continue                          # shaded-out / missing bough -> big sky window
            a = a0 + b * _TAU / nb + rng.uniform(-0.45, 0.45)
            L = cr * profile * rng.uniform(0.68, 1.12) * (1.0 + asym_amt * math.cos(a - asym_dir))
            if rng.random() < 0.1:
                L *= rng.uniform(0.35, 0.6)       # broken / short bough
            L = max(L, 0.16 * s)
            tb = tw + rng.uniform(-0.15, 0.15) * gap
            # primary bough: leaves the trunk level-ish, droops with gravity, tips turn up a bit
            elev = math.radians(-8.0 + 38.0 * u + rng.uniform(-6.0, 6.0))
            sag = (0.30 - 0.20 * u) * rng.uniform(0.75, 1.25)
            curl = rng.uniform(-0.25, 0.25)
            plan.append((u, a, L, tb, elev, sag, curl))

    # --- triangle budget: widen spray spacing (never shrink) if this crown would overshoot
    k2 = 2 * P["teeth"]
    keep_frac = 0.9 - 0.22 * op
    fixed = (sum(int((sz - 2).sum()) for sz in trunk_buf.sizes)
             + len(plan) * P["branch_sides"] * (2 * P["branch_segs"] + 1)
             + len(plan) * 0.5 * P["pendants"] * 0.6 * k2 + 8 * k2)

    def spray_tris(sp):
        return sum((2 * max(1, int(L * 0.85 / sp)) * keep_frac + 1) * k2 for _u, _a, L, *_ in plan)

    for _ in range(12):
        est = fixed + spray_tris(spacing)
        if est <= P["tri_budget"]:
            break
        spacing *= 1.0 + 0.6 * (est - P["tri_budget"]) / est + 0.02

    for u, a, L, tb, elev, sag, curl in plan:
        nseg = P["branch_segs"]
        sj = np.linspace(0.0, 1.0, nseg + 1)
        az = a + curl * sj
        hor = sj * L * math.cos(elev)
        z = L * (math.sin(elev) * sj - sag * sj ** 2 + 0.10 * sj ** 3)
        origin = spine(tb)[0]
        tr = float(trunk_r(tb))
        pts = np.column_stack([np.cos(az) * (hor + tr * 0.4), np.sin(az) * (hor + tr * 0.4), z]) + origin
        rb0 = min(tr * 0.5, 0.04 * s) + 0.005
        _tube(buf, pts, rb0 * (1.0 - 0.8 * sj), P["branch_sides"], _BARK, rng=rng)

        # pinnate side sprays (both sides, staggered), shrinking toward the bough tip
        n_st = max(1, int(L * 0.85 / spacing))
        st = np.clip(np.linspace(0.16, 0.9, n_st) + rng.uniform(-0.04, 0.04, n_st), 0.1, 0.95)
        st = np.repeat(st, 2) + np.tile([0.0, 0.5 / max(n_st, 1)], n_st) * 0.6
        sign = np.tile([1.0, -1.0], n_st) * (1.0 if rng.random() < 0.5 else -1.0)
        kept = rng.random(len(st)) > 0.1 + 0.22 * op       # ragged: some sprays missing
        st, sign = np.clip(st[kept], 0.1, 0.97), sign[kept]
        n_sp = len(st)
        fidx = st * nseg
        i0 = np.minimum(fidx.astype(int), nseg - 1)
        f = (fidx - i0)[:, None]
        org = pts[i0] * (1 - f) + pts[i0 + 1] * f
        tang = pts[i0 + 1] - pts[i0]
        tang /= np.linalg.norm(tang, axis=1, keepdims=True)
        sv = np.column_stack([-np.sin(az[i0]), np.cos(az[i0]), np.zeros(n_sp)])
        beta = np.radians(rng.uniform(32.0, 62.0, n_sp))
        dirs = (np.cos(beta)[:, None] * tang + (np.sin(beta) * sign)[:, None] * sv
                + _Z * rng.uniform(-0.3, 0.3, n_sp)[:, None])
        size = (1.0 - 0.5 * st) * (0.5 + 0.5 * (1.0 - u)) * rng.uniform(0.7, 1.2, n_sp)
        lens = np.minimum(1.15 * s * size, 0.85 * L)
        # terminal spray extends the bough tip
        tip_dir = pts[-1] - pts[-2]
        org = np.vstack([org, pts[-1:] - tip_dir * 0.2])
        dirs = np.vstack([dirs, tip_dir[None] + _Z * 0.08 * np.linalg.norm(tip_dir)])
        lens = np.append(lens, min(0.75 * s * (0.55 + 0.45 * (1.0 - u)) * rng.uniform(0.8, 1.15), 0.9 * L))
        size = np.append(size, 0.6 + 0.4 * (1.0 - u))
        k = len(lens)
        _sprays(buf, org, dirs, lens, spray_w * size * rng.uniform(0.8, 1.2, k),
                hang=rng.uniform(0.55, 1.1, k) * (1.25 - 0.5 * u),
                droop=rng.uniform(0.12, 0.4, k) * (1.0 - 0.6 * u), teeth=P["teeth"], rng=rng,
                roll=rng.uniform(-0.9, 0.9, k))
        # pendant "curtain" sprays hanging from the underside of lower / mid boughs
        n_pd = int(rng.integers(0, P["pendants"] + 1)) if 0.12 < u < 0.75 else 0
        if n_pd:
            sp = rng.uniform(0.3, 0.9, n_pd)
            fidx = sp * nseg
            i0 = np.minimum(fidx.astype(int), nseg - 1)
            f = (fidx - i0)[:, None]
            org = pts[i0] * (1 - f) + pts[i0 + 1] * f
            tang = pts[i0 + 1] - pts[i0]
            tang /= np.linalg.norm(tang, axis=1, keepdims=True)
            dirs = -_Z + 0.45 * tang + rng.normal(0.0, 0.2, (n_pd, 3))
            plen = 0.42 * s * (1.0 - 0.6 * u) * rng.uniform(0.6, 1.1, n_pd)
            _sprays(buf, org, dirs, plen, spray_w * 0.8 * rng.uniform(0.8, 1.2, n_pd),
                    hang=rng.uniform(0.2, 0.5, n_pd), droop=np.zeros(n_pd), teeth=P["teeth"],
                    rng=rng, side_hint=tang)

    # --- exact bare trunk: squash the crown (anchored at the top whorl) onto the bare line
    cv = buf.vertices
    anchor = top_t * h
    lowest = float(cv[:, 2].min())
    if lowest < anchor - 1e-6:
        cv[:, 2] = anchor + (cv[:, 2] - anchor) * ((anchor - bare * h) / (anchor - lowest))
    buf.co = [cv]
    trunk_buf.merge(buf)
    buf = trunk_buf

    # --- leader: the thin spire carries a few small, steep sprays hugging the stem to the tip
    for tt, nl, ln in ((top_t + 0.012, 3, 0.32), (0.962, 3, 0.24), (0.982, 2, 0.16)):
        ang = rng.uniform(0.0, _TAU) + np.arange(nl) * _TAU / nl + rng.uniform(-0.4, 0.4, nl)
        org = np.repeat(spine(tt), nl, axis=0)
        dirs = np.column_stack([np.cos(ang), np.sin(ang), np.full(nl, rng.uniform(1.0, 1.6))])
        lens = ln * s * rng.uniform(0.8, 1.15, nl)
        _sprays(buf, org, dirs, lens, spray_w * 0.6 * np.ones(nl), hang=np.full(nl, 0.5),
                droop=np.full(nl, 0.1), teeth=P["teeth"], rng=rng, roll=rng.uniform(-0.6, 0.6, nl))

    co = buf.vertices
    co[:, 2] = np.maximum(co[:, 2], 0.0)  # nothing ever below the root plane
    buf.co = [co]
    return buf, {"spine_top": spine(1.0)[0], "base_t": bare, "whorls": int(n_whorls),
                 "branches": len(plan)}


def pine_tree(name: str, height: float = 7.0, crown_radius: float | None = None, seed: int = 42,
              detail: str = "medium", collection: str = "SET", openness: float = 0.45,
              bare_trunk: float | None = None):
    """Build one lacy, photographic conifer; returns the mesh object (origin at z = 0).

    Slender, subtly curved bark trunk (seeded lean / S-bend, root flare, base ring exactly at
    z = 0) that tapers into a pointed leader spire, a bare lower trunk (``bare_trunk`` fraction of
    the height, seeded 0.18-0.25 by default, with a few dead twig stubs), then 8-14 SEPARATED,
    irregular whorls with sky gaps between them. Each whorl has 4-7 radiating, drooping primary
    boughs (angular jitter, varied lengths, asymmetric crown, occasional missing / broken bough)
    clad in alternate pinnate needle sprays: flat, serrated, tent-shaped fronds whose edges hang
    below the midrib, with open space between them so sky filters through the canopy.
    ``openness`` (0 dense .. 1 airy, default 0.45) widens spray spacing, narrows sprays and drops
    more boughs. ~1.5-4.5 k triangles at ``medium``; ``detail`` in ``low`` / ``medium`` / ``high``.
    Material slot 0 = ``BlenduhPineBark``, slot 1 = ``BlenduhPineNeedles`` (deep matte conifer,
    per-tree tint via Object Info Random). ``crown_radius`` defaults to ``0.28 * height``.
    Idempotent by ``name``.
    """
    key = str(detail).lower()
    if key not in PINE_DETAIL_LEVELS:
        raise ValueError(f"pine_tree: detail must be one of {list(PINE_DETAIL_LEVELS)}, got {detail!r}")
    if height <= 0.5:
        raise ValueError(f"pine_tree: height must be > 0.5 m, got {height}")
    cr = float(crown_radius) if crown_radius is not None else 0.28 * float(height)
    if cr <= 0.0:
        raise ValueError(f"pine_tree: crown_radius must be > 0, got {crown_radius}")
    if not 0.0 <= float(openness) <= 1.0:
        raise ValueError(f"pine_tree: openness must be in [0, 1], got {openness}")
    if bare_trunk is not None and not 0.05 <= float(bare_trunk) <= 0.6:
        raise ValueError(f"pine_tree: bare_trunk must be in [0.05, 0.6], got {bare_trunk}")
    C.remove_if_exists(name, "OBJECT")
    C.remove_if_exists(name, "MESH")
    buf, info = _build_pine(float(height), cr, int(seed), key, float(openness), bare_trunk)
    me = buf.to_mesh(name)
    me.materials.append(_bark_material())
    me.materials.append(_needle_material())
    obj = _new_object(name, me, collection)
    obj["blenduh_role"] = "backdrop"  # set dressing: never a hero / framing target
    obj["blenduh_env"] = "pine_tree"
    obj["blenduh_seed"] = int(seed)
    obj["blenduh_height"] = float(height)
    obj["blenduh_crown_radius"] = cr
    obj["blenduh_whorls"] = info["whorls"]
    obj["blenduh_bare_trunk"] = float(info["base_t"])
    obj["blenduh_openness"] = float(openness)
    return obj


# ---------------------------------------------------------------------------
# 2. tree_line
# ---------------------------------------------------------------------------

def _ground_z(ground, x, y, z_hint=0.0):
    """World Z of ``ground``'s evaluated surface under (x, y) via a downward ray, or None."""
    dg = bpy.context.evaluated_depsgraph_get()
    ev = ground.evaluated_get(dg)
    mw = ev.matrix_world
    inv = mw.inverted()
    origin = inv @ Vector((x, y, z_hint + 1000.0))
    direction = (inv.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized()
    hit, loc, _n, _i = ev.ray_cast(origin, direction, distance=1e5)
    return (mw @ loc).z if hit else None


def tree_line(name: str, count: int = 8, arc_radius: float = 24.0, arc_span_deg: float = 110.0,
              center=(0.0, 0.0, 0.0), azimuth_center_deg: float = 0.0, height_range=(6.0, 11.5),
              depth_jitter: float = 4.0, seed: int = 42, collection: str = "SET",
              detail: str = "medium", ground=None, openness: float = 0.45) -> list:
    """Place a staggered, multi-depth arc of varied ``pine_tree``s behind a set.

    Azimuth 0 = +Y (behind the subject for the default -Y camera), +90 = +X. Trees alternate
    between a near and a far row (``depth_jitter`` metres apart, plus jitter), with varied
    heights in ``height_range``, crown radii, Z rotations, seeds, crown ``openness`` (jittered
    +/- 0.12 around the given value), bare-trunk ratio (0.18-0.25) and per-tree needle tint, so
    the camera sees a layered, lacy forest edge rather than a flat horizon. Objects are named ``<name>_00`` ...; a rerun removes every
    previous ``<name>_NN`` (also when ``count`` shrinks). ``ground`` (optional mesh, e.g. a
    ``terrain_patch``) drops each trunk onto its surface (sunk 5 cm).
    """
    count = int(count)
    if count < 1:
        raise ValueError(f"tree_line: count must be >= 1, got {count}")
    if not 0.0 <= float(openness) <= 1.0:
        raise ValueError(f"tree_line: openness must be in [0, 1], got {openness}")
    lo_h, hi_h = float(height_range[0]), float(height_range[1])
    if not 0.5 < lo_h <= hi_h:
        raise ValueError(f"tree_line: bad height_range {height_range!r}")
    pat = re.compile(rf"^{re.escape(name)}_\d+$")
    for ob in [o for o in bpy.data.objects if pat.match(o.name)]:
        C.remove_if_exists(ob.name, "OBJECT")
    for me in [m for m in bpy.data.meshes if pat.match(m.name) and m.users == 0]:
        bpy.data.meshes.remove(me)

    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    cx, cy, cz = (float(v) for v in center)
    span = math.radians(float(arc_span_deg))
    az0 = math.radians(float(azimuth_center_deg))
    # Evenly spread slots (jittered) so the arc reads as a continuous wood line.
    slots = (np.arange(count) + 0.5) / count - 0.5 if count > 1 else np.zeros(1)
    heights = lo_h + (hi_h - lo_h) * ((rng.permutation(count) + rng.uniform(0.1, 0.9, count)) / count)
    trees = []
    for i in range(count):
        az = az0 + span * (slots[i] + rng.uniform(-0.3, 0.3) / max(count, 1))
        row = (i % 2) - 0.5  # alternate near / far row
        radial = float(arc_radius) + depth_jitter * (row * 0.6 + rng.uniform(-0.2, 0.2))
        if heights[i] > lo_h + 0.7 * (hi_h - lo_h):
            radial += 0.15 * depth_jitter  # tallest trees sit slightly further back
        x = cx + math.sin(az) * radial
        y = cy + math.cos(az) * radial
        h = float(heights[i])
        cr = h * rng.uniform(0.24, 0.33)
        op = float(np.clip(float(openness) + rng.uniform(-0.12, 0.12), 0.0, 1.0))
        tree = pine_tree(f"{name}_{i:02d}", height=h, crown_radius=cr,
                         seed=int(seed) * 1009 + i * 7919 + 17, detail=detail, collection=collection,
                         openness=op, bare_trunk=rng.uniform(0.18, 0.25))
        z = cz
        if ground is not None:
            gz = _ground_z(ground, x, y, cz)
            if gz is not None:
                z = gz - 0.05
        tree.location = (x, y, z)
        tree.rotation_euler = (0.0, 0.0, rng.uniform(0.0, _TAU))
        tree["blenduh_tree_line"] = name
        trees.append(tree)
    return trees


# ---------------------------------------------------------------------------
# 3. terrain_patch
# ---------------------------------------------------------------------------

def terrain_patch(name: str, size=(40.0, 40.0), relief: float = 0.8, flat_radius: float = 8.0,
                  subdivisions: int = 64, seed: int = 42, collection: str = "SET"):
    """Gently rolling ground: exactly flat (z = 0.0) inside ``flat_radius``, rising organically
    beyond it with a smooth (C1) radial falloff.

    Heights stay in ``[0, relief]``: a blend of multi-octave noise and a slow rise with distance,
    so the far edge rolls upward like a bowl of low hills around a level set / terrace. Quad grid
    of ``(subdivisions + 1)^2`` vertices centred on the origin, upward (outward) normals, smooth
    shading, planar ``UVMap`` in ``[0, 1]``, ``BlenduhTerrainGround`` material. Idempotent by name.
    """
    sx, sy = float(size[0]), float(size[1])
    n = int(subdivisions)
    if n < 2 or sx <= 0 or sy <= 0:
        raise ValueError(f"terrain_patch: need subdivisions >= 2 and positive size, got {n}, {size}")
    C.remove_if_exists(name, "OBJECT")
    C.remove_if_exists(name, "MESH")
    xs = np.linspace(-sx / 2, sx / 2, n + 1)
    ys = np.linspace(-sy / 2, sy / 2, n + 1)
    X, Y = np.meshgrid(xs, ys)  # rows = y, cols = x
    pts = np.column_stack([X.ravel(), Y.ravel()])
    r = np.hypot(pts[:, 0], pts[:, 1])
    fr = max(float(flat_radius), 0.0)
    extent = max(0.5 * min(sx, sy) - fr, 1.0)
    blend = max(min(0.35 * extent, 6.0), 0.5)
    w = _smoothstep(fr, fr + blend, r)
    w[r <= fr] = 0.0
    noise = _Noise(int(seed) * 13 + 5, octaves=3, gain=0.42)
    wl = max(min(sx, sy) * 0.3, 3.0)  # dominant hill wavelength
    nval = 0.5 + 0.5 * np.tanh(0.75 * noise(pts, freq=1.0 / wl))  # smooth squash, no clipped plateaus
    rise = _smoothstep(fr, fr + extent * 1.1, r)
    z = float(relief) * w * (0.6 * nval + 0.4 * rise)
    z[w == 0.0] = 0.0
    co = np.column_stack([pts, z])
    faces = _grid_faces(n + 1, n + 1, cyclic=False)  # CCW from above -> +Z normals
    buf = _MeshBuf()
    buf.add(co, faces, mat=0, smooth=True)
    me = buf.to_mesh(name)
    uv = me.uv_layers.new(name="UVMap")
    loop_v = np.empty(len(me.loops), dtype=np.int32)
    me.loops.foreach_get("vertex_index", loop_v)
    uvs = np.column_stack([(co[loop_v, 0] + sx / 2) / sx, (co[loop_v, 1] + sy / 2) / sy])
    uv.data.foreach_set("uv", uvs.astype(np.float32).ravel())
    me.materials.append(_ground_material())
    obj = _new_object(name, me, collection)
    obj["blenduh_role"] = "backdrop"
    obj["blenduh_env"] = "terrain_patch"
    obj["blenduh_flat_radius"] = fr
    return obj


# ---------------------------------------------------------------------------
# 4. scatter (Geometry Nodes)
# ---------------------------------------------------------------------------

def _find_layer_collection(layer_coll, name):
    if layer_coll.collection.name == name:
        return layer_coll
    for child in layer_coll.children:
        found = _find_layer_collection(child, name)
        if found is not None:
            return found
    return None


def _asset_collection(name, assets, parent):
    """Collection holding the scatter sources, excluded from the view layer (instances still
    evaluate). ``assets`` may be a Collection, one object or a list of objects."""
    if isinstance(assets, bpy.types.Collection):
        coll = assets
        if coll not in bpy.context.scene.collection.children_recursive:
            C.ensure_collection(coll.name, parent)
    else:
        objs = [assets] if isinstance(assets, bpy.types.Object) else [o for o in assets if o is not None]
        if not objs:
            raise ValueError("scatter: assets is empty")
        coll = C.ensure_collection(f"{name}_Assets", parent)
        coll["blenduh_scatter_assets"] = True
        keep = set(objs)
        for o in list(coll.objects):
            if o not in keep and len(o.users_collection) > 1:
                coll.objects.unlink(o)
        for o in objs:
            if o.name not in coll.objects:
                coll.objects.link(o)
            # Hide the originals: drop links to visible collections, keep other scatter sources.
            for other in list(o.users_collection):
                if other != coll and not C.get_tag(other, "scatter_assets"):
                    other.objects.unlink(o)
    if not any(o.type in {"MESH", "CURVE", "CURVES", "POINTCLOUD", "VOLUME"} or o.instance_collection
               for o in coll.all_objects):
        raise ValueError(f"scatter: asset collection {coll.name!r} holds no geometry objects")
    lc = _find_layer_collection(bpy.context.view_layer.layer_collection, coll.name)
    if lc is not None:
        lc.exclude = True
    return coll


def _inp(node, name):
    """First AVAILABLE input called ``name`` (nodes keep per-data-type duplicates)."""
    for sock in node.inputs:
        if sock.name == name and not sock.is_unavailable:
            return sock
    return C.socket_by_id(node, name)


def _gn_socket(ng, name, stype, default=None, min_value=None, max_value=None):
    s = ng.interface.new_socket(name=name, in_out="INPUT", socket_type=stype)
    if default is not None and hasattr(s, "default_value"):
        s.default_value = default
    if min_value is not None and hasattr(s, "min_value"):
        s.min_value = min_value
    if max_value is not None and hasattr(s, "max_value"):
        s.max_value = max_value
    return s


def _scatter_tree(tree_name, n_avoid):
    C.remove_if_exists(tree_name, "NODE_GROUP")
    ng = bpy.data.node_groups.new(tree_name, "GeometryNodeTree")
    ng.is_modifier = True
    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    _gn_socket(ng, "Surface", "NodeSocketObject")
    _gn_socket(ng, "Instances", "NodeSocketCollection")
    avoid_names = ["Avoid"] + [f"Avoid {k + 1}" for k in range(1, n_avoid)]
    for nm in avoid_names[:max(n_avoid, 1)]:
        _gn_socket(ng, nm, "NodeSocketObject")
    _gn_socket(ng, "Distance Min", "NodeSocketFloat", 0.4, 0.0)
    _gn_socket(ng, "Density Max", "NodeSocketFloat", 2.0, 0.0)
    _gn_socket(ng, "Max Slope Deg", "NodeSocketFloat", 30.0, 0.0, 90.0)
    _gn_socket(ng, "Avoid Radius", "NodeSocketFloat", 1.5, 0.0)
    _gn_socket(ng, "Scale Min", "NodeSocketFloat", 0.75, 0.0)
    _gn_socket(ng, "Scale Max", "NodeSocketFloat", 1.3, 0.0)
    _gn_socket(ng, "Align To Normal", "NodeSocketFloat", 0.2, 0.0, 1.0)
    _gn_socket(ng, "Seed", "NodeSocketInt", 0)
    _gn_socket(ng, "Realize", "NodeSocketBool", False)
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    N = _Nodes(ng, x0=-1400.0)
    gi = N.new("NodeGroupInput")
    go = ng.nodes.new("NodeGroupOutput")
    go.location = (1400, 0)
    # Surface geometry in this object's space (RELATIVE honours both transforms).
    surf = N.new("GeometryNodeObjectInfo", transform_space="RELATIVE")
    N.link(gi.outputs["Surface"], surf.inputs["Object"])
    # Slope mask: Normal.z >= cos(max slope), evaluated on the surface faces.
    nrm = N.new("GeometryNodeInputNormal")
    sep = N.new("ShaderNodeSeparateXYZ")
    N.link(nrm.outputs["Normal"], sep.inputs["Vector"])
    cos_max = N.math("COSINE", N.math("RADIANS", gi.outputs["Max Slope Deg"]))
    slope_ok = N.new("FunctionNodeCompare", data_type="FLOAT", operation="GREATER_EQUAL")
    N.link(sep.outputs["Z"], _inp(slope_ok, "A"))
    N.link(cos_max, _inp(slope_ok, "B"))
    # Poisson disk distribution: guaranteed spacing >= Distance Min.
    dist = N.new("GeometryNodeDistributePointsOnFaces", distribute_method="POISSON")
    N.link(surf.outputs["Geometry"], dist.inputs["Mesh"])
    N.link(slope_ok.outputs["Result"], dist.inputs["Selection"])
    N.link(gi.outputs["Distance Min"], dist.inputs["Distance Min"])
    N.link(gi.outputs["Density Max"], dist.inputs["Density Max"])
    N.link(gi.outputs["Seed"], dist.inputs["Seed"])
    points = dist.outputs["Points"]
    # Proximity masks: delete points within Avoid Radius of any avoid object's surface.
    kill = None
    for nm in avoid_names[:n_avoid]:
        oi = N.new("GeometryNodeObjectInfo", transform_space="RELATIVE")
        N.link(gi.outputs[nm], oi.inputs["Object"])
        prox = N.new("GeometryNodeProximity", target_element="FACES")
        N.link(oi.outputs["Geometry"], C.socket_by_id(prox, "Target"))
        near = N.new("FunctionNodeCompare", data_type="FLOAT", operation="LESS_THAN")
        N.link(prox.outputs["Distance"], _inp(near, "A"))
        N.link(gi.outputs["Avoid Radius"], _inp(near, "B"))
        both = N.new("FunctionNodeBooleanMath", operation="AND")
        N.link(prox.outputs["Is Valid"], both.inputs[0])
        N.link(near.outputs["Result"], both.inputs[1])
        if kill is None:
            kill = both.outputs[0]
        else:
            orn = N.new("FunctionNodeBooleanMath", operation="OR")
            N.link(kill, orn.inputs[0])
            N.link(both.outputs[0], orn.inputs[1])
            kill = orn.outputs[0]
    if kill is not None:
        delete = N.new("GeometryNodeDeleteGeometry", domain="POINT", mode="ALL")
        N.link(points, delete.inputs["Geometry"])
        N.link(kill, delete.inputs["Selection"])
        points = delete.outputs["Geometry"]
    # Random yaw, partially aligned to the ground normal; random uniform scale.
    yaw = N.new("FunctionNodeRandomValue", data_type="FLOAT")
    _inp(yaw, "Max").default_value = _TAU
    N.link(N.math("ADD", gi.outputs["Seed"], 101.0), _inp(yaw, "Seed"))
    eul = N.new("ShaderNodeCombineXYZ")
    N.link(yaw.outputs["Value"], eul.inputs["Z"])
    align = N.new("FunctionNodeAlignRotationToVector", axis="Z")
    N.link(eul.outputs["Vector"], align.inputs["Rotation"])
    N.link(gi.outputs["Align To Normal"], align.inputs["Factor"])
    N.link(dist.outputs["Normal"], align.inputs["Vector"])
    scl = N.new("FunctionNodeRandomValue", data_type="FLOAT")
    N.link(gi.outputs["Scale Min"], _inp(scl, "Min"))
    N.link(gi.outputs["Scale Max"], _inp(scl, "Max"))
    N.link(N.math("ADD", gi.outputs["Seed"], 17.0), _inp(scl, "Seed"))
    pick = N.new("FunctionNodeRandomValue", data_type="INT")
    _inp(pick, "Min").default_value = 0
    _inp(pick, "Max").default_value = 9973
    N.link(N.math("ADD", gi.outputs["Seed"], 53.0), _inp(pick, "Seed"))
    cinfo = N.new("GeometryNodeCollectionInfo", transform_space="ORIGINAL")
    cinfo.inputs["Separate Children"].default_value = True
    cinfo.inputs["Reset Children"].default_value = True
    N.link(gi.outputs["Instances"], cinfo.inputs["Collection"])
    iop = N.new("GeometryNodeInstanceOnPoints")
    N.link(points, iop.inputs["Points"])
    N.link(cinfo.outputs["Instances"], iop.inputs["Instance"])
    iop.inputs["Pick Instance"].default_value = True
    N.link(pick.outputs["Value"], iop.inputs["Instance Index"])
    N.link(align.outputs["Rotation"], iop.inputs["Rotation"])
    N.link(scl.outputs["Value"], iop.inputs["Scale"])
    realize = N.new("GeometryNodeRealizeInstances")
    N.link(iop.outputs["Instances"], realize.inputs["Geometry"])
    sw = N.new("GeometryNodeSwitch", input_type="GEOMETRY")
    N.link(gi.outputs["Realize"], sw.inputs["Switch"])
    N.link(iop.outputs["Instances"], sw.inputs["False"])
    N.link(realize.outputs["Geometry"], sw.inputs["True"])
    N.link(sw.outputs["Output"], go.inputs["Geometry"])
    bad = [l for l in ng.links if not l.is_valid]
    if bad:  # pragma: no cover - guards node-graph drift
        raise RuntimeError(f"scatter: {len(bad)} invalid links in {tree_name}")
    return ng


def scatter(name: str, surface, assets, density: float = 2.0, min_distance: float = 0.4,
            max_slope_deg: float = 30.0, avoid=None, avoid_radius: float = 1.5,
            scale_range=(0.75, 1.3), align_to_normal: float = 0.2, seed: int = 42,
            realize: bool = False, collection: str = "SET"):
    """Scatter ``assets`` over ``surface`` with a Blender 5.x Geometry Nodes Poisson-disk setup.

    Creates object ``name`` (identity transform, empty host mesh) carrying a ``NODES`` modifier
    whose group ``<name>_ScatterGN`` reads ``surface`` via Object Info (RELATIVE), distributes
    POISSON points (``density`` = Density Max per m^2, spacing >= ``min_distance``) on faces whose
    ``Normal.z >= cos(max_slope_deg)``, deletes points within ``avoid_radius`` of each ``avoid``
    object's faces (Proximity, gated by Is Valid), then instances a random member of the asset
    collection with random yaw (partially aligned to the ground normal by ``align_to_normal``)
    and uniform scale in ``scale_range``. ``realize=True`` realizes the instances.
    ``assets``: object, list of objects, or a Collection; sources (origin at their base!) are
    moved into ``<name>_Assets`` which is excluded from the view layer, so only the instances
    render. Inputs are set with ``_compat.set_gn_input`` (``mod.properties.inputs``).
    """
    if surface is None or surface.type != "MESH":
        raise TypeError("scatter: surface must be a MESH object")
    smin, smax = float(scale_range[0]), float(scale_range[1])
    if not 0.0 < smin <= smax:
        raise ValueError(f"scatter: bad scale_range {scale_range!r}")
    avoid_objs = [] if avoid is None else ([avoid] if isinstance(avoid, bpy.types.Object) else list(avoid))
    C.remove_if_exists(name, "OBJECT")
    C.remove_if_exists(name, "MESH")
    coll = _asset_collection(name, assets, collection)
    ng = _scatter_tree(f"{name}_ScatterGN", len(avoid_objs))
    obj = _new_object(name, bpy.data.meshes.new(name), collection)
    mod = obj.modifiers.new("BlenduhScatter", "NODES")
    mod.node_group = ng
    C.set_gn_input(mod, "Surface", surface)
    C.set_gn_input(mod, "Instances", coll)
    for k, ob in enumerate(avoid_objs):
        C.set_gn_input(mod, "Avoid" if k == 0 else f"Avoid {k + 1}", ob)
    C.set_gn_input(mod, "Distance Min", float(min_distance))
    C.set_gn_input(mod, "Density Max", float(density))
    C.set_gn_input(mod, "Max Slope Deg", float(max_slope_deg))
    C.set_gn_input(mod, "Avoid Radius", float(avoid_radius))
    C.set_gn_input(mod, "Scale Min", smin)
    C.set_gn_input(mod, "Scale Max", smax)
    C.set_gn_input(mod, "Align To Normal", float(align_to_normal))
    C.set_gn_input(mod, "Seed", int(seed))
    C.set_gn_input(mod, "Realize", bool(realize))
    obj["blenduh_role"] = "backdrop"
    obj["blenduh_env"] = "scatter"
    obj["blenduh_scatter_assets"] = coll.name
    return obj


# ---------------------------------------------------------------------------
# 5. mist_volume (bounded; never a World volume)
# ---------------------------------------------------------------------------

def _box_mesh(name, sx, sy, sz):
    co = np.array([(x, y, z) for z in (0.0, sz) for y in (-sy / 2, sy / 2) for x in (-sx / 2, sx / 2)])
    # Outward-facing quads (vertex index = x + 2y + 4z).
    faces = np.array([(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)])
    buf = _MeshBuf()
    buf.add(co, faces, mat=0, smooth=False)
    return buf.to_mesh(name)


def mist_volume(name: str, size=(24.0, 24.0, 2.2), center=(0.0, 0.0, 0.0), density: float = 0.035,
                height_falloff: float = 1.2, noise_scale: float = 4.0, anisotropy: float = 0.72,
                color=(0.82, 0.88, 1.0), emission_strength: float = 0.0,
                emission_color=(1.0, 0.35, 0.08), exclude_box=None, collection: str = "SET",
                edge_softness: float = 0.45):
    """Bounded ground mist / smoke domain (bottom at ``center[2]``); NEVER a World volume.

    A closed box (``size`` metres, outward normals) with a volume-only material:
    Principled Volume density = ``density`` (per metre, at the base) x exp(-height /
    ``height_falloff``) x 3D noise wisps (``noise_scale`` = wisp size in metres) x a smooth 3D
    ellipsoidal edge mask x (1 - ``exclude_box`` mask). The edge mask uses the box's Generated
    coordinates ([0, 1]^3): a squared radial XY smoothstep from ``r_xy = 1`` (inscribed ellipse)
    in to ``1 - edge_softness`` (default 0.45, clamped to [0, 0.95]), a soft ceiling fade below
    the top and a thin floor fade (``0.1 * edge_softness`` of the height), so density reaches exactly 0 BEFORE any of the 6 walls and the domain
    never shows box edges, even backlit against black. ``exclude_box``
    ``((xmin, xmax), (ymin, ymax), (zmin, zmax))`` in WORLD coordinates is kept crystal clear
    (soft 0.25 m transition outside it) for building interiors. ``emission_strength > 0`` adds a
    heat-lit smoke glow in ``emission_color`` that is strongest at the base and fades faster
    than the density. Henyey-Greenstein ``anisotropy`` (0.6-0.85 for backlit mist). Tags
    ``obj["blenduh_volume"] = True`` (clay / hero-mask renders skip it), ``display_type='WIRE'``,
    ``hide_select``. Idempotent by name.
    """
    sx, sy, sz = (float(v) for v in size)
    if min(sx, sy, sz) <= 0.0:
        raise ValueError(f"mist_volume: size must be positive, got {size!r}")
    if height_falloff <= 0.0 or noise_scale <= 0.0:
        raise ValueError("mist_volume: height_falloff and noise_scale must be > 0")
    soft = float(np.clip(float(edge_softness), 0.0, 0.95))
    cx, cy, cz = (float(v) for v in center)
    C.remove_if_exists(name, "OBJECT")
    C.remove_if_exists(name, "MESH")
    C.remove_if_exists(f"{name}_Mat", "MATERIAL")
    me = _box_mesh(name, sx, sy, sz)
    mat = bpy.data.materials.new(f"{name}_Mat")
    tree = C.ensure_material_nodes(mat)
    tree.nodes.clear()
    out = tree.nodes.new("ShaderNodeOutputMaterial")
    out.location = (1600, 0)
    N = _Nodes(tree, x0=-1400.0)
    geo = N.new("ShaderNodeNewGeometry")  # world-space position
    wsep = N.new("ShaderNodeSeparateXYZ")
    N.link(geo.outputs["Position"], wsep.inputs["Vector"])
    tc = N.new("ShaderNodeTexCoord")
    gsep = N.new("ShaderNodeSeparateXYZ")  # Generated: box-local, normalised to [0, 1]^3
    N.link(tc.outputs["Generated"], gsep.inputs["Vector"])
    height = N.math("MAXIMUM", N.math("SUBTRACT", wsep.outputs["Z"], cz), 0.0)
    falloff = N.math("EXPONENT", N.math("DIVIDE", height, -float(height_falloff)))
    # Wispy 3D noise in world space (stays put if the box moves).
    nz = N.new("ShaderNodeTexNoise", noise_dimensions="3D")
    nz.inputs["Scale"].default_value = 1.0 / float(noise_scale)
    nz.inputs["Detail"].default_value = 4.0
    nz.inputs["Roughness"].default_value = 0.58
    nz.inputs["Distortion"].default_value = 0.35
    N.link(geo.outputs["Position"], nz.inputs["Vector"])
    wisps = N.map_range(nz.outputs["Fac"], 0.34, 0.68, 0.12, 1.7)
    # Smooth 3D ellipsoidal edge mask -> exactly 0 before any wall (no slab / box edges).
    dx = N.math("MULTIPLY", N.math("SUBTRACT", gsep.outputs["X"], 0.5), 2.0)
    dy = N.math("MULTIPLY", N.math("SUBTRACT", gsep.outputs["Y"], 0.5), 2.0)
    r_xy = N.math("SQRT", N.math("ADD", N.math("MULTIPLY", dx, dx), N.math("MULTIPLY", dy, dy)))
    eps = 1e-4
    radial = N.map_range(r_xy, 1.0 - max(soft, eps), 1.0, 1.0, 0.0)          # 1 inside -> 0 at r = 1
    radial = N.math("MULTIPLY", radial, radial)            # squared smoothstep: long, gentle tail
    ceiling = N.map_range(gsep.outputs["Z"], 0.94 - 0.55 * soft, 0.98, 1.0, 0.0)  # 0 above z = 0.98
    floor = N.map_range(gsep.outputs["Z"], 0.002, 0.002 + max(0.1 * soft, eps))   # thin floor fade
    edges = N.math("MULTIPLY", radial, N.math("MULTIPLY", ceiling, floor))
    shape = N.math("MULTIPLY", edges, wisps)
    if exclude_box is not None:
        (x0, x1), (y0, y1), (z0, z1) = ((float(a), float(b)) for a, b in exclude_box)
        if not (x0 < x1 and y0 < y1 and z0 < z1):
            raise ValueError(f"mist_volume: exclude_box must be ((xmin,xmax),(ymin,ymax),(zmin,zmax)), got {exclude_box!r}")
        margin = 0.25
        inside = None
        for comp, lo, hi in (("X", x0, x1), ("Y", y0, y1), ("Z", z0, z1)):
            p = wsep.outputs[comp]
            d = N.math("MINIMUM", N.math("SUBTRACT", p, lo), N.math("SUBTRACT", hi, p))
            m = N.map_range(d, -margin, 0.0)  # 1 inside the box, 0 beyond the margin outside
            inside = m if inside is None else N.math("MULTIPLY", inside, m)
        shape = N.math("MULTIPLY", shape, N.math("SUBTRACT", 1.0, inside))
    vol = N.new("ShaderNodeVolumePrincipled")
    vol.location = (1300, 0)
    N.link(N.math("MULTIPLY", N.math("MULTIPLY", shape, falloff), float(density)), vol.inputs["Density"])
    vol.inputs["Color"].default_value = C.parse_color(color)
    vol.inputs["Anisotropy"].default_value = float(anisotropy)
    if emission_strength > 0.0:
        heat = N.math("EXPONENT", N.math("DIVIDE", height, -0.45 * float(height_falloff)))
        N.link(N.math("MULTIPLY", N.math("MULTIPLY", shape, heat), float(emission_strength)),
               vol.inputs["Emission Strength"])
        vol.inputs["Emission Color"].default_value = C.parse_color(emission_color)
    else:
        vol.inputs["Emission Strength"].default_value = 0.0
    tree.links.new(vol.outputs["Volume"], out.inputs["Volume"])
    me.materials.append(mat)
    obj = _new_object(name, me, collection)
    obj.location = (cx, cy, cz)
    obj["blenduh_volume"] = True
    obj["blenduh_role"] = "volume"
    obj["blenduh_env"] = "mist_volume"
    obj["blenduh_edge_softness"] = soft
    obj.display_type = "WIRE"
    obj.hide_select = True
    return obj
