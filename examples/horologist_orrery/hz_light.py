"""Cameras (T2), lights (§5.1), the T1 bounce-floor handler, post, review + delivery helpers,
and the §5.2 pixel-exposure probe."""
import json
import math
import os
import shutil

import bpy
import numpy as np
from bpy.app.handlers import persistent
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Euler, Vector

import blenduh as B
from blenduh import materials as BM  # _gradient_softbox: soft radial falloff on area cards

LIGHT_COLL = "LIGHTS"
ROOM_PREFIXES = ("Room_", "Bookshelves", "Book_", "ShelfSconce", "BackWindow", "SideWindow")
HERO_CAM = "HeroCamera"
MACRO_CAM = "MacroDetail"

# Tunables (pass-by-pass calibration lives here, one category per pass)
WORLD_GAIN = 1.7               # deep blue-hour sky seen through the panes (window arch 0.16-0.24)
EXPOSURE_OFFSET = -0.9         # added on top of blue_hour's +0.6 EV
SHADOW_LIFT = (0.985, 0.995, 1.0105, 1.0)  # blenduh ships 1.02 blue (black floor 8/255); 1.0105 -> ~5 % velvet black
SKY_SATURATION = 0.95          # deep sapphire-indigo twilight through the panes (window B > 1.85 R)
WATTS = {
    "SunCore": 1.2, "LampPractical": 14.0, "LampKey": 24.0, "BrassCard": 12.0,
    "WindowSide": 80.0, "WindowBack": 70.0, "SconceLight": 1.5, "RoomBounce": 900.0,
}


# ---------------------------------------------------------------------------
# T1: Cycles bounce floor, re-applied after blenduh's configure_render_engine
# ---------------------------------------------------------------------------

@persistent
def hz_bounce_floor(scene, *_a):
    cy = getattr(scene, "cycles", None)
    if cy is None or scene.render.engine != "CYCLES":
        return
    if cy.max_bounces >= 8:          # leave the 0-bounce hero-mask render alone
        cy.max_bounces = 16
        cy.transmission_bounces = 16
        cy.transparent_max_bounces = 16
        cy.glossy_bounces = 8
        cy.diffuse_bounces = 4
        cy.volume_bounces = 0


def register_handler():
    hs = bpy.app.handlers.render_pre
    for h in list(hs):
        if getattr(h, "__name__", "") == "hz_bounce_floor":
            hs.remove(h)
    hs.append(hz_bounce_floor)


# ---------------------------------------------------------------------------
# cameras (T2: explicit placement, never B.frame(auto_dof=True))
# ---------------------------------------------------------------------------

def _look_rotation(loc, target):
    d = (Vector(target) - Vector(loc)).normalized()
    return d.to_track_quat("-Z", "Y").to_euler()


def setup_cameras():
    hero = B.camera(HERO_CAM, lens_mm=85.0, fstop=2.8)
    hero.location = (0.366, -3.481, 0.420)
    hero.rotation_euler = Euler((math.radians(90.0), 0.0, math.radians(6.0)), "XYZ")
    hero.data.shift_x = 0.0
    hero.data.shift_y = -0.065
    hero.data.dof.use_dof = True
    hero.data.dof.aperture_fstop = 2.8
    hero.data.dof.aperture_blades = 9
    hero.data.dof.focus_object = None
    hero.data.dof.focus_distance = 3.43
    hero.data.clip_start = 0.05
    hero.data.clip_end = 200.0

    macro = B.camera(MACRO_CAM, lens_mm=100.0, fstop=11.0)
    macro.location = (-0.699, -1.933, 1.010)
    macro.rotation_euler = _look_rotation(macro.location, (-0.105, -0.300, 0.125))
    macro.data.dof.use_dof = True
    macro.data.dof.aperture_fstop = 11.0
    macro.data.dof.aperture_blades = 9
    macro.data.dof.focus_object = None
    macro.data.dof.focus_distance = 1.96
    macro.data.clip_start = 0.05
    sc = bpy.context.scene
    sc.camera = hero
    sc.render.resolution_x, sc.render.resolution_y = 1920, 1080
    return hero, macro


def verify_landmarks(cam):
    """§6: world_to_camera_view of five landmarks (expected within +/- 0.01)."""
    sc = bpy.context.scene
    sc.render.resolution_x, sc.render.resolution_y = 1920, 1080
    bpy.context.view_layer.update()
    marks = {"sun": ((0, 0, 0.385), (0.500, 0.573)), "finial_top": ((0, 0, 0.625), (0.500, 0.861)),
             "window_apex": ((-0.86, 4.20, 1.02), (0.374, 0.939)), "chronometer": ((0.13, -0.45, 0.045), (0.565, 0.10)),
             "loupe": ((-0.40, -0.365, 0.08), (0.18, 0.22))}
    lens = bpy.data.objects.get("Loupe_Lens")
    if lens is not None:  # the real lens centre (38 mm above the ink on the sloped page)
        bb = [lens.matrix_world @ Vector(c) for c in lens.bound_box]
        marks["loupe"] = (tuple(sum(bb, Vector()) / 8.0), (0.18, 0.22))
    out = {}
    for k, (p, exp) in marks.items():
        v = world_to_camera_view(sc, cam, Vector(p))
        out[k] = {"ndc": (round(v.x, 3), round(v.y, 3)), "expected": exp,
                  "err": round(max(abs(v.x - exp[0]), abs(v.y - exp[1])), 3)}
    print("HZ LANDMARKS " + json.dumps(out))
    return out


# ---------------------------------------------------------------------------
# lights (§5.1) -- start values, calibrated per pass via WATTS / EXPOSURE_OFFSET
# ---------------------------------------------------------------------------

def _light(name, kind, loc, target, watts, kelvin, size=None, size_y=None, spread=None, radius=None,
           gradient=False, direction=None):
    B.remove_if_exists(name, "OBJECT")
    B.remove_if_exists(name, "LIGHT")
    ld = bpy.data.lights.new(name, kind)
    ld.energy = float(watts)
    ld.use_temperature = True
    ld.temperature = float(kelvin)
    ld.color = (1.0, 1.0, 1.0)
    if kind == "AREA":
        ld.shape = "RECTANGLE"
        ld.size = size
        ld.size_y = size_y if size_y is not None else size
        if spread is not None:
            ld.spread = math.radians(spread)
    else:
        ld.shadow_soft_size = radius if radius is not None else 0.02
    ob = bpy.data.objects.new(name, ld)
    B.ensure_collection(LIGHT_COLL)
    bpy.data.collections[LIGHT_COLL].objects.link(ob)
    if bpy.data.collections[LIGHT_COLL].name not in [c.name for c in bpy.context.scene.collection.children_recursive]:
        bpy.context.scene.collection.children.link(bpy.data.collections[LIGHT_COLL])
    ob.location = Vector(loc)
    if direction is not None:
        ob.rotation_euler = Vector(direction).normalized().to_track_quat("-Z", "Y").to_euler()
    elif target is not None:
        ob.rotation_euler = _look_rotation(loc, target)
    ob.visible_camera = False
    if gradient and kind == "AREA":
        BM._gradient_softbox(ob, inner=0.0, outer=1.0, sigma=0.55)
    return ob


def _link_collection(name, objs, state):
    old = bpy.data.collections.get(name)
    if old is not None:
        bpy.data.collections.remove(old)
    coll = bpy.data.collections.new(name)
    for o in objs:
        coll.objects.link(o)
    for item in coll.collection_objects:
        item.light_linking.link_state = state
    return coll


def setup_lights():
    W = WATTS
    for o in [o for o in bpy.data.objects if o.type == "LIGHT" and (o.name.startswith("BlenduhLight_") or o.name in W)]:
        bpy.data.objects.remove(o, do_unlink=True)
    sun = _light("SunCore", "POINT", (0.0, 0.0, 0.385), None, W["SunCore"], 2100, radius=0.0025)
    blockers = [bpy.data.objects[n] for n in ("Sun_Former", "Sun_Filament", "Sun_Collars", "Orrery_Spindle", "Sun_Globe")
                if n in bpy.data.objects]
    sun.light_linking.blocker_collection = _link_collection("HZ_SunCore_NoShadow", blockers, "EXCLUDE")
    lamp = _light("LampPractical", "AREA", (0.555, -0.080, 0.505), None, W["LampPractical"], 2700, size=0.18,
                  size_y=0.05, spread=150.0, direction=(-math.sin(math.radians(12.0)), 0.0, -math.cos(math.radians(12.0))))
    key = _light("LampKey", "AREA", (1.05, -1.00, 0.80), (0.0, -0.05, 0.25), W["LampKey"], 2800, size=0.60,
                 size_y=0.45, spread=80.0, gradient=True)
    card = _light("BrassCard", "AREA", (-1.10, -2.90, 0.95), (0.0, 0.0, 0.28), W["BrassCard"], 3400, size=1.8,
                  size_y=1.2, gradient=True)
    hero_objs = [o for o in B.hero()]
    card.light_linking.receiver_collection = _link_collection("HZ_BrassCard_Receivers", hero_objs, "INCLUDE")
    side = _light("WindowSide", "AREA", (-2.95, 1.10, 0.60), (0.0, 0.0, 0.25), W["WindowSide"], 9000, size=0.85,
                  size_y=1.30, spread=50.0)
    back = _light("WindowBack", "AREA", (-0.86, 4.60, 0.50), None, W["WindowBack"], 9500, size=0.50, size_y=1.05,
                  spread=35.0, direction=(0.10, -1.0, -0.10))
    # The window cards stand in for sky bounce only: the sky itself is seen through the panes, so the
    # cards must never show up in transmission (white slab), the haze (veil) or grazing bench glossy.
    for ob in (side, back):
        ob.visible_glossy = False
        ob.visible_transmission = False
        ob.visible_volume_scatter = False
    # warm lamplight bouncing off the plaster behind the photographer: lifts shelves and walls to
    # velvet and hands the brass a broad warm-neutral reflection instead of a black room
    bounce = _light("RoomBounce", "AREA", (0.40, -3.10, 1.50), (0.0, 1.5, 0.35), W["RoomBounce"], 3600, size=3.0,
                    size_y=1.8, gradient=True)
    # Linked to the room shell only: the foreground keeps its own (lower) key so warm brass does
    # not bleach to cream under AgX, while shelves and plaster still read as velvet, not void.
    room = [o for o in bpy.data.objects if o.type == "MESH" and o.name.startswith(ROOM_PREFIXES)]
    bounce.light_linking.receiver_collection = _link_collection("HZ_RoomBounce_Receivers", room, "INCLUDE")
    bounce.visible_glossy = False
    flame = bpy.data.objects.get("ShelfSconce_Bulb")
    fl = (sum((flame.matrix_world @ Vector(c) for c in flame.bound_box), Vector()) / 8.0) if flame else (0.30, 4.05, 0.80)
    sconce = _light("SconceLight", "POINT", tuple(fl), None, W["SconceLight"], 2400, radius=0.006)
    sconce.light_linking.blocker_collection = _link_collection("HZ_Sconce_NoShadow", [flame] if flame else [], "EXCLUDE")
    return {"sun": sun, "lamp": lamp, "key": key, "card": card, "side": side, "back": back, "sconce": sconce, "bounce": bounce}


def setup_world():
    B.light_rig("blue_hour", subject=B.hero(), sun_rotation_deg=-70.0, saturation=SKY_SATURATION, horizon_warmth=0.0,
                exposure_offset=EXPOSURE_OFFSET)
    for nd in bpy.context.scene.world.node_tree.nodes:
        if nd.type == "BACKGROUND":
            nd.inputs["Strength"].default_value *= WORLD_GAIN


def setup_cameras_and_lights():
    register_handler()
    setup_world()
    hero, macro = setup_cameras()
    lights = setup_lights()
    verify_landmarks(hero)
    return hero, macro, lights


def post():
    B.compositor_post(bloom=0.14, bloom_threshold=1.0, dispersion=0.0015, vignette=0.28, contrast=0.12,
                      warm_highlights=True)
    # blenduh's cool-shadow lift raises the black floor (min 8/255 here): keep the cool split but let
    # the deep room corners settle into velvet black (crushed ~3-8 %)
    from blenduh import _compat as C
    tree = bpy.data.node_groups.get("BlenduhPost")
    for nd in (tree.nodes if tree else ()):
        if nd.bl_idname == "CompositorNodeColorBalance":
            C.socket_by_id(nd, "Color Lift").default_value = SHADOW_LIFT
    bpy.context.scene.render.dither_intensity = 1.0


# ---------------------------------------------------------------------------
# §5.2 pixel probe on hero.png (display values)
# ---------------------------------------------------------------------------

def _ndc_box(cam, pts, w, h):
    sc = bpy.context.scene
    vs = [world_to_camera_view(sc, cam, Vector(p)) for p in pts]
    xs = [v.x for v in vs]
    ys = [v.y for v in vs]
    x0, x1 = int(max(0, min(xs)) * w), int(min(1, max(xs)) * w)
    y0, y1 = int((1 - min(1, max(ys))) * h), int((1 - max(0, min(ys))) * h)
    return x0, x1, y0, y1


def _sphere_pts(c, r):
    c = Vector(c)
    return [c + Vector(d) * r for d in ((1, 0, 0), (-1, 0, 0), (0, 0, 1), (0, 0, -1), (0, 1, 0), (0, -1, 0))]


def exposure_probe(png, cam=None):
    cam = cam or bpy.data.objects[HERO_CAM]
    img = B.load_image_rgba_u8(png)[..., :3].astype(np.float64) / 255.0
    h, w = img.shape[:2]
    lum = img @ np.array([0.2126, 0.7152, 0.0722])
    stats = {"frame_p50": round(float(np.median(lum)), 3),
             "crushed_pct": round(float((img.max(axis=2) <= 4 / 255).mean() * 100), 2),
             "clipped_pct": round(float((img.max(axis=2) >= 252 / 255).mean() * 100), 3)}

    def region(name, pts, shrink=0.25):
        x0, x1, y0, y1 = _ndc_box(cam, pts, w, h)
        dx, dy = int((x1 - x0) * shrink), int((y1 - y0) * shrink)
        sub = img[y0 + dy:max(y0 + dy + 1, y1 - dy), x0 + dx:max(x0 + dx + 1, x1 - dx)]
        if sub.size == 0:
            return
        m = sub.reshape(-1, 3).mean(axis=0)
        stats[name] = {"lum": round(float(m @ np.array([0.2126, 0.7152, 0.0722])), 3),
                       "rgb": [round(float(c), 3) for c in m],
                       "p95": round(float(np.percentile(sub.reshape(-1, 3) @ np.array([0.2126, 0.7152, 0.0722]), 95)), 3)}

    region("sun_globe", _sphere_pts((0, 0, 0.385), 0.040), 0.2)
    region("window_arch", [(-0.98, 4.30, 0.80), (-0.74, 4.30, 0.98)], 0.1)
    region("window_low", [(-1.0, 4.30, 0.00), (-0.72, 4.30, 0.25)], 0.1)
    region("emerald_shade", [(0.47, -0.06, 0.53), (0.64, -0.06, 0.555)], 0.15)
    region("parchment", [(-0.75, -0.40, 0.06), (-0.55, -0.30, 0.09)], 0.1)
    region("bench", [(-0.36, -0.52, 0.0), (-0.24, -0.40, 0.0)], 0.1)
    region("lamp_pool", [(0.26, -0.40, 0.0), (0.40, -0.28, 0.0)], 0.1)
    region("brass_key_side", [(0.10, -0.16, 0.229), (0.16, -0.12, 0.234)], 0.0)  # horizon-ring top, key side
    print("HZ METRICS " + json.dumps(stats))
    return stats


# ---------------------------------------------------------------------------
# review / deliver
# ---------------------------------------------------------------------------

def review(out, clay=False, quality="draft", detail=None, extra=""):
    sc = bpy.context.scene
    sc.camera = bpy.data.objects[HERO_CAM]
    sc.render.resolution_x, sc.render.resolution_y = 1920, 1080
    tgt = bpy.data.objects[detail] if detail else None
    rep = B.review(out, clay=clay, quality=quality, detail_target=tgt)
    stats = exposure_probe(os.path.join(out, "hero.png"))
    with open(os.path.join(out, "hz_metrics.json"), "w") as fh:
        json.dump(stats, fh, indent=1)
    for item in [e for e in extra.split(",") if e]:
        if item == "macro":
            B.render(os.path.join(out, "macro_draft.png"), quality=quality, camera=bpy.data.objects[MACRO_CAM],
                     analyze=False, clay=clay)
        if item == "macroreview":
            B.render(os.path.join(out, "macro_review.png"), quality="review", camera=bpy.data.objects[MACRO_CAM],
                     analyze=False, clay=clay)
        if item == "heroreview":
            B.render(os.path.join(out, "hero_review.png"), quality="review", camera=bpy.data.objects[HERO_CAM],
                     analyze=False, clay=clay)
    return rep


def deliver_all(out, samples=512, which="hero,macro,clay"):
    os.makedirs(out, exist_ok=True)
    sc = bpy.context.scene
    hero = bpy.data.objects[HERO_CAM]
    macro = bpy.data.objects[MACRO_CAM]
    res = {}
    if "hero" in which:
        sc.camera = hero
        r = B.deliver(os.path.join(out, "hero"), samples=samples)
        shutil.copyfile(r["final_path"], os.path.join(out, "hero_final.png"))
        if r.get("blend_path"):
            shutil.copyfile(r["blend_path"], os.path.join(out, "scene.blend"))
        res["hero"] = {"ok": r["ok"], "fails": len(r["verdict"]["fails"]), "warns": len(r["verdict"]["warns"])}
        res["hero_metrics"] = exposure_probe(os.path.join(out, "hero_final.png"), hero)
    if "macro" in which:
        sc.camera = macro
        r = B.deliver(os.path.join(out, "macro"), allow_edge_touch=True, samples=samples, save_blend=False)
        shutil.copyfile(r["final_path"], os.path.join(out, "macro_final.png"))
        res["macro"] = {"ok": r["ok"], "fails": len(r["verdict"]["fails"]), "warns": len(r["verdict"]["warns"])}
    if "clay" in which:
        sc.camera = hero
        B.render(os.path.join(out, "hero_clay.png"), quality="final", camera=hero, clay=True, samples=96,
                 analyze=False)
    sc.camera = hero
    with open(os.path.join(out, "hz_deliver_summary.json"), "w") as fh:
        json.dump(res, fh, indent=1)
    print("HZ DELIVER " + json.dumps(res))
    return res
