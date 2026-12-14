"""Live Blender 5.3.1 verification for blenduh.environment.

Run:
  /Applications/Blender.app/Contents/MacOS/blender --background --factory-startup \
      --python-exit-code 3 --python tests/test_environment.py -- [out_dir]

Covers pine_tree, tree_line, terrain_patch, scatter (Geometry Nodes) and mist_volume with
every DeprecationWarning turned into an error and a final zero-warnings check:

* pine_tree: grounded at z = 0, valid clean mesh in a 1.5-4.5 k tri budget (3-11.5 m), two
  materials, bare lower 18-25 % trunk, 8-14 separated whorls with vertical gaps, a slender
  leader, asymmetric crown, ``openness``, determinism and idempotent reruns. Its rendered
  silhouette is compared with a stacked-cones reference: much lower solidity (sky gaps) and a
  far more ragged outline.
* tree_line: count, arc placement, varied heights / rotations, reruns (shrinking too) leave no
  ``.001`` copies, trunks dropped onto a terrain.
* terrain_patch: exactly z = 0 inside flat_radius, real relief outside, +Z normals, UVs.
* scatter: Poisson spacing >= min_distance, no instances on a 45 deg ramp, none near the avoid
  cube, both assets used, scale range, sources excluded, realize mode, inputs via
  mod.properties.inputs.
* mist_volume: tag, wire display, bounded volume-only material (no World volume), base at
  center z, exclude_box cleared (emission probe render), height falloff, and a Cycles Metal
  sky render showing the mist does not kill sun / sky light.
* Lacy tree_line backlit against a twilight gradient (Cycles): 25-65 % open sky inside each
  crown envelope and separated tiers beside every trunk.
* mist_volume ellipsoidal edges: a mist cube with an orange point light inside, backlit on a
  black backdrop (Cycles): zero density at the projected walls and ceiling, no sharp column
  step, and measurably softer than a crisp ``edge_softness=0.03`` reference.
* A final Cycles Metal dusk verification render of tree_line + terrain + scatter rocks + mist.
Exits non-zero (3) on the first failed check.
"""

import math
import os
import re
import sys
import tempfile
import time
import warnings

warnings.simplefilter("error", DeprecationWarning)

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(os.path.dirname(HERE), "skills", "blender-production", "tools")
sys.path.insert(0, TOOLS)

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = os.path.abspath(argv[0]) if argv else tempfile.mkdtemp(prefix="blenduh_environment_")
os.makedirs(OUT, exist_ok=True)

import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Matrix, Vector, kdtree  # noqa: E402

RESULTS = []
T0 = time.time()

with warnings.catch_warnings():
    warnings.filterwarnings("ignore", message="The value of the smallest subnormal", category=UserWarning)
    for _dt in (np.float16, np.float32, np.float64):
        np.finfo(_dt)


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
    if not cond:
        raise AssertionError(f"{name} {detail}")


def raises(exc, fn, *a, **k):
    try:
        fn(*a, **k)
    except exc as e:
        return str(e) or exc.__name__
    return None


def verts(obj):
    me = obj.data
    co = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", co)
    return co.reshape(-1, 3)


def dupes():
    """Datablock names ending in .001-style suffixes (idempotency leaks)."""
    pat = re.compile(r"\.\d{3}$")
    out = []
    for attr in ("objects", "meshes", "materials", "node_groups", "collections"):
        out += [f"{attr}:{d.name}" for d in getattr(bpy.data, attr) if pat.search(d.name)]
    return out


def twilight_world(scene):
    """Backlit twilight: World colour = vertical gradient (deep blue zenith -> warm horizon)."""
    nt = scene.world.node_tree
    bg = next(n for n in nt.nodes if n.bl_idname == "ShaderNodeBackground")
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color = (0.85, 0.52, 0.34, 1.0)
    ramp.color_ramp.elements[1].color = (0.07, 0.15, 0.42, 1.0)
    nt.links.new(tc.outputs["Window"], sep.inputs["Vector"])
    nt.links.new(sep.outputs["Y"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bg.inputs["Color"])
    bg.inputs["Strength"].default_value = 1.0


def look_at(obj, target):
    d = Vector(target) - obj.location
    obj.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()


def needle_verts(obj):
    """Vertices used by needle-material (slot 1) polygons, in local space."""
    me = obj.data
    mi = np.empty(len(me.polygons), dtype=np.int32)
    me.polygons.foreach_get("material_index", mi)
    ls = np.empty(len(me.polygons), dtype=np.int32)
    me.polygons.foreach_get("loop_start", ls)
    lt = np.empty(len(me.polygons), dtype=np.int32)
    me.polygons.foreach_get("loop_total", lt)
    lv = np.empty(len(me.loops), dtype=np.int32)
    me.loops.foreach_get("vertex_index", lv)
    sel = np.zeros(len(me.loops), dtype=bool)
    for s, t in zip(ls[mi == 1], lt[mi == 1]):
        sel[s:s + t] = True
    return verts(obj)[np.unique(lv[sel])], mi


def tri_count(obj):
    lt = np.empty(len(obj.data.polygons), dtype=np.int32)
    obj.data.polygons.foreach_get("loop_total", lt)
    return int((lt - 2).sum())


def mesh_topology(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    out = {"min_area": min(f.calc_area() for f in bm.faces),
           "max_edge_faces": max(len(e.link_faces) for e in bm.edges),
           "loose_verts": sum(1 for v in bm.verts if not v.link_edges),
           "wire_edges": sum(1 for e in bm.edges if not e.link_faces)}
    bm.free()
    return out


def hull_area_perimeter(pts):
    """2D convex hull (monotone chain) area & perimeter."""
    pts = sorted(set(map(tuple, pts)))
    if len(pts) < 3:
        return 0.0, 0.0

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    hull = np.array(lower[:-1] + upper[:-1], dtype=np.float64)
    x, y = hull[:, 0], hull[:, 1]
    area = 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))
    per = float(np.sum(np.hypot(np.roll(x, -1) - x, np.roll(y, -1) - y)))
    return area, per


def silhouette_metrics(mask):
    """solidity = area / hull area; raggedness = outline length / hull perimeter."""
    ys, xs = np.nonzero(mask)
    area = float(mask.sum())
    edge_pts = []
    for y in np.unique(ys):
        row = xs[ys == y]
        edge_pts += [(row.min(), y), (row.max() + 1, y), (row.min(), y + 1), (row.max() + 1, y + 1)]
    harea, hper = hull_area_perimeter(edge_pts)
    m = np.pad(mask, 1)
    boundary = (m[1:-1, 1:-1] & ~(m[:-2, 1:-1] & m[2:, 1:-1] & m[1:-1, :-2] & m[1:-1, 2:])).sum()
    return {"solidity": area / max(harea, 1.0), "ragged": float(boundary) / max(hper, 1.0),
            "area": area}


with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    warnings.simplefilter("error", DeprecationWarning)

    import blenduh as B
    from blenduh import _compat as C
    from blenduh import environment as E
    from blenduh.camera import _is_volume_only

    # ------------------------------------------------------------------ 1
    print("== 1. API surface & source hygiene")
    for verb in ("pine_tree", "tree_line", "terrain_patch", "scatter", "mist_volume"):
        check(f"environment exports {verb}", verb in E.__all__ and callable(getattr(E, verb)))
    with open(E.__file__, encoding="utf-8") as fh:
        src = fh.read()
    check("source: never touches the deprecated node flag", ("use" + "_nodes") not in src)
    check("source: no IDProperty GN access mod['Socket_N']", re.search(r"mod\[\s*['\"]Socket", src) is None)
    check("source: no World volume", re.search(r"world.*inputs\[\s*['\"]Volume", src, re.I) is None)
    check("source: no legacy MixRGB / Musgrave", ("ShaderNode" + "MixRGB") not in src
          and ("TexMus" + "grave") not in src)

    info = B.new_scene(engine="CYCLES", seed=7)
    sc = bpy.context.scene
    rnd = B.configure_render_engine(sc, engine="CYCLES", resolution=(320, 180), samples=16)
    check("Cycles on Metal GPU", rnd["device"] == "GPU" and rnd["backend"] == "METAL",
          f"{rnd['device']} {rnd['backend']}")

    # ------------------------------------------------------------------ 2
    print("== 2. pine_tree")
    H = 7.0
    t = time.time()
    pine = E.pine_tree("Pine", height=H, seed=42)
    build_s = time.time() - t
    me = pine.data
    co = verts(pine)
    check("pine built fast", build_s < 1.0, f"{build_s:.3f}s")
    check("pine: lean polycount (1.5-4.5 k tris at medium)", 1500 <= tri_count(pine) <= 4500,
          f"{len(me.vertices)} verts {tri_count(pine)} tris")
    check("pine: mesh validates clean", me.validate(verbose=False) is False)
    topo = mesh_topology(pine)
    check("pine: no degenerate faces, no >2-face edges, no loose verts / wire edges",
          topo["min_area"] > 1e-9 and topo["max_edge_faces"] <= 2 and topo["loose_verts"] == 0
          and topo["wire_edges"] == 0, str(topo))
    check("pine: grounded at z = 0 (origin at base)", abs(co[:, 2].min()) < 1e-6
          and tuple(pine.location) == (0.0, 0.0, 0.0), f"min z {co[:, 2].min():.6f}")
    base = co[co[:, 2] < 1e-4]
    check("pine: trunk base ring sits on z = 0 around the origin",
          len(base) >= 7 and np.hypot(base[:, 0], base[:, 1]).max() < 0.5, f"{len(base)} base verts")
    check("pine: height ~ requested", 0.97 * H < co[:, 2].max() < 1.08 * H, f"top {co[:, 2].max():.3f}")
    slots = [s.material.name if s.material else None for s in pine.material_slots]
    check("pine: bark + needle material slots", slots == ["BlenduhPineBark", "BlenduhPineNeedles"], str(slots))
    nv, mi = needle_verts(pine)
    check("pine: both materials carry faces", (mi == 0).sum() > 150 and (mi == 1).sum() > 1000,
          f"bark {(mi == 0).sum()} needles {(mi == 1).sum()}")
    bark_bsdf = C.get_bsdf(bpy.data.materials["BlenduhPineBark"])
    ndl_bsdf = C.get_bsdf(bpy.data.materials["BlenduhPineNeedles"])
    check("bark: rough, textured (roughness + bump driven)", bark_bsdf.inputs["Roughness"].is_linked
          and bark_bsdf.inputs["Normal"].is_linked)
    check("needles: matte, no plastic shine", ndl_bsdf.inputs["Specular IOR Level"].default_value <= 0.35
          and ndl_bsdf.inputs["Roughness"].is_linked and ndl_bsdf.inputs["Base Color"].is_linked)
    check("needles: deep conifer green", all(
        n.bl_idname != "ShaderNodeMix" or C.mix_socket(n, "A").default_value[1] > C.mix_socket(n, "A").default_value[0]
        for n in bpy.data.materials["BlenduhPineNeedles"].node_tree.nodes))
    crown_r = pine["blenduh_crown_radius"]
    rr = np.hypot(nv[:, 0], nv[:, 1])
    check("pine: crown width ~ crown_radius", 0.7 * crown_r < rr.max() < 1.7 * crown_r,
          f"max r {rr.max():.2f} vs crown {crown_r:.2f}")
    bare = pine["blenduh_bare_trunk"]
    check("pine: bare lower trunk 18-25 % of the height", 0.18 <= bare <= 0.25, f"{bare:.3f}")
    check("pine: crown starts at the bare-trunk height (boughs may droop a little below)",
          (bare - 0.07) * H < nv[:, 2].min() < (bare + 0.05) * H, f"lowest needle z {nv[:, 2].min():.2f}")
    check("pine: 8-14 separate whorl tiers", 8 <= pine["blenduh_whorls"] <= 14, str(pine["blenduh_whorls"]))
    top_xy = co[co[:, 2] > 0.97 * co[:, 2].max()][:, :2]
    spire = float(np.hypot(*(top_xy - top_xy.mean(axis=0)).T).max())
    check("pine: slender pointed leader (thin spire at the top)", spire < 0.06 * H,
          f"top 3 % spread {spire:.2f} m")
    # Asymmetry: per-azimuth-sector crown reach varies; needle centroid off the axis.
    ang = np.arctan2(nv[:, 1], nv[:, 0])
    sectors = np.array([rr[(ang >= a) & (ang < a + math.pi / 6)].max()
                        for a in np.linspace(-math.pi, math.pi, 12, endpoint=False)])
    cv = sectors.std() / sectors.mean()
    off = np.hypot(*nv[:, :2].mean(axis=0))
    check("pine: asymmetric crown (sector reach varies, centroid off-axis)", cv > 0.04 and off > 0.03,
          f"sector cv {cv:.3f} centroid offset {off:.3f} m")
    # Layered whorls: needle-height histogram has clear dips (gaps between boughs).
    hist, _ = np.histogram(nv[:, 2], bins=60, range=(nv[:, 2].min(), nv[:, 2].max()))
    sm = np.convolve(hist, np.ones(2) / 2, mode="same")
    dips = int(np.sum((sm[1:-1] < sm[:-2]) & (sm[1:-1] < sm[2:]) & (sm[1:-1] < 0.6 * np.maximum(sm[:-2], sm[2:]))))
    check("pine: layered boughs (needle density dips between whorls)", dips >= 4, f"{dips} dips")
    # Vertical sky gaps between tiers: the area-weighted needle-height histogram has many
    # near-empty bins (v2.0's stacked bough blobs measured 10-15 %; separated whorls > 16 %).
    pc_ = np.empty(len(me.polygons) * 3)
    me.polygons.foreach_get("center", pc_)
    pa_ = np.empty(len(me.polygons))
    me.polygons.foreach_get("area", pa_)
    nz_ = pc_.reshape(-1, 3)[mi == 1, 2]
    hist2, _ = np.histogram(nz_, bins=60, range=(nz_.min(), 0.93 * H), weights=pa_[mi == 1])
    sparse = float(np.mean(hist2 < 0.25 * np.median(hist2)))
    check("pine: distinct vertical gaps between whorls", sparse > 0.16, f"{sparse:.1%} near-empty height bins")
    nrm = np.empty(len(me.polygons) * 3)
    me.polygons.foreach_get("normal", nrm)
    nz = nrm.reshape(-1, 3)[mi == 1, 2]
    check("pine: consistent needle-spray normals (face up / outward)", nz.mean() > 0.3, f"mean nz {nz.mean():.2f}")

    # Idempotency & determinism
    sig = (len(me.vertices), float(co.sum()))
    pine = E.pine_tree("Pine", height=H, seed=42)
    co2 = verts(pine)
    check("pine: rerun is deterministic", (len(co2), float(co2.sum())) == sig)
    check("pine: rerun leaves no .001 datablocks", not dupes(), str(dupes()[:4]))
    check("pine: materials shared, not duplicated",
          sum(m.name.startswith("BlenduhPine") for m in bpy.data.materials) == 2)
    other = E.pine_tree("PineB", height=H, seed=43)
    check("pine: a different seed gives a different tree", len(other.data.vertices) != sig[0]
          or abs(float(verts(other).sum()) - sig[1]) > 1.0)
    counts = {d: len(E.pine_tree(f"PineD_{d}", height=H, seed=5, detail=d).data.vertices)
              for d in ("low", "medium", "high")}
    check("pine: detail low < medium < high", counts["low"] < counts["medium"] < counts["high"], str(counts))
    check("pine: bad detail raises ValueError", raises(ValueError, E.pine_tree, "X", detail="ultra") is not None)
    check("pine: tiny height raises ValueError", raises(ValueError, E.pine_tree, "X", height=0.2) is not None)
    check("pine: bad openness / bare_trunk raise ValueError",
          raises(ValueError, E.pine_tree, "X", openness=1.5) is not None
          and raises(ValueError, E.pine_tree, "X", bare_trunk=0.9) is not None)
    dense = E.pine_tree("PineDense", height=H, seed=5, openness=0.05)
    airy = E.pine_tree("PineAiry", height=H, seed=5, openness=0.95)
    check("pine: openness thins the canopy (fewer needle sprays)", tri_count(airy) < 0.8 * tri_count(dense),
          f"airy {tri_count(airy)} vs dense {tri_count(dense)} tris")
    budget = {hh: tri_count(E.pine_tree(f"PineH{hh}", height=hh, seed=11)) for hh in (3.0, 6.0, 9.0, 11.5)}
    check("pine: polycount budget holds from 3 m to 11.5 m", all(1500 <= v <= 4500 for v in budget.values()),
          str(budget))
    for hh in budget:
        C.remove_if_exists(f"PineH{hh}", "OBJECT")
    for n in ("PineDense", "PineAiry"):
        C.remove_if_exists(n, "OBJECT")
    small = E.pine_tree("PineSmall", height=3.0, seed=9)
    check("pine: small tree also grounded & sized", abs(verts(small)[:, 2].min()) < 1e-6
          and 2.9 < verts(small)[:, 2].max() < 3.3)
    for n in ("PineB", "PineD_low", "PineD_medium", "PineD_high", "PineSmall"):
        C.remove_if_exists(n, "OBJECT")

    # Silhouette vs a stacked-cones reference (Workbench flat grey on black, ortho side view).
    print("== 3. pine silhouette vs stacked cones")
    cones_me = bpy.data.meshes.new("StackedCones")
    bm = bmesh.new()
    for i, (z0, r) in enumerate(((1.6, 2.0), (3.2, 1.5), (4.6, 1.0))):
        res = bmesh.ops.create_cone(bm, cap_ends=True, segments=32, radius1=r, radius2=0.0, depth=2.6)
        for v in res["verts"]:
            v.co.z += z0 + 1.3
    trunk = bmesh.ops.create_cone(bm, cap_ends=True, segments=12, radius1=0.15, radius2=0.15, depth=1.8)
    for v in trunk["verts"]:
        v.co.z += 0.9
    bm.to_mesh(cones_me)
    bm.free()
    cones = bpy.data.objects.new("StackedCones", cones_me)
    B.link_to_collection(cones, "SET")
    scam = bpy.data.objects.new("SilCam", bpy.data.cameras.new("SilCam"))
    B.link_to_collection(scam, "CAMERAS")
    scam.data.type = "ORTHO"
    scam.data.ortho_scale = H * 1.15
    scam.location = (0.0, -30.0, H * 0.5)
    look_at(scam, (0.0, 0.0, H * 0.5))
    sc.camera = scam
    sc.render.engine = "BLENDER_WORKBENCH"
    sc.render.film_transparent = False
    sc.world.color = (0.0, 0.0, 0.0)
    sc.render.resolution_x, sc.render.resolution_y = 240, 300
    sc.render.resolution_percentage = 100
    sc.display.shading.light = "FLAT"
    sc.display.shading.color_type = "SINGLE"
    sc.display.shading.single_color = (0.8, 0.8, 0.8)

    def silhouette(obj, tag):
        for o in sc.objects:
            o.hide_render = o is not obj and o.type != "CAMERA"
        path = os.path.join(OUT, f"sil_{tag}.png")
        sc.render.filepath = path
        bpy.ops.render.render(write_still=True)
        rgba = B.load_image_rgba_u8(path)
        return rgba, rgba[..., :3].mean(axis=2) > 60

    sil_tiles = []
    metrics = {}
    for obj, tag in ((pine, "pine"), (cones, "cones")):
        rgba, mask = silhouette(obj, tag)
        metrics[tag] = silhouette_metrics(mask)
        tile = np.full_like(rgba, 235)
        tile[mask] = (18, 22, 20, 255)
        tile[..., 3] = 255
        sil_tiles.append(tile)
    for o in sc.objects:
        o.hide_render = False
    mp, mc = metrics["pine"], metrics["cones"]
    print(f"     pine  solidity {mp['solidity']:.3f} ragged {mp['ragged']:.2f} | "
          f"cones solidity {mc['solidity']:.3f} ragged {mc['ragged']:.2f}")
    check("silhouette: pine is visible and substantial", mp["area"] > 4000, f"{mp['area']:.0f} px")
    check("silhouette: pine has real sky gaps (solidity << stacked cones)",
          mp["solidity"] < 0.72 and mp["solidity"] < mc["solidity"] - 0.15,
          f"{mp['solidity']:.3f} vs {mc['solidity']:.3f}")
    check("silhouette: pine outline is ragged (>> stacked cones)",
          mp["ragged"] > 2.0 * mc["ragged"] and mp["ragged"] > 2.5, f"{mp['ragged']:.2f} vs {mc['ragged']:.2f}")
    C.remove_if_exists("StackedCones", "OBJECT")

    # ------------------------------------------------------------------ 4
    print("== 4. terrain_patch")
    FR, REL = 8.0, 0.8
    ter = E.terrain_patch("Ground", size=(40.0, 40.0), relief=REL, flat_radius=FR, subdivisions=64, seed=42)
    tco = verts(ter)
    r = np.hypot(tco[:, 0], tco[:, 1])
    inner, outer = tco[r < FR], tco[r > FR + 2.0]
    check("terrain: (subdivisions+1)^2 grid", len(tco) == 65 * 65 and len(ter.data.polygons) == 64 * 64)
    check("terrain: exactly z == 0.0 inside flat_radius", len(inner) > 300 and np.all(inner[:, 2] == 0.0),
          f"{len(inner)} verts, max |z| {np.abs(inner[:, 2]).max():.2e}")
    check("terrain: genuine undulating relief outside", outer[:, 2].std() > 0.08 * REL
          and outer[:, 2].max() > 0.5 * REL, f"std {outer[:, 2].std():.3f} max {outer[:, 2].max():.3f}")
    check("terrain: heights within [0, relief]", tco[:, 2].min() >= 0.0 and tco[:, 2].max() <= REL + 1e-6)
    grid = tco[:, 2].reshape(65, 65)
    step = max(np.abs(np.diff(grid, axis=0)).max(), np.abs(np.diff(grid, axis=1)).max())
    check("terrain: smooth (no cliffs between neighbours)", step < 0.2 * REL, f"max step {step:.3f}")
    nrm = np.empty(len(ter.data.polygons) * 3)
    ter.data.polygons.foreach_get("normal", nrm)
    check("terrain: outward (+Z) normals", nrm.reshape(-1, 3)[:, 2].min() > 0.5)
    sharp = ter.data.attributes.get("sharp_face")
    sv = np.zeros(len(ter.data.polygons), dtype=bool)
    if sharp is not None:
        sharp.data.foreach_get("value", sv)
    check("terrain: smooth shaded", not sv.any())
    uvl = ter.data.uv_layers.get("UVMap")
    uv = np.empty(len(ter.data.loops) * 2)
    uvl.data.foreach_get("uv", uv)
    check("terrain: planar UVMap in [0, 1]", uvl is not None and uv.min() >= -1e-6 and uv.max() <= 1 + 1e-6
          and uv.max() - uv.min() > 0.99)
    ter = E.terrain_patch("Ground", size=(40.0, 40.0), relief=REL, flat_radius=FR, subdivisions=64, seed=42)
    check("terrain: rerun idempotent", not dupes() and np.array_equal(verts(ter), tco))

    # ------------------------------------------------------------------ 5
    print("== 5. tree_line")
    trees = E.tree_line("Wood", count=8, arc_radius=24.0, arc_span_deg=110.0, height_range=(6.0, 11.5),
                        depth_jitter=4.0, seed=42, detail="low")
    check("tree_line: count trees", len(trees) == 8 and all(o.name == f"Wood_{i:02d}" for i, o in enumerate(trees)))
    hs = [o["blenduh_height"] for o in trees]
    check("tree_line: varied heights within range", len(set(round(h, 3) for h in hs)) == 8
          and min(hs) >= 6.0 and max(hs) <= 11.5 and max(hs) - min(hs) > 2.0, str([round(h, 1) for h in hs]))
    tops = [B.evaluated_world_bounds(o)[1].z for o in trees]
    check("tree_line: built heights match", all(0.95 * h < tp < 1.1 * h for h, tp in zip(hs, tops)))
    radial = [math.hypot(o.location.x, o.location.y) for o in trees]
    az = [math.degrees(math.atan2(o.location.x, o.location.y)) for o in trees]
    check("tree_line: on the arc (radius +/- depth jitter)", all(24.0 - 2.8 < q < 24.0 + 2.8 for q in radial),
          str([round(q, 1) for q in radial]))
    check("tree_line: within the arc span, centred on +Y", all(abs(a) <= 55.0 for a in az) and max(az) - min(az) > 60.0,
          str([round(a) for a in az]))
    check("tree_line: multi-depth (staggered rows)", np.std(radial) > 0.7, f"std {np.std(radial):.2f}")
    rots = [o.rotation_euler.z for o in trees]
    check("tree_line: varied rotations", np.std(rots) > 0.5)
    check("tree_line: varied crowns", np.std([o["blenduh_crown_radius"] / o["blenduh_height"] for o in trees]) > 0.005)
    trees = E.tree_line("Wood", count=8, seed=42, detail="low")
    check("tree_line: rerun leaves no .001", not dupes() and len([o for o in bpy.data.objects if o.name.startswith("Wood_")]) == 8)
    trees = E.tree_line("Wood", count=5, arc_radius=14.0, seed=42, detail="low", ground=ter)  # inside the 40 m patch
    check("tree_line: shrinking count removes extras",
          sorted(o.name for o in bpy.data.objects if o.name.startswith("Wood_")) == [f"Wood_{i:02d}" for i in range(5)])
    gz_ok = []
    for o in trees:
        gz = E._ground_z(ter, o.location.x, o.location.y)
        gz_ok.append(gz is not None and abs(o.location.z - (gz - 0.05)) < 1e-4)
    check("tree_line: ground= drops trunks onto the terrain", all(gz_ok) and max(o.location.z for o in trees) > 0.05,
          str([round(o.location.z, 2) for o in trees]))
    for o in list(trees):
        C.remove_if_exists(o.name, "OBJECT")
    check("tree_line: count < 1 raises", raises(ValueError, E.tree_line, "Bad", count=0) is not None)
    t = time.time()
    fast = E.tree_line("Fast", count=10, seed=3)
    tl_s = time.time() - t
    check("tree_line: count=10 at medium detail builds in < 2 s", tl_s < 2.0, f"{tl_s:.2f}s")
    tris10 = [tri_count(o) for o in fast]
    check("tree_line: every tree within the polycount budget", all(1500 <= v <= 4500 for v in tris10),
          f"{min(tris10)}..{max(tris10)} tris")
    check("tree_line: seeded variety (bare trunk, openness)",
          np.std([o["blenduh_bare_trunk"] for o in fast]) > 0.01
          and np.std([o["blenduh_openness"] for o in fast]) > 0.03
          and all(0.18 <= o["blenduh_bare_trunk"] <= 0.25 for o in fast))
    for o in list(fast):
        C.remove_if_exists(o.name, "OBJECT")

    # ------------------------------------------------------------------ 6
    print("== 6. scatter (Geometry Nodes Poisson)")
    # Test surface: flat floor (x < 5), 45-degree ramp (5..10), flat plateau (x > 10).
    xs = np.linspace(-15.0, 20.0, 141)
    ys = np.linspace(-10.0, 10.0, 81)
    X, Y = np.meshgrid(xs, ys)
    Z = np.clip(X - 5.0, 0.0, 5.0)
    nx = len(xs)
    sco = np.column_stack([X.ravel(), Y.ravel(), Z.ravel()])
    faces = [(j * nx + i, j * nx + i + 1, (j + 1) * nx + i + 1, (j + 1) * nx + i)
             for j in range(len(ys) - 1) for i in range(nx - 1)]
    smesh = bpy.data.meshes.new("ScatterSurf")
    smesh.from_pydata(sco.tolist(), [], faces)
    surf = bpy.data.objects.new("ScatterSurf", smesh)
    B.link_to_collection(surf, "SET")
    house = bpy.data.objects.new("HouseBox", bpy.data.meshes.new("HouseBox"))
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co = Vector((v.co.x * 4.0 - 6.0, v.co.y * 4.0, v.co.z * 3.0 + 1.5))
    bm.to_mesh(house.data)
    bm.free()
    B.link_to_collection(house, "HERO")

    def make_rock(name, sx, sz, seed):
        rm = bpy.data.meshes.new(name)
        b = bmesh.new()
        bmesh.ops.create_icosphere(b, subdivisions=2, radius=0.25)
        rng = np.random.default_rng(seed)
        for v in b.verts:
            v.co *= rng.uniform(0.85, 1.15)
            v.co.x *= sx
            v.co.z = max(v.co.z * sz + 0.25 * sz * 0.7, 0.0)  # origin at the base
        b.to_mesh(rm)
        b.free()
        ob = bpy.data.objects.new(name, rm)
        B.link_to_collection(ob, "SET")
        return ob

    rockA, rockB = make_rock("RockA", 1.4, 0.6, 1), make_rock("RockB", 0.9, 0.9, 2)
    MIN_D, AV_R, SMIN, SMAX = 0.5, 1.5, 0.75, 1.3
    scat = E.scatter("Rocks", surf, [rockA, rockB], density=4.0, min_distance=MIN_D, max_slope_deg=30.0,
                     avoid=house, avoid_radius=AV_R, scale_range=(SMIN, SMAX), seed=42)
    mod = scat.modifiers[0]
    ng = mod.node_group
    check("scatter: NODES modifier with POISSON distribute",
          mod.type == "NODES" and any(n.bl_idname == "GeometryNodeDistributePointsOnFaces"
                                      and n.distribute_method == "POISSON" for n in ng.nodes))
    check("scatter: proximity + instance-on-points + slope compare nodes present",
          {"GeometryNodeProximity", "GeometryNodeInstanceOnPoints", "FunctionNodeCompare"}
          <= {n.bl_idname for n in ng.nodes})
    check("scatter: all node links valid", all(l.is_valid for l in ng.links))
    ident = {it.name: it.identifier for it in ng.interface.items_tree
             if it.item_type == "SOCKET" and it.in_out == "INPUT"}
    pin = mod.properties.inputs
    check("scatter: inputs set via mod.properties.inputs",
          abs(getattr(pin, ident["Distance Min"]).value - MIN_D) < 1e-6
          and getattr(pin, ident["Surface"]).value == surf and getattr(pin, ident["Avoid"]).value == house
          and getattr(pin, ident["Seed"]).value == 42)
    check("scatter: no node warnings", not [w.message for w in mod.node_warnings],
          str([(w.type, w.message) for w in mod.node_warnings]))

    def instances(obj):
        dg = bpy.context.evaluated_depsgraph_get()
        out = []
        for inst in dg.object_instances:
            if inst.is_instance and inst.parent is not None and inst.parent.original == obj:
                m = inst.matrix_world.copy()
                out.append((m.translation.copy(), m.to_scale().copy(), inst.object.original.name))
        return out

    inst = instances(scat)
    check("scatter: evaluated instance count > 0", len(inst) > 200, f"{len(inst)} instances")
    kd = kdtree.KDTree(len(inst))
    for i, (p, _s, _n) in enumerate(inst):
        kd.insert(p, i)
    kd.balance()
    nn = min(kd.find_n(p, 2)[1][2] for p, _s, _n in inst)
    check("scatter: Poisson spacing >= min_distance", nn >= MIN_D - 1e-3, f"min spacing {nn:.4f}")
    on_ramp = [p for p, _s, _n in inst if 5.15 < p.x < 9.85]
    on_plateau = [p for p, _s, _n in inst if p.x > 10.2]
    check("scatter: slope exclusion (0 on the 45 deg ramp)", len(on_ramp) == 0, f"{len(on_ramp)} on ramp")
    check("scatter: flat plateau above the ramp still scattered", len(on_plateau) > 20, f"{len(on_plateau)}")
    hlo, hhi = B.evaluated_world_bounds(house)

    def box_dist(p):
        d = [max(lo - c, 0.0, c - hi) for c, lo, hi in zip(p, hlo, hhi)]
        return math.sqrt(sum(x * x for x in d))

    near = min(box_dist(p) for p, _s, _n in inst)
    check("scatter: avoid exclusion around the house", near >= AV_R - 0.02, f"nearest {near:.3f} m")
    used = {n for _p, _s, n in inst}
    check("scatter: random pick uses every asset", used == {"RockA", "RockB"}, str(used))
    scales = np.array([s.x for _p, s, _n in inst])
    check("scatter: scale within scale_range & varied", scales.min() >= SMIN - 1e-3 and scales.max() <= SMAX + 1e-3
          and scales.std() > 0.05, f"{scales.min():.3f}..{scales.max():.3f}")
    vl = bpy.context.view_layer
    lc = E._find_layer_collection(vl.layer_collection, "Rocks_Assets")
    check("scatter: source assets hidden (helper collection excluded)", lc is not None and lc.exclude
          and "RockA" not in vl.objects and "RockB" not in vl.objects)
    on_floor = [p for p, _s, _n in inst if p.x < 4.8]
    check("scatter: instances sit on the surface", all(abs(p.z) < 1e-3 for p in on_floor))
    scat_free = E.scatter("RocksFree", surf, [rockA, rockB], density=4.0, min_distance=MIN_D, seed=42)
    n_free = len(instances(scat_free))
    check("scatter: no avoid -> more instances (house footprint filled)", n_free > len(inst), f"{n_free} vs {len(inst)}")
    check("scatter: assets shared by two scatters stay sources of both",
          len(instances(scat)) == len(inst) and rockA.name in bpy.data.collections["Rocks_Assets"].objects)
    real = E.scatter("RocksReal", surf, [rockA], density=1.0, min_distance=1.0, realize=True, seed=3)
    dg = bpy.context.evaluated_depsgraph_get()
    ev = real.evaluated_get(dg)
    rme = ev.to_mesh()
    nreal = len(rme.vertices)
    ev.to_mesh_clear()
    check("scatter: realize=True -> real mesh, no instances", nreal > 1000 and not instances(real), f"{nreal} verts")
    scat = E.scatter("Rocks", surf, [rockA, rockB], density=4.0, min_distance=MIN_D, max_slope_deg=30.0,
                     avoid=house, avoid_radius=AV_R, scale_range=(SMIN, SMAX), seed=42)
    check("scatter: rerun idempotent (same instances, no .001)",
          not dupes() and len(instances(scat)) == len(inst), str(dupes()[:4]))
    check("scatter: non-mesh surface raises TypeError", raises(TypeError, E.scatter, "Bad", scam, [rockA]) is not None)
    for n in ("RocksFree", "RocksReal", "Rocks", "ScatterSurf", "HouseBox"):
        C.remove_if_exists(n, "OBJECT")

    # ------------------------------------------------------------------ 7
    print("== 7. mist_volume")
    mist = E.mist_volume("Mist", size=(24.0, 24.0, 2.2), center=(1.0, 2.0, 0.5),
                         exclude_box=((-2.0, 2.0), (-1.5, 1.5), (0.0, 3.0)))
    check("mist: tagged blenduh_volume", mist.get("blenduh_volume") is True)
    check("mist: wire display, unselectable", mist.display_type == "WIRE" and mist.hide_select)
    check("mist: clay / hero-mask renders skip it", _is_volume_only(mist))
    lo, hi = B.evaluated_world_bounds(mist)
    check("mist: bounded box, bottom at center z", abs(lo.z - 0.5) < 1e-5 and abs(hi.z - 2.7) < 1e-5
          and abs((hi.x - lo.x) - 24.0) < 1e-4 and abs((lo.x + hi.x) / 2 - 1.0) < 1e-5)
    check("mist: closed manifold box, outward normals", len(mist.data.polygons) == 6
          and mist.data.validate(verbose=False) is False)
    pn = np.empty(18)
    mist.data.polygons.foreach_get("normal", pn)
    pc = np.empty(18)
    mist.data.polygons.foreach_get("center", pc)
    check("mist: normals point outward", np.all(np.sum(pn.reshape(6, 3) * (pc.reshape(6, 3) - [0, 0, 1.1]), axis=1) > 0))
    mtree = mist.material_slots[0].material.node_tree
    mout = next(n for n in mtree.nodes if n.bl_idname == "ShaderNodeOutputMaterial")
    pv = next((n for n in mtree.nodes if n.bl_idname == "ShaderNodeVolumePrincipled"), None)
    check("mist: volume-only material (Volume linked, Surface empty)",
          mout.inputs["Volume"].is_linked and not mout.inputs["Surface"].is_linked and pv is not None
          and mout.inputs["Volume"].links[0].from_node == pv)
    check("mist: density driven (falloff x noise x masks), anisotropy set",
          pv.inputs["Density"].is_linked and abs(pv.inputs["Anisotropy"].default_value - 0.72) < 1e-6
          and any(n.bl_idname == "ShaderNodeTexNoise" for n in mtree.nodes)
          and any(n.bl_idname == "ShaderNodeMath" and n.operation == "EXPONENT" for n in mtree.nodes))
    check("mist: all shader links valid", all(l.is_valid for l in mtree.links))
    wtree = sc.world.node_tree
    wout = next(n for n in wtree.nodes if n.bl_idname == "ShaderNodeOutputWorld")
    check("mist: World volume untouched", not wout.inputs["Volume"].is_linked)
    check("mist: no emission unless asked", not pv.inputs["Emission Strength"].is_linked
          and pv.inputs["Emission Strength"].default_value == 0.0)
    mist = E.mist_volume("Mist", size=(24.0, 24.0, 2.2), center=(1.0, 2.0, 0.5))
    check("mist: rerun idempotent", not dupes())
    check("mist: bad exclude_box raises", raises(ValueError, E.mist_volume, "MistBad",
                                                 exclude_box=((1, 0), (0, 1), (0, 1))) is not None)
    C.remove_if_exists("Mist", "OBJECT")

    # Emission probe: heat-lit smoke slab, black world, ortho camera through a cleared slice.
    print("== 8. mist exclude_box + heat falloff (Cycles emission probe)")
    for o in list(sc.objects):
        if o.type == "MESH":
            o.hide_render = True
    smoke = E.mist_volume("Smoke", size=(10.0, 2.0, 2.0), center=(0.0, 0.0, 0.0), density=0.002,
                          height_falloff=1.0, emission_strength=3.0, noise_scale=50.0,
                          exclude_box=((-1.0, 1.0), (-5.0, 5.0), (-1.0, 4.0)))
    spv = next(n for n in smoke.material_slots[0].material.node_tree.nodes
               if n.bl_idname == "ShaderNodeVolumePrincipled")
    check("smoke: emission strength driven by height", spv.inputs["Emission Strength"].is_linked)
    wbg = next(n for n in wtree.nodes if n.bl_idname == "ShaderNodeBackground")
    wbg.inputs["Strength"].default_value = 0.0
    pcam = bpy.data.objects.new("ProbeCam", bpy.data.cameras.new("ProbeCam"))
    B.link_to_collection(pcam, "CAMERAS")
    pcam.data.type = "ORTHO"
    pcam.data.ortho_scale = 12.0
    pcam.location = (0.0, -20.0, 1.0)
    look_at(pcam, (0.0, 0.0, 1.0))
    sc.camera = pcam
    B.configure_render_engine(sc, engine="CYCLES", resolution=(240, 120), samples=32)
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.look = "None"
    sc.view_settings.exposure = 0.0
    path = os.path.join(OUT, "mist_probe.png")
    sc.render.filepath = path
    bpy.ops.render.render(write_still=True)
    img = B.load_image_rgba_u8(path)[..., :3].astype(np.float64) / 255.0
    lum = img.mean(axis=2)
    W = img.shape[1]

    def col(x):  # world x -> image column (ortho 12 m wide)
        return int(round((x / 12.0 + 0.5) * W))

    def row(z):  # world z -> image row (ortho 12 x 6 m view centred on z = 1)
        return int(round((4.0 - z) / 6.0 * img.shape[0]))

    rows = slice(row(1.0), row(0.05))
    clear = lum[rows, col(-0.6):col(0.6)].mean()
    lit = np.concatenate([lum[rows, col(-3.3):col(-2.0)], lum[rows, col(2.0):col(3.3)]], axis=1).mean()
    check("smoke: renders (heat-lit emission visible)", lit > 0.05 and np.isfinite(img).all(), f"lit {lit:.3f}")
    check("smoke: exclude_box keeps the slice crystal-clear", clear < 0.1 * lit, f"clear {clear:.4f} vs lit {lit:.3f}")
    low_band = lum[row(0.5):row(0.1), col(2.0):col(3.3)].mean()
    high_band = lum[row(1.4):row(1.0), col(2.0):col(3.3)].mean()
    check("smoke: heat glow fades with height", low_band > 2.0 * high_band, f"base {low_band:.3f} top {high_band:.3f}")
    C.remove_if_exists("Smoke", "OBJECT")
    C.remove_if_exists("Smoke_Mat", "MATERIAL")
    for o in sc.objects:
        o.hide_render = False

    # Sun + sky survive the mist (bounded domain, not a World volume).
    print("== 9. mist keeps sun / sky light (Cycles Metal)")
    for n in [o.name for o in sc.objects if o.type == "MESH"]:
        C.remove_if_exists(n, "OBJECT")
    ground = E.terrain_patch("SkyGround", size=(80.0, 80.0), relief=0.0, flat_radius=1.0, subdivisions=4)
    B.light_rig("golden_hour", subject=ground, sun_rotation_deg=20.0, sun_elevation_deg=8.0)
    cam = bpy.data.objects.new("SkyCam", bpy.data.cameras.new("SkyCam"))
    B.link_to_collection(cam, "CAMERAS")
    cam.data.lens = 28.0
    cam.location = (0.0, -12.0, 1.7)
    look_at(cam, (0.0, 10.0, 2.5))
    sc.camera = cam
    B.configure_render_engine(sc, engine="CYCLES", resolution=(240, 135), samples=32)
    sky_mist = E.mist_volume("SkyMist", size=(40.0, 40.0, 2.5), center=(0.0, 4.0, 0.0), density=0.05)

    def mean_lum(tag):
        p = os.path.join(OUT, f"sky_{tag}.png")
        sc.render.filepath = p
        bpy.ops.render.render(write_still=True)
        a = B.load_image_rgba_u8(p)[..., :3].astype(np.float64) / 255.0
        return float(a.mean()), a

    sky_mist.hide_render = True
    l_off, _ = mean_lum("no_mist")
    sky_mist.hide_render = False
    l_on, a_on = mean_lum("mist")
    check("sky: scene lit without mist", l_off > 0.1, f"{l_off:.3f}")
    check("sky: bounded mist keeps sun / sky light (>= 60 %)", l_on > 0.6 * l_off and np.isfinite(a_on).all(),
          f"{l_on:.3f} vs {l_off:.3f}")
    check("sky: mist is actually visible", abs(l_on - l_off) > 0.003, f"delta {l_on - l_off:+.4f}")
    check("sky: World still has no volume", not next(
        n for n in sc.world.node_tree.nodes if n.bl_idname == "ShaderNodeOutputWorld").inputs["Volume"].is_linked)

    # ------------------------------------------------------------------ 10
    print("== 10. lacy pine tree_line backlit against a twilight sky (Cycles Metal)")
    B.new_scene(engine="CYCLES", seed=5)
    sc = bpy.context.scene
    twilight_world(sc)
    TL_SCALE, TL_W, TL_H, TL_ZC = 46.0, 1280, 400, 6.0
    lacy = E.tree_line("Lacy", count=6, arc_radius=30.0, arc_span_deg=100.0, height_range=(6.0, 10.0),
                       depth_jitter=3.0, seed=42)
    tcam = bpy.data.objects.new("TwilightCam", bpy.data.cameras.new("TwilightCam"))
    B.link_to_collection(tcam, "CAMERAS")
    tcam.data.type = "ORTHO"
    tcam.data.ortho_scale = TL_SCALE
    tcam.location = (0.0, -80.0, TL_ZC)
    tcam.rotation_euler = (math.radians(90.0), 0.0, 0.0)
    sc.camera = tcam
    B.configure_render_engine(sc, engine="CYCLES", resolution=(TL_W, TL_H), samples=32)
    tw_path = os.path.join(OUT, "pine_twilight_treeline.png")
    sc.render.filepath = tw_path
    bpy.ops.render.render(write_still=True)
    tw = B.load_image_rgba_u8(tw_path)[..., :3].astype(np.float64) / 255.0
    tlum = tw.mean(axis=2)
    sky_ref = np.percentile(tlum, 97, axis=1, keepdims=True)    # per-row twilight gradient
    tree_px = tlum < 0.5 * sky_ref
    vh = TL_SCALE * TL_H / TL_W
    xs_ = sorted(o.location.x for o in lacy)
    openness = []
    for o in lacy:
        x, hgt, crr = o.location.x, o["blenduh_height"], o["blenduh_crown_radius"]
        i = xs_.index(x)
        lo_x = max(x - 1.6 * crr, (xs_[i - 1] + x) / 2 if i else -1e9)
        hi_x = min(x + 1.6 * crr, (xs_[i + 1] + x) / 2 if i + 1 < len(xs_) else 1e9)
        c0 = max(int((lo_x / TL_SCALE + 0.5) * TL_W), 0)
        c1 = min(int((hi_x / TL_SCALE + 0.5) * TL_W), TL_W)
        z_base = o.location.z + o["blenduh_bare_trunk"] * hgt        # upper (crowned) part only
        z_top = o.location.z + 0.97 * hgt
        r0_ = int((TL_ZC + vh / 2 - z_top) / vh * TL_H)
        r1_ = int((TL_ZC + vh / 2 - z_base) / vh * TL_H)
        span_px = sky_px = 0
        for r in range(r0_, r1_):                                    # per-row silhouette envelope
            cols = np.flatnonzero(tree_px[r, c0:c1])
            if len(cols):
                seg = tree_px[r, c0 + cols.min():c0 + cols.max() + 1]
                span_px += len(seg)
                sky_px += int((~seg).sum())
        openness.append(sky_px / max(span_px, 1))
    print("     sky openness inside each crown envelope: " + ", ".join(f"{v:.0%}" for v in openness))
    check("twilight: trees render as dark silhouettes against a bright sky",
          tree_px.mean() > 0.04 and sky_ref.min() > 0.15, f"tree px {tree_px.mean():.1%}")
    check("twilight: lacy crowns, 25-65 % open sky inside the silhouette envelope (mean)",
          0.25 <= float(np.mean(openness)) <= 0.65, f"mean {np.mean(openness):.1%}")
    check("twilight: every tree is see-through, none a solid black triangle",
          all(0.18 <= v <= 0.75 for v in openness), str([round(v, 2) for v in openness]))
    # vertical sky gaps between tiers: walking down a crown's centre column band hits sky often
    runs = []
    for o in lacy:
        cc = int((o.location.x / TL_SCALE + 0.5) * TL_W)
        alts = []
        for b0, b1 in ((cc - 26, cc - 6), (cc + 6, cc + 26)):        # just off the trunk, both sides
            band = tree_px[:, b0:b1].mean(axis=1) > 0.35
            alts.append(int(np.sum(np.diff(band.astype(int)) == 1)))
        runs.append(max(alts))
    check("twilight: separated whorl tiers (>= 4 tree/sky alternations beside each trunk)",
          min(runs) >= 4, str(runs))
    for o in list(lacy):
        C.remove_if_exists(o.name, "OBJECT")

    # ------------------------------------------------------------------ 11
    print("== 11. mist_volume ellipsoidal edges, backlit on black (Cycles Metal)")
    B.new_scene(engine="CYCLES", seed=6)
    sc = bpy.context.scene
    wbg = next(n for n in sc.world.node_tree.nodes if n.bl_idname == "ShaderNodeBackground")
    wbg.inputs["Color"].default_value = (0.0, 0.0, 0.0, 1.0)
    wbg.inputs["Strength"].default_value = 0.0
    backdrop = bpy.data.objects.new("BlackBackdrop", bpy.data.meshes.new("BlackBackdrop"))
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=20.0)
    bmesh.ops.rotate(bm, verts=bm.verts, matrix=Matrix.Rotation(math.radians(90), 3, "X"))
    bmesh.ops.translate(bm, verts=bm.verts, vec=(0.0, 14.0, 1.5))
    bm.to_mesh(backdrop.data)
    bm.free()
    B.link_to_collection(backdrop, "SET")
    bmat = bpy.data.materials.new("BlackBackdropMat")
    C.ensure_material_nodes(bmat)
    bb = C.get_bsdf(bmat)
    bb.inputs["Base Color"].default_value = (0.0, 0.0, 0.0, 1.0)
    C.set_bsdf_input(bb, "Specular IOR Level", 0.0)
    bb.inputs["Roughness"].default_value = 1.0
    backdrop.data.materials.append(bmat)
    MX, MZ = 4.0, 3.0                    # mist cube: x in [-2, 2], z in [0, 3]
    lamp = bpy.data.objects.new("OrangeCore", bpy.data.lights.new("OrangeCore", "POINT"))
    lamp.data.energy = 250.0
    lamp.data.color = (1.0, 0.45, 0.12)
    lamp.data.shadow_soft_size = 0.15
    lamp.location = (0.0, 0.0, 1.5)
    B.link_to_collection(lamp, "LIGHTS")
    mcam = bpy.data.objects.new("EdgeCam", bpy.data.cameras.new("EdgeCam"))
    B.link_to_collection(mcam, "CAMERAS")
    mcam.data.type = "ORTHO"
    mcam.data.ortho_scale = 7.0
    mcam.location = (0.0, -20.0, 1.5)
    mcam.rotation_euler = (math.radians(90.0), 0.0, 0.0)
    sc.camera = mcam
    B.configure_render_engine(sc, engine="CYCLES", resolution=(448, 320), samples=96)
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.look = "None"

    def mist_render(tag, softness):
        E.mist_volume("EdgeMist", size=(MX, MX, MZ), center=(0.0, 0.0, 0.0), density=0.35,
                      height_falloff=50.0, noise_scale=6.0, anisotropy=0.35, color=(1.0, 1.0, 1.0),
                      edge_softness=softness)
        p = os.path.join(OUT, f"mist_edges_{tag}.png")
        sc.render.filepath = p
        bpy.ops.render.render(write_still=True)
        return p, B.load_image_rgba_u8(p)[..., :3].astype(np.float64).mean(axis=2) / 255.0

    MW, MH = 448, 320
    mvh = 7.0 * MH / MW

    def mcol(x):
        return int(round((x / 7.0 + 0.5) * MW))

    def mrow(z):
        return int(round((1.5 + mvh / 2 - z) / mvh * MH))

    def edge_stats(lum_):
        prof = lum_[mrow(2.4):mrow(0.6)].mean(axis=0)              # mid-height column profile
        peak = float(prof.max())
        wall = max(prof[mcol(-2.0) - 1:mcol(-2.0) + 2].max(), prof[mcol(2.0) - 2:mcol(2.0) + 1].max())
        outer = np.concatenate([prof[mcol(-2.15):mcol(-1.0)], prof[mcol(1.0):mcol(2.15)]])
        jump = float(np.abs(np.diff(prof[mcol(-2.15):mcol(-1.0)])).max())
        jump = max(jump, float(np.abs(np.diff(prof[mcol(1.0):mcol(2.15)])).max()))
        vprof = lum_[:, mcol(-0.5):mcol(0.5)].mean(axis=1)
        top = float(vprof[mrow(MZ) - 1:mrow(MZ) + 2].max())
        floor_ = float(vprof[mrow(0.0) - 1:mrow(0.0) + 2].max())
        return {"peak": peak, "wall": float(wall) / peak, "jump": jump / peak, "top": top / peak,
                "floor": floor_ / peak,
                "outer_max": float(outer.max()) / peak}

    soft_path, soft_lum = mist_render("soft", 0.45)
    mobj = bpy.data.objects["EdgeMist"]
    mnodes = mobj.material_slots[0].material.node_tree.nodes
    check("mist edges: Generated texture coords + smoothstep map ranges drive the mask",
          any(n.bl_idname == "ShaderNodeTexCoord" and n.outputs["Generated"].is_linked for n in mnodes)
          and sum(n.bl_idname == "ShaderNodeMapRange" and n.interpolation_type == "SMOOTHSTEP" for n in mnodes) >= 3
          and any(n.bl_idname == "ShaderNodeMath" and n.operation == "SQRT" for n in mnodes))
    check("mist edges: still tagged blenduh_volume (clay / hero-mask skip it)",
          mobj.get("blenduh_volume") is True and _is_volume_only(mobj)
          and abs(mobj["blenduh_edge_softness"] - 0.45) < 1e-9)
    hard_path, hard_lum = mist_render("crisp", 0.03)
    st_soft, st_hard = edge_stats(soft_lum), edge_stats(hard_lum)
    print(f"     soft {st_soft}\n     crisp {st_hard}")
    check("mist edges: backlit mist renders (orange core glow)", st_soft["peak"] > 0.15, f"peak {st_soft['peak']:.3f}")
    check("mist edges: zero density at the projected left / right walls", st_soft["wall"] < 0.01,
          f"wall {st_soft['wall']:.2%} of peak")
    check("mist edges: zero density at the box ceiling and floor", st_soft["top"] < 0.01 and st_soft["floor"] < 0.03,
          f"top {st_soft['top']:.2%} floor {st_soft['floor']:.2%}")
    check("mist edges: no sharp vertical step near the walls (max column jump < 2 % of peak)",
          st_soft["jump"] < 0.02, f"{st_soft['jump']:.2%}")
    check("mist edges: edge_softness genuinely softens (gentler than a crisp 0.03 edge)",
          st_soft["jump"] < 0.6 * st_hard["jump"] and st_soft["outer_max"] < st_hard["outer_max"],
          f"jump {st_soft['jump']:.2%} vs {st_hard['jump']:.2%}")
    check("mist edges: out-of-range edge_softness is clamped",
          E.mist_volume("ClampMist", edge_softness=3.0)["blenduh_edge_softness"] == 0.95)
    C.remove_if_exists("ClampMist", "OBJECT")
    mist_tiles = [B.load_image_rgba_u8(soft_path), B.load_image_rgba_u8(hard_path)]

    # ------------------------------------------------------------------ 12
    print("== 12. dusk verification render (Cycles Metal)")
    B.new_scene(engine="CYCLES", seed=3)
    sc = bpy.context.scene
    terrain = E.terrain_patch("Terrain", size=(70.0, 70.0), relief=2.5, flat_radius=9.0, subdivisions=96, seed=4)
    hs_obj = bpy.data.objects.new("House", bpy.data.meshes.new("House"))
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co = Vector((v.co.x * 6.0, v.co.y * 4.5, v.co.z * 3.2 + 1.6))
    bm.to_mesh(hs_obj.data)
    bm.free()
    B.link_to_collection(hs_obj, "HERO")
    B.material(hs_obj, "concrete")
    wood = E.tree_line("Pines", count=16, arc_radius=24.0, arc_span_deg=130.0, height_range=(6.0, 11.5),
                       depth_jitter=6.0, seed=42, ground=terrain)
    rocks = [make_rock(f"Boulder{i}", 1.0 + 0.4 * i, 0.7, 10 + i) for i in range(3)]
    B.material(rocks, "weathered_stone")
    E.scatter("Boulders", terrain, rocks, density=0.25, min_distance=2.2, max_slope_deg=25.0, avoid=hs_obj,
              avoid_radius=2.5, scale_range=(0.6, 1.6), align_to_normal=0.6, seed=7)
    hlo, hhi = B.evaluated_world_bounds(hs_obj)
    E.mist_volume("GroundMist", size=(64.0, 64.0, 3.0), density=0.045, height_falloff=1.1, noise_scale=5.0,
                  exclude_box=((hlo.x, hhi.x), (hlo.y, hhi.y), (hlo.z, hhi.z)))
    B.light_rig("golden_hour", subject=hs_obj, sun_rotation_deg=12.0, sun_elevation_deg=2.5)
    cam = bpy.data.objects.new("HeroCam", bpy.data.cameras.new("HeroCam"))
    B.link_to_collection(cam, "CAMERAS")
    cam.data.lens = 26.0
    cam.location = (3.0, -17.0, 1.9)
    look_at(cam, (-1.0, 20.0, 5.6))
    sc.camera = cam
    B.configure_render_engine(sc, engine="CYCLES", resolution=(1280, 720), samples=96)
    final = os.path.join(OUT, "environment_dusk_cycles.png")
    sc.render.filepath = final
    t = time.time()
    bpy.ops.render.render(write_still=True)
    rt = time.time() - t
    img = B.load_image_rgba_u8(final)[..., :3].astype(np.float64) / 255.0
    lum = img.mean(axis=2)
    Hh = lum.shape[0]
    sky_band = lum[: int(Hh * 0.12)].mean()
    best = (0, 0.0, 0)
    for y in range(int(Hh * 0.28), int(Hh * 0.58), 4):  # wood-line band
        row = lum[y]
        dark_mask = row < 0.6 * np.percentile(row, 95)
        trans = int(np.sum(np.abs(np.diff(dark_mask.astype(int)))))
        if trans > best[0]:
            best = (trans, float(dark_mask.mean()), y)
    check("dusk: rendered cleanly (finite, not black)", np.isfinite(img).all() and lum.mean() > 0.08,
          f"mean {lum.mean():.3f} in {rt:.1f}s")
    check("dusk: bright dusk sky above the wood line", sky_band > 0.3, f"sky {sky_band:.3f}")
    check("dusk: silhouetted trees interleave with sky gaps across the frame", 0.12 < best[1] < 0.88,
          f"row {best[2]}: dark fraction {best[1]:.2f}")
    check("dusk: ragged boughs (many sky/tree transitions on one row)", best[0] >= 16, f"{best[0]} transitions")
    check("dusk: one wood of 16 grounded pines", len(wood) == 16 and all(o.location.z > -0.1 for o in wood))
    token = B.generate_view_token()
    sheet = B.compose_grid([B.load_image_rgba_u8(final)], cols=1, labels=["DUSK: TREE LINE + TERRAIN + SCATTER + MIST"],
                           token=token, header="BLENDUH ENVIRONMENT 5.3.1 CYCLES METAL")
    sheet_path = B.save_rgba_u8_png(sheet, os.path.join(OUT, "environment_proof_sheet.png"))
    sil = B.compose_grid(sil_tiles, cols=2, labels=["PINE_TREE", "STACKED CONES (REF)"], token=token,
                         header="SILHOUETTE: ORGANIC PINE VS CONES")
    sil_path = B.save_rgba_u8_png(sil, os.path.join(OUT, "pine_silhouette_sheet.png"))
    tw_sheet = B.compose_grid([B.load_image_rgba_u8(tw_path)], cols=1, token=token,
                              labels=["LACY TREE_LINE BACKLIT: TWILIGHT SKY THROUGH THE BOUGHS"],
                              header="PINE_TREE V3: SEPARATED WHORLS + NEEDLE SPRAYS")
    tw_sheet_path = B.save_rgba_u8_png(tw_sheet, os.path.join(OUT, "pine_twilight_sheet.png"))
    mist_sheet = B.compose_grid(mist_tiles, cols=2, token=token,
                                labels=["EDGE_SOFTNESS 0.45 (DEFAULT)", "EDGE_SOFTNESS 0.03 (CRISP REF)"],
                                header="MIST_VOLUME: ELLIPSOIDAL FADE, BACKLIT ON BLACK")
    mist_sheet_path = B.save_rgba_u8_png(mist_sheet, os.path.join(OUT, "mist_edges_sheet.png"))
    check("proof sheets written", os.path.getsize(sheet_path) > 50000 and os.path.getsize(sil_path) > 5000
          and os.path.getsize(tw_sheet_path) > 20000 and os.path.getsize(mist_sheet_path) > 5000)

    check("zero warnings of any kind", not caught,
          "; ".join(f"{w.category.__name__}: {w.message}" for w in caught[:3]))

passed = sum(1 for _, ok, _ in RESULTS if ok)
print(f"\nBLENDUH ENVIRONMENT LIVE: {passed}/{len(RESULTS)} checks PASS in {time.time() - T0:.1f}s "
      f"(Blender {bpy.app.version_string})")
print(f"dusk render: {os.path.join(OUT, 'environment_dusk_cycles.png')}")
print(f"proof sheet: {os.path.join(OUT, 'environment_proof_sheet.png')}")
print(f"silhouettes: {os.path.join(OUT, 'pine_silhouette_sheet.png')}")
print(f"twilight:    {os.path.join(OUT, 'pine_twilight_sheet.png')}")
print(f"mist edges:  {os.path.join(OUT, 'mist_edges_sheet.png')}")
