"""Exterior architecture study -- blenduh starter (generic study; deliberately matches no eval subject).

BRIEF  (Stage 0: rewrite these six lines for YOUR subject before touching the code)
  1 Subject : timber pergola over a stone bench in a walled courtyard; hero = slat shadows
  2 Size    : pergola 3.6 x 2.4 x 2.6 m, bench 1.6 x 0.45 x 0.44 m, garden wall 1.3 m (metres)
  3 Light   : mid-morning sun raking through the slats from camera-left, clear-sky fill
  4 Palette : #b9a98c sandstone / #7a5536 oiled timber / #d8d2c4 lime plaster
  5 Camera  : 28 mm at 1.6 m eye height, verticals kept parallel, azimuth 28 deg
  6 Notice  : the striped slat shadows falling across the bench and paving

cli = python3 <skill dir>/tools/blender_cli.py
  Stage 1    cli run exterior_arch.py -- --out out/pass1 --clay     (massing, sun angle, framing)
  Stage 2-3  cli run exterior_arch.py -- --out out/pass2            (materials, then polish)
  Stage 4    cli run exterior_arch.py -- --out out/final --deliver  (only after an accepted review)
  After each review: open sheet.png, then  cli accept out/passN <TOKEN> --defects "1. ..; 2. ..; 3. .."
"""
import argparse
import sys

import blenduh as B

ap = argparse.ArgumentParser()
ap.add_argument("--out", default="out/pass1")
ap.add_argument("--clay", action="store_true", help="Stage 1 blockout: skip look-dev, grey override")
ap.add_argument("--deliver", action="store_true", help="Stage 4: final render instead of a review")
args = ap.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])

B.new_scene(quality="draft")

# Pergola: posts -> beams -> slats. XY is laid out in plan; every Z comes from place().
posts = [B.rounded_box(f"Post{i}", size=(0.12, 0.12, 2.3), edge_bevel=0.006) for i in range(4)]
for post, xy in zip(posts, [(-1.7, -1.1), (1.7, -1.1), (-1.7, 1.1), (1.7, 1.1)]):
    post.location.xy = xy
beam = B.rounded_box("Beam", size=(3.8, 0.10, 0.20), edge_bevel=0.006)
beam.location.y = -1.1
B.place(beam, on=posts[0], align="none")
beams = B.array(beam, count=2, step=(0.0, 2.2, 0.0))
slat = B.rounded_box("Slat", size=(0.05, 2.7, 0.14), edge_bevel=0.004)
slat.location.x = -1.75
B.place(slat, on=beam, align="none", gap=-0.001)   # 1 mm seat: a positive joint, not a kiss
slats = B.array(slat, count=15, step=(0.25, 0.0, 0.0))

# Bench (stone slab on two blocks) and the garden wall behind it (SET: context, not hero).
leg = B.rounded_box("BenchLeg", size=(0.14, 0.40, 0.34), edge_bevel=0.008)
leg.location.xy = (-0.6, 0.35)
legs = B.array(leg, count=2, step=(1.2, 0.0, 0.0))
seat = B.rounded_box("BenchSeat", size=(1.6, 0.45, 0.10), corner_radius=0.01, edge_bevel=0.008)
B.place(seat, on=leg, at=(0.6, 0.0))
wall = B.rounded_box("Wall", size=(5.6, 0.30, 1.24), edge_bevel=0.01, collection="SET")
wall.location.y = 1.9
coping = B.rounded_box("Coping", size=(5.7, 0.38, 0.06), edge_bevel=0.01, collection="SET")
B.place(coping, on=wall)

if not args.clay:                              # Stage 2 look-dev: presets + imperfections
    B.material(posts + beams + slats, "walnut_wood", color="#7a5536", dust=0.1)
    B.material(legs + [seat, coping], "weathered_stone", color="#b9a98c", wear=0.2)
    B.material(wall, "matte_plaster", color="#d8d2c4", dust=0.2)

hero = B.hero()
B.backdrop("ground", color="#b9a98c", subject=hero, material_preset="weathered_stone")
B.light_rig("daylight_arch", subject=hero, key_azimuth=55.0)
cam = B.camera(lens_mm=28.0, architectural_shift=True)
B.frame(cam, hero, azimuth_deg=28.0, fill_ratio=0.80, eye_height=1.6)

if args.deliver:                               # final.png + scene.blend + deliver_report.json
    sys.exit(0 if B.deliver(args.out)["ok"] else 2)        # any FAIL -> non-zero exit
B.review(args.out, clay=args.clay, quality="draft")        # sheet.png + report.json + verdict
