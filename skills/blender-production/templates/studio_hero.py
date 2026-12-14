"""Studio hero look-dev -- blenduh starter (generic study; deliberately matches no eval subject).

BRIEF  (Stage 0: rewrite these six lines for YOUR subject before touching the code)
  1 Subject : stepped limestone monolith; hero feature = a brass sphere resting on the low step
  2 Size    : monolith 0.30 x 0.20 x 0.36 m, sphere 0.08 m diameter (metres, Z up)
  3 Light   : large soft key from camera-left, fill 2 stops under, rim; quiet gallery mood
  4 Palette : #cfc6b8 limestone / #b98a3e brass / #15171b charcoal sweep
  5 Camera  : 85 mm, azimuth -32 deg (low-step side), elevation 14 deg
  6 Notice  : the sphere's soft highlight against the matte stone

cli = python3 <skill dir>/tools/blender_cli.py
  Stage 1    cli run studio_hero.py -- --out out/pass1 --clay     (form, light, framing only)
  Stage 2-3  cli run studio_hero.py -- --out out/pass2            (materials, then polish)
  Stage 4    cli run studio_hero.py -- --out out/final --deliver  (only after an accepted review)
  After each review: open sheet.png, then  cli accept out/passN <TOKEN> --defects "1. ..; 2. ..; 3. .."

Optional two-stage split for heavy scenes (build the meshes once, polish without rebuilding them):
  cli run studio_hero.py --save out/base.blend -- --stage geo
  cli run studio_hero.py --open out/base.blend -- --stage lookdev --out out/pass2   (+ --clay / --deliver)
"""
import argparse
import math
import sys

import bpy

import blenduh as B

ap = argparse.ArgumentParser()
ap.add_argument("--out", default="out/pass1")
ap.add_argument("--clay", action="store_true", help="Stage 1 blockout: skip look-dev, grey override")
ap.add_argument("--deliver", action="store_true", help="Stage 4: final render instead of a review")
ap.add_argument("--stage", choices=("all", "geo", "lookdev"), default="all",
                help="geo: meshes only, for `cli run --save`; lookdev: reuse the `--open`ed meshes")
args = ap.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])


def build_geometry():
    """Stage 1 form: silhouette (three steps) -> secondary (inset reveal) -> tertiary (the sphere)."""
    B.new_scene(quality="draft")                   # wipes the file: never call it in the lookdev stage
    low = B.rounded_box("StepLow", size=(0.30, 0.20, 0.08), corner_radius=0.004, edge_bevel=0.002)
    mid = B.rounded_box("StepMid", size=(0.20, 0.20, 0.12), corner_radius=0.004, edge_bevel=0.002)
    top = B.rounded_box("StepTop", size=(0.10, 0.20, 0.16), corner_radius=0.004, edge_bevel=0.002)
    B.place(mid, on=low, at=(0.05, 0.0))           # resting is always place(), never z arithmetic
    B.place(top, on=mid, at=(0.05, 0.0))
    reveal = B.rounded_box("Reveal", size=(0.012, 0.21, 0.30), edge_bevel=0.001, collection="SET")
    reveal.location = (0.118, 0.0, 0.03)
    B.boolean_cut(top, reveal, bevel_width=0.001)  # shadow-gap groove down the tall face

    R = 0.04                                       # sphere = half-circle (r, z) profile, lathed
    arc = [(R * math.sin(t), R * (1.0 - math.cos(t))) for t in (math.pi * i / 12 for i in range(13))]
    sphere = B.lathe("Sphere", arc, segments=64)
    B.place(sphere, on=low, at=(-0.10, -0.02))


def lookdev():
    """Stages 1-4 look: set, light, camera, materials, then review or deliver. No mesh building."""
    low, mid, top, sphere = (bpy.data.objects[n] for n in ("StepLow", "StepMid", "StepTop", "Sphere"))
    if not args.clay:                              # Stage 2 look-dev: presets + imperfections
        B.material([low, mid, top], "weathered_stone", color="#cfc6b8", dust=0.15)
        B.material(sphere, "aged_brass", smudge=0.25, wear=0.1)
        B.compositor_post(bloom=0.08, vignette=0.10)

    hero = B.hero()
    B.backdrop("sweep", color="#15171b", subject=hero)
    B.light_rig("softbox_product", subject=hero, key_azimuth=40.0, key_fill_stops=2.0)
    cam = B.camera(lens_mm=85.0)
    B.frame(cam, hero, azimuth_deg=-32.0, elevation_deg=14.0, fill_ratio=0.70)

    if args.deliver:                               # final.png + scene.blend + deliver_report.json
        return B.deliver(args.out)["ok"]
    B.review(args.out, clay=args.clay, quality="draft")    # sheet.png + report.json + verdict
    return True


if args.stage != "lookdev":
    build_geometry()
if args.stage != "geo" and not lookdev():          # geo ends here: no sys.exit, so `--save` still runs
    sys.exit(2)                                    # a deliver FAIL -> non-zero exit
