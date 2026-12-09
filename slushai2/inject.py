"""TripoSR inject ratio: the draft is injected as a guide into the strong
generator path at a tunable ratio instead of being discarded.

ratio r in [0,1] = how strongly the TripoSR guide constrains shape.
  r=0  strong generator reconstructs freely (full back/detail/texture).
  r=1  output collapses onto the TripoSR draft shape (guide only).
In between, silhouette/depth from the draft guides while the strong
generator supplies the reconstruction the draft cannot.

Two modes, same ratio meaning:
- generator_side: ratio + guide mesh are passed to the GPU runner
  (TRELLIS.2 primary via Colab/Kaggle pool, Hunyuan license-gated) as
  conditioning strength. This is the real injection once a runner exists.
- local_blend: honest local proxy used for measuring/sweeping today —
  each strong vertex is pulled toward its nearest guide vertex by r.
  It measures what a ratio does to shape agreement; it is NOT generator
  quality and makes no GPU claim.
"""
import time
import numpy as np
from .mesh import Mesh, stats

def _norm(m):
    """Uniform-scale normalize (aspect preserved, centred in unit cube).
    Per-axis normalization would erase the guide's proportions — the very
    shape being injected."""
    lo, hi = m.bounds(); span = max(float((hi - lo).max()), 1e-9)
    return (m.v - (lo + hi) / 2) / span + 0.5

def nearest_guide(strong_v, guide_v, chunk=2048):
    """Index + distance of nearest guide vertex for each strong vertex."""
    idx = np.empty(len(strong_v), int); dist = np.empty(len(strong_v))
    for i in range(0, len(strong_v), chunk):
        d = ((strong_v[i:i+chunk, None, :] - guide_v[None]) ** 2).sum(-1)
        idx[i:i+chunk] = d.argmin(1); dist[i:i+chunk] = np.sqrt(d.min(1))
    return idx, dist

def blend(guide, strong, ratio, method="uniform"):
    """Local inject proxy: pull strong vertices toward guide by ratio.
    Both meshes normalized to unit bbox first; result in strong's frame.
    method="uniform" is the original scalar pull; any feather method
    (feather.METHODS) delegates to feather.feather_blend."""
    if not 0.0 <= ratio <= 1.0: raise ValueError("inject ratio must be in [0,1]")
    if method != "uniform":
        from .feather import feather_blend
        return feather_blend(guide, strong, ratio, method)
    if ratio == 0.0: return Mesh(strong.v.copy(), strong.f.copy())
    g, s = _norm(guide), _norm(strong)
    idx, _ = nearest_guide(s, g)
    mixed = (1 - ratio) * s + ratio * g[idx]
    lo, hi = strong.bounds(); span = max(float((hi - lo).max()), 1e-9)
    return Mesh((lo + hi) / 2 + (mixed - 0.5) * span, strong.f.copy())

def silhouette(m, grid=48):
    """Orthographic front occupancy grid, triangles rasterized (filled).
    Face-strided above 20k triangles so big generator meshes stay fast."""
    pts = _norm(m)[:, :2] * grid
    cells = np.zeros((grid, grid), bool)
    faces = m.f[::max(1, len(m.f) // 20000)]
    for tri in faces:
        p = pts[tri]
        lo = np.clip(np.floor(p.min(0)).astype(int), 0, grid - 1)
        hi = np.clip(np.ceil(p.max(0)).astype(int), 0, grid - 1)
        ys, xs = np.mgrid[lo[1]:hi[1] + 1, lo[0]:hi[0] + 1]
        area = (p[1][0] - p[0][0]) * (p[2][1] - p[0][1]) - \
               (p[1][1] - p[0][1]) * (p[2][0] - p[0][0])
        if abs(area) < 1e-9: continue
        def cross(a, b):  # (a-P) x (b-P) over the cell grid
            return (a[0] - xs) * (b[1] - ys) - (a[1] - ys) * (b[0] - xs)
        w0 = cross(p[1], p[2]) / area
        w1 = cross(p[2], p[0]) / area
        w2 = cross(p[0], p[1]) / area
        inside = (w0 >= -1e-9) & (w1 >= -1e-9) & (w2 >= -1e-9)
        cells[lo[1]:hi[1] + 1, lo[0]:hi[0] + 1] |= inside
    return cells

def silhouette_iou(a, b):
    sa, sb = silhouette(a), silhouette(b)
    union = (sa | sb).sum()
    return float((sa & sb).sum() / union) if union else 0.0

def depth_agreement(guide, other):
    """1 - mean normalized |z - nearest guide z|; 1 = depths agree."""
    g, o = _norm(guide), _norm(other)
    idx, _ = nearest_guide(o, g)
    return float(max(0.0, 1.0 - np.abs(o[:, 2] - g[idx, 2]).mean()))

def sweep(guide, strong, ratios=(0.0, 0.25, 0.5, 0.75, 1.0), methods=("uniform",)):
    """Measure what each inject ratio does. Rows are the evidence the
    controller thresholds get calibrated from once a real TRELLIS GLB
    (strong) and TripoSR draft (guide) pair exists."""
    rows = []
    for method in methods:
     for r in ratios:
        t0 = time.time(); m = blend(guide, strong, r, method); dt = time.time() - t0
        s_n, m_n = _norm(strong), _norm(m)
        rows.append({
            "method": method, "ratio": r, "triangles": m.triangles, "watertight": m.watertight(),
            "components": m.components(),
            "silhouette_iou_vs_guide": round(silhouette_iou(guide, m), 4),
            "silhouette_iou_vs_strong": round(silhouette_iou(strong, m), 4),
            "depth_agreement_vs_guide": round(depth_agreement(guide, m), 4),
            "mean_displacement_from_strong": round(float(np.linalg.norm(m_n - s_n, axis=1).mean()), 4),
            "seconds": round(dt, 4),
        })
    return {"guide": stats(guide), "strong": stats(strong),
            "guide_strong_silhouette_iou": round(silhouette_iou(guide, strong), 4),
            "rows": rows}
