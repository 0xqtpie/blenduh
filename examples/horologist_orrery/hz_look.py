"""Look-dev: calibrated blenduh presets as the floor, then the hero craft no preset makes.

Every bespoke texture is hand-wired (trap T3) onto a ``B.material`` preset through
``B.get_bsdf`` + ``ShaderNodeTexImage`` / ``ShaderNodeTexEnvironment`` with object-space
mapping (UVs only on the folio, authored by arc length). Image nodes feeding a Bump use Cubic
interpolation; every image is packed. Solid glass keeps ``shadow_transparent`` (trap T4).
"""
import math
import os

import bpy

import blenduh as B
import hz_intake

_CACHE = {}


# ---------------------------------------------------------------------------
# node helpers
# ---------------------------------------------------------------------------

class N:
    def __init__(self, mat):
        self.mat = mat
        self.tree = B.ensure_material_nodes(mat)
        self.nodes = self.tree.nodes
        self.bsdf = B.get_bsdf(mat)
        self.x = self.bsdf.location.x - 1600
        self.y = self.bsdf.location.y + 900

    def new(self, kind, **props):
        n = self.nodes.new(kind)
        n.location = (self.x, self.y)
        self.y -= 160
        for k, v in props.items():
            setattr(n, k, v)
        return n

    def link(self, a, b):
        self.tree.links.new(a, b)

    def math(self, op, a, b=None, clamp=False):
        n = self.new("ShaderNodeMath", operation=op)
        n.use_clamp = clamp
        for i, v in enumerate((a, b)):
            if v is None:
                continue
            if isinstance(v, (int, float)):
                n.inputs[i].default_value = float(v)
            else:
                self.link(v, n.inputs[i])
        return n.outputs[0]

    def vmath(self, op, a, b=None):
        n = self.new("ShaderNodeVectorMath", operation=op)
        for i, v in enumerate((a, b)):
            if v is None:
                continue
            if isinstance(v, (tuple, list)):
                n.inputs[i].default_value = v
            else:
                self.link(v, n.inputs[i])
        return n.outputs["Vector"] if op not in ("LENGTH", "DOT_PRODUCT", "DISTANCE") else n.outputs["Value"]

    def combine(self, x, y, z=0.0):
        n = self.new("ShaderNodeCombineXYZ")
        for i, v in enumerate((x, y, z)):
            if isinstance(v, (int, float)):
                n.inputs[i].default_value = float(v)
            else:
                self.link(v, n.inputs[i])
        return n.outputs[0]

    def sep(self, v):
        n = self.new("ShaderNodeSeparateXYZ")
        self.link(v, n.inputs[0])
        return n.outputs

    def coords(self, kind="Object"):
        n = self.new("ShaderNodeTexCoord")
        return n.outputs[kind]

    def image(self, fname, vec, interp="Linear", ext="REPEAT", colorspace="sRGB"):
        path = hz_intake.tex_path(fname)
        img = bpy.data.images.load(path, check_existing=True)
        img.colorspace_settings.name = colorspace
        if img.packed_file is None:
            img.pack()
        n = self.new("ShaderNodeTexImage", image=img, interpolation=interp, extension=ext)
        if vec is not None:
            self.link(vec, n.inputs["Vector"])
        return n

    def mix(self, a, b, fac, dtype="RGBA", blend="MIX"):
        m = B.new_mix_node(self.tree, data_type=dtype, blend_type=blend, factor=0.0,
                           location=(self.x, self.y))
        self.y -= 160
        sock_a = B.mix_socket(m, "A_Color" if dtype == "RGBA" else "A_Float")
        sock_b = B.mix_socket(m, "B_Color" if dtype == "RGBA" else "B_Float")
        fac_s = B.mix_socket(m, "Factor_Float")
        for s, v in ((sock_a, a), (sock_b, b), (fac_s, fac)):
            if isinstance(v, (int, float)):
                s.default_value = float(v)
            elif isinstance(v, (tuple, list)):
                s.default_value = tuple(v) + ((1.0,) if len(v) == 3 else ())
            else:
                self.link(v, s)
        return B.mix_socket(m, "Result_Color" if dtype == "RGBA" else "Result_Float")

    def smooth(self, v, lo, hi):
        n = self.new("ShaderNodeMapRange", data_type="FLOAT", interpolation_type="SMOOTHSTEP", clamp=True)
        n.inputs["From Min"].default_value = lo
        n.inputs["From Max"].default_value = hi
        self.link(v, n.inputs["Value"])
        return n.outputs["Result"]

    def maprange(self, v, a, b, c, d, interp="LINEAR"):
        n = self.new("ShaderNodeMapRange", data_type="FLOAT", interpolation_type=interp, clamp=True)
        for k, val in (("From Min", a), ("From Max", b), ("To Min", c), ("To Max", d)):
            n.inputs[k].default_value = val
        self.link(v, n.inputs["Value"])
        return n.outputs["Result"]

    def bw(self, col):
        n = self.new("ShaderNodeRGBToBW")
        self.link(col, n.inputs[0])
        return n.outputs[0]

    def src(self, name):
        """What currently drives a BSDF input (linked socket) or its default value."""
        s = self.bsdf.inputs[name]
        return s.links[0].from_socket if s.is_linked else s.default_value

    def drive(self, name, value):
        s = self.bsdf.inputs[name]
        if isinstance(value, (int, float)):
            for l in list(s.links):
                self.tree.links.remove(l)
            s.default_value = float(value)
        elif isinstance(value, (tuple, list)):
            for l in list(s.links):
                self.tree.links.remove(l)
            s.default_value = tuple(value) + ((1.0,) if len(value) == 3 and name.endswith("Color") else ())
        else:
            self.link(value, s)

    def bump(self, height, distance, strength=1.0, normal_src=None):
        n = self.new("ShaderNodeBump")
        n.inputs["Strength"].default_value = strength
        n.inputs["Distance"].default_value = distance
        self.link(height, n.inputs["Height"])
        prev = normal_src if normal_src is not None else (
            self.bsdf.inputs["Normal"].links[0].from_socket if self.bsdf.inputs["Normal"].is_linked else None)
        if prev is not None:
            self.link(prev, n.inputs["Normal"])
        return n.outputs["Normal"]


def _rgba(c):
    return tuple(c) + ((1.0,) if len(c) == 3 else ())


# ---------------------------------------------------------------------------
# preset-based slot materials
# ---------------------------------------------------------------------------

def _preset(name, preset, **kw):
    return B.material(name, preset, **kw)


def m_brass(name, rough, wear=0.0, smudge=0.0, dust=0.0, color=None):
    return _preset(name, "aged_brass", roughness=rough, wear=wear, smudge=smudge, dust=dust, color=color,
                   scale_m=0.03)


def m_blued(name):
    mat = _preset(name, "brushed_steel", color=(0.035, 0.075, 0.28), roughness=0.16, scale_m=0.01)
    n = N(mat)
    B.set_bsdf_input(n.bsdf, "Specular Tint", (0.6, 0.75, 1.0, 1.0))
    B.set_bsdf_input(n.bsdf, "Anisotropic", 0.0)
    attr = n.new("ShaderNodeAttribute", attribute_name="part_rand", attribute_type="GEOMETRY")
    # per-screw bluing drift: thin film 240..420 nm (cornflower -> purple)
    tf = n.maprange(attr.outputs["Fac"], 0.0, 1.0, 240.0, 420.0)
    n.drive("Thin Film Thickness", tf)
    B.set_bsdf_input(n.bsdf, "Thin Film IOR", 2.3)
    return mat


def m_textured_dial_ring(name, data, ring_offset_deg):
    """Horizon ring: conformal inversion w = p*b / conj-free z (tops-outward art becomes upright
    from outside), window mask, black-wax ink, dielectric grooves, 0.12 mm engraving bump."""
    mat = m_brass(name, 0.36, wear=0.12, smudge=0.15)
    n = N(mat)
    d = data["dial"]
    p, q = d["band_inner"], d["band_outer"]
    b = 0.2090
    co = n.coords("Object")
    x, y, _z = n.sep(co)
    r2 = n.math("ADD", n.math("MULTIPLY", x, x), n.math("MULTIPLY", y, y))
    k = n.math("DIVIDE", p * b, n.math("MAXIMUM", r2, 1e-6))
    U0 = n.math("MULTIPLY", x, k)
    V0 = n.math("MULTIPLY", n.math("MULTIPLY", y, -1.0), k)
    th = math.radians(ring_offset_deg)
    U = n.math("SUBTRACT", n.math("MULTIPLY", U0, math.cos(th)), n.math("MULTIPLY", V0, math.sin(th)))
    V = n.math("ADD", n.math("MULTIPLY", U0, math.sin(th)), n.math("MULTIPLY", V0, math.cos(th)))
    uv = n.combine(n.math("ADD", n.math("MULTIPLY", U, 0.5), 0.5),
                   n.math("ADD", n.math("MULTIPLY", V, 0.5), 0.5))
    img = n.image("orrery_azimuth_dial.png", uv, interp="Cubic", ext="CLIP")
    s = n.math("SQRT", n.math("ADD", n.math("MULTIPLY", U, U), n.math("MULTIPLY", V, V)))
    win_r = n.math("MULTIPLY", n.smooth(s, p + 0.004, p + 0.012), n.math("SUBTRACT", 1.0, n.smooth(s, q - 0.012, q - 0.004)))
    nrm = n.new("ShaderNodeNewGeometry").outputs["Normal"]
    nz = n.sep(nrm)[2]
    W = n.math("MULTIPLY", win_r, n.smooth(nz, 0.5, 0.8))
    lum = n.bw(img.outputs["Color"])
    ink = n.math("SUBTRACT", 1.0, n.smooth(lum, 0.07, 0.17))
    IW = n.math("MULTIPLY", ink, W)
    art_gain = n.new("ShaderNodeHueSaturation")
    n.link(img.outputs["Color"], art_gain.inputs["Color"])
    art_gain.inputs["Value"].default_value = 1.55  # dial land (lin 0.37) -> ~0.8: a tint, not a repaint
    art_gain.inputs["Saturation"].default_value = 1.05
    base = n.mix(n.src("Base Color"), art_gain.outputs["Color"], n.math("MULTIPLY", W, 0.9), blend="MULTIPLY")
    base = n.mix(base, (0.10, 0.075, 0.05), IW)
    n.drive("Base Color", base)
    n.drive("Metallic", n.math("SUBTRACT", 1.0, n.math("MULTIPLY", IW, 0.92)))
    rough = n.mix(n.src("Roughness"), 0.78, IW, dtype="FLOAT")
    rough = n.math("ADD", rough, n.math("MULTIPLY", n.math("SUBTRACT", 0.5, lum), n.math("MULTIPLY", W, 0.06)))
    n.drive("Roughness", rough)
    n.drive("Normal", n.bump(n.math("MULTIPLY", IW, -1.0), 0.00012, 0.9))
    return mat


def m_drum_frieze(name, data, offset_deg, k=1.0, z0=0.0655, z1=0.1095):
    """Drum wall: the dial's zodiac band polar-unwrapped around the drum facing the hero lens
    (glyph tops outward -> radius increases upward, s = -1: exactly one flip)."""
    mat = m_brass(name, 0.40, wear=0.2, smudge=0.12)
    n = N(mat)
    d = data["dial"]
    circ = d["engraved_circles"]
    rho0 = circ[2] - 0.004 if len(circ) > 2 else 0.652
    rho1 = circ[3] + 0.006 if len(circ) > 3 else 0.892
    co = n.coords("Object")
    x, y, z = n.sep(co)
    theta = n.math("ARCTAN2", y, x)
    t = n.math("DIVIDE", n.math("SUBTRACT", z, z0), z1 - z0)
    rho = n.math("ADD", rho0, n.math("MULTIPLY", n.math("MINIMUM", n.math("MAXIMUM", t, 0.0), 1.0), rho1 - rho0))
    psi = n.math("ADD", n.math("MULTIPLY", theta, -k), math.radians(offset_deg))
    u = n.math("ADD", 0.5, n.math("MULTIPLY", n.math("MULTIPLY", rho, 0.5), n.math("COSINE", psi)))
    v = n.math("ADD", 0.5, n.math("MULTIPLY", n.math("MULTIPLY", rho, 0.5), n.math("SINE", psi)))
    img = n.image("orrery_azimuth_dial.png", n.combine(u, v), interp="Cubic", ext="CLIP")
    rr = n.math("SQRT", n.math("ADD", n.math("MULTIPLY", x, x), n.math("MULTIPLY", y, y)))
    in_wall = n.math("SUBTRACT", 1.0, n.smooth(rr, 0.1603, 0.1608))
    tz = n.math("MULTIPLY", n.smooth(t, -0.01, 0.01), n.math("SUBTRACT", 1.0, n.smooth(t, 0.99, 1.01)))
    W = n.math("MULTIPLY", in_wall, tz)
    lum = n.bw(img.outputs["Color"])
    ink = n.math("SUBTRACT", 1.0, n.smooth(lum, 0.07, 0.17))
    IW = n.math("MULTIPLY", ink, W)
    hs = n.new("ShaderNodeHueSaturation")
    n.link(img.outputs["Color"], hs.inputs["Color"])
    hs.inputs["Value"].default_value = 1.6
    base = n.mix(n.src("Base Color"), hs.outputs["Color"], n.math("MULTIPLY", W, 0.9), blend="MULTIPLY")
    base = n.mix(base, (0.10, 0.075, 0.05), IW)
    n.drive("Base Color", base)
    n.drive("Metallic", n.math("SUBTRACT", 1.0, n.math("MULTIPLY", IW, 0.92)))
    rs = n.src("Roughness")
    n.drive("Roughness", n.mix(rs, 0.78, IW, dtype="FLOAT"))
    n.drive("Normal", n.bump(n.math("MULTIPLY", IW, -1.0), 0.00012, 0.9))
    return mat


def m_planet_env(name, fname, rough, coat, coat_rough, z_rot_deg=0.0, coat_tint=None, sss=0.0, bump_d=0.00002):
    mat = _preset(name, "glazed_ceramic", roughness=rough, use_textures=False)
    n = N(mat)
    co = n.coords("Object")
    mp = n.new("ShaderNodeMapping", vector_type="POINT")
    mp.inputs["Rotation"].default_value = (0.0, 0.0, math.radians(z_rot_deg))
    n.link(co, mp.inputs["Vector"])
    img_path = hz_intake.tex_path(fname)
    img = bpy.data.images.load(img_path, check_existing=True)
    if img.packed_file is None:
        img.pack()
    env = n.new("ShaderNodeTexEnvironment", image=img, interpolation="Cubic", projection="EQUIRECTANGULAR")
    n.link(mp.outputs["Vector"], env.inputs["Vector"])
    col = env.outputs["Color"]
    clamp = n.new("ShaderNodeMapRange", data_type="FLOAT_VECTOR", clamp=True)
    n.link(col, clamp.inputs["Vector"])
    clamp.inputs[7].default_value = (0.015, 0.015, 0.015)  # To Min (vector)
    clamp.inputs[8].default_value = (0.80, 0.80, 0.80)     # To Max (vector)
    n.drive("Base Color", clamp.outputs["Vector"])
    lum = n.bw(col)
    n.drive("Roughness", n.math("ADD", rough, n.math("MULTIPLY", n.math("SUBTRACT", 0.4, lum), 0.12)))
    B.set_bsdf_input(n.bsdf, "Coat Weight", coat)
    B.set_bsdf_input(n.bsdf, "Coat Roughness", coat_rough)
    if coat_tint:
        B.set_bsdf_input(n.bsdf, "Coat Tint", _rgba(coat_tint))
    if sss:
        B.set_bsdf_input(n.bsdf, "Subsurface Weight", sss)
        B.set_bsdf_input(n.bsdf, "Subsurface Scale", 0.002)
    # craquelure / brush relief
    vor = n.new("ShaderNodeTexVoronoi", feature="DISTANCE_TO_EDGE")
    vor.inputs["Scale"].default_value = 1.0 / 0.0015
    n.link(co, vor.inputs["Vector"])
    crack = n.math("SUBTRACT", 1.0, n.smooth(vor.outputs["Distance"], 0.0, 0.06))
    height = n.math("ADD", n.math("MULTIPLY", lum, 0.6), n.math("MULTIPLY", crack, -0.4))
    n.drive("Normal", n.bump(height, bump_d, 0.5))
    return mat


def m_bench(name, data):
    mat = _preset(name, "walnut_wood", roughness=0.35, use_textures=False)
    n = N(mat)
    co = n.coords("Object")
    x, y, z = n.sep(co)
    u = n.math("ADD", n.math("DIVIDE", x, 2.16), 0.5)
    v = n.math("ADD", n.math("DIVIDE", n.math("SUBTRACT", y, -0.10), 1.44), 0.5)
    img = n.image("walnut_workbench_albedo.png", n.combine(u, v), interp="Cubic", ext="EXTEND")
    lum = n.bw(img.outputs["Color"])
    wl = data["walnut"]
    # sub-texel pores stretched along the grain (X): 20 mm x 1.2 mm cells
    mp = n.new("ShaderNodeMapping", vector_type="POINT")
    mp.inputs["Scale"].default_value = (1.0 / 0.020, 1.0 / 0.0012, 1.0 / 0.0012)
    n.link(co, mp.inputs["Vector"])
    pore = n.new("ShaderNodeTexNoise")
    pore.inputs["Scale"].default_value = 1.0
    pore.inputs["Detail"].default_value = 3.0
    n.link(mp.outputs["Vector"], pore.inputs["Vector"])
    pores = n.smooth(pore.outputs["Fac"], 0.55, 0.72)
    scr = n.new("ShaderNodeTexNoise")
    scr.inputs["Scale"].default_value = 140.0
    scr.inputs["Detail"].default_value = 6.0
    scr.inputs["Distortion"].default_value = 3.0
    n.link(co, scr.inputs["Vector"])
    scratches = n.smooth(scr.outputs["Fac"], 0.62, 0.66)
    base = n.mix(img.outputs["Color"], (0.012, 0.007, 0.004), n.math("MULTIPLY", pores, 0.35))
    n.drive("Base Color", base)
    rough = n.maprange(lum, wl["p05"], wl["p95"], 0.48, 0.22)
    rough = n.math("ADD", rough, n.math("ADD", n.math("MULTIPLY", pores, 0.10), n.math("MULTIPLY", scratches, 0.08)))
    n.drive("Roughness", rough)
    # oil-and-wax coat: polished where hands work (front centre + under the lamp), dustier at the back
    d1 = n.vmath("DISTANCE", co, (0.05, -0.45, 0.0))
    d2 = n.vmath("DISTANCE", co, (0.50, -0.30, 0.0))
    polish = n.math("MAXIMUM", n.math("SUBTRACT", 1.0, n.smooth(d1, 0.15, 0.75)),
                    n.math("SUBTRACT", 1.0, n.smooth(d2, 0.10, 0.45)))
    B.set_bsdf_input(n.bsdf, "Coat Weight", 0.55)
    n.drive("Coat Roughness", n.maprange(polish, 0.0, 1.0, 0.30, 0.10))
    h = n.math("ADD", n.math("MULTIPLY", lum, 8.0), n.math("MULTIPLY", pores, -0.6))
    h = n.math("ADD", h, n.math("MULTIPLY", scratches, -0.3))
    n.drive("Normal", n.bump(h, 0.00008, 0.6))
    return mat


def m_chart(name, data, leaf=False):
    mat = _preset(name, "matte_plaster", roughness=0.72, use_textures=False)
    n = N(mat)
    uvn = n.new("ShaderNodeUVMap", uv_map="UVMap")
    img = n.image("star_chart_folio.png", uvn.outputs["UV"], interp="Cubic", ext="EXTEND")
    col = img.outputs["Color"]
    clamp = n.new("ShaderNodeMapRange", data_type="FLOAT_VECTOR", clamp=True)
    n.link(col, clamp.inputs["Vector"])
    clamp.inputs[7].default_value = (0.03, 0.03, 0.03)
    clamp.inputs[8].default_value = (0.78, 0.78, 0.78)
    n.drive("Base Color", clamp.outputs["Vector"])
    lum = n.bw(col)
    ink = n.math("SUBTRACT", 1.0, n.smooth(lum, 0.12, 0.40))
    n.drive("Roughness", n.math("SUBTRACT", 0.72, n.math("MULTIPLY", ink, 0.10)))
    B.set_bsdf_input(n.bsdf, "Sheen Weight", 0.0)
    B.set_bsdf_input(n.bsdf, "Specular IOR Level", 0.40)
    mat["blenduh_sss"] = True
    B.set_bsdf_input(n.bsdf, "Subsurface Weight", 0.10)
    B.set_bsdf_input(n.bsdf, "Subsurface Radius", (1.0, 0.7, 0.45))
    B.set_bsdf_input(n.bsdf, "Subsurface Scale", 0.0006)
    n.bsdf.subsurface_method = "RANDOM_WALK"
    co = n.coords("Object")
    fib = n.new("ShaderNodeTexNoise")
    fib.inputs["Scale"].default_value = 1.0 / 0.0003
    fib.inputs["Detail"].default_value = 4.0
    n.link(co, fib.inputs["Vector"])
    laid = n.new("ShaderNodeTexWave", wave_type="BANDS", bands_direction="X")
    laid.inputs["Scale"].default_value = 1.0 / 0.001
    n.link(co, laid.inputs["Vector"])
    h = n.math("ADD", n.math("MULTIPLY", fib.outputs["Fac"], 0.5), n.math("MULTIPLY", laid.outputs["Fac"], 0.08))
    h = n.math("ADD", h, n.math("MULTIPLY", ink, -0.5))
    n.drive("Normal", n.bump(h, 0.00002, 0.5))
    # gilt accents (P2): warm yellow, saturated, bright -> metallic leaf
    hsv = n.new("ShaderNodeSeparateColor", mode="HSV")
    n.link(col, hsv.inputs["Color"])
    gilt = n.math("MULTIPLY", n.math("MULTIPLY", n.smooth(hsv.outputs[0], 0.07, 0.09),
                                     n.math("SUBTRACT", 1.0, n.smooth(hsv.outputs[0], 0.14, 0.16))),
                  n.math("MULTIPLY", n.smooth(hsv.outputs[1], 0.50, 0.60), n.smooth(hsv.outputs[2], 0.50, 0.60)))
    n.drive("Metallic", n.math("MULTIPLY", gilt, 1.0))
    if leaf:
        out = next(nd for nd in n.nodes if nd.bl_idname == "ShaderNodeOutputMaterial")
        tr = n.new("ShaderNodeBsdfTranslucent")
        n.link(col, tr.inputs["Color"])
        ms = n.new("ShaderNodeMixShader")
        ms.inputs["Fac"].default_value = 0.35
        n.link(n.bsdf.outputs["BSDF"], ms.inputs[1])
        n.link(tr.outputs["BSDF"], ms.inputs[2])
        n.link(ms.outputs["Shader"], out.inputs["Surface"])
    return mat


def m_dial(name, data):
    mat = _preset(name, "glazed_ceramic", roughness=0.11, use_textures=False)
    n = N(mat)
    c = data["chrono"]
    co = n.coords("Object")
    x, y, _z = n.sep(co)
    R = 0.0235
    u = n.math("ADD", c["center"][0], n.math("MULTIPLY", x, c["radius"] / R))
    v = n.math("ADD", 1.0 - c["center"][1], n.math("MULTIPLY", y, c["radius"] / R))
    img = n.image("chronometer_dial.png", n.combine(u, v), interp="Cubic", ext="EXTEND")
    col = img.outputs["Color"]
    clamp = n.new("ShaderNodeMapRange", data_type="FLOAT_VECTOR", clamp=True)
    n.link(col, clamp.inputs["Vector"])
    clamp.inputs[7].default_value = (0.02, 0.02, 0.02)
    clamp.inputs[8].default_value = (0.82, 0.82, 0.82)
    n.drive("Base Color", clamp.outputs["Vector"])
    B.set_bsdf_input(n.bsdf, "Coat Weight", 1.0)
    B.set_bsdf_input(n.bsdf, "Coat Roughness", 0.04)
    B.set_bsdf_input(n.bsdf, "Coat IOR", 1.52)
    lum = n.bw(col)
    n.drive("Normal", n.bump(n.math("SUBTRACT", 1.0, lum), 0.00004, 0.6))
    return mat


def m_emerald(name):
    mat = _preset(name, "plastic_gloss", color=(0.02, 0.25, 0.09), roughness=0.06, use_textures=False)
    n = N(mat)
    B.set_bsdf_input(n.bsdf, "Coat Weight", 1.0)
    B.set_bsdf_input(n.bsdf, "Coat Roughness", 0.03)
    # cased-glass glow: lamplight scattering inside the green layer (jewel-green from every angle)
    B.set_bsdf_input(n.bsdf, "Emission Color", (0.04, 0.80, 0.22, 1.0))
    B.set_bsdf_input(n.bsdf, "Emission Strength", SHADE_GLOW)
    out = next(nd for nd in n.nodes if nd.bl_idname == "ShaderNodeOutputMaterial")
    tr = n.new("ShaderNodeBsdfTranslucent")
    tr.inputs["Color"].default_value = (0.05, 0.62, 0.18, 1.0)
    m1 = n.new("ShaderNodeMixShader")
    m1.inputs["Fac"].default_value = 0.35
    n.link(n.bsdf.outputs["BSDF"], m1.inputs[1])
    n.link(tr.outputs["BSDF"], m1.inputs[2])
    opal = n.new("ShaderNodeBsdfDiffuse")
    opal.inputs["Color"].default_value = (0.80, 0.80, 0.78, 1.0)
    geo = n.new("ShaderNodeNewGeometry")
    m2 = n.new("ShaderNodeMixShader")
    n.link(geo.outputs["Backfacing"], m2.inputs["Fac"])
    n.link(m1.outputs["Shader"], m2.inputs[1])
    n.link(opal.outputs["BSDF"], m2.inputs[2])
    n.link(m2.outputs["Shader"], out.inputs["Surface"])
    return mat


def m_sun_glass(name):
    """Solid amber glass (T4: shadow_transparent kept). A point light inside refractive glass makes
    no caustic, so the body glow it would scatter is added as a soft facing-weighted emission."""
    mat = _preset(name, "clear_glass", thin_wall=False, ior=1.50, color=(1.0, 0.56, 0.22), smudge=0.10)
    n = N(mat)
    lw = n.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = 0.35
    body = n.math("SUBTRACT", 1.0, lw.outputs["Facing"])
    B.set_bsdf_input(n.bsdf, "Emission Color", (1.0, 0.45, 0.10, 1.0))
    n.drive("Emission Strength", n.math("MULTIPLY", n.math("ADD", 0.35, n.math("MULTIPLY", body, 0.65)), GLOBE_GLOW))
    return mat


def m_saturn_rings(name):
    mat = _preset(name, "glazed_ceramic", color=(0.78, 0.70, 0.55), roughness=0.35, use_textures=False)
    n = N(mat)
    co = n.coords("Object")
    # rings are tilted in object space: use distance from the planet centre (object origin)
    r = n.vmath("LENGTH", co)
    band = n.maprange(r, 0.038, 0.055, 0.0, 1.0)
    cassini = n.math("MULTIPLY", n.smooth(band, 0.56, 0.60), n.math("SUBTRACT", 1.0, n.smooth(band, 0.64, 0.68)))
    wave = n.new("ShaderNodeTexWave", wave_type="RINGS")
    wave.inputs["Scale"].default_value = 18.0
    n.link(co, wave.inputs["Vector"])
    shade = n.math("ADD", 0.75, n.math("MULTIPLY", wave.outputs["Fac"], 0.25))
    base = n.mix((0.78, 0.70, 0.55), (0.35, 0.30, 0.22), cassini)
    base = n.mix(base, (0.0, 0.0, 0.0), n.math("SUBTRACT", 1.0, shade), blend="MULTIPLY")
    n.drive("Base Color", base)
    B.set_bsdf_input(n.bsdf, "Transmission Weight", 0.55)
    B.set_bsdf_input(n.bsdf, "Thin Wall", True)
    n.drive("Roughness", n.math("ADD", 0.30, n.math("MULTIPLY", wave.outputs["Fac"], 0.1)))
    return mat


def m_books(name):
    mat = _preset(name, "walnut_wood", roughness=0.5, use_textures=False)
    n = N(mat)
    gen = n.coords("Generated")
    gx, gy, gz = n.sep(gen)
    u0 = n.new("ShaderNodeAttribute", attribute_type="OBJECT", attribute_name="hz_u0").outputs["Fac"]
    u1 = n.new("ShaderNodeAttribute", attribute_type="OBJECT", attribute_name="hz_u1").outputs["Fac"]
    lying = n.new("ShaderNodeAttribute", attribute_type="OBJECT", attribute_name="hz_lying").outputs["Fac"]
    a = n.mix(gx, gz, lying, dtype="FLOAT")   # across the spine
    bb = n.mix(gz, n.math("SUBTRACT", 1.0, gx), lying, dtype="FLOAT")  # along the spine
    u = n.math("ADD", u0, n.math("MULTIPLY", a, n.math("SUBTRACT", u1, u0)))
    img = n.image("book_spines_atlas.png", n.combine(u, bb), interp="Linear", ext="EXTEND")
    col = img.outputs["Color"]
    nrm = n.coords("Normal")
    _nx, ny, nz = n.sep(nrm)
    spine = n.smooth(n.math("MULTIPLY", ny, -1.0), 0.6, 0.8)
    info = n.new("ShaderNodeObjectInfo")
    top = n.math("MULTIPLY", n.smooth(nz, 0.6, 0.8), n.math("SUBTRACT", 1.0, lying))
    side = n.mix(info.outputs["Color"], (0.55, 0.48, 0.36), top)
    base = n.mix(side, col, spine)
    n.drive("Base Color", base)
    hsv = n.new("ShaderNodeSeparateColor", mode="HSV")
    n.link(col, hsv.inputs["Color"])
    gold = n.math("MULTIPLY", n.math("MULTIPLY", n.smooth(hsv.outputs[0], 0.08, 0.10),
                                     n.math("SUBTRACT", 1.0, n.smooth(hsv.outputs[0], 0.16, 0.18))),
                  n.math("MULTIPLY", n.smooth(hsv.outputs[2], 0.35, 0.45), n.smooth(hsv.outputs[1], 0.4, 0.5)))
    gold = n.math("MULTIPLY", gold, spine)
    n.drive("Metallic", gold)
    lum = n.bw(col)
    n.drive("Roughness", n.mix(n.math("ADD", 0.45, n.math("MULTIPLY", lum, 0.3)), 0.26, gold, dtype="FLOAT"))
    B.set_bsdf_input(n.bsdf, "Coat Weight", 0.2)
    n.drive("Normal", n.bump(n.math("MULTIPLY", lum, spine), 0.0003, 0.6))
    return mat


def m_leather(name, color=(0.10, 0.025, 0.02), sheen=0.2, sheen_tint=None, rough=(0.45, 0.60), pebble=0.5):
    mat = _preset(name, "rubber_matte", color=color, roughness=0.52, use_textures=False)
    n = N(mat)
    co = n.coords("Object")
    vor = n.new("ShaderNodeTexVoronoi")
    vor.inputs["Scale"].default_value = 900.0
    n.link(co, vor.inputs["Vector"])
    g = vor.outputs["Distance"]
    n.drive("Roughness", n.maprange(g, 0.0, 1.0, rough[0], rough[1]))
    B.set_bsdf_input(n.bsdf, "Sheen Weight", sheen)
    B.set_bsdf_input(n.bsdf, "Sheen Roughness", 0.5)
    if sheen_tint is not None:
        B.set_bsdf_input(n.bsdf, "Sheen Tint", _rgba(sheen_tint))
    if pebble > 0.5:
        # crisp pebble grain: cell crowns raised, pores between cells darkened a touch
        crown = n.smooth(g, 0.05, 0.45)
        n.drive("Base Color", n.mix(_rgba(color), tuple(c * 0.55 for c in color), n.math("SUBTRACT", 1.0, crown)))
        n.drive("Normal", n.bump(crown, 0.00010, pebble))
    else:
        n.drive("Normal", n.bump(g, 0.00006, pebble))
    return mat


def m_mahogany(name, color, coat=0.92, coat_rough=0.06, figure=1.0):
    """Antique French-polished mahogany: deep oxblood-brown base, stretched dark veins + ribbon
    figure (object space, grain along X), a hard shellac coat."""
    mat = _preset(name, "walnut_wood", color=color, coat_weight=coat, coat_roughness=coat_rough, scale_m=0.05)
    n = N(mat)
    co = n.coords("Object")
    mp = n.new("ShaderNodeMapping", vector_type="POINT")
    mp.inputs["Scale"].default_value = (1.0 / 0.09, 1.0 / 0.0045, 1.0 / 0.0045)
    n.link(co, mp.inputs["Vector"])
    vein = n.new("ShaderNodeTexWave", wave_type="BANDS", bands_direction="Y", wave_profile="SAW")
    vein.inputs["Scale"].default_value = 1.0
    vein.inputs["Distortion"].default_value = 6.0
    vein.inputs["Detail"].default_value = 4.0
    vein.inputs["Detail Scale"].default_value = 1.6
    n.link(mp.outputs["Vector"], vein.inputs["Vector"])
    veins = n.smooth(vein.outputs["Fac"], 0.70, 0.95)
    fig = n.new("ShaderNodeTexNoise")
    fig.inputs["Scale"].default_value = 1.0
    fig.inputs["Detail"].default_value = 3.0
    mp2 = n.new("ShaderNodeMapping", vector_type="POINT")
    mp2.inputs["Scale"].default_value = (1.0 / 0.25, 1.0 / 0.02, 1.0 / 0.02)
    n.link(co, mp2.inputs["Vector"])
    n.link(mp2.outputs["Vector"], fig.inputs["Vector"])
    ribbon = n.smooth(fig.outputs["Fac"], 0.42, 0.62)
    c = tuple(color)
    base = n.mix(tuple(v * 0.75 for v in c), tuple(v * 1.55 for v in c), n.math("MULTIPLY", ribbon, figure))
    base = n.mix(base, tuple(v * 0.28 for v in c), n.math("MULTIPLY", veins, 0.85))
    n.drive("Base Color", base)
    n.drive("Roughness", n.math("ADD", 0.34, n.math("MULTIPLY", veins, 0.12)))
    n.drive("Normal", n.bump(n.math("MULTIPLY", veins, -1.0), 0.00004, 0.35))
    return mat


def m_meteorite(name):
    """Dark pitted iron-nickel meteorite: gunmetal metal, multi-scale regmaglypt pits, rust and
    charcoal in the crevices (AO-driven), so it gleams darkly inside the cloche."""
    mat = _preset(name, "brushed_steel", color=(0.055, 0.05, 0.048), roughness=0.45)
    n = N(mat)
    B.set_bsdf_input(n.bsdf, "Anisotropic", 0.0)
    co = n.coords("Object")
    v1 = n.new("ShaderNodeTexVoronoi", feature="F1")
    v1.inputs["Scale"].default_value = 1.0 / 0.007
    n.link(co, v1.inputs["Vector"])
    v2 = n.new("ShaderNodeTexVoronoi", feature="F1")
    v2.inputs["Scale"].default_value = 1.0 / 0.0022
    n.link(co, v2.inputs["Vector"])
    nz = n.new("ShaderNodeTexNoise")
    nz.inputs["Scale"].default_value = 1.0 / 0.004
    nz.inputs["Detail"].default_value = 8.0
    nz.inputs["Roughness"].default_value = 0.65
    n.link(co, nz.inputs["Vector"])
    pits = n.math("ADD", n.smooth(v1.outputs["Distance"], 0.0, 0.55), n.math("MULTIPLY", n.smooth(v2.outputs["Distance"], 0.0, 0.6), 0.45))
    h = n.math("ADD", pits, n.math("MULTIPLY", nz.outputs["Fac"], 0.5))
    ao = n.new("ShaderNodeAmbientOcclusion", samples=8)
    ao.inputs["Distance"].default_value = 0.006
    crev = n.math("SUBTRACT", 1.0, n.smooth(ao.outputs["AO"], 0.35, 0.95))
    pitlow = n.math("SUBTRACT", 1.0, n.smooth(v1.outputs["Distance"], 0.05, 0.35))
    dirt = n.math("MINIMUM", n.math("ADD", crev, n.math("MULTIPLY", pitlow, 0.6)), 1.0)
    rust = n.math("MULTIPLY", dirt, n.smooth(nz.outputs["Fac"], 0.45, 0.60))
    base = n.mix((0.055, 0.05, 0.048, 1.0), (0.085, 0.080, 0.074, 1.0), n.smooth(nz.outputs["Fac"], 0.5, 0.7))
    base = n.mix(base, (0.016, 0.014, 0.013, 1.0), n.math("MULTIPLY", dirt, 0.8))
    base = n.mix(base, (0.060, 0.022, 0.008, 1.0), n.math("MULTIPLY", rust, 0.7))
    n.drive("Base Color", base)
    n.drive("Metallic", n.math("SUBTRACT", 0.88, n.math("MULTIPLY", dirt, 0.45)))
    n.drive("Roughness", n.math("ADD", 0.38, n.math("MULTIPLY", n.math("MAXIMUM", dirt, n.math("MULTIPLY", nz.outputs["Fac"], 0.5)), 0.27)))
    for l in list(n.bsdf.inputs["Normal"].links):   # drop the preset's brushed-line bump
        n.tree.links.remove(l)
    n.drive("Normal", n.bump(h, 0.0010, 1.0))
    return mat


def m_lens(name):
    """Crown-glass reading loupe: optically clean (no coat, no smudge, roughness 0.004), IOR 1.52."""
    mat = _preset(name, "clear_glass", thin_wall=False, ior=1.52)
    n = N(mat)
    n.drive("Roughness", 0.004)
    B.set_bsdf_input(n.bsdf, "Coat Weight", 0.0)
    B.set_bsdf_input(n.bsdf, "Transmission Dispersion Scale", 0.0)
    n.drive("Base Color", (1.0, 1.0, 1.0))
    return mat


def m_window_glass(name):
    mat = _preset(name, "clear_glass")
    n = N(mat)
    co = n.coords("Object")
    wv = n.new("ShaderNodeTexNoise")
    wv.inputs["Scale"].default_value = 6.0
    wv.inputs["Detail"].default_value = 2.0
    n.link(co, wv.inputs["Vector"])
    n.drive("Normal", n.bump(wv.outputs["Fac"], 0.0006, 0.25))
    n.drive("Base Color", WINDOW_TINT)  # old crown glass, faintly cool: deepens the dusk through the panes
    return mat


def m_page_edge(name):
    mat = _preset(name, "matte_plaster", color=(0.62, 0.55, 0.42), roughness=0.85, use_textures=False)
    n = N(mat)
    co = n.coords("Object")
    wv = n.new("ShaderNodeTexWave", wave_type="BANDS", bands_direction="Z")
    wv.inputs["Scale"].default_value = 1.0 / 0.0004
    wv.inputs["Distortion"].default_value = 2.0
    n.link(co, wv.inputs["Vector"])
    n.drive("Base Color", n.mix((0.62, 0.55, 0.42), (0.40, 0.33, 0.22), n.math("MULTIPLY", wv.outputs["Fac"], 0.5)))
    n.drive("Normal", n.bump(wv.outputs["Fac"], 0.00005, 0.4))
    return mat


# slot name -> builder
def _slot_builders(data):
    gold_f0 = (1.000, 0.773, 0.307)
    return {
        "brass_polished": lambda: m_brass("HZ_BrassPolished", 0.22, smudge=0.10, wear=0.05),
        "brass_wheel": lambda: m_brass("HZ_BrassWheel", 0.30, smudge=0.12, wear=0.08),
        "brass_frame": lambda: m_brass("HZ_BrassFrame", 0.44, wear=0.20, smudge=0.12, dust=0.12,
                                         color=(0.50, 0.345, 0.14)),  # older, tarnished frame alloy
        "brass_set": lambda: m_brass("HZ_BrassSet", 0.32, wear=0.15, smudge=0.20),
        "plaque": lambda: m_brass("HZ_Plaque", 0.20, wear=0.10, smudge=0.05),
        "blued": lambda: m_blued("HZ_BluedSteel"),
        "dial_ring": lambda: m_textured_dial_ring("HZ_HorizonRing", data, RING_OFFSET_DEG),
        "mahogany": lambda: m_mahogany("HZ_Mahogany", (0.035, 0.009, 0.004), coat=0.92, coat_rough=0.06),
        "mahogany_set": lambda: m_mahogany("HZ_MahoganySet", (0.032, 0.0085, 0.004), coat=0.85, coat_rough=0.08),
        "felt": lambda: _preset("HZ_Felt", "linen_fabric", color="#1d2a1d"),
        "glass_globe": lambda: m_sun_glass("HZ_SunGlass"),
        "ceramic": lambda: _preset("HZ_Ceramic", "glazed_ceramic", color="#d89a48"),  # amber-glazed former
        "filament": lambda: _preset("HZ_Filament", "emissive", temp_k=2100, strength=FILAMENT_STRENGTH),
        "wire": lambda: _preset("HZ_Wire", "brushed_steel", color=(0.35, 0.33, 0.30)),
        "earth": lambda: m_planet_env("HZ_Earth", "planet_earth_antique.png", 0.32, 0.6, 0.12, EARTH_ROT_DEG,
                                      coat_tint=(1.0, 0.93, 0.78)),
        "jupiter": lambda: m_planet_env("HZ_Jupiter", "planet_jupiter.png", 0.30, 0.8, 0.08, 0.0, sss=0.05,
                                        bump_d=0.000015),
        "moon": lambda: _preset("HZ_Moon", "glazed_ceramic", color="#d8cdb4", roughness=0.35),
        "mercury": lambda: m_brass("HZ_Mercury", 0.45, wear=0.3, color=(0.38, 0.27, 0.13)),
        "venus": lambda: m_brass("HZ_Venus", 0.18, color=(0.98, 0.80, 0.42)),
        "mars": lambda: _preset("HZ_Mars", "brushed_copper", roughness=0.38, wear=0.2),
        "saturn": lambda: m_brass("HZ_Saturn", 0.28, color=(0.86, 0.74, 0.52)),
        "saturn_rings": lambda: m_saturn_rings("HZ_SaturnRings"),
        "plaster": lambda: _preset("HZ_Plaster", "matte_plaster", color="#3a2a20", dust=0.1),
        "floor": lambda: _preset("HZ_Floor", "walnut_wood", color="#1e130c", scale_m=0.12),
        "window_wood": lambda: _preset("HZ_WindowWood", "walnut_wood", color="#2a1a10", scale_m=0.05),
        "window_glass": lambda: m_window_glass("HZ_WindowGlass"),
        "bench_top": lambda: m_bench("HZ_BenchTop", data),
        "bench_wood": lambda: _preset("HZ_BenchWood", "walnut_wood", color="#2b1a10", scale_m=0.08),
        "shelf_wood": lambda: _preset("HZ_ShelfWood", "walnut_wood", color="#25160d", scale_m=0.08),
        "shelf_back": lambda: _preset("HZ_ShelfBack", "walnut_wood", color="#140c07", scale_m=0.1),
        "candle_wax": lambda: _preset("HZ_Wax", "glazed_ceramic", color="#efe4cc"),
        "sconce_bulb": lambda: _preset("HZ_SconceBulb", "emissive", temp_k=2400, strength=SCONCE_STRENGTH),
        "emerald_glass": lambda: m_emerald("HZ_EmeraldShade"),
        "lamp_bulb": lambda: _preset("HZ_LampBulb", "emissive", temp_k=2700, strength=14.0),
        "leather_inset": lambda: m_leather("HZ_LeatherInset", color=(0.035, 0.07, 0.04), sheen=0.15),
        "folio_board": lambda: m_leather("HZ_FolioBoard", color=(0.09, 0.045, 0.02)),
        "chart": lambda: m_chart("HZ_Chart", data),
        "chart_leaf": lambda: m_chart("HZ_ChartLeaf", data, leaf=True),
        "page_edge": lambda: m_page_edge("HZ_PageEdge"),
        "ribbon": lambda: _preset("HZ_Ribbon", "linen_fabric", color="#6a1010", roughness=0.5),
        "lens_glass": lambda: m_lens("HZ_LensGlass"),
        "crystal_glass": lambda: _preset("HZ_WatchCrystal", "clear_glass", thin_wall=False, ior=1.52),
        "knob_glass": lambda: _preset("HZ_KnobGlass", "clear_glass", thin_wall=False, ior=1.50),
        "ebony": lambda: _preset("HZ_Ebony", "walnut_wood", color="#120b08", coat_weight=0.8, coat_roughness=0.08),
        "gold": lambda: m_brass("HZ_Gold", 0.12, smudge=0.08, color=gold_f0),
        "dial": lambda: m_dial("HZ_ChronoDial", data),
        "baize": lambda: _preset("HZ_Baize", "linen_fabric", color="#173d22"),
        "leather": lambda: m_leather("HZ_Leather", color=(0.032, 0.007, 0.006), sheen=0.06,
                                     sheen_tint=(0.55, 0.30, 0.22), rough=(0.42, 0.58), pebble=0.9),
        "thread": lambda: _preset("HZ_Thread", "linen_fabric", color="#d0a058"),  # gilded tan saddle thread
        "lens_dark": lambda: _preset("HZ_LensDark", "obsidian_gloss"),
        "label": lambda: _preset("HZ_Label", "matte_plaster", color="#d9cba8"),
        "meteorite": lambda: m_meteorite("HZ_Meteorite"),
    }


RING_OFFSET_DEG = 0.0
FRIEZE_OFFSET_DEG = 0.0
EARTH_ROT_DEG = 0.0
FILAMENT_STRENGTH = 15.0
GLOBE_GLOW = 0.15   # emission accumulates over internal transmission bounces: 0.6 read cream-white
SHADE_GLOW = 0.26
WINDOW_TINT = (0.90, 0.82, 1.0)
LOUPE_SHIFT = (-0.010, 0.012)  # MacroDetail magnifies the ": 3" table numerals (swept 6 offsets)
SCONCE_STRENGTH = 4.0


def _get(key, builders):
    if key not in _CACHE or _CACHE[key].name not in bpy.data.materials:
        _CACHE[key] = builders[key]()
    return _CACHE[key]


def apply_all(data):
    builders = _slot_builders(data)
    for ob in list(bpy.data.objects):
        if ob.type != "MESH":
            continue
        for i, slot in enumerate(ob.material_slots):
            m = slot.material
            if m is not None and m.name.startswith("slot::"):
                key = m.name[len("slot::"):]
                if key in builders:
                    ob.data.materials[i] = _get(key, builders)
    # objects with special materials
    drum = bpy.data.objects["Orrery_Drum"]
    drum.data.materials[0] = m_drum_frieze("HZ_DrumFrieze", data, FRIEZE_OFFSET_DEG)
    books = _get_named("HZ_Books", lambda: m_books("HZ_Books"))
    for ob in bpy.data.objects:
        if ob.name.startswith("Book_"):
            ob["hz_lying"] = 1.0 if ob.get("hz_axis") == "X" else 0.0
            ob.data.materials.clear()
            ob.data.materials.append(books)
    jar = bpy.data.objects.get("Cloche_Glass")
    if jar is not None:
        jar.data.materials.clear()
        jar.data.materials.append(_preset("HZ_ClocheGlass", "clear_glass", thin_wall=False, ior=1.50, smudge=0.15))
    met = bpy.data.objects.get("Cloche_Meteorite")
    if met is not None:  # fuse_organic drops slot placeholders: assign the iron directly
        met.data.materials.clear()
        met.data.materials.append(_get("meteorite", builders))
    nudge_loupe()
    plaque_decal()


def nudge_loupe(shift=None):
    """Slide the loupe (lens + body) across the sloped page so the MacroDetail view magnifies the
    'collegitur numerus' paragraph instead of the blank gutter; the drop is taken from a page ray
    cast so the horseshoe foot stays seated. Idempotent per session (custom prop guard)."""
    from mathutils import Vector
    shift = LOUPE_SHIFT if shift is None else shift
    lens, body, pg = (bpy.data.objects.get(n) for n in ("Loupe_Lens", "Loupe_Body", "Folio_Pages"))
    if None in (lens, body, pg) or lens.get("hz_nudged") or not any(shift):
        return
    c = sum((lens.matrix_world @ Vector(v) for v in lens.bound_box), Vector()) / 8.0
    mi = pg.matrix_world.inverted()

    def page_z(p):
        ok, loc, _n, _i = pg.ray_cast(mi @ (p + Vector((0, 0, 0.3))), (mi.to_3x3() @ Vector((0, 0, -1))).normalized())
        return (pg.matrix_world @ loc).z if ok else None

    d = Vector((shift[0], shift[1], 0.0))
    z0, z1 = page_z(c), page_z(c + d)
    if z0 is None or z1 is None:
        return
    d.z = z1 - z0
    for ob in (lens, body):
        ob.matrix_world.translation += d
        ob["hz_nudged"] = 1


def _get_named(name, fn):
    m = bpy.data.materials.get(name)
    return m if m is not None and name in _CACHE else _CACHE.setdefault(name, fn())


def plaque_decal():
    pl = bpy.data.objects["Orrery_Plaque"]
    cv = B.decal_canvas(1536, 512)
    # the plate's two blued screws sit at x~0.06 / 0.94: keep every mark inside x 0.13..0.87
    cv.rounded_rect(0.13, 0.12, 0.74, 0.76, radius=0.08, stroke="#1a120a", stroke_width=9)
    cv.rounded_rect(0.155, 0.20, 0.69, 0.60, radius=0.05, stroke="#1a120a", stroke_width=3)
    cv.text(0.5, 0.5, "BLENDUH · FECIT · MMXXVI", color="#1a120a", align="center", valign="middle",
            size=0.20, letter_spacing=1, bold=True)
    B.apply_decal(pl, cv, plane="XZ", side="-Y", roughness=0.62, name="HZ_PlaqueEngraving")


def clay_placeholders():
    """Clay pass: slot placeholders stay; ``B.review(clay=True)`` overrides every surface."""
