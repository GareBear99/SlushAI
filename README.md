# SlushAI 2.0

## v2.1.0 — original-quality route + framed donors + proper texture (2026-12-09)

![SlushAI v2.1 stages](preview/slushai-v21-stages-20261209.gif)

![SlushAI v2.1 complete panel](preview/slushai-v21-complete-panel-20261209.png)

![Original-quality human](preview/slushai-v21-original-quality-human-20261209.png)

Original SlushAI properties restored: real background removal (rembg,
foreground 0.85, grey composite), TripoSR mc320 direct, image-guided
smooth displacement (mesh never smoothed after detail), dark directional
matcap. Framed head (71,438 verts) and torso (89,070 verts) donors via
the same route, feather-transferred region/front gated, back exactly
0 vertices moved, back pink 0.0. Proper texture: exact-photo front
projection, theorized back, hallucinated vertex colour discarded,
4096 basecolor/normal/roughness. Complete model: 100,440 verts /
200,880 tris, watertight manifold, GLB verified. Speed: 124s complete
stage on CPU. Honest limits: proportions TripoSR-thickened, face
geometry framed-donor relief not Printara-clean, back theorized.
SlushView remains separate (views only):
https://github.com/GareBear99/SlushView


![SlushAI turntable](preview/slushai-turntable-20261209.gif)

![SlushAI output preview: original human model, then detail/texture stage panel](preview/slushai-output-preview-20261209.png)

![SlushAI components](preview/slushai-components-20261209.png)

**Picture to model, CPU only: 369,058 verts / 738,112 tris, watertight, 4096 texture, 72s core chain.**
SlushView (views only, separate repo): https://github.com/GareBear99/SlushView

Printara-class pipeline for SlushAI, built 2026-12-06 from
`~/workspace/printara-pipeline-research-2026-12-06.md`. Not Blender.
Old SlushAI = TripoSR single-image draft (~12.8k verts, vertex colour, blobby).
2.0 = cleanup → multi-view → modern generator → dense remesh → separate
texture pass → print-prep, behind Draft / Print Ready presets.

## Pipeline
1. **Reference cleanup** (`cleanup.py`) — background removal by corner-colour
   distance, subject framing, white composite. Fixes the Nov 12
   background-inversion failure (subject deleted, background kept).
2. **Auto multi-view sides** (`multiview.py`, `MULTIVIEW.md`) — front =
   cleaned reference; left/right/back synthesized LOCAL-FIRST
   (view cache by reference hash -> local CPU env -> pool GPU
   fallback; `local_multiview.py`, `LOCAL-ENV-2026-12-07.md`).
   Zero123++ v1.2 weights CC-BY-NC non-commercial gate;
   Wonder3D MIT commercial route. Or uploaded real photos.
   Per-view provenance + source in manifest, minor-controller
   consistency check holds on conflict. Hunyuan3D-2mv consumes
   labeled views; official TRELLIS.2 is single-image (front +
   inject guide). Push-to-start: `cli views ref.png`.
3. **Generators** (`generators.py`) — TRELLIS.2-4B primary (MIT, ~24GB VRAM,
   PBR GLB), Hunyuan3D-2.1 specialist (Tencent Community License check:
   EU/UK/Korea excluded), TripoSR draft/guide. TripoSR now runs **locally
   on CPU** (`triposr_guide.py` + `triposr_worker.py`, `TRIPOSR-GUIDE.md`):
   cached stabilityai/TripoSR weights + vendor source + torch venv are
   auto-discovered, marching cubes via skimage (no torchmcubes build),
   Y-up vertex-colour guide OBJ out. TRELLIS/Hunyuan adapters invoke runner
   commands from env (`SLUSHAI_TRELLIS_CMD` / `SLUSHAI_HUNYUAN_CMD`;
   `SLUSHAI_TRIPOSR_CMD` still overrides the local guide) and raise honestly
   when no GPU runner is configured — no faked output. GPU rule unchanged:
   only when worker lanes full, cold spin-up server-side.
4. **NCO instant dense topology** (`nco.py`, canonical path,
   `NCO-DENSE.md`) — one stage, two engines behind one CLI, same
   accounting either way: pinch repair, residual/retention with
   5,120 ownership groups x 4 modular witnesses = 20,480, closure
   R=0/INV=0, then densify, then P97 vertex addressing
   (291x7,021, `(door*37+lane*13) mod 97`). Engine `adaptive`
   (`nco_topology.py`, residual-adaptive conforming subdivision +
   Taubin + parent-surface projection) for coarse CPU/voxel meshes;
   engine `guide` (`nco_dense.py`, uniform Loop/Warren beta, exact
   4x levels) for smooth learned guides (TripoSR/strong). `--mode
   auto` = adaptive. Tiers: Draft 300k, print_dense 850k (below
   Printara Print Ready, named honestly), Print Ready 2M, Max 5M;
   adaptive lands on target, guide lands log-closest (can undershoot
   ~2x). Seconds-to-minutes on CPU, watertight one shell.
5. **Texture pass** (`texture.py`) — separate 2K/4K/8K tier bake;
   projection bake now, TRELLIS/Hunyuan PBR paint supersedes with runner.
6. **Print-prep** (`printprep.py`) — mm height scaling, hollow resin
   estimate + drain holes, support tilt/island manifest, multi-colour
   filament quantization (≤16), OBJ + binary STL export.

## Inject ratio + minor driving intelligence
TripoSR is injected as guide/draft into the strong path at a tunable
ratio (`inject.py`), governed by a minor controller (`controller.py`)
that senses quality signals, self-checks, holds instead of guessing,
and records every decision. Full design: `INJECT-RATIO.md`.
```
python3 -m slushai2.cli run ref.png --out out --mesh strong.obj \
    --guide triposr-draft.obj --inject-ratio auto   # or 0.4, or none
python3 -m slushai2.cli sweep triposr-draft.obj strong.obj
python3 tests/test_inject.py
```

## Injection feathering
The ratio is a weight field, not a scalar: surface-projected
targets, confidence maps (distance/normal/view/detail), harmonic
displacement diffusion and detail restore locally (`feather.py`,
fused default, measured vs uniform in `FEATHER-PIPELINES.md`);
stage/timestep/azimuth schedule contract (`inject-schedule.json`,
schema slush-feather/1) for the GPU runner. `--inject-feather
auto|uniform|fused|frequency|...`, sweep `--methods uniform,fused`.
```

## CPU pipeline (no GPU generator)
Picture → SlushView-Human-96 8 views (96px weights are the
default when present — same base-24 arch as the 64px weights,
verified drop-in; `--weights`/`--model-px` override) → CPU voxel mesh variants
(envelope / visual-hull / fused, method of
`make_cpu_mesh_correct_human.py`) → fused feather inject
(`feather.py`; guide = TripoSR OBJ via `--guide-obj`/`$SLUSH_TRIPOSR_OBJ`
if present, else the envelope variant; strong = depth-inflated `full`
variant, `--strong fused|hull` also available) →
`model.obj`/`model.stl`/`model.glb` (vertex colours) +
`turntable.gif` + `panel.png` + `report.json` with timings, feather
weights/displacement, silhouette IoUs and honest-quality notes.
Views run under `.venv-sv` (torch), mesh under system python (scipy);
`--views-dir` skips view synthesis. Silhouette-envelope quality, not
generator quality: thin prior-shaped depth, hallucinated back.
```
python3 -m slushai2.cpu_pipeline picture.png --out out
python3 -m slushai2.cli cpu picture.png --out out --ratio 0.35
python3 tests/test_cpu_pipeline.py
```

### Canonical NCO dense topology (`nco.py`, `NCO-DENSE.md`)
The CPU mesh densifies through the canonical stage in `adaptive`
mode (residual/retention, 5120/20480 closure, conforming adaptive
subdivision, Taubin, parent-surface projection, P97 addressing);
a smooth TripoSR/strong guide uses `guide` mode (uniform Loop+P97).
Final proof `proof/final-20261209/`: correct-human front → views96
→ CPU mesh (46,132 tris, fused feather with TripoSR mc192 guide)
→ print_dense 854,504 tris watertight one-shell, R=0/INV=0, P97
0 collisions, panel + turntable + `FINAL-REPORT.md` with the honest
Printara gap (850k < 2-5M, no texture pass, dense tris are not
learned detail, back hallucinated). Reproduce:
`python3 make_final_proof.py`.
```
python3 -m slushai2.cli nco proof/final-20261209/model.obj --out out-nco --mode adaptive --tier print_dense
python3 -m slushai2.cli nco proof/triposr-guide/guide-mc192.obj --out out-guide --mode guide --tier print_ready
python3 -m slushai2.cpu_pipeline picture.png --out out --nco-topology   # -> out/nco/
python3 tests/test_nco_canonical.py && python3 tests/test_nco_topology.py && python3 tests/test_nco_dense.py
```

## Use
```
python3 -m slushai2.cli status
python3 -m slushai2.cli guide-status          # TripoSR CPU weights/code/venv probe
python3 -m slushai2.cli guide ref.png --out guide.obj --mc-resolution 192
python3 -m slushai2.cli nco model.obj --out nco-out --mode auto --tier print_dense  # canonical dense
python3 -m slushai2.cli cpu picture.png --out out --guide-obj proof/triposr-guide/guide-mc192.obj --nco-topology
python3 -m slushai2.cli run ref.png --out out --preset print_ready --height-mm 75
python3 -m slushai2.cli run ref.png --out out --mesh raw.obj   # spike/compare path
python3 -m slushai2.cli views ref.png --out views-out  # local cache/CPU, pool fallback
python3 -m slushai2.cli views-status
python3 -m slushai2.cli run ref.png --out out --multiview synthesize
python3 -m slushai2.cli run ref.png --out out --view-left l.png --view-right r.png --view-back b.png
python3 tests/test_pipeline.py && python3 tests/test_multiview.py
```

## Honest limits
- No TRELLIS.2/Hunyuan weights or 24GB GPU on this VM / Intel Mac: quality
  tier needs GPU runner (Colab burst per existing rule). Pipeline, cleanup,
  remesh, texture bake, print-prep and presets are built and proof-tested
  end-to-end with an external mesh; generator quality itself is not yet
  measured here. Next: spike same reference through TripoSR vs TRELLIS.2,
  measure faces/watertight/texture/time/VRAM, matcap+PBR side-by-side.
- 5M triangles ≠ 5M detail; default Print Ready is 2M.
- Open TRELLIS.2/Hunyuan 2.1 ≠ hosted Hunyuan 3.6/Meshy 7.5 8K instantly.

## SlushView — linked repo, kept updated always

**Repo: [github.com/GareBear99/SlushView](https://github.com/GareBear99/SlushView)**
— SlushAI's own multi-view synthesis model, in its own repo.
SlushAI 2.0 is the whole pipeline; SlushView is the view model
inside it. One front reference in, 8 consistent azimuth views out
(every 45°, exact right 90 / back 180 / left 270) plus normal
maps, on CPU — our architecture, our training data only, our
weights, commercial-clean (no CC-BY-NC Zero123++ weights, no
territory-excluded licence, no external dataset). In this
pipeline SlushView produces **only the views** (evidence for
sides/back); mesh, back direction, smoothing, TripoSR guide,
feather injection, NCO topology, detail and texture are the
separate SlushAI stages listed below.

Current local model: **SlushView-Human-96** (`slushview/`,
`slushview-human-96/`, `SLUSHVIEW.md`,
`SLUSHVIEW-HUMAN-AUDIT-2026-12-09.md`) — base-24 UNet CNN,
1.89M params, native 96px, held-out colour PSNR 19.69,
back-180 18.68, silhouette IoU 0.525; views 2.9 s in the
72 s CPU core chain. Honest limit: pale/washed, side views
front-ish, normals not reconstruction-grade yet.

**Update rule (Gary, 2026-12-09): the SlushView repo is kept
updated always, same as this repo.** Every SlushView change
(code, weights, training, audit, preview, speeds/stats) updates
both repos together — SlushView gets its own README/status,
SlushAI links it here — and the push is verified on the remote
before it is called live. Sync checklist + pending state:
`SLUSHVIEW-REPO-UPDATE.md`. Pushed and released 2026-12-09: SlushAI v2.0.0 and SlushView v1.0.0-human-96, previews at the top of both READMEs.

## Output preview (2026-12-09)
![SlushAI output preview](preview/slushai-output-preview-20261209.png)

![SlushAI components](preview/slushai-components-20261209.png)

369,058 verts / 738,112 tris, watertight, 4096 texture, CPU only.
Core chain 72 s (views 2.9 s, mesh 4.0 s, feather 15.9 s).
Full speeds, stats, stage panel and honest limits: `OUTPUT-PREVIEW.md`.

### What was used in this output beyond SlushView (specific)
SlushView-Human-96 produced **only** the 8 azimuth colour+normal
views (2.9 s). Everything else in the preview was separate code:
1. **Cleanup** (`slushai2/cleanup.py`) — front picture framing/silhouette.
2. **CPU voxel mesh** (`slushai2/cpu_pipeline.py`) — envelope/visual-hull/fused
   watertight mesh from the views; no generator.
3. **Back direction** (`slushai2/back_direction.py`) — theorized hair/spine/
   shoulder-blade/glute/calf feather components; back pink 0.0196 → 0.0.
4. **Smooth second pass** (`make_smooth_second_pass.py`) — Taubin ×30 at
   coarse level, bilateral colour smoothing, roughness 0.0247 → 0.0186.
5. **TripoSR CPU guide** (`slushai2/triposr_guide.py`, mc192) — independent
   shape/dimension guide only, colours hallucinated, never the product.
6. **Fused feather injection** (`slushai2/feather.py`, `slushai2/inject.py`,
   `slushai2/controller.py`) — ratio `r` under minor driving intelligence,
   detail retention 0.979 vs 0.000 uniform.
7. **NCO dense topology** (`slushai2/nco.py`, `nco_topology.py`, `nco_dense.py`)
   — 5,120 ownership / 20,480 witnesses, R=0, INV=0, P97/UFU addressing.
8. **Detail + texture** (`make_detail_texture.py`) — procedural detail,
   delight + projected front texture, theorized back, 4096 PBR bake.
9. **Export** — watertight one-shell GLB/OBJ/STL, 369,058 verts / 738,112 tris.
**Not used in this output:** Zero123++, TRELLIS.2, Hunyuan, Wonder3D, Meshy,
Printara, Blender, or any GPU. Those are contract/future stages only.

### Pipeline components (what each stage is for)
Staged and inspectable — a bad stage is rejected, never polished:
cleanup (known front/silhouette) → SlushView-Human-96 (our CPU
multi-view evidence for sides/back) → CPU voxel mesh (blocky real 3D)
→ back direction (theorized back, never both-faces-front; pink
0.0196 → 0.0) → smooth second pass (ridges removed at coarse level)
→ TripoSR CPU guide (independent shape/dimension evidence, never the
product) → fused feather injection at ratio `r` under the minor
driving intelligence (guide dimensions locked, detail retained 0.979
vs 0.000 uniform) → NCO dense topology (5,120 ownership / 20,480
witnesses, R=0, INV=0, UFU unbounded addressing; print tiers to 5M)
→ detail + separate texture pass (delight + projected front,
theorized back, 4096 PBR bake) → export/print-prep (watertight
one-shell GLB/OBJ/STL) → strong-generator finish (123++/TRELLIS
learned detail under the `slush-feather/1` schedule, GPU burst only,
contract ready, not yet run). Full explanation per component:
`OUTPUT-PREVIEW.md`.

## Detail restore (2026-12-09) — original geometric detail back

![Detail restore stages](preview/slushai-detail-restore-20261209.gif)

![Horror face regression, untextured](preview/slushai-horror-regression-20261209.png)

Original TripoSR extraction restored as detail donor at **mc256**
(skimage marching cubes, foreground 0.85, 2048 bake — not mc512 stall,
not mc192 starved). Horror face regression: **128,049 verts**,
eye/teeth/stitches as untextured geometry, matching the original
~75k-vert relief class. Human donor mc256: 14,310 verts (mc192:
8,018). Donor detail feather-transferred into the corrected
369,058-vert body behind the back-direction gate (back vertices moved:
0 of 200,893), front roughness 2.4x, no smoothing after detail.
Full stages/stats/limits: `DETAIL-RESTORE-2026-12-09.md`, proof in
`proof/detail-restore-20261209/`.
