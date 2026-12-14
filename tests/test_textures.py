"""Live Blender 5.3.1 verification for blenduh.textures (Tool 2).

Run:
  /Applications/Blender.app/Contents/MacOS/blender --background --factory-startup \
      --python-exit-code 3 --python tests/test_textures.py -- [out_dir]

The test builds all 11 PBR patterns, the edge-wear mask and the imperfection layers. It turns
every DeprecationWarning into an error and fails on any other warning. It checks graph wiring
(non-constant Roughness, Bump normals, valid links, explicit Mix factors, no legacy nodes), then
renders a headless Cycles (Metal GPU) proof strip and emission probes: per-pattern roughness
variation, wear mask in Cycles AND EEVEE, and up-facing dust. It checks for NaNs, black tiles
and AgX lava colour. It exits non-zero (3) on the first failed check.
"""

import math
import os
import sys
import tempfile
import time
import warnings

warnings.simplefilter("error", DeprecationWarning)

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(os.path.dirname(HERE), "skills", "blender-production", "tools")
sys.path.insert(0, TOOLS)

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = os.path.abspath(argv[0]) if argv else tempfile.mkdtemp(prefix="blenduh_textures_")
os.makedirs(OUT, exist_ok=True)

import bpy  # noqa: E402
import numpy as np  # noqa: E402

RESULTS = []
T0 = time.time()

# Blender enables flush-to-zero, so numpy's one-time finfo probe warns that float subnormals
# are zero. Warm that cache here so the strict zero-warnings check below covers only real ones.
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


def upstream(sock):
    """All nodes feeding ``sock`` (transitively)."""
    seen, out, stack = set(), [], [l.from_node for l in sock.links]
    while stack:
        n = stack.pop()
        if n.name in seen:
            continue
        seen.add(n.name)
        out.append(n)
        for inp in n.inputs:
            stack.extend(l.from_node for l in inp.links)
    return out


def has_texture(nodes):
    return any(n.bl_idname.startswith("ShaderNodeTex") and n.bl_idname != "ShaderNodeTexCoord"
               for n in nodes)


LEGACY = {"ShaderNodeTex" + "Musgrave", "ShaderNode" + "MixRGB"}

# Overrides so each 0.3 m proof cube shows its features (defaults are real-world sizes).
TILE_PARAMS = {
    "concrete": {"tie_spacing_m": 0.2},
    "woven_fabric": {"scale_m": 0.006},
    "wet_surface": {"puddle_size_m": 0.12, "wetness": 0.5},
    "obsidian_magma": {"crack_scale_m": 0.08},
    "uv_dot_grid": {"repeat_u": 8, "repeat_v": 8},
}

with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    warnings.simplefilter("error", DeprecationWarning)

    import blenduh as B
    from blenduh import _compat as C
    from blenduh import textures as T

    # ------------------------------------------------------------------ 1
    print("== 1. API surface & source hygiene")
    expected = ("brushed_metal", "anodized_grain", "ceramic_glaze", "weathered_stone", "concrete",
                "wood_grain", "woven_fabric", "wet_surface", "frosted_glass", "obsidian_magma",
                "uv_dot_grid")
    check("PATTERN_NAMES lists all 11 patterns", T.PATTERN_NAMES == expected, str(T.PATTERN_NAMES))
    for verb in ("add_mapping_coords", "add_edge_wear_mask", "add_imperfections", "build_pbr_pattern",
                 "PATTERN_NAMES", "pattern_params"):
        check(f"blenduh re-exports {verb}", getattr(B, verb, None) is getattr(T, verb))
    with open(T.__file__, encoding="utf-8") as fh:
        src = fh.read()
    check("source: no legacy fractal / MixRGB node ids", not any(x in src for x in LEGACY))
    check("source: never touches the deprecated node flag", ("use" + "_nodes") not in src)

    # ------------------------------------------------------------------ 2
    print("== 2. scene")
    TILE = 240
    info = B.new_scene(engine="CYCLES", seed=11)
    sc = bpy.context.scene
    rnd = B.configure_render_engine(sc, engine="CYCLES", resolution=(TILE, TILE), samples=24,
                                    transparent=True)
    check("Cycles on Metal GPU", rnd["device"] == "GPU" and rnd["backend"] == "METAL",
          f"{rnd['device']} {rnd['backend']} {rnd['devices']}")
    world_bg = next(n for n in sc.world.node_tree.nodes if n.bl_idname == "ShaderNodeBackground")
    world_bg.inputs["Color"].default_value = (0.18, 0.19, 0.21, 1.0)
    world_bg.inputs["Strength"].default_value = 0.6

    from mathutils import Vector

    def look_at(obj, target):
        d = Vector(target) - obj.location
        obj.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()

    cam = bpy.data.objects.new("ProofCam", bpy.data.cameras.new("ProofCam"))
    B.link_to_collection(cam, "CAMERAS")
    cam.data.lens = 50.0
    cam.location = Vector((1.0, -1.1, 0.85)).normalized() * 1.0
    look_at(cam, (0.0, 0.0, -0.01))
    sc.camera = cam
    sun = bpy.data.objects.new("Key", bpy.data.lights.new("Key", "SUN"))
    sun.data.energy = 3.2
    sun.data.angle = math.radians(4.0)
    sun.rotation_euler = (math.radians(50), math.radians(-10), math.radians(-35))
    B.link_to_collection(sun, "LIGHTS")
    rim = bpy.data.objects.new("Rim", bpy.data.lights.new("Rim", "AREA"))
    rim.data.energy = 40.0
    rim.data.size = 0.6
    rim.location = (-0.85, 0.85, 0.22)  # low, so glossy top faces do not mirror it
    look_at(rim, (0, 0, 0))
    B.link_to_collection(rim, "LIGHTS")

    def make_tile_cube():
        mesh = bpy.data.meshes.new("TileCube")
        import bmesh
        bm = bmesh.new()
        bm.loops.layers.uv.new("UVMap")  # create_cube(calc_uvs=True) fills an existing layer
        bmesh.ops.create_cube(bm, size=0.3, calc_uvs=True)
        bm.to_mesh(mesh)
        bm.free()
        obj = bpy.data.objects.new("TileCube", mesh)
        B.link_to_collection(obj, "HERO")
        bev = obj.modifiers.new("Bevel", "BEVEL")
        bev.width = 0.012
        bev.segments = 4
        bev.limit_method = "ANGLE"
        B.set_smooth_shading(obj, auto_smooth_angle_deg=30.0)
        return obj

    cube = make_tile_cube()
    check("proof cube has a UV map", len(cube.data.uv_layers) >= 1, str([u.name for u in cube.data.uv_layers]))

    # ------------------------------------------------------------------ 3
    print("== 3. add_mapping_coords")
    m0 = bpy.data.materials.new("T_coords")
    tc, mp, vec = T.add_mapping_coords(m0, "OBJECT", scale_m=0.1, rotation_deg=(0.0, 0.0, 90.0))
    check("returns (TexCoord, Mapping, Vector socket)",
          tc.bl_idname == "ShaderNodeTexCoord" and mp.bl_idname == "ShaderNodeMapping"
          and vec == mp.outputs["Vector"])
    check("metre scale = 1/scale_m", tuple(round(x, 6) for x in mp.inputs["Scale"].default_value) == (10.0, 10.0, 10.0))
    check("rotation in degrees -> radians", abs(mp.inputs["Rotation"].default_value[2] - math.pi / 2) < 1e-6)
    check("OBJECT output wired", tc.outputs["Object"].is_linked and mp.inputs["Vector"].is_linked)
    check("auto layout: coords left of mapping", tc.location.x < mp.location.x)
    tc2, mp2, _ = T.add_mapping_coords(m0, "UV", scale_xyz=(8.0, 4.0, 1.0))
    check("UV + explicit scale_xyz", tc2.outputs["UV"].is_linked and tuple(mp2.inputs["Scale"].default_value) == (8.0, 4.0, 1.0))
    tc3, _, _ = T.add_mapping_coords(m0, "GENERATED", scale_m=0.5)
    check("GENERATED coords", tc3.outputs["Generated"].is_linked)
    check("bad coord_type raises ValueError", raises(ValueError, T.add_mapping_coords, m0, "CAMERA") is not None)
    check("scale_m <= 0 raises ValueError", raises(ValueError, T.add_mapping_coords, m0, "OBJECT", 0.0) is not None)

    # ------------------------------------------------------------------ 4
    print("== 4. build_pbr_pattern: all 11 patterns (graph checks)")

    def audit_tree(name, mat):
        tree = mat.node_tree
        legacy = [n.bl_idname for n in tree.nodes if n.bl_idname in LEGACY]
        bad_links = [f"{l.from_node.name}.{l.from_socket.identifier}->{l.to_node.name}.{l.to_socket.identifier}"
                     for l in tree.links
                     if not l.is_valid or l.is_muted or not T._available(l.to_socket)
                     or not T._available(l.from_socket)]
        mix_default = [n.name for n in tree.nodes if n.bl_idname == "ShaderNodeMix"
                       and not C.mix_socket(n, "Factor").is_linked
                       and abs(C.mix_socket(n, "Factor").default_value - 1.0) < 1e-9]
        locs = [tuple(round(c, 1) for c in n.location) for n in tree.nodes]
        dangling = [n.name for n in tree.nodes if n.bl_idname != "ShaderNodeOutputMaterial"
                    and not any(o.is_linked for o in n.outputs)]
        check(f"{name}: no legacy nodes", not legacy, str(legacy))
        check(f"{name}: all links valid & on available sockets", not bad_links, str(bad_links[:4]))
        check(f"{name}: every Mix has an explicit Factor", not mix_default, str(mix_default))
        check(f"{name}: auto layout gives unique node positions", len(set(locs)) == len(locs))
        check(f"{name}: no dangling nodes", not dangling, str(dangling))

    built = {}
    for name in T.PATTERN_NAMES:
        mat = bpy.data.materials.new(f"T_{name}")
        res = T.build_pbr_pattern(mat, name, **TILE_PARAMS.get(name, {}))
        built[name] = (mat, res)
        bsdf = res["bsdf"]
        tree = mat.node_tree
        out = next(n for n in tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial")
        check(f"{name}: BSDF -> Output", out.inputs["Surface"].is_linked
              and out.inputs["Surface"].links[0].from_node == bsdf)
        rs = bsdf.inputs["Roughness"]
        check(f"{name}: Roughness is textured (never flat)", rs.is_linked and has_texture(upstream(rs)))
        ns = bsdf.inputs["Normal"]
        bump_nodes = [n for n in upstream(ns) if n.bl_idname == "ShaderNodeBump"]
        check(f"{name}: Normal <- textured Bump",
              ns.is_linked and bump_nodes and all(b.inputs["Height"].is_linked for b in bump_nodes)
              and has_texture(upstream(ns)), f"{len(bump_nodes)} bumps")
        if name != "frosted_glass":
            check(f"{name}: Base Color is textured", bsdf.inputs["Base Color"].is_linked
                  and has_texture(upstream(bsdf.inputs["Base Color"])))
        check(f"{name}: result dict", {"roughness", "normal", "masks", "vector", "params"} <= set(res)
              and res["roughness"] is not None and res["pattern"] == name)
        audit_tree(name, mat)
        n_nodes = len(tree.nodes)
        T.build_pbr_pattern(mat, name, **TILE_PARAMS.get(name, {}))
        check(f"{name}: rebuild is idempotent", len(mat.node_tree.nodes) == n_nodes,
              f"{n_nodes} nodes")
        built[name] = (mat, {**res, "bsdf": next(n for n in mat.node_tree.nodes
                                                 if n.bl_idname == "ShaderNodeBsdfPrincipled")})

    def bsdf_of(name):
        return built[name][1]["bsdf"]

    b = bsdf_of("brushed_metal")
    check("brushed_metal: anisotropic + tangent + metallic",
          b.inputs["Anisotropic"].default_value > 0.5 and b.inputs["Tangent"].is_linked
          and b.inputs["Metallic"].default_value == 1.0)
    check("brushed_metal: Gabor micro-grooves", any(n.bl_idname == "ShaderNodeTexGabor"
                                                    for n in built["brushed_metal"][0].node_tree.nodes))
    b = bsdf_of("ceramic_glaze")
    check("ceramic_glaze: coat + orange-peel coat normal",
          b.inputs["Coat Weight"].default_value == 1.0 and b.inputs["Coat Normal"].is_linked
          and b.inputs["Coat Roughness"].is_linked)
    stone_nodes = built["weathered_stone"][0].node_tree.nodes
    check("weathered_stone: ridged cracks + voronoi pits + AO cavity",
          any(n.bl_idname == "ShaderNodeTexNoise" and n.noise_type == "RIDGED_MULTIFRACTAL" for n in stone_nodes)
          and any(n.bl_idname == "ShaderNodeTexVoronoi" for n in stone_nodes)
          and any(n.bl_idname == "ShaderNodeAmbientOcclusion" for n in stone_nodes))
    check("concrete: seam + tie-hole masks", {"seam", "tie_holes", "pits", "cavity"} <= set(built["concrete"][1]["masks"]))
    wave = next(n for n in built["wood_grain"][0].node_tree.nodes if n.bl_idname == "ShaderNodeTexWave")
    period_mm = 1000 * math.pi / (10 * wave.inputs["Scale"].default_value)
    check("wood_grain: ring period calibrated 3-10 mm", 3.0 <= period_mm <= 10.0 and wave.wave_type == "RINGS",
          f"{period_mm:.2f} mm")
    b = bsdf_of("woven_fabric")
    check("woven_fabric: Charlie sheen", b.inputs["Sheen Weight"].default_value >= 0.5)
    b = bsdf_of("wet_surface")
    check("wet_surface: puddle-driven coat", b.inputs["Coat Weight"].is_linked)
    b = bsdf_of("frosted_glass")
    check("frosted_glass: transmission dielectric", b.inputs["Transmission Weight"].default_value == 1.0
          and abs(b.inputs["IOR"].default_value - 1.5) < 1e-6)
    b = bsdf_of("obsidian_magma")
    vor_modes = {n.feature for n in built["obsidian_magma"][0].node_tree.nodes if n.bl_idname == "ShaderNodeTexVoronoi"}
    check("obsidian_magma: DISTANCE_TO_EDGE fissures drive emission (+ F1 conchoidal ripples)",
          vor_modes == {"DISTANCE_TO_EDGE", "F1"} and b.inputs["Emission Color"].is_linked
          and b.inputs["Emission Strength"].is_linked)
    # v1.1: domain-warped, jagged, branching fissures (v1 raw Voronoi read as soccer-ball cells).
    mag_tree = built["obsidian_magma"][0].node_tree
    vors = [n for n in mag_tree.nodes if n.bl_idname == "ShaderNodeTexVoronoi" and n.feature == "DISTANCE_TO_EDGE"]
    vmix = [n for n in mag_tree.nodes if n.bl_idname == "ShaderNodeMix" and n.data_type == "VECTOR"]
    warp_noise = [n for n in mag_tree.nodes if n.bl_idname == "ShaderNodeTexNoise"
                  and abs(n.inputs["Detail"].default_value - 6.0) < 1e-6
                  and abs(n.inputs["Roughness"].default_value - 0.65) < 1e-6]
    check("obsidian_magma: 2-layer fBm warp (detail 6, roughness 0.65) via a VECTOR Mix",
          len(warp_noise) >= 2 and len(vmix) == 1
          and {n.name for n in warp_noise} <= {u.name for u in upstream(C.mix_socket(vmix[0], "A"))}
          | {u.name for u in upstream(C.mix_socket(vmix[0], "B"))}
          and all(any(u.bl_idname == "ShaderNodeMix" and u.data_type == "VECTOR" for u in upstream(v.inputs["Vector"]))
                  for v in vors), f"{len(warp_noise)} warp noises, {len(vmix)} vector mixes")
    check("obsidian_magma: coarse fissures + finer hairline lattice", len(vors) == 2
          and len({round(v.inputs["Scale"].default_value, 4) for v in vors}) == 2)
    ramp = next(n for n in mag_tree.nodes if n.bl_idname == "ShaderNodeValToRGB")
    els = [tuple(round(c, 3) for c in e.color[:3]) for e in ramp.color_ramp.elements]
    check("v3.0 obsidian_magma: dark crimson -> deep red -> molten orange ramp, AgX-safe peak "
          "(top stop R <= 0.5, G <= 0.2 R, no pale stop)",
          els == [tuple(round(c, 3) for c in col) for _p, col in T._MAGMA_RAMP] and els[-1][0] <= 0.5
          and els[-1][1] <= 0.2 * els[-1][0] and all(c[2] <= 0.02 * max(c[0], 1e-6) + 1e-3 for c in els)
          and els[0][0] < els[1][0] < els[2][0], str(els))
    mp_ = T.pattern_params("obsidian_magma")
    check("v3.0 obsidian_magma: #050507 glass (0.0015, 0.0015, 0.0021), coat 0.9 @ 0.02, emission 3.5",
          mp_["emission_strength"] == 3.5 and mp_["base_color"] == (0.0015, 0.0015, 0.0021)
          and abs(b.inputs["IOR"].default_value - 1.52) < 1e-6 and abs(b.inputs["Coat Weight"].default_value - 0.9) < 1e-6
          and abs(b.inputs["Coat Roughness"].default_value - 0.02) < 1e-6)
    check("v3.0 obsidian_magma: sparse bold tectonic network (0.18 m plates, crisp 0.05 fissures, "
          "plates roughness 0.04-0.09)",
          mp_["crack_scale_m"] == 0.18 and mp_["crack_width"] == 0.05
          and tuple(mp_["obsidian_roughness"]) == (0.04, 0.09), str(mp_))
    cw_src = b.inputs["Coat Weight"].links[0].from_node if b.inputs["Coat Weight"].is_linked else None
    sp_src = b.inputs["Specular IOR Level"].links[0].from_node if b.inputs["Specular IOR Level"].is_linked else None
    check("v3.0 obsidian_magma: glass coat + full specular on plates only (cracks: coat 0, dull crust)",
          cw_src is not None and cw_src.bl_idname == "ShaderNodeMix"
          and abs(C.mix_socket(cw_src, "A").default_value - 0.9) < 1e-6 and C.mix_socket(cw_src, "B").default_value == 0.0
          and sp_src is not None and C.mix_socket(sp_src, "B").default_value < 0.1)
    vbump = [n for n in mag_tree.nodes if n.bl_idname == "ShaderNodeBump" and n.inputs["Strength"].default_value >= 0.5]
    check("v3.0 obsidian_magma: concave fracture valley bump (negative height, strength >= 0.5, filtered)",
          len(vbump) == 1 and vbump[0].inputs["Height"].is_linked
          and vbump[0].inputs["Height"].links[0].from_node.operation == "SUBTRACT"
          and vbump[0].inputs["Filter Width"].default_value >= 1.0)
    # strength= alias (v2.0 silently needed emission_strength=).
    def magma_gain(mat):
        es_ = B.get_bsdf(mat).inputs["Emission Strength"].links[0].from_node
        return es_.inputs[1].default_value if es_.bl_idname == "ShaderNodeMath" else None
    m_al = bpy.data.materials.new("T_magma_alias")
    T.build_pbr_pattern(m_al, "obsidian_magma", strength=5.0)
    g_build = magma_gain(m_al)
    T.obsidian_magma(m_al, strength=4.25)
    g_fn = magma_gain(m_al)
    T.obsidian_magma(m_al, emission_strength=2.0)
    g_canon = magma_gain(m_al)
    T.obsidian_magma(m_al)
    g_def = magma_gain(m_al)
    check("v3.0 obsidian_magma: strength= aliases emission_strength= (build_pbr_pattern + textures.obsidian_magma)",
          abs(g_build - 5.0) < 1e-6 and abs(g_fn - 4.25) < 1e-6 and abs(g_canon - 2.0) < 1e-6
          and abs(g_def - 3.5) < 1e-6, f"{g_build} {g_fn} {g_canon} {g_def}")
    check("obsidian_magma: conflicting strength / emission_strength -> ValueError",
          raises(ValueError, T.build_pbr_pattern, m_al, "obsidian_magma", strength=2.0, emission_strength=3.0)
          is not None)
    check("strength= stays unknown for other patterns (TypeError)",
          raises(TypeError, T.build_pbr_pattern, m_al, "concrete", strength=2.0) is not None)
    check("textures.obsidian_magma is a module helper, not a new B.* verb",
          "obsidian_magma" not in T.__all__ and not hasattr(B, "obsidian_magma"))
    vscales = sorted(v.inputs["Scale"].default_value for v in vors)
    # Fresh build: the masks in built[] point into a tree the idempotency rebuild has freed.
    hair_sock = T.build_pbr_pattern(bpy.data.materials.new("T_magma_struct"), "obsidian_magma")["masks"]["hairline"]
    hair_gain = [n for n in [hair_sock.node] + upstream(hair_sock.node.inputs[1])
                 if n.bl_idname == "ShaderNodeMath" and n.operation == "MULTIPLY"
                 and not n.inputs[1].is_linked and abs(n.inputs[1].default_value - 0.25) < 1e-6]
    check("v2.0 obsidian_magma: sparse secondary hairlines at 25% strength on a cs/2.2 lattice",
          T._HAIRLINE_STRENGTH == 0.25 and len(hair_gain) == 1 and abs(vscales[1] / vscales[0] - 2.2) < 1e-3,
          f"scales {vscales} gain nodes {len(hair_gain)}")
    an_tree = built["anodized_grain"][0].node_tree
    an_bump = [n for n in an_tree.nodes if n.bl_idname == "ShaderNodeBump"]
    ap = T.pattern_params("anodized_grain")
    check("anodized_grain: fine 0.35 mm bead, bump 0.012, satin roughness 0.28",
          ap["scale_m"] == 0.00035 and ap["bump_strength"] == 0.012 and ap["roughness"] == 0.28
          and len(an_bump) == 1 and abs(an_bump[0].inputs["Strength"].default_value - 0.012) < 1e-6)
    uv_tree = built["uv_dot_grid"][0].node_tree
    check("uv_dot_grid: UV-space coordinates",
          any(n.bl_idname == "ShaderNodeTexCoord" and n.outputs["UV"].is_linked for n in uv_tree.nodes))

    for axis in ("Y", "Z", "CIRCULAR"):
        mx = bpy.data.materials.new(f"T_brush_{axis}")
        r = T.build_pbr_pattern(mx, "brushed_metal", brush_axis=axis)
        check(f"brushed_metal brush_axis={axis}", r["bsdf"].inputs["Tangent"].is_linked)
        audit_tree(f"brushed_{axis}", mx)
    for shape in ("stripes", "checker"):
        mx = bpy.data.materials.new(f"T_uv_{shape}")
        T.build_pbr_pattern(mx, "uv_dot_grid", shape=shape)
        audit_tree(f"uv_dot_grid[{shape}]", mx)
    mx = bpy.data.materials.new("T_wood_coat")
    r = T.build_pbr_pattern(mx, "wood_grain", coat_weight=0.8, grain_axis="Z", coords="UV")
    check("wood_grain coat variant", r["bsdf"].inputs["Coat Roughness"].is_linked)
    check("unknown param -> TypeError", raises(TypeError, T.build_pbr_pattern, mx, "concrete", glossiness=1) is not None)
    check("unknown pattern -> ValueError", raises(ValueError, T.build_pbr_pattern, mx, "marble") is not None)
    check("bad roughness_range -> ValueError",
          raises(ValueError, T.build_pbr_pattern, mx, "concrete", roughness_range=(0.9, 0.2)) is not None)
    check("pattern_params", T.pattern_params("wet_surface")["wetness"] == 0.45
          and T.pattern_params("uv_dot_grid")["coords"] == "UV")
    check("build accepts a material name", T.build_pbr_pattern("T_by_name", "concrete")["material"].name == "T_by_name")

    # ------------------------------------------------------------------ 5
    print("== 5. edge wear + imperfections (graph checks)")
    m_wear = bpy.data.materials.new("T_edge_wear")
    wb = B.get_bsdf(m_wear)
    mask = T.add_edge_wear_mask(m_wear, strength=0.7)
    ups = [mask.node] + upstream(mask.node.inputs[0])
    check("wear mask = MapRange output", mask.node.bl_idname == "ShaderNodeMapRange" and mask.node.clamp)
    check("wear mask: Bevel curvature term", any(n.bl_idname == "ShaderNodeBevel" for n in ups))
    check("wear mask: AO inside term", any(n.bl_idname == "ShaderNodeAmbientOcclusion" and n.inside for n in ups))
    check("wear mask: noise breakup", any(n.bl_idname == "ShaderNodeTexNoise" for n in ups))
    t = m_wear.node_tree
    mixc = C.new_mix_node(t, data_type="RGBA", factor=0.0)
    t.links.new(mask, C.mix_socket(mixc, "Factor"))
    C.mix_socket(mixc, "A").default_value = C.parse_color("#8c1f12")
    C.mix_socket(mixc, "B").default_value = (0.56, 0.56, 0.57, 1.0)
    t.links.new(C.mix_socket(mixc, "Result"), wb.inputs["Base Color"])
    t.links.new(mask, wb.inputs["Metallic"])
    mixr = C.new_mix_node(t, data_type="FLOAT", factor=0.0)
    t.links.new(mask, C.mix_socket(mixr, "Factor"))
    C.mix_socket(mixr, "A").default_value = 0.42
    C.mix_socket(mixr, "B").default_value = 0.24
    t.links.new(C.mix_socket(mixr, "Result"), wb.inputs["Roughness"])
    T._auto_layout(t)  # hand-wired demo nodes: re-run the layout like a user would
    audit_tree("edge_wear demo", m_wear)
    w2, cav = T.add_edge_wear_mask(bpy.data.materials.new("T_wear_cav"), return_cavity=True)
    check("return_cavity -> (wear, cavity)", cav is not None and w2 is not None)

    m_imp = bpy.data.materials.new("T_imperfections")
    ib = B.get_bsdf(m_imp)
    tt = m_imp.node_tree
    src_noise = tt.nodes.new("ShaderNodeTexNoise")
    src_noise.name = "UserNoise"
    tint = C.new_mix_node(tt, data_type="RGBA", factor=0.0)
    tt.links.new(src_noise.outputs["Fac"], C.mix_socket(tint, "Factor"))
    C.mix_socket(tint, "A").default_value = C.parse_color("#a3241a")
    C.mix_socket(tint, "B").default_value = C.parse_color("#7a1810")
    tt.links.new(C.mix_socket(tint, "Result"), ib.inputs["Base Color"])
    user_bump = tt.nodes.new("ShaderNodeBump")
    user_bump.name = "UserBump"
    user_bump.inputs["Strength"].default_value = 0.1
    tt.links.new(src_noise.outputs["Fac"], user_bump.inputs["Height"])
    tt.links.new(user_bump.outputs["Normal"], ib.inputs["Normal"])
    ib.inputs["Roughness"].default_value = 0.4
    n_before = len(tt.nodes)
    noop = T.add_imperfections(m_imp)
    check("add_imperfections() with all zero is a no-op", len(tt.nodes) == n_before and noop["wear"] is None)
    imp = T.add_imperfections(m_imp, wear=0.6, smudge=0.8, dust=0.5, scale_m=0.1)
    check("imperfections: all three masks returned", all(imp[k] is not None for k in ("wear", "smudge", "dust")))
    check("imperfections: original Base Color link preserved",
          any(n.name == "UserNoise" for n in upstream(ib.inputs["Base Color"])))
    check("imperfections: original Normal link preserved (chained bump)",
          any(n.name == "UserBump" for n in upstream(ib.inputs["Normal"])))
    check("imperfections: roughness now textured", ib.inputs["Roughness"].is_linked
          and has_texture(upstream(ib.inputs["Roughness"])))
    check("imperfections: dust uses Geometry normal", any(n.bl_idname == "ShaderNodeNewGeometry"
                                                          for n in upstream(ib.inputs["Roughness"])))
    audit_tree("imperfections", m_imp)
    m_pbr_imp = bpy.data.materials.new("T_stone_plus_dust")
    sres = T.build_pbr_pattern(m_pbr_imp, "weathered_stone")
    orig_rough = sres["bsdf"].inputs["Roughness"].links[0].from_node.name
    orig_color = sres["bsdf"].inputs["Base Color"].links[0].from_node.name
    T.add_imperfections(m_pbr_imp, smudge=0.5, dust=0.7)
    pb = next(n for n in m_pbr_imp.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
    check("imperfections on a pattern keep the pattern's roughness + color graphs",
          any(n.name == orig_rough for n in upstream(pb.inputs["Roughness"]))
          and any(n.name == orig_color for n in upstream(pb.inputs["Base Color"])))
    audit_tree("stone+imperfections", m_pbr_imp)

    # ------------------------------------------------------------------ 6
    print("== 6. Cycles Metal proof renders")

    def set_material(obj, mat):
        obj.data.materials.clear()
        obj.data.materials.append(mat)

    def render_exr(path_base, png=True):
        r = sc.render
        r.image_settings.file_format = "OPEN_EXR"
        r.image_settings.color_mode = "RGBA"
        r.image_settings.color_depth = "32"
        r.filepath = path_base + ".exr"
        bpy.ops.render.render(write_still=True)
        exr = path_base + ".exr"
        img = bpy.data.images.load(exr, check_existing=False)
        w, h = img.size
        px = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        bpy.data.images.remove(img)
        arr = px.reshape(h, w, 4)[::-1]
        if png:
            r.image_settings.file_format = "PNG"
            r.image_settings.color_mode = "RGBA"
            r.image_settings.color_depth = "8"
            bpy.data.images["Render Result"].save_render(path_base + ".png", scene=sc)
        return arr

    def lum(a):
        return 0.2126 * a[..., 0] + 0.7152 * a[..., 1] + 0.0722 * a[..., 2]

    def probe(mat, sock, name, engine="CYCLES", res=80, full=False):
        """Render ``sock`` as unlit emission; return the probe values over interior object pixels
        (or the full top-down ``(H, W, 4)`` linear frame with ``full=True``)."""
        tree = mat.node_tree
        out = next(n for n in tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial" and n.is_active_output)
        surf = out.inputs["Surface"]
        prev = surf.links[0].from_socket if surf.is_linked else None
        em = tree.nodes.new("ShaderNodeEmission")
        em.inputs["Strength"].default_value = 1.0
        tree.links.new(sock, em.inputs["Color"])
        tree.links.new(em.outputs["Emission"], surf)
        saved = (sc.render.engine, sc.render.resolution_x, sc.render.resolution_y,
                 sc.cycles.samples, sc.cycles.use_denoising)
        try:
            if engine == "CYCLES":
                sc.cycles.samples = 8
                sc.cycles.use_denoising = False
            else:
                B.configure_render_engine(sc, engine="EEVEE", resolution=(res, res), samples=16,
                                          transparent=True)
            sc.render.resolution_x = sc.render.resolution_y = res
            arr = render_exr(os.path.join(OUT, f"probe_{name}"), png=False)
        finally:
            if engine != "CYCLES":
                B.configure_render_engine(sc, engine="CYCLES", resolution=(TILE, TILE), samples=24,
                                          transparent=True)
            sc.render.engine = saved[0]
            sc.render.resolution_x, sc.render.resolution_y = saved[1], saved[2]
            sc.cycles.samples, sc.cycles.use_denoising = saved[3], saved[4]
            tree.nodes.remove(em)
            if prev is not None:
                tree.links.new(prev, surf)
        check(f"probe {name}: finite", bool(np.isfinite(arr).all()))
        return arr if full else arr[..., 0][arr[..., 3] > 0.99]

    cases = [(n, built[n][0]) for n in T.PATTERN_NAMES]
    cases += [("edge_wear", m_wear), ("imperfections", m_imp)]
    tiles, labels = [], []
    t_render = time.time()
    for name, mat in cases:
        set_material(cube, mat)
        t1 = time.time()
        arr = render_exr(os.path.join(OUT, f"tile_{name}"))
        dt = time.time() - t1
        alpha = arr[..., 3]
        obj = arr[alpha > 0.99]
        L = lum(obj)
        check(f"render {name}: no NaN/Inf", bool(np.isfinite(arr).all()), f"{dt:.1f}s")
        check(f"render {name}: object coverage", obj.shape[0] > 0.15 * TILE * TILE, f"{obj.shape[0]} px")
        p95 = float(np.percentile(L, 95))
        check(f"render {name}: not black", float(L.mean()) > 0.01 and p95 > 0.03,
              f"mean {L.mean():.4f} p95 {p95:.4f}")
        check(f"render {name}: not flat", float(L.std()) > 0.004, f"std {L.std():.4f}")
        png = C.load_image_rgba_u8(os.path.join(OUT, f"tile_{name}.png")).astype(np.float32)
        a = png[..., 3:4] / 255.0
        bg = np.array([22, 22, 26], dtype=np.float32)
        comp = np.concatenate([png[..., :3] * a + bg * (1 - a), np.full(a.shape, 255.0)], axis=-1)
        tiles.append(comp.clip(0, 255).astype(np.uint8))
        labels.append(name.upper())
        if name == "obsidian_magma":
            # Lava pixels = top 3% Emission Strength (probe at the same framing), not specular glints.
            heat = probe(mat, bsdf_of(name).inputs["Emission Strength"].links[0].from_socket,
                         "obsidian_heat", res=TILE, full=True)
            inside = (alpha > 0.99) & (heat[..., 3] > 0.99)
            hot = heat[..., 0] * inside
            sel = inside & (hot >= np.percentile(hot[inside], 97))
            rgb = png[..., :3][sel].mean(axis=0)
            check("obsidian_magma: AgX keeps lava orange-red (not clipped white)",
                  rgb[0] > 1.4 * rgb[1] and rgb[1] >= rgb[2] and rgb[1] / max(rgb[0], 1) < 0.75 and rgb[0] > 120,
                  f"hot sRGB {rgb.round(1).tolist()}")
            check("v3.0 obsidian_magma: hottest cores molten orange-red, never pale yellow-white "
                  "(G/R < 0.62, B < 0.45 R)",
                  rgb[1] / max(rgb[0], 1) < 0.62 and rgb[2] < 0.45 * rgb[0], f"hot sRGB {rgb.round(1).tolist()}")
            plates = inside & (hot <= 0.05)
            dark = np.median(png[..., :3][plates], axis=0)
            check("obsidian_magma: plates stay black glass", dark.mean() < 70, f"plate sRGB {dark.round(1).tolist()}")
    print(f"  beauty renders: {time.time() - t_render:.1f}s")

    print("== 7. roughness probes (Cycles emission of the Roughness driver)")
    for name in T.PATTERN_NAMES:
        mat = built[name][0]
        bsdf = bsdf_of(name)
        set_material(cube, mat)
        vals = probe(mat, bsdf.inputs["Roughness"].links[0].from_socket, f"rough_{name}")
        lo, hi = float(np.percentile(vals, 1)), float(np.percentile(vals, 99))
        check(f"{name}: roughness varies over the surface", float(vals.std()) > 0.004 and 0.0 <= lo and hi <= 1.0,
              f"p1 {lo:.3f} p99 {hi:.3f} std {vals.std():.4f}")
        if name == "wet_surface":
            check("wet_surface: mirror puddles AND matte damp stone",
                  float(vals.min()) <= 0.06 and float(vals.max()) >= 0.82,
                  f"min {vals.min():.3f} max {vals.max():.3f}")
        if name == "obsidian_magma":
            check("v3.0 obsidian_magma: glossy glass floor (roughness p5 0.04-0.07)",
                  0.039 <= float(np.percentile(vals, 5)) <= 0.07, f"p5 {np.percentile(vals, 5):.3f}")
        if name == "anodized_grain":
            check("anodized_grain: smooth satin band (roughness p1..p99 inside 0.24-0.33)",
                  lo >= 0.239 and hi <= 0.331 and hi - lo < 0.09, f"p1 {lo:.3f} p99 {hi:.3f}")

    print("== 8. edge wear in Cycles AND EEVEE, dust on up-facing surfaces")
    m_mask = bpy.data.materials.new("T_wear_probe")
    wm = T.add_edge_wear_mask(m_mask, strength=0.7)
    set_material(cube, m_mask)
    for engine in ("CYCLES", "EEVEE"):
        vals = probe(m_mask, wm, f"wear_{engine}", engine=engine, res=128)
        p50, p99 = float(np.percentile(vals, 50)), float(np.percentile(vals, 99))
        check(f"wear mask {engine}: chips on edges, clean faces", p99 > 0.3 and p50 < 0.2,
              f"p50 {p50:.3f} p99 {p99:.3f} max {vals.max():.3f}")
    plane_mesh = bpy.data.meshes.new("DustPlane")
    plane_mesh.from_pydata([(-0.15, -0.15, 0), (0.15, -0.15, 0), (0.15, 0.15, 0), (-0.15, 0.15, 0)], [], [(0, 1, 2, 3)])
    plane = bpy.data.objects.new("DustPlane", plane_mesh)
    B.link_to_collection(plane, "HERO")
    cube.hide_render = True
    m_dust = bpy.data.materials.new("T_dust")
    B.get_bsdf(m_dust)
    dres = T.add_imperfections(m_dust, dust=1.0, scale_m=0.05)
    set_material(plane, m_dust)
    up_vals = probe(m_dust, dres["dust"], "dust_up")
    plane.rotation_euler = (math.radians(90), 0, 0)  # faces -Y, toward the camera side
    side_vals = probe(m_dust, dres["dust"], "dust_side")
    check("dust settles on up-facing surfaces", float(up_vals.mean()) > 0.15, f"up mean {up_vals.mean():.3f}")
    check("dust absent on vertical surfaces", float(side_vals.mean()) < 0.02 and side_vals.size > 500,
          f"side mean {side_vals.mean():.4f} ({side_vals.size} px)")
    cube.hide_render = False

    print("== 8b. v3.0: sparse bold obsidian_magma fissures, clean metallic wear / smudge")
    # Default (real-world) obsidian_magma on a 1.5 m plane: big unbroken jet-black plates,
    # sparse bold primary fissures, dim hairlines (v2.0 read as pale webby veins).
    plane.rotation_euler = (0.0, 0.0, 0.0)
    plane.scale = (5.0, 5.0, 1.0)
    plane.hide_render = False
    cube.hide_render = True
    m_mag = bpy.data.materials.new("T_magma_v2")
    mres = T.build_pbr_pattern(m_mag, "obsidian_magma")
    set_material(plane, m_mag)
    crack_v = probe(m_mag, mres["masks"]["crack"], "magma_crack", res=160)
    hair_v = probe(m_mag, mres["masks"]["hairline"], "magma_hair", res=160)
    heat_v = probe(m_mag, mres["masks"]["heat"], "magma_heat", res=160)
    rough_v = probe(m_mag, mres["roughness"], "magma_rough", res=160)
    plate_rough = rough_v[heat_v < 0.02]
    check("v3.0 obsidian_magma: unbroken plates are glossy glass (roughness p1..p99 inside 0.04-0.09)",
          0.039 <= float(np.percentile(plate_rough, 1)) and float(np.percentile(plate_rough, 99)) <= 0.092,
          f"p1 {np.percentile(plate_rough, 1):.3f} p99 {np.percentile(plate_rough, 99):.3f}")
    prim = float((crack_v > 0.5).mean())
    plates = float((heat_v < 0.02).mean())
    hair_cov = float((hair_v > 0.05).mean())
    print(f"     magma v3: primary fissures {prim * 100:.1f}%  plates {plates * 100:.1f}%  "
          f"hairline cover {hair_cov * 100:.1f}%  hairline max {hair_v.max():.3f}")
    check("v3.0 obsidian_magma: 75-85% of the surface is unbroken jet-black glass", 0.75 <= plates <= 0.85,
          f"{plates:.3f}")
    check("v3.0 obsidian_magma: bold but sparse primary fissures (5-20% coverage)", 0.05 <= prim <= 0.20,
          f"{prim:.3f}")
    check("v2.0 obsidian_magma: hairlines dim (<= 25%) and sparse (< 6% coverage)",
          float(hair_v.max()) <= 0.25 + 1e-3 and hair_cov < 0.06, f"max {hair_v.max():.3f} cover {hair_cov:.3f}")
    plane.scale = (1.0, 1.0, 1.0)
    plane.hide_render = True
    cube.hide_render = False

    # Metallic add_imperfections: smooth bevel polish + gentle roughness smudge, never blotches.
    m_clean = bpy.data.materials.new("T_anod_clean")
    T.build_pbr_pattern(m_clean, "anodized_grain", base_color=(0.36, 0.39, 0.43))
    m_worn = bpy.data.materials.new("T_anod_worn")
    T.build_pbr_pattern(m_worn, "anodized_grain", base_color=(0.36, 0.39, 0.43))
    wbsdf = B.get_bsdf(m_worn)
    wbsdf.inputs["Specular Tint"].default_value = (0.91, 0.936, 0.959, 1.0)
    n_bump = sum(n.bl_idname == "ShaderNodeBump" for n in m_worn.node_tree.nodes)
    mw = T.add_imperfections(m_worn, wear=0.12, smudge=0.1, scale_m=0.05)
    wt = m_worn.node_tree
    check("v2.0 metallic wear: smooth Bevel polish mask (no chip noise, no AO-inside thin-plate misfire)",
          not any(n.bl_idname in ("ShaderNodeTexNoise", "ShaderNodeAmbientOcclusion")
                  for n in [mw["wear"].node] + upstream(mw["wear"].node.inputs[0]))
          and any(n.bl_idname == "ShaderNodeBevel" for n in upstream(mw["wear"].node.inputs[0])))
    check("v2.0 metallic wear: no SCREEN-white blend, no wear bump",
          not any(n.bl_idname == "ShaderNodeMix" and n.blend_type == "SCREEN" for n in wt.nodes)
          and sum(n.bl_idname == "ShaderNodeBump" for n in wt.nodes) == n_bump)
    smudge_noise = [n for n in upstream(mw["smudge"].node.inputs[0]) + upstream(mw["smudge"].node.inputs[2])
                    if n.bl_idname == "ShaderNodeTexNoise"] if mw["smudge"].node.bl_idname == "ShaderNodeMath" else []
    check("v2.0 metallic smudge: smooth multi-scale noise >= 8 cm (no 3 cm blotches)",
          len(smudge_noise) == 2 and all(1.0 / n.inputs["Scale"].default_value >= 0.08 - 1e-6
                                         and n.inputs["Detail"].default_value <= 1.0 for n in smudge_noise),
          str([round(1.0 / n.inputs["Scale"].default_value, 3) for n in smudge_noise]))
    audit_tree("metallic imperfections", m_worn)
    set_material(cube, m_clean)
    r_clean = probe(m_clean, B.get_bsdf(m_clean).inputs["Roughness"].links[0].from_socket, "anod_rough_clean",
                    full=True)
    c_clean = probe(m_clean, B.get_bsdf(m_clean).inputs["Base Color"].links[0].from_socket, "anod_col_clean",
                    full=True)
    set_material(cube, m_worn)
    r_worn = probe(m_worn, wbsdf.inputs["Roughness"].links[0].from_socket, "anod_rough_worn", full=True)
    c_worn = probe(m_worn, wbsdf.inputs["Base Color"].links[0].from_socket, "anod_col_worn", full=True)
    wmask = probe(m_worn, mw["wear"], "anod_wear_mask", full=True)
    inside = ((c_clean[..., 3] > 0.99) & (c_worn[..., 3] > 0.99) & (r_clean[..., 3] > 0.99)
              & (r_worn[..., 3] > 0.99) & (wmask[..., 3] > 0.99))
    dr = (r_worn[..., 0] - r_clean[..., 0])[inside]
    dc = (c_worn[..., :3] - c_clean[..., :3])[inside]
    faces = inside & (wmask[..., 0] < 0.005)
    print(f"     metallic imperf: d_rough {dr.min():+.4f}..{dr.max():+.4f}  d_col {dc.min():+.4f}..{dc.max():+.4f} "
          f"face d_col max {np.abs((c_worn[..., :3] - c_clean[..., :3])[faces]).max():.4f}  "
          f"wear p50 {np.percentile(wmask[..., 0][inside], 50):.3f} p99 {np.percentile(wmask[..., 0][inside], 99):.3f}")
    check("v2.0 metallic smudge/wear: roughness moves gently (+/-0.05 * smudge, polish <= -0.04)",
          float(dr.max()) <= 0.05 * 0.1 + 1e-3 and float(dr.min()) >= -(0.05 * 0.1 + 0.04) - 1e-3,
          f"{dr.min():+.4f}..{dr.max():+.4f}")
    check("v2.0 metallic wear: only brightens toward bare metal (never darker / browner)",
          float(dc.min()) >= -1e-3 and float(dc.max()) <= 0.45 * 0.95, f"{dc.min():+.4f}..{dc.max():+.4f}")
    check("v2.0 metallic wear: flat faces untouched, beveled edges polished (smooth mask)",
          float(np.abs((c_worn[..., :3] - c_clean[..., :3])[faces]).max()) < 2e-3 and faces.sum() > 0.5 * inside.sum()
          and float(np.percentile(wmask[..., 0][inside], 99)) > 0.02,
          f"faces {faces.sum()}/{inside.sum()} px")
    set_material(cube, built["brushed_metal"][0])

    print("== 9. proof strip")
    token = B.generate_view_token()
    strip = B.compose_grid(tiles, cols=7, labels=labels, token=token,
                           header=f"BLENDUH TEXTURES 5.3.1 CYCLES METAL {len(tiles)} TILES")
    strip_path = B.save_rgba_u8_png(strip, os.path.join(OUT, "textures_proof_strip.png"))
    check("proof strip written", os.path.isfile(strip_path) and os.path.getsize(strip_path) > 10000, strip_path)

    check("zero warnings of any kind", not caught, "; ".join(f"{w.category.__name__}: {w.message}" for w in caught[:3]))

passed = sum(1 for _, ok, _ in RESULTS if ok)
print(f"\nBLENDUH TEXTURES LIVE: {passed}/{len(RESULTS)} checks PASS in {time.time() - T0:.1f}s "
      f"(Blender {bpy.app.version_string})")
print(f"proof strip: {os.path.join(OUT, 'textures_proof_strip.png')}")
