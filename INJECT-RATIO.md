# SlushAI inject-ratio pipeline — TripoSR guide + minor driving intelligence

Gary, 2026-12-07 05:33 MST: "the idea will be finding a pipeline that
works via inject ratio of triposr and minor driving intellectual
intelligence"

## What the ratio means
TripoSR is not discarded. Its draft mesh is **injected as a guide** into
the stronger generator path (TRELLIS.2 primary via the Colab/Kaggle
pool, Hunyuan specialist license-gated) at a tunable **inject ratio**
`r ∈ [0,1]`:

- `r = 0` — strong generator reconstructs freely: full back, detail,
  texture, no draft constraint.
- `r = 1` — output is the TripoSR draft shape only (guide only,
  draft-grade, flagged as such).
- In between — TripoSR silhouette/depth/proportions guide the shape
  while the strong generator supplies the reconstruction the draft
  cannot (back side, detail, clean watertight form, texture).

Two modes, same ratio meaning (`slushai2/inject.py`):
- **generator_side** — ratio + guide mesh passed to the GPU runner as
  conditioning strength (`--inject-ratio r --guide draft.obj`). This is
  the real injection once a runner is wired. GPU rule unchanged: pool
  only when worker lanes full, Colab first, Kaggle reserve.
- **local_blend** — honest local proxy for measuring today: each strong
  vertex pulled toward its nearest guide vertex by `r` (uniform-scale
  normalized, aspect preserved). It measures what a ratio does to shape
  agreement. It is not generator quality and makes no GPU claim.

## Minor driving intelligence (`slushai2/controller.py`)
A small deterministic controller — explicitly **not** full driving
intelligence. Gary's intelligence-to-communication equation /
LLMBuilder 3.0 does not exist yet; nothing here claims it does. The
controller:
- **Senses** plain signals: cleanup subject size, guide integrity
  (watertight/components), guide↔strong silhouette IoU, depth
  agreement, detail gap.
- **Self-checks** sentinel-style: silhouette and depth are two sources
  that must not flatly contradict; guide integrity is a third check.
  Agreeing checks **fuse** a ratio; conflict or a solid guide strongly
  disagreeing with the strong mesh **holds** instead of guessing
  (`InjectHold`, CLI exit 3, decision record saved in report.json).
- **Decides** ratio (solid corroborated guide → up to 0.75; draft-grade
  guide → down toward 0.1; no guide → 0; no strong → 1.0 flagged) plus
  cleanup (always), multi-view synthesis (recommended at low ratio,
  where the strong generator needs back/side evidence), remesh and
  texture (preset). An explicit ratio overrides a hold by hand.
- Every run records signals, checks, hold/fuse, ratio and reasons in
  `report.json` under `inject.controller`.

## Use
```
python3 -m slushai2.cli run ref.png --out out --mesh strong.obj \
    --guide triposr-draft.obj --inject-ratio auto     # or 0.4, or none
python3 -m slushai2.cli sweep triposr-draft.obj strong.obj \
    --ratios 0,0.25,0.5,0.75,1
python3 tests/test_inject.py
```

## Guide generation (local CPU, wired 2026-12-09)
The TripoSR guide itself is now generated locally on CPU — no GPU, no
pool: `python3 -m slushai2.cli guide ref.png --out guide.obj`
(`TRIPOSR-GUIDE.md`). First real guide: the correct human front at
mc192, proof in `proof/triposr-guide/`. A real guide/strong pair still
waits on the pool TRELLIS run for the strong side.

## Measured so far (synthetic only)
No real guide/strong pair exists locally yet, so the sweep harness was
proven on synthetic meshes (blobby solid guide 192 tris vs detailed
strong 768 tris; `inject-sweep-synthetic.json`): displacement grows
monotonically with ratio (0 → 0.088 normalized units), depth agreement
vs guide rises 0.952 → 1.000, watertight/components hold at every
ratio. Box silhouettes saturate IoU quickly — synthetic numbers prove
the harness, not a working ratio.

## Finding the working ratio once the TRELLIS GLB returns
1. Same reference through TripoSR (guide) and the pool TRELLIS run
   (strong) — the spike already in flight (Colab T4 512 smoke; Kaggle
   reserve). Convert GLB → OBJ for the harness.
2. `sweep` ratios 0→1 in 0.1 steps; read silhouette IoU vs guide and
   vs reference, depth agreement, displacement, watertight/components,
   triangles retained, time.
3. Working ratio = lowest ratio that keeps silhouette agreement with
   the reference/guide high while displacement stays bounded and the
   mesh stays watertight/one component — guide shape kept, strong
   detail not dragged back into draft blob. Expect a mid ratio; the
   sweep decides, not this doc.
4. Recalibrate controller thresholds (IoU bands, ratio steps) from
   those measured rows; repeat on 3–5 references before trusting auto.
5. Then wire generator_side injection in the pool notebook so the
   ratio conditions generation itself, not only post-blend.

## Feathering (2026-12-08)
Uniform scalar pull is superseded as default by feathered
injection: see FEATHER-PIPELINES.md. Local fused feather measured
score 2.669 vs uniform 1.364 on synthetic ground truth; generator
runs emit inject-schedule.json (slush-feather/1).

## Honest limits
- No TRELLIS/Hunyuan weights or 24GB GPU here; generator-side injection
  is wired as a runner contract, unmeasured until the pool GLB returns.
- Local blend can only pull toward draft vertices; it cannot invent
  the back/detail the strong generator adds. Ratio quality claims wait
  for the real pair.
- Controller is rules over measured signals, no learning, no prompt
  understanding, no deciding mind. It governs ratio/decisions and
  holds when ambiguous — that is the "minor" in minor driving
  intelligence, and the seam where LLMBuilder 3.0 later plugs in.
- Not Blender. No release/publish in this step.
