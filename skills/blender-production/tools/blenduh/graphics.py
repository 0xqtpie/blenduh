"""blenduh.graphics — procedural 2D graphics, decals and display canvases.

A pure-numpy (zero PIL / matplotlib) anti-aliased RGBA canvas for silk-screen legends, knob
tick rings, gauge dials, synth OLED waveforms, step-sequencer grids, signage and dot-pattern
ceramics, plus ``apply_decal`` which packs the canvas into the ``.blend`` and projects it onto
an object (object-space planar with a face mask, or through the UV map).

Conventions (one convention, no auto-detection):

* **Coordinates** are normalized ``[0..1]`` by default — ``x`` across the width, ``y`` DOWN
  from the top edge (top-down, like every 2D design tool). Pass ``norm=False`` to any draw
  call (or ``decal_canvas(..., norm=False)``) for exact pixel coordinates ``[0..W] x [0..H]``.
* **Radii / lengths** (circle ``r``, tick ``radius`` / ``tick_len``, rounded-rect ``radius``)
  are fractions of ``min(W, H)`` when normalized, so circles stay round on any aspect.
* **Line widths** (``width``, ``stroke_width``) and text ``scale`` are always in pixels.
* **Colors** are ``'#rgb'`` / ``'#rrggbb'`` / ``'#rrggbbaa'`` hex (sRGB, as in any design tool)
  or display-space RGB(A) tuples — floats ``0..1`` or ints ``0..255``. ``None`` = skip.
  Canvas pixels are sRGB-encoded; Blender converts them to linear when sampling.

Every primitive is anti-aliased from an analytic signed distance (vector TrueType text: 4x4
supersampled glyph outlines from Blender's font engine; exact pixel-area coverage for the
dot-matrix font) and returns the canvas, so calls chain::

    cv = (decal_canvas(1280, 480, bg=None)
          .rounded_rect(0.04, 0.1, 0.3, 0.8, radius=0.03, stroke="#e6e8ec")
          .tick_ring(0.5, 0.5, 0.18, count=11, accent_index=7)
          .text(0.5, 0.92, "CUTOFF", align="center", valign="middle", scale=3))
    apply_decal(faceplate, cv)            # top face only, composited over its material
"""

from __future__ import annotations

import json
import math
import os
import tempfile

import numpy as np

from . import _compat as C
from ._compat import _FONT, _GLYPH_H, _GLYPH_W, bpy

__all__ = ["DecalCanvas", "decal_canvas", "apply_decal"]

WAVE_KINDS = ("saw", "sine", "adsr", "pulse", "bars")
_SIDES = ("+X", "-X", "+Y", "-Y", "+Z", "-Z", "BOTH")
# plane -> (u axis, v axis, normal axis, side that reads un-mirrored, default side)
_PLANES = {
    "XY": (0, 1, 2, "+Z", "+Z"),
    "XZ": (0, 2, 1, "-Y", "-Y"),
    "YZ": (1, 2, 0, "+X", "+X"),
}
_AXIS = "XYZ"


# ---------------------------------------------------------------------------
# Color & coverage helpers
# ---------------------------------------------------------------------------

def _rgba(color):
    """Display-space (sRGB-encoded) float32 RGBA from hex or a 0..1 / 0..255 tuple."""
    if color is None:
        return None
    if isinstance(color, str):
        h = color.strip().lstrip("#")
        if len(h) in (3, 4):
            h = "".join(ch * 2 for ch in h)
        if len(h) not in (6, 8) or any(ch not in "0123456789abcdefABCDEF" for ch in h):
            raise ValueError(f"invalid hex color {color!r} (want #rgb, #rrggbb or #rrggbbaa)")
        vals = [int(h[i:i + 2], 16) / 255.0 for i in range(0, len(h), 2)]
    else:
        try:
            vals = [float(v) for v in color]
        except TypeError:
            raise ValueError(f"unsupported color {color!r}") from None
        if len(vals) not in (3, 4):
            raise ValueError(f"color needs 3 or 4 components, got {color!r}")
        if max(vals) > 1.0:  # 0..255 ints
            vals = [v / 255.0 for v in vals]
    if len(vals) == 3:
        vals.append(1.0)
    return np.clip(np.asarray(vals, dtype=np.float32), 0.0, 1.0)


def _fill_cov(sd):
    """Pixel coverage of the region ``sd <= 0`` (signed distance in px): 1-px AA ramp."""
    return np.clip(0.5 - sd, 0.0, 1.0)


def _stroke_cov(dist, width):
    """Coverage of a stroke of ``width`` px centred on ``dist == 0``. Hairlines (< 1 px)
    fade in opacity instead of breaking into dots."""
    w = float(width)
    return np.clip(0.5 - (np.abs(dist) - 0.5 * max(w, 1.0)), 0.0, 1.0) * min(w, 1.0)


def _seg_dist(X, Y, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 < 1e-12:
        return np.hypot(X - ax, Y - ay)
    t = np.clip(((X - ax) * dx + (Y - ay) * dy) / l2, 0.0, 1.0)
    return np.hypot(X - (ax + t * dx), Y - (ay + t * dy))


def _box_sd(X, Y, cx, cy, hw, hh, r=0.0):
    """Signed distance to a (rounded) axis-aligned box centred at (cx, cy)."""
    r = max(0.0, min(float(r), hw, hh))
    qx = np.abs(X - cx) - (hw - r)
    qy = np.abs(Y - cy) - (hh - r)
    outside = np.hypot(np.maximum(qx, 0.0), np.maximum(qy, 0.0))
    inside = np.minimum(np.maximum(qx, qy), 0.0)
    return outside + inside - r


def _area_matrix(n_px: int, start: float, cell: float, n_cells: int, p0: int) -> np.ndarray:
    """(n_px, n_cells) exact overlap length of pixel ``[p0+i, p0+i+1)`` with cell ``j``."""
    pa = (p0 + np.arange(n_px, dtype=np.float64))[:, None]
    ca = start + np.arange(n_cells, dtype=np.float64)[None, :] * cell
    return np.clip(np.minimum(pa + 1.0, ca + cell) - np.maximum(pa, ca), 0.0, None)


def _glyph(ch: str) -> np.ndarray:
    g = _FONT.get(ch)
    if g is None:
        g = _FONT.get(ch.upper(), _FONT["?"])
    return g


def _glyph_segments(g: np.ndarray):
    """Centre-line segments (cell units) linking lit cells: orthogonal neighbours always,
    diagonal neighbours only when no orthogonal path exists. Turns the 5x7 bitmap into a
    smooth stroked glyph whose diagonals are true lines (no staircase)."""
    rows, cols = g.shape
    segs = []
    for r in range(rows):
        for c in range(cols):
            if not g[r, c]:
                continue
            p = (c + 0.5, r + 0.5)
            if c + 1 < cols and g[r, c + 1]:
                segs.append((p, (c + 1.5, r + 0.5)))
            if r + 1 < rows and g[r + 1, c]:
                segs.append((p, (c + 0.5, r + 1.5)))
            if r + 1 < rows and c + 1 < cols and g[r + 1, c + 1] and not g[r, c + 1] and not g[r + 1, c]:
                segs.append((p, (c + 1.5, r + 1.5)))
            if r + 1 < rows and c - 1 >= 0 and g[r + 1, c - 1] and not g[r, c - 1] and not g[r + 1, c]:
                segs.append((p, (c - 0.5, r + 1.5)))
    ends = {q for seg in segs for q in seg}
    segs += [((c + 0.5, r + 0.5),) * 2 for r in range(rows) for c in range(cols)
             if g[r, c] and (c + 0.5, r + 0.5) not in ends]  # isolated dots
    return segs


# ---------------------------------------------------------------------------
# Vector TrueType text (Blender's own font engine -> numpy scanline rasterizer)
# ---------------------------------------------------------------------------

# Fonts Blender 5.x ships in ``datafiles/fonts`` (verified loadable via bpy.data.fonts.load).
_VECTOR_FONTS = {"sans": "Inter.woff2", "mono": "DejaVuSansMono.woff2"}
_TEXT_FONTS = ("sans", "mono", "stroke")
_TEXT_SS = 4                  # 4x4 supersampled coverage per pixel
_BEZ_STEPS = 12               # samples per Bezier segment (== curve resolution_u 12)
_GLYPH_CACHE: dict = {}       # font_path -> {"cap": cap height, "g": {ch: (polys, advance)}}
_FONT_FAIL: set = set()       # font paths that failed to load (fall back to stroke)


def _vector_font_path(font):
    """Resolve ``font`` (``'sans'`` / ``'mono'`` / file path) to a font file, ``""`` for
    Blender's built-in font, or ``None`` for the stroke renderer."""
    if font is None:
        font = "sans"
    if not isinstance(font, (str, os.PathLike)):
        raise ValueError(f"font must be 'sans', 'mono', 'stroke' or a font file path, got {font!r}")
    key = os.fspath(font)
    if key.lower() == "stroke" or bpy is None:
        return None
    if key.lower() in _VECTOR_FONTS:
        try:
            d = bpy.utils.system_resource("DATAFILES", path="fonts")
        except Exception:  # noqa: BLE001 - odd builds: use the built-in font
            d = None
        p = os.path.join(d, _VECTOR_FONTS[key.lower()]) if d else ""
        return p if p and os.path.isfile(p) else ""
    p = os.path.abspath(os.path.expanduser(key))
    if not os.path.isfile(p):
        raise ValueError(f"font must be 'sans', 'mono', 'stroke' or an existing font file, got {font!r}")
    return p


def _sample_splines(curve):
    """Closed outline polygons (font units, y up) from a converted text curve."""
    polys = []
    t = np.linspace(0.0, 1.0, _BEZ_STEPS, endpoint=False)[:, None]
    b0, b1, b2, b3 = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t ** 2, t ** 3
    for sp in curve.splines:
        if sp.type == "BEZIER":
            n = len(sp.bezier_points)
            if n < 2:
                continue
            co, hl, hr = (np.empty(n * 3, np.float64) for _ in range(3))
            sp.bezier_points.foreach_get("co", co)
            sp.bezier_points.foreach_get("handle_left", hl)
            sp.bezier_points.foreach_get("handle_right", hr)
            co, hl, hr = (a.reshape(n, 3)[:, :2] for a in (co, hl, hr))
            p0, p1, p2, p3 = co, hr, np.roll(hl, -1, axis=0), np.roll(co, -1, axis=0)
            pts = (b0[None] * p0[:, None] + b1[None] * p1[:, None]
                   + b2[None] * p2[:, None] + b3[None] * p3[:, None]).reshape(-1, 2)
        else:
            n = len(sp.points)
            if n < 3:
                continue
            co = np.empty(n * 4, np.float64)
            sp.points.foreach_get("co", co)
            pts = co.reshape(n, 4)[:, :2]
        polys.append(pts)
    return polys


def _font_glyphs(path: str, chars) -> dict:
    """Per-glyph outline polygons + advances for ``chars`` (font units, y up, pen at 0).

    Blender's text engine applies no pair kerning (verified: ``AV`` advances exactly like
    ``AH``), so per-glyph layout reproduces its line layout exactly. Unseen glyphs are
    converted in ONE temporary FONT curve (one glyph per line, each followed by a reference
    ``H`` whose left edge gives the advance) via ``Object.to_curve``; every temporary
    datablock (object, curve, any font loaded) is deleted before returning, leaving
    ``bpy.data`` exactly as found. Glyphs are cached per font for the session.
    """
    entry = _GLYPH_CACHE.setdefault(path, {"g": {}})
    missing = sorted({ch for ch in chars if ch not in entry["g"] and ch not in "\n\r"})
    if not missing and "cap" in entry:
        return entry
    pitch = 3.0
    fonts_before = set(bpy.data.fonts)
    cu = ob = None
    try:
        cu = bpy.data.curves.new("_BlenduhDecalText", type="FONT")
        if path:
            cu.font = bpy.data.fonts.load(path, check_existing=True)
        cu.body = "H\n" + "\n".join(ch + "H" for ch in missing)
        cu.size = 1.0
        cu.space_line = pitch
        cu.resolution_u = _BEZ_STEPS
        ob = bpy.data.objects.new("_BlenduhDecalText", cu)
        conv = ob.to_curve(bpy.context.view_layer.depsgraph)
        try:
            polys = _sample_splines(conv)
        finally:
            ob.to_curve_clear()
    finally:
        if ob is not None:
            bpy.data.objects.remove(ob, do_unlink=True)
        if cu is not None:
            bpy.data.curves.remove(cu, do_unlink=True)
        for fnt in [f for f in bpy.data.fonts if f not in fonts_before]:
            bpy.data.fonts.remove(fnt, do_unlink=True)   # ours alone: Bfont default + loaded file
    lines = [[] for _ in range(len(missing) + 1)]
    for p in polys:            # splines come out in character order, one glyph per line
        li = int(round(-0.5 * (p[:, 1].min() + p[:, 1].max()) / pitch))
        if 0 <= li < len(lines):
            lines[li].append(p + np.array([0.0, li * pitch]))
    ref = lines[0]
    if not ref:
        raise RuntimeError(f"font {path or '<builtin>'} produced no outline for 'H'")
    n_ref = len(ref)
    lsb = min(float(p[:, 0].min()) for p in ref)
    entry["cap"] = max(float(p[:, 1].max()) for p in ref)
    for ch, lp in zip(missing, lines[1:]):
        if len(lp) < n_ref:
            raise RuntimeError(f"glyph {ch!r}: reference outline missing")
        h_x0 = min(float(p[:, 0].min()) for p in lp[-n_ref:])
        entry["g"][ch] = (lp[:-n_ref], h_x0 - lsb)
    return entry


def _warm_glyphs(font, chars) -> None:
    """Convert every glyph of ``chars`` in one batch (one Blender call instead of one per
    label); silently a no-op outside Blender / for the stroke font."""
    path = _vector_font_path(font)
    if path is None or path in _FONT_FAIL or not chars:
        return
    try:
        _font_glyphs(path, chars)
    except Exception:  # noqa: BLE001 - text() falls back to the stroke font itself
        _FONT_FAIL.add(path)


def _vector_layout(path, lines, s, letter_spacing):
    """Per-line ``(polys, ink_x0, ink_x1)`` (font units) + px-per-unit ``k`` for cap 7*s.

    ``letter_spacing`` keeps the stroke font's meaning (cells of ``s`` px; 1 = the font's
    natural spacing): each extra cell adds ``s`` px after every glyph, like Blender's
    ``space_character`` tracking.
    """
    entry = _font_glyphs(path, "".join(lines))
    k = 7.0 * s / entry["cap"]
    extra = (float(letter_spacing) - 1.0) * s / k
    out = []
    for ln in lines:
        pen, polys = 0.0, []
        for ch in ln.rstrip("\r"):
            gpolys, adv = entry["g"][ch]
            polys.extend(p + np.array([pen, 0.0]) for p in gpolys)
            pen += adv + extra
        if polys:
            xs = np.concatenate([p[:, 0] for p in polys])
            out.append((polys, float(xs.min()), float(xs.max())))
        else:
            out.append(([], 0.0, 0.0))
    return out, k


def _poly_coverage(polys_px, x0: int, y0: int, w: int, h: int, ss: int = _TEXT_SS, grow: float = 0.0):
    """Non-zero-winding fill of closed px polygons inside window ``[x0, x0+w) x [y0, y0+h)``,
    ``ss x ss`` supersampled; ``grow`` (px) dilates (> 0) or erodes (< 0) the shape."""
    Hs, Ws = h * ss, w * ss
    A = np.concatenate([p for p in polys_px], axis=0)
    B = np.concatenate([np.roll(p, -1, axis=0) for p in polys_px], axis=0)
    ax, ay = (A[:, 0] - x0) * ss, (A[:, 1] - y0) * ss
    bx, by = (B[:, 0] - x0) * ss, (B[:, 1] - y0) * ss
    keep = ay != by
    ax, ay, bx, by = ax[keep], ay[keep], bx[keep], by[keep]
    r0 = np.clip(np.ceil(np.minimum(ay, by) - 0.5), 0, Hs).astype(np.int64)
    r1 = np.clip(np.ceil(np.maximum(ay, by) - 0.5), 0, Hs).astype(np.int64)
    cnt = np.maximum(r1 - r0, 0)
    tot = int(cnt.sum())
    inside = np.zeros((Hs, Ws), dtype=bool)
    if tot:
        idx = np.repeat(np.arange(len(cnt)), cnt)
        rows = r0[idx] + (np.arange(tot) - np.repeat(np.cumsum(cnt) - cnt, cnt))
        yc = rows + 0.5
        xc = ax[idx] + (yc - ay[idx]) / (by[idx] - ay[idx]) * (bx[idx] - ax[idx])
        cols = np.clip(np.floor(xc - 0.5).astype(np.int64) + 1, 0, Ws)
        wdir = np.where(by > ay, 1.0, -1.0)[idx]
        diff = np.bincount(rows * (Ws + 1) + cols, weights=wdir, minlength=Hs * (Ws + 1))
        wind = np.cumsum(diff.reshape(Hs, Ws + 1)[:, :Ws], axis=1)
        inside = np.abs(wind) > 0.5
    rad = float(grow) * ss
    if abs(rad) >= 0.5:
        r = int(round(abs(rad)))
        src = inside if rad > 0 else ~inside
        out = src.copy()
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if dx * dx + dy * dy > rad * rad or (dx == 0 and dy == 0):
                    continue
                ys0, ys1 = max(0, dy), Hs + min(0, dy)
                xs0, xs1 = max(0, dx), Ws + min(0, dx)
                out[ys0:ys1, xs0:xs1] |= src[ys0 - dy:ys1 - dy, xs0 - dx:xs1 - dx]
        inside = out if rad > 0 else ~out
    return inside.reshape(h, ss, w, ss).mean(axis=(1, 3), dtype=np.float32)


# ---------------------------------------------------------------------------
# DecalCanvas
# ---------------------------------------------------------------------------

class DecalCanvas:
    """Anti-aliased top-down RGBA canvas (premultiplied float32, sRGB-encoded display space).

    Draw calls take normalized ``[0..1]`` coordinates (``y`` down from the top) unless
    ``norm=False`` (pixels); every call returns ``self`` for chaining. See module docs.
    """

    def __init__(self, width: int = 1024, height: int = 512, bg=(0, 0, 0, 0), norm: bool = True):
        self.width = int(width)
        self.height = int(height)
        if self.width < 1 or self.height < 1:
            raise ValueError(f"canvas size must be positive, got {width}x{height}")
        self.norm = bool(norm)
        self._px = np.zeros((self.height, self.width, 4), dtype=np.float32)
        col = _rgba(bg)
        if col is not None:
            self._px[..., :3] = col[:3] * col[3]
            self._px[..., 3] = col[3]

    # -- geometry helpers ---------------------------------------------------------------
    def __repr__(self):
        return f"DecalCanvas({self.width}x{self.height}, norm={self.norm})"

    @property
    def shape(self):
        return (self.height, self.width)

    @property
    def unit(self) -> float:
        """Pixels per normalized length unit (``min(W, H)``)."""
        return float(min(self.width, self.height))

    def _n(self, norm):
        return self.norm if norm is None else bool(norm)

    def _pt(self, x, y, norm):
        if self._n(norm):
            return float(x) * self.width, float(y) * self.height
        return float(x), float(y)

    def _len(self, v, norm):
        return float(v) * self.unit if self._n(norm) else float(v)

    def _window(self, x0, y0, x1, y1):
        ix0, iy0 = max(0, int(math.floor(x0))), max(0, int(math.floor(y0)))
        ix1, iy1 = min(self.width, int(math.ceil(x1))), min(self.height, int(math.ceil(y1)))
        if ix1 <= ix0 or iy1 <= iy0:
            return None
        X = np.arange(ix0, ix1, dtype=np.float32)[None, :] + 0.5
        Y = np.arange(iy0, iy1, dtype=np.float32)[:, None] + 0.5
        return (slice(iy0, iy1), slice(ix0, ix1)), X, Y

    def _blend(self, sl, cov, rgba):
        """Source-over composite ``rgba`` with per-pixel ``cov`` into the window ``sl``."""
        if rgba is None:
            return
        dst = self._px[sl]
        a = np.broadcast_to(np.asarray(cov, dtype=np.float32), dst.shape[:2]) * rgba[3]
        if not a.any():
            return
        inv = 1.0 - a
        dst[..., :3] = dst[..., :3] * inv[..., None] + rgba[:3] * a[..., None]
        dst[..., 3] = dst[..., 3] * inv + a

    def _segments_cov(self, segs, width):
        """Union coverage (max, never double-blended) of capsule segments in px coords."""
        if not segs:
            return None
        pad = 0.5 * max(float(width), 1.0) + 1.0
        pts = np.asarray([p for s in segs for p in s], dtype=np.float64)
        win = self._window(pts[:, 0].min() - pad, pts[:, 1].min() - pad,
                           pts[:, 0].max() + pad, pts[:, 1].max() + pad)
        if win is None:
            return None
        (sy, sx), _X, _Y = win
        cov = np.zeros((sy.stop - sy.start, sx.stop - sx.start), dtype=np.float32)
        for (ax, ay), (bx, by) in segs:
            sub = self._window(min(ax, bx) - pad, min(ay, by) - pad, max(ax, bx) + pad, max(ay, by) + pad)
            if sub is None:
                continue
            (ssy, ssx), X, Y = sub
            loc = (slice(ssy.start - sy.start, ssy.stop - sy.start),
                   slice(ssx.start - sx.start, ssx.stop - sx.start))
            np.maximum(cov[loc], _stroke_cov(_seg_dist(X, Y, ax, ay, bx, by), width), out=cov[loc])
        return (sy, sx), cov

    def _stroke_segments(self, segs, color, width):
        res = self._segments_cov(segs, width)
        if res is not None:
            self._blend(res[0], res[1], _rgba(color))

    def _polygon(self, pts, fill, stroke, stroke_width, closed=True):
        """Even-odd filled polygon (px coords) with an analytic AA edge, plus optional stroke."""
        pts = np.asarray(pts, dtype=np.float64)
        if len(pts) < 3:
            raise ValueError("polygon needs at least 3 points")
        fill_c, stroke_c = _rgba(fill), _rgba(stroke)
        pad = (0.5 * max(stroke_width, 1.0) if stroke_c is not None else 0.0) + 1.0
        win = self._window(pts[:, 0].min() - pad, pts[:, 1].min() - pad,
                           pts[:, 0].max() + pad, pts[:, 1].max() + pad)
        if win is None:
            return self
        sl, X, Y = win
        X, Y = np.broadcast_arrays(X, Y)
        dist = np.full(X.shape, np.inf, dtype=np.float32)
        inside = np.zeros(X.shape, dtype=bool)
        nxt = np.roll(pts, -1, axis=0)
        for (ax, ay), (bx, by) in zip(pts, nxt):
            np.minimum(dist, _seg_dist(X, Y, ax, ay, bx, by), out=dist)
            if ay == by:
                continue
            crosses = (ay > Y) != (by > Y)
            xint = ax + (bx - ax) * (Y - ay) / (by - ay)
            inside ^= crosses & (X < xint)
        if fill_c is not None:
            self._blend(sl, _fill_cov(np.where(inside, -dist, dist)), fill_c)
        if stroke_c is not None:
            if closed:
                self._blend(sl, _stroke_cov(dist, stroke_width), stroke_c)
            else:
                segs = [((a[0], a[1]), (b[0], b[1])) for a, b in zip(pts[:-1], pts[1:])]
                self._stroke_segments(segs, stroke, stroke_width)
        return self

    # -- primitives -------------------------------------------------------------------------
    def rect(self, x, y, w, h, fill=None, stroke=None, stroke_width: float = 2.0, norm=None):
        """Axis-aligned rectangle, top-left ``(x, y)``, size ``(w, h)`` (normalized unless
        ``norm=False``). ``fill`` / ``stroke`` colors; the stroke is centred on the edge."""
        return self.rounded_rect(x, y, w, h, radius=0.0, fill=fill, stroke=stroke,
                                 stroke_width=stroke_width, norm=norm)

    def rounded_rect(self, x, y, w, h, radius=0.02, fill=None, stroke=None,
                     stroke_width: float = 2.0, norm=None):
        """Rounded rectangle, top-left ``(x, y)``, size ``(w, h)``; ``radius`` is a fraction of
        ``min(W, H)`` (pixels if ``norm=False``), clamped to half the shorter side."""
        x0, y0 = self._pt(x, y, norm)
        x1, y1 = self._pt(x + w, y + h, norm) if self._n(norm) else (x0 + float(w), y0 + float(h))
        x0, x1 = min(x0, x1), max(x0, x1)
        y0, y1 = min(y0, y1), max(y0, y1)
        r = self._len(radius, norm)
        fill_c, stroke_c = _rgba(fill), _rgba(stroke)
        pad = (0.5 * max(stroke_width, 1.0) if stroke_c is not None else 0.0) + 1.0
        win = self._window(x0 - pad, y0 - pad, x1 + pad, y1 + pad)
        if win is None:
            return self
        sl, X, Y = win
        sd = _box_sd(X, Y, 0.5 * (x0 + x1), 0.5 * (y0 + y1), 0.5 * (x1 - x0), 0.5 * (y1 - y0), r)
        if fill_c is not None:
            self._blend(sl, _fill_cov(sd), fill_c)
        if stroke_c is not None:
            self._blend(sl, _stroke_cov(sd, stroke_width), stroke_c)
        return self

    def circle(self, cx, cy, r, fill=None, stroke=None, stroke_width: float = 2.0, norm=None):
        """Circle centred at ``(cx, cy)``; ``r`` is a fraction of ``min(W, H)`` (always round
        on non-square canvases), or pixels with ``norm=False``."""
        px, py = self._pt(cx, cy, norm)
        rr = self._len(r, norm)
        fill_c, stroke_c = _rgba(fill), _rgba(stroke)
        pad = rr + (0.5 * max(stroke_width, 1.0) if stroke_c is not None else 0.0) + 1.0
        win = self._window(px - pad, py - pad, px + pad, py + pad)
        if win is None:
            return self
        sl, X, Y = win
        sd = np.hypot(X - px, Y - py) - rr
        if fill_c is not None:
            self._blend(sl, _fill_cov(sd), fill_c)
        if stroke_c is not None:
            self._blend(sl, _stroke_cov(sd, stroke_width), stroke_c)
        return self

    def line(self, x0, y0, x1, y1, color="#ffffff", width: float = 2.0, norm=None):
        """Straight line with round caps from ``(x0, y0)`` to ``(x1, y1)``; ``width`` in px."""
        a, b = self._pt(x0, y0, norm), self._pt(x1, y1, norm)
        self._stroke_segments([(a, b)], color, width)
        return self

    def polyline(self, points, color="#ffffff", width: float = 2.0, closed: bool = False, norm=None):
        """Connected line through ``points`` ``[(x, y), ...]`` (round joins, no double-blended
        overlaps); ``closed=True`` joins the last point back to the first."""
        pts = [self._pt(x, y, norm) for x, y in points]
        if len(pts) < 2:
            raise ValueError("polyline needs at least 2 points")
        if closed:
            pts = pts + [pts[0]]
        self._stroke_segments(list(zip(pts[:-1], pts[1:])), color, width)
        return self

    def polygon(self, points, fill=None, stroke=None, stroke_width: float = 2.0, norm=None):
        """Filled polygon (even-odd rule) through ``points`` with an optional edge stroke."""
        return self._polygon([self._pt(x, y, norm) for x, y in points], fill, stroke, stroke_width)

    def arc(self, cx, cy, r, start_deg=-135.0, end_deg=135.0, color="#ff6a1a", width: float = 3.0,
            norm=None):
        """Circular arc (gauge value / knob position ring). Angles in degrees clockwise from
        12 o'clock, so ``-135..135`` is the classic 270-degree knob sweep."""
        px, py = self._pt(cx, cy, norm)
        rr = self._len(r, norm)
        span = float(end_deg) - float(start_deg)
        n = max(2, int(abs(span) / 360.0 * max(48.0, rr * 2.0)) + 1)
        ang = np.radians(np.linspace(float(start_deg), float(end_deg), n))
        pts = list(zip(px + rr * np.sin(ang), py - rr * np.cos(ang)))
        self._stroke_segments(list(zip(pts[:-1], pts[1:])), color, width)
        return self

    def tick_ring(self, cx, cy, radius, count: int = 11, start_deg=-135.0, end_deg=135.0,
                  tick_len=0.025, color="#e6e8ec", width: float = 2.0, major_every: int = 0,
                  accent_index=None, accent_color="#ff6a1a", labels=None, label_scale: float = 2.0,
                  norm=None):
        """Rotary-knob / gauge tick marks: ``count`` radial ticks from ``radius`` outwards by
        ``tick_len`` (both fractions of ``min(W, H)``), spread ``start_deg..end_deg`` clockwise
        from 12 o'clock. Every ``major_every``-th tick is 1.6x longer and 1.5x wider;
        ``accent_index`` (int or list) ticks use ``accent_color``; optional ``labels`` (one per
        tick, ``None`` entries skipped) are centred just outside the ring."""
        count = int(count)
        if count < 1:
            raise ValueError("tick_ring count must be >= 1")
        px, py = self._pt(cx, cy, norm)
        r0, tl = self._len(radius, norm), self._len(tick_len, norm)
        if count == 1:
            angs = [float(start_deg)]
        else:
            full = abs((float(end_deg) - float(start_deg)) % 360.0) < 1e-6
            step = (float(end_deg) - float(start_deg)) / (count if full else count - 1)
            angs = [float(start_deg) + i * step for i in range(count)]
        accents = set()
        if accent_index is not None:
            accents = {int(accent_index)} if np.isscalar(accent_index) else {int(i) for i in accent_index}
        if labels is not None and len(labels) != count:
            raise ValueError(f"tick_ring labels needs {count} entries (None to skip), got {len(labels)}")
        groups = {}
        max_len = tl
        for i, a in enumerate(angs):
            major = major_every and i % int(major_every) == 0
            ln = tl * (1.6 if major else 1.0)
            wd = float(width) * (1.5 if major else 1.0)
            max_len = max(max_len, ln)
            s, c = math.sin(math.radians(a)), math.cos(math.radians(a))
            seg = ((px + r0 * s, py - r0 * c), (px + (r0 + ln) * s, py - (r0 + ln) * c))
            col = accent_color if i in accents else color
            groups.setdefault((col, wd), []).append(seg)
        for (col, wd), segs in groups.items():
            self._stroke_segments(segs, col, wd)
        if labels is not None:
            _warm_glyphs("sans", "".join(str(lab) for lab in labels if lab is not None))
            lr = r0 + max_len + 6.0 * float(label_scale)
            for i, (a, lab) in enumerate(zip(angs, labels)):
                if lab is None or str(lab) == "":
                    continue
                s, c = math.sin(math.radians(a)), math.cos(math.radians(a))
                self.text(px + lr * s, py - lr * c, str(lab), color=accent_color if i in accents else color,
                          scale=label_scale, align="center", valign="middle", norm=False)
        return self

    def waveform(self, x, y, w, h, kind: str = "saw", cycles: float = 3.0, color="#ff9d2e",
                 width: float = 2.5, fill_alpha: float = 0.18, grid_color=None, seed: int = 42,
                 count=None, norm=None):
        """Crisp synth-display waveform inside the box ``(x, y, w, h)``.

        ``kind``: ``saw`` / ``sine`` / ``pulse`` (``cycles`` periods), ``adsr`` (envelope with
        breakpoint dots), ``bars`` (equalizer, ``count`` bars, seeded by ``seed``).
        ``fill_alpha`` tints the area under the curve (or the bar tracks); ``grid_color``
        draws an 8x4 scope graticule first.
        """
        kind = str(kind).lower()
        if kind not in WAVE_KINDS:
            raise ValueError(f"waveform kind {kind!r} not in {WAVE_KINDS}")
        bx0, by0 = self._pt(x, y, norm)
        bx1, by1 = self._pt(x + w, y + h, norm) if self._n(norm) else (bx0 + float(w), by0 + float(h))
        col = _rgba(color)
        if grid_color is not None:
            self.grid(bx0, by0, bx1 - bx0, by1 - by0, cols=8, rows=4, color=grid_color, width=1.0, norm=False)
        dot_r = 1.6 * float(width)  # adsr breakpoint dots
        m = (dot_r if kind == "adsr" else 0.5 * float(width)) + 2.0  # keep all ink inside the box
        ix0, ix1, iy0, iy1 = bx0 + m, bx1 - m, by0 + m, by1 - m
        if ix1 <= ix0 or iy1 <= iy0:
            raise ValueError("waveform box is too small for the stroke width")

        def to_px(t, v):
            return ix0 + t * (ix1 - ix0), iy1 - v * (iy1 - iy0)

        fill_col = None
        if fill_alpha and fill_alpha > 0:
            fill_col = col.copy()
            fill_col[3] = col[3] * float(fill_alpha)

        if kind == "bars":
            n = int(count or 16)
            rng = np.random.default_rng(seed)
            t = np.linspace(0.0, 1.0, n)
            env = 0.25 + 0.7 * np.exp(-((t - 0.28) ** 2) / 0.09)
            hts = np.clip(env + rng.uniform(-0.18, 0.18, n), 0.06, 1.0)
            cw = (ix1 - ix0) / n
            gap = max(1.0, 0.22 * cw)
            for i, hv in enumerate(hts):
                cx0 = ix0 + i * cw + 0.5 * gap
                if fill_col is not None:
                    self.rounded_rect(cx0, iy0, cw - gap, iy1 - iy0, radius=0.15 * cw, fill=fill_col, norm=False)
                top = iy1 - hv * (iy1 - iy0)
                self.rounded_rect(cx0, top, cw - gap, iy1 - top, radius=0.15 * cw, fill=color, norm=False)
            return self

        c = max(float(cycles), 1e-3)
        dots = []
        if kind == "sine":
            t = np.linspace(0.0, 1.0, max(96, int(64 * c)) + 1)
            v = 0.5 + 0.5 * np.sin(2.0 * math.pi * c * t)
            pts = list(zip(t, v))
            base = 0.5
        elif kind in ("saw", "pulse"):
            pts, k = [], 0
            while k / c < 1.0 - 1e-9:
                t0, t1 = k / c, min((k + 1) / c, 1.0)
                if kind == "saw":
                    pts += [(t0, 0.0), (t1, (t1 - t0) * c)]
                    if t1 < 1.0 or abs((t1 - t0) * c - 1.0) < 1e-9:
                        pts.append((t1, 0.0))
                else:
                    tm = min(t0 + 0.5 / c, 1.0)
                    pts += [(t0, 0.0), (t0, 1.0), (tm, 1.0)]
                    if tm < 1.0:
                        pts += [(tm, 0.0), (t1, 0.0)]
                k += 1
            base = 0.0
        else:  # adsr
            a_t, d_t, s_t, sus = 0.14, 0.34, 0.70, 0.6
            ua = np.linspace(0, 1, 32)
            att = [(a_t * u, 1.0 - (1.0 - u) ** 2.2) for u in ua]
            dec = [(a_t + (d_t - a_t) * u, sus + (1 - sus) * math.exp(-5.0 * u)) for u in ua[1:]]
            dec[-1] = (d_t, sus)
            rel = [(s_t + (1 - s_t) * u, sus * (math.exp(-5.0 * u) - math.exp(-5.0)) / (1 - math.exp(-5.0)))
                   for u in ua[1:]]
            pts = att + dec + [(s_t, sus)] + rel
            base = 0.0
            dots = [(a_t, 1.0), (d_t, sus), (s_t, sus)]
        pts_px = [to_px(t, v) for t, v in pts]
        # Drop exact duplicates (zero-length segments) but keep vertical jumps.
        clean = [pts_px[0]]
        for p in pts_px[1:]:
            if abs(p[0] - clean[-1][0]) > 1e-6 or abs(p[1] - clean[-1][1]) > 1e-6:
                clean.append(p)
        if fill_col is not None:
            bl = to_px(0.0, base)[1]
            poly = clean + [(clean[-1][0], bl), (clean[0][0], bl)]
            self._polygon(poly, fill_col, None, 0.0)
        self._stroke_segments(list(zip(clean[:-1], clean[1:])), color, width)
        for t, v in dots:
            dx, dy = to_px(t, v)
            self.circle(dx, dy, dot_r, fill=color, norm=False)
        return self

    def grid(self, x, y, w, h, cols: int = 16, rows: int = 1, color="#555a64", width: float = 1.0,
             active_cells=None, active_color="#ff9d2e", norm=None):
        """Cell grid in the box ``(x, y, w, h)``: step-sequencer rows, rulers, graticules.

        ``active_cells`` fills cells (inset, rounded) with ``active_color``: an iterable of
        row-major int indices, ``(col, row)`` tuples, or a bool mask of length
        ``cols * rows`` (numpy bool array or list of Python bools).
        """
        cols, rows = max(1, int(cols)), max(1, int(rows))
        x0, y0 = self._pt(x, y, norm)
        x1, y1 = self._pt(x + w, y + h, norm) if self._n(norm) else (x0 + float(w), y0 + float(h))
        cw, ch = (x1 - x0) / cols, (y1 - y0) / rows
        for idx in self._cell_list(active_cells, cols, rows):
            cc, rr = idx % cols, idx // cols
            inset = max(1.5, 0.12 * min(cw, ch)) + 0.5 * float(width)
            self.rounded_rect(x0 + cc * cw + inset, y0 + rr * ch + inset, cw - 2 * inset, ch - 2 * inset,
                              radius=0.12 * min(cw, ch), fill=active_color, norm=False)
        segs = [((x0 + i * cw, y0), (x0 + i * cw, y1)) for i in range(cols + 1)]
        segs += [((x0, y0 + j * ch), (x1, y0 + j * ch)) for j in range(rows + 1)]
        self._stroke_segments(segs, color, width)
        return self

    @staticmethod
    def _cell_list(active_cells, cols, rows):
        if active_cells is None:
            return []
        n = cols * rows
        items = list(np.asarray(active_cells).ravel()) if isinstance(active_cells, np.ndarray) \
            and active_cells.dtype == bool else list(active_cells)
        if items and all(isinstance(v, (bool, np.bool_)) for v in items):
            if len(items) != n:
                raise ValueError(f"active_cells bool mask needs {n} entries, got {len(items)}")
            return [i for i, v in enumerate(items) if v]
        out = []
        for v in items:
            if isinstance(v, (tuple, list)):
                cc, rr = int(v[0]), int(v[1])
                if not (0 <= cc < cols and 0 <= rr < rows):
                    raise ValueError(f"active cell {v} outside {cols}x{rows} grid")
                out.append(rr * cols + cc)
            else:
                i = int(v)
                if not 0 <= i < n:
                    raise ValueError(f"active cell index {i} outside 0..{n - 1}")
                out.append(i)
        return out

    def dot_grid(self, cols: int = 16, rows: int = 8, radius_frac: float = 0.22, color="#193b8a",
                 stagger: bool = False, box=None, norm=None):
        """Regular (or ``stagger=True`` hex-offset) pattern of round dots.

        One dot per cell centre; radius = ``radius_frac`` x the shorter cell side (<= 0.5).
        Covers the whole canvas by default (``box=(x, y, w, h)`` to restrict) and tiles
        seamlessly left/right (and top/bottom when ``rows`` is even), so it wraps cleanly
        around a UV-mapped vessel.
        """
        cols, rows = max(1, int(cols)), max(1, int(rows))
        if box is None:
            bx0, by0, bx1, by1 = 0.0, 0.0, float(self.width), float(self.height)
        else:
            bx0, by0 = self._pt(box[0], box[1], norm)
            if self._n(norm):
                bx1, by1 = self._pt(box[0] + box[2], box[1] + box[3], norm)
            else:
                bx1, by1 = bx0 + float(box[2]), by0 + float(box[3])
        win = self._window(bx0, by0, bx1, by1)
        if win is None:
            return self
        sl, X, Y = win
        cw, ch = (bx1 - bx0) / cols, (by1 - by0) / rows
        r = min(float(radius_frac), 0.5) * min(cw, ch)
        u = (X - bx0) / cw
        v = (Y - by0) / ch
        row = np.floor(v)
        if stagger:
            u = u - 0.5 * (np.mod(row, 2.0))
        lx = (np.mod(u, 1.0) - 0.5) * cw
        ly = (np.mod(v, 1.0) - 0.5) * ch
        cov = _fill_cov(np.hypot(lx, ly) - r)
        inside = ((X >= bx0) & (X <= bx1) & (Y >= by0) & (Y <= by1))
        self._blend(sl, cov * inside, _rgba(color))
        return self

    # -- text ---------------------------------------------------------------------------
    @staticmethod
    def text_size(text: str, scale: float = 2.0, letter_spacing: float = 1, bold: bool = False,
                  style: str = "smooth", font="sans") -> tuple:
        """Pixel ``(w, h)`` of ``text`` (multi-line aware) for the given font settings. Width is
        the ink width for vector fonts; height is always ``7*scale`` per line + ``2*scale`` gaps."""
        lines = str(text).split("\n")
        s = float(scale)
        h = (len(lines) * _GLYPH_H + (len(lines) - 1) * 2) * s
        path = None if str(style).lower() == "pixel" else _vector_font_path(font)
        if path is not None and path not in _FONT_FAIL:
            try:
                lay, k = _vector_layout(path, lines, s, letter_spacing)
                return max(((x1 - x0) * k for _p, x0, x1 in lay), default=0.0), h
            except Exception:  # noqa: BLE001 - unreadable font: stroke fallback
                _FONT_FAIL.add(path)
        gw = _GLYPH_W + (1 if bold and style == "pixel" else 0)
        cells = max((len(ln) * gw + max(len(ln) - 1, 0) * float(letter_spacing) for ln in lines), default=0)
        return cells * s, h

    def text(self, x, y, text, color="#ffffff", scale: float = 2.0, align: str = "left",
             valign: str = "top", bg=None, letter_spacing: float = 1, bold: bool = False,
             style: str = "smooth", norm=None, font="sans", weight=None, size=None):
        """Anti-aliased text anchored at ``(x, y)``; cap height = ``7 x scale`` px.

        ``font="sans"`` (default) renders real vector TrueType glyphs (Inter, shipped with
        Blender) through Blender's font engine, scanline-filled with 4x4 supersampled AA:
        razor-sharp engraving / silk-screen lettering, true lowercase and kerning. ``"mono"``
        = DejaVu Sans Mono; a ``.ttf`` / ``.otf`` / ``.woff2`` path uses that font;
        ``"stroke"`` = the legacy 5x7 geometric stroke font (uppercase only). No temporary
        datablock survives the call. Outside Blender, or if a font fails to load, text falls
        back to the stroke font. ``style="pixel"`` always uses the exact dot-matrix cells
        (OLED/LCD look; crisp at integer scales).

        ``align`` ``left|center|right`` and ``valign`` ``top|middle|bottom`` pick which point of
        the text box (ink width x ``7*scale``) sits on ``(x, y)``. ``letter_spacing`` in cells
        of ``scale`` px (1 = natural spacing; 3 = 2 extra cells per gap). ``bold`` (or
        ``weight`` 0.6..2.5, 1 = regular, bold = 1.6) thickens strokes; ``bg`` draws a rounded
        pill behind the text. ``size`` (optional) sets the cap height directly — a fraction of
        the canvas height when normalized, else px — and overrides ``scale``.
        """
        style = str(style).lower()
        if style not in ("smooth", "pixel"):
            raise ValueError("text style must be 'smooth' or 'pixel'")
        if align not in ("left", "center", "right") or valign not in ("top", "middle", "bottom"):
            raise ValueError("align must be left|center|right and valign top|middle|bottom")
        if size is not None:
            scale = (float(size) * self.height if self._n(norm) else float(size)) / 7.0
        s = float(scale)
        if s <= 0:
            raise ValueError("text scale must be > 0")
        wt = (1.6 if bold else 1.0) if weight is None else float(weight)
        if not 0.3 <= wt <= 3.0:
            raise ValueError("text weight must be within 0.3..3.0 (1 = regular, 1.6 = bold)")
        path = None if style == "pixel" else _vector_font_path(font)
        if path is not None and path not in _FONT_FAIL:
            try:
                return self._text_vector(x, y, text, color, s, align, valign, bg, letter_spacing,
                                         wt, path, norm)
            except Exception:  # noqa: BLE001 - unreadable font: stroke fallback below
                _FONT_FAIL.add(path)
        bold = bool(bold) or wt > 1.2
        px, py = self._pt(x, y, norm)
        tw, th = self.text_size(text, s, letter_spacing, bold, style, font="stroke")
        x0 = px - {"left": 0.0, "center": 0.5, "right": 1.0}[align] * tw
        y0 = py - {"top": 0.0, "middle": 0.5, "bottom": 1.0}[valign] * th
        if style == "pixel" and abs(s - round(s)) < 1e-9:
            x0, y0 = float(round(x0)), float(round(y0))
        if bg is not None:
            pad = 2.0 * s
            self.rounded_rect(x0 - pad, y0 - pad, tw + 2 * pad, th + 2 * pad, radius=1.5 * s, fill=bg, norm=False)
        gw = _GLYPH_W + (1 if bold and style == "pixel" else 0)
        adv = (gw + float(letter_spacing)) * s
        lines = str(text).split("\n")
        segs = []
        for li, ln in enumerate(lines):
            lw = (len(ln) * gw + max(len(ln) - 1, 0) * float(letter_spacing)) * s
            lx = x0 + {"left": 0.0, "center": 0.5, "right": 1.0}[align] * (tw - lw)
            ly = y0 + li * (_GLYPH_H + 2) * s
            if style == "pixel":
                self._text_line_pixel(ln, lx, ly, s, adv, bold, color)
                continue
            for ci, ch in enumerate(ln):
                if ch == " ":
                    continue
                gx = lx + ci * adv
                for (ax, ay), (bx_, by_) in _glyph_segments(_glyph(ch)):
                    segs.append(((gx + ax * s, ly + ay * s), (gx + bx_ * s, ly + by_ * s)))
        if segs:
            self._stroke_segments(segs, color, s * (1.3 if bold else 0.92))
        return self

    def _text_vector(self, x, y, text, color, s, align, valign, bg, letter_spacing, wt, path, norm):
        """Vector-font path of :meth:`text`: Blender glyph outlines -> supersampled fill."""
        lines = str(text).split("\n")
        lay, k = _vector_layout(path, lines, s, letter_spacing)
        tw = max(((x1 - x0) * k for _p, x0, x1 in lay), default=0.0)
        th = (len(lines) * _GLYPH_H + (len(lines) - 1) * 2) * s
        px, py = self._pt(x, y, norm)
        bx0 = px - {"left": 0.0, "center": 0.5, "right": 1.0}[align] * tw
        by0 = py - {"top": 0.0, "middle": 0.5, "bottom": 1.0}[valign] * th
        if bg is not None:
            pad = 2.0 * s
            self.rounded_rect(bx0 - pad, by0 - pad, tw + 2 * pad, th + 2 * pad, radius=1.5 * s, fill=bg, norm=False)
        polys_px = []
        for li, (polys, ix0, ix1) in enumerate(lay):
            if not polys:
                continue
            lx = bx0 + {"left": 0.0, "center": 0.5, "right": 1.0}[align] * (tw - (ix1 - ix0) * k)
            base = by0 + li * (_GLYPH_H + 2) * s + _GLYPH_H * s       # baseline: cap top at line top
            for p in polys:
                polys_px.append(np.column_stack((lx + (p[:, 0] - ix0) * k, base - p[:, 1] * k)))
        if not polys_px:
            return self
        grow = (wt - 1.0) * 0.5 * s
        pad = abs(grow) + 2.0
        allp = np.concatenate(polys_px, axis=0)
        wx0 = max(0, int(math.floor(allp[:, 0].min() - pad)))
        wy0 = max(0, int(math.floor(allp[:, 1].min() - pad)))
        wx1 = min(self.width, int(math.ceil(allp[:, 0].max() + pad)))
        wy1 = min(self.height, int(math.ceil(allp[:, 1].max() + pad)))
        if wx1 <= wx0 or wy1 <= wy0:
            return self
        cov = _poly_coverage(polys_px, wx0, wy0, wx1 - wx0, wy1 - wy0, grow=grow)
        self._blend((slice(wy0, wy1), slice(wx0, wx1)), cov, _rgba(color))
        return self

    def _text_line_pixel(self, ln, lx, ly, s, adv, bold, color):
        """Exact-area coverage of the dot-matrix cells: cov = Ay @ bitmap @ Ax.T per glyph."""
        rgba = _rgba(color)
        for ci, ch in enumerate(ln):
            if ch == " ":
                continue
            g = _glyph(ch).astype(np.float32)
            if bold:
                g = np.maximum(np.pad(g, ((0, 0), (0, 1))), np.pad(g, ((0, 0), (1, 0))))
            gx = lx + ci * adv
            gh, gwc = g.shape
            win = self._window(gx, ly, gx + gwc * s, ly + gh * s)
            if win is None:
                continue
            sl, _X, _Y = win
            ny, nx = sl[0].stop - sl[0].start, sl[1].stop - sl[1].start
            ay = _area_matrix(ny, ly, s, gh, sl[0].start)
            ax = _area_matrix(nx, gx, s, gwc, sl[1].start)
            cov = np.clip(ay @ g @ ax.T, 0.0, 1.0).astype(np.float32)
            self._blend(sl, cov, rgba)

    # -- output -------------------------------------------------------------------------
    def to_float(self) -> np.ndarray:
        """Top-down straight-alpha float32 RGBA ``(H, W, 4)`` in ``[0, 1]`` (sRGB-encoded)."""
        out = self._px.copy()
        a = out[..., 3:4]
        np.divide(out[..., :3], a, out=out[..., :3], where=a > 1e-6)
        out[..., :3] = np.where(a > 1e-6, out[..., :3], 0.0)
        return np.clip(out, 0.0, 1.0)

    def to_u8(self) -> np.ndarray:
        """Top-down straight-alpha uint8 RGBA ``(H, W, 4)`` (ready for PNG / Blender)."""
        return np.clip(np.rint(self.to_float() * 255.0), 0, 255).astype(np.uint8)

    def save(self, path) -> str:
        """Write the canvas as a byte-exact PNG (``_compat.save_rgba_u8_png``: no AgX)."""
        return C.save_rgba_u8_png(self.to_u8(), path)

    def to_image(self, name: str = "BlenduhDecal", pack: bool = True):
        """Create (or replace in place, never ``.001``) a ``bpy.data.images`` datablock from
        the canvas: sRGB, straight alpha, PNG-packed into the .blend when ``pack``."""
        return _image_from_u8(self.to_u8(), name, pack)


def decal_canvas(width: int = 1024, height: int = 512, bg=(0, 0, 0, 0), norm: bool = True) -> DecalCanvas:
    """New anti-aliased RGBA ``DecalCanvas`` (``bg=None`` / ``(0,0,0,0)`` = transparent, or a
    hex / RGBA color). Draw calls use normalized ``[0..1]`` coords unless ``norm=False``."""
    return DecalCanvas(width, height, bg=bg, norm=norm)


# ---------------------------------------------------------------------------
# Blender side: images & apply_decal
# ---------------------------------------------------------------------------

def _require_bpy():
    if bpy is None:
        raise RuntimeError("blenduh.graphics.apply_decal must run inside Blender.")


def _finish_image(img, pack: bool):
    img.colorspace_settings.name = "sRGB"
    img.alpha_mode = "STRAIGHT"
    if pack and img.packed_file is None:
        img.pack()
    return img


def _image_from_u8(arr_u8, name: str, pack: bool = True):
    """PNG round-trip so the packed bytes are a real PNG and the temp file can vanish."""
    _require_bpy()
    old = bpy.data.images.get(name)
    if old is not None:
        bpy.data.images.remove(old)
    tmpdir = tempfile.mkdtemp(prefix="blenduh_decal_")
    path = os.path.join(tmpdir, f"{name}.png")
    C.save_rgba_u8_png(arr_u8, path)
    img = bpy.data.images.load(path, check_existing=False)
    img.name = name
    if pack:
        _finish_image(img, True)
        try:
            os.remove(path)
            os.rmdir(tmpdir)
        except OSError:
            pass
    else:
        _finish_image(img, False)
    return img


IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".tga", ".tif", ".tiff", ".bmp", ".exr")
_FITS = ("contain", "stretch")
_INK_ALPHA = 0.1        # alpha above this counts as ink for the decal-region bounds
_FOCUS_FRAC = 0.4       # densest-ink focus window: this fraction of each canvas side
_MAX_ALPHA_SCAN = 4096 * 2048  # larger external images skip the alpha scan (full region)


def _is_path(src) -> bool:
    return isinstance(src, (str, os.PathLike))


def _load_external_image(src, pack: bool):
    """Load a logo / label file once (``check_existing=True``: reruns and other objects
    share one datablock), sRGB + straight alpha, PNG/JPG bytes packed into the .blend."""
    path = os.path.abspath(os.fspath(src))
    if not os.path.isfile(path):
        raise FileNotFoundError(f"apply_decal: no image at {path}")
    ext = os.path.splitext(path)[1].lower()
    if ext not in IMAGE_EXTENSIONS:
        raise ValueError(f"apply_decal: {os.path.basename(path)!r} is not an image "
                         f"({', '.join(IMAGE_EXTENSIONS)})")
    img = bpy.data.images.load(path, check_existing=True)
    if tuple(img.size)[0] == 0 or tuple(img.size)[1] == 0:
        raise ValueError(f"apply_decal: Blender could not decode {path}")
    return _finish_image(img, pack)


def _decal_image(src, name: str, pack: bool):
    if isinstance(src, DecalCanvas):
        return src.to_image(name, pack=pack)
    if bpy is not None and isinstance(src, bpy.types.Image):
        return _finish_image(src, pack)
    if isinstance(src, np.ndarray):
        return _image_from_u8(src, name, pack)
    if _is_path(src):
        return _load_external_image(src, pack)
    raise TypeError(f"apply_decal: expected a DecalCanvas, image path, uint8 array or bpy Image, "
                    f"got {type(src).__name__}")


def _alpha_top_down(src, img):
    """Top-down float alpha ``(H, W)`` of the decal source, or ``None`` when it has no
    usable alpha (opaque JPG / huge image): the whole region then counts as ink."""
    if isinstance(src, DecalCanvas):
        return src.to_float()[..., 3]
    if isinstance(src, np.ndarray):
        a = np.asarray(src)
        if a.ndim == 3 and a.shape[2] == 4:
            a = a[..., 3].astype(np.float32)
            return a / 255.0 if a.max() > 1.0 else a
        return None
    w, h = (int(v) for v in img.size)
    if not w or not h or w * h > _MAX_ALPHA_SCAN or img.channels < 4:
        return None
    buf = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(buf)
    return buf.reshape(h, w, 4)[::-1, :, 3]


def _block_mean(a, max_side: int = 128):
    """Area-average downsample of a 2D array to <= ``max_side`` per side (pure numpy)."""
    h, w = a.shape
    gh, gw = min(h, max_side), min(w, max_side)
    ys = np.linspace(0, h, gh + 1).astype(int)
    xs = np.linspace(0, w, gw + 1).astype(int)
    rows = np.add.reduceat(a.astype(np.float64), ys[:-1], axis=0) / np.diff(ys)[:, None]
    return np.add.reduceat(rows, xs[:-1], axis=1) / np.diff(xs)[None, :]


def _ink_windows(alpha):
    """(ink bbox, densest-ink focus window), both ``(u0, u1, v0, v1)`` in image UV space
    (u right, v UP like Blender texture space); ``None`` bbox when nothing is inked."""
    full = (0.0, 1.0, 0.0, 1.0)
    if alpha is None:
        return full, full
    a = np.asarray(alpha, dtype=np.float64)
    ink = a > _INK_ALPHA
    if not ink.any():
        return None, None
    h, w = a.shape
    rows, cols = np.nonzero(ink.any(axis=1))[0], np.nonzero(ink.any(axis=0))[0]
    bbox = (cols[0] / w, (cols[-1] + 1) / w, 1.0 - (rows[-1] + 1) / h, 1.0 - rows[0] / h)
    g = _block_mean(a)
    gh, gw = g.shape
    kh, kw = max(1, int(round(_FOCUS_FRAC * gh))), max(1, int(round(_FOCUS_FRAC * gw)))
    sat = np.zeros((gh + 1, gw + 1))
    sat[1:, 1:] = g.cumsum(axis=0).cumsum(axis=1)
    win = sat[kh:, kw:] - sat[:-kh, kw:] - sat[kh:, :-kw] + sat[:-kh, :-kw]
    r0, c0 = np.unravel_index(int(np.argmax(win)), win.shape)
    focus = (c0 / gw, (c0 + kw) / gw, 1.0 - (r0 + kh) / gh, 1.0 - r0 / gh)
    return tuple(float(v) for v in bbox), tuple(float(v) for v in focus)


def _fit_bounds(bnds, img_w: int, img_h: int, fit: str):
    """``contain``: shrink the region on one axis (centred) so the image keeps its aspect."""
    if fit != "contain" or not img_w or not img_h:
        return bnds
    u0, u1, v0, v1 = bnds
    su, sv = u1 - u0, v1 - v0
    ia = img_w / float(img_h)
    if su / sv > ia:
        nu = sv * ia
        cu = (u0 + u1) / 2.0
        return (cu - nu / 2.0, cu + nu / 2.0, v0, v1)
    nv = su / ia
    cv = (v0 + v1) / 2.0
    return (u0, u1, cv - nv / 2.0, cv + nv / 2.0)


def _resolve_side(plane: str, side, use_uv: bool):
    plane = str(plane).upper()
    if plane not in _PLANES:
        raise ValueError(f"apply_decal plane {plane!r} not in {tuple(_PLANES)}")
    u_ax, v_ax, n_ax, readable, default = _PLANES[plane]
    if side is None:
        return plane, (None if use_uv else default)
    side = str(side).upper()
    if side not in _SIDES:
        raise ValueError(f"apply_decal side {side!r} not in {_SIDES}")
    if side != "BOTH" and not use_uv and side[1] != _AXIS[n_ax]:
        raise ValueError(f"side {side!r} is not a face of plane {plane!r} "
                         f"(use +{_AXIS[n_ax]}, -{_AXIS[n_ax]} or BOTH)")
    return plane, side


def _local_bounds(obj, plane):
    u_ax, v_ax = _PLANES[plane][0], _PLANES[plane][1]
    corners = np.array([tuple(c) for c in obj.bound_box], dtype=np.float64)
    if corners.size == 0:
        raise ValueError(f"apply_decal: {obj.name} has no bounds")
    lo, hi = corners.min(axis=0), corners.max(axis=0)
    return (float(lo[u_ax]), float(hi[u_ax]), float(lo[v_ax]), float(hi[v_ax]))


def _socket_source(tree, sock):
    """(from_socket, default_value) of an input: link source if linked, else its value."""
    if sock.is_linked:
        return sock.links[0].from_socket, None
    dv = sock.default_value
    try:
        dv = tuple(dv)
    except TypeError:
        dv = float(dv)
    return None, dv


def _feed(tree, src, dst_sock):
    sock, val = src
    if sock is not None:
        tree.links.new(sock, dst_sock)
    else:
        dst_sock.default_value = val


def _base_material(obj, name):
    """The material the decal composites over, following an existing decal chain so reruns
    rebuild in place (never ``.001``) and different decal names stack."""
    slots = getattr(obj.data, "materials", None)
    cur = slots[0] if slots is not None and len(slots) else None
    chain, m = [], cur
    while m is not None and C.get_tag(m, "decal") and m.name not in chain:
        chain.append(m.name)
        base = C.get_tag(m, "decal_base", "")
        if m.name == name:
            return bpy.data.materials.get(base) if base else None
        m = bpy.data.materials.get(base)
    return cur


def _assign_slot0(obj, mat):
    mats = obj.data.materials
    if len(mats) == 0:
        mats.append(mat)
    else:
        mats[0] = mat
    if obj.material_slots:
        obj.material_slots[0].link = "DATA"


def _uv_to_local(bnds, uv_box, flip: bool):
    """Image-UV box -> local (u_min, u_max, v_min, v_max) on the projection plane."""
    u0, u1, v0, v1 = bnds
    su, sv = u1 - u0, v1 - v0
    a, b = uv_box[0], uv_box[1]
    if flip:  # u' = 1 - (p - lo) / size
        a, b = 1.0 - b, 1.0 - a
    return (u0 + a * su, u0 + b * su, v0 + uv_box[2] * sv, v0 + uv_box[3] * sv)


def _box_corners(obj, plane, side, box):
    """Local 3D corners of a planar decal box on the face it prints on (both faces for
    ``BOTH``), or the whole local bound box when ``box`` is ``None`` (UV mapping)."""
    bb = np.array([tuple(c) for c in obj.bound_box], dtype=np.float64)
    lo, hi = bb.min(axis=0), bb.max(axis=0)
    if box is None:
        return [[float(x), float(y), float(z)] for x in (lo[0], hi[0]) for y in (lo[1], hi[1])
                for z in (lo[2], hi[2])]
    u_ax, v_ax, n_ax = _PLANES[plane][:3]
    if side in (None, "BOTH"):
        ns = (lo[n_ax], hi[n_ax])
    else:
        ns = (hi[n_ax],) if side[0] == "+" else (lo[n_ax],)
    out = []
    for n in ns:
        for u in (box[0], box[1]):
            for v in (box[2], box[3]):
                p = [0.0, 0.0, 0.0]
                p[u_ax], p[v_ax], p[n_ax] = float(u), float(v), float(n)
                out.append(p)
    return out


def _tag_decal_region(obj, entry):
    """Upsert ``entry`` (by decal ``name``) into ``obj["blenduh_decal_regions"]`` (a JSON
    list) and set ``obj["blenduh_has_decal"]`` so ``review()`` can aim DETAIL at the ink."""
    raw = C.get_tag(obj, "decal_regions", "[]")
    try:
        regions = json.loads(raw) if isinstance(raw, str) else []
    except ValueError:
        regions = []
    regions = [r for r in regions if isinstance(r, dict) and r.get("name") != entry["name"]]
    regions.append(entry)
    obj["blenduh_decal_regions"] = json.dumps(regions)
    obj["blenduh_has_decal"] = True
    return regions


def apply_decal(obj, canvas_or_path=None, plane: str = "XY", side=None, bounds=None, use_uv: bool = False,
                roughness: float = 0.35, metallic: float = 0.0, emissive_strength: float = 0.0,
                coat_weight: float = 0.0, pack: bool = True, name=None, uv_map: str = "",
                extension=None, *, image_path=None, region=None, fit=None):
    """Print a canvas / image onto ``obj`` as silk-screen ink or an emissive display.

    ``canvas_or_path``: ``DecalCanvas``, image path (``.png`` / ``.jpg`` / ``.webp`` ...), uint8
    array or ``bpy.types.Image``; ``image_path=`` is the keyword spelling for an external logo
    (``apply_decal(obj, image_path="logo.png")`` == ``apply_decal(obj, "logo.png")``). Files
    load once (``check_existing=True``) and every source is packed (``pack=True``) so the
    .blend is self-contained. Transparent PNGs composite by their straight alpha (no box).

    * **Region / fit:** ``region=`` (alias of ``bounds``) is the local ``(u_min, u_max, v_min,
      v_max)`` box to print into (default: the whole face). ``fit='contain'`` (default for image
      files) keeps the image aspect, centred inside the region; ``'stretch'`` (default for
      canvases, which you size to the face) fills it exactly.
    * **Review tagging:** the printed ink box is recorded on ``obj["blenduh_decal_regions"]``
      (JSON: ``face``, ``region``, ``ink_region``, local corners) with
      ``obj["blenduh_has_decal"] = True``; ``review()`` aims its DETAIL 100% panel there.

    * **Planar (default):** object-space projection onto ``plane`` (``XY`` / ``XZ`` / ``YZ``)
      spanning the local bounding box (or ``bounds=(u_min, u_max, v_min, v_max)`` in local
      units), image ``extension='CLIP'``, canvas top = +Y (XY) / +Z (XZ, YZ). ``side``
      (default ``+Z`` / ``-Y`` / ``+X`` for the three planes, or ``BOTH``) masks ink to faces
      whose object-space normal points that way (> 0.5), so ink never bleeds onto walls or
      the underside; the canvas reads un-mirrored when viewed from that side.
    * **UV (``use_uv=True``):** samples through ``uv_map`` (``extension='REPEAT'``, no face
      mask unless ``side`` is given) — full-wrap ceramics, labels on unwrapped parts.
    * **Ink:** the material in slot 0 is copied (``name``, default ``<obj>_Decal``) and the
      decal is spliced over its Base Color / Roughness / Metallic (/ Coat Weight if
      ``coat_weight``) by ``alpha x mask``; everything outside the ink keeps the original
      shader. Different ``name`` values stack; rerunning the same ``name`` rebuilds in place.
    * **Display (``emissive_strength > 0``):** dark-glass OLED/LCD (Base Color near-black,
      Roughness 0.04, Coat 0.9 or ``coat_weight``) emitting the decal colour at that strength.

    Returns the ``bpy.types.Material`` (also assigned to slot 0).
    """
    _require_bpy()
    if getattr(obj, "type", None) != "MESH":
        raise TypeError(f"apply_decal needs a mesh object, got {getattr(obj, 'type', obj)!r}")
    if image_path is not None:
        if canvas_or_path is not None:
            raise TypeError("apply_decal: pass the image as canvas_or_path OR image_path=, not both")
        canvas_or_path = image_path
    if canvas_or_path is None:
        raise TypeError("apply_decal needs a DecalCanvas or an image path (image_path='logo.png')")
    if region is not None:
        if bounds is not None and tuple(float(b) for b in bounds) != tuple(float(b) for b in region):
            raise ValueError("apply_decal: region= is an alias of bounds=; pass only one")
        bounds = region
    fit = (fit or ("contain" if _is_path(canvas_or_path) else "stretch")).lower()
    if fit not in _FITS:
        raise ValueError(f"apply_decal fit {fit!r} not in {_FITS}")
    plane, side = _resolve_side(plane, side, use_uv)
    name = name or f"{obj.name}_Decal"
    display = float(emissive_strength) > 0.0
    img = _decal_image(canvas_or_path, f"{name}_Image", pack)
    ink_uv, focus_uv = _ink_windows(_alpha_top_down(canvas_or_path, img))

    base = None if display else _base_material(obj, name)
    existing = bpy.data.materials.get(name)
    if existing is not None and existing is not base:
        bpy.data.materials.remove(existing)
    if base is not None and base.node_tree is not None and any(
            n.bl_idname == "ShaderNodeBsdfPrincipled" for n in base.node_tree.nodes):
        mat = base.copy()
        mat.name = name
    else:
        mat = bpy.data.materials.new(name)
    tree = C.ensure_material_nodes(mat)
    bsdf = C.get_bsdf(mat)
    nodes, links = tree.nodes, tree.links
    ox, oy = bsdf.location.x - 1400, bsdf.location.y + 700

    # -- texture coordinates -------------------------------------------------------------
    tex = nodes.new("ShaderNodeTexImage")
    tex.name = tex.label = "BlenduhDecal_Image"
    tex.image = img
    tex.interpolation = "Linear"
    tex.extension = extension or ("REPEAT" if use_uv else "CLIP")
    tex.location = (ox + 900, oy)
    tcoord = None
    if use_uv:
        uvn = nodes.new("ShaderNodeUVMap")
        uvn.name = "BlenduhDecal_UV"
        uvn.uv_map = uv_map or ""
        uvn.location = (ox + 600, oy)
        links.new(uvn.outputs["UV"], tex.inputs["Vector"])
        bnds = None
    else:
        u_ax, v_ax, n_ax, readable, _d = _PLANES[plane]
        req = tuple(float(b) for b in bounds) if bounds is not None else _local_bounds(obj, plane)
        if len(req) != 4 or req[1] <= req[0] or req[3] <= req[2]:
            raise ValueError(f"apply_decal bounds must be (u_min, u_max, v_min, v_max) increasing, got {req}")
        bnds = _fit_bounds(req, int(img.size[0]), int(img.size[1]), fit)
        tcoord = nodes.new("ShaderNodeTexCoord")
        tcoord.name = "BlenduhDecal_Coords"
        tcoord.location = (ox, oy)
        sep = nodes.new("ShaderNodeSeparateXYZ")
        sep.location = (ox + 200, oy)
        links.new(tcoord.outputs["Object"], sep.inputs["Vector"])
        flip = side not in (None, "BOTH") and side != readable
        su, sv = bnds[1] - bnds[0], bnds[3] - bnds[2]
        comb = nodes.new("ShaderNodeCombineXYZ")
        comb.location = (ox + 600, oy)
        for k, (ax, lo, size, mirror) in enumerate(((u_ax, bnds[0], su, flip), (v_ax, bnds[2], sv, False))):
            mm = nodes.new("ShaderNodeMath")
            mm.operation = "MULTIPLY_ADD"
            mm.name = f"BlenduhDecal_{'UV'[k]}"
            mm.location = (ox + 400, oy - 160 * k)
            links.new(sep.outputs[ax], mm.inputs[0])
            if mirror:  # u' = 1 - (p - lo) / size
                mm.inputs[1].default_value = -1.0 / size
                mm.inputs[2].default_value = 1.0 + lo / size
            else:       # u' = (p - lo) / size
                mm.inputs[1].default_value = 1.0 / size
                mm.inputs[2].default_value = -lo / size
            links.new(mm.outputs["Value"], comb.inputs[k])
        links.new(comb.outputs["Vector"], tex.inputs["Vector"])

    # -- face mask (object-space normal, survives object rotation) -------------------------
    if side is not None:
        if tcoord is None:
            tcoord = nodes.new("ShaderNodeTexCoord")
            tcoord.name = "BlenduhDecal_Coords"
            tcoord.location = (ox, oy - 400)
        nsep = nodes.new("ShaderNodeSeparateXYZ")
        nsep.name = "BlenduhDecal_NormalSplit"
        nsep.location = (ox + 200, oy - 400)
        links.new(tcoord.outputs["Normal"], nsep.inputs["Vector"])
        if side == "BOTH":
            # +-normal along the plane axis
            comp = nsep.outputs[_PLANES[plane][2]]
            ab = nodes.new("ShaderNodeMath")
            ab.operation = "ABSOLUTE"
            ab.location = (ox + 400, oy - 400)
            links.new(comp, ab.inputs[0])
            comp, sign = ab.outputs["Value"], 1.0
        else:
            comp, sign = nsep.outputs[_AXIS.index(side[1])], (1.0 if side[0] == "+" else -1.0)
        ramp = nodes.new("ShaderNodeMath")  # clamp((n*sign - 0.5) * 20): 0 below 0.5, 1 above 0.55
        ramp.operation = "MULTIPLY_ADD"
        ramp.use_clamp = True
        ramp.name = "BlenduhDecal_Mask"
        ramp.location = (ox + 600, oy - 400)
        links.new(comp, ramp.inputs[0])
        ramp.inputs[1].default_value = 20.0 * sign
        ramp.inputs[2].default_value = -10.0
    fac = nodes.new("ShaderNodeMath")  # ink factor = alpha x face mask
    fac.operation = "MULTIPLY"
    fac.use_clamp = True
    fac.name = fac.label = "BlenduhDecal_Factor"
    fac.location = (ox + 1150, oy - 300)
    links.new(tex.outputs["Alpha"], fac.inputs[0])
    if side is not None:
        links.new(ramp.outputs["Value"], fac.inputs[1])
    else:
        fac.inputs[1].default_value = 1.0
    factor_src = fac.outputs["Value"]

    def mixer(kind, label, a_src, b_val=None, b_sock=None, y=0.0):
        mix = C.new_mix_node(tree, data_type=kind, blend_type="MIX", factor=0.0,
                             location=(bsdf.location.x - 260, bsdf.location.y + y))
        mix.name = mix.label = f"BlenduhDecal_{label}"
        links.new(factor_src, C.mix_socket(mix, "Factor"))
        _feed(tree, a_src, C.mix_socket(mix, "A"))
        if b_sock is not None:
            links.new(b_sock, C.mix_socket(mix, "B"))
        else:
            C.mix_socket(mix, "B").default_value = b_val
        return mix

    if display:
        cw = float(coat_weight) if coat_weight else 0.9
        C.set_bsdf_input(bsdf, "Base Color", (0.004, 0.004, 0.005, 1.0))
        C.set_bsdf_input(bsdf, "Roughness", 0.04)
        C.set_bsdf_input(bsdf, "Metallic", 0.0)
        C.set_bsdf_input(bsdf, "Coat Weight", cw)
        C.set_bsdf_input(bsdf, "Coat Roughness", 0.02)
        em = mixer("RGBA", "Emission", (None, (0.0, 0.0, 0.0, 1.0)), b_sock=tex.outputs["Color"], y=-200)
        links.new(C.mix_socket(em, "Result"), bsdf.inputs["Emission Color"])
        C.set_bsdf_input(bsdf, "Emission Strength", float(emissive_strength))
        mat.diffuse_color = (0.01, 0.01, 0.012, 1.0)
        mode = "display"
    else:
        specs = [("RGBA", "Base Color", None, 300.0, tex.outputs["Color"]),
                 ("FLOAT", "Roughness", float(roughness), 100.0, None),
                 ("FLOAT", "Metallic", float(metallic), -100.0, None)]
        if coat_weight:
            specs.append(("FLOAT", "Coat Weight", float(coat_weight), -300.0, None))
        for kind, sock_name, b_val, y, b_sock in specs:
            dst = bsdf.inputs[sock_name]
            src = _socket_source(tree, dst)
            mix = mixer(kind, sock_name.replace(" ", ""), src, b_val=b_val, b_sock=b_sock, y=y)
            links.new(C.mix_socket(mix, "Result"), dst)
        mode = "ink"

    _assign_slot0(obj, mat)
    mat["blenduh_decal"] = True
    mat["blenduh_decal_mode"] = mode
    mat["blenduh_decal_image"] = img.name
    mat["blenduh_decal_base"] = base.name if base is not None else ""
    mat["blenduh_decal_mapping"] = "UV" if use_uv else "OBJECT_PLANAR"
    mat["blenduh_decal_plane"] = "" if use_uv else plane
    mat["blenduh_decal_side"] = side or ""
    mat["blenduh_decal_nodes"] = {"image": tex.name, "factor": fac.name}  # unique even when stacked
    mat["blenduh_decal_fit"] = fit if bnds is not None else ""
    if bnds is not None:
        mat["blenduh_decal_bounds"] = bnds
        w, h = img.size
        mat["blenduh_decal_aspect_ratio"] = ((bnds[1] - bnds[0]) / (bnds[3] - bnds[2])) / (w / h) if h else 0.0

    # -- review tagging: where the ink actually is (local space) -----------------------------
    flip = bnds is not None and side not in (None, "BOTH") and side != _PLANES[plane][3]
    ink_box = _uv_to_local(bnds, ink_uv, flip) if bnds is not None and ink_uv else None
    focus_box = _uv_to_local(bnds, focus_uv, flip) if bnds is not None and focus_uv else None
    normal = None
    if bnds is not None and side not in (None, "BOTH"):
        normal = [0.0, 0.0, 0.0]
        normal[_AXIS.index(side[1])] = 1.0 if side[0] == "+" else -1.0
    region_corners = _box_corners(obj, plane, side, bnds)
    ink_corners = _box_corners(obj, plane, side, ink_box) if ink_box else region_corners
    mw = np.array(obj.matrix_world, dtype=np.float64)
    world = np.asarray(ink_corners) @ mw[:3, :3].T + mw[:3, 3]
    _tag_decal_region(obj, {
        "name": name, "material": mat.name, "image": img.name, "mode": mode,
        "mapping": "UV" if use_uv else "OBJECT_PLANAR", "plane": "" if use_uv else plane,
        "face": side or "", "normal": normal, "fit": fit if bnds is not None else "",
        "region": list(bnds) if bnds is not None else None,
        "requested_region": list(req) if bnds is not None else None,
        "ink_region": list(ink_box) if ink_box else None,
        "focus_region": list(focus_box) if focus_box else None,
        "local_corners": region_corners,
        "ink_corners": ink_corners,
        "focus_corners": _box_corners(obj, plane, side, focus_box) if focus_box else None,
        "world_corners": [[float(c) for c in p] for p in world],
    })
    return mat
