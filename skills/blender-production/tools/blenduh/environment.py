"""blenduh.environment — organic environment & atmosphere for Blender 5.x (verified on 5.3.1).

Set dressing that keeps architectural / product shots from sitting on a stark flat horizon:

* ``pine_tree``      one organic, asymmetric evergreen: curved tapered bark trunk with root
                     flare, irregular drooping whorled branches from ~25 % height to a leaning
                     leader, ragged multi-scale needle tufts (displaced bough blobs + crossed
                     needle-sprig fringe) so the silhouette shows real boughs and sky gaps.
                     Two materials: rough dark bark + deep matte needles. Origin at z = 0.
* ``tree_line``      a staggered, multi-depth arc of varied pines behind a set.
* ``terrain_patch``  rolling ground that is exactly flat (z = 0) inside ``flat_radius``.
* ``scatter``        Geometry Nodes Poisson-disk scatter (slope + proximity masks, random yaw /
                     scale, optional realize) with the source assets hidden in an excluded
                     helper collection.
* ``mist_volume``    a BOUNDED mist / smoke domain (never a World volume): exponential height
                     falloff, 3D noise wisps, soft box edges, optional clear ``exclude_box`` and a
                     heat-lit emission mode. Tagged ``obj["blenduh_volume"] = True``.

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


def _ico_template(level: int):
    """Unit icosphere (verts, tri faces) subdivided ``level`` times; cached."""
    cache = _ico_template.__dict__.setdefault("cache", {})
    if level in cache:
        return cache[level]
    t = (1.0 + math.sqrt(5.0)) / 2.0
    verts = [(-1, t, 0), (1, t, 0), (-1, -t, 0), (1, -t, 0), (0, -1, t), (0, 1, t), (0, -1, -t),
             (0, 1, -t), (t, 0, -1), (t, 0, 1), (-t, 0, -1), (-t, 0, 1)]
    verts = [np.array(v, dtype=np.float64) / np.linalg.norm(v) for v in verts]
    faces = [(0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11), (1, 5, 9), (5, 11, 4),
             (11, 10, 2), (10, 7, 6), (7, 1, 8), (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8),
             (3, 8, 9), (4, 9, 5), (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1)]
    for _ in range(int(level)):
        mid = {}

        def midpoint(a, b):
            key = (min(a, b), max(a, b))
            if key not in mid:
                m = verts[a] + verts[b]
                verts.append(m / np.linalg.norm(m))
                mid[key] = len(verts) - 1
            return mid[key]

        nf = []
        for a, b, c in faces:
            ab, bc, ca = midpoint(a, b), midpoint(b, c), midpoint(c, a)
            nf += [(a, ab, ca), (b, bc, ab), (c, ca, bc), (ab, bc, ca)]
        faces = nf
    out = (np.array(verts), np.array(faces, dtype=np.int64))
    cache[level] = out
    return out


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
    "low": dict(trunk_sides=7, trunk_rings=12, branch_sides=4, branch_segs=4, whorl_spacing=0.58,
                per_whorl=(4, 5), interwhorl=0, tuft_spacing=0.42, ico=1, sprigs=5),
    "medium": dict(trunk_sides=10, trunk_rings=22, branch_sides=5, branch_segs=6, whorl_spacing=0.44,
                   per_whorl=(4, 6), interwhorl=1, tuft_spacing=0.30, ico=1, sprigs=11),
    "high": dict(trunk_sides=14, trunk_rings=34, branch_sides=6, branch_segs=8, whorl_spacing=0.34,
                 per_whorl=(5, 7), interwhorl=2, tuft_spacing=0.22, ico=2, sprigs=16),
}

_BARK, _NEEDLE = 0, 1


class _Spine:
    """Seeded curved trunk axis: lean that grows with height + a gentle S-wobble."""

    def __init__(self, height, rng):
        self.h = float(height)
        a = rng.uniform(0.0, _TAU)
        self.lean_dir = np.array([math.cos(a), math.sin(a), 0.0])
        self.perp = np.array([-math.sin(a), math.cos(a), 0.0])
        self.lean = self.h * rng.uniform(0.018, 0.045)
        self.wob = self.h * rng.uniform(0.008, 0.016)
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
    rings = np.empty((n, sides, 3))
    for i in range(n):
        if horizontal_rings:
            u, v = np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])
        else:
            t = tang[i]
            ref = np.array([0.0, 0.0, 1.0]) if abs(t[2]) < 0.95 else np.array([1.0, 0.0, 0.0])
            u = np.cross(t, ref)
            u /= np.linalg.norm(u)
            v = np.cross(t, u)
        rings[i] = path[i] + radii[i] * (cs[:, None] * u + sn[:, None] * v)
    if noise is not None and bark_amp > 0.0:
        flat = rings.reshape(-1, 3)
        stretched = flat * np.array([1.0, 1.0, 0.18])
        d = noise(stretched, freq=2.2, octaves=3)
        center = np.repeat(path, sides, axis=0)
        flat[:] = center + (flat - center) * (1.0 + bark_amp * d)[:, None]
    co = rings.reshape(-1, 3)
    faces = _grid_faces(n, sides, cyclic=True)
    extra_co, extra_faces = [], []
    base_idx = n * sides
    if cap_tip:
        tip = path[-1] + tang[-1] * radii[-1] * 2.5
        extra_co.append(tip)
        last = (n - 1) * sides
        extra_faces += [(last + j, last + (j + 1) % sides, base_idx) for j in range(sides)]
        base_idx += 1
    if cap_base:
        extra_faces.append(tuple(reversed(range(sides))))
    if extra_co:
        co = np.vstack([co, np.array(extra_co)])
    off = buf.add(co, faces, mat=mat, smooth=True)
    if extra_faces:
        buf.loops.append(np.fromiter((i + off for f in extra_faces for i in f), dtype=np.int64))
        buf.sizes.append(np.fromiter((len(f) for f in extra_faces), dtype=np.int64))
        buf.mat.append(np.full(len(extra_faces), mat, dtype=np.int64))
        buf.smooth.append(np.ones(len(extra_faces), dtype=bool))
    return co


def _tuft(buf, center, axis, radii, rng, noise, ico_level, sprigs, droop=0.35, up_bias=0.0):
    """One ragged needle tuft: displaced flattened bough blob + crossed needle-sprig fringe.

    ``axis`` is the (unit) bough direction; ``radii`` = (along, across, vertical).
    """
    tv, tf = _ico_template(ico_level)
    ax = np.asarray(axis, dtype=np.float64)
    ax = ax / (np.linalg.norm(ax) + 1e-12)
    side = np.cross(np.array([0.0, 0.0, 1.0]), ax)
    if np.linalg.norm(side) < 1e-6:
        side = np.array([1.0, 0.0, 0.0])
    side /= np.linalg.norm(side)
    up = np.cross(ax, side)
    basis = np.stack([ax, side, up])  # rows
    local = tv * np.asarray(radii, dtype=np.float64)
    local[:, 2] = np.where(local[:, 2] < 0.0, local[:, 2] * 1.35, local[:, 2])  # hanging underside
    world = center + local @ basis
    # Multi-scale raggedness: big lobes + fine clumps, applied radially from the centre.
    d = 1.0 + 0.30 * noise(world, freq=1.6, octaves=2) + 0.16 * noise(world + 31.7, freq=5.5, octaves=2)
    world = center + (world - center) * np.clip(d, 0.45, 1.7)[:, None]
    buf.add(world, tf, mat=_NEEDLE, smooth=True)

    if sprigs <= 0:
        return
    # Fringe of crossed needle sprigs from random lower / side surface points -> ragged edge.
    cand = np.flatnonzero(tv[:, 2] < 0.55)
    pick = rng.choice(cand, size=min(int(sprigs), len(cand)), replace=False)
    roots = center + (world[pick] - center) * 0.82
    outward = world[pick] - center
    outward /= np.linalg.norm(outward, axis=1, keepdims=True) + 1e-12
    dirs = outward + np.array([0.0, 0.0, -droop + up_bias]) + rng.normal(0.0, 0.3, size=(len(pick), 3))
    dirs /= np.linalg.norm(dirs, axis=1, keepdims=True) + 1e-12
    r_mean = float(np.mean(radii[:2]))
    length = r_mean * rng.uniform(0.45, 1.0, size=len(pick))
    width = r_mean * rng.uniform(0.12, 0.2, size=len(pick))
    s1 = np.cross(dirs, np.array([0.0, 0.0, 1.0]))
    bad = np.linalg.norm(s1, axis=1) < 1e-6
    s1[bad] = np.array([1.0, 0.0, 0.0])
    s1 /= np.linalg.norm(s1, axis=1, keepdims=True)
    s2 = np.cross(dirs, s1)
    tips = roots + dirs * length[:, None]
    hw = (width * 0.5)[:, None]
    co = np.stack([roots - s1 * hw, roots + s1 * hw, tips,
                   roots - s2 * hw, roots + s2 * hw, tips + dirs * 1e-3], axis=1).reshape(-1, 3)
    k = np.arange(len(pick))[:, None] * 6
    faces = np.concatenate([k + np.array([0, 1, 2]), k + np.array([3, 4, 5])], axis=0)
    buf.add(co, faces, mat=_NEEDLE, smooth=False)


def _build_pine(height, crown_radius, seed, detail):
    P = PINE_DETAIL_LEVELS[detail]
    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    noise = _Noise(int(seed) * 7 + 3)
    h = float(height)
    s = (h / 7.0) ** 0.6  # size factor for tufts / spacing
    cr = float(crown_radius)
    spine = _Spine(h, rng)
    buf = _MeshBuf()

    # --- trunk: horizontal rings (base ring exactly at z = 0), root flare, bark furrows
    r0 = h * 0.021
    t_tr = np.linspace(0.0, 1.0, P["trunk_rings"]) ** 1.15
    flare = 1.0 + 0.55 * np.exp(-t_tr * h / 0.35)

    def trunk_r(t):
        return r0 * np.maximum(1.0 - 0.93 * np.asarray(t), 0.04) ** 1.1

    radii = trunk_r(t_tr) * flare
    path = spine(t_tr)
    _tube(buf, path, radii, P["trunk_sides"], _BARK, rng=rng, noise=noise, bark_amp=0.07,
          cap_tip=True, cap_base=True, horizontal_rings=True)

    # --- branches: irregular whorls from ~25 % height to the leader
    base_t = float(np.clip(0.25 + rng.uniform(-0.03, 0.04), 0.12, 0.5))
    top_t = 0.94
    spacing = P["whorl_spacing"] * s / h
    n_whorls = max(4, int((top_t - base_t) / spacing))
    whorl_t = np.linspace(base_t, top_t, n_whorls) + rng.uniform(-0.25, 0.25, n_whorls) * spacing
    asym_dir = rng.uniform(0.0, _TAU)
    asym_amt = rng.uniform(0.08, 0.22)
    tuft_base = 0.30 * s
    branches = []  # (t, azimuth, length_scale)
    for w, tw in enumerate(whorl_t):
        nb = int(rng.integers(P["per_whorl"][0], P["per_whorl"][1] + 1))
        a0 = w * _GOLDEN_ANGLE * 1.7 + rng.uniform(0.0, _TAU)
        for b in range(nb):
            a = a0 + b * _TAU / nb + rng.uniform(-0.38, 0.38)
            branches.append((tw + rng.uniform(-0.012, 0.012), a, 1.0))
        for _ in range(P["interwhorl"]):  # small filler branches between whorls
            branches.append((tw + spacing * rng.uniform(0.3, 0.7), rng.uniform(0.0, _TAU), 0.55))

    for tb, a, lscale in branches:
        if tb >= 0.985:
            continue
        u = (tb - base_t) / (1.0 - base_t)
        profile = (1.0 - u) ** 0.92 * (0.80 + 0.20 * _smoothstep(0.0, 0.15, u))
        L = cr * profile * lscale * rng.uniform(0.78, 1.15) * (1.0 + asym_amt * math.cos(a - asym_dir))
        if rng.random() < 0.09:
            L *= rng.uniform(0.35, 0.55)  # broken / shaded-out branch -> sky gap
        L = max(L, 0.18 * s)
        elev = math.radians(-6.0 + 34.0 * u + rng.uniform(-7.0, 7.0))
        sag = (0.24 - 0.12 * u) * rng.uniform(0.75, 1.25)
        curl = rng.uniform(-0.3, 0.3)
        nseg = P["branch_segs"]
        sj = np.linspace(0.0, 1.0, nseg + 1)
        az = a + curl * sj
        hor = sj * L * math.cos(elev)
        z = L * (math.sin(elev) * sj - sag * sj ** 2 + 0.07 * sj ** 3)
        origin = spine(tb)[0]
        tr = float(trunk_r(tb))
        pts = np.column_stack([np.cos(az) * (hor + tr * 0.5), np.sin(az) * (hor + tr * 0.5), z]) + origin
        rb0 = min(tr * 0.55, 0.055 * s) + 0.006
        rb = rb0 * (1.0 - 0.82 * sj)
        _tube(buf, pts, rb, P["branch_sides"], _BARK, rng=rng)

        # tufts along the bough (bigger near the trunk / lower crown, smaller at tips & top)
        n_t = max(1, int(round(L * 0.85 / (P["tuft_spacing"] * s))))
        st = np.clip(np.linspace(0.25, 1.0, n_t) + rng.uniform(-0.05, 0.05, n_t), 0.15, 1.04)
        for sv in st:
            idx = min(int(sv * nseg), nseg - 1)
            f = sv * nseg - idx
            p = pts[idx] * (1 - f) + pts[min(idx + 1, nseg)] * f
            tang = pts[min(idx + 1, nseg)] - pts[idx]
            tang[2] *= 0.6
            side = np.array([-math.sin(az[idx]), math.cos(az[idx]), 0.0])
            r = tuft_base * (1.0 - 0.38 * sv) * (1.0 - 0.35 * u) * rng.uniform(0.72, 1.25)
            c = p + side * r * rng.uniform(-0.4, 0.4) + np.array([0.0, 0.0, -0.18 * r])
            _tuft(buf, c, tang, (r * 1.3, r * 1.05, r * 0.46), rng, noise, P["ico"], P["sprigs"])

    # --- leader: tufts hugging the top of the stem + an upward spire
    top = spine(1.0)[0]
    for k, tt in enumerate(np.linspace(top_t - 0.035, 0.985, 3)):
        p = spine(tt)[0]
        r = tuft_base * (0.55 - 0.12 * k) * rng.uniform(0.85, 1.1)
        _tuft(buf, p, (math.cos(asym_dir), math.sin(asym_dir), 0.0), (r, r, r * 0.8), rng, noise,
              P["ico"], max(P["sprigs"] // 2, 3), droop=0.1, up_bias=0.3)
    r = tuft_base * 0.32
    _tuft(buf, top - np.array([0.0, 0.0, r * 0.8]), (0.0, 0.0, 1.0), (r * 2.4, r, r), rng, noise,
          P["ico"], max(P["sprigs"] // 3, 2), droop=-0.6, up_bias=0.6)

    co = buf.vertices
    co[:, 2] = np.maximum(co[:, 2], 0.0)  # nothing ever below the root plane
    buf.co = [co]
    return buf, {"spine_top": top, "base_t": base_t, "whorls": int(n_whorls),
                 "branches": len(branches)}


def pine_tree(name: str, height: float = 7.0, crown_radius: float | None = None, seed: int = 42,
              detail: str = "medium", collection: str = "SET"):
    """Build one organic, asymmetric evergreen pine; returns the mesh object (origin at z = 0).

    Curved, tapered rough bark trunk with root flare (seeded lean / S-bend, base ring exactly at
    z = 0), irregular whorled branches from ~25 % height that droop with gravity (upper ones lift),
    an asymmetric crown (one side fuller, occasional broken branches leave sky gaps) and ragged
    multi-scale needle tufts: displaced flattened bough blobs plus crossed needle-sprig fringes.
    Material slot 0 = ``BlenduhPineBark`` (rough dark bark), slot 1 = ``BlenduhPineNeedles``
    (deep matte conifer, per-tree tint via Object Info Random). ``crown_radius`` defaults to
    ``0.28 * height``. ``detail`` in ``low`` / ``medium`` / ``high``. Idempotent by ``name``.
    """
    key = str(detail).lower()
    if key not in PINE_DETAIL_LEVELS:
        raise ValueError(f"pine_tree: detail must be one of {list(PINE_DETAIL_LEVELS)}, got {detail!r}")
    if height <= 0.5:
        raise ValueError(f"pine_tree: height must be > 0.5 m, got {height}")
    cr = float(crown_radius) if crown_radius is not None else 0.28 * float(height)
    if cr <= 0.0:
        raise ValueError(f"pine_tree: crown_radius must be > 0, got {crown_radius}")
    C.remove_if_exists(name, "OBJECT")
    C.remove_if_exists(name, "MESH")
    buf, info = _build_pine(float(height), cr, int(seed), key)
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
              detail: str = "medium", ground=None) -> list:
    """Place a staggered, multi-depth arc of varied ``pine_tree``s behind a set.

    Azimuth 0 = +Y (behind the subject for the default -Y camera), +90 = +X. Trees alternate
    between a near and a far row (``depth_jitter`` metres apart, plus jitter), with varied
    heights in ``height_range``, crown radii, Z rotations and seeds, so the camera sees layered
    forest rather than a flat horizon. Objects are named ``<name>_00`` ...; a rerun removes every
    previous ``<name>_NN`` (also when ``count`` shrinks). ``ground`` (optional mesh, e.g. a
    ``terrain_patch``) drops each trunk onto its surface (sunk 5 cm).
    """
    count = int(count)
    if count < 1:
        raise ValueError(f"tree_line: count must be >= 1, got {count}")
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
        tree = pine_tree(f"{name}_{i:02d}", height=h, crown_radius=cr,
                         seed=int(seed) * 1009 + i * 7919 + 17, detail=detail, collection=collection)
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
                emission_color=(1.0, 0.35, 0.08), exclude_box=None, collection: str = "SET"):
    """Bounded ground mist / smoke domain (bottom at ``center[2]``); NEVER a World volume.

    A closed box (``size`` metres, outward normals) with a volume-only material:
    Principled Volume density = ``density`` (per metre, at the base) x exp(-height /
    ``height_falloff``) x 3D noise wisps (``noise_scale`` = wisp size in metres) x soft fades at
    the box sides and top (no visible slab edges) x (1 - ``exclude_box`` mask). ``exclude_box``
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
    lsep = N.new("ShaderNodeSeparateXYZ")  # object-space (box-local) position
    N.link(tc.outputs["Object"], lsep.inputs["Vector"])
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
    # Soft fades at the box sides / top so the domain never reads as a slab.
    fx = N.map_range(N.math("SUBTRACT", sx / 2, N.math("ABSOLUTE", lsep.outputs["X"])), 0.0, 0.15 * sx)
    fy = N.map_range(N.math("SUBTRACT", sy / 2, N.math("ABSOLUTE", lsep.outputs["Y"])), 0.0, 0.15 * sy)
    ft = N.map_range(N.math("SUBTRACT", sz, lsep.outputs["Z"]), 0.0, 0.3 * sz)
    shape = N.math("MULTIPLY", N.math("MULTIPLY", fx, fy), N.math("MULTIPLY", ft, wisps))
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
    obj.display_type = "WIRE"
    obj.hide_select = True
    return obj
