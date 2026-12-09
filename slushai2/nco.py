"""Canonical NCO instant dense topology -- one path, two engines.

Reconciles the two dense stages built 2026-12-09 (see NCO-DENSE.md):

  * ``nco_topology.py`` -- residual-adaptive engine for the coarse CPU
    human mesh: per-triangle residual/retention, pinch-edge repair,
    conforming adaptive Loop/midpoint subdivision, retention-weighted
    Taubin smoothing, projection back to the parent coarse surface.
  * ``nco_dense.py`` -- uniform-Loop engine for an already-smooth
    learned guide (TripoSR / strong generator): closed-form Loop
    levels (exact 4x face counts), smooth limit surface.

They are complementary, not duplicates, so both stay -- as engines
behind this one canonical entry point, which applies the *same*
accounting to either:

  1. repair pinch edges, coarse checks (watertight/one-shell/Euler);
  2. residual + retention on the coarse mesh, partitioned into
     exactly 5,120 ownership groups x 4 modular witnesses = 20,480,
     closure R=0 / INV=0 (accounting identity, not a geometry
     certificate -- the scope doc's own caveat);
  3. densify with the selected engine to the tier target;
  4. final checks + NCO P97 vertex addressing (291 doors x 7,021
     lanes, ``(door*37+lane*13) mod 97``, unique exact decode);
  5. OBJ/STL export, turntable GIF, panel, report.json.

Mode selection: ``adaptive`` for voxel/CPU coarse meshes (stair-steps,
pinch edges, needs Taubin + projection, lands on the target);
``guide`` for smooth learned guides (uniform Loop limit surface,
lands log-closest to the target in exact 4x steps, so it can
undershoot by up to ~2x -- reported, not hidden). ``auto`` resolves
to ``adaptive``: it is the safe engine for an unknown mesh (repair +
projection + exact target); declare ``guide`` explicitly when the
input is a smooth learned guide and the Loop limit surface is wanted.

Tiers (targets; Printara research tiers in presets.py):
  draft           300,000   (Printara Draft 200-500k)
  print_dense     850,000   CPU-feasible print tier; BELOW Printara
                            Print Ready -- named honestly, not
                            "print_ready"
  print_ready   2,000,000   Printara Print Ready low end
  print_ready_max 5,000,000 Printara Print Ready high end
Adaptive lands >= target; guide lands at the log-closest 4x level.

Honest scope (unchanged from both engines): dense triangles are not
learned detail. Subdivision redistributes the input shape; it creates
no hair/face/cloth/back detail and no texture. Vertex colours are
interpolated, not a 2K/4K/8K PBR pass.

CLI:
  python3 -m slushai2.cli nco MODEL.obj --out DIR [--mode auto|
      adaptive|guide] [--tier print_dense] [--target-triangles N]
  python3 -m slushai2.cli nco MODEL.obj --out DIR --tiers draft,print_dense
      (legacy multi-tier form, adaptive unless --mode given)
  python3 -m slushai2.cpu_pipeline PICTURE --out DIR --nco-topology
  python3 -m slushai2.cli dense GUIDE.obj --out dense.obj
      (legacy file-level alias for guide mode, nco_dense.densify_obj)
"""
import argparse
import json
import os
import sys
import time

import numpy as np

from . import nco_dense, nco_topology as topo
from .mesh import Mesh

TIERS = {
    "draft": 300_000,
    "print_dense": 850_000,
    "print_ready": 2_000_000,
    "print_ready_max": 5_000_000,
}
MODES = ("auto", "adaptive", "guide")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_INPUT = os.path.join(
    ROOT, "proof", "cpu-pipeline-20261209", "model.obj")

HONEST_QUALITY = [
    "Dense triangles are not learned detail: subdivision (+ Taubin/"
    "projection in adaptive mode, Loop limit surface in guide mode) "
    "redistributes the input shape over more triangles. No hair/face/"
    "cloth/back detail is created; the back is exactly as weak as the "
    "input mesh's back.",
    "Not Printara-equal: print_dense (~850k) is below Printara Print "
    "Ready (2-5M tris); print_ready/print_ready_max reach that "
    "triangle range but there is still no texture pass -- vertex "
    "colours are interpolated from the input, not 2K/4K/8K PBR. The "
    "topology contract (dense, watertight, one shell) is what is "
    "delivered here.",
    "Closure R=0 / INV=0 and P97 addressing verify the 5120-group "
    "residual accounting, modular witness encode/decode and vertex "
    "addressing exactly; they are accounting identities by "
    "construction, not a geometry quality certificate.",
    "Guide mode lands log-closest to the tier target in exact 4x Loop "
    "levels and can undershoot by up to ~2x (e.g. 16,032-tri guide -> "
    "1,026,048 at print_ready); adaptive mode lands on/above target. "
    "Actual counts are in tiers.<name>.checks.",
]


def resolve_mode(mode):
    if mode not in MODES:
        raise ValueError(f"unknown NCO mode {mode!r}, choose {MODES}")
    return "adaptive" if mode == "auto" else mode


def run_nco(input_obj=DEFAULT_INPUT, out="nco-out", mode="auto",
            tiers=("print_dense",), targets=None, render=True,
            export_stl=True):
    """Canonical dense stage: OBJ -> OUT/<tier>/model.obj|stl +
    OUT/{report.json,panel.png,turntable.gif}. Returns the report."""
    t_all = time.time()
    engine = resolve_mode(mode)
    os.makedirs(out, exist_ok=True)
    targets = dict(TIERS, **(targets or {}))
    for name in tiers:
        if name not in targets:
            raise ValueError(f"unknown NCO tier {name!r}, "
                             f"choose {sorted(targets)}")

    # 1-2. common pre-stage: repair + residual/5120-20480 closure
    coarse_raw, colours_raw = topo.load_obj_coloured(input_obj)
    coarse, colours, repair_info = topo.repair_nonmanifold(
        coarse_raw, colours_raw)
    coarse_checks = topo.mesh_checks(coarse)
    res = topo.triangle_residuals(coarse)
    closure = topo.ownership_closure(res["residual"], res["centroid"])

    # 3-5. per-tier densify (selected engine) + P97 + export
    tier_reports, tiers_out = {}, []
    for name in tiers:
        target = int(targets[name])
        if engine == "adaptive":
            mesh, cols, info = topo.densify(coarse, colours, target)
            info["engine"] = ("nco_topology.densify (residual-adaptive "
                              "conforming Loop/midpoint + Taubin + "
                              "parent-surface projection)")
        else:
            v, f, c, dense_report = nco_dense.densify(
                coarse.v, coarse.f,
                None if colours is None else colours.copy(),
                target_triangles=target)
            mesh, cols = Mesh(v, f), c
            info = {"target_triangles": target,
                    "engine": ("nco_dense.densify (uniform Loop, "
                               "Warren beta, exact closure residuals)"),
                    "levels": dense_report["levels"],
                    "history": dense_report["history"],
                    "timings_s": {"total": dense_report["seconds"]}}
        checks = topo.mesh_checks(mesh)
        tdir = os.path.join(out, name)
        os.makedirs(tdir, exist_ok=True)
        t_exp = time.time()
        topo.save_obj_fast(
            mesh, cols, os.path.join(tdir, "model.obj"),
            f"Slush canonical NCO dense topology mode={engine} "
            f"tier={name} target={target} "
            f"from {os.path.basename(input_obj)}")
        files = {"model.obj": os.path.getsize(
            os.path.join(tdir, "model.obj"))}
        if export_stl:
            topo.save_stl_fast(mesh, os.path.join(tdir, "model.stl"))
            files["model.stl"] = os.path.getsize(
                os.path.join(tdir, "model.stl"))
        info["export_seconds"] = round(time.time() - t_exp, 3)
        info["files_bytes"] = files
        info["actual_over_target"] = round(
            checks["triangles"] / target, 4) if target else None
        info["volume_ratio_vs_coarse"] = (
            checks["signed_volume"] / coarse_checks["signed_volume"]
            if coarse_checks["signed_volume"] else None)
        info["checks"] = checks
        info["p97"] = nco_dense.p97_addresses(len(mesh.v))
        tier_reports[name] = info
        tiers_out.append((name, mesh, cols))
        print(f"[nco:{engine}] {name}: {checks['triangles']:,} tris "
              f"(target {target:,}), watertight={checks['watertight']} "
              f"one_shell={checks['one_shell']} "
              f"in {info['timings_s']['total']}s",
              file=sys.stderr, flush=True)

    outputs = {}
    if render and tiers_out:
        name, mesh, cols = tiers_out[-1]
        n_frames = topo.save_turntable(
            mesh, cols, os.path.join(out, "turntable.gif"))
        caption = [
            f"canonical NCO mode={engine}  input "
            f"{os.path.basename(input_obj)}: "
            f"{coarse_checks['triangles']:,} tris -> "
            + ", ".join(f"{n} {len(m.f):,} tris" for n, m, _ in tiers_out),
            f"closure R={closure['R_unexplained_residual']} "
            f"INV={closure['INV_inverse_failures']}  ownership "
            f"{closure['ownership_triangles']} / witnesses "
            f"{closure['witnesses_total']}  P97 lanes "
            f"{tier_reports[name]['p97']['rune_lane_min']}-"
            f"{tier_reports[name]['p97']['rune_lane_max']}  CPU only",
            "dense tris != learned detail: subdivision of the input "
            "shape, vertex colours only, no texture pass",
        ]
        topo.save_panel(coarse, colours, tiers_out,
                        os.path.join(out, "panel.png"), caption)
        outputs = {"turntable.gif": {"frames": n_frames, "tier": name},
                   "panel.png": {}}
        for fn in outputs:
            outputs[fn]["bytes"] = os.path.getsize(os.path.join(out, fn))

    report = {
        "schema": "slush-nco-canonical/1",
        "canonical": "slushai2/nco.py -- one path, two engines "
                     "(NCO-DENSE.md)",
        "mode_requested": mode,
        "mode": engine,
        "engine_module": ("slushai2/nco_topology.py" if engine == "adaptive"
                          else "slushai2/nco_dense.py"),
        "input": os.path.abspath(input_obj),
        "grounding": {
            "nco": "nco-finish-scope-2026-11-19.md Piece 1/2: residual "
                   "formula + retention 1/(1+r), 5120 ownership / "
                   "20480 quad witnesses, R=0 INV=0, modular lanes "
                   "MOD=4294967291 LANE_A=[419,3467,7021,97]; P97 "
                   "291x7021 addressing (door*37+lane*13) mod 97",
            "printara": "printara-pipeline-research-2026-12-06.md: "
                        "dense watertight one-shell, Draft 200-500k / "
                        "Print Ready 2-5M tris, texture separate pass",
        },
        "coarse": {"checks_before_repair": topo.mesh_checks(coarse_raw),
                   "repair": repair_info,
                   "checks": coarse_checks,
                   "residual": topo._summary(res["residual"]),
                   "retention": topo._summary(res["retention"]),
                   "residual_components_mean": {
                       k: float(res[k].mean()) for k in
                       ("area_dev", "centroid_dev", "normal_dev",
                        "pressure_dev")}},
        "closure_5120_20480": closure,
        "tiers": tier_reports,
        "outputs": outputs,
        "timings_s": {"total": round(time.time() - t_all, 3)},
        "gpu": "none, CPU only",
        "honest_quality": HONEST_QUALITY,
    }
    with open(os.path.join(out, "report.json"), "w") as fh:
        json.dump(report, fh, indent=2)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="slush-nco",
        description="Canonical NCO instant dense topology: "
                    "5120/20480 residual closure + P97 addressing, "
                    "adaptive (CPU mesh) or guide (uniform Loop) "
                    "engine. See NCO-DENSE.md.")
    ap.add_argument("input", nargs="?", default=DEFAULT_INPUT,
                    help="input OBJ (default proof cpu-pipeline model)")
    ap.add_argument("--out", default="nco-out")
    ap.add_argument("--mode", default="auto", choices=list(MODES),
                    help="auto/adaptive = residual-adaptive engine "
                         "(CPU/voxel mesh); guide = uniform Loop+P97 "
                         "engine (smooth learned guide)")
    ap.add_argument("--tier", default=None, choices=sorted(TIERS),
                    help="single tier (default print_dense)")
    ap.add_argument("--tiers", default=None,
                    help="legacy comma list of tiers, e.g. "
                         "draft,print_dense")
    ap.add_argument("--target-triangles", type=int,
                    help="override the (single) tier target")
    ap.add_argument("--target", action="append", default=[],
                    metavar="NAME=TRIS",
                    help="legacy per-tier target override")
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--no-stl", action="store_true")
    a = ap.parse_args(argv)
    if a.tier and a.tiers:
        ap.error("--tier and --tiers are mutually exclusive")
    tiers = (tuple(t.strip() for t in a.tiers.split(",") if t.strip())
             if a.tiers else (a.tier or "print_dense",))
    targets = {}
    for item in a.target:
        name, _, val = item.partition("=")
        targets[name.strip()] = int(val)
    if a.target_triangles:
        if len(tiers) != 1:
            ap.error("--target-triangles needs a single --tier")
        targets[tiers[0]] = a.target_triangles
    report = run_nco(a.input, a.out, mode=a.mode, tiers=tiers,
                     targets=targets, render=not a.no_render,
                     export_stl=not a.no_stl)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
