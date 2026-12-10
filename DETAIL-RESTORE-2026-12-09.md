# Detail restore — original geometric detail back (2026-12-09)

Implements `ORIGINAL-GENS-DISSECTION-2026-12-09.md` recovery plan:
restore the original TripoSR extraction as detail donor at **mc256**
(not 512 CPU density stall, not 192 detail-starved), skimage marching
cubes, foreground 0.85, 2048 bake; horror face regression first; then
feather-transfer donor detail into the corrected 2.0 body behind the
back-direction gate, **no smoothing after detail lands**.
Code: `make_detail_restore.py` + `proof/detail-restore-20261209/run_stages.py`.
Proof: `proof/detail-restore-20261209/` (panels, timestamped stage GIF,
report JSON, OBJs, 2048 textures).

## Stage 1 — horror face regression (untextured detail must show)

Source honesty: the original `585720624_12221…` file is not in the
workspace. Recovered the Recent Images thumbnail from Gary's UI
screenshot (86x94 inner crop, screenshot frame border removed — v1 with
the border read as a framed picture; v2 is the regression), upscaled to
foreground 0.85 on 0.5 grey. Thumbnail-grade input, disclosed.

| run | mc | verts | tris | watertight | load/infer/extract (VM CPU) |
|---|---|---|---|---|---|
| original screenshot gens | 512-era | 74,820–76,358 | — | — | stall ~25 min on Mac |
| horror v1 (framed crop) | 256 | 121,346 | 242,688 | yes, Euler 2 | 38/82/314 s |
| **horror v2 (inner crop)** | **256** | **128,049** | **256,094** | **yes, Euler 2** | **41/90/126 s** |

Untextured grey/purple matcap (looked at, panel + GIF): eye, nose,
stitched mouth and teeth read as **geometry** with no colour map —
same relief-plaque class as the original screenshot (extents
0.99x1.01x0.94, front relief z p1–p99 span 0.038). Acceptance met:
detail visible untextured, vert count above the originals at mc256
because the subject fills the frame. 2048 bake direct coverage 11.4%
(vertex-colour field, front/back planar charts, nearest-filled).
Honest limits: still a plaque, not a head; TripoSR vertex colour on
this input is near-black hallucination (geometry ≠ colour truth);
thumbnail input caps fidelity — Gary re-uploading the original file
would sharpen this stage.

## Stage 2 — human donor mc256

Same prepared input as the mc192 guide (foreground 0.85):
**14,310 verts / 28,616 tris** (mc192: 8,018/16,032, +78% samples),
watertight, Euler 2, extents 0.305x0.952x0.176, load/infer/extract
36/62/131 s. Donor roughness (mean |v − neighbour mean|) 0.00225.
Thin full-body subject: face is still a small fraction of samples —
allocation, not raw resolution, remains the ceiling (dissection §4).

## Stage 3 — feather-transfer into corrected 2.0 body

Target: back-direction feather-upscaled body, 369,058 verts /
738,112 tris. Donor detail = donor − graph-smoothed donor (10 iters),
IDW-interpolated over 8 nearest donor verts (nearest-vertex sampling
is a Voronoi staircase — measured crunchy, rejected), projected on
target normals, feather weight = back-direction gate
(smoothstep nz 0.05→0.45) × distance confidence, ratio **1.5**
(disclosed amplification), cap 0.012 height units. No Taubin/Loop/
any smoothing after detail.

| metric | before | after |
|---|---|---|
| front roughness mean | 3.31e-05 | **7.96e-05 (2.4x)** |
| front roughness p95 | 7.45e-05 | 2.15e-04 (2.9x) |
| back roughness mean | 2.91e-05 | 2.91e-05 (unchanged) |
| back vertices moved | — | **0 of 200,893** |
| displacement front mean/max | — | 0.00192 / 0.00816 height units |
| watertight / Euler | yes / 2 | yes / 2 (topology untouched) |
| 2048 bake direct coverage | — | 38.2% |

Visually (panel + GIF, looked at): donor eye/face relief and body
surface relief now read untextured on the corrected body; back
(hair mass/spine/glutes/calves) is byte-identical geometry — donor
front detail never lands on the theorized back. Output:
`model-detail-restored.obj` (vertex colours) +
`model-detail-restored-texture-2048.png`.

## What this does not claim

- Detail is TripoSR-learned relief at donor sample density; transfer
  cannot invent detail the 14.3k-vert full-body donor lacks (face
  closeup is relief, not portrait detail). Frame-filled face donor
  (stage 1 allocation) is the route to face-grade detail.
- 2048 bake is a vertex-colour field bake on planar front/back
  charts, not an xatlas UV unwrap (xatlas absent) and not PBR paint.
- Colour still hallucinates (donor pink shorts/grey stockings class);
  corrected-body colours are preserved, not donor colours.
- Strong generator (TRELLIS/Hunyuan) still not run; this restores
  the donor the inject-ratio design always assumed.

## Reproduce

```
# horror + human donor (TripoSR venv, skimage MC stub, fg 0.85 inputs
# in proof/detail-restore-20261209/*-triposr-input-fg085*.png)
python3 proof/detail-restore-20261209/run_stages.py   # panels+GIF+report
```
