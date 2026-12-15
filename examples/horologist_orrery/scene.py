"""The Horologist's Observatory Workbench at Dusk -- Blenduh 1.0.0 README centrepiece.

BRIEF  (Stage 0)
  1 Subject : grand brass planetary orrery (truly meshing involute trains, ribbed glass sun, armillary
              canopy) on a walnut astronomer's bench; hero feature = the glowing sun inside its brass rings
  2 Size    : orrery 0.77 m across Saturn's orbit, 0.625 m tall; bench 2.16 x 1.44 m; room 5.2 x 8.8 m
  3 Light   : 2200 K sun core + 2700 K emerald banker's lamp (warm key from camera-right) against
              7500-8000 K blue-hour window light from back-left; velvet shadows, a whisper of haze
  4 Palette : #c8963c brass / #1d6b45 emerald glass / #1b2a4a dusk indigo (on #140c08 walnut dark)
  5 Camera  : HeroCamera 85 mm f/2.8 level at eye 0.42 m, shift_y -0.065; MacroDetail 100 mm f/11, 27 deg
  6 Notice  : the amber sun globe nested in tilted brass ellipses, Saturn silhouetted in the indigo arch

Stages (cli = python3 skills/blender-production/tools/blender_cli.py):
  cli run scene.py --save /tmp/blenduh_horologist_out/base.blend -- --stage geo
  cli run scene.py --open /tmp/blenduh_horologist_out/base.blend -- --stage lookdev --out .../pass1 --clay
  cli run scene.py --open /tmp/blenduh_horologist_out/base.blend -- --stage lookdev --out .../passN [--detail X]
  cli run scene.py --open /tmp/blenduh_horologist_out/base.blend -- --stage deliver --out .../deliver
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import bpy  # noqa: E402

import blenduh as B  # noqa: E402
import hz_intake  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--stage", choices=("geo", "lookdev", "deliver"), default="geo")
ap.add_argument("--out", default="/tmp/blenduh_horologist_out/pass1")
ap.add_argument("--clay", action="store_true")
ap.add_argument("--quality", default="draft")
ap.add_argument("--detail", default=None, help="DETAIL panel target object name")
ap.add_argument("--camera", default="HeroCamera")
ap.add_argument("--samples", type=int, default=512)
ap.add_argument("--extra", default="", help="comma list of extra draft renders: macro,clayhero")
args = ap.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])

INTAKE_JSON = "/tmp/blenduh_horologist_out/intake.json"


def intake():
    data = hz_intake.measure()
    os.makedirs(os.path.dirname(INTAKE_JSON), exist_ok=True)
    with open(INTAKE_JSON, "w") as fh:
        json.dump(data, fh, indent=1)
    return data


def stage_geo():
    import hz_orrery
    import hz_set
    data = intake()
    B.new_scene(quality="draft")
    orr = hz_orrery.build_orrery()
    hz_set.build_room()
    hz_set.build_outside()
    hz_set.build_bench()
    hz_set.build_shelves(data["spines"])
    hz_set.build_lamp()
    folio = hz_set.build_slope_and_folio()
    hz_set.build_loupe(folio)
    hz_set.build_chronometer(data["chrono"])
    hz_set.build_mat_and_tools()
    hz_set.build_spyglass()
    hz_set.build_cloche()
    hz_set.build_haze()
    print(f"HZ geo: {len(B.hero())} hero parts, {len(bpy.data.objects)} objects")
    return orr


def stage_look(deliver=False):
    import hz_light
    import hz_look
    with open(INTAKE_JSON) as fh:
        data = json.load(fh)
    hz_light.setup_cameras_and_lights()
    if not args.clay:
        hz_look.apply_all(data)
    else:
        hz_look.clay_placeholders()
    hz_light.post()
    return data


if args.stage == "geo":
    stage_geo()
else:
    import hz_light
    data = stage_look()
    if args.stage == "lookdev":
        hz_light.review(args.out, clay=args.clay, quality=args.quality, detail=args.detail, extra=args.extra)
    else:
        hz_light.deliver_all(args.out, samples=args.samples)
