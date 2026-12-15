"""Set (SET collection) and bench storytelling props, coordinates from spec §2.

Everything here is built from analytic ``Geo`` parts plus blenduh builders (pine_tree,
terrain_patch, fuse_organic, chamfered_cylinder knurls, mist_volume). Material slot names are
resolved in look-dev (``hz_look.py``).
"""
import math

import bpy
from mathutils import Matrix, Vector

import blenduh as B
from hz_util import TAU, Geo, frame_from_z, mat4, rot_x, rot_y, rot_z, seeded

SET = "SET"
HERO_CAM_LOC = Vector((0.366, -3.481, 0.420))


# ---------------------------------------------------------------------------
# room shell with two arched, mullioned windows
# ---------------------------------------------------------------------------

def arch_outline(cx, width, z0, z_spring, n_arc=24):
    """Arched opening outline in the wall plane, (u, z) with u horizontal."""
    r = width / 2.0
    pts = [(cx - r, z0), (cx + r, z0)]
    for i in range(n_arc + 1):
        t = math.pi * i / n_arc
        pts.append((cx + r * math.cos(t), z_spring + r * math.sin(t)))
    return pts


def _wall(name, size, center, mat="plaster"):
    g = Geo()
    g.box(size, center=center, ch=0.004, mat=mat)
    return g.build(name, collection=SET, materials=[mat], smooth_deg=30.0)


def _cut_arch(wall, outline_uz, plane, depth_lo, depth_hi):
    """Boolean an arched prism through ``wall``. ``plane`` 'XZ' (back wall) or 'YZ' (side wall)."""
    g = Geo()
    if plane == "XZ":  # u = x, depth = y
        M = Matrix(((1, 0, 0, 0), (0, 0, 1, 0), (0, 1, 0, 0), (0, 0, 0, 1)))
    else:              # u = y, depth = x
        M = Matrix(((0, 0, 1, 0), (1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 0, 1)))
    g.prism(outline_uz, depth_lo, depth_hi, matrix=M, mat="cut")
    cutter = g.build(wall.name + "_Cut", collection=SET, smooth_deg=None)
    B.boolean_cut(wall, cutter, solver="EXACT")


def _window_frame(name, cx, width, sill, spring, plane, depth_c, rng):
    """Mullions, transoms, radial fanlight bars, perimeter frame and one wavy pane."""
    r = width / 2.0
    g = Geo()

    def P(u, z, d=0.0):
        return (u, depth_c + d, z) if plane == "XZ" else (depth_c + d, u, z)

    up_axis = (0, 1, 0) if plane == "XZ" else (1, 0, 0)
    bw, bt = 0.040, 0.050
    # perimeter frame: jambs, sill rail and the arch
    g.bar(P(cx - r + 0.02, sill), P(cx - r + 0.02, spring), bw, bt, mat="window_wood", up=up_axis)
    g.bar(P(cx + r - 0.02, sill), P(cx + r - 0.02, spring), bw, bt, mat="window_wood", up=up_axis)
    g.bar(P(cx - r, sill + 0.02), P(cx + r, sill + 0.02), bw, bt, mat="window_wood", up=up_axis)
    n = 16
    for i in range(n):
        t0, t1 = math.pi * i / n, math.pi * (i + 1) / n
        rr = r - 0.02
        g.bar(P(cx + rr * math.cos(t0), spring + rr * math.sin(t0)),
              P(cx + rr * math.cos(t1), spring + rr * math.sin(t1)), bw, bt, mat="window_wood", up=up_axis)
    # central mullion, transoms, spring bar, radial fanlight bars
    g.bar(P(cx, sill), P(cx, spring + r - 0.02), 0.040, 0.046, mat="window_wood", up=up_axis)
    for zt in (sill + 0.30 * (spring - sill), sill + 0.68 * (spring - sill), spring):
        g.bar(P(cx - r + 0.01, zt), P(cx + r - 0.01, zt), 0.026, 0.040, mat="window_wood", up=up_axis)
    for k in range(1, 5):
        t = math.pi * k / 5
        g.bar(P(cx + 0.03 * math.cos(t), spring + 0.03 * math.sin(t)),
              P(cx + (r - 0.025) * math.cos(t), spring + (r - 0.025) * math.sin(t)), 0.018, 0.034,
              mat="window_wood", up=up_axis)
    g.cyl(0.035, -0.022, 0.022, seg=32, mat="window_wood",
          matrix=mat4(rot_x(90.0) if plane == "XZ" else rot_y(90.0), P(cx, spring)))
    # pane: one 4 mm slab through the whole opening (thin-wall glazing in look-dev)
    pane = Geo()
    outline = arch_outline(cx, width - 0.01, sill + 0.005, spring, n_arc=32)
    if plane == "XZ":
        M = Matrix(((1, 0, 0, 0), (0, 0, 1, depth_c), (0, 1, 0, 0), (0, 0, 0, 1)))
    else:
        M = Matrix(((0, 0, 1, depth_c), (1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 0, 1)))
    pane.prism(outline, -0.002, 0.002, matrix=M, mat="window_glass")
    frame = g.build(name + "_Frame", collection=SET, materials=["window_wood"], smooth_deg=35.0)
    glass = pane.build(name + "_Pane", collection=SET, materials=["window_glass"], smooth_deg=None)
    return frame, glass


def build_room():
    rng = seeded(101)
    out = {}
    T = 0.10
    floor = _wall("Room_Floor", (5.4, 9.0, T), (0.0, -0.2, -0.90 - T / 2), mat="floor")
    ceil = _wall("Room_Ceiling", (5.4, 9.0, T), (0.0, -0.2, 2.30 + T / 2), mat="plaster")
    back = _wall("Room_BackWall", (5.4, 0.25, 3.4), (0.0, 4.325, 0.70))
    front = _wall("Room_FrontWall", (5.4, T, 3.4), (0.0, -4.65, 0.70))
    left = _wall("Room_LeftWall", (0.25, 9.0, 3.4), (-2.725, -0.2, 0.70))
    right = _wall("Room_RightWall", (T, 9.0, 3.4), (2.65, -0.2, 0.70))
    # back window: centre x = -0.86, width 0.52, sill -0.10, spring 0.76 (apex 1.02)
    bw = dict(cx=-0.86, width=0.52, sill=-0.10, spring=0.76)
    _cut_arch(back, arch_outline(bw["cx"], bw["width"], bw["sill"], bw["spring"]), "XZ", 4.15, 4.50)
    # side window on the left wall: centre y = 1.10, width 0.90, sill -0.10, apex 1.30
    sw = dict(cx=1.10, width=0.90, sill=-0.10, spring=0.85)
    _cut_arch(left, arch_outline(sw["cx"], sw["width"], sw["sill"], sw["spring"]), "YZ", -2.90, -2.55)
    out["back_window"] = _window_frame("BackWindow", bw["cx"], bw["width"], bw["sill"], bw["spring"], "XZ",
                                       4.36, rng)
    out["side_window"] = _window_frame("SideWindow", sw["cx"], sw["width"], sw["sill"], sw["spring"], "YZ",
                                       -2.72, rng)
    # interior sills and a dado rail on the back wall
    g = Geo()
    g.box((0.62, 0.20, 0.035), center=(bw["cx"], 4.12, bw["sill"] - 0.0175), ch=0.006, mat="window_wood")
    g.box((5.2, 0.025, 0.05), center=(0.0, 4.19, -0.05), ch=0.006, mat="window_wood")
    g.box((0.20, 1.02, 0.035), center=(-2.52, sw["cx"], sw["sill"] - 0.0175), ch=0.006, mat="window_wood")
    g.build("Room_Trim", collection=SET, materials=["window_wood"], smooth_deg=30.0)
    for o in (floor, ceil, back, front, left, right):
        o["hz_room"] = True
    out.update(floor=floor, back=back, left=left)
    return out


def build_outside():
    """Dusk pine silhouettes 25-40 m beyond the back window (tops +1..+3.5 deg above eye level)."""
    rng = seeded(202)
    terr = B.terrain_patch("Outside_Terrain", size=(90.0, 70.0), relief=2.0, flat_radius=3.0, subdivisions=64,
                           seed=5, collection=SET)
    terr.location = (-4.0, 38.0, -7.5)
    win = Vector((-0.86, 4.30, 0.45))
    d0 = (win - HERO_CAM_LOC)
    base_az = math.atan2(d0.y, d0.x)
    trees = []
    specs = [(-7.5, 30.0, 2.6), (-4.8, 36.0, 1.6), (-2.6, 27.0, 3.2), (-0.6, 33.0, 2.1), (1.2, 26.0, 1.2),
             (2.9, 31.0, 2.8), (4.6, 38.0, 1.9), (6.8, 29.0, 3.4), (-10.5, 34.0, 1.4), (9.2, 35.0, 2.2),
             (-1.8, 44.0, 3.6), (3.8, 47.0, 3.0)]
    for i, (daz, dist, el) in enumerate(specs):
        az = base_az + math.radians(daz)
        p = HERO_CAM_LOC + Vector((math.cos(az), math.sin(az), 0.0)) * dist
        base_z = -7.6
        top_z = HERO_CAM_LOC.z + dist * math.tan(math.radians(el))
        h = top_z - base_z
        t = B.pine_tree(f"Pine_{i:02d}", height=h, seed=300 + i, detail="medium", collection=SET,
                        openness=rng.uniform(0.35, 0.55))
        t.location = (p.x, p.y, base_z)
        t.rotation_euler = (0.0, 0.0, rng.uniform(0, TAU))
        trees.append(t)
    return {"terrain": terr, "trees": trees}


# ---------------------------------------------------------------------------
# walnut workbench with three plank V-grooves
# ---------------------------------------------------------------------------

def build_bench():
    W, D, T = 2.16, 1.44, 0.07
    y0 = -0.10
    ch = 0.004
    yl, yh = -D / 2, D / 2
    outline = [(yl + ch, -T), (yh - ch, -T), (yh, -T + ch), (yh, -ch * 1.5), (yh - ch * 1.5, 0.0)]
    grooves = sorted([-0.46 - y0, -0.10 - y0, 0.26 - y0], reverse=True)
    for gy in grooves:  # V-grooves 0.4 mm deep, 1.2 mm wide (traversed +y -> -y along the top)
        outline += [(gy + 0.0006, 0.0), (gy, -0.0004), (gy - 0.0006, 0.0)]
    outline += [(yl + ch * 1.5, 0.0), (yl, -ch * 1.5), (yl, -T + ch)]
    M = Matrix(((0, 0, 1, 0), (1, 0, 0, y0), (0, 1, 0, 0), (0, 0, 0, 1)))  # local x->y, y->z, z->x
    g = Geo()
    g.prism(outline, -W / 2, W / 2, matrix=M, mat="bench_top", ch=0.003)
    # apron and legs (walnut preset)
    g.box((W - 0.12, D - 0.14, 0.10), center=(0.0, y0, -T - 0.05), ch=0.006, mat="bench_wood")
    for sx in (-1, 1):
        for sy in (-1, 1):
            g.box((0.08, 0.08, 0.90 - T - 0.002), center=(sx * (W / 2 - 0.10), y0 + sy * (D / 2 - 0.10),
                                                          -T - (0.90 - T) / 2), ch=0.006, mat="bench_wood")
    bench = g.build("Workbench", collection=SET, materials=["bench_top", "bench_wood"], smooth_deg=30.0)
    bench["blenduh_role"] = "backdrop"
    return bench


# ---------------------------------------------------------------------------
# bookshelves, books, shelf sconce
# ---------------------------------------------------------------------------

SHELF_TOPS = (-0.20, 0.18, 0.56, 0.94, 1.32)


def build_shelves(spines):
    rng = seeded(404)
    x0, x1, y0, y1 = -0.05, 2.05, 3.92, 4.20
    g = Geo()
    th = 0.022
    for zt in SHELF_TOPS:
        g.box((x1 - x0, y1 - y0, th), center=((x0 + x1) / 2, (y0 + y1) / 2, zt - th / 2), ch=0.003, mat="shelf_wood")
        g.box((x1 - x0, 0.02, 0.035), center=((x0 + x1) / 2, y0 + 0.01, zt - th - 0.0175 + 0.0), ch=0.003,
              mat="shelf_wood")  # lip
    for xu in (x0, 0.68, 1.38, x1):
        g.box((0.030, y1 - y0, 1.80), center=(xu, (y0 + y1) / 2, -0.30 + 0.90), ch=0.004, mat="shelf_wood")
    g.box((x1 - x0 + 0.08, y1 - y0 + 0.04, 0.05), center=((x0 + x1) / 2, (y0 + y1) / 2 - 0.02, 1.52), ch=0.006,
          mat="shelf_wood")  # cornice
    g.box((x1 - x0, 0.012, 1.80), center=((x0 + x1) / 2, y1 - 0.006, 0.60), ch=0.002, mat="shelf_back")
    shelves = g.build("Bookshelves", collection=SET, materials=["shelf_wood", "shelf_back"], smooth_deg=30.0)

    books = []
    bays = [(x0 + 0.015, 0.68 - 0.015), (0.68 + 0.015, 1.38 - 0.015), (1.38 + 0.015, x1 - 0.015)]
    count = 0
    for si, zt in enumerate(SHELF_TOPS):
        for bi, (bx0, bx1) in enumerate(bays):
            x = bx0 + 0.008
            leaning_done = False
            stack_done = False
            while x < bx1 - 0.03:
                if si == 2 and bi == 0 and 0.20 < x < 0.40:   # gap for the candle sconce
                    x = 0.41
                    continue
                k = rng.randrange(8)
                h = rng.uniform(0.22, min(0.34, 0.36))
                wdt = rng.uniform(0.026, 0.055)
                dep = rng.uniform(0.17, 0.22)
                if not stack_done and rng.random() < 0.12 and x < bx1 - 0.25:
                    # a horizontal stack of 3
                    zz = zt
                    for j in range(3):
                        hh = rng.uniform(0.028, 0.045)
                        L = rng.uniform(0.20, 0.25)
                        b = B.rounded_box(f"Book_{count:03d}", size=(L, dep, hh), corner_radius=0.002,
                                          edge_bevel=0.0015, collection=SET)
                        b.location = (x + L / 2, y0 + 0.01 + dep / 2 + rng.uniform(-0.01, 0.01), zz)
                        b.rotation_euler = (0, 0, math.radians(rng.uniform(-3, 3)))
                        b["hz_spine"] = k
                        b["hz_axis"] = "X"
                        books.append(b)
                        count += 1
                        zz += hh
                    x += 0.26
                    stack_done = True
                    continue
                b = B.rounded_box(f"Book_{count:03d}", size=(wdt, dep, h), corner_radius=0.002, edge_bevel=0.0015,
                                  collection=SET)
                lean = 0.0
                if not leaning_done and rng.random() < 0.10 and x > bx0 + 0.15:
                    lean = rng.uniform(9.0, 16.0)
                    leaning_done = True
                b.location = (x + wdt / 2 + (math.sin(math.radians(lean)) * h if lean else 0.0),
                              y0 + 0.012 + dep / 2 + rng.uniform(-0.015, 0.015), zt)
                b.rotation_euler = (0.0, math.radians(-lean), 0.0)
                b["hz_spine"] = k
                b["hz_axis"] = "Z"
                books.append(b)
                count += 1
                x += wdt + (math.sin(math.radians(lean)) * h + 0.01 if lean else rng.uniform(0.0, 0.002))
    for b in books:
        sp = spines[b["hz_spine"]]
        b["hz_u0"], b["hz_u1"] = sp["u0"], sp["u1"]
        b.color = tuple(sp["leather"]) + (1.0,)

    # brass candle sconce standing on the third shelf (flame bulb at z 0.80)
    g = Geo()
    zt = SHELF_TOPS[2]
    cx, cy = 0.30, 4.05
    g.revolve([(0.0, zt), (0.040, zt), (0.042, zt + 0.004), (0.030, zt + 0.010), (0.012, zt + 0.018),
               (0.009, zt + 0.060), (0.013, zt + 0.090), (0.008, zt + 0.150), (0.011, zt + 0.190),
               (0.032, zt + 0.196), (0.034, zt + 0.201), (0.012, zt + 0.206), (0.012, zt + 0.222),
               (0.0, zt + 0.222)], seg=40, mat="brass_set", matrix=mat4(loc=(cx, cy, 0.0)))
    g.revolve([(0.0, zt + 0.222), (0.010, zt + 0.222), (0.0105, zt + 0.226), (0.0, zt + 0.226)], seg=24,
              mat="candle_wax", matrix=mat4(loc=(cx, cy, 0.0)))
    sconce = g.build("ShelfSconce", collection=SET, materials=["brass_set", "candle_wax"], smooth_deg=40.0)
    g = Geo()
    g.revolve([(0.0, 0.0), (0.006, 0.004), (0.0085, 0.013), (0.0072, 0.022), (0.004, 0.030), (0.0, 0.036)],
              seg=24, mat="sconce_bulb", matrix=mat4(loc=(cx, cy, zt + 0.226)))
    bulb = g.build("ShelfSconce_Bulb", collection=SET, materials=["sconce_bulb"], smooth_deg=80.0)
    return {"shelves": shelves, "books": books, "sconce": sconce, "bulb": bulb}


# ---------------------------------------------------------------------------
# emerald banker's lamp
# ---------------------------------------------------------------------------

def _knurled(name, r, depth, loc, axis):
    k = B.chamfered_cylinder(name, radius=r, depth=depth, segments=48, bevel_width=0.0006, knurl=28,
                             knurl_depth=0.0003, origin="center", collection=SET, knurl_style="DIAMOND")
    k.matrix_world = mat4(frame_from_z(axis), loc)
    return k


def build_lamp():
    g = Geo()
    bx, by = 0.66, 0.12
    g.revolve([(0.0, 0.0), (0.0735, 0.0), (0.0750, 0.0025), (0.0740, 0.0080), (0.0640, 0.0150),
               (0.0420, 0.0220), (0.0300, 0.0300), (0.0160, 0.0360), (0.0, 0.0360)], seg=64, mat="brass_set",
              matrix=mat4(loc=(bx, by, 0.0)))
    elbow = Vector((0.68, 0.10, 0.36))
    col_pts = [(bx, by, 0.034)] + [(bx + (elbow.x - bx) * t, by + (elbow.y - by) * t, 0.034 + (elbow.z - 0.034) * t)
                                    for t in (0.33, 0.66, 1.0)]
    g.sweep(col_pts, 0.0085, seg=24, mat="brass_set")
    for zc in (0.12, 0.24):
        p = Vector(col_pts[0]).lerp(elbow, (zc - 0.034) / (elbow.z - 0.034))
        g.cyl(0.0125, -0.006, 0.006, seg=32, mat="brass_set", matrix=mat4(loc=tuple(p)))
    pivot = Vector((0.600, -0.080, 0.560))
    g.sweep([tuple(elbow), tuple(elbow.lerp(pivot, 0.5) + Vector((0, 0, 0.025))), tuple(pivot)], 0.0065, seg=20,
            mat="brass_set")
    g.sweep([tuple(pivot), (0.555, -0.080, 0.5625)], 0.0045, seg=16, mat="brass_set")  # yoke stem
    g.add_obj(_knurled("_LampKnobA", 0.0105, 0.016, elbow, (0, 1, 0)), mat="brass_set")
    g.add_obj(_knurled("_LampKnobB", 0.0085, 0.014, pivot, (0, 1, 0)), mat="brass_set")
    # switch chain
    g.sweep([(0.62, -0.040, 0.505), (0.622, -0.041, 0.46), (0.621, -0.042, 0.43)], 0.0008, seg=8, mat="brass_set")
    g.revolve([(0.0, -0.006), (0.003, -0.004), (0.0035, 0.0), (0.0, 0.002)], seg=16, mat="brass_set",
              matrix=mat4(loc=(0.621, -0.042, 0.428)))
    lamp = g.build("Lamp_Body", collection=SET, materials=["brass_set"], smooth_deg=40.0)

    # shade: half-cylinder trough, long axis X, opening down, 12 deg roll toward -X
    c = Vector((0.555, -0.080, 0.500))
    L, R, t = 0.200, 0.060, 0.0028
    n = 32
    verts, faces = [], []
    sec = []
    for i in range(n + 1):  # outer arc
        a = math.pi * i / n
        sec.append((R * math.cos(a), R * math.sin(a)))
    for i in range(n, -1, -1):
        a = math.pi * i / n
        sec.append(((R - t) * math.cos(a), (R - t) * math.sin(a)))
    ns = len(sec)
    for xi, x in enumerate((-L / 2, L / 2)):
        for (y, z) in sec:
            verts.append((x, y, z))
    for k in range(ns):
        k2 = (k + 1) % ns
        faces.append((k, k2, ns + k2, ns + k))
    faces.append(tuple(range(ns))[::-1])
    faces.append(tuple(ns + k for k in range(ns)))
    rot = rot_y(12.0)
    M = mat4(rot, c)
    sh = Geo()
    sh.add(verts, faces, mat="emerald_glass", matrix=M)
    # end caps (half discs of glass) + brass rims
    for x in (-L / 2 - 0.0015, L / 2 + 0.0015):
        prof = [(math.cos(math.pi * i / n) * (R - t * 0.5), math.sin(math.pi * i / n) * (R - t * 0.5)) for i in range(n + 1)]
        sh.prism([(p[0], p[1]) for p in prof], -0.0015, 0.0015, mat="brass_set",
                 matrix=M @ mat4(Matrix(((0, 0, 1), (1, 0, 0), (0, 1, 0))), (x, 0, 0)))
    for s in (-1, 1):  # lip rims along the long edges
        sh.bar(M @ Vector((-L / 2, s * R, 0.0)), M @ Vector((L / 2, s * R, 0.0)), 0.0045, 0.0050, mat="brass_set",
               up=tuple(rot @ Vector((0, 0, 1))))
    sh.bar(M @ Vector((0.0, 0.0, R)), M @ Vector((0.0, 0.0, R + 0.0060)) + Vector((0.0, 0.0, 0.0)), 0.008, 0.008,
           mat="brass_set", up=(0, 1, 0))  # finial boss on top
    shade = sh.build("Lamp_Shade", collection=SET, materials=["emerald_glass", "brass_set"], smooth_deg=50.0)
    g = Geo()
    g.cyl(0.011, -0.030, 0.030, seg=24, mat="lamp_bulb", matrix=mat4(rot_y(90.0) @ rot_y(12.0), c + Vector((0, 0.0, 0.020))))
    bulb = g.build("Lamp_Bulb", collection=SET, materials=["lamp_bulb"], smooth_deg=60.0)
    return {"body": lamp, "shade": shade, "bulb": bulb, "shade_center": c}


# ---------------------------------------------------------------------------
# writing slope + arched star-chart folio + gimbal chart-loupe
# ---------------------------------------------------------------------------

SLOPE_C = Vector((-0.62, -0.36, 0.0))
SLOPE_W, SLOPE_D = 0.62, 0.42
SLOPE_YAW = 7.0
SLOPE_TILT = 14.0
SLOPE_LOW = 0.020


def slope_frame():
    """World matrix of the slope's top plane: local x across, local y up-slope, local z normal."""
    yaw = rot_z(SLOPE_YAW)
    tilt = rot_x(SLOPE_TILT)
    zc = SLOPE_LOW + (SLOPE_D / 2) * math.tan(math.radians(SLOPE_TILT))
    return mat4(yaw @ tilt, (SLOPE_C.x, SLOPE_C.y, zc))


PAGE_W, PAGE_D = 0.285, 0.38


def page_height(s):
    """Page-stack height above the boards vs s = |x| / page width (gutter dip, crest at 25 %)."""
    if s <= 0.25:
        return 0.004 + 0.015 * math.sin(0.5 * math.pi * s / 0.25) ** 0.8
    return 0.009 + 0.010 * math.cos(0.5 * math.pi * (s - 0.25) / 0.75)


def cockle(x, y):
    return 0.0006 * (math.sin(17.0 * x + 3.1 * y) * math.sin(11.0 * y - 5.0 * x + 1.3))


def build_slope_and_folio():
    F = slope_frame()
    out = {}
    # slope box: wedge prism along local X (in the yawed but untilted frame)
    hi = SLOPE_LOW + SLOPE_D * math.tan(math.radians(SLOPE_TILT))
    ch = 0.004
    wedge = [(-SLOPE_D / 2 + ch, 0.0), (SLOPE_D / 2 - ch, 0.0), (SLOPE_D / 2, ch), (SLOPE_D / 2, hi - ch),
             (SLOPE_D / 2 - ch * 1.2, hi - ch * 0.2), (-SLOPE_D / 2 + ch, SLOPE_LOW), (-SLOPE_D / 2, SLOPE_LOW - ch),
             (-SLOPE_D / 2, ch)]
    yawM = mat4(rot_z(SLOPE_YAW), (SLOPE_C.x, SLOPE_C.y, 0.0))
    M = yawM @ Matrix(((0, 0, 1, 0), (1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 0, 1)))
    g = Geo()
    g.prism(wedge, -SLOPE_W / 2, SLOPE_W / 2, matrix=M, mat="mahogany_set", ch=0.003)
    # tooled-leather inset on the top face + brass page ledge at the low edge
    g.box((SLOPE_W - 0.04, SLOPE_D / math.cos(math.radians(SLOPE_TILT)) - 0.05, 0.0012),
          center=(0.0, 0.0, 0.0004), ch=0.0004, mat="leather_inset", matrix=F)
    ledge_y = -(SLOPE_D / 2) / math.cos(math.radians(SLOPE_TILT)) + 0.012
    g.box((SLOPE_W - 0.03, 0.010, 0.012), center=(0.0, ledge_y, 0.006), ch=0.0012, mat="brass_set", matrix=F)
    slope = g.build("WritingSlope", collection=SET, materials=["mahogany_set", "leather_inset", "brass_set"],
                    smooth_deg=30.0)
    out["slope"] = slope

    # folio boards (covers) + arched page blocks with arc-length UVs
    base_z = 0.0010 + 0.0040                     # on the leather, board 4 mm
    g = Geo()
    by = 0.004  # book sits 4 mm up-slope of centre
    g.box((2 * PAGE_W + 0.02, PAGE_D + 0.02, 0.004), center=(0.0, by, 0.0010 + 0.002), ch=0.0012, mat="folio_board",
          matrix=F)
    g.cyl(0.008, -(PAGE_D + 0.02) / 2, (PAGE_D + 0.02) / 2, seg=24, mat="folio_board",
          matrix=F @ mat4(rot_x(90.0), (0.0, by, 0.0010)))  # rounded spine under the gutter
    boards = g.build("Folio_Boards", collection=SET, materials=["folio_board"], smooth_deg=35.0)

    nu, nv = 96, 48
    pg = Geo()
    for side in (-1, 1):
        xs = [side * PAGE_W * (i / nu) for i in range(nu + 1)]          # gutter -> fore-edge
        ys = [by - PAGE_D / 2 + PAGE_D * j / nv for j in range(nv + 1)]
        top = [[(x, y, base_z + page_height(abs(x) / PAGE_W) + cockle(x, y)) for x in xs] for y in ys]
        # arc length along x (per row, use the centre row for u)
        mid = top[nv // 2]
        arc = [0.0]
        for i in range(1, nu + 1):
            a, b = mid[i - 1], mid[i]
            arc.append(arc[-1] + math.dist(a, b))
        S = arc[-1]
        verts, faces, uvs = [], [], []
        for j in range(nv + 1):
            for i in range(nu + 1):
                verts.append(top[j][i])
        base_idx = len(verts)
        for j in range(nv + 1):
            for i in range(nu + 1):
                x, y, _z = top[j][i]
                verts.append((x, y, base_z))
        def T(i, j):
            return j * (nu + 1) + i

        def Bt(i, j):
            return base_idx + j * (nu + 1) + i

        def uv(i, j):
            frac = arc[i] / S
            u = 0.5 + 0.5 * frac if side > 0 else 0.5 - 0.5 * frac
            return (u, j / nv)

        for j in range(nv):
            for i in range(nu):
                f = (T(i, j), T(i + 1, j), T(i + 1, j + 1), T(i, j + 1))
                faces.append(f if side > 0 else f[::-1])
                uvs.append([uv(i, j), uv(i + 1, j), uv(i + 1, j + 1), uv(i, j + 1)] if side > 0 else
                           [uv(i, j + 1), uv(i + 1, j + 1), uv(i + 1, j), uv(i, j)])
        # bottom + 4 sides (page-edge material)
        pe = []
        for j in range(nv):
            for i in range(nu):
                f = (Bt(i, j + 1), Bt(i + 1, j + 1), Bt(i + 1, j), Bt(i, j))
                pe.append(f if side > 0 else f[::-1])
        for i in range(nu):
            f1 = (Bt(i, 0), Bt(i + 1, 0), T(i + 1, 0), T(i, 0))
            f2 = (T(i, nv), T(i + 1, nv), Bt(i + 1, nv), Bt(i, nv))
            pe += [f1 if side > 0 else f1[::-1], f2 if side > 0 else f2[::-1]]
        for j in range(nv):
            f1 = (Bt(0, j + 1), Bt(0, j), T(0, j), T(0, j + 1))
            f2 = (T(nu, j + 1), T(nu, j), Bt(nu, j), Bt(nu, j + 1))
            pe += [f1 if side > 0 else f1[::-1], f2 if side > 0 else f2[::-1]]
        # transform to world through the slope frame
        Wv = [tuple(F @ Vector(v)) for v in verts]
        pg.add(Wv, faces + pe, mat=["chart"] * len(faces) + ["page_edge"] * len(pe),
               uvs=uvs + [None] * len(pe))
    pages = pg.build("Folio_Pages", collection=SET, materials=["chart", "page_edge"], smooth_deg=50.0)
    out.update(boards=boards, pages=pages)

    # lifted corner leaf on the right page (single 0.15 mm leaf, glows translucent)
    lg = Geo()
    nu2, nv2 = 28, 20
    s0, y_far = 0.58, by + 0.02
    verts, faces, uvs = [], [], []
    for j in range(nv2 + 1):
        y = by - PAGE_D / 2 + (y_far - (by - PAGE_D / 2)) * j / nv2
        for i in range(nu2 + 1):
            s = s0 + (1 - s0) * i / nu2
            x = PAGE_W * s
            lift = 0.015 * max(0.0, (s - s0) / (1 - s0)) ** 2 * max(0.0, 1 - (y - (by - PAGE_D / 2)) / (y_far - (by - PAGE_D / 2))) ** 1.6
            z = base_z + page_height(s) + cockle(x, y) + 0.00025 + lift
            verts.append((x, y, z))
    n_top = len(verts)
    verts += [(v[0], v[1], v[2] - 0.00015) for v in verts]
    # u via the same arc mapping approximation (right page): u = 0.5 + 0.5 * s-ish
    for j in range(nv2):
        for i in range(nu2):
            a = j * (nu2 + 1) + i
            f = (a, a + 1, a + nu2 + 2, a + nu2 + 1)
            faces.append(f)
            faces.append(tuple(n_top + k for k in f[::-1]))

            def uvp(ii, jj):
                s = s0 + (1 - s0) * ii / nu2
                y = by - PAGE_D / 2 + (y_far - (by - PAGE_D / 2)) * jj / nv2
                return (0.5 + 0.5 * s * 0.985 + 0.0075, (y - (by - PAGE_D / 2)) / PAGE_D)
            q = [uvp(i, j), uvp(i + 1, j), uvp(i + 1, j + 1), uvp(i, j + 1)]
            uvs += [q, q[::-1]]
    # rim faces to close the leaf
    rim = []
    W2 = nu2 + 1
    for i in range(nu2):
        rim.append((i, n_top + i, n_top + i + 1, i + 1))
        a, b = nv2 * W2 + i, nv2 * W2 + i + 1
        rim.append((a, a + 1, n_top + a + 1, n_top + a))
    for j in range(nv2):
        a, b = j * W2, (j + 1) * W2
        rim.append((a, b, n_top + b, n_top + a))
        a, b = j * W2 + nu2, (j + 1) * W2 + nu2
        rim.append((a, n_top + a, n_top + b, b))
    Wv = [tuple(F @ Vector(v)) for v in verts]
    lg.add(Wv, faces + rim, mat=["chart_leaf"] * len(faces) + ["page_edge"] * len(rim), uvs=uvs + [None] * len(rim))
    leaf = lg.build("Folio_Leaf", collection=SET, materials=["chart_leaf", "page_edge"], smooth_deg=60.0)
    out["leaf"] = leaf

    # ribbon marker: from the gutter head across the right page, hanging off the near edge
    rg = Geo()
    path = []
    for i in range(30):
        t = i / 29
        x = 0.004 + 0.07 * t
        y = by + PAGE_D / 2 - 0.01 - (PAGE_D + 0.006) * t
        z = base_z + page_height(abs(x) / PAGE_W) + cockle(x, y) + 0.0005
        if y < by - PAGE_D / 2:
            z -= (by - PAGE_D / 2 - y) * 2.2
        path.append(Vector((x, y, z)))
    for k in range(1, 6):
        p = path[-1] + Vector((0.004 * k, -0.004 * k, -0.010 * k))
        path.append(p)
    verts, faces = [], []
    wv = 0.0035
    for p in path:
        verts += [tuple(F @ (p + Vector((-wv, 0, 0)))), tuple(F @ (p + Vector((wv, 0, 0)))),
                  tuple(F @ (p + Vector((wv, 0, 0.0004)))), tuple(F @ (p + Vector((-wv, 0, 0.0004))))]
    for i in range(len(path) - 1):
        for k in range(4):
            k2 = (k + 1) % 4
            faces.append((i * 4 + k, i * 4 + k2, (i + 1) * 4 + k2, (i + 1) * 4 + k))
    faces.append((3, 2, 1, 0))
    n = len(path) - 1
    faces.append((n * 4, n * 4 + 1, n * 4 + 2, n * 4 + 3))
    rg.add(verts, faces, mat="ribbon")
    out["ribbon"] = rg.build("Folio_Ribbon", collection=SET, materials=["ribbon"], smooth_deg=60.0)
    out["frame"] = F
    out["base_z"] = base_z
    return out


def _raycast_down(obj, world_pt, direction):
    """World-space ray cast against ``obj`` (evaluated); returns (hit, normal) or (None, None)."""
    mw = obj.matrix_world
    inv = mw.inverted()
    o = inv @ Vector(world_pt)
    d = (inv.to_3x3() @ Vector(direction)).normalized()
    ok, loc, nrm, _i = obj.ray_cast(o, d)
    if not ok:
        return None, None
    return mw @ loc, (mw.to_3x3() @ nrm).normalized()


def build_loupe(folio):
    """Gimbal chart-loupe: horseshoe foot solved from three ray-cast contacts on the arched page,
    a 62 mm biconvex solid lens (R 73 mm both faces) 38 mm above the ink, side handle."""
    F = folio["frame"]
    pages = folio["pages"]
    bpy.context.view_layer.update()
    n_page = (F.to_3x3() @ Vector((0, 0, 1))).normalized()
    target = Vector((-0.40, -0.365, 0.0))
    hit0, _ = _raycast_down(pages, target + n_page * 0.3, -n_page)
    if hit0 is None:
        raise RuntimeError("loupe: page ray cast missed at the lens target")
    # three contact points of the horseshoe foot (open toward the camera / low edge)
    xax = (F.to_3x3() @ Vector((1, 0, 0))).normalized()
    yax = (F.to_3x3() @ Vector((0, 1, 0))).normalized()
    Rf = 0.040
    contacts = []
    for ang in (-35.0, 90.0, 215.0):
        a = math.radians(ang)
        p = hit0 + xax * (Rf * math.cos(a)) + yax * (Rf * math.sin(a))
        h, _n = _raycast_down(pages, p + n_page * 0.3, -n_page)
        if h is None:
            raise RuntimeError("loupe: foot contact ray missed the page")
        contacts.append(h)
    nf = (contacts[1] - contacts[0]).cross(contacts[2] - contacts[0]).normalized()
    if nf.dot(n_page) < 0:
        nf = -nf
    foot_c = sum(contacts, Vector()) / 3.0
    foot_rot = frame_from_z(nf, tuple(xax))
    lift = max(((c - foot_c).dot(nf) for c in contacts))
    g = Geo()
    # horseshoe: 280 deg arc open toward local -y (the low edge), rectangular-ish section
    arc = []
    for i in range(41):
        a = math.radians(-50.0 + 280.0 * i / 40)   # 80 deg gap centred on local -y (toward the lens)
        arc.append(tuple(foot_c + foot_rot @ Vector((Rf * math.cos(a), Rf * math.sin(a), 0.0026 + lift))))
    g.sweep(arc, 0.0026, seg=12, mat="brass_set")
    # lens: axis toward the camera side
    axis = Vector((-0.17, -0.60, 0.78)).normalized()
    hitL, _ = _raycast_down(pages, target + n_page * 0.3, -n_page)
    lens_c = hitL + axis * 0.038 / max(0.2, axis.dot(n_page))
    Rl, Rc, edge = 0.031, 0.073, 0.0025
    sag = Rc - math.sqrt(Rc * Rc - Rl * Rl)
    prof = []
    for i in range(17):  # bottom surface pole -> rim
        r = Rl * i / 16
        prof.append((r, -edge / 2 - (sag - (Rc - math.sqrt(Rc * Rc - r * r)))))
    for i in range(16, -1, -1):
        r = Rl * i / 16
        prof.append((r, edge / 2 + (sag - (Rc - math.sqrt(Rc * Rc - r * r)))))
    prof[0] = (0.0, prof[0][1])
    prof[-1] = (0.0, prof[-1][1])
    lrot = frame_from_z(axis, (1, 0, 0))
    lens = Geo()
    lens.revolve(prof, seg=96, mat="lens_glass", matrix=mat4(lrot, lens_c))
    lens_obj = lens.build("Loupe_Lens", collection=SET, materials=["lens_glass"], smooth_deg=80.0)
    # bezel ring + gimbal pins + fork posts down to the horseshoe
    g.tube_profile([(Rl - 0.0010, -0.0040), (Rl + 0.0035, -0.0040), (Rl + 0.0040, 0.0), (Rl + 0.0035, 0.0040),
                    (Rl - 0.0010, 0.0040), (Rl - 0.0006, 0.0)], seg=96, mat="brass_set", matrix=mat4(lrot, lens_c))
    pin_dir = (lrot @ Vector((1, 0, 0))).normalized()
    for s in (-1, 1):
        pin = lens_c + pin_dir * s * (Rl + 0.0045)
        g.cyl(0.0024, -0.003, 0.003, seg=20, mat="brass_set", matrix=mat4(frame_from_z(pin_dir), pin))
        knob = lens_c + pin_dir * s * (Rl + 0.0095)
        g.cyl(0.0040, -0.0025, 0.0025, seg=24, mat="brass_set", matrix=mat4(frame_from_z(pin_dir), knob))
        base = foot_c + foot_rot @ Vector((s * Rf * 0.98 * (1 if (pin_dir.dot(xax)) > 0 else -1), 0.006, 0.0026 + lift))
        base = foot_c + (pin - foot_c - nf * (pin - foot_c).dot(nf)).normalized() * Rf + nf * (0.0026 + lift)
        mid = pin.lerp(base, 0.5) + pin_dir * s * 0.004
        g.sweep([tuple(pin + pin_dir * s * 0.003), tuple(mid), tuple(base)], 0.0022, seg=12, mat="brass_set")
    # side handle: turned ebony handle on a brass ferrule, off the bezel toward +x
    hd = (lrot @ Vector((0.6, -0.8, 0.0))).normalized()
    h0 = lens_c + hd * (Rl + 0.0035)
    h1 = h0 + hd * 0.020
    g.cyl(0.0035, 0.0, 0.020, seg=20, mat="brass_set", matrix=mat4(frame_from_z(hd), h0))
    handle = Geo()
    handle.revolve([(0.0, 0.0), (0.0055, 0.0), (0.0068, 0.012), (0.0060, 0.045), (0.0072, 0.070), (0.0060, 0.080),
                    (0.0, 0.0815)], seg=32, mat="ebony", matrix=mat4(frame_from_z(hd), h1))
    g.extend(handle)
    body = g.build("Loupe_Body", collection=SET, materials=["brass_set", "ebony"], smooth_deg=40.0)
    return {"lens": lens_obj, "body": body, "lens_center": lens_c, "axis": axis, "page_hit": hitL}


# ---------------------------------------------------------------------------
# moonphase pocket chronometer on a 50 deg watch rest
# ---------------------------------------------------------------------------

CHRONO_C = Vector((0.13, -0.45, 0.0))
DIAL_R = 0.0235


def breguet_hand(length, width, pomme_r, tail=0.004):
    """Outline (x along the hand) of a Breguet pomme hand: tapered blade + hollow apple is added
    separately as a ring; returns the blade polygon (convex pieces)."""
    return [(-tail, -width * 0.9), (length * 0.70, -width * 0.55), (length, 0.0), (length * 0.70, width * 0.55),
            (-tail, width * 0.9)]


def build_chronometer(dial_info):
    rng = seeded(606)
    yaw = rot_z(-8.0)
    tilt = rot_x(50.0)   # dial normal leans 50 deg from vertical toward -Y
    # watch rest: walnut wedge whose sloped face carries green baize
    g = Geo()
    face_n = yaw @ tilt @ Vector((0, 0, 1))
    wd, dp = 0.085, 0.070
    ht = 0.012 + (dp - 0.008) * math.tan(math.radians(50.0))  # sloped face exactly 50 deg
    prof = [(-dp / 2, 0.0), (dp / 2, 0.0), (dp / 2, ht), (dp / 2 - 0.006, ht), (-dp / 2 + 0.002, 0.012),
            (-dp / 2, 0.010)]
    rest_y = CHRONO_C.y + 0.018
    M = mat4(yaw, (CHRONO_C.x, rest_y, 0.0)) @ Matrix(((0, 0, 1, 0), (1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 0, 1)))
    g.prism(prof, -wd / 2, wd / 2, matrix=M, mat="mahogany_set", ch=0.002)
    # baize on the sloped face: plane through (-dp/2+0.002, 0.012) -> (dp/2-0.006, ht)
    a = Vector((0.0, -dp / 2 + 0.002, 0.012))
    b = Vector((0.0, dp / 2 - 0.006, ht))
    slope_len = (b - a).length
    mid = (a + b) / 2
    ang = math.degrees(math.atan2(b.z - a.z, b.y - a.y))
    BF = mat4(yaw, (CHRONO_C.x, rest_y, 0.0)) @ mat4(rot_x(ang), mid)
    g.box((wd - 0.008, slope_len - 0.004, 0.0016), center=(0, 0, 0.0008), ch=0.0005, mat="baize", matrix=BF)
    g.box((wd - 0.004, 0.006, 0.010), center=(0, -slope_len / 2 + 0.003, 0.005), ch=0.001, mat="mahogany_set",
          matrix=BF)  # lip that holds the watch
    rest = g.build("WatchRest", collection=SET, materials=["mahogany_set", "baize"], smooth_deg=30.0)

    # watch frame: dial normal = the baize normal
    n_face = (BF.to_3x3() @ Vector((0, 0, 1))).normalized()
    up_face = (BF.to_3x3() @ Vector((0, 1, 0))).normalized()
    case_th = 0.0125
    wc = (BF @ Vector((0, -slope_len / 2 + 0.006 + 0.0305, 0.0016))) + n_face * 0.0
    rx = up_face.cross(n_face).normalized()
    WF = mat4(Matrix((rx, up_face, n_face)).transposed(), wc)
    g = Geo()
    # case back + middle (gold), reeded band
    case = B.chamfered_cylinder("_ChronoCase", radius=0.029, depth=case_th, segments=128, bevel_width=0.0012,
                                knurl=96, knurl_depth=0.00025, origin="bottom", collection=SET, knurl_style="STRAIGHT")
    case.matrix_world = WF
    g.add_obj(case, mat="gold")
    # bezel ring
    g.tube_profile([(0.0236, case_th - 0.0004), (0.0291, case_th - 0.0004), (0.0294, case_th + 0.0012),
                    (0.0282, case_th + 0.0024), (0.0244, case_th + 0.0026), (0.0236, case_th + 0.0016)],
                   seg=128, mat="gold", matrix=WF)
    # dial disc (enamel) slightly below the bezel top
    dz = case_th + 0.0002   # enamel sits 0.2 mm proud of the solid case lid, inside the bezel
    # the enamel dial is its own object in the watch frame, so its object space is dial-centred
    # (x right, y toward 12, z out of the dial) and the dial texture maps 1:1 onto it
    dg = Geo()
    dg.cyl(DIAL_R + 0.0004, dz - 0.0008, dz, seg=128, ch=0.0002, mat="dial")
    dial_ob = dg.build("Chronometer_Dial", collection=SET, materials=["dial"], smooth_deg=30.0)
    dial_ob.matrix_world = WF
    # hands: hour 304 deg, minute 48 deg (clockwise from 12 = local +y), sub-seconds 222 deg
    hands = Geo()
    sub_c = Vector((0.0, -(dial_info["subsec_centroid"][1] - dial_info["center"][1]) / dial_info["radius"] * DIAL_R, 0.0))

    def hand(angle_cw, length, width, pomme, z, center=Vector((0, 0, 0)), th=0.00025):
        a = math.radians(90.0 - angle_cw)
        R = mat4(rot_z(math.degrees(a)), center + Vector((0, 0, z)))
        hands.prism(breguet_hand(length, width, pomme), 0.0, th, mat="blued", matrix=WF @ R, ch=0.00003)
        if pomme > 0:
            ring_c = Vector((length * 0.62, 0.0, 0.0))
            ring = []
            for i in range(24):
                t = TAU * i / 24
                ring.append((pomme * math.cos(t), pomme * math.sin(t)))
            hands.annulus_prism(ring, pomme * 0.55, 0.0, th, mat="blued", matrix=WF @ R @ mat4(loc=ring_c), ch=0.00003)
        hands.cyl(width * 1.8, 0.0, th * 1.6, seg=20, ch=0.00005, mat="blued", matrix=WF @ R)

    hand(304.0 + 4.0, 0.0125, 0.00055, 0.00125, dz + 0.0006)
    hand(48.0, 0.0190, 0.00045, 0.00105, dz + 0.0011)
    hand(222.0, 0.0050, 0.00018, 0.0, dz + 0.0003, center=sub_c, th=0.0002)
    hands.cyl(0.0007, dz, dz + 0.0016, seg=16, ch=0.0001, mat="gold", matrix=WF)  # cannon pinion
    # crystal: plano-convex dome, 1.3 mm at the rim, 2.4 mm at the centre, 1.5 mm above the minute hand
    c0 = dz + 0.0011 + 0.00025 + 0.0015
    Rc = 0.0242
    prof = [(0.0, c0)]
    for i in range(1, 17):
        r = Rc * i / 16
        prof.append((r, c0))
    for i in range(16, -1, -1):
        r = Rc * i / 16
        prof.append((r, c0 + 0.0013 + 0.0011 * (1 - (r / Rc) ** 2)))
    prof[-1] = (0.0, prof[-1][1])
    crystal = Geo()
    crystal.revolve(prof[:1] + prof[1:], seg=96, mat="crystal_glass", matrix=WF)
    # pendant, knurled crown and bow at 12 o'clock (local +y)
    p_dir = Vector((0, 1, 0))
    pend = WF @ Vector((0.0, 0.0295, case_th / 2))
    pend_dir = (WF.to_3x3() @ p_dir).normalized()
    g.cyl(0.0032, 0.0, 0.0045, seg=24, mat="gold", matrix=mat4(frame_from_z(pend_dir), pend))
    crown_c = pend + pend_dir * 0.0060
    crown = B.chamfered_cylinder("_ChronoCrown", radius=0.0042, depth=0.0040, segments=48, bevel_width=0.0005,
                                 knurl=24, knurl_depth=0.0003, origin="center", collection=SET, knurl_style="STRAIGHT")
    crown.matrix_world = mat4(frame_from_z(pend_dir), crown_c)
    g.add_obj(crown, mat="gold")
    bow_c = crown_c + pend_dir * 0.0085
    g.torus(0.0090, 0.0011, seg=48, rseg=10, mat="gold",
            matrix=mat4(frame_from_z((WF.to_3x3() @ Vector((1, 0, 0))).normalized(), tuple(pend_dir)), bow_c))
    watch = g.build("Chronometer_Case", collection=SET, materials=["gold", "dial"], smooth_deg=40.0)
    hands_obj = hands.build("Chronometer_Hands", collection=SET, materials=["blued", "gold"], smooth_deg=40.0)
    crystal_obj = crystal.build("Chronometer_Crystal", collection=SET, materials=["crystal_glass"], smooth_deg=80.0)

    # watch chain: links puddled toward +X on the bench
    ch_g = Geo()
    top_bow = bow_c + pend_dir * 0.009
    pts = [top_bow]
    rest_front = Vector((CHRONO_C.x + 0.050, CHRONO_C.y - 0.020, 0.040))
    ctrl = [top_bow, top_bow + Vector((0.025, 0.004, 0.006)), Vector((CHRONO_C.x + 0.055, CHRONO_C.y + 0.0, 0.050)),
            rest_front, Vector((CHRONO_C.x + 0.070, CHRONO_C.y - 0.035, 0.0018)),
            Vector((CHRONO_C.x + 0.110, CHRONO_C.y - 0.050, 0.0018)), Vector((CHRONO_C.x + 0.130, CHRONO_C.y - 0.020, 0.0018)),
            Vector((CHRONO_C.x + 0.105, CHRONO_C.y + 0.000, 0.0018)), Vector((CHRONO_C.x + 0.085, CHRONO_C.y - 0.030, 0.0018)),
            Vector((CHRONO_C.x + 0.120, CHRONO_C.y - 0.070, 0.0018)), Vector((CHRONO_C.x + 0.165, CHRONO_C.y - 0.060, 0.0018))]
    # resample by arc length into link centres every 4.6 mm
    dense = []
    for i in range(len(ctrl) - 1):
        for k in range(20):
            dense.append(ctrl[i].lerp(ctrl[i + 1], k / 20))
    dense.append(ctrl[-1])
    centres = [dense[0]]
    acc = 0.0
    for i in range(1, len(dense)):
        acc += (dense[i] - dense[i - 1]).length
        if acc >= 0.0046:
            centres.append(dense[i])
            acc = 0.0
    for i in range(len(centres) - 1):
        a_, b_ = centres[i], centres[i + 1]
        d = (b_ - a_).normalized()
        mid = (a_ + b_) / 2
        roll = (0, 0, 1) if i % 2 == 0 else tuple(d.cross(Vector((0, 0, 1))).normalized() if abs(d.z) < 0.9 else (1, 0, 0))
        R = frame_from_z(roll, tuple(d))
        ch_g.torus(0.0028, 0.00065, seg=16, rseg=6, mat="gold", matrix=mat4(R, mid) @ mat4(Matrix.Diagonal((1.0, 0.62, 1.0))))
    chain = ch_g.build("Chronometer_Chain", collection=SET, materials=["gold"], smooth_deg=60.0)
    return {"rest": rest, "case": watch, "hands": hands_obj, "crystal": crystal_obj, "chain": chain, "frame": WF,
            "dial_z": dz}


# ---------------------------------------------------------------------------
# stitched leather tool mat + tools
# ---------------------------------------------------------------------------

def build_mat_and_tools():
    rng = seeded(707)
    c = Vector((0.44, -0.37, 0.0))
    M = mat4(rot_z(-8.0), c)
    g = Geo()
    W, D, T = 0.34, 0.22, 0.003
    g.box((W, D, T), center=(0, 0, T / 2), ch=0.0012, mat="leather", matrix=M)
    mat_obj = g.build("ToolMat", collection=SET, materials=["leather"], smooth_deg=30.0)
    # saddle stitches: 2 mm threads every 4 mm, 7 mm in from the edge
    st = Geo()
    inset = 0.007
    per = [(-W / 2 + inset, -D / 2 + inset), (W / 2 - inset, -D / 2 + inset), (W / 2 - inset, D / 2 - inset),
           (-W / 2 + inset, D / 2 - inset)]
    for k in range(4):
        a, b = Vector(per[k] + (0,)), Vector(per[(k + 1) % 4] + (0,))
        L = (b - a).length
        n = int(L / 0.004)
        d = (b - a).normalized()
        for i in range(n):
            p = a + d * (i * L / n + 0.001)
            q = p + d * 0.002
            st.bar(M @ Vector((p.x, p.y, T + 0.0001)), M @ Vector((q.x, q.y, T + 0.0001)), 0.0009, 0.0007,
                   mat="thread", up=(0, 0, 1))
    st.build("ToolMat_Stitches", collection=SET, materials=["thread"], smooth_deg=60.0)

    tools = Geo()
    z = T
    # vernier calipers: beam 0.16 long, two jaws 6 mm open
    CM = M @ mat4(rot_z(12.0), (-0.035, 0.030, z))
    tools.box((0.160, 0.016, 0.0030), center=(0.0, 0.0, 0.0015), ch=0.0005, mat="brass_set", matrix=CM)
    tools.box((0.006, 0.042, 0.0030), center=(-0.077, -0.024, 0.0015), ch=0.0006, mat="brass_set", matrix=CM)
    tools.box((0.030, 0.022, 0.0042), center=(-0.059, 0.0, 0.0021), ch=0.0008, mat="brass_set", matrix=CM)
    tools.box((0.006, 0.040, 0.0030), center=(-0.065, -0.023, 0.0015), ch=0.0006, mat="brass_set", matrix=CM)
    tools.box((0.0035, 0.012, 0.0030), center=(-0.059, 0.014, 0.0015), ch=0.0006, mat="brass_set", matrix=CM)
    # screwdrivers: graduated sizes; the third rolled against the calipers
    for i, (x, y, rot, r, L) in enumerate(((0.060, -0.040, -78.0, 0.0050, 0.095), (0.090, -0.035, -84.0, 0.0042, 0.085),
                                           (0.028, 0.050, 8.0, 0.0036, 0.075))):
        SM = M @ mat4(rot_z(rot) @ rot_y(90.0), (x, y, z + r))
        tools.revolve([(0.0, 0.0), (r * 0.9, 0.0), (r, 0.002), (r, L * 0.55), (r * 0.7, L * 0.6), (r * 0.30, L * 0.62),
                       (r * 0.28, L * 0.92), (r * 0.18, L * 0.99), (0.0, L)], seg=24,
                      mat="brass_set" if i else "blued", matrix=SM)
    # brass tray with loose blued screws + one pinion
    TM = M @ mat4(loc=(0.105, 0.060, z))
    tray = B.lathe("_Tray", [(0.0, 0.0), (0.030, 0.0), (0.034, 0.004), (0.036, 0.010)], segments=64,
                   thickness=0.0012, collection=SET)
    tray.matrix_world = TM
    tools.add_obj(tray, mat="brass_set")
    for i in range(5):
        a = rng.uniform(0, TAU)
        rr = rng.uniform(0.004, 0.020)
        SM = TM @ mat4(rot_x(rng.uniform(70, 100)) @ rot_z(rng.uniform(0, 360)),
                       (rr * math.cos(a), rr * math.sin(a), 0.0012 + 0.0014))
        tools.screw(0.0016, mat="blued", matrix=SM, slot_deg=rng.uniform(0, 180), attr=rng.random(), shank=0.004)
        tools.cyl(0.0007, -0.0045, -0.0002, seg=10, mat="blued", matrix=SM)
    tools.gear(10, 0.0006, 0.0018, x_shift=0.35, bore=0.0004, mat="brass_set",
               matrix=TM @ mat4(loc=(-0.010, -0.006, 0.0012 + 0.0009)))
    tools.cyl(0.0004, -0.003, 0.003, seg=8, mat="brass_set", matrix=TM @ mat4(loc=(-0.010, -0.006, 0.0021)))
    # one dropped screw on the bench by the mat
    tools.screw(0.0018, mat="blued", matrix=mat4(rot_x(85.0), (0.63, -0.50, 0.0016)), slot_deg=33.0, shank=0.005)
    tools_obj = tools.build("ToolMat_Tools", collection=SET, materials=["brass_set", "blued"], smooth_deg=40.0)
    return {"mat": mat_obj, "tools": tools_obj}


# ---------------------------------------------------------------------------
# claw-foot library spyglass, specimen cloche with an iron meteorite
# ---------------------------------------------------------------------------

def build_spyglass():
    g = Geo()
    base = Vector((-0.74, 0.44, 0.0))
    top_z = 0.30
    for k in range(3):  # claw legs
        a = math.radians(90.0 + 120.0 * k + 20.0)
        d = Vector((math.cos(a), math.sin(a), 0.0))
        pts = [base + d * 0.010 + Vector((0, 0, 0.075)), base + d * 0.050 + Vector((0, 0, 0.040)),
               base + d * 0.085 + Vector((0, 0, 0.010)), base + d * 0.100 + Vector((0, 0, 0.0045))]
        g.sweep([tuple(p) for p in pts], 0.0055, seg=16, mat="brass_set", radius_fn=lambda t: 0.0060 - 0.002 * t)
        g.revolve([(0.0, 0.0), (0.0075, 0.0), (0.0085, 0.004), (0.0060, 0.0085), (0.0, 0.0095)], seg=24,
                  mat="brass_set", matrix=mat4(loc=tuple(base + d * 0.100)))
    g.revolve([(0.0, 0.060), (0.016, 0.060), (0.018, 0.070), (0.012, 0.085), (0.008, 0.100), (0.0085, 0.240),
               (0.011, 0.255), (0.008, 0.270), (0.010, top_z - 0.012), (0.014, top_z - 0.006), (0.0, top_z)], seg=40,
              mat="brass_set", matrix=mat4(loc=(base.x, base.y, 0.0)))
    axis = Vector((0.50, 0.45, 0.74)).normalized()
    hub = Vector((base.x, base.y, top_z + 0.045))
    # yoke
    side = axis.cross(Vector((0, 0, 1))).normalized()
    for s in (-1, 1):
        g.bar((base.x + side.x * s * 0.002, base.y + side.y * s * 0.002, top_z - 0.004),
              tuple(hub + side * s * 0.031), 0.008, 0.004, mat="brass_set", up=tuple(side))
        g.cyl(0.0055, -0.003, 0.003, seg=24, mat="brass_set", matrix=mat4(frame_from_z(side), hub + side * s * 0.031))
    # three-draw tube: objective barrel Ø55 toward +axis, draws narrowing toward the eyepiece
    R = frame_from_z(axis, (0, 0, 1))
    segs = [(-0.230, -0.150, 0.0185), (-0.155, -0.070, 0.0205), (-0.075, 0.020, 0.0225), (0.015, 0.215, 0.0262)]
    for (a0, a1, r) in segs:
        g.cyl(r, a0, a1, seg=64, ch=0.0012, mat="brass_set", matrix=mat4(R, hub))
        g.cyl(r + 0.0018, a1 - 0.006, a1, seg=64, ch=0.0008, mat="brass_set", matrix=mat4(R, hub))  # draw collar
    g.cyl(0.0255, 0.212, 0.222, seg=64, ch=0.001, mat="leather", matrix=mat4(R, hub))  # objective hood rim
    g.cyl(0.0240, 0.020, 0.150, seg=64, ch=0.002, mat="leather", matrix=mat4(R, hub))  # leather-wrapped barrel
    g.cyl(0.0105, -0.245, -0.228, seg=40, ch=0.0012, mat="brass_set", matrix=mat4(R, hub))  # eyepiece
    g.cyl(0.0225, 0.2195, 0.2205, seg=64, ch=0.0002, mat="lens_dark", matrix=mat4(R, hub))
    spy = g.build("Spyglass", collection=SET, materials=["brass_set", "leather", "lens_dark"], smooth_deg=40.0)
    return spy


def build_cloche():
    c = Vector((0.44, 0.40, 0.0))
    g = Geo()
    g.revolve([(0.0, 0.0), (0.090, 0.0), (0.092, 0.004), (0.090, 0.012), (0.083, 0.016), (0.080, 0.024),
               (0.076, 0.027), (0.0, 0.027)], seg=96, mat="ebony", matrix=mat4(loc=tuple(c)))
    g.cyl(0.0018, 0.027, 0.080, seg=16, mat="brass_set", matrix=mat4(loc=tuple(c)))     # brass pin
    g.box((0.030, 0.0005, 0.016), center=(c.x + 0.034, c.y - 0.050, 0.027 + 0.008), ch=0.0002, mat="label",
          matrix=None)
    base = g.build("Cloche_Base", collection=SET, materials=["ebony", "brass_set", "label"], smooth_deg=40.0)
    # thick-walled bell jar (3 mm) with a knob
    prof = [(0.0745, 0.0275), (0.0745, 0.180), (0.0720, 0.205), (0.0630, 0.228), (0.0450, 0.245), (0.0200, 0.2535),
            (0.0, 0.2550)]
    jar = B.lathe("Cloche_Glass", prof, segments=96, thickness=0.003, collection=SET)
    jar.location = c
    g = Geo()
    g.revolve([(0.0, 0.2535), (0.011, 0.2535), (0.014, 0.258), (0.010, 0.266), (0.0135, 0.272), (0.0, 0.275)],
              seg=40, mat="knob_glass", matrix=mat4(loc=tuple(c)))
    knob = g.build("Cloche_Knob", collection=SET, materials=["knob_glass"], smooth_deg=60.0)
    # iron meteorite: fused, noise-displaced blobs on the pin
    rng = seeded(808)
    blobs = []
    for i in range(6):
        r = rng.uniform(0.016, 0.026)
        bg = Geo()
        prof = [(0.0, -r)] + [(r * math.sin(t) * rng.uniform(0.85, 1.1), -r * math.cos(t))
                              for t in (math.pi * k / 10 for k in range(1, 10))] + [(0.0, r)]
        bg.revolve(prof, seg=24, mat="meteorite",
                   radial_fn=lambda t, z, rr, s=rng.random(): rr * (1 + 0.12 * math.sin(3 * t + s * 6) * math.cos(5 * z / 0.02)))
        ob = bg.build(f"_Blob{i}", collection=SET, smooth_deg=None)
        ob.location = (c.x + rng.uniform(-0.018, 0.018), c.y + rng.uniform(-0.015, 0.015), 0.105 + rng.uniform(-0.016, 0.02))
        ob.rotation_euler = (rng.uniform(0, 3), rng.uniform(0, 3), rng.uniform(0, 3))
        blobs.append(ob)
    met = B.fuse_organic("Cloche_Meteorite", blobs, voxel_size=0.0022, smooth_iterations=3, remove_sources=True,
                         collection=SET)
    return {"base": base, "jar": jar, "knob": knob, "meteorite": met}


def build_haze():
    return B.mist_volume("ObservatoryHaze", size=(3.2, 5.2, 2.4), center=(-0.9, 1.6, -0.4), density=0.0045,
                         height_falloff=12.0, noise_scale=0.9, anisotropy=0.45, color=(0.86, 0.90, 1.0),
                         edge_softness=0.5)
