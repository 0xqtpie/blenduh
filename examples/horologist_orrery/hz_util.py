"""Geometry kernel for the Horologist's Observatory scene (pure bpy / bmesh / numpy).

* ``Geo``      — accumulator: add analytic parts (revolve, chamfered box, convex hull, sweep,
                 involute gear, slotted screw) or absorb evaluated blenduh objects, each with its
                 own material slot and optional per-face float attribute, then ``build()`` one
                 smooth-shaded, normal-consistent object whose origin sits at a chosen pivot.
* ``gear_outline`` — true involute spur-gear outline (20° PA, profile shift, backlash).
* ``mesh_phase``   — per-pair tooth-in-gap phase rule from the art-direction spec §3.
"""
import math
import random

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

import blenduh as B

TAU = 2.0 * math.pi


# ---------------------------------------------------------------------------
# small math helpers
# ---------------------------------------------------------------------------

def frame_from_z(z_axis, x_hint=(1.0, 0.0, 0.0)):
    """3x3 rotation whose local +Z is ``z_axis`` (local X as close to ``x_hint`` as possible)."""
    z = Vector(z_axis).normalized()
    x = Vector(x_hint)
    if abs(x.normalized().dot(z)) > 0.95:
        x = Vector((0.0, 1.0, 0.0)) if abs(z.y) < 0.9 else Vector((1.0, 0.0, 0.0))
    x = (x - z * x.dot(z)).normalized()
    y = z.cross(x)
    return Matrix((x, y, z)).transposed()


def mat4(rot3=None, loc=(0.0, 0.0, 0.0)):
    m = (rot3 or Matrix.Identity(3)).to_4x4()
    m.translation = Vector(loc)
    return m


def rot_x(deg):
    return Matrix.Rotation(math.radians(deg), 3, "X")


def rot_y(deg):
    return Matrix.Rotation(math.radians(deg), 3, "Y")


def rot_z(deg):
    return Matrix.Rotation(math.radians(deg), 3, "Z")


# Train A wheels: local XY gear plane -> world XZ, local +Z -> world -Y (toward the camera).
FACE_CAMERA = rot_x(90.0)


# ---------------------------------------------------------------------------
# involute gears
# ---------------------------------------------------------------------------

def _inv(a):
    return math.tan(a) - a


def gear_outline(z, m, x_shift=0.0, pa_deg=20.0, backlash=0.04, flank_samples=6, tip_samples=3,
                 root_samples=4):
    """CCW (x, y) outline of an involute spur gear centred on the origin, tooth 0 on +X.

    Pitch r = m z / 2, addendum (1 + x) m, dedendum (1.25 - x) m, tooth thickness at the pitch
    circle m (pi/2 + 2 x tan a) - backlash * m. Below the base circle the flank is radial.
    """
    a = math.radians(pa_deg)
    rp = m * z / 2.0
    rb = rp * math.cos(a)
    ra = rp + m * (1.0 + x_shift)
    rf = rp - m * (1.25 - x_shift)
    s = m * (math.pi / 2.0 + 2.0 * x_shift * math.tan(a)) - backlash * m
    psi_p = s / (2.0 * rp)

    def half_angle(r):
        if r <= rb:
            return psi_p + _inv(a)
        return psi_p + _inv(a) - _inv(math.acos(rb / r))

    r0 = max(rb, rf)
    flank_r = [r0 + (ra - r0) * (i / flank_samples) for i in range(flank_samples + 1)]
    pitch = TAU / z
    pts = []
    for k in range(z):
        c = k * pitch
        # root arc from the previous gap middle up to this tooth's left flank foot
        lo = c - pitch / 2.0
        hi = c - half_angle(r0) - 0.04 * pitch
        for j in range(root_samples):
            t = lo + (hi - lo) * (j / root_samples)
            pts.append((rf * math.cos(t), rf * math.sin(t)))
        if rb > rf:
            t = c - half_angle(rb)
            pts.append((rf * math.cos(t), rf * math.sin(t)))
        for r in flank_r:  # leading flank, root -> tip
            t = c - half_angle(r)
            pts.append((r * math.cos(t), r * math.sin(t)))
        ht = half_angle(ra)
        for j in range(1, tip_samples):
            t = c - ht + 2.0 * ht * (j / tip_samples)
            pts.append((ra * math.cos(t), ra * math.sin(t)))
        for r in reversed(flank_r):  # trailing flank, tip -> root
            t = c + half_angle(r)
            pts.append((r * math.cos(t), r * math.sin(t)))
        if rb > rf:
            t = c + half_angle(rb)
            pts.append((rf * math.cos(t), rf * math.sin(t)))
        lo2 = c + half_angle(r0) + 0.04 * pitch
        hi2 = c + pitch / 2.0
        for j in range(1, root_samples):
            t = lo2 + (hi2 - lo2) * (j / root_samples)
            pts.append((rf * math.cos(t), rf * math.sin(t)))
    return pts, {"rp": rp, "ra": ra, "rf": rf, "rb": rb}


def mesh_phase(phi1, z1, z2, alpha):
    """Tooth-centre angle on gear 2 that puts a tooth in gear 1's gap on the line of centres."""
    return alpha + math.pi + math.pi / z2 - (phi1 - alpha) * z1 / z2


def sawtooth_outline(n, r_root, r_tip, samples=3):
    """Ratchet wheel: n asymmetric teeth (radial face + sloped back), CCW."""
    pts = []
    for k in range(n):
        a0 = k * TAU / n
        a1 = (k + 1) * TAU / n
        for j in range(samples):
            t = a0 + (a1 - a0) * 0.92 * (j / samples)
            r = r_root + (r_tip - r_root) * (j / samples) ** 1.2
            pts.append((r * math.cos(t), r * math.sin(t)))
        t = a0 + (a1 - a0) * 0.92
        pts.append((r_tip * math.cos(t), r_tip * math.sin(t)))
        pts.append((r_root * math.cos(t + 0.02 * (a1 - a0)), r_root * math.sin(t + 0.02 * (a1 - a0))))
    return pts


# ---------------------------------------------------------------------------
# the accumulator
# ---------------------------------------------------------------------------

class Geo:
    """Collect parts in world space; ``build`` makes one object (material slot per part)."""

    def __init__(self):
        self.verts = []        # list of np arrays (n, 3)
        self.faces = []        # list of lists of tuples (already offset)
        self.mats = []         # per face material slot name
        self.attr = []         # per face float attribute value
        self.uvs = []          # per face list of (u, v) per corner, or None
        self._n = 0

    # -- core
    def add(self, verts, faces, mat="default", matrix=None, attr=0.0, uvs=None):
        v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
        if matrix is not None:
            M = np.array(matrix)
            v = v @ M[:3, :3].T + M[:3, 3]
        off = self._n
        self.verts.append(v)
        per_face = isinstance(mat, (list, tuple))
        for i, f in enumerate(faces):
            self.faces.append(tuple(off + j for j in f))
            self.mats.append(mat[i] if per_face else mat)
            self.attr.append(float(attr))
            self.uvs.append(uvs[i] if uvs is not None else None)
        self._n += len(v)
        return self

    def add_obj(self, obj, mat="default", attr=0.0, remove=True, keep_uv=False):
        """Absorb an object's evaluated mesh (modifiers applied) in world space."""
        dg = bpy.context.evaluated_depsgraph_get()
        ob = obj.evaluated_get(dg)
        me = ob.to_mesh()
        try:
            n = len(me.vertices)
            co = np.empty(n * 3)
            me.vertices.foreach_get("co", co)
            co = co.reshape(n, 3)
            M = np.array(ob.matrix_world)
            co = co @ M[:3, :3].T + M[:3, 3]
            faces = [tuple(p.vertices) for p in me.polygons]
            uvs = None
            if keep_uv and me.uv_layers.active is not None:
                uvl = me.uv_layers.active.data
                uvs = [[tuple(uvl[li].uv) for li in p.loop_indices] for p in me.polygons]
        finally:
            ob.to_mesh_clear()
        self.add(co, faces, mat=mat, attr=attr, uvs=uvs)
        if remove:
            me_data = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            if me_data is not None and me_data.users == 0:
                bpy.data.meshes.remove(me_data)
        return self

    def extend(self, other):
        off = self._n
        self.verts.extend(other.verts)
        for f, m, a, uv in zip(other.faces, other.mats, other.attr, other.uvs):
            self.faces.append(tuple(off + j for j in f))
            self.mats.append(m)
            self.attr.append(a)
            self.uvs.append(uv)
        self._n += other._n
        return self

    # -- analytic parts
    def revolve(self, profile, seg=48, mat="default", matrix=None, attr=0.0, a0=0.0,
                radial_fn=None):
        """Closed solid of revolution about local Z. ``profile`` = [(r, z)] bottom->top; a first
        or last point with r == 0 becomes a pole, otherwise the end is capped with an n-gon.
        ``radial_fn(theta, z, r) -> r'`` modulates the radius (ribs, flutes)."""
        verts, faces = [], []
        rings = []
        for (r, z) in profile:
            if r <= 1e-9:
                rings.append([len(verts)])
                verts.append((0.0, 0.0, z))
                continue
            ring = []
            for i in range(seg):
                t = a0 + TAU * i / seg
                rr = radial_fn(t, z, r) if radial_fn else r
                ring.append(len(verts))
                verts.append((rr * math.cos(t), rr * math.sin(t), z))
            rings.append(ring)
        for ra, rb in zip(rings[:-1], rings[1:]):
            if len(ra) == 1 and len(rb) == 1:
                continue
            if len(ra) == 1:
                for i in range(seg):
                    faces.append((ra[0], rb[i], rb[(i + 1) % seg]))
            elif len(rb) == 1:
                for i in range(seg):
                    faces.append((ra[i], ra[(i + 1) % seg], rb[0]))
            else:
                for i in range(seg):
                    j = (i + 1) % seg
                    faces.append((ra[i], ra[j], rb[j], rb[i]))
        if len(rings[0]) > 1:
            faces.append(tuple(reversed(rings[0])))
        if len(rings[-1]) > 1:
            faces.append(tuple(rings[-1]))
        return self.add(verts, faces, mat=mat, matrix=matrix, attr=attr)

    def cyl(self, r, z0, z1, seg=32, ch=None, mat="default", matrix=None, attr=0.0, r_in=0.0, a0=0.0):
        """Chamfered cylinder (or tube when ``r_in > 0``) from z0 to z1 about local Z."""
        ch = min(ch if ch is not None else 0.08 * min(r, abs(z1 - z0)), 0.45 * abs(z1 - z0), 0.45 * r)
        if r_in > 0.0:
            ci = min(ch, 0.45 * (r - r_in))
            prof = [(r_in + ci, z0), (r - ci, z0), (r, z0 + ci), (r, z1 - ci), (r - ci, z1),
                    (r_in + ci, z1), (r_in, z1 - ci), (r_in, z0 + ci)]
            return self.tube_profile(prof, seg=seg, mat=mat, matrix=matrix, attr=attr, a0=a0)
        prof = [(0.0, z0), (r - ch, z0), (r, z0 + ch), (r, z1 - ch), (r - ch, z1), (0.0, z1)]
        return self.revolve(prof, seg=seg, mat=mat, matrix=matrix, attr=attr, a0=a0)

    def tube_profile(self, prof, seg=48, mat="default", matrix=None, attr=0.0, a0=0.0, radial_fn=None):
        """Closed ring solid: revolve a CLOSED (r, z) polygon (CCW in the r-z plane)."""
        verts, faces = [], []
        n = len(prof)
        for (r, z) in prof:
            for i in range(seg):
                t = a0 + TAU * i / seg
                rr = radial_fn(t, z, r) if radial_fn else r
                verts.append((rr * math.cos(t), rr * math.sin(t), z))
        for k in range(n):
            k2 = (k + 1) % n
            for i in range(seg):
                j = (i + 1) % seg
                faces.append((k * seg + i, k * seg + j, k2 * seg + j, k2 * seg + i))
        return self.add(verts, faces, mat=mat, matrix=matrix, attr=attr)

    def hull(self, points, mat="default", matrix=None, attr=0.0):
        bm = bmesh.new()
        for p in points:
            bm.verts.new(p)
        res = bmesh.ops.convex_hull(bm, input=bm.verts[:])
        for g in res.get("geom_interior", []):
            if isinstance(g, bmesh.types.BMVert):
                bm.verts.remove(g)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        bm.verts.index_update()
        verts = [tuple(v.co) for v in bm.verts]
        faces = [tuple(v.index for v in f.verts) for f in bm.faces]
        bm.free()
        return self.add(verts, faces, mat=mat, matrix=matrix, attr=attr)

    def box(self, size, center=(0, 0, 0), ch=None, mat="default", matrix=None, attr=0.0):
        """Chamfered box (convex hull of 24 corner points)."""
        sx, sy, sz = (0.5 * s for s in size)
        ch = min(ch if ch is not None else 0.12 * min(size), 0.45 * min(size))
        pts = []
        for x in (-1, 1):
            for y in (-1, 1):
                for z in (-1, 1):
                    pts += [(x * (sx - ch), y * sy, z * (sz - ch)), (x * sx, y * (sy - ch), z * (sz - ch)),
                            (x * (sx - ch), y * (sy - ch), z * sz)]
        pts = [(p[0] + center[0], p[1] + center[1], p[2] + center[2]) for p in pts]
        return self.hull(pts, mat=mat, matrix=matrix, attr=attr)

    def bar(self, p0, p1, width, thick, mat="default", ch=None, up=(0, 0, 1), attr=0.0, w1=None,
            t1=None, matrix=None):
        """Chamfered (optionally tapered) bar from p0 to p1; ``thick`` measured along ``up``."""
        p0, p1 = Vector(p0), Vector(p1)
        d = p1 - p0
        L = d.length
        x = d.normalized()
        zt = Vector(up)
        zt = (zt - x * zt.dot(x)).normalized()
        y = zt.cross(x)
        w1 = width if w1 is None else w1
        t1 = thick if t1 is None else t1
        c = ch if ch is not None else 0.15 * min(width, thick, w1, t1)
        pts = []
        for s, w, t, e in ((0.0, width, thick, 1.0), (L, w1, t1, -1.0)):
            hw, ht = w / 2.0, t / 2.0
            for sy in (-1, 1):
                for sz in (-1, 1):
                    for (dx, dy, dz) in ((e * c, hw, ht - c), (0.0, hw - c, ht - c), (e * c, hw - c, ht)):
                        pts.append(p0 + x * (s + dx) + y * (sy * dy) + zt * (sz * dz))
                    pts.append(p0 + x * s + y * (sy * hw) + zt * (sz * (ht - c)))
        return self.hull([tuple(p) for p in pts], mat=mat, matrix=matrix, attr=attr)

    def sweep(self, path, radius, seg=12, mat="default", attr=0.0, cap=True, radius_fn=None):
        """Circle swept along a polyline (parallel-transport frames), capped with fans."""
        P = [Vector(p) for p in path]
        n = len(P)
        tangents = []
        for i in range(n):
            if i == 0:
                t = P[1] - P[0]
            elif i == n - 1:
                t = P[-1] - P[-2]
            else:
                t = P[i + 1] - P[i - 1]
            tangents.append(t.normalized())
        ref = Vector((0, 0, 1)) if abs(tangents[0].z) < 0.9 else Vector((1, 0, 0))
        u = (ref - tangents[0] * ref.dot(tangents[0])).normalized()
        verts, faces = [], []
        for i in range(n):
            t = tangents[i]
            u = (u - t * u.dot(t)).normalized()
            v = t.cross(u)
            r = radius_fn(i / max(1, n - 1)) if radius_fn else radius
            for k in range(seg):
                a = TAU * k / seg
                verts.append(tuple(P[i] + (u * math.cos(a) + v * math.sin(a)) * r))
        for i in range(n - 1):
            for k in range(seg):
                k2 = (k + 1) % seg
                faces.append((i * seg + k, i * seg + k2, (i + 1) * seg + k2, (i + 1) * seg + k))
        if cap:
            # chamfer ring 0.3 r beyond each end at 0.65 r, then a fan: no razor rim
            ends = []
            for (pi, sgn) in ((0, -1.0), (n - 1, 1.0)):
                t = tangents[pi] * sgn
                r = radius_fn(pi / max(1, n - 1)) if radius_fn else radius
                base = len(verts)
                ring0 = verts[pi * seg:(pi + 1) * seg]
                for k in range(seg):
                    q = Vector(ring0[k])
                    verts.append(tuple(P[pi] + (q - P[pi]) * 0.65 + t * (0.3 * r)))
                cen = len(verts)
                verts.append(tuple(P[pi] + t * (0.3 * r)))
                ends.append((pi, base, cen))
            for (pi, base, cen) in ends:
                for k in range(seg):
                    k2 = (k + 1) % seg
                    faces.append((pi * seg + k, pi * seg + k2, base + k2, base + k))
                    faces.append((base + k, base + k2, cen))
        return self.add(verts, faces, mat=mat, attr=attr)

    def torus(self, R, r, seg=48, rseg=12, mat="default", matrix=None, attr=0.0, arc=TAU, a0=0.0):
        verts, faces = [], []
        closed = abs(arc - TAU) < 1e-6
        nu = seg if closed else seg + 1
        for i in range(nu):
            t = a0 + arc * i / seg
            for k in range(rseg):
                a = TAU * k / rseg
                rr = R + r * math.cos(a)
                verts.append((rr * math.cos(t), rr * math.sin(t), r * math.sin(a)))
        for i in range(seg):
            i2 = (i + 1) % nu
            for k in range(rseg):
                k2 = (k + 1) % rseg
                faces.append((i * rseg + k, i2 * rseg + k, i2 * rseg + k2, i * rseg + k2))
        if not closed:
            c0 = len(verts)
            verts.append((R * math.cos(a0), R * math.sin(a0), 0.0))
            c1 = len(verts)
            verts.append((R * math.cos(a0 + arc), R * math.sin(a0 + arc), 0.0))
            for k in range(rseg):
                k2 = (k + 1) % rseg
                faces.append((c0, k2, k))
                faces.append((c1, seg * rseg + k, seg * rseg + k2))
        return self.add(verts, faces, mat=mat, matrix=matrix, attr=attr)

    def prism(self, outline, z0, z1, mat="default", matrix=None, attr=0.0, ch=0.0):
        """Extrude a simple polygon (convex or star-shaped about its centroid) from z0 to z1.
        ``ch`` > 0 adds a chamfer ring top and bottom (scaled inset toward the centroid)."""
        n = len(outline)
        cx = sum(p[0] for p in outline) / n
        cy = sum(p[1] for p in outline) / n
        area = 0.0
        for i in range(n):
            x0, y0 = outline[i]
            x1, y1 = outline[(i + 1) % n]
            area += x0 * y1 - x1 * y0
        if area < 0:
            outline = list(reversed(outline))

        def inset(d):
            out = []
            for (x, y) in outline:
                vx, vy = x - cx, y - cy
                L = math.hypot(vx, vy) or 1.0
                out.append((x - vx / L * d, y - vy / L * d))
            return out

        layers = [(inset(ch), z0), (outline, z0 + ch), (outline, z1 - ch), (inset(ch), z1)] if ch > 0 \
            else [(outline, z0), (outline, z1)]
        verts, faces = [], []
        for ring, z in layers:
            for (x, y) in ring:
                verts.append((x, y, z))
        L = len(layers)
        for l in range(L - 1):
            for i in range(n):
                j = (i + 1) % n
                faces.append((l * n + i, l * n + j, (l + 1) * n + j, (l + 1) * n + i))
        # star caps around the centroid (works for star-shaped outlines like gears)
        cb = len(verts)
        verts.append((cx, cy, layers[0][1]))
        ct = len(verts)
        verts.append((cx, cy, layers[-1][1]))
        top0 = (L - 1) * n
        for i in range(n):
            j = (i + 1) % n
            faces.append((cb, j, i))
            faces.append((ct, top0 + i, top0 + j))
        return self.add(verts, faces, mat=mat, matrix=matrix, attr=attr)

    def annulus_prism(self, outer, r_in, z0, z1, mat="default", matrix=None, attr=0.0, ch=0.0):
        """Extrude the ring between a star-shaped ``outer`` outline and a circle ``r_in``."""
        n = len(outer)
        area = sum(outer[i][0] * outer[(i + 1) % n][1] - outer[(i + 1) % n][0] * outer[i][1] for i in range(n))
        if area < 0:
            outer = list(reversed(outer))
        # inner circle parametrised by the outer outline's arc length: strictly increasing angles
        # (radial flank drops share one polar angle and would make zero-area quads)
        seglen = [math.hypot(outer[(i + 1) % n][0] - outer[i][0], outer[(i + 1) % n][1] - outer[i][1])
                  for i in range(n)]
        S = sum(seglen)
        t0 = math.atan2(outer[0][1], outer[0][0])
        inner, acc = [], 0.0
        for i in range(n):
            t = t0 + TAU * acc / S
            inner.append((r_in * math.cos(t), r_in * math.sin(t)))
            acc += seglen[i]

        def shrink(ring, d, sign):
            out = []
            for (x, y) in ring:
                L = math.hypot(x, y) or 1.0
                out.append((x * (L - sign * d) / L, y * (L - sign * d) / L))
            return out

        if ch > 0:
            o_layers = [(shrink(outer, ch, 1), z0), (outer, z0 + ch), (outer, z1 - ch), (shrink(outer, ch, 1), z1)]
            i_layers = [(shrink(inner, ch, -1), z1), (inner, z1 - ch), (inner, z0 + ch), (shrink(inner, ch, -1), z0)]
        else:
            o_layers = [(outer, z0), (outer, z1)]
            i_layers = [(inner, z1), (inner, z0)]
        layers = o_layers + i_layers  # closed loop in the (r, z) section
        verts, faces = [], []
        for ring, z in layers:
            for (x, y) in ring:
                verts.append((x, y, z))
        L = len(layers)
        for l in range(L):
            l2 = (l + 1) % L
            for i in range(n):
                j = (i + 1) % n
                faces.append((l * n + i, l * n + j, l2 * n + j, l2 * n + i))
        return self.add(verts, faces, mat=mat, matrix=matrix, attr=attr)

    def gear(self, z, m, thickness, x_shift=0.0, bore=0.0015, hub_r=None, crossings=0,
             rim_w=None, phase=0.0, mat="default", matrix=None, attr=0.0, flank_samples=5):
        """Involute wheel in local XY (thickness along local Z, centred on z = 0) with optional
        crossings (spoked wheel: rim ring + hub + tapered spokes)."""
        pts, g = gear_outline(z, m, x_shift=x_shift, flank_samples=flank_samples)
        c, s = math.cos(phase), math.sin(phase)
        pts = [(x * c - y * s, x * s + y * c) for (x, y) in pts]
        h = thickness / 2.0
        ch = min(0.00018, 0.2 * thickness)
        if crossings <= 0:
            self.annulus_prism(pts, bore, -h, h, mat=mat, matrix=matrix, attr=attr, ch=ch)
            return g
        rim_w = rim_w if rim_w is not None else max(0.0022, 0.11 * g["rf"])
        r_rim = g["rf"] - rim_w
        hub_r = hub_r if hub_r is not None else max(bore + 0.0025, 0.14 * g["rf"])
        self.annulus_prism(pts, r_rim, -h, h, mat=mat, matrix=matrix, attr=attr, ch=ch)
        self.cyl(hub_r, -h * 1.15, h * 1.15, seg=32, ch=ch, mat=mat, matrix=matrix, attr=attr, r_in=bore)
        for k in range(crossings):
            a = phase + TAU * (k + 0.5) / crossings
            d = Vector((math.cos(a), math.sin(a), 0.0))
            p0 = d * (hub_r * 0.7)
            p1 = d * (r_rim + 0.6 * rim_w)
            w0 = max(0.0016, 0.42 * hub_r)
            w1 = max(0.0012, 0.55 * w0)
            self.bar(p0, p1, w0, thickness * 0.86, mat=mat, w1=w1, up=(0, 0, 1), attr=attr, matrix=matrix)
        return g

    def screw(self, head_r, mat="blued", matrix=None, slot_deg=0.0, head_h=None, countersunk=False,
              proud=0.0, chewed=False, attr=0.0, shank=0.0):
        """Slotted screw head on local z = 0 (sitting on the surface, +Z up): two convex halves
        separated by a slot of 12 % of the head diameter, over a slot floor disc."""
        hh = head_h if head_h is not None else (0.55 * head_r if not countersunk else 0.28 * head_r)
        slot = 0.12 * 2.0 * head_r
        M = Matrix(matrix) if matrix is not None else Matrix.Identity(4)
        M = M @ mat4(rot_z(slot_deg), (0, 0, proud))
        floor_h = 0.45 * hh
        self.cyl(head_r * 0.97, -0.0003 - shank, floor_h, seg=20, ch=0.00012, mat=mat, matrix=M, attr=attr)
        for side in (-1, 1):
            pts = []
            n = 9
            for i in range(n + 1):
                t = -math.pi / 2 + math.pi * i / n
                for (rr, zz) in ((head_r, 0.0), (head_r, 0.35 * hh), (0.86 * head_r, 0.8 * hh),
                                 (0.55 * head_r, hh)):
                    x = rr * math.cos(t)
                    y = rr * math.sin(t)
                    if countersunk:
                        zz = min(zz, 0.6 * hh) if rr > 0.9 * head_r else zz * 0.8
                    pts.append((side * max(slot / 2.0, x if x > slot / 2.0 else slot / 2.0), y, zz))
            if chewed and side == 1:
                pts = [(p[0] + 0.00008, p[1], p[2] * 0.93) for p in pts]
            self.hull(pts, mat=mat, matrix=M, attr=attr)
        return self

    # -- output
    def build(self, name, collection="HERO", materials=None, pivot=(0.0, 0.0, 0.0), smooth_deg=38.0,
              recalc=True, attr_name="part_rand", uv_name="UVMap", parent=None, bevel=None):
        B.remove_if_exists(name, "OBJECT")
        B.remove_if_exists(name, "MESH")
        if not self.verts:
            raise ValueError(f"Geo.build({name}): no geometry")
        V = np.vstack(self.verts) - np.asarray(pivot, dtype=np.float64)
        me = bpy.data.meshes.new(name)
        me.vertices.add(len(V))
        me.vertices.foreach_set("co", V.astype(np.float32).ravel())
        sizes = np.array([len(f) for f in self.faces], dtype=np.int32)
        loops = np.fromiter((i for f in self.faces for i in f), dtype=np.int32, count=int(sizes.sum()))
        me.loops.add(len(loops))
        me.loops.foreach_set("vertex_index", loops)
        me.polygons.add(len(self.faces))
        starts = np.concatenate([[0], np.cumsum(sizes)[:-1]]).astype(np.int32)
        me.polygons.foreach_set("loop_start", starts)
        me.update(calc_edges=True)
        # material slots in first-seen order (or the given order)
        order = list(materials) if materials else []
        for mname in self.mats:
            if mname not in order:
                order.append(mname)
        idx = {m: i for i, m in enumerate(order)}
        me.polygons.foreach_set("material_index", np.array([idx[m] for m in self.mats], dtype=np.int32))
        at = me.attributes.new(attr_name, "FLOAT", "FACE")
        at.data.foreach_set("value", np.array(self.attr, dtype=np.float32))
        if any(uv is not None for uv in self.uvs):
            uvl = me.uv_layers.new(name=uv_name)
            flat = []
            for f, uv in zip(self.faces, self.uvs):
                flat.extend(uv if uv is not None else [(0.0, 0.0)] * len(f))
            uvl.data.foreach_set("uv", np.array(flat, dtype=np.float32).ravel())
        me.validate(clean_customdata=False)
        if recalc:
            bm = bmesh.new()
            bm.from_mesh(me)
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
            bm.to_mesh(me)
            bm.free()
        ob = bpy.data.objects.new(name, me)
        B.link_to_collection(ob, collection)
        ob.location = Vector(pivot)
        for mname in order:
            me.materials.append(_placeholder_material(mname))
        if smooth_deg is not None:
            B.set_smooth_shading(ob, auto_smooth_angle_deg=smooth_deg)
        ob["hz_slots"] = order
        if bevel:
            B.add_edge_bevel_and_weighted_normals(ob, width=bevel, segments=2, angle_limit_deg=30.0)
        if parent is not None:
            B.parent_at(ob, parent)
        return ob


def _placeholder_material(slot_name):
    """Slot placeholder (named ``slot::<name>``); look-dev replaces it by slot name."""
    nm = f"slot::{slot_name}"
    mat = bpy.data.materials.get(nm)
    if mat is None:
        mat = bpy.data.materials.new(nm)
        mat.diffuse_color = (0.5, 0.5, 0.5, 1.0)
    return mat


def seeded(seed):
    return random.Random(seed)
