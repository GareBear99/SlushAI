# TripoSR CPU guide -> NCO instant dense topology

Gary, 2026-12-09: wire the TripoSR CPU guide path locally; guide feeds
the NCO dense topology stage downstream, Printara quality tiers.

## Chain

```
picture -> triposr_guide.prepare_input (subject on 0.5 grey, fg 0.85)
        -> triposr_worker (venv torch CPU, skimage marching cubes)
        -> guide OBJ (Y-up, vertex colours)          [inject-ratio guide]
        -> nco_dense.densify (Loop + P97 + closure)  [dense topology]
        -> dense OBJ + STL at preset tier            [Printara-class]
```

Use:

```
python3 -m slushai2.cli guide-status
python3 -m slushai2.cli guide ref.png --out guide.obj --mc-resolution 192
python3 -m slushai2.cli guide ref.png --out guide.obj --dense-preset print_ready
python3 -m slushai2.cli dense guide.obj --out dense.obj --preset print_ready
python3 -m slushai2.cli run ref.png --out out --guide guide.obj --inject-ratio auto
```

`generators.TripoSR` (triposr-draft) now resolves to this local CPU path
automatically; `SLUSHAI_TRIPOSR_CMD` still overrides. `pipeline.run`'s
remesh step is the NCO dense stage. Env overrides:
`SLUSHAI_TRIPOSR_PYTHON`, `SLUSHAI_TRIPOSR_VENDOR`,
`SLUSHAI_TRIPOSR_WEIGHTS`, `SLUSHAI_TRIPOSR_MC`.

## What was actually here (checked, not assumed)

- Weights: `~/.cache/huggingface/hub/models--stabilityai--TripoSR`
  snapshot `5b521936…`, model.ckpt 1,677,246,742 B + config.yaml. DINO
  tokenizer needs only its cached config.json (weights are in the ckpt).
- Code: `~/workspace/slushai-repo-check/vendors/TripoSR` (tsr package).
- Venv: `~/workspace/slushai-sculpt/triposr-venv`, torch 2.15.0+cpu,
  transformers 5.25.1, trimesh, skimage, einops, omegaconf present.
- Missing: torchmcubes (git build failed 2026-12-03; its CPU build was
  the Mac extraction stall), mcubes, xatlas, usable rembg/onnxruntime.
  None of those block the guide: marching cubes runs through a
  torchmcubes-compatible stub over `skimage.measure.marching_cubes`
  (Lewiner) injected by the worker — vendor files untouched; input
  background is prepared by saturation/darkness mask (separates subject
  from neutral wall+floor, where corner-colour cleanup eats the floor);
  vertex colours instead of texture bake.
- transformers 5 renamed the ViT encoder keys vs the 4.35-era
  checkpoint: the worker remaps exactly 192 keys
  (`encoder.layer.N.attention.attention.query` ->
  `layers.N.attention.q_proj`, etc.) and loads strict — no weight values
  altered. Worker runs `HF_HUB_OFFLINE=1`: cached weights only.
- TripoSR exports +X-up (head at +X, measured extents 0.96x0.31x0.18);
  the worker rotates to SlushAI Y-up, front +Z (verified on panel).

## Measured: correct human front

Input `~/workspace/anime-eevee-preset/droid-texture-human/human-droid-mtoon.png`
(640x360). Prepared subject bbox [270,32,370,351], 136x435 px in canvas.
Proof in `proof/triposr-guide/`.

| run | wall (VM CPU, shared) | load | inference | extract | verts | tris | watertight |
|---|---|---|---|---|---|---|---|
| mc128 | 362 s | 89 s | 120 s | 112 s | 3,427 | 6,850 | yes, 1 comp |
| mc192 | 540 s | 82 s | 185 s | 227 s | 8,018 | 16,032 | yes, 1 comp |

VM wall time is throttled/shared-CPU time (user time ~half of wall);
the Mac proof figure is 66 s. Guide extents (mc192, Y-up)
0.305 x 0.955 x 0.174, volume 0.0102, front silhouette IoU vs prepared
input mask **0.864**. Silhouette/proportions are guide-grade good:
arms and legs separate, hair mass present. Vertex colours are not:
TripoSR hallucinates a white top/hair, pink shorts and grey stockings
over the pale subject — colour/detail must come from the strong
generator + inject, exactly as INJECT-RATIO.md designs.

## NCO instant dense topology — guide engine (`slushai2/nco_dense.py`)

Canonical path is `slushai2/nco.py` (`cli nco --mode guide`,
`NCO-DENSE.md`), which adds the 5120/20480 residual closure to this
engine; `cli dense` / `--dense-preset` below remain supported aliases.

Closed-form densification to the Printara preset tiers — one vectorized
pass per level, exact counts known upfront, seconds on CPU:

- Geometry: Loop subdivision (Warren beta), smooth limit surface,
  vertex colours on the same weights. Levels chosen log-closest to the
  preset target: from the 16,032-tri guide, draft (300k) = L2 256,512;
  print_ready (2M) = L3 1,026,048; print_ready_max (5M) = L4 4,104,192.
- NCO P97 addressing: every dense vertex addressed in the
  291-door x 7,021-lane space (2,043,111), `p97=(door*37+lane*13) mod 97`
  — unique, exact decode, 97 deterministic work lanes.
- Closure residuals required exactly 0 every level (R=0 discipline):
  F'-4F, V'-(V+E), Euler delta, manifold residual. Nonzero raises.

Measured on the mc192 guide, print_ready: **16,032 -> 1,026,048 tris /
513,026 verts in 3.4 s** (18.5 s CLI incl. 49 MB OBJ + 51 MB STL write),
watertight, Euler V-E+F=2 at every level, all residuals 0, P97 lanes
5,288-5,290 per rune, 74 doors used, 0 collisions.
Panel: `proof/triposr-guide/guide-mc192-dense-panel.png`.

Honest scope: dense topology is not dense detail (Printara's 5M is the
same kind of remesh). This stage makes the guide/strong shape
print-dense, smooth, watertight, one shell, instantly. Detail, back
side and true colour still come from the strong generator conditioned
by this guide at the inject ratio.

## Tests

`tests/test_triposr_guide.py` (probe/blockers, studio-floor prep,
render), `tests/test_nco_dense.py` (closure residuals, tier levels,
P97 addressing), `tests/test_pipeline.py` (dense stage in pipeline).
