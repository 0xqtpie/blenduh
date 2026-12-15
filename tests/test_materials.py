"""Live Blender 5.3.1 verification for blenduh.materials (Tool 3).

Run:
  /Applications/Blender.app/Contents/MacOS/blender --background --factory-startup \
      --python-exit-code 3 --python tests/test_materials.py -- [out_dir]

Covers every OpenPBR preset, the lazy ``blenduh.textures`` integration (with a strict
SPEC-signature stand-in), all 7 lighting rigs (each rendered and measured), backdrops,
the compositor post stack (rendered through ``scene.compositor_effects``), both audits and
the shaderball calibration sheet. Every DeprecationWarning is an error and any other
warning fails the run. Exits non-zero (3) on the first failed check.
"""

import inspect
import math
import os
import sys
import tempfile
import time
import types
import warnings

warnings.simplefilter("error", DeprecationWarning)

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(os.path.dirname(HERE), "skills", "blender-production", "tools")
sys.path.insert(0, TOOLS)

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = os.path.abspath(argv[0]) if argv else tempfile.mkdtemp(prefix="blenduh_materials_")
os.makedirs(OUT, exist_ok=True)

import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Vector  # noqa: E402

RESULTS = []
T0 = time.time()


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


def lum(rgb):
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def uv_sphere(name, loc=(0, 0, 0.5), r=0.5, coll="HERO"):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=48, v_segments=24, radius=r)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    ob.location = loc
    B.link_to_collection(ob, coll)
    B.set_smooth_shading(ob)
    return ob


def cube(name, loc=(0, 0, 0.5), size=1.0, coll="HERO"):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=size)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    ob.location = loc
    B.link_to_collection(ob, coll)
    return ob


def plane(name, loc=(0, 0, 0.5), coll="HERO"):
    me = bpy.data.meshes.new(name)
    me.from_pydata([(-.5, -.5, 0), (.5, -.5, 0), (.5, .5, 0), (-.5, .5, 0)], [], [(0, 1, 2, 3)])
    me.update()
    ob = bpy.data.objects.new(name, me)
    ob.location = loc
    B.link_to_collection(ob, coll)
    return ob


def add_camera(target=(0, 0, 0.5), loc=(0, -4.0, 1.4), lens=50.0):
    sc = bpy.context.scene
    B.remove_if_exists("TestCam", "OBJECT")
    cam = bpy.data.objects.new("TestCam", bpy.data.cameras.new("TestCam"))
    B.link_to_collection(cam, "CAMERAS")
    cam.data.lens = lens
    cam.location = loc
    cam.rotation_euler = (Vector(target) - cam.location).to_track_quat("-Z", "Y").to_euler()
    sc.camera = cam
    return cam


def render_stats(path, res=(320, 180), samples=16):
    sc = bpy.context.scene
    B.configure_render_engine(sc, engine="CYCLES", quality="draft", resolution=res, samples=samples)
    sc.render.filepath = path
    bpy.ops.render.render(write_still=True)
    img = B.load_image_rgba_u8(path).astype(np.float64) / 255.0
    L = lum((img[..., 0], img[..., 1], img[..., 2]))
    h, w = L.shape
    return {
        "img": img, "lum": L, "mean": float(L.mean()), "p50": float(np.median(L)),
        "clip": float((L > 0.98).mean() * 100.0),
        "rgb": img[..., :3].mean(axis=(0, 1)),
        "hero_p50": float(np.median(L[int(h * 0.35):int(h * 0.85), int(w * 0.3):int(w * 0.7)])),
    }


with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    warnings.simplefilter("error", DeprecationWarning)

    import blenduh as B
    from blenduh import _compat as C
    from blenduh import materials as M

    print("== 0. module surface")
    for verb in ("create_material", "material", "light_rig", "backdrop", "compositor_post",
                 "audit_materials", "audit_lighting", "render_calibration_sheet", "MATERIAL_PRESETS"):
        check(f"B.{verb} exported", hasattr(B, verb) and getattr(B, verb) is getattr(M, verb))
    sig = inspect.signature(M.material)
    check("material() signature", list(sig.parameters)[:9] == ["target", "preset", "name", "color", "roughness",
                                                               "wear", "smudge", "dust", "scale_m"])
    sig = inspect.signature(M.light_rig)
    check("light_rig() signature", list(sig.parameters)[:6] == ["preset", "subject", "key_azimuth", "key_fill_stops",
                                                                "exposure_offset", "collection"]
          and sig.parameters["key_azimuth"].default == 40.0 and sig.parameters["collection"].default == "LIGHTS"
          and sig.parameters["preserve_exposure"].default is False)
    sig = inspect.signature(M.compositor_post)
    check("compositor_post() signature", list(sig.parameters) == ["scene", "bloom", "bloom_threshold", "dispersion",
                                                                  "vignette", "contrast", "warm_highlights"])
    textures_present = M._textures_module() is not None
    print(f"  (blenduh.textures present in this checkout: {textures_present})")

    # ------------------------------------------------------------------
    print("== 1. calibrated OpenPBR presets")
    B.new_scene(engine="CYCLES", quality="draft")
    EXPECTED = {"anodized_aluminum", "brushed_steel", "aged_brass", "brushed_copper", "mirror_chrome",
                "painted_metal", "glazed_ceramic", "matte_plaster", "concrete", "weathered_stone",
                "walnut_wood", "linen_fabric", "plastic_matte", "plastic_gloss", "rubber_matte",
                "rubber_translucent", "obsidian_gloss", "clear_glass", "frosted_glass", "emissive",
                "obsidian_magma"}
    check("21 presets, exact names", set(B.MATERIAL_PRESETS) == EXPECTED, str(sorted(set(B.MATERIAL_PRESETS) ^ EXPECTED)))
    for p in sorted(EXPECTED):
        spec = B.MATERIAL_PRESETS[p]
        mat = B.create_material(f"T_{p}", p)
        bsdf = M._principled_of(mat)
        rough = bsdf.inputs["Roughness"]
        base = tuple(bsdf.inputs["Base Color"].default_value)
        met = bsdf.inputs["Metallic"].default_value
        ok = rough.is_linked and bsdf.distribution == "MULTI_GGX" and mat["blenduh_preset"] == p
        cls = spec["cls"]
        lo, hi = spec["roughness_range"]
        ok = ok and 0.0 <= lo < hi <= 1.0
        if cls == "metal":
            ok = ok and met == 1.0 and max(base[:3]) <= 1.0 and bsdf.inputs["Specular Tint"].default_value[0] < 1.0
        elif cls in ("dielectric", "emissive"):
            floor = spec.get("albedo_floor", 0.02)  # obsidian_magma: jet-black volcanic glass
            ok = ok and met == 0.0 and floor - 1e-6 <= lum(base) <= 0.85 + 1e-6
        if cls == "glass":
            ok = ok and mat.use_raytrace_refraction and bsdf.inputs["Transmission Weight"].default_value >= 0.95
        if cls == "emissive":
            es = bsdf.inputs["Emission Strength"]
            ok = ok and (es.is_linked or es.default_value > 0.0)
        if spec["props"].get("subsurface_method"):
            ok = ok and bsdf.subsurface_method == spec["props"]["subsurface_method"]
        check(f"preset {p:18s} calibrated", ok,
              f"{cls} lum={lum(base):.3f} M={met} R=[{lo},{hi}] src={mat['blenduh_texture_source']}")
    n_mats = len(bpy.data.materials)
    m1 = B.create_material("T_plastic_matte", "plastic_matte", color="#3366aa")
    check("rebuild in place: no .001, same datablock", len(bpy.data.materials) == n_mats
          and m1 is bpy.data.materials["T_plastic_matte"] and "T_plastic_matte.001" not in bpy.data.materials)
    check("roughness never flat (breakup network)", all(
        M._principled_of(bpy.data.materials[f"T_{p}"]).inputs["Roughness"].is_linked for p in EXPECTED))
    check("unknown preset -> KeyError listing presets",
          "anodized_aluminum" in (raises(KeyError, B.create_material, "x", "chrome_plastic") or ""))

    print("== 2. colour / roughness / overrides / glass / emissive")
    w = B.create_material("T_white", "plastic_matte", color="#ffffff")
    y = lum(M._principled_of(w).inputs["Base Color"].default_value)
    check("illegal white clamped to albedo 0.85", abs(y - 0.85) < 1e-4, f"{y:.4f}")
    k = B.create_material("T_black", "rubber_matte", color="#000000")
    y = lum(M._principled_of(k).inputs["Base Color"].default_value)
    check("illegal black lifted to albedo 0.02", abs(y - 0.02) < 1e-4, f"{y:.4f}")
    hexm = B.create_material("T_hex", "painted_metal", color="#808080")
    v = M._principled_of(hexm).inputs["Base Color"].default_value[0]
    check("hex colour is sRGB -> linear", abs(v - C.srgb_to_linear(128 / 255)) < 1e-4, f"{v:.4f}")
    au = B.create_material("T_gold", "aged_brass", color=(1.2, 0.8, 0.3))
    check("metal F0 clamped <= 1", max(M._principled_of(au).inputs["Base Color"].default_value[:3]) <= 1.0)
    r3 = B.create_material("T_r03", "plastic_matte", roughness=0.30)
    mr = r3.node_tree.nodes.get("Blenduh_RoughnessRange")
    if mr is not None:
        mid = 0.5 * (mr.inputs["To Min"].default_value + mr.inputs["To Max"].default_value)
        check("roughness= re-centres the physical band", abs(mid - 0.30) < 1e-4 and mr.inputs["To Max"].default_value
              > mr.inputs["To Min"].default_value, f"mid={mid:.3f}")
    lo_hi = tuple(r3["blenduh_roughness_range"])
    check("roughness band stored on material", abs(0.5 * (lo_hi[0] + lo_hi[1]) - 0.30) < 1e-4, str(lo_hi))
    ov = B.create_material("T_ov", "plastic_gloss", coat_weight=0.5, **{"Coat Roughness": 0.04})
    b = M._principled_of(ov)
    check("snake_case + exact-name overrides", abs(b.inputs["Coat Weight"].default_value - 0.5) < 1e-6
          and abs(b.inputs["Coat Roughness"].default_value - 0.04) < 1e-6)
    check("override clamps physical range", M._principled_of(
        B.create_material("T_clamp", "plastic_gloss", coat_weight=7.0)).inputs["Coat Weight"].default_value == 1.0)
    check("unknown override -> KeyError", "coat_weight" in (raises(KeyError, B.create_material, "x2", "plastic_gloss",
                                                                   coat_wieght=0.3) or ""))
    g_thin = B.create_material("T_glass_thin", "clear_glass", thin_wall=True)
    g_solid = B.create_material("T_glass_solid", "clear_glass", thin_wall=False)
    check("glass thin_wall=True -> Thin Wall + SLAB + raytrace refraction",
          M._principled_of(g_thin).inputs["Thin Wall"].default_value is True
          and g_thin.thickness_mode == "SLAB" and g_thin.use_raytrace_refraction)
    check("glass thin_wall=False -> solid SPHERE + raytrace refraction",
          M._principled_of(g_solid).inputs["Thin Wall"].default_value is False
          and g_solid.thickness_mode == "SPHERE" and g_solid.use_raytrace_refraction)
    em = B.create_material("T_emit", "emissive", temp_k=2700, strength=4.0)
    bb = em.node_tree.nodes.get("Blenduh_Blackbody")
    check("emissive temp_k -> Blackbody 2700 K, strength 4.0", bb is not None
          and bb.inputs["Temperature"].default_value == 2700 and M._principled_of(em).inputs["Emission Color"].is_linked
          and M._principled_of(em).inputs["Emission Strength"].default_value == 4.0)
    emc = B.create_material("T_emit_col", "emissive", color="#ff8800", strength=2.5)
    eb = M._principled_of(emc)
    check("emissive color= -> explicit Emission Color (no blackbody)",
          emc.node_tree.nodes.get("Blenduh_Blackbody") is None and not eb.inputs["Emission Color"].is_linked
          and eb.inputs["Emission Color"].default_value[0] > eb.inputs["Emission Color"].default_value[2]
          and lum(eb.inputs["Base Color"].default_value) < 0.1)
    mag = B.create_material("T_magma", "obsidian_magma")
    check("obsidian_magma has emissive cracks", M._principled_of(mag).inputs["Emission Strength"].is_linked
          or M._principled_of(mag).inputs["Emission Strength"].default_value > 0)
    imp = B.create_material("T_imp", "painted_metal", wear=0.3, smudge=0.4, dust=0.5)
    check("wear/smudge/dust applied", imp["blenduh_imperfections"] in ("textures", "inline")
          and (imp["blenduh_imperfections"] == "textures" or M._principled_of(imp).inputs["Sheen Weight"].default_value > 0.1),
          imp["blenduh_imperfections"])

    print("== 3. material() targets: Object / list / name")
    s1 = uv_sphere("Body", (0, 0, 0.5))
    s2 = uv_sphere("KnobA", (0.8, 0, 0.2), 0.2)
    s3 = uv_sphere("KnobB", (-0.8, 0, 0.2), 0.2)
    mb = B.material(s1, "anodized_aluminum")
    check("material(obj) assigns slot 0", s1.material_slots[0].material is mb and mb.name == "Body_anodized_aluminum")
    mk = B.material([s2, s3], "rubber_matte", name="KnobRubber")
    check("material([objs]) shares one material on slot 0",
          s2.material_slots[0].material is mk and s3.material_slots[0].material is mk)
    mn = B.material("LooseMat", "concrete")
    check("material('name') creates & returns", isinstance(mn, bpy.types.Material) and mn.name == "LooseMat"
          and mn.users == 0)
    B.material(s1, "brushed_steel", name="Body_anodized_aluminum")
    check("re-assign replaces slot 0 (no extra slots)", len(s1.material_slots) == 1
          and s1.material_slots[0].material["blenduh_preset"] == "brushed_steel")

    print("== 4. lazy blenduh.textures integration (strict SPEC-signature stand-in)")
    calls = []

    def build_pbr_pattern(mat, pattern, **params):
        calls.append(("build_pbr_pattern", mat.name, pattern, dict(params)))
        tree = mat.node_tree
        bsdf = C.get_bsdf(mat)
        n = tree.nodes.new("ShaderNodeTexNoise")
        n.name = "FakeTexturesPattern"
        tree.links.new(n.outputs["Fac"], bsdf.inputs["Roughness"])
        return {"pattern": pattern}

    def add_imperfections(mat, wear=0.0, smudge=0.0, dust=0.0, scale_m=0.1):
        calls.append(("add_imperfections", mat.name, wear, smudge, dust, scale_m))
        return {}

    real_mod = sys.modules.get("blenduh.textures")
    fake = types.ModuleType("blenduh.textures")
    fake.build_pbr_pattern = build_pbr_pattern
    fake.add_imperfections = add_imperfections
    if real_mod is None:
        sys.modules["blenduh.textures"] = fake
        had_attr = hasattr(B, "textures")
        B.textures = fake
        try:
            ft = B.create_material("T_fake_steel", "brushed_steel", wear=0.2, smudge=0.1, dust=0.05, scale_m=0.03)
            fp = B.create_material("T_fake_plaster", "matte_plaster")
            check("build_pbr_pattern(mat, 'brushed_metal', scale_m=...) called",
                  calls[0][:3] == ("build_pbr_pattern", "T_fake_steel", "brushed_metal")
                  and calls[0][3] == {"scale_m": 0.03}, str(calls[0]))
            check("add_imperfections(mat, wear=, smudge=, dust=, scale_m=) called",
                  calls[1] == ("add_imperfections", "T_fake_steel", 0.2, 0.1, 0.05, 0.03), str(calls[1]))
            check("pattern roughness kept (no duplicate inline network)",
                  ft.node_tree.nodes.get("FakeTexturesPattern") is not None
                  and ft.node_tree.nodes.get("Blenduh_RoughnessRange") is None
                  and ft["blenduh_texture_source"] == "textures" and ft["blenduh_imperfections"] == "textures")
            check("preset without pattern falls back to inline breakup",
                  fp["blenduh_texture_source"] == "inline" and fp.node_tree.nodes.get("Blenduh_RoughnessRange") is not None
                  and len(calls) == 2)
        finally:
            del sys.modules["blenduh.textures"]
            if not had_attr:
                del B.textures
        check("without blenduh.textures -> clean inline fallback", M._textures_module() is None and
              B.create_material("T_after", "brushed_steel")["blenduh_texture_source"] == "inline")
    else:
        sig_b = inspect.signature(real_mod.build_pbr_pattern)
        sig_i = inspect.signature(real_mod.add_imperfections)
        check("real textures.build_pbr_pattern(mat, pattern, **params)", list(sig_b.parameters)[:2] == ["mat", "pattern"])
        check("real textures.add_imperfections signature", list(sig_i.parameters)[:5] ==
              ["mat", "wear", "smudge", "dust", "scale_m"])
        rt = B.create_material("T_real_steel", "brushed_steel", wear=0.2)
        check("real textures path used", rt["blenduh_texture_source"] == "textures"
              and M._principled_of(rt).inputs["Roughness"].is_linked)

    # ------------------------------------------------------------------
    print("== 5. backdrops")
    B.new_scene(engine="CYCLES", quality="draft")
    hero = uv_sphere("Hero", (0, 0, 0.5), 0.5)
    sw = B.backdrop("sweep", subject=hero)
    co = np.array([v.co[:] for v in sw.data.vertices])
    floor = co[np.abs(co[:, 2]) < 1e-9]
    check("sweep: floor exactly at z=0", len(floor) >= 4 and co[:, 2].min() > -1e-9)
    check("sweep: in SET, role backdrop, excluded from heroes", sw.users_collection[0].name == "SET"
          and sw["blenduh_role"] == "backdrop" and sw not in B.hero_objects())
    # profile smoothness: consecutive edge directions along the YZ profile turn <= 5 deg
    prof = sorted({(round(c[1], 6), round(c[2], 6)) for c in co if c[0] < 0}, key=lambda p: (p[1], p[0]))
    dirs = [np.subtract(prof[i + 1], prof[i]) for i in range(len(prof) - 1)]
    turns = [math.degrees(math.acos(max(-1, min(1, np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b))))))
             for a, b in zip(dirs, dirs[1:])]
    check("sweep: seamless cove (max turn <= 5 deg)", max(turns) <= 5.0 + 1e-6 and len(turns) >= 20,
          f"max turn {max(turns):.2f} deg over {len(turns)} joints")
    lo, hi = B.evaluated_world_bounds([sw])
    check("sweep: encloses subject (wide, tall, behind)", hi.x - lo.x > 4 * 1.0 and hi.z > 2.0 and hi.y > 0.5
          and lo.y < -1.0, f"{tuple(round(v, 2) for v in lo)} {tuple(round(v, 2) for v in hi)}")
    check("sweep: smooth shaded + solidified", all(p.use_smooth for p in sw.data.polygons)
          and any(m.type == "SOLIDIFY" for m in sw.modifiers))
    bcol = M._principled_of(sw.data.materials[0]).inputs["Base Color"].default_value
    check("sweep: default #14161a material (albedo lifted to legal >= 0.02)", 0.0199 < lum(bcol) < 0.03
          and sw.data.materials[0].node_tree.nodes.get("Blenduh_RoughnessRange") is not None)
    B.backdrop("sweep", subject=hero)
    check("sweep rerun idempotent", "Backdrop_Sweep.001" not in bpy.data.objects
          and "Backdrop_Sweep.001" not in bpy.data.meshes)
    for kind in ("table", "terrace", "ground"):
        sl = B.backdrop(kind, subject=hero, material_preset="walnut_wood" if kind == "table" else None)
        lo, hi = B.evaluated_world_bounds([sl])
        check(f"{kind}: top exactly at z=0, real thickness, beveled", abs(hi.z) < 1e-6 and lo.z < -0.02
              and any(m.type == "BEVEL" for m in sl.modifiers) and hi.x - lo.x > 1.0,
              f"top={hi.z:.2e} bottom={lo.z:.3f} width={hi.x - lo.x:.2f}")
    check("table uses material_preset", bpy.data.objects["Backdrop_Table"].data.materials[0]["blenduh_preset"] == "walnut_wood")
    check("unknown backdrop kind -> KeyError", raises(KeyError, B.backdrop, "infinity") is not None)

    # ------------------------------------------------------------------
    print("== 6. lighting rigs (all 7, rendered)")
    B.new_scene(engine="CYCLES", quality="draft")
    ha = uv_sphere("HeroA", (-0.3, 0, 0.25), 0.25)
    hb = uv_sphere("HeroB", (0.3, 0, 0.25), 0.25)
    B.material(ha, "brushed_steel")
    B.material(hb, "plastic_gloss")
    add_camera(target=(0, 0, 0.25), loc=(0, -3.2, 1.0))
    renders = {}
    for preset in B.LIGHT_RIG_PRESETS:
        sky = preset in ("daylight_arch", "golden_hour", "blue_hour")
        for nm in ("Backdrop_Sweep", "Backdrop_Ground"):
            B.remove_if_exists(nm, "OBJECT")
        B.backdrop("ground" if sky else "sweep", color="#8a8a88" if sky else "#14161a", subject=[ha, hb])
        rig = B.light_rig(preset, subject=[ha, hb])
        rig2 = B.light_rig(preset, subject=[ha, hb])  # idempotent rerun
        names = sorted(o.name for o in bpy.data.objects if o.name.startswith("BlenduhLight_"))
        check(f"{preset}: rerun replaces rig (no .001)", names == sorted(rig2["light_names"])
              and not any(".00" in n for n in names) and rig2["removed_previous"] == len(rig["lights"]), str(names))
        lights = [o for o in rig2["lights"] if o.type == "LIGHT"]
        sizes_ok = all(o.data.shadow_soft_size > 0.0 for o in lights) and all(
            o.data.size > 0.0 for o in lights if o.data.type == "AREA") and all(
            o.data.angle > 0.0 for o in lights if o.data.type == "SUN")
        check(f"{preset}: every light has non-zero size", sizes_ok, f"{len(lights)} lights")
        check(f"{preset}: lights in LIGHTS collection", all(o.users_collection[0].name == "LIGHTS" for o in rig2["lights"]))
        st = render_stats(os.path.join(OUT, f"rig_{preset}.png"))
        renders[preset] = st
        print(f"     {preset:16s} exp={rig2['exposure']:+.1f} mean={st['mean']:.3f} p50={st['p50']:.3f} "
              f"hero_p50={st['hero_p50']:.3f} clip={st['clip']:.2f}% rgb={np.round(st['rgb'], 3)}")
        check(f"{preset}: render neither black nor blown", 0.02 < st["mean"] < 0.8 and st["clip"] < 5.0,
              f"mean={st['mean']:.3f} clip={st['clip']:.2f}%")

    # softbox specifics
    rig = B.light_rig("softbox_product", subject=[ha, hb])
    L = {o.name: o for o in rig["lights"]}
    key, fill, rim = L["BlenduhLight_Key"], L["BlenduhLight_Fill"], L["BlenduhLight_Rim"]
    check("softbox: native Kelvin key 4800 K / fill 7000 K", key.data.use_temperature and key.data.temperature == 4800
          and fill.data.use_temperature and fill.data.temperature == 7000)
    check("softbox: key spread 75 deg", abs(math.degrees(key.data.spread) - 75.0) < 1e-3)
    check("softbox: fill = key - key_fill_stops (2 stops)", abs(key.data.energy / fill.data.energy - 4.0) < 1e-6)
    rc = rim.light_linking.receiver_collection
    check("softbox: rim light-linked (obj.light_linking) to the hero only",
          rc is not None and set(o.name for o in rc.objects) == {"HeroA", "HeroB"}
          and all(it.light_linking.link_state == "INCLUDE" for it in rc.collection_objects)
          and key.light_linking.receiver_collection is None)
    neg = L["BlenduhLight_NegFill"]
    check("softbox: camera-invisible negative fill flag", neg.type == "MESH" and not neg.visible_camera
          and neg not in B.hero_objects())
    wt = bpy.context.scene.world.node_tree
    lp = [n for n in wt.nodes if n.bl_idname == "ShaderNodeLightPath"]
    check("softbox: split world (Is Camera Ray backdrop vs 0.2 dome)", lp and lp[0].outputs["Is Camera Ray"].is_linked
          and abs(wt.nodes["Blenduh_DomeLight"].inputs["Strength"].default_value - 0.2) < 1e-6
          and lum(wt.nodes["Blenduh_CameraBackdrop"].inputs["Color"].default_value) < 0.05)
    rig3 = B.light_rig("softbox_product", subject=[ha, hb], key_fill_stops=3.0, key_azimuth=-40.0)
    k3 = {o.name: o for o in rig3["lights"]}
    check("softbox: key_fill_stops=3 -> 8:1, key_azimuth mirrors key side",
          abs(k3["BlenduhLight_Key"].data.energy / k3["BlenduhLight_Fill"].data.energy - 8.0) < 1e-6
          and k3["BlenduhLight_Key"].location.x > rig3["center"][0])
    # subject-size scaling: 2x subject -> 2x distance, 4x watts
    small = B.light_rig("softbox_product", subject=hb)
    ks, cs = small["lights"][0], Vector(small["center"])
    ds, es, zs = (ks.location - cs).length, ks.data.energy, ks.data.size
    hb.scale = (2, 2, 2)
    big = B.light_rig("softbox_product", subject=hb)
    kb, cb = big["lights"][0], Vector(big["center"])
    db, eb_ = (kb.location - cb).length, kb.data.energy
    check("rig scales with subject (2x size -> 2x dist, 4x W, 2x softbox)",
          abs(db / ds - 2.0) < 1e-3 and abs(eb_ / es - 4.0) < 1e-3 and abs(kb.data.size / zs - 2.0) < 1e-3,
          f"dist x{db / ds:.3f} W x{eb_ / es:.3f}")
    hb.scale = (1, 1, 1)
    # default subject fallback (hero_objects) and empty scene fallback (1 m cube)
    r_def = B.light_rig("softbox_product")
    check("subject=None -> hero_objects()", set(r_def["subject"]) == {"HeroA", "HeroB"})

    # dramatic rim
    rig = B.light_rig("dramatic_rim", subject=[ha, hb])
    linked = [o for o in rig["lights"] if o.light_linking.receiver_collection is not None]
    wbg = [n for n in bpy.context.scene.world.node_tree.nodes if n.bl_idname == "ShaderNodeBackground"][0]
    wl = lum(wbg.inputs["Color"].default_value) * wbg.inputs["Strength"].default_value
    check("dramatic_rim: 2 hero-linked rims + low-key world (strength 0.015)", len(linked) == 2
          and abs(wbg.inputs["Strength"].default_value - 0.015) < 1e-6 and wl < 0.02, f"world lum {wl:.4f}")
    rims = {o.name: o for o in linked}
    geo_ok = True
    for o in linked:
        off = o.location - Vector(rig["center"])
        az_ = math.degrees(math.atan2(-off.x, -off.y))
        el_ = math.degrees(math.atan2(off.z, math.hypot(off.x, off.y)))
        geo_ok = geo_ok and abs(abs(az_) - 130.0) < 0.5 and 20.0 <= el_ <= 35.0 \
            and abs(math.degrees(o.data.spread) - 45.0) < 1e-3
    check("dramatic_rim: narrow grazing strips at azimuth +/-130, elevation 20-35, spread 45", geo_ok,
          str(sorted(rims)))
    check("dramatic_rim: warm/cool split (teal RGB vs 2200 K)",
          any(not o.data.use_temperature and o.data.color[2] > o.data.color[0] for o in linked)
          and any(o.data.use_temperature and o.data.temperature == 2200 for o in linked))
    check("dramatic_rim: moody render (dark p50, bright rims)", renders["dramatic_rim"]["p50"] < 0.15
          and renders["dramatic_rim"]["lum"].max() > 0.6)
    # window light
    rig = B.light_rig("window_light", subject=[ha, hb])
    types_ = sorted(o.data.type for o in rig["lights"])
    sun = [o for o in rig["lights"] if o.data.type == "SUN"][0]
    check("window_light: warm raking sun + window + cool bounce", types_ == ["AREA", "AREA", "SUN"]
          and sun.data.temperature < 5000 and math.degrees(sun.data.angle) > 0.5
          and any(o.data.type == "AREA" and o.data.temperature >= 7000 for o in rig["lights"]))
    # skies
    for preset, el, expo, extra in (("daylight_arch", 48.0, -4.3, {}),
                                    ("golden_hour", 5.0, -3.0, {"aerosol_density": 3.0}),
                                    ("blue_hour", -5.5, 0.6, {"ozone_density": 2.2, "air_density": 1.2})):
        rig = B.light_rig(preset, subject=[ha, hb], exposure_offset=0.5)
        sky = rig["sky"]
        ok = sky.sky_type == "MULTIPLE_SCATTERING" and abs(math.degrees(sky.sun_elevation) - el) < 1e-4
        ok = ok and abs(bpy.context.scene.view_settings.exposure - (expo + 0.5)) < 1e-5
        ok = ok and all(abs(getattr(sky, a) - v) < 1e-6 for a, v in extra.items())
        ok = ok and not hasattr(sky, "dust_density") and not rig["lights"]
        check(f"{preset}: MULTIPLE_SCATTERING sun {el:+.1f} deg, exposure {expo:+.1f}+offset", ok,
              f"type={sky.sky_type} exp={bpy.context.scene.view_settings.exposure:+.2f}")
    check("golden_hour render is warm (R > B)", renders["golden_hour"]["rgb"][0] > renders["golden_hour"]["rgb"][2])
    check("blue_hour render is blue (B > R)", renders["blue_hour"]["rgb"][2] > renders["blue_hour"]["rgb"][0])
    check("daylight_arch render mid-key", 0.15 < renders["daylight_arch"]["p50"] < 0.75)
    # night practical
    rig = B.light_rig("night_practical", subject=[ha, hb])
    wbg = [n for n in bpy.context.scene.world.node_tree.nodes if n.bl_idname == "ShaderNodeBackground"][0]
    wc = wbg.inputs["Color"].default_value
    prac = [o for o in rig["lights"] if "Practical" in o.name][0]
    check("night_practical: deep-blue world ~0.03 + warm 2700 K practical",
          0.02 < lum(wc) < 0.04 and wc[2] > wc[0] and prac.data.temperature == 2700)
    check("night_practical render: dark, warm accent", renders["night_practical"]["p50"] < 0.2
          and renders["night_practical"]["rgb"][0] > renders["night_practical"]["rgb"][2])
    # v2.0: measured on the hero mask. The old centre box also sampled the sweep floor, which
    # the hero-linked overhead sheen card now (by design) leaves rich dark.
    sb_mask = B.render_hero_mask(os.path.join(OUT, "rig_softbox_mask.png"), targets=[ha, hb],
                                 camera=bpy.context.scene.camera, resolution=(320, 180)) > 0.5
    sb_hero = float(np.median(renders["softbox_product"]["lum"][sb_mask]))
    check("softbox_product render: hero exposed, low clipping", 0.2 < sb_hero < 0.8
          and renders["softbox_product"]["clip"] < 3.0,
          f"hero-mask p50 {sb_hero:.3f} (centre box {renders['softbox_product']['hero_p50']:.3f})")
    check("unknown rig -> KeyError", raises(KeyError, B.light_rig, "nishita_day") is not None)

    # ------------------------------------------------------------------
    print("== 7. compositor post (scene.compositor_effects, rendered)")
    sc = bpy.context.scene
    B.light_rig("softbox_product", subject=[ha, hb])
    for nm in ("Backdrop_Ground",):
        B.remove_if_exists(nm, "OBJECT")
    B.backdrop("sweep", color="#b0b0b0", subject=[ha, hb])
    if hasattr(sc, "compositor_effects"):
        sc.compositor_effects.clear()
    base = render_stats(os.path.join(OUT, "post_off.png"))
    post = B.compositor_post(bloom=0.10, bloom_threshold=1.0, dispersion=0.003, vignette=0.35, contrast=0.3,
                             warm_highlights=True)
    post = B.compositor_post(bloom=0.10, bloom_threshold=1.0, dispersion=0.003, vignette=0.35, contrast=0.3,
                             warm_highlights=True)  # idempotent rerun
    effs = list(sc.compositor_effects)
    check("one BlenduhPost effect, no .001 node group", len(effs) == 1 and effs[0].node_group.name == "BlenduhPost"
          and "BlenduhPost.001" not in bpy.data.node_groups and sc.render.use_compositing)
    check("chain bloom -> dispersion -> contrast -> warm -> vignette",
          post["chain"] == ["bloom", "dispersion", "contrast", "warm_highlights", "vignette"])
    g = post["nodes"]["glare"]
    check("Glare: Bloom / High / threshold 1.0 / strength 0.10",
          C.socket_by_id(g, "Type").default_value == "Bloom" and C.socket_by_id(g, "Quality").default_value == "High"
          and abs(C.socket_by_id(g, "Highlights Threshold").default_value - 1.0) < 1e-6
          and abs(C.socket_by_id(g, "Strength").default_value - 0.10) < 1e-6)
    ld = post["nodes"]["lensdist"]
    check("Lensdist: dispersion 0.003, Fit=True", abs(C.socket_by_id(ld, "Dispersion").default_value - 0.003) < 1e-6
          and C.socket_by_id(ld, "Fit").default_value is True)
    cbn = post["nodes"]["color_balance"]
    lift = C.socket_by_id(cbn, "Color Lift").default_value
    gain = C.socket_by_id(cbn, "Color Gain").default_value
    check("ColorBalance by identifier: cool Color Lift, warm Color Gain", lift[2] > lift[0] and gain[0] > gain[2]
          and cbn.inputs["Lift"].type == "VALUE")
    check("vignette via ImageCoordinates + ShaderNodeMix",
          any(n.bl_idname == "CompositorNodeImageCoordinates" for n in post["tree"].nodes)
          and post["nodes"]["vignette"].bl_idname == "ShaderNodeMix")
    on = render_stats(os.path.join(OUT, "post_on.png"))

    def corner_center(st):
        Lm = st["lum"]
        h, w = Lm.shape
        c = Lm[int(h * 0.45):int(h * 0.55), int(w * 0.45):int(w * 0.55)].mean()
        k_ = np.concatenate([Lm[:h // 8, :w // 8].ravel(), Lm[:h // 8, -w // 8:].ravel(),
                             Lm[-h // 8:, :w // 8].ravel(), Lm[-h // 8:, -w // 8:].ravel()]).mean()
        return k_ / max(c, 1e-6)

    r_off, r_on = corner_center(base), corner_center(on)
    check("compositor actually rendered (vignette darkens corners)", r_on < r_off * 0.95
          and not np.allclose(base["img"], on["img"]), f"corner/center {r_off:.3f} -> {r_on:.3f}")
    minimal = B.compositor_post(bloom=0.0, dispersion=0.0, vignette=0.12)
    check("bloom=0 / dispersion=0 skip their nodes", minimal["chain"] == ["vignette"])

    # ------------------------------------------------------------------
    print("== 8. audit_materials")
    B.new_scene(engine="CYCLES", quality="draft")
    good1 = uv_sphere("GoodBody", (0, 0, 0.5))
    good2 = cube("GoodBase", (1.5, 0, 0.25), 0.5)
    good3 = uv_sphere("GoodGlass", (-1.5, 0, 0.3), 0.3)
    B.material(good1, "anodized_aluminum")
    B.material(good2, "walnut_wood", wear=0.2)
    B.material(good3, "clear_glass")
    v = B.audit_materials()
    check("calibrated presets pass (ok, no warns)", v["ok"] and not v["warns"] and v["stats"]["unique_materials"] == 3,
          str(v["fails"] + v["warns"]))
    for p in sorted(EXPECTED):
        ob = uv_sphere(f"Ball_{p}", (0, 3, 0.5))
        B.material(ob, p)
        vp = B.audit_materials([ob])
        check(f"audit passes preset {p}", vp["ok"] and not vp["warns"], str(vp["fails"] + vp["warns"]))
        B.remove_if_exists(ob.name, "OBJECT")

    flat = uv_sphere("FlatPlastic", (3, 0, 0.5))
    fm = bpy.data.materials.new("FlatPlasticMat")  # factory 0.5 roughness, 0.8 grey
    flat.data.materials.append(fm)
    v = B.audit_materials([flat])
    check("catches flat CG plastic (MAT_FLAT_ROUGHNESS)", any(w["code"] == "MAT_FLAT_ROUGHNESS" for w in v["warns"]))

    white = uv_sphere("ChalkWhite", (3, 2, 0.5))
    wm = bpy.data.materials.new("ChalkWhiteMat")
    C.set_bsdf_input(C.get_bsdf(wm), "Base Color", (0.95, 0.95, 0.95, 1))
    white.data.materials.append(wm)
    v = B.audit_materials([white])
    check("catches illegal albedo (> 0.88)", not v["ok"] and any(f["code"] == "MAT_ILLEGAL_ALBEDO" for f in v["fails"]))
    dark = uv_sphere("VantaBlack", (3, 4, 0.5))
    dm = bpy.data.materials.new("VantaMat")
    C.set_bsdf_input(C.get_bsdf(dm), "Base Color", (0.002, 0.002, 0.002, 1))
    dark.data.materials.append(dm)
    check("catches illegal albedo (< 0.012)", any(f["code"] == "MAT_ILLEGAL_ALBEDO" for f in B.audit_materials([dark])["fails"]))

    semi = uv_sphere("SemiMetal", (3, 6, 0.5))
    sm = bpy.data.materials.new("SemiMetalMat")
    C.set_bsdf_input(C.get_bsdf(sm), "Metallic", 0.5)
    semi.data.materials.append(sm)
    check("catches mid metallic", any(f["code"] == "MAT_MID_METALLIC" for f in B.audit_materials([semi])["fails"]))

    pane = plane("GlassPane", (5, 0, 0.5))
    B.material(pane, "clear_glass", name="PaneGlass", thin_wall=False)
    v = B.audit_materials([pane])
    check("catches zero-thickness (solid, non-thin-wall) glass", any(f["code"] == "MAT_ZERO_THICK_GLASS" for f in v["fails"]))
    B.material(pane, "clear_glass", name="PaneGlass")
    check("clear_glass defaults to thin-wall glazing (a plane passes)", B.audit_materials([pane])["ok"])
    B.material(pane, "clear_glass", name="PaneGlass", thin_wall=True)
    check("thin_wall=True glass on a plane passes", B.audit_materials([pane])["ok"])
    sol = pane.modifiers.new("Solid", "SOLIDIFY")
    sol.thickness = 0.01
    B.material(pane, "clear_glass", name="PaneGlass")
    check("solidified (closed, thick) glass passes", B.audit_materials([pane])["ok"])

    bare = cube("NoMat", (5, 3, 0.5))
    check("catches hero without material", any(f["code"] == "MAT_MISSING" and f["object"] == "NoMat"
                                               for f in B.audit_materials([bare])["fails"]))
    p1, p2 = cube("PartA", (7, 0, 0.5)), cube("PartB", (7, 2, 0.5))
    B.material([p1, p2], "plastic_matte", name="OnlyOne")
    v = B.audit_materials([p1, p2])
    check("warns single shared hero material", v["ok"] and any(w["code"] == "MAT_SINGLE_HERO" for w in v["warns"]))
    lamp = uv_sphere("LampBulb", (9, 0, 0.5))
    B.material(lamp, "emissive", strength=3.0)
    check("emissive excluded from albedo / roughness checks", B.audit_materials([lamp])["ok"]
          and not B.audit_materials([lamp])["warns"])
    full = B.audit_materials()
    codes = {f["code"] for f in full["fails"]} | {w["code"] for w in full["warns"]}
    check("scene audit (hero_objects) aggregates all issues",
          {"MAT_FLAT_ROUGHNESS", "MAT_ILLEGAL_ALBEDO", "MAT_MID_METALLIC", "MAT_MISSING"} <= codes, str(sorted(codes)))
    check("verdict contract keys", set(full) == {"ok", "fails", "warns", "stats"}
          and all({"code", "object", "value", "limit", "fix"} <= set(f) for f in full["fails"] + full["warns"]))

    # ------------------------------------------------------------------
    print("== 9. audit_lighting")
    B.new_scene(engine="CYCLES", quality="draft")
    # new_scene() reuses scene.world's node tree (a previous rig's dome survives): reset it
    # to the factory-like single dark Background so this section starts from "no lighting".
    M._world_flat(sc, (0.05, 0.05, 0.055), 1.0)
    hs = uv_sphere("LitHero", (0, 0, 0.5))
    B.material(hs, "glazed_ceramic")
    v = B.audit_lighting()
    check("no lights + dark world -> FAIL LIGHT_NONE", not v["ok"] and v["fails"][0]["code"] == "LIGHT_NONE")
    pl = bpy.data.lights.new("FactoryLight", "POINT")
    pl.energy = 1000.0
    plo = bpy.data.objects.new("FactoryLight", pl)
    B.link_to_collection(plo, "LIGHTS")
    plo.location = (4, -1, 6)
    v = B.audit_lighting()
    wcodes = {w["code"] for w in v["warns"]}
    check("factory point: hard zero-size + default 1000 W warnings", v["ok"]
          and {"LIGHT_HARD_ZERO_SIZE", "LIGHT_DEFAULT_POINT"} <= wcodes, str(wcodes))
    B.remove_if_exists("FactoryLight", "OBJECT")
    bg = [n for n in sc.world.node_tree.nodes if n.bl_idname == "ShaderNodeBackground"][0]
    bg.inputs["Color"].default_value = (0.8, 0.8, 0.8, 1)
    bg.inputs["Strength"].default_value = 2.0
    v = B.audit_lighting()
    check("bright flat world -> LIGHT_WORLD_WASHOUT", any(f["code"] == "LIGHT_WORLD_WASHOUT" for f in v["fails"]))
    B.light_rig("softbox_product", subject=hs)
    v = B.audit_lighting(subject=hs)
    check("softbox rig passes cleanly", v["ok"] and not v["warns"] and v["stats"]["lights"] == 4
          and abs(v["stats"]["key_fill_ratio"] - 4.0) < 1.5 and v["stats"]["fill_light"] == "BlenduhLight_Fill",
          f"ratio={v['stats']['key_fill_ratio']} warns={v['warns']}")
    B.light_rig("softbox_product", subject=hs, key_fill_stops=0.0)
    kobj, fobj = bpy.data.objects["BlenduhLight_Key"], bpy.data.objects["BlenduhLight_Fill"]
    fobj.data.energy = kobj.data.energy  # mirror the key: a flat 1:1 key/fill
    fobj.location = Vector((2 * hs.location.x - kobj.location.x, kobj.location.y, kobj.location.z))
    v = B.audit_lighting(subject=hs)
    check("1:1 key/fill -> LIGHT_FLAT_RATIO", any(w["code"] == "LIGHT_FLAT_RATIO" for w in v["warns"]), str(v["warns"]))
    B.light_rig("daylight_arch", subject=hs)
    check("calibrated sky rig passes", B.audit_lighting()["ok"] and not B.audit_lighting()["warns"])
    sc.view_settings.exposure = 0.0
    v = B.audit_lighting()
    check("midday sky at 0 EV -> LIGHT_EXPOSURE_SKY", any(w["code"] == "LIGHT_EXPOSURE_SKY" for w in v["warns"]))
    B.light_rig("blue_hour", subject=hs)
    check("blue_hour +0.6 EV passes", B.audit_lighting()["ok"] and not B.audit_lighting()["warns"])
    for preset in B.LIGHT_RIG_PRESETS:
        B.light_rig(preset, subject=hs)
        vv = B.audit_lighting(subject=hs)
        check(f"audit_lighting ok on rig {preset}", vv["ok"], str(vv["fails"]))

    # ------------------------------------------------------------------
    print("== 10. render_calibration_sheet (every preset)")
    B.new_scene(engine="CYCLES", quality="draft")
    keep = uv_sphere("UserHero", (0, 0, 0.5))
    B.material(keep, "brushed_copper")
    B.light_rig("dramatic_rim", subject=keep)
    before_objs = sorted(o.name for o in bpy.data.objects)
    before_world = sc.world.name
    before_exposure = sc.view_settings.exposure
    t = time.time()
    res = B.render_calibration_sheet(output_path=os.path.join(OUT, "calibration_sheet.png"), quality="draft")
    dt = time.time() - t
    sheet = B.load_image_rgba_u8(res["path"])
    check("sheet saved with every preset", os.path.isfile(res["path"]) and res["presets"] == list(B.MATERIAL_PRESETS)
          and len(res["tiles"]) == 21 and sheet.shape[1] > 7 * 256, f"{sheet.shape[1]}x{sheet.shape[0]} in {dt:.1f}s")
    dead = {p: s["mean"] for p, s in res["tiles"].items() if not (0.03 < s["mean"] < 0.9)}
    check("every shaderball tile exposed (not black / blown)", not dead, str(dead))
    check("token is 3 chars from TOKEN_ALPHABET", len(res["token"]) == 3 and all(ch in B.TOKEN_ALPHABET for ch in res["token"]))
    check("user scene untouched (objects, world, exposure, active scene)",
          sorted(o.name for o in bpy.data.objects) == before_objs and sc.world.name == before_world
          and sc.view_settings.exposure == before_exposure and bpy.context.scene == sc
          and len(bpy.data.scenes) == 1)
    check("no BlenduhCalib leftovers", not any(n.startswith("BlenduhCalib") for coll in
                                                (bpy.data.objects, bpy.data.materials, bpy.data.collections,
                                                 bpy.data.meshes, bpy.data.lights, bpy.data.worlds)
                                                for n in coll.keys()))
    sub = B.render_calibration_sheet(["mirror_chrome", "clear_glass"], os.path.join(OUT, "calib_subset.png"))
    check("subset sheet", len(sub["tiles"]) == 2 and os.path.isfile(sub["path"]))

    # ------------------------------------------------------------------
    print("== 11. v1.1 calibration regressions (blind A/B eval)")

    def region_lum(img, sel):
        px = img[..., :3][sel]
        return lum((px[:, 0], px[:, 1], px[:, 2])) if px.size else np.zeros(1)

    # 11a. dramatic_rim on a glossy black obsidian sphere: dark centre, sculpted silhouette rims.
    B.new_scene(engine="CYCLES", quality="draft")
    ball = uv_sphere("ObsidianBall", (0, 0, 0.5), 0.5)
    B.material(ball, "obsidian_gloss")
    B.backdrop("sweep", subject=ball)
    cam = add_camera(target=(0, 0, 0.5), loc=(0, -3.0, 0.9), lens=50.0)
    B.light_rig("dramatic_rim", subject=ball)
    st = render_stats(os.path.join(OUT, "v11_dramatic_rim_obsidian.png"), res=(320, 320), samples=32)
    hm = B.render_hero_mask(os.path.join(OUT, "v11_dramatic_rim_mask.png"), targets=[ball], camera=cam,
                            resolution=(320, 320)) > 0.5
    ys, xs = np.nonzero(hm)
    cy_, cx_ = ys.mean(), xs.mean()
    rad = math.sqrt(hm.sum() / math.pi)
    dist = np.hypot(*np.meshgrid(np.arange(320) - cx_, np.arange(320) - cy_)[::-1])
    hero_l = st["lum"][hm]
    centre_l = st["lum"][hm & (dist < 0.5 * rad)]
    edge_l = st["lum"][hm & (dist > 0.8 * rad)]
    h50, c95, e99 = (float(np.percentile(hero_l, 50)), float(np.percentile(centre_l, 95)),
                     float(np.percentile(edge_l, 99)))
    print(f"     dramatic_rim obsidian: hero p50 {h50:.3f} centre p95 {c95:.3f} rim p99 {e99:.3f}")
    check("dramatic_rim: glossy black sphere stays dark (hero p50 < 0.15)", h50 < 0.15, f"p50={h50:.3f}")
    check("v2.0 dramatic_rim: glossy black sphere jet-black (hero p50 < 0.08)", h50 < 0.08, f"p50={h50:.3f}")
    check("dramatic_rim: jet-black centre (no pale panel reflection, centre p95 < 0.12)", c95 < 0.12,
          f"centre p95={c95:.3f}")
    check("dramatic_rim: sculpted specular rims on the silhouette (rim p99 > 3x centre p95)",
          e99 > 0.25 and e99 > 3.0 * c95, f"rim p99={e99:.3f}")
    check("dramatic_rim: audit_lighting ok", B.audit_lighting(subject=ball)["ok"])

    # 11b. blue_hour: deep moody twilight, warm practicals read amber against it.
    B.new_scene(engine="CYCLES", quality="draft")
    house = cube("HouseProxy", (0, 0, 0.5), 1.0)
    B.material(house, "matte_plaster")
    win = plane("WindowGlow", (0, -0.501, 0.55))
    win.rotation_euler = (math.radians(90), 0, 0)
    win.scale = (0.5, 0.4, 1.0)
    B.material(win, "emissive", temp_k=2700, strength=1.5)  # interior glow seen through a window
    B.backdrop("ground", color="#5a5a58", subject=[house])
    cam = add_camera(target=(0, 0, 1.3), loc=(0.8, -5.0, 0.9), lens=28.0)
    rig = B.light_rig("blue_hour", subject=[house])
    bh = (math.degrees(rig["sky"].sun_elevation), rig["sky"].ozone_density, rig["exposure"])  # node freed on rerun
    st_new = render_stats(os.path.join(OUT, "v11_blue_hour.png"), res=(320, 180), samples=16)
    wm = B.render_hero_mask(os.path.join(OUT, "v11_blue_hour_window.png"), targets=[win], camera=cam,
                            resolution=(320, 180)) > 0.5
    sky_sel = np.zeros((180, 320), bool)
    sky_sel[:40, :] = True
    sky_rgb = st_new["img"][..., :3][sky_sel].mean(axis=0)
    sky_l = float(np.median(region_lum(st_new["img"], sky_sel)))
    win_rgb = st_new["img"][..., :3][wm].mean(axis=0)
    # v1 recipe for comparison: sun -3 deg at +2.0 EV (read as a bright daytime-cyan sky).
    B.light_rig("blue_hour", subject=[house], sun_elevation_deg=-3.0, exposure_offset=1.4)
    st_old = render_stats(os.path.join(OUT, "v11_blue_hour_v1.png"), res=(320, 180), samples=16)
    sky_old_l = float(np.median(region_lum(st_old["img"], sky_sel)))
    win_old = st_old["img"][..., :3][wm].mean(axis=0)

    def sat(rgb):
        return float((max(rgb) - min(rgb)) / max(max(rgb), 1e-6))

    print(f"     blue_hour sky sRGB {np.round(sky_rgb, 3)} lum p50 {sky_l:.3f} (v1 recipe {sky_old_l:.3f}); "
          f"window sRGB {np.round(win_rgb, 3)} sat {sat(win_rgb):.2f} (v1 {np.round(win_old, 3)} sat {sat(win_old):.2f})")
    check("blue_hour: sun -5.5 deg, ozone 2.2, exposure +0.6", abs(bh[0] + 5.5) < 1e-4
          and abs(bh[1] - 2.2) < 1e-6 and abs(bh[2] - 0.6) < 1e-6, str(bh))
    check("blue_hour: sky is deep twilight blue (B > 1.4 R, B > G)",
          sky_rgb[2] > 1.4 * sky_rgb[0] and sky_rgb[2] > sky_rgb[1], str(np.round(sky_rgb, 3)))
    check("blue_hour: sky stays moody dark (lum p50 0.03..0.32)", 0.03 < sky_l < 0.32, f"{sky_l:.3f}")
    check("blue_hour: at least ~1 stop darker than the v1 daytime-cyan recipe", sky_l < 0.7 * sky_old_l,
          f"{sky_l:.3f} vs v1 {sky_old_l:.3f}")
    check("blue_hour: 2700 K practical stays tungsten-amber (R > G > B), >= 1.6x the v1 saturation",
          win_rgb[0] > win_rgb[1] > win_rgb[2] and sat(win_rgb) > max(0.15, 1.6 * sat(win_old)),
          f"{np.round(win_rgb, 3)} sat {sat(win_rgb):.2f} vs v1 {sat(win_old):.2f}")

    # 11c. clear_glass: architectural glazing that passes shadow rays.
    g = B.create_material("V11_Glass", "clear_glass")
    gb = M._principled_of(g)
    gt = g.node_tree
    g_out = next(n for n in gt.nodes if n.bl_idname == "ShaderNodeOutputMaterial" and n.is_active_output)
    mix = g_out.inputs["Surface"].links[0].from_node
    check("clear_glass: Roughness 0.012, IOR 1.48, Transmission 1.0 (v2.0), Thin Wall, raytrace refraction",
          abs(gb.inputs["Roughness"].default_value - 0.012) < 1e-4 and abs(gb.inputs["IOR"].default_value - 1.48) < 1e-6
          and gb.inputs["Transmission Weight"].default_value == 1.0
          and gb.inputs["Thin Wall"].default_value is True and g.use_raytrace_refraction and g.thickness_mode == "SLAB")
    check("clear_glass: Mix(Is Shadow Ray: Principled | Transparent BSDF) -> Surface",
          mix.bl_idname == "ShaderNodeMixShader"
          and mix.inputs["Fac"].links[0].from_socket.name == "Is Shadow Ray"
          and mix.inputs[1].links[0].from_node == gb
          and mix.inputs[2].links[0].from_node.bl_idname == "ShaderNodeBsdfTransparent"
          and M._principled_of(g) == gb)
    g_off = B.create_material("V11_GlassNoShadow", "clear_glass", shadow_transparent=False)
    check("shadow_transparent=False -> plain Principled glass",
          not any(n.bl_idname == "ShaderNodeMixShader" for n in g_off.node_tree.nodes))
    g2 = B.create_material("V11_Glass", "clear_glass")  # rebuild in place: one mix, never stacked
    check("clear_glass rebuild keeps exactly one shadow mix",
          sum(n.bl_idname == "ShaderNodeMixShader" for n in g2.node_tree.nodes) == 1)

    B.new_scene(engine="CYCLES", quality="draft")
    M._world_flat(sc, (0.0, 0.0, 0.0), 0.0)
    ground = plane("GlassGround", (0, 0, 0))
    ground.scale = (4, 4, 1)
    B.material(ground, "matte_plaster")
    pane = plane("GlassPane", (0, 0, 0.4))
    pane.visible_camera = False
    # A small interior lamp above the glazing (the terrace light-pool case). A sun is not a fair
    # probe: its disc is as wide as the glass lobe, so Cycles BSDF-samples caustics through it.
    lamp = bpy.data.objects.new("V11Lamp", bpy.data.lights.new("V11Lamp", "POINT"))
    lamp.data.energy = 250.0
    lamp.data.shadow_soft_size = 0.03
    lamp.location = (0.0, 0.0, 1.6)
    B.link_to_collection(lamp, "LIGHTS")
    cam = add_camera(target=(0, 0, 0), loc=(0, -0.001, 3.0), lens=50.0)
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = 3.0

    def pane_ratio(mat_name, ref=None, **kw):
        B.material(pane, "clear_glass", name=mat_name, **kw)
        s_ = render_stats(os.path.join(OUT, f"v11_{mat_name}.png"), res=(160, 160), samples=16)
        c = s_["lum"][62:98, 62:98].mean()          # under the 1 m pane (centre 0.7 m)
        if ref is None:
            return float(c)
        return float(c / max(ref, 1e-6))

    pane.hide_render = True
    open_l = pane_ratio("V11_PaneHidden")  # same lamp, no pane at all
    pane.hide_render = False
    r_on = pane_ratio("V11_PaneShadowRays", ref=open_l)
    # v1 defaults: solid (non-thin-wall) glass, no shadow mix -> the pane shadows the terrace.
    r_v1 = pane_ratio("V11_PaneV1", ref=open_l, thin_wall=False, shadow_transparent=False)
    # The shadow mix alone (on solid glass, where Cycles itself blocks shadow rays) lets light through.
    r_mix = pane_ratio("V11_PaneSolidMix", ref=open_l, thin_wall=False)
    print(f"     clear_glass lamp light under pane / no pane: v1.1 {r_on:.3f}, v1 defaults {r_v1:.3f}, "
          f"solid+shadow mix {r_mix:.3f}")
    check("clear_glass: lamp light pools through the pane (80-112% of no pane; pane interreflection)",
          0.8 < r_on < 1.12, f"{r_on:.3f}")
    check("control: v1 defaults (solid glass, no shadow mix) pass measurably less light (>= 15 pts)",
          r_v1 < r_on - 0.15, f"{r_v1:.3f} vs {r_on:.3f}")
    check("Is Shadow Ray mix passes light even through solid glass", r_mix > 0.8, f"{r_mix:.3f}")

    # 11d. rubber_translucent / obsidian_magma / anodized_aluminum calibration values.
    rt = B.create_material("V11_Silicone", "rubber_translucent")
    rb = M._principled_of(rt)
    bc = rb.inputs["Base Color"].default_value
    rr = tuple(rt["blenduh_roughness_range"])
    check("rubber_translucent: smoky silicone (0.14, 0.15, 0.17), SSS 0.65 @ 8 mm, roughness 0.42",
          max(abs(a - b) for a, b in zip(bc[:3], (0.14, 0.15, 0.17))) < 1e-4
          and abs(rb.inputs["Subsurface Weight"].default_value - 0.65) < 1e-6
          and abs(rb.inputs["Subsurface Scale"].default_value - 0.008) < 1e-6
          and abs(0.5 * (rr[0] + rr[1]) - 0.42) < 1e-6 and lum(bc) < 0.2, f"{tuple(round(c, 3) for c in bc[:3])}")
    mg = B.create_material("V11_Magma", "obsidian_magma")
    mb = M._principled_of(mg)
    es_src = mb.inputs["Emission Strength"].links[0].from_node
    check("v3.0 obsidian_magma: #050507 glass (0.0015, 0.0015, 0.0021), IOR 1.52, coat 0.9 @ 0.02, "
          "roughness 0.04-0.09, emission 3.5",
          max(abs(a - b) for a, b in zip(mb.inputs["Base Color"].default_value[:3], (0.0015, 0.0015, 0.0021))) < 1e-5
          and abs(mb.inputs["IOR"].default_value - 1.52) < 1e-6
          and abs(mb.inputs["Coat Weight"].default_value - 0.9) < 1e-6
          and abs(mb.inputs["Coat Roughness"].default_value - 0.02) < 1e-6
          and es_src.bl_idname == "ShaderNodeMath" and abs(es_src.inputs[1].default_value - 3.5) < 1e-6
          and tuple(mg["blenduh_roughness_range"]) == (0.04, 0.09),
          f"base {tuple(round(c, 4) for c in mb.inputs['Base Color'].default_value[:3])}")
    an = B.create_material("V11_Anodized", "anodized_aluminum")
    bumps = [n for n in an.node_tree.nodes if n.bl_idname == "ShaderNodeBump"]
    check("anodized_aluminum: satin band 0.24-0.33, bump 0.012",
          abs(0.5 * sum(an["blenduh_roughness_range"]) - 0.28) < 1e-6
          and bumps and all(abs(b.inputs["Strength"].default_value - 0.012) < 1e-6 for b in bumps))

    # ------------------------------------------------------------------
    print("== 12. v2.0 look-dev calibration regressions (v1.1 blind visual eval)")
    from bpy_extras.object_utils import world_to_camera_view

    def slab(name, dims, loc):
        me = bpy.data.meshes.new(name)
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        for v_ in bm.verts:
            v_.co = Vector((v_.co.x * dims[0], v_.co.y * dims[1], v_.co.z * dims[2]))
        bm.to_mesh(me)
        bm.free()
        ob = bpy.data.objects.new(name, me)
        ob.location = loc
        B.link_to_collection(ob, "HERO")
        return ob

    def face_mask(cam_, pts, res_, shrink=0.15):
        """Pixel mask of a convex world-space polygon, shrunk toward its centre. Call it AFTER
        rendering at ``res_``: world_to_camera_view uses the scene's current render aspect."""
        w_, h_ = res_
        r_ = bpy.context.scene.render
        assert (r_.resolution_x, r_.resolution_y) == (w_, h_), "render at res_ before masking"
        c_ = sum(pts, Vector()) / len(pts)
        uv = [world_to_camera_view(bpy.context.scene, cam_, c_ + (p_ - c_) * (1.0 - shrink)) for p_ in pts]
        xy = np.array([(u.x * w_, (1.0 - u.y) * h_) for u in uv])
        cx, cy = xy.mean(axis=0)
        yy, xx = np.mgrid[0:h_, 0:w_]
        m_ = np.ones((h_, w_), bool)
        for i in range(len(xy)):
            a_, b_ = xy[i], xy[(i + 1) % len(xy)]
            side = (b_[0] - a_[0]) * (cy - a_[1]) - (b_[1] - a_[1]) * (cx - a_[0])  # centroid = inside
            cr = (b_[0] - a_[0]) * (yy + 0.5 - a_[1]) - (b_[1] - a_[1]) * (xx + 0.5 - a_[0])
            m_ &= cr * np.sign(side) >= 0
        return m_

    def gradient_falloff(light_obj, gaussian=False):
        """The Blenduh_GradFalloff MapRange if Geometry.Parametric -> ... -> Emission Strength.

        ``gaussian=True`` (v3.0 sheen card): To Min must be driven by exp(-r^2 / 2 sigma^2)."""
        t_ = light_obj.data.node_tree
        em_ = next((n for n in t_.nodes if n.bl_idname == "ShaderNodeEmission"), None)
        if em_ is None or not em_.inputs["Strength"].is_linked:
            return None
        mr_ = em_.inputs["Strength"].links[0].from_node
        par = [n for n in [mr_] + list(t_.nodes) if n.bl_idname == "ShaderNodeNewGeometry"
               and n.outputs["Parametric"].is_linked]
        ok_ = (mr_.bl_idname == "ShaderNodeMapRange" and mr_.interpolation_type == "SMOOTHSTEP" and mr_.clamp
               and mr_.inputs["To Max"].default_value == 0.0 and par and mr_.inputs["Value"].is_linked)
        if gaussian:
            ex_ = mr_.inputs["To Min"].links[0].from_node if mr_.inputs["To Min"].is_linked else None
            ok_ = ok_ and ex_ is not None and ex_.operation == "EXPONENT" \
                and ex_.inputs[0].links[0].from_node.inputs[1].default_value < 0.0
        else:
            ok_ = ok_ and not mr_.inputs["To Min"].is_linked and mr_.inputs["To Min"].default_value == 1.0
        return mr_ if ok_ else None

    # 12a. clear_glass: Transmission 1.0 -> no diffuse haze. A front-lit pane against black,
    # lit OFF its mirror direction, shows only diffuse scatter (v1.1 0.96 = 4% milky base).
    B.new_scene(engine="CYCLES", quality="draft")
    M._world_flat(sc, (0.0, 0.0, 0.0), 0.0)
    me_ = bpy.data.meshes.new("HazePane")
    me_.from_pydata([(-.5, 0, 0), (.5, 0, 0), (.5, 0, 1), (-.5, 0, 1)], [], [(0, 1, 2, 3)])
    me_.update()
    hpane = bpy.data.objects.new("HazePane", me_)
    B.link_to_collection(hpane, "HERO")
    flood = bpy.data.objects.new("HazeFlood", bpy.data.lights.new("HazeFlood", "AREA"))
    flood.data.energy = 400.0
    flood.data.size = 1.5
    flood.location = (-2.2, -1.4, 0.5)  # camera side, 60 deg off axis: its mirror image misses the lens
    flood.rotation_euler = (Vector((0, 0, 0.5)) - flood.location).to_track_quat("-Z", "Y").to_euler()
    B.link_to_collection(flood, "LIGHTS")
    hcam = add_camera(target=(0, 0, 0.5), loc=(0, -2.6, 0.5), lens=50.0)
    hz = {}
    for tag, kw in (("v2", {}), ("v11", {"transmission_weight": 0.96})):
        B.material(hpane, "clear_glass", name=f"V2_Haze_{tag}", **kw)
        s_ = render_stats(os.path.join(OUT, f"v2_glass_haze_{tag}.png"), res=(160, 160), samples=32)
        pm = face_mask(hcam, [Vector(p_) for p_ in ((-.5, 0, 0), (.5, 0, 0), (.5, 0, 1), (-.5, 0, 1))], (160, 160))
        hz[tag] = float(s_["lum"][pm].mean())
    print(f"     clear_glass off-specular haze: v2.0 {hz['v2']:.4f} vs v1.1 (0.96) {hz['v11']:.4f}")
    check("v2.0 clear_glass: no milky diffuse haze (pane lum < 0.01 and < 1/4 of v1.1's 0.96)",
          hz["v2"] < 0.01 and hz["v2"] < 0.25 * hz["v11"] and hz["v11"] > 0.02, f"{hz}")

    # 12b. softbox_product overhead grazing sheen card: flat anodized top plate reads silver.
    B.new_scene(engine="CYCLES", quality="draft")
    plate = slab("TopPlate", (0.6, 0.4, 0.04), (0, 0, 0.12))
    B.material(plate, "anodized_aluminum")
    B.backdrop("sweep", subject=plate)
    pcam = add_camera(target=(0, 0, 0.12), loc=(0, -1.6, 0.75), lens=50.0)
    rig = B.light_rig("softbox_product", subject=plate)
    top = {o.name: o for o in rig["lights"]}["BlenduhLight_Top"]
    top_pt = Vector((0.0, 0.0, 0.14))
    d_cam = top_pt - pcam.location
    mirror = Vector((d_cam.x, d_cam.y, -d_cam.z)).normalized()
    card_dir = (top.location - top_pt).normalized()
    ang = math.degrees(mirror.angle(card_dir))
    lift = math.degrees(math.asin(card_dir.z) - math.asin(mirror.z))
    lk = top.light_linking
    check("v3.0 softbox: overhead sheen card = AREA rectangle lifted 3 deg above the camera's mirror ray",
          top.data.type == "AREA" and top.data.shape == "RECTANGLE" and top.get("blenduh_role") == "sheen_card"
          and abs(ang - M._SHEEN_LIFT_DEG) < 0.5 and abs(lift - M._SHEEN_LIFT_DEG) < 0.5 and not top.visible_camera,
          f"mirror-ray offset {ang:.2f} deg, lift {lift:+.2f} deg")
    check("v3.0 softbox: sheen card is a windowed Gaussian (Parametric -> exp(-r^2/2s^2) x SMOOTHSTEP -> Strength)",
          gradient_falloff(top, gaussian=True) is not None and abs(top["blenduh_gradient_sigma"] - 0.55) < 1e-6)
    check("v2.0 softbox: sheen card hero-linked + shadow-linked (backdrop neither lit nor blocking)",
          lk.receiver_collection is not None and lk.blocker_collection is lk.receiver_collection
          and set(o.name for o in lk.receiver_collection.objects) == {"TopPlate"})
    res_ = (400, 300)
    top_quad = [Vector((x_, y_, 0.14)) for x_, y_ in ((-0.3, -0.2), (0.3, -0.2), (0.3, 0.2), (-0.3, 0.2))]
    st_on = render_stats(os.path.join(OUT, "v2_softbox_sheen_plate.png"), res=res_, samples=48)
    tm = face_mask(pcam, top_quad, res_)
    top.hide_render = True
    st_off = render_stats(os.path.join(OUT, "v2_softbox_no_sheen_plate.png"), res=res_, samples=48)
    top.hide_render = False
    t_on, t_off = st_on["lum"][tm], st_off["lum"][tm]
    gx = np.abs(np.diff(st_on["lum"], axis=1))[tm[:, 1:] & tm[:, :-1]]
    back = st_on["lum"][: int(0.25 * res_[1]), :]
    on50, off50 = float(np.median(t_on)), float(np.median(t_off))
    print(f"     sheen plate: top p50 {on50:.3f} (card hidden {off50:.3f}) p5..p95 "
          f"{np.percentile(t_on, 5):.3f}..{np.percentile(t_on, 95):.3f} grad p99 {np.percentile(gx, 99):.4f} "
          f"backdrop p50 {np.median(back):.3f}")
    rgb_top = st_on["img"][..., :3][tm].mean(axis=0)
    check("v2.0 softbox: flat anodized top plate reads sleek silver (p50 0.6-0.9, +0.15 over no card, neutral)",
          0.6 < on50 < 0.9 and on50 > off50 + 0.15 and float(rgb_top.max() - rgb_top.min()) < 0.05,
          f"p50 {on50:.3f} vs {off50:.3f} rgb {np.round(rgb_top, 3)}")
    check("v2.0 softbox: smooth studio gradient, no hard card edges (visible spread, pixel step p99 < 0.03)",
          float(np.percentile(t_on, 95) - np.percentile(t_on, 5)) > 0.08 and float(np.percentile(gx, 99)) < 0.03,
          f"spread {np.percentile(t_on, 95) - np.percentile(t_on, 5):.3f} step {np.percentile(gx, 99):.4f}")
    check("v2.0 softbox: backdrop stays rich dark (p50 < 0.12)", float(np.median(back)) < 0.12,
          f"{np.median(back):.3f}")
    check("v2.0 softbox: audit_lighting ok", B.audit_lighting(subject=plate)["ok"])

    # 12c. anodized_aluminum wear=0.12, smudge=0.1: clean metal, never blotchy brown patches.
    B.material(plate, "anodized_aluminum", name="V2_AnodizedWorn", wear=0.12, smudge=0.1)
    wmat = plate.material_slots[0].material
    wt_ = wmat.node_tree
    screens = [n for n in wt_.nodes if n.bl_idname == "ShaderNodeMix" and n.blend_type == "SCREEN"]
    ao_in = [n for n in wt_.nodes if n.bl_idname == "ShaderNodeAmbientOcclusion"]
    wbumps = [n for n in wt_.nodes if n.bl_idname == "ShaderNodeBump"]
    check("v2.0 metallic wear/smudge: no SCREEN-white chips, no AO-inside grime, no wear bump",
          wmat["blenduh_imperfections"] == "textures" and not screens and not ao_in
          and len(wbumps) == 1 and abs(wbumps[0].inputs["Strength"].default_value - 0.012) < 1e-6,
          f"{len(screens)} screens, {len(ao_in)} AO, {len(wbumps)} bumps")
    st_w = render_stats(os.path.join(OUT, "v2_anodized_worn_plate.png"), res=res_, samples=48)
    front_quad = [Vector((x_, -0.2, z_)) for x_, z_ in ((-0.3, 0.10), (0.3, 0.10), (0.3, 0.14), (-0.3, 0.14))]
    fm = face_mask(pcam, front_quad, res_, shrink=0.25)
    w_top, w_front, c_front = st_w["lum"][tm], st_w["lum"][fm], st_on["lum"][fm]
    rgb_w = st_w["img"][..., :3][tm].mean(axis=0)
    print(f"     anodized worn: top p50 {np.median(w_top):.3f} std {w_top.std():.4f} (clean {t_on.std():.4f}) "
          f"front std {w_front.std():.4f} (clean {c_front.std():.4f}) rgb {np.round(rgb_w, 3)}")
    check("v2.0 metallic wear/smudge: flat top stays clean silver (p50 within 0.03, std <= 1.25x clean, "
          "same neutral colour)",
          abs(float(np.median(w_top)) - on50) < 0.03 and w_top.std() <= 1.25 * t_on.std() + 1e-3
          and float(np.abs(rgb_w - rgb_top).max()) < 0.03, f"rgb {np.round(rgb_w, 3)} vs {np.round(rgb_top, 3)}")
    check("v2.0 metallic wear/smudge: no blotches on the thin front face (std <= 1.5x clean + 0.01)",
          w_front.std() <= 1.5 * c_front.std() + 0.01, f"{w_front.std():.4f} vs {c_front.std():.4f}")

    # 12d. dramatic_rim soft-gradient cards + preserve_exposure.
    B.new_scene(engine="CYCLES", quality="draft")
    ball2 = uv_sphere("RimBall", (0, 0, 0.5), 0.5)
    sc.view_settings.exposure = 0.7
    rig = B.light_rig("dramatic_rim", subject=ball2)
    areas = [o for o in rig["lights"] if o.type == "LIGHT" and o.data.type == "AREA"]
    check("v2.0 dramatic_rim: rim, kicker and key are soft radial-gradient cards",
          len(areas) == 3 and all(gradient_falloff(o) is not None for o in areas), str([o.name for o in areas]))
    check("dramatic_rim default resets exposure to the preset baseline (0 EV)",
          abs(sc.view_settings.exposure) < 1e-6 and rig["exposure_preserved"] is False)
    sc.view_settings.exposure = 0.7
    rig = B.light_rig("dramatic_rim", subject=ball2, preserve_exposure=True)
    check("v2.0 light_rig(preserve_exposure=True) keeps the manual exposure",
          abs(sc.view_settings.exposure - 0.7) < 1e-6 and rig["exposure_preserved"] is True
          and abs(rig["exposure"] - 0.7) < 1e-6)
    rig = B.light_rig("dramatic_rim", subject=ball2, preserve_exposure=True, exposure_offset=0.3)
    check("preserve_exposure + exposure_offset adds on top of the kept exposure",
          abs(sc.view_settings.exposure - 1.0) < 1e-6, f"{sc.view_settings.exposure:+.3f}")
    sc.view_settings.exposure = -1.2
    B.light_rig("daylight_arch", subject=ball2, preserve_exposure=True)
    check("preserve_exposure also skips the calibrated sky exposure", abs(sc.view_settings.exposure + 1.2) < 1e-6)
    B.light_rig("daylight_arch", subject=ball2)
    check("sky rig without preserve_exposure still sets -4.3 EV", abs(sc.view_settings.exposure + 4.3) < 1e-6)

    # ------------------------------------------------------------------
    print("== 13. v3.0 look-dev fixes + HDRI rig (v2.0 blind visual eval)")

    def bevel_box(name, dims, loc, width=0.004):
        ob = slab(name, dims, loc)
        bv = ob.modifiers.new("Bevel", "BEVEL")
        bv.width, bv.segments, bv.limit_method = width, 3, "ANGLE"
        return ob

    def knob(name, loc):
        me = bpy.data.meshes.new(name)
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=True, segments=48, radius1=0.009, radius2=0.009, depth=0.012)
        bm.to_mesh(me)
        bm.free()
        ob = bpy.data.objects.new(name, me)
        ob.location = loc
        B.link_to_collection(ob, "HERO")
        B.set_smooth_shading(ob)
        bv = ob.modifiers.new("Bevel", "BEVEL")
        bv.width, bv.segments, bv.limit_method = 0.0015, 3, "ANGLE"
        return ob

    def clip_frac(img, mask):
        return float((img[..., :3].max(axis=-1)[mask] >= 0.98).mean())

    # 13a. softbox_product sheen card: dark chamfered anodized slab (#242830) + knobs never clip,
    # top plate keeps a satin roll-off; the card's peak is 35-45% softer than v2.0.
    B.new_scene(engine="CYCLES", quality="draft")
    sb = bevel_box("SynthSlab", (0.24, 0.09, 0.02), (0, 0, 0.01))
    knobs = [knob(f"SynthKnob{i}", (-0.08 + i * 0.035, 0.015, 0.026)) for i in range(4)]
    hero = [sb] + knobs
    B.material(sb, "anodized_aluminum", color="#242830")
    B.material(knobs, "anodized_aluminum", color="#242830")
    B.backdrop("sweep", subject=hero)
    scam = add_camera(target=(0, 0, 0.012), loc=(0.16, -0.30, 0.26), lens=50.0)
    rig = B.light_rig("softbox_product", subject=hero)
    L = {o.name: o for o in rig["lights"]}
    top = L["BlenduhLight_Top"]
    k_ = rig["scale"]
    top_pt = Vector((rig["center"][0], rig["center"][1], rig["subject_bounds"][1][2]))
    peak = top.data.energy / (top.data.size * top.data.size_y)
    peak_v2 = M._SHEEN_V2_WATTS * M._STUDIO_GAIN / (M._SHEEN_V2_SIZE[0] * M._SHEEN_V2_SIZE[1])
    dist = (top.location - top_pt).length / k_
    check("v3.0 softbox: sheen card pulled back (2.8 vs 2.3 x diag), wider, peak radiance 35-45% softer",
          abs(dist - 2.8) < 1e-3 and top.data.size > 1.8 * k_ and 0.55 <= peak / peak_v2 <= 0.65,
          f"dist {dist:.3f} x diag, peak {peak / peak_v2:.3f} x v2.0")
    res_ = (640, 400)
    st_d = render_stats(os.path.join(OUT, "v3_softbox_dark_slab.png"), res=res_, samples=64)
    hm = B.render_hero_mask(os.path.join(OUT, "v3_softbox_dark_slab_mask.png"), targets=hero, camera=scam,
                            resolution=res_) > 0.5
    km = B.render_hero_mask(os.path.join(OUT, "v3_softbox_dark_knobs_mask.png"), targets=knobs, camera=scam,
                            resolution=res_) > 0.5
    bpy.context.scene.render.resolution_x, bpy.context.scene.render.resolution_y = res_
    km_d = km.copy()  # knobs + their contact shadows / reflections: excluded from the plate gradient
    for dy_ in range(-6, 7, 2):
        for dx_ in range(-6, 7, 2):
            km_d |= np.roll(np.roll(km, dy_, axis=0), dx_, axis=1)
    km_d |= np.roll(km_d, 14, axis=0)  # the knob's reflection / shadow falls just below it
    tmask = face_mask(scam, [Vector((x_, y_, 0.02)) for x_, y_ in
                             ((-0.12, -0.045), (0.12, -0.045), (0.12, 0.045), (-0.12, 0.045))], res_, shrink=0.12) & ~km_d
    tp = st_d["lum"][tmask]
    gx = np.abs(np.diff(st_d["lum"], axis=1))[tmask[:, 1:] & tmask[:, :-1]]
    cf = clip_frac(st_d["img"], hm)
    print(f"     dark slab: hero clip {cf:.4f}  top p5 {np.percentile(tp, 5):.3f} p50 {np.median(tp):.3f} "
          f"p95 {np.percentile(tp, 95):.3f}  step p99 {np.percentile(gx, 99):.4f}")
    check("v3.0 softbox: dark chamfered #242830 slab + knobs, ZERO white clipping (clip_frac < 0.005)",
          cf < 0.005 and hm.sum() > 5000, f"{cf:.4f} over {hm.sum()} px")
    check("v3.0 softbox: dark top plate keeps a rich metallic roll-off (p95 - p5 > 0.15, p95 0.2-0.6, smooth)",
          float(np.percentile(tp, 95) - np.percentile(tp, 5)) > 0.15 and 0.2 < float(np.percentile(tp, 95)) < 0.6
          and float(np.percentile(gx, 99)) < 0.05,
          f"p5 {np.percentile(tp, 5):.3f} p95 {np.percentile(tp, 95):.3f}")
    # Sheen-card-only renders on the bright default anodized finish: v3.0 vs the v2.0 card.
    B.material(sb, "anodized_aluminum", name="V3_SilverSlab")
    sheen_only = {}
    v3_consts = {n_: getattr(M, n_) for n_ in ("_SHEEN_LIFT_DEG", "_SHEEN_SIGMA", "_SHEEN_WATTS",
                                               "_SHEEN_SIZE", "_SHEEN_DIST")}
    v2_consts = {"_SHEEN_LIFT_DEG": 0.0, "_SHEEN_SIGMA": None, "_SHEEN_WATTS": 40.0,
                 "_SHEEN_SIZE": (1.8, 1.1), "_SHEEN_DIST": 2.3}
    for tag, consts in (("v2", v2_consts), ("v3", v3_consts)):
        for n_, v_ in consts.items():
            setattr(M, n_, v_)
        r_ = B.light_rig("softbox_product", subject=hero)
        for o in r_["lights"]:
            if o.type == "LIGHT" and o.name != "BlenduhLight_Top":
                o.hide_render = True
        st_ = render_stats(os.path.join(OUT, f"v3_sheen_only_{tag}.png"), res=res_, samples=64)
        sheen_only[tag] = (float(np.percentile(st_["lum"][tmask], 99)), clip_frac(st_["img"], hm),
                           float(np.median(st_["lum"][tmask])))
    for n_, v_ in v3_consts.items():
        setattr(M, n_, v_)
    B.light_rig("softbox_product", subject=hero)
    print(f"     sheen card only on silver top plate (p99, clip, p50): v2.0 {np.round(sheen_only['v2'], 3)} "
          f"v3.0 {np.round(sheen_only['v3'], 3)}")
    check("v3.0 softbox: sheen card highlight peak visibly softer than v2.0 on bright anodized (p99 -0.05+), "
          "still a satin silver sheen (p50 > 0.35), never clips",
          sheen_only["v3"][0] < sheen_only["v2"][0] - 0.05 and sheen_only["v3"][2] > 0.35 and sheen_only["v3"][1] == 0.0,
          f"v2 {np.round(sheen_only['v2'], 3)} v3 {np.round(sheen_only['v3'], 3)}")

    # 13b. blue_hour photographic grade: saturation / horizon_warmth mood controls.
    B.new_scene(engine="CYCLES", quality="draft")
    house = cube("HouseProxy", (0, 0, 0.5), 1.0)
    B.material(house, "concrete")
    gnd = B.backdrop("ground", color="#5a5a58", subject=[house])
    bcam = add_camera(target=(0, 0, 1.6), loc=(0.8, -5.0, 0.9), lens=24.0)
    rig = B.light_rig("blue_hour", subject=[house])
    rig = B.light_rig("blue_hour", subject=[house])  # idempotent rerun
    wt = bpy.context.scene.world.node_tree
    hs_nodes = [n for n in wt.nodes if n.bl_idname == "ShaderNodeHueSaturation"]
    band = wt.nodes.get("Blenduh_SkyHorizonBand")
    bg = next(n for n in wt.nodes if n.bl_idname == "ShaderNodeBackground")
    check("v3.0 blue_hour: Sky -> Hue/Saturation 0.72 -> warm horizon band 0.20 -> Background (rerun-safe)",
          len(hs_nodes) == 1 and abs(hs_nodes[0].inputs["Saturation"].default_value - 0.72) < 1e-6
          and hs_nodes[0].inputs["Color"].links[0].from_node == rig["sky"]
          and band is not None and abs(band.inputs["To Min"].default_value - 0.20) < 1e-6
          and bg.inputs["Color"].is_linked and bg.inputs["Color"].links[0].from_node.name == "Blenduh_SkyHorizonWarmth"
          and abs(bpy.context.scene.world["blenduh_sky_saturation"] - 0.72) < 1e-6)
    res_ = (480, 270)
    sky_m = None
    sky_stats = {}
    for tag, kw in (("raw", {"saturation": 1.0, "horizon_warmth": 0.0}), ("default", {}),
                    ("subtle", {"saturation": 0.5, "horizon_warmth": 0.1}),
                    ("rich_cold", {"saturation": 0.95, "horizon_warmth": 0.0}),
                    ("rich", {"saturation": 0.95, "horizon_warmth": 0.45})):
        r_ = B.light_rig("blue_hour", subject=[house], **kw)
        st_ = render_stats(os.path.join(OUT, f"v3_blue_hour_{tag}.png"), res=res_, samples=24)
        if sky_m is None:
            sky_m = B.render_hero_mask(os.path.join(OUT, "v3_blue_hour_mask.png"), targets=[house, gnd],
                                       camera=bcam, resolution=res_) < 0.5
            sky_rows = np.where(sky_m.mean(axis=1) > 0.5)[0]
            zen_sel = np.zeros_like(sky_m)
            zen_sel[:30] = True
            hor_sel = np.zeros_like(sky_m)
            hor_sel[sky_rows[-24:-8]] = True  # low sky, above the scattering model's dark horizon line
            zen_sel &= sky_m
            hor_sel &= sky_m
        im_ = st_["img"][..., :3]
        zen, hor = im_[zen_sel].mean(axis=0), im_[hor_sel].mean(axis=0)
        sky_stats[tag] = (zen, hor)
        print(f"     blue_hour {tag:9s} zenith sRGB {np.round(zen, 3)} sat {sat(zen):.2f} | "
              f"horizon sRGB {np.round(hor, 3)} sat {sat(hor):.2f} R/B {hor[0] / hor[2]:.3f}")
    zr, hr = sky_stats["raw"]
    zd, hd = sky_stats["default"]
    check("v2.0 raw sky really was saturated cobalt (zenith R ~ 0, sat > 0.9)", zr[0] < 0.03 and sat(zr) > 0.9,
          str(np.round(zr, 3)))
    check("v3.0 blue_hour default: muted slate-indigo zenith (sat 0.45-0.75, B > G > R, R >= 0.08)",
          0.45 < sat(zd) < 0.75 and zd[2] > zd[1] > zd[0] >= 0.08 and zd[2] > 1.4 * zd[0], str(np.round(zd, 3)))
    check("v3.0 blue_hour default: brighter, paler, faintly warmer low sky (photographic twilight gradient)",
          lum(hd) > lum(zd) and sat(hd) < sat(zd) and hd[0] / hd[2] > zd[0] / zd[2] + 0.03,
          f"zenith {np.round(zd, 3)} horizon {np.round(hd, 3)}")
    check("v3.0 blue_hour: saturation= dials mood (subtle < default < rich)",
          sat(sky_stats["subtle"][0]) < sat(zd) - 0.1 < sat(sky_stats["rich"][0]) - 0.2,
          f"{sat(sky_stats['subtle'][0]):.2f} < {sat(zd):.2f} < {sat(sky_stats['rich'][0]):.2f}")
    hc, hw = sky_stats["rich_cold"][1], sky_stats["rich"][1]
    check("v3.0 blue_hour: horizon_warmth= warms the horizon band only (R/B up, zenith unchanged)",
          hw[0] / hw[2] > hc[0] / hc[2] + 0.08
          and float(np.abs(sky_stats["rich"][0] - sky_stats["rich_cold"][0]).max()) < 0.01,
          f"R/B {hc[0] / hc[2]:.3f} -> {hw[0] / hw[2]:.3f}")
    B.light_rig("daylight_arch", subject=[house])
    check("non-blue_hour skies stay ungraded (no Hue/Saturation, tags cleared)",
          not any(n.bl_idname == "ShaderNodeHueSaturation" for n in bpy.context.scene.world.node_tree.nodes)
          and "blenduh_sky_saturation" not in bpy.context.scene.world)

    # 13c. light_rig("hdri"): packed procedural studio IBL + real .exr / .hdr / .png files.
    B.new_scene(engine="CYCLES", quality="draft")
    chrome = uv_sphere("HdriChrome", (-0.3, 0, 0.25), 0.25)
    grey = uv_sphere("HdriGrey", (0.3, 0, 0.25), 0.25)
    B.material(chrome, "mirror_chrome")
    B.material(grey, "plastic_matte", color=(0.18, 0.18, 0.18))
    B.backdrop("ground", color="#3a3a3a", subject=[chrome, grey])
    hcam = add_camera(target=(0, 0, 0.25), loc=(0, -3.0, 0.7), lens=50.0)
    sc = bpy.context.scene
    n_worlds = len(bpy.data.worlds)
    sc.view_settings.exposure = 1.3
    rig = B.light_rig("hdri", subject=[chrome, grey])
    img = bpy.data.images[rig["hdri"]["image"]]
    wt = sc.world.node_tree
    env = wt.nodes["Blenduh_HDRI"]
    mp = env.inputs["Vector"].links[0].from_node
    bgl = env.outputs["Color"].links[0].to_node
    out_w = next(n for n in wt.nodes if n.bl_idname == "ShaderNodeOutputWorld")
    check("hdri: procedural studio_soft IBL = packed float32 2:1 Linear Rec.709 image",
          rig["world_kind"] == "hdri" and rig["hdri"]["source"] == "procedural:studio_soft" and rig["hdri"]["packed"]
          and img.is_float and tuple(img.size) == (1024, 512) and img.colorspace_settings.name == "Linear Rec.709"
          and img.packed_file is not None and not rig["lights"])
    check("hdri: TexCoord.Generated -> Mapping (Z rot) -> Environment -> Background -> World Output",
          mp.bl_idname == "ShaderNodeMapping" and mp.inputs["Vector"].links[0].from_socket.name == "Generated"
          and mp.inputs["Rotation"].default_value[2] == 0.0 and env.image == img
          and bgl.bl_idname == "ShaderNodeBackground" and out_w.inputs["Surface"].links[0].from_node == bgl)
    check("hdri: default resets exposure to the 0 EV baseline", abs(sc.view_settings.exposure) < 1e-6)
    px = np.empty(1024 * 512 * 4, np.float32)
    img.pixels.foreach_get(px)
    px = px.reshape(512, 1024, 4)
    lum_px = lum((px[..., 0], px[..., 1], px[..., 2]))
    key_px = px[lum_px > 5.0]
    check("hdri: high dynamic range studio (warm key > 5, dark floor < 0.05, soft dome 0.3-0.6)",
          float(lum_px.max()) > 8.0 and key_px.size and float(key_px[:, 0].mean()) > float(key_px[:, 2].mean())
          and float(lum_px[:200].max()) < 0.05 and 0.3 < float(lum_px[-5:].mean()) < 0.6,
          f"max {lum_px.max():.2f} floor {lum_px[:200].max():.3f} zenith {lum_px[-5:].mean():.3f}")
    rig2 = B.light_rig("hdri", subject=[chrome, grey], preserve_exposure=True, exposure_offset=0.5)
    check("hdri: rerun reuses the packed image + world (no .001), preserve_exposure + offset",
          rig2["hdri"]["image"] == img.name and not any(i.name.startswith(img.name + ".") for i in bpy.data.images)
          and len(bpy.data.worlds) == n_worlds and abs(sc.view_settings.exposure - 0.5) < 1e-6)
    B.light_rig("hdri", subject=[chrome, grey], exposure_offset=0.5)
    check("hdri: exposure_offset on the 0 EV baseline", abs(sc.view_settings.exposure - 0.5) < 1e-6)
    B.light_rig("hdri", subject=[chrome, grey])
    res_ = (400, 240)
    st_h = render_stats(os.path.join(OUT, "v3_hdri_procedural.png"), res=res_, samples=48)
    cm = B.render_hero_mask(os.path.join(OUT, "v3_hdri_chrome_mask.png"), targets=[chrome], camera=hcam,
                            resolution=res_) > 0.5
    gm = B.render_hero_mask(os.path.join(OUT, "v3_hdri_grey_mask.png"), targets=[grey], camera=hcam,
                            resolution=res_) > 0.5
    c_l, g_l = st_h["lum"][cm], st_h["lum"][gm]
    c_hot = st_h["img"][..., :3][cm & (st_h["lum"] > np.percentile(c_l, 98))].mean(axis=0)
    print(f"     hdri procedural: chrome p50 {np.median(c_l):.3f} p95 {np.percentile(c_l, 95):.3f} hot {np.round(c_hot, 3)} "
          f"| grey p50 {np.median(g_l):.3f} p95 {np.percentile(g_l, 95):.3f} clip {clip_frac(st_h['img'], gm):.4f}")
    check("hdri: chrome shows clean studio reflections (dome + warm key highlight, dark floor)",
          float(np.percentile(c_l, 95)) > 0.6 and float(np.percentile(c_l, 5)) < 0.15 and c_hot[0] > c_hot[2],
          f"p5 {np.percentile(c_l, 5):.3f} p95 {np.percentile(c_l, 95):.3f} hot {np.round(c_hot, 3)}")
    check("hdri: 18% grey ball exposed for 0 EV (p50 0.15-0.6, no clipping)",
          0.15 < float(np.median(g_l)) < 0.6 and clip_frac(st_h["img"], gm) == 0.0, f"{np.median(g_l):.3f}")
    check("hdri: audit_lighting ok (world kind hdri)",
          B.audit_lighting(subject=[chrome, grey])["ok"] and M._world_info(sc)["kind"] == "hdri")

    # Real files: a dim dome + a bright RED panel at azimuth +90 (camera-left, -X), elevation 20.
    def write_hdri(path, fmt, w=256, h=128):
        u = (np.arange(w) + 0.5) / w
        v = (np.arange(h) + 0.5) / h
        ph = (0.5 - u) * 2.0 * math.pi  # Blender: u = 0.5 - atan2(y, x) / 2pi
        th = (v - 0.5) * math.pi
        x_ = np.cos(th)[:, None] * np.cos(ph)[None, :]
        y_ = np.cos(th)[:, None] * np.sin(ph)[None, :]
        z_ = np.broadcast_to(np.sin(th)[:, None], x_.shape)
        a_ = np.zeros((h, w, 4), np.float32)
        a_[..., :3] = np.where(z_[..., None] > 0, 0.25, 0.03)
        d_ = np.stack([x_, y_, z_], axis=-1) @ np.array([-math.cos(math.radians(20)), 0.0, math.sin(math.radians(20))])
        a_[d_ > math.cos(math.radians(14))] = (2.5, 0.05, 0.03, 1.0)  # stays red under AgX
        a_[..., 3] = 1.0
        if fmt == "PNG":
            B.save_rgba_u8_png((np.clip(a_[::-1], 0, 1) ** (1 / 2.2) * 255).astype(np.uint8), path)
            return path
        im_ = bpy.data.images.new("TmpHdriWrite", w, h, alpha=False, float_buffer=True)
        im_.pixels.foreach_set(a_.ravel())
        im_.filepath_raw = path
        im_.file_format = fmt
        im_.save()
        bpy.data.images.remove(im_)
        return path

    exr = write_hdri(os.path.join(OUT, "v3_test_ibl.exr"), "OPEN_EXR")
    hdr = write_hdri(os.path.join(OUT, "v3_test_ibl.hdr"), "HDR")
    png = write_hdri(os.path.join(OUT, "v3_test_ibl.png"), "PNG")

    def red_side(tag, **kw):
        r_ = B.light_rig("hdri", subject=[chrome, grey], **kw)
        st_ = render_stats(os.path.join(OUT, f"v3_hdri_{tag}.png"), res=res_, samples=32)
        im_ = st_["img"]
        red = cm & (im_[..., 0] > 0.4) & (im_[..., 0] > 1.6 * im_[..., 1])
        ys, xs = np.nonzero(cm)
        cx = xs.mean()
        side = float(np.nonzero(red)[1].mean() - cx) if red.sum() else 0.0
        return r_, st_, int(red.sum()), side

    r_e, st_e, n_e, side_e = red_side("exr_rot0", path=exr)
    ie = bpy.data.images[r_e["hdri"]["image"]]
    r_e2, _, _, _ = red_side("exr_rot0_again", path=exr)
    check("hdri path=.exr: loaded via images.load(check_existing) as Linear Rec.709, no duplicate on rerun",
          os.path.samefile(bpy.path.abspath(ie.filepath), exr) and ie.colorspace_settings.name == "Linear Rec.709"
          and r_e["hdri"]["error"] is None and r_e2["hdri"]["image"] == ie.name
          and sum(1 for i in bpy.data.images if os.path.basename(i.filepath) == "v3_test_ibl.exr") == 1)
    r_r, st_r, n_r, side_r = red_side("exr_rot180", path=exr, rotation_deg=180.0)
    mp = bpy.context.scene.world.node_tree.nodes["Blenduh_HDRIMapping"]
    print(f"     hdri .exr red panel on chrome: rot 0 -> {n_e} px at dx {side_e:+.1f}; rot 180 -> {n_r} px at dx {side_r:+.1f}")
    check("hdri: camera-left (-X) red panel reflects on the chrome's left; rotation_deg=180 swings it right",
          n_e > 30 and n_r > 30 and side_e < -10.0 and side_r > 10.0
          and abs(mp.inputs["Rotation"].default_value[2] - math.pi) < 1e-6, f"{side_e:+.1f} -> {side_r:+.1f}")
    r_hid, st_hid, n_hid, side_hid = red_side("exr_hidden", path=exr, background_visible=False)
    wt = bpy.context.scene.world.node_tree
    mixw = wt.nodes.get("Blenduh_HDRICameraMix")
    bg_rows = st_hid["img"][:25, :, :3].mean(axis=(0, 1))
    bg_vis = st_e["img"][:25, :, :3].mean(axis=(0, 1))
    check("hdri background_visible=False: Is Camera Ray mix hides the HDRI from the camera",
          mixw is not None and mixw.inputs["Fac"].links[0].from_socket.name == "Is Camera Ray"
          and mixw.inputs[1].links[0].from_node.name == "Blenduh_HDRILight"
          and lum(bg_rows) < 0.08 and lum(bg_vis) > 0.2 and r_hid["hdri"]["background_visible"] is False,
          f"backdrop {np.round(bg_rows, 3)} vs visible {np.round(bg_vis, 3)}")
    check("hdri background_visible=False keeps full IBL lighting + reflections (chrome / grey unchanged)",
          abs(n_hid - n_e) <= 0.15 * n_e and abs(float(np.median(st_hid["lum"][gm])) - float(np.median(st_e["lum"][gm]))) < 0.02,
          f"red px {n_hid} vs {n_e}")
    B.light_rig("hdri", subject=[chrome, grey], path=exr, background_color="#2a3a5a")
    st_bc = render_stats(os.path.join(OUT, "v3_hdri_bgcolor.png"), res=res_, samples=8)
    bc = st_bc["img"][:25, :, :3].mean(axis=(0, 1))
    check("hdri background_color= shows that colour to the camera", bc[2] > bc[0] + 0.05, str(np.round(bc, 3)))
    r_h = B.light_rig("hdri", subject=[chrome, grey], path=hdr, strength=0.5)
    ih = bpy.data.images[r_h["hdri"]["image"]]
    check("hdri path=.hdr: Linear Rec.709, strength= drives the Background",
          ih.colorspace_settings.name == "Linear Rec.709"
          and abs(bpy.context.scene.world.node_tree.nodes["Blenduh_HDRILight"].inputs["Strength"].default_value - 0.5) < 1e-6)
    r_p = B.light_rig("hdri", subject=[chrome, grey], path=png)
    check("hdri path=.png: LDR equirect loads as sRGB",
          bpy.data.images[r_p["hdri"]["image"]].colorspace_settings.name == "sRGB")
    r_f = B.light_rig("hdri", subject=[chrome, grey], path=os.path.join(OUT, "missing_studio.exr"))
    check("hdri: unloadable path falls back to the procedural studio_soft IBL (error reported)",
          r_f["hdri"]["source"] == "procedural:studio_soft" and "FileNotFoundError" in (r_f["hdri"]["error"] or ""))
    check("hdri fallback=None + missing file -> FileNotFoundError",
          raises(FileNotFoundError, B.light_rig, "hdri", path=os.path.join(OUT, "missing.exr"), fallback=None))
    check("hdri unsupported extension -> ValueError (fallback=None)",
          raises(ValueError, B.light_rig, "hdri", path=os.path.join(OUT, "studio.tif"), fallback=None))
    check("hdri unknown option -> TypeError", raises(TypeError, B.light_rig, "hdri", rotation=90))
    rk = B.light_rig("hdri", subject=[chrome, grey], key_azimuth=-40.0)
    check("hdri procedural key follows key_azimuth (Mapping Z = key_azimuth - 40)",
          abs(rk["hdri"]["rotation_deg"] + 80.0) < 1e-6)

    # 13d. strength= / emission_strength= aliases on emissive presets (v2.0 ignored strength=).
    B.new_scene(engine="CYCLES", quality="draft")
    core = uv_sphere("MagmaCore", (0, 0, 0.15), 0.15)

    def es_gain(mat):
        es_ = M._principled_of(mat).inputs["Emission Strength"]
        if not es_.is_linked:
            return es_.default_value
        n_ = es_.links[0].from_node
        return n_.inputs[1].default_value if n_.bl_idname == "ShaderNodeMath" else n_.inputs["To Min"].default_value

    g_s = es_gain(B.material(core, "obsidian_magma", strength=5.0))
    g_es = es_gain(B.material(core, "obsidian_magma", emission_strength=4.0))
    g_both = es_gain(B.material(core, "obsidian_magma", strength=6.0, emission_strength=6.0))
    g_inl = es_gain(B.material(core, "obsidian_magma", strength=5.5, use_textures=False))
    g_def = es_gain(B.material(core, "obsidian_magma"))
    g_em = es_gain(B.create_material("V3_Emit", "emissive", emission_strength=7.0))
    print(f"     emission gains: strength=5 -> {g_s}, emission_strength=4 -> {g_es}, both 6 -> {g_both}, "
          f"inline 5.5 -> {g_inl}, default -> {g_def}, emissive emission_strength=7 -> {g_em}")
    check("v3.0 material(obsidian_magma, strength=) drives the fissure emission (alias of emission_strength=)",
          abs(g_s - 5.0) < 1e-6 and abs(g_es - 4.0) < 1e-6 and abs(g_both - 6.0) < 1e-6 and abs(g_inl - 5.5) < 1e-6
          and abs(g_def - 3.5) < 1e-6)
    check("v3.0 emissive preset honours emission_strength= (v2.0 reset it to 2.5)", abs(g_em - 7.0) < 1e-6)
    check("conflicting strength= / emission_strength= -> ValueError",
          raises(ValueError, B.material, core, "obsidian_magma", strength=2.0, emission_strength=3.0))
    B.material(core, "obsidian_magma")
    B.backdrop("ground", color="#101012", subject=[core])
    mcam = add_camera(target=(0, 0, 0.15), loc=(0, -1.25, 0.32), lens=85.0)
    B.light_rig("dramatic_rim", subject=[core])
    res_ = (480, 360)
    st_m = render_stats(os.path.join(OUT, "v3_magma_core_dramatic_rim.png"), res=res_, samples=48)
    mm = B.render_hero_mask(os.path.join(OUT, "v3_magma_core_mask.png"), targets=[core], camera=mcam,
                            resolution=res_) > 0.5
    black = float((st_m["lum"][mm] < 0.08).mean())
    # Emission-only pass (rig lights hidden, world off): the hue of the fissures themselves, not
    # the studio rims reflecting in the glass (the metrics.py v1.0.0 confound).
    for o in bpy.data.objects:
        if o.name.startswith("BlenduhLight_") and o.type == "LIGHT":
            o.hide_render = True
    for n_ in bpy.context.scene.world.node_tree.nodes:
        if n_.bl_idname == "ShaderNodeBackground":
            n_.inputs["Strength"].default_value = 0.0
    st_e = render_stats(os.path.join(OUT, "v3_magma_core_emission_only.png"), res=res_, samples=32)
    im_ = st_e["img"][..., :3]
    glowm = mm & (im_[..., 0] > 0.3)
    g_rgb = im_[glowm].mean(axis=0)
    hot = glowm & (st_e["lum"] >= np.percentile(st_e["lum"][glowm], 90))
    h_rgb = im_[hot].mean(axis=0)
    pale = float((im_[glowm].min(axis=-1) > 0.6).mean())
    print(f"     magma core: black glass {black * 100:.1f}% (beauty) | emission-only glow {glowm.sum()} px "
          f"sRGB {np.round(g_rgb, 3)}  hottest {np.round(h_rgb, 3)} G/R {h_rgb[1] / h_rgb[0]:.2f}  "
          f"pale-white {pale * 100:.2f}%")
    check("v3.0 obsidian_magma render: mostly glossy jet-black glass (>= 70% of hero px lum < 0.08)", black >= 0.70,
          f"{black:.3f}")
    check("v3.0 obsidian_magma render: orange-red fissures, hottest cores never pale yellow-white at strength 3.5 "
          "(G/R < 0.62, B < 0.4 R, no pale-white glow)",
          glowm.sum() > 300 and h_rgb[1] / h_rgb[0] < 0.62 and h_rgb[2] < 0.4 * h_rgb[0] and pale < 0.002,
          f"hot {np.round(h_rgb, 3)} pale {pale:.4f}")

    # 13e. v1.0 solid optical glass: clear_glass(thin_wall=False, ior=...) refracts volumetrically.
    print("== 13e. v1.0 solid optical glass (thin_wall / ior kwargs + Cycles glass bounces)")
    sig_ = inspect.signature(B.material).parameters
    check("B.material exposes thin_wall=None / ior=None (backwards compatible)",
          sig_["thin_wall"].default is None and sig_["ior"].default is None
          and inspect.signature(B.create_material).parameters["ior"].default is None)
    B.new_scene(engine="CYCLES", quality="draft")
    sc_ = bpy.context.scene
    M._world_flat(sc_, (0.0, 0.0, 0.0), 0.0)
    sc_.cycles.transmission_bounces = 2
    sc_.cycles.transparent_max_bounces = 3
    lens_ = uv_sphere("OpticLens", (0, 0, 0.5), 0.3)
    g_def_ = M._principled_of(B.material(lens_, "clear_glass", name="V10_LensDefault"))
    check("clear_glass default stays thin-wall glazing (Thin Wall True, IOR 1.48, SLAB)",
          g_def_.inputs["Thin Wall"].default_value is True and abs(g_def_.inputs["IOR"].default_value - 1.48) < 1e-6
          and bpy.data.materials["V10_LensDefault"].thickness_mode == "SLAB")
    check("glass preset raises Cycles transmission / transparent bounces to >= 8",
          sc_.cycles.transmission_bounces >= 8 and sc_.cycles.transparent_max_bounces >= 8,
          f"{sc_.cycles.transmission_bounces}/{sc_.cycles.transparent_max_bounces}")
    sc_.cycles.transmission_bounces = 12
    m_solid_ = B.material(lens_, "clear_glass", name="V10_LensSolid", thin_wall=False, ior=1.62)
    g_sol_ = M._principled_of(m_solid_)
    check("clear_glass thin_wall=False, ior=1.62 -> Thin Wall False, IOR 1.62, Transmission 1.0, SPHERE",
          g_sol_.inputs["Thin Wall"].default_value is False and abs(g_sol_.inputs["IOR"].default_value - 1.62) < 1e-6
          and abs(g_sol_.inputs["Transmission Weight"].default_value - 1.0) < 1e-6
          and m_solid_.thickness_mode == "SPHERE" and m_solid_.use_raytrace_refraction)
    check("glass bounce floor never lowers a higher user value (12 kept)", sc_.cycles.transmission_bounces == 12)
    g_fr_ = M._principled_of(B.create_material("V10_Frosted", "frosted_glass", ior=1.45))
    check("frosted_glass honours ior= (1.45)", abs(g_fr_.inputs["IOR"].default_value - 1.45) < 1e-6)
    # Half-lit emitter wall behind a 0.6 m ball lens: thin-wall glass shows the wall unrefracted
    # (bright on the right), a solid IOR 1.62 ball lens inverts it (bright on the left).
    wme_ = bpy.data.meshes.new("V10_Wall")
    wme_.from_pydata([(0, 1.5, -1.5), (3, 1.5, -1.5), (3, 1.5, 2.5), (0, 1.5, 2.5)], [], [(0, 1, 2, 3)])
    wme_.update()
    wall_ = bpy.data.objects.new("V10_Wall", wme_)
    B.link_to_collection(wall_, "SET")
    wmat_ = bpy.data.materials.new("V10_WallEmit")
    wt_ = C.ensure_material_nodes(wmat_)
    wt_.nodes.clear()
    wo_ = wt_.nodes.new("ShaderNodeOutputMaterial")
    we_ = wt_.nodes.new("ShaderNodeEmission")
    we_.inputs["Strength"].default_value = 1.0
    wt_.links.new(we_.outputs["Emission"], wo_.inputs["Surface"])
    wme_.materials.append(wmat_)
    lcam_ = add_camera(target=(0, 0, 0.5), loc=(0, -3.0, 0.5), lens=85.0)
    from bpy_extras.object_utils import world_to_camera_view  # noqa: E402
    lres_ = (200, 200)
    sc_.render.resolution_x, sc_.render.resolution_y, sc_.render.resolution_percentage = 200, 200, 100
    bpy.context.view_layer.update()  # camera matrix_world for the projection below
    c_ = world_to_camera_view(sc_, lcam_, Vector((0, 0, 0.5)))
    e_ = world_to_camera_view(sc_, lcam_, Vector((0.3, 0, 0.5)))
    cx_, rad_ = c_.x * lres_[0], (e_.x - c_.x) * lres_[0]
    yy_, xx_ = np.mgrid[0:lres_[1], 0:lres_[0]]
    disc_ = (xx_ + 0.5 - cx_) ** 2 + (yy_ + 0.5 - (1.0 - c_.y) * lres_[1]) ** 2 < (0.6 * rad_) ** 2
    left_, right_ = disc_ & (xx_ + 0.5 < cx_ - 0.15 * rad_), disc_ & (xx_ + 0.5 > cx_ + 0.15 * rad_)
    lr_ = {}
    for tag_, kw_ in (("thin", {}), ("solid", {"thin_wall": False, "ior": 1.62})):
        B.material(lens_, "clear_glass", name=f"V10_Lens_{tag_}", **kw_)
        st_ = render_stats(os.path.join(OUT, f"v10_optical_glass_{tag_}.png"), res=lres_, samples=48)
        lr_[tag_] = (float(st_["lum"][left_].mean()), float(st_["lum"][right_].mean()),
                     float(st_["lum"][disc_].mean()))
    print(f"     ball lens centre x {cx_:.1f} px, radius {rad_:.1f} px")
    print(f"     ball lens (left, right, disc) lum: thin {np.round(lr_['thin'], 3)}  solid {np.round(lr_['solid'], 3)}")
    check("thin-wall glass: wall seen unrefracted through the lens (right bright, left dark)",
          lr_["thin"][1] > 0.4 and lr_["thin"][0] < 0.15, f"{lr_['thin']}")
    check("solid optical glass (thin_wall=False, ior=1.62): ball lens inverts the wall (left bright, right dark)",
          lr_["solid"][0] > 0.4 and lr_["solid"][1] < 0.15, f"{lr_['solid']}")
    check("solid optical glass renders clear (no black terminated paths, no haze: disc mean 0.2-0.8)",
          0.2 < lr_["solid"][2] < 0.8, f"{lr_['solid'][2]:.3f}")

    other = [w for w in caught]

print("== warnings")
for w in other:
    print("  WARNING:", w.category.__name__, w.message, f"({w.filename}:{w.lineno})")
check("zero warnings recorded (no deprecations)", len(other) == 0, f"{len(other)} warnings")
print(f"\nALL {len(RESULTS)} CHECKS PASSED  out={OUT}  {time.time() - T0:.1f}s")
