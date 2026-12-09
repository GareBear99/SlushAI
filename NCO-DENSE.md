# NCO instant dense topology — canonical path (2026-12-09 reconcile)

One stage, one CLI, two engines. `slushai2/nco.py` is the canonical
entry point; the two dense modules built earlier the same day are
kept because they are complementary, not duplicates — each now runs
behind the canonical wrapper, which applies the *same* accounting to
either engine (previously each computed only half of it).

```
input OBJ
  -> pinch-edge repair + coarse checks (watertight / one-shell / Euler)
  -> residual + retention, 5,120 ownership groups x 4 modular
     witnesses = 20,480, closure R=0 / INV=0     [both modes]
  -> densify:  adaptive engine  OR  guide engine
  -> final checks + P97 vertex addressing        [both modes]
  -> <tier>/model.obj + model.stl, panel.png, turntable.gif,
     report.json (schema slush-nco-canonical/1)
```

## Engines — when each is the right one

| | `adaptive` (`nco_topology.py`) | `guide` (`nco_dense.py`) |
|---|---|---|
| Input | coarse CPU/voxel mesh (stair-steps, pinch edges) | already-smooth learned guide (TripoSR, strong generator) |
| Geometry | conforming adaptive Loop/midpoint subdivision (high-residual tris split first, no T-junction cracks) + retention-weighted Taubin + projection back to parent coarse surface | uniform Loop subdivision (Warren beta), smooth limit surface of the guide |
| Residual role | drives marking, smoothing weights, projection strength | computed + closed (5120/20480) but does not steer subdivision |
| Landing | on/above tier target | log-closest exact 4x level — can undershoot ~2x (16,032-tri guide → 1,026,048 at print_ready) |
| Repair | pinch-edge vertex-fan splitting | via canonical pre-stage (same repair) |

`--mode auto` (default) resolves to **adaptive**: it is the safe
engine for an unknown mesh. Declare `--mode guide` explicitly for a
smooth learned guide when the Loop limit surface is wanted.

## Accounting (both modes, every run)

- Residual `r = 0.32*min(area_dev,4) + 0.32*min(centroid_dev,4)
  + 0.22*normal_dev + 0.14*min(pressure_dev,1)`, retention `1/(1+r)`
  (nco-finish-scope-2026-11-19.md Piece 1/2).
- Coarse triangles partitioned (Morton order) into exactly 5,120
  ownership groups, 4 modular witness lanes each
  (`MOD=4294967291`, `LANE_A=[419,3467,7021,97]`), 20,480 witnesses,
  closure **R=0 / INV=0**.
- P97 addressing of every dense vertex: 291 doors × 7,021 lanes
  (2,043,111 addresses), `p97=(door*37+lane*13) mod 97`, unique,
  exact decode, 97 deterministic work lanes.
- Both are accounting identities by construction. They verify the
  residual/address bookkeeping exactly; they do **not** certify
  geometric quality. Stated in every report's `honest_quality`.

## Tiers

| tier | target tris | note |
|---|---:|---|
| `draft` | 300,000 | Printara Draft range (200–500k); aligned with `presets.py` |
| `print_dense` | 850,000 | CPU-feasible print tier — **below** Printara Print Ready, named honestly |
| `print_ready` | 2,000,000 | Printara Print Ready low end |
| `print_ready_max` | 5,000,000 | Printara Print Ready high end |

Legacy note: `nco_topology.py`'s own CLI/report keeps its original
tier table (draft=220k, print_dense=850k, schema
`slush-nco-topology/1`) for the existing proof; canonical draft is
300k. `cli dense` / `guide --dense-preset` remain as file-level
guide-mode aliases (`nco_dense.densify_obj`).

## CLI

```
python3 -m slushai2.cli nco MODEL.obj --out DIR
    [--mode auto|adaptive|guide] [--tier print_dense]
    [--target-triangles N] [--no-render] [--no-stl]
python3 -m slushai2.cli nco MODEL.obj --out DIR --tiers draft,print_dense
    # legacy multi-tier form (adaptive unless --mode given)
python3 -m slushai2.cli cpu picture.png --out out --nco-topology
    [--nco-mode adaptive] [--nco-tiers print_dense]   # -> out/nco/
python3 -m slushai2.cli guide ref.png --out guide.obj --dense-preset print_ready
python3 tests/test_nco_canonical.py   # both modes, both accountings
python3 tests/test_nco_topology.py    # adaptive engine
python3 tests/test_nco_dense.py       # guide engine
```

## Proofs

- Adaptive / final chain: `proof/final-20261209/` — correct-human
  front → SlushView-Human-96 views → CPU mesh → fused feather
  (TripoSR mc192 guide) → canonical NCO `print_dense`
  854,504 tris, watertight one-shell, R=0/INV=0, P97 0 collisions
  (`FINAL-REPORT.md`, `final-panel.png`, `final-turntable.gif`).
  Reproduce: `python3 make_final_proof.py`.
- Guide engine: `proof/triposr-guide/` — TripoSR mc192 guide
  16,032 tris → uniform Loop+P97 1,026,048 tris at print_ready
  target in 3.4s (TRIPOSR-GUIDE.md).
- Adaptive engine standalone: `proof/nco-topology-20261209/`
  (legacy report; 46,032 → 223,104 draft / 854,516 print_dense).

## Honest Printara gap

Dense triangles are not learned detail: subdivision redistributes
the input shape, creates no hair/face/cloth/back detail, and vertex
colours interpolated from the input are not Printara's separate
2K/4K/8K PBR texture pass. `print_dense` (850k) is below Printara
Print Ready (2–5M); the canonical `print_ready` tiers reach that
triangle range (adaptive lands on target, guide undershoots in 4x
steps) but triangle count alone does not close the generator +
texture gap. What this stage delivers is the topology contract —
dense, watertight, one shell, exact closure/addressing — in CPU
time, ready for a real texture pass and print repair.
