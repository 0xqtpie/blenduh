"""§0 texture intake gate for the Horologist's Observatory scene.

Loads the seven bespoke textures with ``B.load_image_rgba_u8`` (numpy, no PIL), asserts their
aspect and minimum size, and *measures* the numbers the shaders are calibrated to (dial band
radii and glyph sub-band, chronometer dial circle, chart gutter, walnut luminance percentiles,
spine columns). Fails loudly: a missing or wrong-aspect texture raises before any look-dev.

Run standalone:  cli run hz_intake.py   (prints the JSON it would feed scene.py)
"""
import json
import os

import numpy as np

import blenduh as B

HERE = os.path.dirname(os.path.abspath(__file__))
TEX_DIR = os.path.join(HERE, "textures")

# Real art sizes (the orchestrator accepted these; Fable's 2048/3072 minimums were placeholders).
SPEC = {
    "orrery_azimuth_dial.png": ((1, 1), 1200),
    "star_chart_folio.png": ((3, 2), 1500),
    "chronometer_dial.png": ((1, 1), 1200),
    "planet_earth_antique.png": ((2, 1), 1700),
    "planet_jupiter.png": ((2, 1), 1700),
    "walnut_workbench_albedo.png": ((3, 2), 1500),
    "book_spines_atlas.png": ((3, 2), 1500),
}


def tex_path(name):
    return os.path.join(TEX_DIR, name)


def _lin(a_u8):
    a = a_u8[..., :3].astype(np.float64) / 255.0
    return np.where(a <= 0.04045, a / 12.92, ((a + 0.055) / 1.055) ** 2.4)


def _lum(lin):
    return lin[..., 0] * 0.2126 + lin[..., 1] * 0.7152 + lin[..., 2] * 0.0722


def _radial_profile(lum, cx, cy, r_max, n=600):
    """Mean luminance per radius bin (bins of r_max / n px) over 360 sampled rays."""
    h, w = lum.shape
    rs = np.linspace(0, r_max, n)
    th = np.linspace(0, 2 * np.pi, 720, endpoint=False)
    xs = (cx + rs[:, None] * np.cos(th)[None, :]).round().astype(int).clip(0, w - 1)
    ys = (cy + rs[:, None] * np.sin(th)[None, :]).round().astype(int).clip(0, h - 1)
    return rs, lum[ys, xs].mean(axis=1)


def measure():
    out = {}
    for name, ((aw, ah), min_w) in SPEC.items():
        p = tex_path(name)
        if not os.path.isfile(p):
            raise FileNotFoundError(f"intake gate: missing texture {p}")
        img = B.load_image_rgba_u8(p)
        h, w = img.shape[:2]
        if abs(w / h - aw / ah) > 0.01 or w < min_w:
            raise ValueError(f"intake gate: {name} is {w}x{h}; need aspect {aw}:{ah}, width >= {min_w}")
        out[name] = {"size": [w, h]}

    # -- dial: brass band radii (normalised to half-width), glyph sub-band, ink thresholds
    img = B.load_image_rgba_u8(tex_path("orrery_azimuth_dial.png"))
    lum = _lum(_lin(img))
    h, w = lum.shape
    half = w / 2.0
    rs, prof = _radial_profile(lum, (w - 1) / 2.0, (h - 1) / 2.0, half)
    band = prof > 0.06
    idx = np.where(band)[0]
    r_in, r_out = rs[idx[0]] / half, rs[idx[-1]] / half
    # dark engraved circles inside the band = local minima of the profile
    inner = (rs / half > r_in + 0.01) & (rs / half < r_out - 0.01)
    mins = [float(rs[i] / half) for i in range(2, len(rs) - 2)
            if inner[i] and prof[i] < prof[i - 2] - 0.02 and prof[i] < prof[i + 2] - 0.02
            and prof[i] <= prof[i - 1] and prof[i] <= prof[i + 1]]
    land = lum[(lum > 0.06)]
    out["dial"] = {"band_inner": round(float(r_in), 4), "band_outer": round(float(r_out), 4),
                   "engraved_circles": [round(m, 4) for m in mins],
                   "land_p10": round(float(np.percentile(land, 10)), 4),
                   "land_p50": round(float(np.percentile(land, 50)), 4),
                   "land_p90": round(float(np.percentile(land, 90)), 4),
                   "glyph_tops": "outward"}

    # -- chronometer: dial circle (non-dark pixels), moonphase centroid (blue), sub-seconds
    img = B.load_image_rgba_u8(tex_path("chronometer_dial.png"))
    lin = _lin(img)
    lum = _lum(lin)
    h, w = lum.shape
    ys, xs = np.nonzero(lum > 0.15)
    cx, cy = xs.mean(), ys.mean()
    rad = np.sqrt((xs - cx) ** 2 + (ys - cy) ** 2).max()
    blue = (lin[..., 2] > 2.5 * lin[..., 0]) & (lin[..., 2] > 0.05)
    by, bx = np.nonzero(blue)
    out["chrono"] = {"center": [round(cx / w, 4), round(cy / h, 4)], "radius": round(rad / w, 4),
                     "moon_centroid": [round(bx.mean() / w, 4), round(by.mean() / h, 4)],
                     "moon_radius": round(float(np.sqrt(blue.sum() / np.pi) / w), 4),
                     "subsec_centroid": [0.5, round(0.5 + (912 - 625) / 1254.0, 4)],
                     "hands_time": "10:08"}

    # -- chart: gutter valley near u = 0.5 + mean luminance
    img = B.load_image_rgba_u8(tex_path("star_chart_folio.png"))
    lum = _lum(_lin(img))
    h, w = lum.shape
    col = lum.mean(axis=0)
    c0, c1 = int(0.45 * w), int(0.55 * w)
    gutter = (c0 + int(np.argmin(col[c0:c1]))) / w
    out["chart"] = {"gutter_u": round(gutter, 4), "mean_lum": round(float(lum.mean()), 4),
                    "p95_lum": round(float(np.percentile(lum, 95)), 4)}

    # -- planets: seam test
    for nm in ("planet_earth_antique.png", "planet_jupiter.png"):
        lin = _lin(B.load_image_rgba_u8(tex_path(nm)))
        seam = float(np.abs(lin[:, 0] - lin[:, -1]).mean())
        out[nm]["seam_mad"] = round(seam, 4)
        if seam > 0.04:
            raise ValueError(f"intake gate: {nm} seam mismatch {seam:.3f} > 0.04")

    # -- walnut luminance percentiles (Map Range centres)
    lum = _lum(_lin(B.load_image_rgba_u8(tex_path("walnut_workbench_albedo.png"))))
    out["walnut"] = {"mean": round(float(lum.mean()), 4),
                     "p05": round(float(np.percentile(lum, 5)), 4),
                     "p95": round(float(np.percentile(lum, 95)), 4)}

    # -- book spines: 8 equal columns + mean leather colour per column (gold excluded)
    lin = _lin(B.load_image_rgba_u8(tex_path("book_spines_atlas.png")))
    h, w = lin.shape[:2]
    cols = []
    for i in range(8):
        blk = lin[int(0.3 * h):int(0.7 * h), int((i + 0.15) * w / 8):int((i + 0.85) * w / 8)].reshape(-1, 3)
        r, g, b = blk[:, 0], blk[:, 1], blk[:, 2]
        gold = (r > 0.25) & (g > 0.15) & (b < 0.5 * g)
        leather = blk[~gold].mean(axis=0) if (~gold).sum() > 100 else blk.mean(axis=0)
        cols.append({"u0": i / 8.0, "u1": (i + 1) / 8.0, "leather": [round(float(c), 4) for c in leather]})
    out["spines"] = cols
    return out


if __name__ == "__main__":
    print("INTAKE " + json.dumps(measure()))
