# Credits & Attributions

`blenduh` is an original Blender 5.x agent skill and Python toolkit. It draws inspiration, verified physical constants, and graphics craft techniques from the following sources:

## Inspiration & Agent Skill Patterns
- **Ryan Vogel (`@ryanvogel`)** — Inspiration for the end-to-end production Blender skill pipeline (multi-agent domain research, 6 custom Blender tools, real Blender testing catching UV stretch, and 5 comparative A/B challenges): https://x.com/ryanvogel/status/2132186708678766957
- **Gökay (`gokayfem/shader-skills` & `gokayfem/glsl-studies`)** — Progressive-disclosure `SKILL.md` layout, reference routing table, adapter packaging, visual refinement protocol (`Render → Inspect → Diagnose → Fix → Re-render`), and CLI verification discipline: https://github.com/gokayfem/shader-skills · https://github.com/gokayfem/glsl-studies
- **Texel Atlas & Wrong Systems** — 6-stage 3D look-dev architecture, scene archetype checklists, and 8-point visual screenshot audit framework: https://texelatlas.wrong.systems/ · https://wrong.systems/stack/

## Verified Physical Material Data & Rendering Literature
- **Physically Based (`physicallybased.info`, v2.2, CC0)** — Measured linear Rec.709 conductor $F_0$ / $F_{82}$ reflectance values and dielectric albedo/IOR bounds used to calibrate `materials.py`.
- **Burley, B. (2012, 2015)** — *Physically Based Shading at Disney* / *Extending the Disney BRDF to a BSDF with Integrated Subsurface Scattering* (SIGGRAPH Courses), foundation of Blender's OpenPBR-aligned `Principled BSDF`.
- **Estevez, A. C. & Kulla, C. (2017)** — *Production Friendly Microfacet Sheen BRDF* (SIGGRAPH), Charlie microfiber sheen model used in Blender 5.x `Principled BSDF`.
- **Rabinovich, M., Poranne, R., Panozzo, D., & Sorkine-Hornung, O. (2017)** — *Scalable Locally Injective Mappings (SLIM)* (ACM TOG), underlying Blender's `MINIMUM_STRETCH` UV unwrap method.
- **Wang, W., Jüttler, B., Zheng, D., & Liu, Y. (2008)** — *Computation of Rotation Minimizing Frames* (ACM TOG), Bishop frame formulation used for twist-free pipe sweeps in `geometry.py`.
- **Heitz, E. & Neyret, F. (2018)** — *High-Performance By-Example Noise using a Histogram-Preserving Blending Operator* (HPG) & **Mikkelsen, M. (2022)** — *Practical Real-Time Hex-Tiling* (JCGT), documented in procedural texture anti-tiling research.
- **Barré-Brisebois, C. & Hill, S. (2012)** — *Blending in Detail* (Reoriented Normal Mapping), documented in normal-map layering research.
- **Blender Foundation** — Blender 5.3.1 open-source 3D creation suite, Cycles, EEVEE, OpenImageDenoise, and AgX color management.
