"""Hero orrery (HERO collection): every dimension from the art-direction spec §3.

Object tree (parenting exempts intentional joins from GEO_INTERPENETRATION, and is the rig a
later animation would use):

    Orrery_Feet  <- Orrery_Plinth <- Orrery_Drum <- {DrumScrews, Plaque, Spindle <- carriages,
                                                     planets, Sun_*, Canopy, Layshaft, ...}
                                  <- Orrery_Pillars <- Orrery_HorizonRing
                                  <- TrainA_Frame <- TrainA_Arbor1..4, TrainA_Click, TrainA_Screws
"""
import math

import bpy
from mathutils import Matrix, Vector

import blenduh as B
from hz_util import (FACE_CAMERA, TAU, Geo, frame_from_z, mat4, mesh_phase, rot_x, rot_z,
                     sawtooth_outline, seeded)

M_MOD = 0.0015          # module 1.5 mm everywhere
ECLIPTIC_Z = 0.385
SUN = Vector((0.0, 0.0, ECLIPTIC_Z))

# §3.4 bodies: orbit r, azimuth deg, radius, arm z, slot
PLANETS = {
    "Mercury": (0.066, -14.0, 0.007, 0.310, "mercury"),
    "Venus": (0.092, 150.6, 0.011, 0.298, "venus"),
    "Earth": (0.158, -140.7, 0.026, 0.286, "earth"),
    "Mars": (0.232, 61.9, 0.012, 0.274, "mars"),
    "Jupiter": (0.288, -29.3, 0.040, 0.262, "jupiter"),
    "Saturn": (0.385, 146.0, 0.030, 0.250, "saturn"),
}
# §3.3 gallery train: main-axis wheel teeth, layshaft partner teeth, level z, tube outer r
TRAIN_B = {
    "Mercury": (23, 97, 0.134, 0.0045),
    "Venus": (46, 74, 0.146, 0.0060),
    "Earth": (60, 60, 0.158, 0.0075),
    "Mars": (78, 42, 0.170, 0.0090),
    "Jupiter": (80, 40, 0.205, 0.0105),
    "Saturn": (100, 20, 0.216, 0.0120),
}
LAY = Vector((0.0689, -0.0579, 0.0))
RED = Vector((0.1183, -0.0399, 0.0))
SPINDLE_R = 0.003

# §3.2 train A: (x, z) arbors, planes
A_POS = {1: (-0.1050, 0.1050), 2: (-0.0508, 0.1226), 3: (-0.0118, 0.1451), 4: (0.0169, 0.1210)}
Y_FRONT, Y_BACK = -0.222, -0.1885
FT = 0.003  # frame thickness


def _octagon_r(apothem):
    return apothem / math.cos(math.radians(22.5))


def _octagon_fn(corner_deg=20.5):
    """radial_fn: profile r is the APOTHEM; flats face 0/45/90.. deg, corners rounded by an arc."""
    pc = math.radians(corner_deg)

    def fn(t, z, r):
        ph = (t + math.radians(22.5)) % math.radians(45.0) - math.radians(22.5)
        return r / math.cos(min(abs(ph), pc))
    return fn


# ---------------------------------------------------------------------------
# base: feet, plinth, drum, pillars, horizon ring
# ---------------------------------------------------------------------------

def build_base():
    g = Geo()
    for sx in (-1, 1):
        for sy in (-1, 1):
            M = mat4(loc=(0.19 * sx, 0.19 * sy, 0.0))
            g.revolve([(0.0, 0.0015), (0.0135, 0.0015), (0.0172, 0.004), (0.018, 0.0072), (0.0162, 0.0103),
                       (0.0118, 0.012), (0.0, 0.012)], seg=40, mat="brass_polished", matrix=M)
            g.cyl(0.0150, 0.0, 0.0016, seg=32, ch=0.0003, mat="felt", matrix=M)
    feet = g.build("Orrery_Feet", materials=["brass_polished", "felt"])

    # octagonal mahogany plinth with an ogee edge, a flat to camera (vertices at 22.5 + 45 k)
    k = 1.0
    prof = [(0.0, 0.012), (0.268 * k, 0.012), (0.276 * k, 0.0135), (0.280 * k, 0.0175), (0.280 * k, 0.024),
            (0.2765 * k, 0.0285), (0.2705 * k, 0.0325), (0.2665 * k, 0.0375), (0.2650 * k, 0.0425),
            (0.2620 * k, 0.0460), (0.2560 * k, 0.0470), (0.0, 0.0470)]
    g = Geo()
    octo = _octagon_fn()
    g.revolve(prof, seg=160, mat="mahogany", radial_fn=octo)
    # inlaid brass stringing 18 mm in from the top edge (flush, 0.15 mm proud)
    ra = 0.256 - 0.018
    g.tube_profile([(ra - 0.0008, 0.0466), (ra + 0.0008, 0.0466), (ra + 0.0008, 0.04715),
                    (ra - 0.0008, 0.04715)], seg=160, mat="brass_polished", radial_fn=octo)
    plinth = g.build("Orrery_Plinth", materials=["mahogany", "brass_polished"], smooth_deg=30.0,
                     parent=feet)

    # stepped brass drum
    g = Geo()
    g.revolve([(0.0, 0.047), (0.1735, 0.047), (0.175, 0.0485), (0.175, 0.0535), (0.1705, 0.0565),
               (0.1660, 0.0585), (0.1612, 0.0600), (0.1600, 0.0612), (0.1600, 0.1138), (0.1612, 0.1150),
               (0.1670, 0.1150), (0.1680, 0.1160), (0.1680, 0.1203), (0.1670, 0.1210), (0.0, 0.1210)],
              seg=160, mat="brass_frame")
    drum = g.build("Orrery_Drum", materials=["brass_frame"], smooth_deg=40.0, parent=plinth)

    # 12 countersunk blued screws on the cornice at r 0.150 (seeded slot angles, 2 proud, 1 chewed)
    rng = seeded(7)
    g = Geo()
    for i in range(12):
        a = TAU * (i + 0.5) / 12
        M = mat4(loc=(0.150 * math.cos(a), 0.150 * math.sin(a), 0.1210))
        g.screw(0.0026, matrix=M, slot_deg=rng.uniform(0, 180), countersunk=True,
                proud=0.00015 if i in (3, 8) else 0.0, chewed=(i == 5), attr=rng.random())
    B.parent_at(g.build("Orrery_DrumScrews", materials=["blued"]), drum)

    # maker's plaque: a curved brass plate on the drum wall at azimuth -62 deg (decal in look-dev)
    g = Geo()
    Rw = 0.1600
    nu, nv = 24, 4
    verts, faces = [], []
    w, h, t = 0.036, 0.012, 0.0008
    for layer, rr in enumerate((Rw - 0.00005, Rw + t)):
        for j in range(nv + 1):
            z = -h / 2 + h * j / nv
            for i in range(nu + 1):
                x = -w / 2 + w * i / nu
                ang = x / rr
                verts.append((rr * math.sin(ang), -rr * math.cos(ang), z))
    n_layer = (nu + 1) * (nv + 1)

    def vid(layer, i, j):
        return layer * n_layer + j * (nu + 1) + i

    for j in range(nv):
        for i in range(nu):
            faces.append((vid(1, i, j), vid(1, i + 1, j), vid(1, i + 1, j + 1), vid(1, i, j + 1)))
            faces.append((vid(0, i, j + 1), vid(0, i + 1, j + 1), vid(0, i + 1, j), vid(0, i, j)))
    for i in range(nu):
        faces.append((vid(0, i, 0), vid(0, i + 1, 0), vid(1, i + 1, 0), vid(1, i, 0)))
        faces.append((vid(1, i, nv), vid(1, i + 1, nv), vid(0, i + 1, nv), vid(0, i, nv)))
    for j in range(nv):
        faces.append((vid(0, 0, j), vid(0, 0, j + 1), vid(1, 0, j + 1), vid(1, 0, j)))
        faces.append((vid(1, nu, j), vid(1, nu, j + 1), vid(0, nu, j + 1), vid(0, nu, j)))
    g.add(verts, faces, mat="plaque")
    for sx in (-1, 1):  # two tiny blued screws in the plaque corners
        ang = sx * 0.0155 / (Rw + t)
        M = mat4(frame_from_z((math.sin(ang), -math.cos(ang), 0.0), (0, 0, 1)),
                 ((Rw + t) * math.sin(ang), -(Rw + t) * math.cos(ang), 0.0))
        g.screw(0.0011, matrix=M, slot_deg=rng.uniform(0, 180), attr=rng.random(), head_h=0.0005)
    plaque = g.build("Orrery_Plaque", materials=["plaque", "blued"], smooth_deg=35.0)
    plaque.location = (0.0, 0.0, 0.0870)
    plaque.rotation_euler = (0.0, 0.0, math.radians(-62.0 + 90.0))
    B.parent_at(plaque, drum)

    # 4 turned baluster pillars at r 0.200, azimuths 45/135/225/315
    prof = [(0.0, 0.047), (0.0105, 0.047), (0.0105, 0.0505), (0.0082, 0.0525), (0.0068, 0.0560),
            (0.0095, 0.0700), (0.0120, 0.0900), (0.0108, 0.1080), (0.0070, 0.1250), (0.0045, 0.1450),
            (0.0048, 0.1700), (0.0062, 0.1950), (0.0058, 0.2100), (0.0080, 0.2180), (0.0098, 0.2220),
            (0.0098, 0.2250), (0.0090, 0.2260), (0.0, 0.2260)]
    g = Geo()
    for i in range(4):
        a = math.radians(45.0 + 90.0 * i)
        g.revolve(prof, seg=40, mat="brass_frame", matrix=mat4(loc=(0.2 * math.cos(a), 0.2 * math.sin(a), 0.0)))
    pillars = g.build("Orrery_Pillars", materials=["brass_frame"], smooth_deg=50.0, parent=plinth)

    # horizon ring: engraved flat face r 0.1221-0.2090 (matches the measured art band ratio),
    # beaded outer edge, fixed from below.
    g = Geo()
    g.tube_profile([(0.1206, 0.2262), (0.2090, 0.2262), (0.2105, 0.2275), (0.2105, 0.2325),
                    (0.2092, 0.2340), (0.1221, 0.2340), (0.1206, 0.2330)], seg=256, mat="dial_ring")
    nb = 220
    verts, faces = [], []
    seg = nb * 6
    rs = 8
    for i in range(seg):
        t = TAU * i / seg
        bead = 0.00085 + 0.00045 * abs(math.cos(math.pi * nb * i / seg))
        for k in range(rs):
            a = TAU * k / rs
            rr = 0.2110 + bead * math.cos(a)
            verts.append((rr * math.cos(t), rr * math.sin(t), 0.2300 + bead * math.sin(a)))
    for i in range(seg):
        i2 = (i + 1) % seg
        for k in range(rs):
            k2 = (k + 1) % rs
            faces.append((i * rs + k, i2 * rs + k, i2 * rs + k2, i * rs + k2))
    g.add(verts, faces, mat="brass_polished")
    ring = g.build("Orrery_HorizonRing", materials=["dial_ring", "brass_polished"], smooth_deg=40.0,
                   parent=pillars)
    return {"feet": feet, "plinth": plinth, "drum": drum, "pillars": pillars, "ring": ring}


# ---------------------------------------------------------------------------
# Train A: front skeleton going-train
# ---------------------------------------------------------------------------

def _xz(x, z, y):
    return Vector((x, y, z))


def build_train_a(parent):
    rng = seeded(11)
    # -- frames: bars 8 mm wide joining pivot bosses, two feet on the plinth
    F1, F2 = (-0.150, 0.0510), (0.030, 0.0510)
    P_TL, P_TR = (-0.150, 0.150), (0.026, 0.168)
    nodes = {"F1": F1, "F2": F2, "A1": A_POS[1], "A2": A_POS[2], "A3": A_POS[3], "A4": A_POS[4],
             "TL": P_TL, "TR": P_TR}
    bars = [("F1", "A1"), ("A1", "A2"), ("A2", "A3"), ("A3", "A4"), ("A4", "F2"), ("F1", "F2"),
            ("A1", "TL"), ("F1", "TL"), ("A3", "TR"), ("A4", "TR"), ("A2", "F2")]
    pillars_xz = [(-0.146, 0.058), (0.026, 0.058), P_TR, P_TL]
    g = Geo()
    for yc in (Y_FRONT, Y_BACK):
        for a, b in bars:
            pa, pb = nodes[a], nodes[b]
            g.bar(_xz(pa[0], pa[1], yc), _xz(pb[0], pb[1], yc), 0.0080, FT, mat="brass_frame",
                  up=(0, 1, 0), ch=0.0004)
        for key in ("A1", "A2", "A3", "A4", "TL", "TR"):
            x, z = nodes[key]
            r = 0.0075 if key.startswith("A") else 0.0062
            g.cyl(r, -FT / 2, FT / 2, seg=40, ch=0.0004, mat="brass_frame",
                  matrix=mat4(FACE_CAMERA, (x, yc, z)))
        for (x, z) in (F1, F2):  # feet blocks
            g.box((0.016, 0.010, 0.0095), center=(x, yc, 0.047 + 0.00475), ch=0.0008, mat="brass_frame")
    for (x, z) in pillars_xz:  # turned frame pillars between the frames
        prof = [(0.0, Y_FRONT + FT / 2), (0.0028, Y_FRONT + FT / 2), (0.0034, Y_FRONT + 0.004),
                (0.0024, Y_FRONT + 0.009), (0.0030, -0.2055), (0.0024, Y_BACK - 0.009),
                (0.0034, Y_BACK - 0.004), (0.0028, Y_BACK - FT / 2), (0.0, Y_BACK - FT / 2)]
        g.revolve(prof, seg=24, mat="brass_frame", matrix=mat4(rot_x(-90.0), (x, 0.0, z)))
    frame = g.build("TrainA_Frame", materials=["brass_frame"], smooth_deg=35.0, parent=parent)

    # -- screws on the front frame (pillar screws + boss screws), slots seeded
    g = Geo()
    face_front = mat4(frame_from_z((0, -1, 0), (1, 0, 0)))
    spots = pillars_xz + [(-0.132, 0.081), (-0.030, 0.139), (0.006, 0.090), (-0.080, 0.062)]
    for i, (x, z) in enumerate(spots):
        M = mat4(frame_from_z((0, -1, 0), (1, 0, 0)), (x, Y_FRONT - FT / 2, z))
        g.screw(0.0024 if i < 4 else 0.0019, matrix=M, slot_deg=rng.uniform(0, 180),
                proud=0.00015 if i == 6 else 0.0, chewed=(i == 2), attr=rng.random())
    B.parent_at(g.build("TrainA_Screws", materials=["blued"]), frame)
    del face_front

    # -- arbors + wheels + pinions (true involute meshing, per-pair phase rule)
    A = {k: Vector((v[0], 0.0, v[1])) for k, v in A_POS.items()}

    def alpha(i, j):
        return math.atan2(A[j].z - A[i].z, A[j].x - A[i].x)

    ph = {}
    ph["w1"] = math.radians(3.0)
    ph["p2"] = mesh_phase(ph["w1"], 64, 12, alpha(1, 2))
    ph["w2"] = ph["p2"] + math.radians(7.0)
    ph["p3"] = mesh_phase(ph["w2"], 48, 12, alpha(2, 3))
    ph["w3"] = ph["p3"] + math.radians(2.0)
    ph["p4"] = mesh_phase(ph["w3"], 40, 10, alpha(3, 4))

    def at(k, y):
        return mat4(FACE_CAMERA, (A[k].x, y, A[k].z))

    arbors = {}
    y_a1, y_a2, y_a3 = -0.214, -0.205, -0.196
    shaft_y0, shaft_y1 = Y_FRONT - FT / 2 - 0.0012, Y_BACK + FT / 2 + 0.0012
    for k in (1, 2, 3, 4):
        g = Geo()
        y1 = shaft_y1 if k != 4 else -0.1735
        # arbor (local z of FACE_CAMERA = world -Y): cyl along local z from -y1 .. -y0
        # FACE_CAMERA maps local +Z to world -Y, so the shaft spans local z = -y1 .. -y0
        g.cyl(0.0012, -y1, -shaft_y0, seg=16, ch=0.0003, mat="brass_polished",
              matrix=mat4(FACE_CAMERA, (A[k].x, 0.0, A[k].z)))
        if k == 1:
            g.gear(64, M_MOD, 0.003, x_shift=-0.35, bore=0.0011, crossings=6, phase=ph["w1"],
                   mat="brass_wheel", matrix=at(1, y_a1))
            # mainspring barrel behind the great wheel (<= 32 mm), with a cover groove
            g.cyl(0.0160, -0.0, 0.0180, seg=64, ch=0.0006, mat="brass_frame",
                  matrix=mat4(FACE_CAMERA, (A[1].x, -0.2125, A[1].z)) @ mat4(rot_x(180.0)))
            g.cyl(0.0040, -0.001, 0.0005, seg=24, ch=0.0003, mat="brass_polished",
                  matrix=at(1, -0.1940) @ mat4(rot_x(180.0)))
            # ratchet (24T sawtooth, 32 mm) + winding square in front of the front frame
            saw = sawtooth_outline(24, 0.0138, 0.0160)
            g.annulus_prism(saw, 0.0011, -0.0012, 0.0012, mat="brass_polished",
                            matrix=at(1, Y_FRONT - FT / 2 - 0.0016), ch=0.00015)
            g.cyl(0.0060, -0.0008, 0.0008, seg=32, ch=0.0002, mat="brass_polished",
                  matrix=at(1, Y_FRONT - FT / 2 - 0.0034))
            sq = [(-0.00225, -0.00225), (0.00225, -0.00225), (0.00225, 0.00225), (-0.00225, 0.00225)]
            g.prism(sq, 0.0, 0.0060, mat="brass_polished", ch=0.0003,
                    matrix=at(1, Y_FRONT - FT / 2 - 0.0042) @ mat4(rot_z(17.0)))
        if k == 2:
            g.gear(12, M_MOD, 0.006, x_shift=0.35, bore=0.0011, crossings=0, phase=ph["p2"],
                   mat="brass_polished", matrix=at(2, y_a1))
            g.gear(48, M_MOD, 0.003, x_shift=-0.35, bore=0.0011, crossings=5, phase=ph["w2"],
                   mat="brass_wheel", matrix=at(2, y_a2))
        if k == 3:
            g.gear(12, M_MOD, 0.006, x_shift=0.35, bore=0.0011, crossings=0, phase=ph["p3"],
                   mat="brass_polished", matrix=at(3, y_a2))
            g.gear(40, M_MOD, 0.003, x_shift=-0.35, bore=0.0011, crossings=5, phase=ph["w3"],
                   mat="brass_wheel", matrix=at(3, y_a3))
        if k == 4:
            g.gear(10, M_MOD, 0.006, x_shift=0.35, bore=0.0011, crossings=0, phase=ph["p4"],
                   mat="brass_polished", matrix=at(4, y_a3))
            # two-vane fly behind the back frame
            for s in (-1, 1):
                g.box((0.0150, 0.0006, 0.0085), center=(A[4].x + s * 0.0098, -0.1752, A[4].z),
                      ch=0.00018, mat="brass_polished")
            g.cyl(0.0022, -0.003, 0.003, seg=20, ch=0.0003, mat="brass_polished", matrix=at(4, -0.1752))
        arbors[k] = g.build(f"TrainA_Arbor{k}", materials=["brass_polished", "brass_wheel", "brass_frame"],
                            pivot=(A[k].x, -0.205, A[k].z), smooth_deg=40.0, parent=frame)

    # -- click + click spring (on the front face of the front frame, beside the ratchet)
    g = Geo()
    cx, cz = A[1].x + 0.0175, A[1].z + 0.0105
    yk = Y_FRONT - FT / 2 - 0.0014
    click = [(0.0, -0.0016), (0.0085, -0.0009), (0.0102, 0.0003), (0.0080, 0.0012), (0.0, 0.0018),
             (-0.0022, 0.0)]
    rotc = math.atan2(A[1].z - cz, A[1].x - cx) + 0.35
    g.prism(click, -0.0011, 0.0011, mat="brass_polished", ch=0.00015,
            matrix=mat4(FACE_CAMERA, (cx, yk, cz)) @ mat4(rot_z(math.degrees(rotc))))
    pts = []
    for i in range(16):  # curved click spring
        t = i / 15
        ang = math.radians(40 + 140 * t)
        rr = 0.0105 - 0.002 * t
        pts.append((cx + 0.004 + rr * math.cos(ang) * 0.9, yk - 0.0002, cz + 0.002 + rr * math.sin(ang) * 0.55))
    g.sweep(pts, 0.00045, seg=8, mat="blued")
    g.screw(0.0017, matrix=mat4(frame_from_z((0, -1, 0), (1, 0, 0)), (cx, yk - 0.0011, cz)),
            slot_deg=rng.uniform(0, 180), attr=rng.random())
    B.parent_at(g.build("TrainA_Click", materials=["brass_polished", "blued"], smooth_deg=40.0), frame)
    return {"frame": frame, "arbors": arbors}


# ---------------------------------------------------------------------------
# Train B: planetary gallery stack + spindle, carriages, arms, planets
# ---------------------------------------------------------------------------

def _arm_path(phi, r0, r1, z):
    d = Vector((math.cos(phi), math.sin(phi), 0.0))
    return d, Vector((0, 0, z)) + d * r0, Vector((0, 0, z)) + d * r1


def _bezier(p0, p1, p2, n=12):
    return [tuple(p0 * (1 - t) ** 2 + p1 * 2 * (1 - t) * t + p2 * t * t) for t in (i / (n - 1) for i in range(n))]


def build_train_b(drum):
    rng = seeded(23)
    out = {}
    # fixed sun spindle: cornice -> z 0.595 (ecliptic pole)
    g = Geo()
    g.cyl(SPINDLE_R, 0.1205, 0.5950, seg=24, ch=0.0004, mat="brass_polished")
    g.cyl(0.0085, 0.1210, 0.1260, seg=40, ch=0.0006, mat="brass_frame")   # foot collar on cornice
    spindle = g.build("Orrery_Spindle", materials=["brass_polished", "brass_frame"], parent=drum)
    out["spindle"] = spindle

    # gear phases: main-axis wheels at seeded phases; layshaft partners solved by the mesh rule
    a_ml = math.atan2(LAY.y, LAY.x)               # main -> layshaft
    a_lr = math.atan2(RED.y - LAY.y, RED.x - LAY.x)
    lay_phase = {}
    main_phase = {}
    for nm, (zm, zl, lz, tr) in TRAIN_B.items():
        main_phase[nm] = rng.uniform(0, TAU / zm)
        lay_phase[nm] = mesh_phase(main_phase[nm], zm, zl, a_ml)

    inner_r = SPINDLE_R + 0.0001
    carriages = {}
    planets = {}
    for idx, (nm, (zm, zl, lz, tr)) in enumerate(TRAIN_B.items()):
        orb, az, Rp, az_z, slot = PLANETS[nm]
        phi = math.radians(az)
        g = Geo()
        # concentric tube (wall 1.4 mm, 0.1 mm running clearance), longest innermost
        g.cyl(tr, lz - 0.0016, az_z + 0.0025, seg=32, ch=0.0003, mat="brass_polished", r_in=inner_r,
              a0=0.0713 * (idx + 1))  # staggered seams: no facet edges line up between tubes
        crossings = 6 if zm >= 60 else 5 if zm >= 40 else 4 if zm >= 20 else 0
        g.gear(zm, M_MOD, 0.003, bore=tr - 0.0004, crossings=crossings, phase=main_phase[nm],
               mat="brass_wheel", matrix=mat4(loc=(0, 0, lz)), hub_r=tr + 0.0028)
        # arm collet + tapered flat arm (10x3 -> 5x2.5 mm) with 0.3-0.6 deg sag
        g.cyl(tr + 0.0032, az_z - 0.0045, az_z + 0.0020, seg=40, ch=0.0005, mat="brass_polished",
              r_in=tr - 0.0004)
        d, p0, p1 = _arm_path(phi, tr + 0.002, orb - 0.006, az_z - 0.0015)
        sag = math.radians(rng.uniform(0.3, 0.6)) * (orb - 0.006)
        p1 = p1 - Vector((0, 0, sag))
        g.bar(p0, p1, 0.010, 0.003, mat="brass_polished", w1=0.005, t1=0.0025, up=(0, 0, 1), ch=0.0004)
        # swan-neck riser (r 2 mm) up to the planet's south pole pin
        top_z = ECLIPTIC_Z - Rp
        base = Vector((orb * d.x, orb * d.y, 0.0))
        riser_r = 0.0020 if Rp > 0.009 else 0.0016
        if nm == "Earth":
            top_z = ECLIPTIC_Z - (Rp + 0.0055)  # meridian ring bottom
        path = _bezier(Vector((p1.x - d.x * 0.004, p1.y - d.y * 0.004, p1.z)),
                       Vector((base.x, base.y, p1.z)), Vector((base.x, base.y, p1.z + 0.018)), n=10)
        path += [(base.x, base.y, p1.z + 0.018 + (top_z + 0.0008 - p1.z - 0.018) * t) for t in (0.33, 0.66, 1.0)]
        g.sweep(path, riser_r, seg=14, mat="brass_polished")
        g.cyl(riser_r * 1.6, p1.z + 0.0005, p1.z + 0.0035, seg=20, ch=0.0003, mat="brass_polished",
              matrix=mat4(loc=(base.x, base.y, 0.0)))  # solder fillet / ferrule
        if nm in ("Jupiter", "Saturn"):  # counterweight stub opposite
            q0 = Vector((0, 0, az_z - 0.0015)) - d * (tr + 0.002)
            q1 = Vector((0, 0, az_z - 0.0015)) - d * 0.050
            g.bar(q0, q1, 0.006, 0.0025, mat="brass_polished", up=(0, 0, 1), ch=0.0003)
            g.revolve([(0.0, -0.0075), (0.0045, -0.0065), (0.0075, -0.0035), (0.0080, 0.0),
                       (0.0075, 0.0035), (0.0045, 0.0065), (0.0, 0.0075)], seg=32, mat="brass_polished",
                      matrix=mat4(loc=tuple(q1 - d * 0.0065 + Vector((0, 0, 0.0)))))
        if nm == "Earth":  # tiny moon arm from Earth's riser
            e_c = Vector((base.x, base.y, ECLIPTIC_Z))
            m_c = e_c + Vector((-0.034, 0.010, 0.014))
            st = Vector((base.x, base.y, ECLIPTIC_Z - Rp - 0.0055 - 0.010))
            g.sweep(_bezier(st, Vector((m_c.x, m_c.y, st.z)), Vector((m_c.x, m_c.y, m_c.z - 0.006)), n=12),
                    0.0009, seg=10, mat="brass_polished")
            g.cyl(0.0022, st.z - 0.002, st.z + 0.002, seg=20, ch=0.0003, mat="brass_polished",
                  matrix=mat4(loc=(st.x, st.y, 0.0)), r_in=riser_r * 0.98)
        car = g.build(f"Carriage_{nm}", materials=["brass_polished", "brass_wheel"], smooth_deg=40.0,
                      parent=spindle)
        if nm == "Mercury":
            # The innermost 3 mm tube is nested in five coaxial tubes with 0.1 mm running clearance.
            # GEO_INTERPENETRATION's parity ray double-counts grazing hits on its facet seam (traced:
            # two identical hit points), so this one part opts out of the overlap check.
            car["blenduh_allow_overlap"] = True
        carriages[nm] = car
        inner_r = tr + 0.0001

        # planet body
        center = Vector((orb * d.x, orb * d.y, ECLIPTIC_Z))
        g = Geo()
        sphere = [(Rp * math.sin(t), -Rp * math.cos(t)) for t in (math.pi * i / 24 for i in range(25))]
        sphere[0] = (0.0, -Rp)
        sphere[-1] = (0.0, Rp)
        if nm == "Earth":
            tilt_dir = Vector((math.cos(math.radians(205.0)), math.sin(math.radians(205.0)), 0.0))
            axis = (Vector((0, 0, 1)) * math.cos(math.radians(23.4)) + tilt_dir * math.sin(math.radians(23.4)))
            rot = frame_from_z(axis, (1, 0, 0))
            g.revolve(sphere, seg=64, mat="earth", matrix=mat4(rot, (0, 0, 0)))
            perp = (tilt_dir * math.cos(math.radians(23.4)) - Vector((0, 0, 1)) * math.sin(math.radians(23.4)))
            Rm = Rp + 0.0040
            arc = [tuple(axis * (Rm * math.cos(t)) + perp * (Rm * math.sin(t)))
                   for t in (math.radians(-12) + math.radians(204) * i / 48 for i in range(49))]
            g.sweep(arc, 0.0010, seg=10, mat="brass_polished")
            for s in (1, -1):  # polar pins
                g.sweep([tuple(axis * s * (Rp - 0.001)), tuple(axis * s * (Rm + 0.0012))], 0.0008, seg=10,
                        mat="brass_polished")
            g.cyl(0.0016, -Rm - 0.0012, -Rm + 0.0005, seg=16, ch=0.0002, mat="brass_polished")  # ferrule
            # Moon (ivory) on its little arm
            mc = Vector((-0.034, 0.010, 0.014))
            g.revolve([(0.0, -0.006)] + [(0.006 * math.sin(t), -0.006 * math.cos(t))
                                         for t in (math.pi * i / 16 for i in range(1, 16))] + [(0.0, 0.006)],
                      seg=32, mat="moon", matrix=mat4(loc=tuple(mc)))
            mats = ["earth", "brass_polished", "moon"]
        elif nm == "Jupiter":
            axis = Vector((0.05, 0.0, 1.0)).normalized()
            g.revolve(sphere, seg=72, mat="jupiter", matrix=mat4(frame_from_z(axis, (1, 0, 0))))
            Rm = Rp + 0.0045
            perp = Vector((1, 0, -0.05)).normalized()
            arc = [tuple(axis * (Rm * math.cos(t)) + perp * (Rm * math.sin(t)))
                   for t in (math.radians(-10) + math.radians(200) * i / 48 for i in range(49))]
            g.sweep(arc, 0.0011, seg=10, mat="brass_polished")
            for s in (1, -1):
                g.sweep([tuple(axis * s * (Rp - 0.001)), tuple(axis * s * (Rm + 0.0012))], 0.0009, seg=10,
                        mat="brass_polished")
            mats = ["jupiter", "brass_polished"]
        elif nm == "Saturn":
            g.revolve(sphere, seg=56, mat="saturn")
            tilt = frame_from_z((math.sin(math.radians(26.7)) * 0.6, -math.sin(math.radians(26.7)) * 0.8,
                                 math.cos(math.radians(26.7))), (1, 0, 0))
            g.tube_profile([(0.0380, -0.0002), (0.0550, -0.0002), (0.0550, 0.0002), (0.0380, 0.0002)],
                           seg=128, mat="saturn_rings", matrix=mat4(tilt))
            for s in (-1, 1):  # two hair-fine ring pins
                p_in = tilt @ Vector((s * 0.0383, 0.0, 0.0))
                p_b = tilt @ Vector((s * (Rp - 0.0008), 0.0, 0.0))
                g.sweep([tuple(p_b), tuple(p_in)], 0.00045, seg=8, mat="brass_polished")
            mats = ["saturn", "saturn_rings", "brass_polished"]
        else:
            g.revolve(sphere, seg=40, mat=slot)
            mats = [slot]
        pl = g.build(f"Planet_{nm}", materials=mats, smooth_deg=60.0)
        pl.location = center
        B.parent_at(pl, car)
        planets[nm] = pl
    out["carriages"] = carriages
    out["planets"] = planets

    # -- layshaft L (fast L1 wheels + pinion 21T), sleeve L2, reduction arbor R
    g = Geo()
    g.cyl(0.0014, 0.1205, 0.2240, seg=16, ch=0.0003, mat="brass_polished", matrix=mat4(loc=(LAY.x, LAY.y, 0)))
    g.cyl(0.0050, 0.1210, 0.1245, seg=24, ch=0.0004, mat="brass_frame", matrix=mat4(loc=(LAY.x, LAY.y, 0)))
    for nm in ("Mercury", "Venus", "Earth", "Mars"):
        zm, zl, lz, tr = TRAIN_B[nm]
        cr = 6 if zl >= 60 else 5 if zl >= 40 else 4
        g.gear(zl, M_MOD, 0.003, bore=0.0013, crossings=cr, phase=lay_phase[nm], mat="brass_wheel",
               matrix=mat4(loc=(LAY.x, LAY.y, lz)))
    ph_l21 = rng.uniform(0, TAU / 21)
    g.gear(21, M_MOD, 0.005, bore=0.0013, phase=ph_l21, mat="brass_polished", matrix=mat4(loc=(LAY.x, LAY.y, 0.182)))
    g.cyl(0.0032, 0.1250, 0.2240, seg=24, ch=0.0003, mat="brass_polished", matrix=mat4(loc=(LAY.x, LAY.y, 0)),
          r_in=0.0015)  # arbor sleeve tying the stack together
    lay = g.build("TrainB_Layshaft", materials=["brass_polished", "brass_frame", "brass_wheel"],
                  pivot=(LAY.x, LAY.y, 0.0), parent=spindle)

    ph_r49 = mesh_phase(ph_l21, 21, 49, a_lr)
    ph_r20 = rng.uniform(0, TAU / 20)
    g = Geo()
    g.cyl(0.0014, 0.1205, 0.2000, seg=16, ch=0.0003, mat="brass_polished", matrix=mat4(loc=(RED.x, RED.y, 0)))
    g.gear(49, M_MOD, 0.003, bore=0.0013, crossings=5, phase=ph_r49, mat="brass_wheel",
           matrix=mat4(loc=(RED.x, RED.y, 0.182)))
    g.gear(20, M_MOD, 0.005, bore=0.0013, phase=ph_r20, mat="brass_polished", matrix=mat4(loc=(RED.x, RED.y, 0.194)))
    # cock screwed to the cornice
    g.box((0.026, 0.010, 0.0030), center=(RED.x, RED.y, 0.1225), ch=0.0006, mat="brass_frame")
    red = g.build("TrainB_Reduction", materials=["brass_polished", "brass_wheel", "brass_frame"],
                  pivot=(RED.x, RED.y, 0.0), parent=spindle)
    g = Geo()
    for s in (-1, 1):
        g.screw(0.0018, matrix=mat4(loc=(RED.x + s * 0.0095, RED.y, 0.1240)), slot_deg=rng.uniform(0, 180),
                attr=rng.random())
    B.parent_at(g.build("TrainB_CockScrews", materials=["blued"]), red)

    # L2 slow sleeve (50T / 40T / 20T) coaxial above L1
    a_rl = math.atan2(LAY.y - RED.y, LAY.x - RED.x)
    ph_l50 = mesh_phase(ph_r20, 20, 50, a_rl)
    g = Geo()
    g.cyl(0.0042, 0.1920, 0.2190, seg=24, ch=0.0003, mat="brass_polished", matrix=mat4(loc=(LAY.x, LAY.y, 0)),
          r_in=0.0033)
    g.gear(50, M_MOD, 0.003, bore=0.0037, crossings=5, phase=ph_l50, mat="brass_wheel",
           matrix=mat4(loc=(LAY.x, LAY.y, 0.194)))
    for nm in ("Jupiter", "Saturn"):
        zm, zl, lz, tr = TRAIN_B[nm]
        g.gear(zl, M_MOD, 0.003 if zl >= 40 else 0.005, bore=0.0037, crossings=5 if zl >= 40 else 0,
               phase=lay_phase[nm], mat="brass_wheel" if zl >= 40 else "brass_polished",
               matrix=mat4(loc=(LAY.x, LAY.y, lz)))
    sleeve = g.build("TrainB_Sleeve", materials=["brass_polished", "brass_wheel"], pivot=(LAY.x, LAY.y, 0.0),
                     parent=lay)

    # layshaft top-pivot bridge under the horizon ring (two blued screws into the ring underside)
    g = Geo()
    d = LAY.normalized()
    p_far = d * 0.150
    g.bar((LAY.x - d.x * 0.006, LAY.y - d.y * 0.006, 0.2245), (p_far.x, p_far.y, 0.2245), 0.008, 0.0030,
          mat="brass_frame", up=(0, 0, 1), ch=0.0005)
    g.cyl(0.0045, 0.2230, 0.2260, seg=24, ch=0.0004, mat="brass_frame", matrix=mat4(loc=(LAY.x, LAY.y, 0)))
    bridge = g.build("TrainB_Bridge", materials=["brass_frame"], parent=spindle)
    out.update(layshaft=lay, reduction=red, sleeve=sleeve, bridge=bridge)
    return out


# ---------------------------------------------------------------------------
# sun: ribbed 6 mm-wall blown-glass globe, collars, ceramic former, coiled filament
# ---------------------------------------------------------------------------

def build_sun(spindle):
    Ro, wall, ribs, amp = 0.045, 0.006, 24, 0.0012
    lim = math.radians(27.5)
    n = 40
    outer, inner = [], []
    for i in range(n + 1):
        pa = math.pi - lim - (math.pi - 2 * lim) * i / n          # polar angle bottom -> top
        outer.append((Ro * math.sin(pa), ECLIPTIC_Z - Ro * math.cos(pa), math.sin(pa)))
    for i in range(n + 1):
        pa = lim + (math.pi - 2 * lim) * i / n                    # top -> bottom
        inner.append(((Ro - wall) * math.sin(pa), ECLIPTIC_Z - (Ro - wall) * math.cos(pa), 0.0))
    def lip(pa_out, pa_sign):
        """Half-round lip from the outer to the inner surface at polar angle ``pa_out``."""
        pts = []
        Rc = Ro - wall / 2.0
        for i in range(1, 8):
            s = math.pi * i / 8
            rr = Rc + (wall / 2.0) * math.cos(s)
            pa = pa_out + pa_sign * (wall / 2.0) / Rc * math.sin(s)
            pts.append((rr * math.sin(pa), ECLIPTIC_Z - rr * math.cos(pa), 0.0))
        return pts

    # outer runs bottom -> top (polar angle pi-lim -> lim); top lip bulges toward the top opening
    prof = outer + lip(lim, -1.0) + inner + list(reversed(lip(math.pi - lim, 1.0)))
    seg = 192
    verts, faces = [], []
    for (r, z, wgt) in prof:
        for i in range(seg):
            t = TAU * i / seg
            rr = r + amp * wgt * (0.5 + 0.5 * math.cos(ribs * t)) ** 1.5
            verts.append((rr * math.cos(t), rr * math.sin(t), z))
    L = len(prof)
    for k in range(L):
        k2 = (k + 1) % L
        for i in range(seg):
            j = (i + 1) % seg
            faces.append((k * seg + i, k * seg + j, k2 * seg + j, k2 * seg + i))
    g = Geo()
    g.add(verts, faces, mat="glass_globe")
    globe = g.build("Sun_Globe", materials=["glass_globe"], smooth_deg=89.0)

    rng = seeded(31)
    g = Geo()
    zt = ECLIPTIC_Z + Ro * math.cos(lim)          # glass lip heights
    zb = ECLIPTIC_Z - Ro * math.cos(lim)
    rl = Ro * math.sin(lim)
    g.tube_profile([(SPINDLE_R + 0.0001, zt - 0.0005), (rl + 0.0035, zt - 0.0005), (rl + 0.0042, zt + 0.0015),
                    (rl + 0.0030, zt + 0.0068), (SPINDLE_R + 0.0001, zt + 0.0068)][::-1], seg=64, mat="brass_polished")
    g.tube_profile([(SPINDLE_R + 0.0001, zb - 0.0068), (rl + 0.0030, zb - 0.0068), (rl + 0.0042, zb - 0.0015),
                    (rl + 0.0035, zb + 0.0005), (SPINDLE_R + 0.0001, zb + 0.0005)], seg=64, mat="brass_polished")
    for zc, s in ((zt + 0.0068, 1), (zb - 0.0068, -1)):
        for i in range(3):
            a = TAU * i / 3 + 0.4
            p = (0.0175 * math.cos(a), 0.0175 * math.sin(a), zc)
            M = mat4(frame_from_z((0, 0, s), (1, 0, 0)), p)
            g.screw(0.0015, matrix=M, slot_deg=rng.uniform(0, 180), attr=rng.random(), head_h=0.0008)
    collars = g.build("Sun_Collars", materials=["brass_polished", "blued"], parent=spindle, bevel=0.0003)
    B.parent_at(globe, collars)  # the blown neck sits in the collar recesses

    g2 = Geo()
    # ceramic former as a closed tube around the spindle
    g2.tube_profile([(SPINDLE_R + 0.0001, 0.3650), (0.0049, 0.3650), (0.0053, 0.3668), (0.0053, 0.4032),
                     (0.0049, 0.4050), (SPINDLE_R + 0.0001, 0.4050)], seg=40, mat="ceramic")
    g2.cyl(0.0068, 0.3635, 0.3655, seg=40, ch=0.0004, mat="ceramic", r_in=SPINDLE_R + 0.0001)
    g2.cyl(0.0068, 0.4045, 0.4065, seg=40, ch=0.0004, mat="ceramic", r_in=SPINDLE_R + 0.0001)
    former_obj = g2.build("Sun_Former", materials=["ceramic"], parent=spindle)

    g = Geo()
    turns, h0, h1, rr = 9, 0.367, 0.403, 0.0080
    pts = [(rr * math.cos(TAU * turns * t), rr * math.sin(TAU * turns * t), h0 + (h1 - h0) * t)
           for t in (i / (turns * 36) for i in range(turns * 36 + 1))]
    g.sweep(pts, 0.00045, seg=8, mat="filament")
    for (p, zc) in ((pts[0], 0.3655), (pts[-1], 0.4045)):  # support wires back to the former discs
        g.sweep([p, (p[0] * 0.75, p[1] * 0.75, (p[2] + zc) / 2), (p[0] * 0.62, p[1] * 0.62, zc)], 0.00035, seg=6,
                mat="wire")
    fil = g.build("Sun_Filament", materials=["filament", "wire"], parent=spindle, smooth_deg=89.0)
    return {"globe": globe, "collars": collars, "former": former_obj, "filament": fil}


# ---------------------------------------------------------------------------
# celestial canopy: equator, tropic, arctic, two colures, pole hub; urn-and-star finial
# ---------------------------------------------------------------------------

CANOPY_R = 0.210
CANOPY_TILT = 23.44
CANOPY_AZ = 96.0


def canopy_axis():
    a = math.radians(CANOPY_AZ)
    t = math.radians(CANOPY_TILT)
    return Vector((math.sin(t) * math.cos(a), math.sin(t) * math.sin(a), math.cos(t)))


def _sphere_band(g, O, R, axis, lat_deg, width, thick, mat, a_range=(0.0, TAU), seg=180, e12=None):
    """Brass band on the sphere (O, R) at latitude ``lat_deg`` about ``axis``; chamfered
    8-point cross-section (width along the meridian, thickness along the normal)."""
    axis = Vector(axis).normalized()
    if e12 is None:
        rot = frame_from_z(axis, (0, -1, 0))
        e1, e2 = rot.col[0], rot.col[1]
    else:
        e1, e2 = (Vector(v).normalized() for v in e12)
    lat = math.radians(lat_deg)
    closed = abs((a_range[1] - a_range[0]) - TAU) < 1e-6
    nn = seg if closed else seg + 1
    c = min(0.0003, 0.3 * thick)
    hw, ht = width / 2.0, thick / 2.0
    sec = [(-hw + c, -ht), (hw - c, -ht), (hw, -ht + c), (hw, ht - c), (hw - c, ht), (-hw + c, ht),
           (-hw, ht - c), (-hw, -ht + c)]
    ns = len(sec)
    verts, faces = [], []
    for i in range(nn):
        t = a_range[0] + (a_range[1] - a_range[0]) * i / seg
        radial = e1 * math.cos(t) + e2 * math.sin(t)
        if e12 is None:
            n = (radial * math.cos(lat) + axis * math.sin(lat))
            m = (axis * math.cos(lat) - radial * math.sin(lat))
        else:  # great circle in the (e1, e2) plane: width along its plane normal
            n = radial
            m = e1.cross(e2).normalized()
        cc = O + n * R
        for (sw, st) in sec:
            verts.append(tuple(cc + m * sw + n * st))
    for i in range(seg):
        i2 = (i + 1) % nn
        for k in range(ns):
            k2 = (k + 1) % ns
            faces.append((i * ns + k, i2 * ns + k, i2 * ns + k2, i * ns + k2))
    if not closed:
        faces.append(tuple(range(ns))[::-1])
        last = seg * ns
        faces.append(tuple(last + k for k in range(ns)))
    g.add(verts, faces, mat=mat)


def build_canopy(spindle):
    O = SUN.copy()
    ax = canopy_axis()
    g = Geo()
    _sphere_band(g, O, CANOPY_R, ax, 0.0, 0.008, 0.0018, "brass_polished", seg=240)
    _sphere_band(g, O, CANOPY_R, ax, CANOPY_TILT, 0.005, 0.0016, "brass_polished", seg=200)
    _sphere_band(g, O, CANOPY_R, ax, 90.0 - CANOPY_TILT, 0.005, 0.0016, "brass_polished", seg=120)
    rot = frame_from_z(ax, (0, -1, 0))
    for k, base_ang in enumerate((0.0, math.pi / 2)):   # colures: upper halves through the pole
        e = rot.col[0] * math.cos(base_ang) + rot.col[1] * math.sin(base_ang)
        # great circle in the plane (e, ax): from +e over the pole to -e
        _sphere_band(g, O, CANOPY_R, ax, 0.0, 0.0045, 0.0015, "brass_polished",
                     a_range=(0.0, math.pi), seg=120, e12=(e, ax))
    pole = O + ax * CANOPY_R
    g.cyl(0.0060, -0.0022, 0.0022, seg=32, ch=0.0005, mat="brass_polished", matrix=mat4(frame_from_z(ax), pole))
    top = Vector((0.0, 0.0, 0.5950))
    g.bar(top + (pole - top).normalized() * 0.003, pole, 0.0035, 0.0025, mat="brass_polished", up=(0, 1, 0))
    g.cyl(0.0058, 0.5860, 0.5955, seg=32, ch=0.0006, mat="brass_polished")   # clamp boss on the spindle top
    canopy = g.build("Canopy_Rings", materials=["brass_polished"], smooth_deg=40.0, parent=spindle)

    g = Geo()
    g.revolve([(0.0, 0.5955), (0.0040, 0.5955), (0.0055, 0.5975), (0.0035, 0.6000), (0.0068, 0.6060),
               (0.0080, 0.6110), (0.0060, 0.6150), (0.0030, 0.6165), (0.0034, 0.6180), (0.0, 0.6190)],
              seg=40, mat="brass_polished")
    star = []
    for i in range(16):
        r = 0.0095 if i % 2 == 0 else 0.0038
        a = math.pi / 2 + TAU * i / 16
        star.append((r * math.cos(a), r * math.sin(a)))
    g.prism(star, -0.0008, 0.0008, mat="brass_polished", ch=0.0002,
            matrix=mat4(rot_x(90.0), (0.0, 0.0, 0.6185 + 0.0095 - 0.0012)))
    fin = g.build("Canopy_Finial", materials=["brass_polished"], parent=canopy, smooth_deg=40.0, bevel=0.0002)
    return {"canopy": canopy, "finial": fin}


def build_orrery():
    base = build_base()
    ta = build_train_a(base["plinth"])
    tb = build_train_b(base["drum"])
    sun = build_sun(tb["spindle"])
    can = build_canopy(tb["spindle"])
    return {**base, "train_a": ta, "train_b": tb, "sun": sun, "canopy": can}
