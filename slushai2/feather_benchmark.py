"""Feather benchmark: which injection feather actually earns its keep?

Synthetic ground-truth scenarios, because no real TripoSR-guide /
TRELLIS-strong pair exists locally yet (pool GPU blocked). Each
scenario encodes one known failure of uniform injection; the truth
mesh is known, so methods are scored against truth, not vibes:

A proportion_detail : guide = correct proportions, smooth (draft).
                      strong = wrong proportions + real ripple detail.
                      Ideal: fix proportions, keep ripple.
B wrong_back        : guide back flattened (single-image hallucination),
                      strong = truth. Ideal: trust front, spare back.
C outlier_spike     : strong has a real spike the guide smoothed away.
                      Ideal: do not collapse strong-only structure.
D flat_front        : strong front flattened, guide correct.
                      Ideal: repair front, leave back alone.

Metrics per method x ratio: Chamfer to truth (normalized units),
silhouette IoU vs truth, detail retention (Laplacian energy vs
strong, capped 1), displacement roughness (mean edge gradient of the
displacement field; seam tearing), flipped-face fraction vs strong,
watertight/components. Aggregate score = mean over scenarios/ratios
of (1 - chamfer/0.1 clipped) + IoU + detail - roughness penalty -
flip penalty. Synthetic evidence ranks methods; it does not measure
generator quality. Re-run on the first real guide/strong pair.

    python3 -m slushai2.feather_benchmark [--out feather-benchmark.json]
"""
import argparse, json, time
import numpy as np
from .mesh import Mesh
from .inject import _norm, nearest_guide, silhouette_iou
from .feather import METHODS, feather_blend, laplacian_detail, _edges, _taubin


def icosphere(sub=3):
    t = (1 + np.sqrt(5)) / 2
    v = [(-1, t, 0), (1, t, 0), (-1, -t, 0), (1, -t, 0), (0, -1, t),
         (0, 1, t), (0, -1, -t), (0, 1, -t), (t, 0, -1), (t, 0, 1),
         (-t, 0, -1), (-t, 0, 1)]
    f = [(0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11),
         (1, 5, 9), (5, 11, 4), (11, 10, 2), (10, 7, 6), (7, 1, 8),
         (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9),
         (4, 9, 5), (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1)]
    m = Mesh(v, f)
    for _ in range(sub):
        m = m.subdivide()
        m.v = m.v / np.linalg.norm(m.v, axis=1, keepdims=True)
    return m


def _shape(sub, scale, ripple=0.0, back_bulge=0.0, back_flat=0.0,
           front_flat=0.0, spike=0.0):
    m = icosphere(sub)
    d = m.v.copy()  # unit directions
    r = np.ones(len(d))
    if ripple:
        r = r + ripple * np.sin(9 * np.arctan2(d[:, 1], d[:, 0])) \
            * np.sin(7 * np.arcsin(np.clip(d[:, 2], -1, 1)))
    if back_bulge:
        r = r + back_bulge * np.clip(-d[:, 2], 0, 1) ** 2
    if spike:
        axis = np.array([1.0, 0.25, 0.1]); axis /= np.linalg.norm(axis)
        r = r + spike * np.exp(-((np.arccos(np.clip(d @ axis, -1, 1))) / 0.22) ** 2)
    v = d * r[:, None] * np.array(scale)
    if back_flat:
        v[:, 2] = np.where(v[:, 2] < 0, v[:, 2] * (1 - back_flat), v[:, 2])
    if front_flat:
        v[:, 2] = np.where(v[:, 2] > 0, v[:, 2] * (1 - front_flat), v[:, 2])
    return Mesh(v, m.f)


def scenarios():
    scale = (0.36, 0.5, 0.30)
    truth_a = _shape(3, scale, ripple=0.035)
    yield ("A_proportion_detail",
           _shape(2, scale),                                  # guide
           _shape(3, (0.33, 0.59, 0.27), ripple=0.035),      # strong
           truth_a)
    truth_b = _shape(3, scale, ripple=0.02, back_bulge=0.22)
    yield ("B_wrong_back",
           _shape(2, scale, back_flat=0.55),
           _shape(3, scale, ripple=0.02, back_bulge=0.22),
           truth_b)
    truth_c = _shape(3, scale, ripple=0.02, spike=0.4)
    yield ("C_outlier_spike",
           _shape(2, scale),
           _shape(3, scale, ripple=0.02, spike=0.4),
           truth_c)
    truth_d = _shape(3, scale, ripple=0.02)
    yield ("D_flat_front",
           _shape(2, scale),
           _shape(3, scale, ripple=0.02, front_flat=0.5),
           truth_d)


def _chamfer(a, b):
    an, bn = _norm(a), _norm(b)
    _, d1 = nearest_guide(an, bn)
    _, d2 = nearest_guide(bn, an)
    return float((d1.mean() + d2.mean()) / 2)


def _roughness(strong, out):
    disp = _norm(out) - _norm(strong)
    e = _edges(strong.f)
    return float(np.linalg.norm(disp[e[:, 0]] - disp[e[:, 1]], axis=1).mean())


def _flipped(strong, out):
    def fn(m):
        tri = m.v[m.f]
        n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    return float((np.einsum("ij,ij->i", fn(strong), fn(out)) < 0).mean())


def run_benchmark(ratios=(0.25, 0.5, 0.75), methods=METHODS):
    rows = []
    for name, guide, strong, truth in scenarios():
        s_norm = _norm(strong)
        strong_detail_vec = s_norm - _taubin(s_norm, strong.f)
        strong_detail = np.linalg.norm(strong_detail_vec)
        for method in methods:
            for r in ratios:
                t0 = time.time()
                out, info = feather_blend(guide, strong, r, method,
                                          return_info=True)
                cham = _chamfer(out, truth)
                iou = silhouette_iou(truth, out)
                o_norm = _norm(out)
                detail_vec = o_norm - _taubin(o_norm, out.f)
                detail = float(np.clip(
                    1.0 - np.linalg.norm(detail_vec - strong_detail_vec)
                    / max(strong_detail, 1e-12), 0.0, 1.0))
                rough = _roughness(strong, out)
                flip = _flipped(strong, out)
                score = (max(0.0, 1 - cham / 0.1) + iou + detail
                         - min(rough * 8, 0.5) - flip * 2)
                rows.append({
                    "scenario": name, "method": method, "ratio": r,
                    "chamfer_truth": round(cham, 5),
                    "silhouette_iou_truth": round(iou, 4),
                    "detail_retention": round(float(detail), 4),
                    "displacement_roughness": round(rough, 5),
                    "flipped_faces": round(flip, 4),
                    "watertight": out.watertight(),
                    "components": out.components(),
                    "weight_mean": info["weight_mean"],
                    "seconds": round(time.time() - t0, 3),
                    "score": round(float(score), 4)})
    summary = {}
    for method in methods:
        sel = [x for x in rows if x["method"] == method]
        summary[method] = {
            "mean_score": round(float(np.mean([x["score"] for x in sel])), 4),
            "mean_chamfer_truth": round(float(np.mean(
                [x["chamfer_truth"] for x in sel])), 5),
            "mean_iou_truth": round(float(np.mean(
                [x["silhouette_iou_truth"] for x in sel])), 4),
            "mean_detail_retention": round(float(np.mean(
                [x["detail_retention"] for x in sel])), 4),
            "mean_roughness": round(float(np.mean(
                [x["displacement_roughness"] for x in sel])), 5),
            "max_flipped": max(x["flipped_faces"] for x in sel),
            "all_watertight": all(x["watertight"] and x["components"] == 1
                                  for x in sel),
            "mean_seconds": round(float(np.mean([x["seconds"] for x in sel])), 3)}
    ranking = sorted(summary, key=lambda m: -summary[m]["mean_score"])
    return {"ratios": list(ratios), "ranking": ranking,
            "summary": summary, "rows": rows,
            "note": "synthetic ground truth; ranks feather methods, "
                    "does not measure generator quality"}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="feather_benchmark")
    ap.add_argument("--out", default="feather-benchmark.json")
    a = ap.parse_args(argv)
    result = run_benchmark()
    json.dump(result, open(a.out, "w"), indent=2)
    for m in result["ranking"]:
        s = result["summary"][m]
        print(f"{m:10s} score={s['mean_score']:.4f} "
              f"chamfer={s['mean_chamfer_truth']:.5f} iou={s['mean_iou_truth']:.4f} "
              f"detail={s['mean_detail_retention']:.4f} rough={s['mean_roughness']:.5f} "
              f"flip_max={s['max_flipped']:.4f} watertight={s['all_watertight']}")
    print("wrote", a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
