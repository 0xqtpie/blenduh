"""Live Blender 5.3.1 verification for blenduh._compat.

Run:
  /Applications/Blender.app/Contents/MacOS/blender --background --factory-startup \
      --python-exit-code 3 --python tests/verify_compat_live.py -- [out_dir]

Every DeprecationWarning is promoted to an error, and any other warning is recorded and
fails the run. Exits non-zero (3) on the first failed check.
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
OUT = os.path.abspath(argv[0]) if argv else tempfile.mkdtemp(prefix="blenduh_verify_")
os.makedirs(OUT, exist_ok=True)

import bpy  # noqa: E402
import numpy as np  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
    if not cond:
        raise AssertionError(f"{name} {detail}")


def raises(exc, fn, *a, **k):
    try:
        fn(*a, **k)
    except exc as e:
        return str(e)
    return None


with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    warnings.simplefilter("error", DeprecationWarning)

    import blenduh as B
    from blenduh import _compat as C

    print("== 1. version")
    v = B.check_blender_version()
    check("blender_version >= 5.0", v >= (5, 0, 0), str(v))
    real = C.blender_version
    C.blender_version = lambda: (4, 5, 3)
    msg = raises(RuntimeError, B.check_blender_version)
    C.blender_version = real
    check("check_blender_version raises below 5.0", msg and "requires Blender >= 5.0.0" in msg)

    print("== 2. scene & collections")
    info = B.new_scene(engine="CYCLES", seed=7)
    check("factory cube/camera/light wiped", len(bpy.data.objects) == 0 and len(bpy.data.meshes) == 0)
    check("standard collections", all(n in bpy.context.scene.collection.children for n in B.STANDARD_COLLECTIONS))
    sc = bpy.context.scene
    check("metric units", sc.unit_settings.system == "METRIC" and sc.unit_settings.scale_length == 1.0)
    check("fps/frames", sc.render.fps == 24 and (sc.frame_start, sc.frame_end) == (1, 120))
    import random
    r1 = random.random()
    B.new_scene(engine="CYCLES", seed=7)
    check("random.seed(seed) deterministic", random.random() == r1)
    check("rerun new_scene: no .001 collections", sorted(c.name for c in bpy.data.collections) == sorted(B.STANDARD_COLLECTIONS),
          str([c.name for c in bpy.data.collections]))
    rnd = info["render"]
    check("cycles GPU backend", rnd["device"] == "GPU" and sc.cycles.device == "GPU", f"{rnd['backend']} {rnd['devices']}")
    check("cycles denoise/light tree/adaptive", sc.cycles.use_denoising and sc.cycles.denoiser == "OPENIMAGEDENOISE"
          and sc.cycles.denoising_use_gpu and sc.cycles.use_light_tree and sc.cycles.use_adaptive_sampling)
    check("cycles bounces + clamp", (sc.cycles.max_bounces, sc.cycles.diffuse_bounces, sc.cycles.glossy_bounces,
          sc.cycles.transmission_bounces, sc.cycles.volume_bounces, sc.cycles.transparent_max_bounces,
          sc.cycles.sample_clamp_indirect) == (8, 4, 4, 8, 2, 8, 10.0))
    check("review tier", (sc.render.resolution_x, sc.render.resolution_y, sc.cycles.samples) == (960, 540, 48))
    check("AgX look", (sc.view_settings.view_transform, sc.view_settings.look) == ("AgX", "AgX - Medium High Contrast"))

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0.5))
    cube = bpy.context.active_object
    cube.name = "Body"
    B.link_to_collection(cube, "HERO")
    check("link_to_collection exclusive", [c.name for c in cube.users_collection] == ["HERO"])
    bpy.ops.mesh.primitive_plane_add(size=4)
    ground = bpy.context.active_object
    ground.name = "Backdrop"
    B.link_to_collection(ground, "SET")
    cam_data = bpy.data.cameras.new("Cam")
    cam = bpy.data.objects.new("Cam", cam_data)
    B.link_to_collection(cam, "CAMERAS")
    sc.camera = cam
    cam.location = (3.2, -3.2, 2.4)
    cam.rotation_euler = (math.radians(65), 0, math.radians(45))
    light_data = bpy.data.lights.new("Key", "AREA")
    light_data.energy = 400
    light_data.size = 2.0
    light = bpy.data.objects.new("Key", light_data)
    light.location = (2, -2, 3)
    light.rotation_euler = (math.radians(45), 0, math.radians(45))
    B.link_to_collection(light, "LIGHTS")
    check("hero_objects (HERO)", [o.name for o in B.hero_objects()] == ["Body"])
    hero = bpy.data.collections["HERO"]
    hero.objects.unlink(cube)
    sc.collection.objects.link(cube)
    check("hero_objects fallback excludes cam/light/backdrop", [o.name for o in B.hero_objects()] == ["Body"])
    B.link_to_collection(cube, "HERO")

    # remove_if_exists for every kind -> recreate same name without .001
    makers = {
        "MESH": lambda n: bpy.data.meshes.new(n),
        "MATERIAL": lambda n: bpy.data.materials.new(n),
        "LIGHT": lambda n: bpy.data.lights.new(n, "POINT"),
        "CAMERA": lambda n: bpy.data.cameras.new(n),
        "ACTION": lambda n: bpy.data.actions.new(n),
        "NODE_GROUP": lambda n: bpy.data.node_groups.new(n, "GeometryNodeTree"),
        "CURVE": lambda n: bpy.data.curves.new(n, "CURVE"),
        "ARMATURE": lambda n: bpy.data.armatures.new(n),
        "IMAGE": lambda n: bpy.data.images.new(n, 4, 4),
    }
    for kind, mk in makers.items():
        mk("Tmp_" + kind)
        check(f"remove_if_exists {kind}", B.remove_if_exists("Tmp_" + kind, kind) and mk("Tmp_" + kind).name == "Tmp_" + kind)
        B.remove_if_exists("Tmp_" + kind, kind)
    for _ in range(2):
        B.remove_if_exists("Knob", "OBJECT")
        me = bpy.data.meshes.new("Knob")
        ob = bpy.data.objects.new("Knob", me)
        B.link_to_collection(ob, "HERO")
    check("remove_if_exists OBJECT (+orphan data) rerun", ob.name == "Knob" and me.name == "Knob"
          and "Knob.001" not in bpy.data.objects and "Knob.001" not in bpy.data.meshes)
    check("remove_if_exists missing -> False", B.remove_if_exists("Nope", "OBJECT") is False)
    check("remove_if_exists bad kind", raises(ValueError, B.remove_if_exists, "x", "BOGUS") is not None)
    B.remove_if_exists("Knob", "OBJECT")

    print("== 3. render engine & color management")
    e = B.configure_render_engine(sc, engine="BLENDER_EEVEE", quality="draft")
    check("EEVEE draft", sc.render.engine == "BLENDER_EEVEE" and sc.eevee.taa_render_samples == 24
          and sc.eevee.use_raytracing and sc.eevee.use_shadows and e["resolution"] == (640, 360))
    B.configure_render_engine(sc, engine="BLENDER_EEVEE_NEXT", quality="final", transparent=True)
    check("EEVEE_NEXT alias + final + transparent", sc.render.engine == "BLENDER_EEVEE" and sc.render.resolution_x == 1920
          and sc.render.film_transparent and sc.render.image_settings.color_mode == "RGBA")
    c = B.configure_render_engine(sc, engine="CYCLES", device="CPU", quality="draft", resolution=(64, 36), samples=4)
    check("Cycles CPU forced + overrides", c["device"] == "CPU" and sc.cycles.device == "CPU"
          and (sc.render.resolution_x, sc.cycles.samples) == (64, 4) and not sc.cycles.denoising_use_gpu)
    check("bad quality raises", raises(ValueError, B.configure_render_engine, sc, quality="ultra") is not None)
    cm = B.configure_color_management(sc, look="Medium High Contrast", exposure=0.5)
    check("bare Filmic look -> AgX-prefixed", cm["look"] == "AgX - Medium High Contrast" and abs(cm["exposure"] - 0.5) < 1e-6)
    cm = B.configure_color_management(sc, view_transform="Standard", look="AgX - Punchy")
    check("non-AgX transform falls back to look None", cm["view_transform"] == "Standard" and cm["look"] == "None" and cm["look_fallback"])
    cm = B.configure_color_management(sc)
    check("default AgX MHC sRGB", cm["display_device"] == "sRGB" and cm["look"] == "AgX - Medium High Contrast")

    print("== 4. nodes / materials / compositor / geonodes / animation")
    mat = bpy.data.materials.new("BodyMat")
    tree = B.ensure_material_nodes(mat)
    check("ensure_material_nodes", tree is not None and tree == mat.node_tree)
    check("ensure_world_nodes", B.ensure_world_nodes(sc.world) is not None)
    check("ensure_light_nodes", B.ensure_light_nodes(light_data) is not None)
    bsdf = B.get_bsdf(mat)
    check("get_bsdf existing", bsdf.bl_idname == "ShaderNodeBsdfPrincipled")
    B.set_bsdf_input(bsdf, "Base Color", "#808080")
    check("set_bsdf_input hex -> linear", abs(bsdf.inputs["Base Color"].default_value[0] - 0.2158605) < 1e-5)
    B.set_bsdf_input(bsdf, "Roughness", 0.35)
    k = raises(KeyError, B.set_bsdf_input, bsdf, "Rougness", 0.3)
    check("set_bsdf_input typo -> KeyError lists names", k and "Roughness" in k)
    sv = raises(ValueError, B.set_bsdf_input, bsdf, "Subsurface IOR", 1.4)
    check("Subsurface IOR prerequisite ValueError", sv and "RANDOM_WALK_SKIN" in sv)
    bsdf.subsurface_method = "RANDOM_WALK_SKIN"
    s = B.set_bsdf_input(bsdf, "Subsurface IOR", 1.4)
    check("Subsurface IOR after RANDOM_WALK_SKIN", abs(s.default_value - 1.4) < 1e-6)
    cube.data.materials.append(mat)
    mat2 = bpy.data.materials.new("NoBsdf")
    t2 = mat2.node_tree
    t2.nodes.remove(t2.nodes["Principled BSDF"])
    b2 = B.get_bsdf(mat2)
    out2 = next(n for n in t2.nodes if n.bl_idname == "ShaderNodeOutputMaterial")
    check("get_bsdf creates + links", out2.inputs["Surface"].is_linked and out2.inputs["Surface"].links[0].from_node == b2)

    mix = B.new_mix_node(tree, data_type="RGBA", factor=0.25)
    check("new_mix_node explicit factor", abs(B.mix_socket(mix, "Factor_Float").default_value - 0.25) < 1e-6)
    check("mix_socket ids", [B.mix_socket(mix, r).identifier for r in ("A_Color", "B_Color", "Result_Color", "A", "Result")]
          == ["A_Color", "B_Color", "Result_Color", "A_Color", "Result_Color"])
    fmix = B.new_mix_node(tree, data_type="FLOAT", factor=0.5)
    check("mix_socket float roles", [B.mix_socket(fmix, r).identifier for r in ("A_Float", "B_Float", "Result_Float")]
          == ["A_Float", "B_Float", "Result_Float"])
    vmix = B.new_mix_node(tree, data_type="VECTOR", factor=0.5)
    check("mix_socket vector roles", [B.mix_socket(vmix, r).identifier for r in ("A_Vector", "B_Vector", "Result_Vector")]
          == ["A_Vector", "B_Vector", "Result_Vector"])
    check("socket_by_id bad id KeyError", raises(KeyError, B.socket_by_id, mix, "Nope") is not None)

    # Geometry Nodes input via mod.properties.inputs
    gn = bpy.data.node_groups.new("GN_Test", "GeometryNodeTree")
    gn.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    gn.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    s_scale = gn.interface.new_socket(name="Scale", in_out="INPUT", socket_type="NodeSocketFloat")
    s_col = gn.interface.new_socket(name="Tint", in_out="INPUT", socket_type="NodeSocketColor")
    gi, go = gn.nodes.new("NodeGroupInput"), gn.nodes.new("NodeGroupOutput")
    gn.links.new(gi.outputs["Geometry"], go.inputs["Geometry"])
    bpy.ops.mesh.primitive_cube_add(size=0.2, location=(3, 3, 0.1))
    gobj = bpy.context.active_object
    gobj.name = "GNHost"
    mod = gobj.modifiers.new("GN", "NODES")
    mod.node_group = gn
    B.set_gn_input(mod, "Scale", 2.5)
    B.set_gn_input(mod, "Tint", "#ff0000")
    check("set_gn_input float", abs(getattr(mod.properties.inputs, s_scale.identifier).value - 2.5) < 1e-6)
    check("set_gn_input color hex", abs(tuple(getattr(mod.properties.inputs, s_col.identifier).value)[0] - 1.0) < 1e-6)
    check("set_gn_input typo KeyError", raises(KeyError, B.set_gn_input, mod, "Scael", 1.0) is not None)
    bpy.data.objects.remove(gobj)

    # Compositor
    ctree, cin, cout = B.get_or_create_compositor_tree(sc, "BlenduhPost")
    ctree, cin, cout = B.get_or_create_compositor_tree(sc, "BlenduhPost")
    check("compositor idempotent (1 effect, no .001)", len(sc.compositor_effects) == 1
          and sc.compositor_effects[0].node_group == ctree and ctree.name == "BlenduhPost"
          and "BlenduhPost.001" not in bpy.data.node_groups)
    glare = ctree.nodes.new("CompositorNodeGlare")
    glare.inputs["Type"].default_value = "Bloom"
    glare.inputs["Threshold"].default_value = 1.0
    glare.inputs["Strength"].default_value = 0.1
    cb = ctree.nodes.new("CompositorNodeColorBalance")
    ids = [s.identifier for s in cb.inputs]
    check("socket_by_id ColorBalance", B.socket_by_id(cb, ids[0]).identifier == ids[0], str(ids[:6]))
    ctree.links.new(cin.outputs["Image"], glare.inputs["Image"])
    ctree.links.new(glare.outputs["Image"], cout.inputs["Image"])

    # Slotted actions
    chb = B.get_or_create_channelbag(cube)
    fc = chb.fcurves.new("location", index=2)
    fc.keyframe_points.insert(1, 0.5)
    fc.keyframe_points.insert(60, 1.5)
    chb2 = B.get_or_create_channelbag(cube)
    check("channelbag reused", len(chb2.fcurves) == 1 and cube.animation_data.action_slot is not None)
    sc.frame_set(60)
    check("slotted action animates", abs(cube.location.z - 1.5) < 1e-4, f"z={cube.location.z:.4f}")
    sc.frame_set(1)
    shared = B.get_or_create_channelbag(cam_data, action_name=cube.animation_data.action.name)
    fl = shared.fcurves.new("lens", index=0)
    fl.keyframe_points.insert(1, 35.0)
    fl.keyframe_points.insert(60, 85.0)
    act = cube.animation_data.action
    check("shared action, 2 slots, 1 layer/strip", len(act.slots) == 2 and len(act.layers) == 1
          and len(act.layers[0].strips) == 1 and cam_data.animation_data.action_slot.target_id_type == "CAMERA")
    sc.frame_set(60)
    check("camera data slot animates", abs(cam_data.lens - 85.0) < 1e-3)
    sc.frame_set(1)
    mchb = B.get_or_create_channelbag(mat.node_tree)
    check("node tree channelbag", mchb is not None and mat.node_tree.animation_data.action_slot.target_id_type == "NODETREE")
    # unkey camera lens/cube so renders below are deterministic
    cube.animation_data_clear()
    cube.location = (0, 0, 0.5)
    cam_data.animation_data_clear()
    cam_data.lens = 50.0
    mat.node_tree.animation_data_clear()

    # Shading / scale / bounds
    mod_b = cube.modifiers.new("Bevel", "BEVEL")
    mod_b.width = 0.05
    mod_b.segments = 3
    B.set_smooth_shading(cube, auto_smooth_angle_deg=30.0, weighted_normals=True)
    check("set_smooth_shading", any(m.type == "WEIGHTED_NORMAL" for m in cube.modifiers)
          and all(p.use_smooth for p in cube.data.polygons))
    B.set_smooth_shading(cube, auto_smooth_angle_deg=30.0, weighted_normals=True)
    check("set_smooth_shading idempotent modifier", sum(m.type == "WEIGHTED_NORMAL" for m in cube.modifiers) == 1)
    lo, hi = B.evaluated_world_bounds(cube)
    check("evaluated_world_bounds cube", (lo - type(lo)((-0.5, -0.5, 0.0))).length < 1e-4
          and (hi - type(hi)((0.5, 0.5, 1.0))).length < 1e-4, f"{tuple(lo)} {tuple(hi)}")
    lo2, hi2 = B.evaluated_world_bounds([cube, ground])
    check("evaluated_world_bounds multi", abs(lo2.x + 2.0) < 1e-4 and abs(hi2.z - 1.0) < 1e-4)
    emp = bpy.data.objects.new("Emp", None)
    sc.collection.objects.link(emp)
    emp.location = (5, 0, 0)
    elo, ehi = B.evaluated_world_bounds(emp)
    check("bounds fallback empty", abs(elo.x - 5) < 1e-6 and abs(ehi.x - 5) < 1e-6)
    bpy.data.objects.remove(emp)

    sme = bpy.data.meshes.new("Shared")
    sme.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    oa = bpy.data.objects.new("ScaledA", sme)
    ob2 = bpy.data.objects.new("ScaledB", sme)
    for o in (oa, ob2):
        sc.collection.objects.link(o)
    oa.scale = (2, 3, 1)
    oa.location = (1, 1, 0)
    B.apply_scale(oa)
    check("apply_scale scale->1, loc kept", tuple(oa.scale) == (1, 1, 1) and tuple(oa.location) == (1, 1, 0))
    check("apply_scale isolate_users", oa.data != ob2.data and tuple(ob2.data.vertices[1].co) == (1, 0, 0)
          and abs(oa.data.vertices[1].co.x - 2) < 1e-6 and abs(oa.data.vertices[2].co.y - 3) < 1e-6)
    for o in (oa, ob2):
        B.remove_if_exists(o.name, "OBJECT")

    print("== color")
    check("srgb_to_linear", abs(B.srgb_to_linear(0.5) - 0.2140411) < 1e-6 and B.srgb_to_linear(0.0) == 0.0)
    check("parse_color #fff", B.parse_color("#fff") == (1.0, 1.0, 1.0, 1.0))
    p = B.parse_color("#ff000080")
    check("parse_color #rrggbbaa", p[:3] == (1.0, 0.0, 0.0) and abs(p[3] - 128 / 255) < 1e-9)
    check("parse_color tuples", B.parse_color((0.1, 0.2, 0.3)) == (0.1, 0.2, 0.3, 1.0)
          and B.parse_color([0.1, 0.2, 0.3, 0.4]) == (0.1, 0.2, 0.3, 0.4))
    check("parse_color invalid", raises(ValueError, B.parse_color, "#12345") is not None)

    print("== 5. renders (Cycles GPU + EEVEE)")
    B.configure_color_management(sc)
    timings = {}
    for eng in ("CYCLES", "BLENDER_EEVEE"):
        r = B.configure_render_engine(sc, engine=eng, quality="draft", samples=16)
        sc.render.filepath = os.path.join(OUT, f"render_{eng.lower()}.png")
        t0 = time.time()
        bpy.ops.render.render(write_still=True)
        timings[eng] = (time.time() - t0, r["device"], r["backend"])
        arr = B.load_image_rgba_u8(sc.render.filepath)
        check(f"{eng} render ({r['device']}/{r['backend']})", arr.shape == (360, 640, 4) and arr[..., :3].std() > 3,
              f"{timings[eng][0]:.2f}s mean={arr[..., :3].mean():.1f}")
    # clay variant via material override
    clay = bpy.data.materials.new("Clay")
    B.set_bsdf_input(B.get_bsdf(clay), "Base Color", "#b8b8b8")
    sc.view_layers[0].material_override = clay
    sc.render.filepath = os.path.join(OUT, "render_clay.png")
    bpy.ops.render.render(write_still=True)
    sc.view_layers[0].material_override = None

    print("== verdicts & token")
    vg = B.make_verdict(fails=[{"code": "GEO_FLOATING", "object": "Knob.003", "value": 0.0041, "limit": 0.001,
                                "fix": "B.place(knob, on=body)"}])
    vm = B.make_verdict(warns=[{"code": "MAT_FLAT_ROUGHNESS", "object": "Body", "value": 0.5, "limit": "textured",
                                "fix": "Add wear/roughness variation"}])
    merged = B.merge_verdicts({"geometry": vg, "materials": vm, "uv": None})
    check("merge_verdicts", not merged["ok"] and len(merged["fails"]) == 1 and merged["warns"][0]["section"] == "materials"
          and set(merged["stats"]) == {"geometry", "materials"})
    token = B.generate_view_token()
    check("token alphabet", len(token) == 3 and all(ch in B.TOKEN_ALPHABET for ch in token) and not set(token) & set("0O1I5S2Z"))
    check("TOKEN_ALPHABET is the unambiguous 28-glyph set", B.TOKEN_ALPHABET == "ABCDEFGHJKLMNPQRTUVWXY346789"
          and len(set(B.TOKEN_ALPHABET)) == 28, B.TOKEN_ALPHABET)
    from blenduh import _compat as _C
    glyphs = {ch: _C._FONT[ch].ravel() for ch in B.TOKEN_ALPHABET}
    check("every token char has its own 5x7 glyph", all(ch in _C._FONT for ch in B.TOKEN_ALPHABET)
          and all(g.shape == (35,) and g.any() for g in glyphs.values()))
    dists = sorted((int(np.count_nonzero(glyphs[a] != glyphs[b])), a, b)
                   for i, a in enumerate(B.TOKEN_ALPHABET) for b in B.TOKEN_ALPHABET[i + 1:])
    check("token glyphs pairwise distinct (>= 3 px apart)", dists[0][0] >= 3, f"closest {dists[:3]}")
    many_tok = {B.generate_view_token(seed) for seed in range(400)}
    check("seeded tokens never use 0/O/1/I/5/S/2/Z", not set("".join(many_tok)) & set("0O1I5S2Z")
          and set("".join(many_tok)) <= set(B.TOKEN_ALPHABET))
    check("token seeded deterministic", B.generate_view_token(5) == B.generate_view_token(5))
    random.seed(1)
    a1 = B.generate_view_token()
    random.seed(1)
    check("unseeded token ignores random.seed", len({a1} | {B.generate_view_token() for _ in range(5)}) > 1)
    block = B.format_verdict_block("REVIEW", merged, sheet_path="out/pass1/sheet.png", token=token, out_dir="out/pass1")
    print(block)
    check("verdict block <= 15 lines, token hidden", len(block.splitlines()) <= 15 and token not in block)
    many = B.make_verdict(fails=[{"code": f"F{i}", "object": f"O{i}", "value": i, "limit": 0} for i in range(40)])
    big = B.format_verdict_block("REVIEW", many, sheet_path="s.png", token=token, out_dir="o")
    check("verdict block truncates 40 issues", len(big.splitlines()) <= 15 and "more (see report.json)" in big)
    check("verdict block OK", "OK" in B.format_verdict_block("DELIVER", B.make_verdict()))

    print("== canvas / PNG round-trip")
    sc.view_settings.look = "AgX - Punchy"  # make any double-transform obvious
    rng = np.random.default_rng(0)
    probe = rng.integers(0, 256, size=(37, 53, 4), dtype=np.uint8)
    probe[..., 3] = 255
    ppath = B.save_rgba_u8_png(probe, os.path.join(OUT, "roundtrip.png"))
    back = B.load_image_rgba_u8(ppath)
    check("PNG round-trip exact (RGB, opaque)", np.array_equal(back, probe),
          f"maxdiff={int(np.abs(back.astype(int) - probe.astype(int)).max())}")
    probe_a = rng.integers(0, 256, size=(16, 16, 4), dtype=np.uint8)
    back_a = B.load_image_rgba_u8(B.save_rgba_u8_png(probe_a, os.path.join(OUT, "roundtrip_alpha.png")))
    check("PNG round-trip exact (straight alpha)", np.array_equal(back_a, probe_a),
          f"maxdiff={int(np.abs(back_a.astype(int) - probe_a.astype(int)).max())}")
    rgb3 = rng.integers(0, 256, size=(9, 7, 3), dtype=np.uint8)
    back3 = B.load_image_rgba_u8(B.save_rgba_u8_png(rgb3, os.path.join(OUT, "rgb3.png")))
    check("PNG RGB input -> opaque RGBA", np.array_equal(back3[..., :3], rgb3) and (back3[..., 3] == 255).all())
    check("no temp images left", not any(i.name.startswith("_blenduh_tmp") for i in bpy.data.images)
          and not any(i.filepath and OUT in bpy.path.abspath(i.filepath) for i in bpy.data.images))

    flat = np.full((100, 200, 4), 128, np.uint8)
    flat[..., 3] = 255
    check("resize down constant", (B.resize_rgba_u8(flat, 67, 33) == flat[0, 0]).all())
    grad = np.zeros((2, 2, 4), np.uint8)
    grad[..., 3] = 255
    grad[:, 1, :3] = 200
    up = B.resize_rgba_u8(grad, 8, 8)
    check("resize up bilinear monotonic", up.shape == (8, 8, 4) and (np.diff(up[0, :, 0].astype(int)) >= 0).all()
          and up[0, 0, 0] == 0 and up[0, -1, 0] == 200)
    canvas = np.zeros((60, 400, 4), np.uint8)
    canvas[..., 3] = 255
    box = B.draw_text_u8(canvas, "ABCDEFGHIJKLMNOPQRSTUVWXYZ 0123456789 .,:-_/%()[]<>+!?#|=", 4, 4, scale=1)
    check("draw_text_u8 stamps pixels", (canvas[..., 0] == 255).sum() > 300 and box[2] > 300)
    B.draw_rect_u8(canvas, -10, -10, 30, 30, (255, 0, 0, 128))
    check("draw_rect_u8 clipped + blended", canvas[0, 0, 0] > 100 and canvas[0, 0, 1] < 255)

    tiles = [B.load_image_rgba_u8(os.path.join(OUT, f)) for f in ("render_cycles.png", "render_clay.png",
                                                                  "render_blender_eevee.png")]
    detail = tiles[0][90:270, 160:480]  # stand-in 100% crop
    sheet = B.compose_review_sheet(tiles[0], tiles[1], detail, tiles[2], token=token,
                                   verdict_summary="1 FAIL 1 WARN  GEO_FLOATING Knob.003")
    spath = B.save_rgba_u8_png(sheet, os.path.join(OUT, "review_sheet.png"))
    check("compose_review_sheet saved", sheet.shape[2] == 4 and np.array_equal(B.load_image_rgba_u8(spath), sheet),
          f"{sheet.shape[1]}x{sheet.shape[0]}")
    grid = B.compose_grid(tiles + [None], cols=2, labels=["CYCLES", "CLAY", "EEVEE", "EMPTY"], token=token,
                          header="BLENDUH COMPOSE_GRID TEST")
    gpath = B.save_rgba_u8_png(grid, os.path.join(OUT, "grid.png"))
    check("compose_grid saved", grid.shape[1] == 2 * 640 + 3 * 4 and grid.shape[0] > 2 * 360 + 3 * 4
          and np.array_equal(B.load_image_rgba_u8(gpath), grid), f"{grid.shape[1]}x{grid.shape[0]}")
    with open(os.path.join(OUT, "token.txt"), "w") as fh:
        fh.write(token)

    other = [w for w in caught]

print("== warnings")
for w in other:
    print("  WARNING:", w.category.__name__, w.message)
check("zero warnings recorded", len(other) == 0, f"{len(other)} warnings")
print(f"\nALL {len(RESULTS)} CHECKS PASSED  out={OUT}  timings={ {k: f'{v[0]:.2f}s {v[1]}/{v[2]}' for k, v in timings.items()} }")
