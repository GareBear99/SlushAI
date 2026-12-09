# SlushAI injection feathering pipelines

Gary, 2026-12-08 22:30 MST: "finish slush work while im asleep, stop
wasting time on it and discover more injection feathering pipelines
to work with our builds."

Feathering = the inject ratio stops being one scalar for the whole
mesh / whole sampling run. It becomes a weight field over vertices,
stages, timesteps and view azimuths: strong where the TripoSR guide
is evidence, feathered out where it is hallucination or where the
strong generator owns the detail.

## The discovery that matters most

The old local blend pulled each strong vertex toward its nearest
guide **vertex**. That displacement field is a Voronoi staircase:
its roughness is guide vertex spacing, not shape. Measured on the
benchmark below, uniform injection destroys the strong mesh's
high-frequency detail vector completely (retention 0.00) and its
displacement roughness is ~14x the fused feather's. Three fixes, in
order of measured value:

1. **Surface projection** — target is the closest point on the guide
   surface (triangles incident to the nearest guide vertex), not the
   vertex. Alone: score 1.36 → 2.13.
2. **Harmonic displacement diffusion** — the displacement field is
   diffused over the strong mesh graph with confidence anchors, so
   adjacent vertices cannot tear at correspondence seams.
3. **Confidence feather maps + detail restore** — per-vertex weight
   from distance-to-guide-surface, normal agreement, camera-facing
   trust (front > rim > hallucinated back) and strong-detail
   protection, geometrically fused, graph-smoothed; then the
   Taubin detail-vector deficit is restored at 0.95 so form follows
   the guide while surface detail stays the strong generator's.

## Local pipelines implemented (`slushai2/feather.py`, numpy CPU)

| method | feather variable | idea |
|---|---|---|
| `uniform` | none | original scalar vertex-snap pull (baseline) |
| `surface` | none | uniform weight, surface-projected target |
| `distance` | surface distance | far from guide surface = structure guide lacks; fade |
| `normal` | normal agreement | opposing normals = different surface; fade |
| `view` | camera-facing nz | front full, rim partial, back 0.25 |
| `rim` | silhouette rim | outline locks to guide, interiors stay strong |
| `detail` | Laplacian magnitude | detailed strong regions resist the pull |
| `harmonic` | displacement diffusion | seamless displacement, confidence anchors |
| `frequency` | frequency band | blend Taubin low-freq form only, re-add detail |
| `fused` | all of the above | geometric-mean confidence + harmonic displacement + detail restore. **Default.** |

All keep strong topology (watertight/components inherited), run
CPU/numpy, ~2.8s for fused at 10k verts / 20k tris on this VM.
Wired in: `blend(..., method=)`, pipeline `--inject-feather auto`
(controller picks fused, or frequency when detail gap ≥8x with
corroborated silhouette), sweep `--methods uniform,fused`, report
records method + weight stats. `uniform` remains available exactly
as before.

## Measured (synthetic ground truth, `feather-benchmark.json`)

4 scenarios x ratios 0.25/0.5/0.75, truth known: A proportion error
+ real detail, B guide wrong back, C strong-only spike, D strong
flat front. Score = chamfer-to-truth + silhouette IoU + detail
retention − roughness/flip penalties. Reproduce:
`python3 -m slushai2.feather_benchmark`

| method | score | chamfer | IoU | detail | roughness |
|---|---|---|---|---|---|
| **fused** | **2.669** | 0.0241 | 0.949 | **0.979** | **0.0023** |
| harmonic | 2.518 | 0.0242 | 0.951 | 0.842 | 0.0041 |
| frequency | 2.517 | 0.0248 | 0.951 | 0.844 | 0.0038 |
| rim | 2.352 | 0.0246 | 0.946 | 0.680 | 0.0035 |
| view | 2.287 | 0.0263 | 0.943 | 0.638 | 0.0038 |
| distance | 2.238 | **0.0237** | 0.938 | 0.576 | 0.0048 |
| detail | 2.223 | 0.0248 | 0.947 | 0.564 | 0.0050 |
| normal | 2.141 | 0.0256 | 0.945 | 0.497 | 0.0057 |
| surface | 2.128 | 0.0259 | 0.945 | 0.488 | 0.0058 |
| uniform | 1.364 | 0.0320 | 0.940 | 0.000 | 0.0320 |

All methods watertight, 1 component, 0 flipped faces at every ratio.
Honest limits: synthetic ellipsoids, not a real TripoSR/TRELLIS pair
(pool GPU still blocked); view/rim assume camera along −z (same
convention as silhouette/depth code); distance feather can fight
proportion correction when far = strong-wrong rather than
guide-missing — fused exponents were tuned on this benchmark
(anchor 0.05, restore 0.95 chosen over the pure-data optimum to
avoid overfitting synthetic shapes). Re-run on the first real pair
before trusting auto thresholds.

## Generator-side feathering (`inject_schedule()`, schema slush-feather/1)

Written to `inject-schedule.json` on generator-side runs and passed
as `--inject-schedule` beside `--inject-ratio/--guide`. Weight field
`w(stage,u,x,θ) = r · S(stage) · T(u) · M(x) · A(θ)`:

- **Temporal** `T(u)=0.10+0.90(1−u)^1.5` — guide decides topology
  early, generator owns detail late. Highest-value single feather.
- **Spatial** `M(x)=exp(−d²/2σ²)`, σ=0.04 normalized units, plus
  signed occupancy logit bias `α·tanh(−d/0.02)`, α=3r — pulls
  surface toward guide and suppresses floaters outside it; a
  pull-only mask cannot delete spurious geometry, the signed bias
  can. Gate: only with controller-corroborated alignment, because
  feathering amplifies frame misalignment into carved geometry.
- **Azimuth** `A(θ)=0.35+0.65cos²(θ/2)` — front is evidence, back
  is hallucination.
- **Stage** sparse-structure 1.0, shape 0.55, texture 0.10
  front-only, paint colour 0.15 with geometry scale 0.
- **Normalize mean to r** so feather-vs-uniform A/B isolates
  schedule shape, not total strength.

Per build: TRELLIS.2 SS occupancy logit bias (no encoder needed,
wrap sampler, CPU-voxelized guide SDF) + shape-SLat coords union so
guide thin parts (wings/horns/tail) exist as tokens, feathered at
512 cascade only, 1024 refines free, orphan component filter;
Hunyuan SDEdit init `u0=1−0.7r` from ShapeVAE-encoded guide if the
encoder is released for the weights in use, else SDF occupancy bias
pre-marching-cubes; Zero123++ guide-depth ControlNet per-tile
azimuth feather (weights CC-BY-NC, signal-only); Wonder3D normal
init 0.8r·A(θ) vs colour 0.4r·A(θ) (verify upstream licence —
sources conflict MIT vs AGPL); TripoSR no self-injection.
Per-step latent pull is last priority: blocked on guide-latent
encoder availability, and rectified-flow sign must pass an r=1
collapse test first. None of this claims a runner honours the
schedule yet — it is the contract the pool notebook implements
next, in the priority order above. TRELLIS.2 still needs ≥24GB
officially; feather overhead is negligible beside that.

## SDF/voxel feather: evaluated, not integrated locally

Prototyped in /tmp (occupancy parity voxelize, EDT signed distance,
field blend `d=(1−w)d_strong+w·d_guide` with view/band-feathered w,
surface-nets / marching-tetrahedra extraction, 48³/64³/96³).
It does the front/back trust split correctly (front chamfer to
guide 0.0124 with back chamfer to strong 0.0127 at r=0.85, vs
uniform SDF back error 0.028), and weight-field smoothing
(σ≥0.7 voxel) fixes surface-nets bad edges (144 → 0, watertight).
But it loses where it matters locally: detail coefficient ~0 at
48³/64³ (strong 0.0325; even strong-only re-extraction retains
only 0.19–0.26), thin features under ~2 voxels vanish outright
(0.02-thick plate gone at 48³), non-watertight guide sign errors
(15% face dropout → occupancy IoU 0.69 single-axis, 0.91
three-axis vote), and topology/UV/vertex-colour are destroyed and
rebuilt. Distance-band feathering also severs protrusions: raw feather
detached the strong front cap/spike into 7 components at 64³, and
the band floor (≥0.1) that fixes components deletes the spike
entirely — no setting kept a connected shortened spike. Pure-numpy
exact EDT verified (max error 0.0 vs scipy; prod env has no scipy),
~2.1s at 48³ / ~3.5s at 64³ total. Verdict: **not** the local
default post-blend. Its real homes are (1) generator-side
occupancy logit bias above, where the field is native, and
(2) an explicit opt-in geometry-first mode (print prep, shape-lock
preview, topology-change cases vertex feather cannot do) at 48³
preview / 64³ final — 96³ measured no better — with mandatory
w-smoothing σ≈1–1.5 voxels, band floor ≥0.1, largest-component
cleanup, input decimation above ~80k faces, and texture
reprojection still unsolved. Prototype kept in /tmp/sdf_feather/
(~150 lines core), not integrated.

## What "finished" means here, honestly

Local feather pipelines: implemented, benchmarked, tested
(`tests/test_feather.py`), wired into pipeline/CLI/controller/
sweep/report. Generator-side: schedule contract emitted on every
generator run; runner internals not yet implemented and not
measurable until a GPU pool run returns a real strong mesh. The
working-ratio sweep from INJECT-RATIO.md now sweeps methods too:
`sweep guide.obj strong.obj --methods uniform,surface,harmonic,frequency,fused`.
