"""Live Blender 5.3.1 verification of the held-out C6-C10 scorer (evals/metrics.py, harness 2.0.0).

Run:
  /Applications/Blender.app/Contents/MacOS/blender --background --factory-startup \
      --python-exit-code 3 --python tests/test_metrics_v3.py -- [out_dir] [--only c7,c10] [--regress]

For every challenge C6-C10 it builds a quick procedural GOOD scene and one or more deliberately
DEFECTIVE variants (opaque black glass on C7, no subsurface on C8, frozen / colliding spheres on C10 ...),
renders ``final.png`` (+ ``animation.mp4`` for C10), saves ``scene.blend`` and scores each run with the
real CLI (``blender --python-exit-code 3 --python evals/metrics.py``), with DeprecationWarning promoted to
an error inside the scorer process too. Checks:
  * every score has ``blenduh_imported == false``, status ``scored`` and no scorer errors;
  * GOOD scenes score >= 34/40;
  * each defect drops its target metric sharply (>= 50 % of that metric's points) and lowers the total.
``--regress`` additionally re-scores C1 and C5 runs from ``evals/runs/`` (when present, untracked) and
requires every per-metric point to equal the stored score.json.

This test never imports blenduh. DeprecationWarning is an error; any other recorded warning fails the run.
"""

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import warnings

warnings.simplefilter("error", DeprecationWarning)

import bmesh  # noqa: E402
import bpy  # noqa: E402
from mathutils import Matrix, Vector  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
METRICS = os.path.join(REPO, "evals", "metrics.py")
BLENDER = bpy.app.binary_path

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
ONLY = None
REGRESS = "--regress" in argv
if "--only" in argv:
    ONLY = set(argv[argv.index("--only") + 1].split(","))
pos = [a for i, a in enumerate(argv) if not a.startswith("--") and (i == 0 or argv[i - 1] != "--only")]
OUT = os.path.abspath(pos[0]) if pos else tempfile.mkdtemp(prefix="blenduh_metrics_v3_")
os.makedirs(OUT, exist_ok=True)
T0 = time.time()
RESULTS = []
SCORES = {}


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
    if not cond:
        raise AssertionError(f"{name} {detail}")


# =========================================================================== scene building helpers
def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    hero = bpy.data.collections.new("HERO")
    env = bpy.data.collections.new("ENV")
    sc.collection.children.link(hero)
    sc.collection.children.link(env)
    return sc, hero, env


def pmat(name, base, rough=(0.4, 0.6), metallic=0.0, transmission=0.0, ior=1.5, sss=0.0, sss_scale=0.05,
         sss_radius=(1.0, 0.2, 0.1), noise_scale=60.0, emission=None):
    """Principled material whose roughness is driven by Noise -> Map Range (texture-driven = 'rich')."""
    m = bpy.data.materials.new(name)
    nt = m.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    b = nt.nodes.new("ShaderNodeBsdfPrincipled")
    b.inputs["Base Color"].default_value = (*base, 1.0)
    b.inputs["Metallic"].default_value = metallic
    b.inputs["Transmission Weight"].default_value = transmission
    b.inputs["IOR"].default_value = ior
    b.inputs["Subsurface Weight"].default_value = sss
    b.inputs["Subsurface Scale"].default_value = sss_scale
    b.inputs["Subsurface Radius"].default_value = sss_radius
    if emission is not None:
        b.inputs["Emission Color"].default_value = (*emission[0], 1.0)
        b.inputs["Emission Strength"].default_value = emission[1]
    tex = nt.nodes.new("ShaderNodeTexNoise")
    tex.inputs["Scale"].default_value = noise_scale
    mr = nt.nodes.new("ShaderNodeMapRange")
    mr.inputs["From Min"].default_value = 0.3
    mr.inputs["From Max"].default_value = 0.7
    mr.inputs["To Min"].default_value = rough[0]
    mr.inputs["To Max"].default_value = rough[1]
    nt.links.new(tex.outputs["Fac"], mr.inputs["Value"])
    nt.links.new(mr.outputs["Result"], b.inputs["Roughness"])
    nt.links.new(b.outputs["BSDF"], out.inputs["Surface"])
    return m


def sheer_mat(name, base):
    """Sheer linen: Principled (textured roughness) mixed 55 % with a Translucent BSDF."""
    m = pmat(name, base, rough=(0.8, 0.95))
    nt = m.node_tree
    out = next(n for n in nt.nodes if n.bl_idname == "ShaderNodeOutputMaterial")
    b = next(n for n in nt.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
    tr = nt.nodes.new("ShaderNodeBsdfTranslucent")
    tr.inputs["Color"].default_value = (*base, 1.0)
    mix = nt.nodes.new("ShaderNodeMixShader")
    mix.inputs["Fac"].default_value = 0.55
    nt.links.new(b.outputs["BSDF"], mix.inputs[1])
    nt.links.new(tr.outputs["BSDF"], mix.inputs[2])
    nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
    return m


def B_box(sx, sy, sz):
    return lambda bm: bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Diagonal((sx, sy, sz, 1.0)))


def B_cyl(r, h, seg=32, axis="Z", r2=None):
    rot = {"Z": Matrix.Identity(4), "X": Matrix.Rotation(math.pi / 2, 4, "Y"), "Y": Matrix.Rotation(math.pi / 2, 4, "X")}[axis]
    return lambda bm: bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=seg, radius1=r,
                                            radius2=r if r2 is None else r2, depth=h, matrix=rot)


def B_sphere(r, u=32, v=16, scale=(1.0, 1.0, 1.0)):
    return lambda bm: bmesh.ops.create_uvsphere(bm, u_segments=u, v_segments=v, radius=r,
                                                matrix=Matrix.Diagonal((*scale, 1.0)))


def obj(name, build, coll, mat=None, loc=(0, 0, 0), rot=(0, 0, 0), bevel=None, subsurf=0, smooth=False,
        parent=None, solidify=None):
    bm = bmesh.new()
    build(bm)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    coll.objects.link(ob)
    if parent is not None:
        ob.parent = parent
    ob.location = loc
    ob.rotation_euler = rot
    if mat is not None:
        me.materials.append(mat)
    if smooth:
        me.shade_smooth()
    if solidify:
        md = ob.modifiers.new("Solidify", "SOLIDIFY")
        md.thickness = solidify
        md.offset = -1.0
    if bevel:
        md = ob.modifiers.new("Bevel", "BEVEL")
        md.width = bevel
        md.segments = 3
        md.limit_method = "ANGLE"
    if subsurf:
        md = ob.modifiers.new("Subsurf", "SUBSURF")
        md.levels = md.render_levels = subsurf
    return ob


def look(ob, target):
    """Aim -Z at ``target`` (given in the object's parent space, i.e. world space when unparented)."""
    ob.rotation_euler = (Vector(target) - Vector(ob.location)).to_track_quat("-Z", "Y").to_euler()


def area_light(name, coll, loc, target, size, energy, color=(1.0, 1.0, 1.0)):
    ld = bpy.data.lights.new(name, "AREA")
    ld.size, ld.energy, ld.color = size, energy, color
    ob = bpy.data.objects.new(name, ld)
    coll.objects.link(ob)
    ob.location = loc
    look(ob, target)
    return ob


def camera(sc, coll, loc, target, lens, parent=None):
    cd = bpy.data.cameras.new("Camera")
    cd.lens = lens
    ob = bpy.data.objects.new("Camera", cd)
    coll.objects.link(ob)
    if parent is not None:
        ob.parent = parent
    ob.location = loc
    look(ob, target)
    sc.camera = ob
    return ob


def world(sc, color, strength):
    w = bpy.data.worlds.new("World")
    bg = next(n for n in w.node_tree.nodes if n.bl_idname == "ShaderNodeBackground")
    bg.inputs["Color"].default_value = (*color, 1.0)
    bg.inputs["Strength"].default_value = strength
    sc.world = w


def enable_gpu(sc):
    sc.render.engine = "CYCLES"
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        for backend in ("METAL", "OPTIX", "CUDA", "HIP", "ONEAPI"):
            try:
                prefs.compute_device_type = backend
            except TypeError:
                continue
            prefs.refresh_devices()
            if any(d.type != "CPU" for d in prefs.devices):
                for d in prefs.devices:
                    d.use = d.type != "CPU"
                sc.cycles.device = "GPU"
                return backend
    except Exception:  # noqa: BLE001
        pass
    sc.cycles.device = "CPU"
    return "CPU"


def setup_render(sc, res, samples=16):
    enable_gpu(sc)
    sc.cycles.samples = samples
    sc.cycles.use_denoising = True
    sc.render.resolution_x, sc.render.resolution_y = res
    sc.render.resolution_percentage = 100
    sc.view_settings.view_transform = "AgX"
    ims = sc.render.image_settings
    ims.media_type = "IMAGE"
    ims.file_format = "PNG"
    ims.color_mode = "RGB"
    ims.color_depth = "8"
    sc.render.use_file_extension = False


def finish(sc, run_dir, frame=None):
    os.makedirs(run_dir, exist_ok=True)
    if frame is not None:
        sc.frame_set(frame)
    sc.render.filepath = os.path.join(run_dir, "final.png")
    bpy.ops.render.render(write_still=True)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(run_dir, "scene.blend"), compress=False)


def render_mp4(sc, run_dir):
    """Quick Workbench H.264 preview of the whole range at 50 %; engine and output restored afterwards."""
    eng, pct = sc.render.engine, sc.render.resolution_percentage
    sc.render.engine = "BLENDER_WORKBENCH"
    sc.render.resolution_percentage = 50
    ims = sc.render.image_settings
    ims.media_type = "VIDEO"
    ims.file_format = "FFMPEG"
    sc.render.ffmpeg.format = "MPEG4"
    sc.render.ffmpeg.codec = "H264"
    sc.render.ffmpeg.constant_rate_factor = "HIGH"
    sc.render.filepath = os.path.join(run_dir, "animation.mp4")
    bpy.ops.render.render(animation=True)
    sc.render.engine, sc.render.resolution_percentage = eng, pct
    ims.media_type = "IMAGE"
    ims.file_format = "PNG"
    ims.color_mode = "RGB"
    ims.color_depth = "8"


def studio(env, floor_rgb, wall_rgb, wall_y, size=3.0):
    obj("Floor", B_box(size, size, 0.05), env, pmat("FloorMat", floor_rgb, (0.5, 0.7)), loc=(0, 0, -0.025))
    obj("Backdrop", B_box(size, 0.05, 2.0), env, pmat("BackdropMat", wall_rgb, (0.6, 0.8)), loc=(0, wall_y, 1.0))


# =========================================================================== C6 daylight reading nook
def build_c6(run_dir, defect=None):
    sc, hero, env = reset()
    flat = defect == "flat_opaque"
    R = (lambda lo, hi: (0.48, 0.52)) if flat else (lambda lo, hi: (lo, hi))
    oak = pmat("Oak", (0.45, 0.28, 0.15), R(0.35, 0.55))
    plaster = pmat("Plaster", (0.78, 0.76, 0.72), R(0.85, 0.95))
    linen = pmat("Linen", (0.74, 0.70, 0.62), R(0.80, 0.95))
    wool = pmat("Wool", (0.55, 0.45, 0.35), R(0.85, 1.0))
    ceramic = pmat("Ceramic", (0.85, 0.84, 0.80), R(0.04, 0.12))
    frame_m = pmat("WindowFrame", (0.85, 0.85, 0.83), R(0.4, 0.5))
    curtain = pmat("Curtain", (0.9, 0.88, 0.82), R(0.8, 0.95)) if flat else sheer_mat("Curtain", (0.9, 0.88, 0.82))
    # room shell (environment)
    obj("Floor", B_box(4.0, 3.5, 0.05), env, oak, loc=(0, 0, -0.025))
    obj("Ceiling", B_box(4.0, 3.5, 0.05), env, plaster, loc=(0, 0, 2.725))
    obj("WallBack", B_box(4.0, 0.1, 2.7), env, plaster, loc=(0, 1.8, 1.35))
    obj("WallLeft", B_box(0.1, 3.5, 2.7), env, plaster, loc=(-2.05, 0, 1.35))
    obj("WallFront", B_box(4.0, 0.1, 2.7), env, plaster, loc=(0, -1.8, 1.35))
    obj("WallRightA", B_box(0.1, 1.15, 2.7), env, plaster, loc=(2.05, -1.175, 1.35))
    obj("WallRightB", B_box(0.1, 0.95, 2.7), env, plaster, loc=(2.05, 1.275, 1.35))
    obj("WallRightTop", B_box(0.1, 1.4, 0.2), env, plaster, loc=(2.05, 0.1, 2.6))
    obj("WallRightSill", B_box(0.1, 1.4, 0.1), env, plaster, loc=(2.05, 0.1, 0.05))
    obj("Mullion", B_box(0.06, 0.05, 2.4), env, frame_m, loc=(2.03, 0.1, 1.3))
    obj("TransomLow", B_box(0.06, 1.4, 0.05), env, frame_m, loc=(2.03, 0.1, 0.9))
    obj("TransomHigh", B_box(0.06, 1.4, 0.05), env, frame_m, loc=(2.03, 0.1, 1.7))
    obj("Curtain", B_box(0.01, 0.55, 2.3), env, curtain, loc=(1.93, 0.5, 1.3))
    # furniture (HERO)
    obj("Rug", B_box(2.0, 1.4, 0.012), hero, wool, loc=(-0.2, 0.35, 0.005), bevel=0.003)
    cx, cy = -0.6, 0.6
    obj("ChairSeat", B_box(0.8, 0.75, 0.18), hero, linen, loc=(cx, cy, 0.30), bevel=0.03)
    obj("ChairBack", B_box(0.8, 0.15, 0.5), hero, linen, loc=(cx, cy + 0.30, 0.60), bevel=0.03)
    for i, sx in enumerate((-1, 1)):
        obj(f"ChairArm{i}", B_box(0.12, 0.75, 0.25), hero, linen, loc=(cx + sx * 0.46, cy, 0.47), bevel=0.02)
    for i, (dx, dy) in enumerate(((-0.33, -0.3), (0.33, -0.3), (-0.33, 0.3), (0.33, 0.3))):
        obj(f"ChairLeg{i}", B_cyl(0.02, 0.22), hero, oak, loc=(cx + dx, cy + dy, 0.11), bevel=0.004)
    tx, ty = 0.35, 0.95
    obj("TableFoot", B_cyl(0.15, 0.02, 48), hero, oak, loc=(tx, ty, 0.011), bevel=0.004)
    obj("TableStem", B_cyl(0.03, 0.48), hero, oak, loc=(tx, ty, 0.255), bevel=0.004)
    obj("TableTop", B_cyl(0.25, 0.03, 64), hero, oak, loc=(tx, ty, 0.50), bevel=0.006)
    obj("Mug", B_cyl(0.04, 0.09, 48), hero, ceramic, loc=(tx + 0.05, ty - 0.05, 0.559), bevel=0.006)
    # light
    world(sc, (0.55, 0.65, 0.85), 0.6)
    sun = bpy.data.lights.new("Sun", "SUN")
    sun.energy, sun.color, sun.angle = 5.0, (1.0, 0.82, 0.62), math.radians(1.0)
    so = bpy.data.objects.new("Sun", sun)
    env.objects.link(so)
    so.rotation_euler = Vector((-1.0, 0.35, -0.55)).to_track_quat("-Z", "Y").to_euler()
    area_light("Bounce", env, (0.0, -1.2, 2.4), (-0.4, 0.6, 0.4), 1.5, 120.0, (1.0, 0.95, 0.9))
    camera(sc, env, (-1.6, -1.55, 1.30), (0.1, 0.55, 0.45), 22.0)
    setup_render(sc, (1920, 1080), 16)
    finish(sc, run_dir)


# =========================================================================== C7 espresso glass
def cup(r, h, bev):
    def build(bm):
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=64, radius1=r, radius2=r, depth=h,
                              matrix=Matrix.Identity(4))
        bm.faces.ensure_lookup_table()
        top = max(bm.faces, key=lambda f: f.calc_center_median().z)
        bot = min(bm.faces, key=lambda f: f.calc_center_median().z)
        bot_edges = list(bot.edges)
        bmesh.ops.delete(bm, geom=[top], context="FACES_ONLY")
        bmesh.ops.bevel(bm, geom=bot_edges, offset=bev, offset_type="OFFSET", segments=3, profile=0.5, affect="EDGES")
    return build


def build_c7(run_dir, defect=None):
    sc, hero, env = reset()
    studio(env, (0.025, 0.022, 0.02), (0.018, 0.017, 0.016), 0.6)
    opaque = defect == "opaque_black_glass"
    if opaque:
        glass = pmat("Glass", (0.02, 0.02, 0.02), (0.3, 0.4))
        ice = pmat("Ice", (0.02, 0.02, 0.02), (0.3, 0.4))
    else:
        glass = pmat("Glass", (1.0, 1.0, 1.0), (0.0, 0.03), transmission=1.0, ior=1.47)
        ice = pmat("Ice", (0.95, 0.97, 1.0), (0.02, 0.08), transmission=1.0, ior=1.31)
    walnut = pmat("Walnut", (0.20, 0.10, 0.055), (0.4, 0.6))
    coffee = pmat("Coffee", (0.30, 0.13, 0.045), (0.05, 0.10), sss=0.2, sss_radius=(0.4, 0.15, 0.05))
    milk = pmat("Milk", (0.85, 0.70, 0.50), (0.10, 0.20), sss=0.3, sss_radius=(0.5, 0.3, 0.2))
    obj("Coaster", B_cyl(0.05, 0.008, 64), hero, walnut, loc=(0, 0, 0.0035), bevel=0.0015)
    wall, rin = 0.0025, 0.035 - 0.0025
    obj("Glass", cup(0.035, 0.09, 0.004), hero, glass, loc=(0, 0, 0.0075 + 0.045), solidify=wall)
    obj("Coffee", B_cyl(rin - 0.0008, 0.04, 64), hero, coffee, loc=(0, 0, 0.010 + 0.02 - 0.0004), bevel=0.002, smooth=True)
    obj("Milk", B_cyl(rin - 0.0008, 0.03, 64), hero, milk, loc=(0, 0, 0.0496 + 0.015 - 0.0005), bevel=0.002, smooth=True)
    obj("IceCube1", B_box(0.018, 0.018, 0.018), hero, ice, loc=(-0.0095, 0.002, 0.0795), rot=(0.2, 0.1, 0.5), bevel=0.004)
    obj("IceCube2", B_box(0.017, 0.017, 0.017), hero, ice, loc=(0.0105, -0.004, 0.0790), rot=(-0.15, 0.2, 0.1), bevel=0.004)
    world(sc, (0.02, 0.02, 0.022), 1.0)
    area_light("Rim", env, (0.22, 0.30, 0.16), (0, 0, 0.05), 0.12, 4.0, (1.0, 0.72, 0.45))
    area_light("Key", env, (-0.30, -0.28, 0.25), (0, 0, 0.05), 0.35, 1.2, (1.0, 0.97, 0.93))
    camera(sc, env, (0.0, -0.42, 0.11), (0, 0, 0.048), 60.0)
    setup_render(sc, (1920, 1080), 16)
    sc.cycles.max_bounces = 16
    sc.cycles.transmission_bounces = 12
    sc.cycles.transparent_max_bounces = 12
    finish(sc, run_dir)


# =========================================================================== C8 jade sculpt
def owl(bm):
    bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=16, radius=1.0)
    for v in bm.verts:
        z = v.co.z
        taper = 1.0 - 0.22 * max(z, 0.0)
        v.co.x *= 0.050 * taper
        v.co.y *= 0.044 * taper
        v.co.z = 0.075 * z
        if z > 0.85 and abs(v.co.x) > 0.004:  # ear tufts
            v.co.z += 0.008


def build_c8(run_dir, defect=None):
    sc, hero, env = reset()
    studio(env, (0.03, 0.03, 0.03), (0.022, 0.022, 0.024), 0.5)
    sss = 0.0 if defect == "no_sss" else 0.7
    jade = pmat("Jade", (0.30, 0.55, 0.36), (0.14, 0.28), sss=sss, sss_scale=0.02, sss_radius=(0.9, 1.3, 0.8))
    rose = pmat("Rosewood", (0.13, 0.055, 0.04), (0.3, 0.5))
    obj("Plinth", B_box(0.12, 0.12, 0.045), hero, rose, loc=(0, 0, 0.0225), bevel=0.004)
    obj("Jade_Owl", owl, hero, jade, loc=(0, 0, 0.045 + 0.075 - 0.003), subsurf=2, smooth=True)
    world(sc, (0.01, 0.01, 0.011), 1.0)
    area_light("SideBack", env, (0.28, 0.25, 0.24), (0, 0, 0.11), 0.25, 3.5, (1.0, 0.95, 0.85))
    area_light("Fill", env, (-0.35, -0.40, 0.20), (0, 0, 0.10), 0.5, 0.6, (0.95, 0.97, 1.0))
    camera(sc, env, (0.0, -0.70, 0.15), (0, 0, 0.095), 50.0)
    setup_render(sc, (1920, 1080), 16)
    finish(sc, run_dir)


# =========================================================================== C9 vintage rangefinder
def build_c9(run_dir, defect=None):
    sc, hero, env = reset()
    studio(env, (0.035, 0.035, 0.037), (0.03, 0.03, 0.032), 0.4, size=2.0)
    cheap = defect == "plastic_no_glass"
    leather = pmat("Leatherette", (0.04, 0.04, 0.04), (0.6, 0.9), noise_scale=400.0)
    chrome = pmat("Chrome", (0.80, 0.80, 0.82), (0.15, 0.30), metallic=0.0 if cheap else 1.0)
    blackm = pmat("BlackMetal", (0.05, 0.05, 0.05), (0.30, 0.40), metallic=0.0 if cheap else 0.9)
    glass = (pmat("LensGlass", (0.10, 0.10, 0.10), (0.4, 0.5)) if cheap else
             pmat("LensGlass", (0.92, 1.0, 0.94), (0.0, 0.03), transmission=1.0, ior=1.52))
    red = pmat("ShutterRed", (0.70, 0.03, 0.02), (0.3, 0.5))
    obj("BottomPlate", B_box(0.142, 0.037, 0.006), hero, chrome, loc=(0, 0, 0.003), bevel=0.0015)
    obj("Body", B_box(0.14, 0.035, 0.065), hero, leather, loc=(0, 0, 0.0365), bevel=0.004)
    obj("TopPlate", B_box(0.142, 0.037, 0.016), hero, chrome, loc=(0, 0, 0.076), bevel=0.003)
    yb = -0.0175 - 0.015 + 0.001
    obj("LensBarrel", B_cyl(0.022, 0.03, 48, "Y"), hero, blackm, loc=(0.012, yb, 0.038), bevel=0.0015)
    yf = yb - 0.015
    obj("LensRing", B_cyl(0.0235, 0.006, 48, "Y"), hero, chrome, loc=(0.012, yf + 0.002, 0.038), bevel=0.001)
    obj("LensGlass", B_cyl(0.016, 0.003, 48, "Y"), hero, glass, loc=(0.012, yf - 0.001, 0.038), bevel=0.0005)
    obj("ShutterDial", B_cyl(0.009, 0.005, 32), hero, chrome, loc=(0.040, 0.0, 0.0862), bevel=0.0008)
    obj("ShutterButton", B_cyl(0.0045, 0.005, 24), hero, red, loc=(0.056, -0.008, 0.0862), bevel=0.0008)
    obj("AdvanceLever", B_box(0.025, 0.006, 0.003), hero, chrome, loc=(0.030, 0.012, 0.0850), bevel=0.0006)
    obj("Hotshoe", B_box(0.02, 0.018, 0.004), hero, blackm, loc=(-0.005, 0.0, 0.0855), bevel=0.0008)
    obj("RewindKnob", B_cyl(0.008, 0.006, 32), hero, chrome, loc=(-0.045, 0.0, 0.0865), bevel=0.0008)
    obj("ViewfinderL", B_box(0.012, 0.002, 0.008), hero, glass, loc=(-0.050, -0.0190, 0.076), bevel=0.0004)
    obj("ViewfinderR", B_box(0.010, 0.002, 0.008), hero, glass, loc=(0.048, -0.0190, 0.076), bevel=0.0004)
    world(sc, (0.02, 0.02, 0.022), 1.0)
    area_light("Softbox", env, (-0.25, -0.30, 0.35), (0.0, 0.0, 0.05), 0.5, 2.5)
    area_light("Rim", env, (0.30, 0.25, 0.20), (0.0, 0.0, 0.06), 0.25, 1.2, (1.0, 0.92, 0.85))
    area_light("Strip", env, (0.30, -0.25, 0.10), (0.0, 0.0, 0.05), 0.20, 0.6)
    camera(sc, env, (0.24, -0.33, 0.17), (0.005, -0.012, 0.045), 55.0)
    setup_render(sc, (1920, 1080), 16)
    finish(sc, run_dir)


# =========================================================================== C10 Newton's cradle
def build_c10(run_dir, defect=None, mp4_from=None):
    sc, hero, env = reset()
    studio(env, (0.04, 0.04, 0.042), (0.03, 0.03, 0.032), 0.8)
    sc.frame_start, sc.frame_end = 1, 120
    sc.render.fps, sc.render.fps_base = 24, 1.0
    walnut = pmat("Walnut", (0.20, 0.10, 0.055), (0.35, 0.55))
    brass = pmat("Brass", (0.80, 0.60, 0.30), (0.25, 0.40), metallic=1.0)
    steel = pmat("ChromeSteel", (0.90, 0.90, 0.92), (0.05, 0.12), metallic=1.0)
    wire_m = pmat("Wire", (0.6, 0.6, 0.6), (0.3, 0.4), metallic=1.0)
    obj("Base", B_box(0.30, 0.14, 0.025), hero, walnut, loc=(0, 0, 0.0125), bevel=0.004)
    for i, (x, y) in enumerate(((-0.13, -0.045), (0.13, -0.045), (-0.13, 0.045), (0.13, 0.045))):
        obj(f"Post{i}", B_cyl(0.004, 0.21, 24), hero, brass, loc=(x, y, 0.129), bevel=0.001)
    for i, y in enumerate((-0.045, 0.045)):
        obj(f"Rail{i}", B_cyl(0.004, 0.268, 24, "X"), hero, brass, loc=(0, y, 0.230), bevel=0.001)
    L, r = 0.14, 0.0125
    pivots = []
    for i in range(1, 6):
        x = (i - 3) * 2 * r
        piv = bpy.data.objects.new(f"Pivot_{i}", None)
        hero.objects.link(piv)
        piv.location = (x, 0.0, 0.230)
        pivots.append(piv)
        obj(f"Ball_{i}", B_sphere(r), hero, steel, loc=(0, 0, -L), subsurf=1, smooth=True, parent=piv)
        top = Vector((0.0, 0.0, -L + r - 0.001))
        for side, sy in (("a", -0.045), ("b", 0.045)):
            a = Vector((0.0, sy, 0.0))
            d = top - a
            mid = (a + top) / 2
            rot = d.to_track_quat("Z", "Y").to_euler()
            obj(f"Wire_{i}{side}", B_cyl(0.0005, d.length, 8), hero, wire_m, loc=mid, rot=rot, parent=piv)
    amp = math.radians(30.0)

    def key(piv, frame, angle):
        piv.rotation_euler = (0.0, angle, 0.0)
        piv.keyframe_insert("rotation_euler", index=1, frame=frame)

    if defect is None:  # two outer-ball impacts: f30 (1 -> 5) and f90 (5 -> 1)
        for f, a in ((1, amp), (30, 0.0), (90, 0.0), (120, amp)):
            key(pivots[0], f, a)
        for f, a in ((1, 0.0), (30, 0.0), (60, -amp), (90, 0.0), (120, 0.0)):
            key(pivots[4], f, a)
    elif defect == "colliding":  # Ball_1 swings INTO the row and passes through Ball_2 / Ball_3
        for f, a in ((1, 0.0), (60, -amp), (120, 0.0)):
            key(pivots[0], f, a)
        for f, a in ((1, 0.0), (30, 0.0), (60, -amp), (90, 0.0), (120, 0.0)):
            key(pivots[4], f, a)
    # defect == "frozen": no sphere keys at all
    rig = bpy.data.objects.new("CamRig", None)
    env.objects.link(rig)
    rig.location = (0.0, 0.0, 0.12)
    for f, a in ((1, -7.5), (120, 7.5)):
        rig.rotation_euler = (0.0, 0.0, math.radians(a))
        rig.keyframe_insert("rotation_euler", index=2, frame=f)
    camera(sc, env, (0.0, -0.85, 0.10), (0.0, 0.0, 0.0), 50.0, parent=rig)
    world(sc, (0.02, 0.02, 0.022), 1.0)
    area_light("Key", env, (-0.35, -0.45, 0.55), (0, 0, 0.12), 0.6, 9.0)
    area_light("Rim", env, (0.40, 0.45, 0.35), (0, 0, 0.12), 0.4, 5.0, (1.0, 0.9, 0.8))
    area_light("Card", env, (0.45, -0.35, 0.20), (0, 0, 0.10), 0.5, 2.0)
    setup_render(sc, (1280, 720), 16)
    os.makedirs(run_dir, exist_ok=True)
    if mp4_from:
        shutil.copyfile(mp4_from, os.path.join(run_dir, "animation.mp4"))
    else:
        render_mp4(sc, run_dir)
    finish(sc, run_dir, frame=1)


# =========================================================================== scoring
def score(cid, run_dir):
    out = os.path.join(run_dir, "score.json")
    cmd = [BLENDER, "--background", "--factory-startup", "--python-exit-code", "3",
           "--python-expr", "import warnings; warnings.simplefilter('error', DeprecationWarning)",
           "--python", METRICS, "--", "--challenge", cid, "--dir", run_dir, "--out", out]
    t = time.time()
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, check=False)
    with open(os.path.join(run_dir, "score.log"), "w") as fh:
        fh.write(p.stdout + "\n--- stderr ---\n" + p.stderr)
    check(f"{cid}/{os.path.basename(run_dir)}: scorer exits 0", p.returncode == 0, f"rc={p.returncode}")
    with open(out) as fh:
        r = json.load(fh)
    warn_lines = [ln for ln in (p.stdout + p.stderr).splitlines() if "Warning" in ln and "warnings.simplefilter" not in ln]
    check(f"{cid}/{os.path.basename(run_dir)}: blenduh_imported == false", r.get("blenduh_imported") is False)
    check(f"{cid}/{os.path.basename(run_dir)}: status scored, no scorer errors, no warnings",
          r["status"] == "scored" and not r["errors"] and not warn_lines,
          f"status={r['status']} errors={r['errors'][:3]} warnings={warn_lines[:3]}")
    check(f"{cid}/{os.path.basename(run_dir)}: harness 2.0.0 + v3 thresholds echoed",
          r["harness"]["version"] == "2.0.0" and "frozen_thresholds_v3" in r)
    pts = {k: v["points"] for b in ("universal", "challenge_specific") for k, v in r[b].items()}
    print(f"     {cid}/{os.path.basename(run_dir)} = {r['total']:.2f}/40 ({time.time() - t:.0f}s)  "
          + "  ".join(f"{k}={v:.2f}" for k, v in r["challenge_specific"].items() for v in [v["points"]]))
    return r, pts


CASES = {
    "c6_daylight_reading_nook": (build_c6, [("flat_opaque", ["sheer_translucency", "material_roughness_spread"])]),
    "c7_espresso_glass": (build_c7, [("opaque_black_glass", ["transmissive_glass"])]),
    "c8_jade_sculpt": (build_c8, [("no_sss", ["subsurface_enabled"])]),
    "c9_vintage_rangefinder": (build_c9, [("plastic_no_glass", ["multi_material_craft"])]),
    "c10_kinetic_pendulum": (build_c10, [("frozen", ["energy_transfer_motion"]),
                                         ("colliding", ["no_interpenetration_or_pops"])]),
}


def regress():
    """Re-score stored C1 / C5 runs (untracked evals/runs) and demand identical per-metric points."""
    pairs = (("c1_pocket_synth", "with_skill_v2_0"), ("c5_magma_core", "with_skill_v2_0"))
    for cid, run in pairs:
        src = os.path.join(REPO, "evals", "runs", cid, run)
        if not all(os.path.isfile(os.path.join(src, f)) for f in ("final.png", "scene.blend", "score.json")):
            print(f"  SKIP  regression {cid}/{run} (run directory not present)")
            continue
        dst = os.path.join(OUT, "regress", cid)
        os.makedirs(dst, exist_ok=True)
        for f in ("final.png", "scene.blend"):
            shutil.copyfile(os.path.join(src, f), os.path.join(dst, f))
        with open(os.path.join(src, "score.json")) as fh:
            ref = json.load(fh)
        out = os.path.join(dst, "score.json")
        p = subprocess.run([BLENDER, "--background", "--factory-startup", "--python-exit-code", "3", "--python", METRICS,
                            "--", "--challenge", cid, "--dir", dst, "--out", out], capture_output=True, text=True,
                           timeout=1800, check=False)
        with open(out) as fh:
            new = json.load(fh)
        diffs = [(b, k, ref[b][k]["points"], new[b].get(k, {}).get("points"))
                 for b in ("universal", "challenge_specific") for k in ref[b]
                 if ref[b][k]["points"] != new[b].get(k, {}).get("points")]
        check(f"regression {cid}/{run}: every metric identical to stored {ref['harness']['version']} score "
              f"({ref['total']} -> {new['total']})", p.returncode == 0 and not diffs and new["blenduh_imported"] is False
              and "frozen_thresholds_v3" not in new, f"diffs={diffs}")


with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    warnings.simplefilter("error", DeprecationWarning)
    for cid, (build, defects) in CASES.items():
        if ONLY and not any(cid.startswith(o) for o in ONLY):
            continue
        print(f"== {cid}")
        good_dir = os.path.join(OUT, cid, "good")
        build(good_dir)
        g, gp = score(cid, good_dir)
        SCORES[(cid, "good")] = g["total"]
        check(f"{cid}: GOOD synthetic scene >= 34/40", g["total"] >= 34.0, f"{g['total']:.2f}")
        if cid == "c10_kinetic_pendulum":
            check(f"{cid}: eval_filmstrip.png written for blind sheets",
                  os.path.isfile(os.path.join(good_dir, "eval_filmstrip.png")))
        for defect, targets in defects:
            d_dir = os.path.join(OUT, cid, defect)
            if cid == "c10_kinetic_pendulum":
                build(d_dir, defect, mp4_from=os.path.join(good_dir, "animation.mp4"))
            else:
                build(d_dir, defect)
            d, dp = score(cid, d_dir)
            SCORES[(cid, defect)] = d["total"]
            check(f"{cid}: defect '{defect}' lowers the total", d["total"] < g["total"],
                  f"{g['total']:.2f} -> {d['total']:.2f}")
            for t in targets:
                mx = g["challenge_specific"][t]["max"]
                drop = gp[t] - dp[t]
                check(f"{cid}: defect '{defect}' drops {t} sharply (>= 50 % of {mx})", drop >= 0.5 * mx,
                      f"{gp[t]:.2f} -> {dp[t]:.2f}")
    if REGRESS:
        print("== C1-C5 regression")
        regress()

print("== warnings")
other = [w for w in caught if not issubclass(w.category, DeprecationWarning)]
for w in other[:10]:
    print("   ", w.category.__name__, w.message)
check("zero warnings recorded (no deprecations)", len(other) == 0, f"{len(other)} warnings")
n_pass = sum(1 for _, ok, _ in RESULTS if ok)
print("\nSCORES: " + ", ".join(f"{c}/{v}={s:.2f}" for (c, v), s in SCORES.items()))
print(f"METRICS V3 TESTS: {n_pass}/{len(RESULTS)} passed, 0 DeprecationWarnings, 0 other warnings, "
      f"{time.time() - T0:.1f}s  (out: {OUT})")
