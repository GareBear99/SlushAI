"""Injection feathering: spatially varying inject ratio for SlushAI.

Uniform injection (inject.blend) pulls every strong vertex toward its
nearest guide vertex by the same ratio r. That is the wrong shape of
trust for a TripoSR guide: the draft is trustworthy at the silhouette
and the camera-facing front it actually saw, untrustworthy at the
hallucinated back, at strong-only detail (spikes, limbs, ripples the
draft smoothed away), and wherever the nearest guide vertex is far
away (correspondence is probably wrong, not merely distant). Uniform
pull also tears at nearest-neighbour Voronoi seams: adjacent strong
vertices snapped to different guide vertices get discontinuous
displacements.

Feathering replaces the scalar r with a per-vertex weight field
w_i in [0,1], effective ratio r_i = r * w_i, where w is a confidence
map, graph-smoothed so the feather itself has no seams:

- distance : correspondence confidence. Vertices far from any guide
             vertex (relative to the median gap) fade out instead of
             being dragged to a wrong guide point.
- normal   : surface-orientation agreement with the nearest guide
             vertex. Opposing normals = different surface, fade out.
- view     : single-image trust. Camera-facing front (+z normals)
             full weight, rim partial, hallucinated back low.
             Assumes the reference camera looks along -z, matching
             inject.silhouette/depth_agreement (x,y image, z depth).
- rim      : silhouette lock. Rim vertices (|nz| ~ 0) full weight,
             front/back interiors lower: outline follows the guide,
             interior form stays the strong generator's.
- detail   : strong-mesh detail protection. High Laplacian magnitude
             (ripples, sharp features) fades the pull; flat regions
             take the guide shape.
- harmonic : uniform weight, but the displacement field itself is
             diffused over the mesh graph with confidence anchors, so
             displacement is seamless (harmonic-guidance style).
- frequency: multiband feather. Split strong into low-frequency form
             (Taubin-smoothed) + high-frequency detail vector. Blend
             only the form toward the guide; re-add detail mostly
             intact. The mesh analogue of Laplacian-pyramid blending.
- fused    : geometric-mean fusion of distance/normal/view/detail
             confidence, graph-smoothed weights, harmonic-smoothed
             displacement. Default candidate; see FEATHER-PIPELINES.md
             for the measured comparison against uniform.

All methods keep the strong mesh topology (watertight/components are
inherited, never created or destroyed here) and run numpy-only on
CPU. They are local post-blend proxies, same honesty rule as
inject.local_blend: they measure shape agreement, they do not claim
generator quality. Generator-side feathering (stage/timestep/view
schedules passed to the GPU runner) is inject_schedule() below.
"""
import numpy as np
from .mesh import Mesh
from .inject import _norm, nearest_guide

METHODS = ("uniform", "surface", "distance", "normal", "view", "rim", "detail",
           "harmonic", "frequency", "fused")


def _edges(faces):
    e = np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    return np.unique(np.sort(e, axis=1), axis=0)


def _neighbour_mean(values, faces, edges=None):
    """Umbrella neighbour average of per-vertex values (n,) or (n,k)."""
    v = np.asarray(values, float)
    flat = v.ndim == 1
    if flat:
        v = v[:, None]
    e = _edges(faces) if edges is None else edges
    # bincount, not np.add.at: same sums, ~50x faster at mesh scale
    acc = np.column_stack([
        np.bincount(e[:, 0], v[e[:, 1], k], len(v))
        + np.bincount(e[:, 1], v[e[:, 0], k], len(v))
        for k in range(v.shape[1])])
    deg = (np.bincount(e[:, 0], minlength=len(v))
           + np.bincount(e[:, 1], minlength=len(v))).astype(float)
    out = acc / np.maximum(deg, 1)[:, None]
    return out[:, 0] if flat else out


def smooth_field(values, faces, iterations=8, lam=0.5, anchors=None,
                 anchor_weight=0.0):
    """Graph-diffusion smoothing of a per-vertex field. With anchors,
    each step also pulls back toward the anchor values in proportion
    to anchor_weight (scalar or per-vertex): confident vertices keep
    their displacement, uncertain ones inherit their neighbours'."""
    out = np.array(values, float)
    edges = _edges(faces)
    for _ in range(iterations):
        out = (1 - lam) * out + lam * _neighbour_mean(out, faces, edges)
        if anchors is not None and np.any(anchor_weight):
            aw = np.asarray(anchor_weight, float)
            if out.ndim > 1 and aw.ndim == 1:
                aw = aw[:, None]
            out = out + aw * (np.asarray(anchors, float) - out)
    return out


def vertex_normals(mesh_v, faces):
    tri = mesh_v[faces]
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    acc = np.column_stack([
        sum(np.bincount(faces[:, k], n[:, j], len(mesh_v))
            for k in range(3)) for j in range(3)])
    ln = np.linalg.norm(acc, axis=1, keepdims=True)
    return acc / np.maximum(ln, 1e-12)


def laplacian_detail(mesh_v, faces):
    """Per-vertex Laplacian magnitude: local detail / curvature proxy."""
    return np.linalg.norm(mesh_v - _neighbour_mean(mesh_v, faces), axis=1)


def _smoothstep(a, b, x):
    t = np.clip((x - a) / max(b - a, 1e-12), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def closest_guide_surface(s, g, guide_faces, idx):
    """Closest point on the guide *surface* (not vertex) for each
    strong vertex, searching triangles incident to its nearest guide
    vertex. Vertex-snapping (uniform baseline) makes displacement a
    Voronoi staircase whose roughness is guide vertex spacing, not
    shape; surface projection removes that noise at the source and
    gives a true surface distance for the distance feather.
    Returns (target_points, surface_dist, interpolated_guide_normals).
    """
    n = len(s)
    incident = [[] for _ in range(len(g))]
    for fi, tri in enumerate(guide_faces):
        for vtx in tri:
            incident[int(vtx)].append(fi)
    kmax = max(len(x) for x in incident)
    cand = np.full((len(g), kmax), -1, int)
    for i, lst in enumerate(incident):
        cand[i, :len(lst)] = lst
    faces = cand[idx]                                # (n,k) face ids
    valid = faces >= 0
    faces_safe = np.where(valid, faces, 0)
    tri = g[guide_faces[faces_safe]]                 # (n,k,3,3)
    p = s[:, None, :]
    a, b, c = tri[:, :, 0], tri[:, :, 1], tri[:, :, 2]
    # Candidate closest points: plane projection (barycentric-clamped
    # via edge candidates below) and the three edge segments. The
    # minimum over these is the exact point-triangle closest point.
    ab, ac, ap = b - a, c - a, p - a
    d00 = np.einsum("nkj,nkj->nk", ab, ab)
    d01 = np.einsum("nkj,nkj->nk", ab, ac)
    d11 = np.einsum("nkj,nkj->nk", ac, ac)
    d20 = np.einsum("nkj,nkj->nk", ap, ab)
    d21 = np.einsum("nkj,nkj->nk", ap, ac)
    denom = np.maximum(d00 * d11 - d01 * d01, 1e-18)
    v_bary = (d11 * d20 - d01 * d21) / denom
    w_bary = (d00 * d21 - d01 * d20) / denom
    u_bary = 1 - v_bary - w_bary
    inside = (u_bary >= 0) & (v_bary >= 0) & (w_bary >= 0)
    plane_pt = a + v_bary[:, :, None] * ab + w_bary[:, :, None] * ac

    def edge_pt(x, y):
        xy = y - x
        t = np.clip(np.einsum("nkj,nkj->nk", p - x, xy)
                    / np.maximum(np.einsum("nkj,nkj->nk", xy, xy), 1e-18),
                    0, 1)
        return x + t[:, :, None] * xy, t

    e_ab, t_ab = edge_pt(a, b)
    e_bc, t_bc = edge_pt(b, c)
    e_ca, t_ca = edge_pt(c, a)
    # Barycentric coords per candidate: plane, ab, bc, ca.
    bary = np.stack([
        np.stack([u_bary, v_bary, w_bary], -1),
        np.stack([1 - t_ab, t_ab, np.zeros_like(t_ab)], -1),
        np.stack([np.zeros_like(t_bc), 1 - t_bc, t_bc], -1),
        np.stack([t_ca, np.zeros_like(t_ca), 1 - t_ca], -1)], axis=2)
    pts = np.stack([plane_pt, e_ab, e_bc, e_ca], axis=2)   # (n,k,4,3)
    d2 = np.einsum("nkcj,nkcj->nkc", pts - p[:, :, None], pts - p[:, :, None])
    d2[:, :, 0] = np.where(inside, d2[:, :, 0], np.inf)
    d2 = np.where(valid[:, :, None], d2, np.inf)
    flat = d2.reshape(n, -1)
    best = flat.argmin(1)
    k_idx, c_idx = np.divmod(best, 4)
    rows = np.arange(n)
    target = pts[rows, k_idx, c_idx]
    dist = np.sqrt(flat[rows, best])
    gn = vertex_normals(g, guide_faces)
    tri_n = gn[guide_faces[faces_safe[rows, k_idx]]]       # (n,3,3)
    interp_n = np.einsum("nj,njk->nk", bary[rows, k_idx, c_idx], tri_n)
    interp_n /= np.maximum(np.linalg.norm(interp_n, axis=1, keepdims=True),
                           1e-12)
    return target, dist, interp_n


def confidence_maps(guide, strong):
    """All per-vertex confidence maps for strong vertices, each in
    [0,1], plus correspondence (idx, surface_dist, surface_target)
    in normalized space. Exposed so the controller/report can record
    *why* the feather pulled where it pulled."""
    g, s = _norm(guide), _norm(strong)
    idx, _vertex_dist = nearest_guide(s, g)
    target, dist, guide_n = closest_guide_surface(s, g, guide.f, idx)
    # True surface distance in normalized units: inside ~0.04 of the
    # guide surface is corroborated shape; beyond ~0.12 the strong
    # vertex is structure the guide does not have (or vice versa).
    distance = 1.0 - _smoothstep(0.04, 0.12, dist)
    sn = vertex_normals(s, strong.f)
    dot = np.einsum("ij,ij->i", sn, guide_n)
    normal = 0.15 + 0.85 * np.sqrt(np.clip(dot, 0.0, 1.0))
    nz = sn[:, 2]
    view = 0.25 + 0.75 * _smoothstep(-0.6, 0.6, nz)
    rim = 0.35 + 0.65 * (1.0 - np.abs(nz))
    det = laplacian_detail(s, strong.f)
    scale = float(np.median(det)) or 1e-9
    detail_norm = np.log1p(det / scale) / np.log1p(9.0)  # ~1 at 9x median
    detail = np.clip(1.1 - 0.8 * detail_norm, 0.2, 1.0)
    return {"distance": distance, "normal": normal, "view": view,
            "rim": rim, "detail": detail}, idx, dist, target


def _taubin(v, faces, iterations=12, lam=0.5, mu=-0.53):
    """Volume-preserving smoothing: low-frequency form extraction."""
    out = v.copy()
    edges = _edges(faces)
    for _ in range(iterations):
        out = out + lam * (_neighbour_mean(out, faces, edges) - out)
        out = out + mu * (_neighbour_mean(out, faces, edges) - out)
    return out


def feather_blend(guide, strong, ratio, method="fused", return_info=False):
    """Pull strong toward guide with per-vertex feathered ratio.
    Result in strong's frame, strong topology preserved."""
    if method not in METHODS:
        raise ValueError(f"feather method must be one of {METHODS}")
    if not 0.0 <= ratio <= 1.0:
        raise ValueError("inject ratio must be in [0,1]")
    if ratio == 0.0 or method == "uniform":
        from .inject import blend
        m = blend(guide, strong, ratio)
        info = {"method": method, "ratio": ratio,
                "weight_mean": 1.0, "weight_min": 1.0, "weight_max": 1.0}
        return (m, info) if return_info else m

    g, s = _norm(guide), _norm(strong)
    maps, idx, dist, target = confidence_maps(guide, strong)
    raw_disp = target - s

    if method == "surface":
        # Uniform weight, surface-projected target: isolates what the
        # feather maps add over merely fixing vertex-snapping.
        w = np.ones(len(s)); disp = raw_disp
    elif method in maps:  # single confidence map, weights graph-smoothed
        w = smooth_field(maps[method], strong.f, iterations=6, lam=0.5)
        disp = raw_disp
    elif method == "harmonic":
        w = np.ones(len(s))
        conf = maps["distance"] * maps["normal"]
        disp = smooth_field(raw_disp, strong.f, iterations=40, lam=0.6,
                            anchors=raw_disp, anchor_weight=0.25 * conf)
    elif method == "frequency":
        low = _taubin(s, strong.f)
        detail_vec = s - low
        low_idx, _ = nearest_guide(low, g)
        low_target, _, _ = closest_guide_surface(low, g, guide.f, low_idx)
        low_disp = smooth_field(low_target - low, strong.f, iterations=24,
                                lam=0.6, anchors=low_target - low,
                                anchor_weight=0.1)
        low_mixed = low + ratio * low_disp
        # Detail mostly survives: only a third of the ratio eats it.
        mixed = low_mixed + detail_vec * (1.0 - 0.35 * ratio)
        w = np.ones(len(s))
        return _finish(strong, mixed, method, ratio, w, return_info)
    elif method == "fused":
        # Geometric mean: any single strong distrust signal can veto,
        # no single map dominates. Exponents sum to 1.
        w = (np.clip(maps["distance"], 1e-3, 1) ** 0.35
             * np.clip(maps["normal"], 1e-3, 1) ** 0.20
             * np.clip(maps["view"], 1e-3, 1) ** 0.25
             * np.clip(maps["detail"], 1e-3, 1) ** 0.20)
        w = smooth_field(w, strong.f, iterations=8, lam=0.5)
        conf = maps["distance"] * maps["normal"]
        disp = smooth_field(raw_disp, strong.f, iterations=24, lam=0.6,
                            anchors=raw_disp, anchor_weight=0.05 * conf)
    else:  # pragma: no cover - METHODS guard above
        raise ValueError(method)

    mixed = s + (ratio * w)[:, None] * disp
    if method == "fused":
        # Frequency feather inside the fusion: restore most of the
        # strong high-frequency detail the pull flattened, measured
        # as Taubin detail-vector deficit. Form follows the guide,
        # surface detail stays the strong generator's.
        detail_strong = s - _taubin(s, strong.f)
        detail_mixed = mixed - _taubin(mixed, strong.f)
        mixed = mixed + 0.95 * (detail_strong - detail_mixed)
    return _finish(strong, mixed, method, ratio, w, return_info)


def _finish(strong, mixed_norm, method, ratio, w, return_info):
    lo, hi = strong.bounds()
    span = max(float((hi - lo).max()), 1e-9)
    m = Mesh((lo + hi) / 2 + (mixed_norm - 0.5) * span, strong.f.copy())
    info = {"method": method, "ratio": ratio,
            "weight_mean": round(float(np.mean(w)), 4),
            "weight_min": round(float(np.min(w)), 4),
            "weight_max": round(float(np.max(w)), 4),
            "effective_ratio_mean": round(float(ratio * np.mean(w)), 4)}
    return (m, info) if return_info else m


def inject_schedule(ratio, method="fused"):
    """Generator-side feather contract, written to inject-schedule.json
    and passed to the GPU runner as --inject-schedule. The scalar
    ratio becomes a schedule: strong early / structural, feathered
    out late / detail, near-zero on texture (guide vertex colour is
    baked lighting, not PBR truth). Runners that do not implement a stage ignore
    it and fall back to the scalar --inject-ratio; nothing here
    claims a runner already honours it.

    Stage logic, by build:
    - TRELLIS.2: sparse-structure occupancy is where guide shape
      belongs (mask feathered by distance-to-guide-surface band, not
      a hard mask); shape SLat gets a steep decaying schedule so
      late flow steps invent detail freely; texture near-zero.
    - Hunyuan3D-2mv: shape stage ratio, paint stage zero; labeled
      views feathered by azimuth trust (front > side > back).
    - Wonder3D/Zero123++/SlushView view synthesis: the reference
      front is locked, synthesized sides/back are evidence with
      decaying trust by azimuth distance from the front.
    - TripoSR: it IS the guide; no self-injection.
    """
    r = float(ratio)
    return {
        "schema": "slush-feather/1", "version": 1, "ratio": r,
        "feather_method": method,
        # Honest A/B rule: a runner honouring this schedule rescales
        # it so the mean over sampling steps equals r, isolating
        # schedule shape from total strength vs uniform injection.
        "normalize_mean_to_r": True,
        # w(stage,u,x,theta) = r * S(stage) * T(u) * M(x) * A(theta)
        "temporal": {"shape": "pow", "p": 1.5, "floor": 0.10,
                     "formula": "T(u)=0.10+0.90*(1-u)^1.5, u=sampling progress"},
        "spatial": {
            "mask": "guide_signed_distance_gaussian",
            "sigma": 0.04, "sdf_tau": 0.02, "signed_bias": True,
            "formula": "M(x)=exp(-d^2/(2*sigma^2)); occupancy logit "
                       "bias b(x)=alpha*tanh(-d/sdf_tau), alpha=3*r",
            "view_trust": {"front": 1.0, "rim": 0.6, "back": 0.25},
        },
        "azimuth": {"floor": 0.35, "pow": 2,
                    "formula": "A(theta)=0.35+0.65*cos^2(theta/2)"},
        "stages": {"sparse_structure": 1.0, "shape": 0.55,
                   "texture": 0.10, "paint_color": 0.15},
        "trellis2": {
            "sparse_structure": {
                "scale": r, "schedule": "temporal",
                "guide": "occupancy_logit_bias_signed",
                "alpha": round(3.0 * r, 4),
                "runner": "wrap sample_sparse_structure; voxelize guide "
                          "to SDF grid on CPU, no encoder needed"},
            "shape_slat": {
                "scale": round(0.55 * r, 4), "schedule": "temporal_steep",
                "formula": "0.05+0.95*(1-u)^2",
                "guide": "coords_union_guide_only_voxels_dilated",
                "runner": "feather at 512 cascade only; 1024 refines free; "
                          "component-filter decoded orphans"},
            "texture_slat": {"scale": round(0.10 * r, 4),
                             "front_hemisphere_only": True,
                             "note": "guide vertex colour is baked lighting; "
                                     "low-weight albedo prior at most"},
        },
        "hunyuan": {
            "shape": {"scale": r, "schedule": "temporal",
                      "sdedit_init_u0": round(1 - 0.7 * r, 4),
                      "runner": "ShapeVAE-encode guide if encoder released "
                                "for the weights in use; else occupancy "
                                "bias on decoded SDF grid pre-marching-cubes"},
            "paint": {"scale": round(0.15 * r, 4), "geometry_scale": 0.0,
                      "note": "paint must not move shape"},
            "view_trust": {"front": 1.0, "left": 0.55, "right": 0.55,
                           "back": 0.3},
        },
        "multiview_synthesis": {
            "azimuth_trust": {"0": 1.0, "45": 0.7, "90": 0.55,
                              "135": 0.4, "180": 0.35, "225": 0.4,
                              "270": 0.55, "315": 0.7},
            "zero123plus": {"depth_controlnet_scale": round(0.9 * r, 4),
                            "per_tile_azimuth_feather": True,
                            "licence": "weights CC-BY-NC; signal-only"},
            "wonder3d": {"normal_strength": round(0.8 * r, 4),
                         "colour_strength": round(0.4 * r, 4),
                         "licence": "verify upstream licence before "
                                    "commercial reliance (sources conflict)"},
            "note": "synthesized views are evidence, not sight; "
                    "NC-model views stay signal-only per licence gate",
        },
        "triposr": {"scale": 0.0,
                    "note": "guide itself; no self-injection. Density-field "
                            "MC-level feather is the only in-model option"},
        "gates": {
            "alignment": "enable signed occupancy bias only when guide/"
                         "front silhouette IoU clears controller threshold; "
                         "feathering amplifies frame misalignment",
            "latent_pull": "verify rectified-flow sign with an r=1 collapse "
                           "test before trusting per-step latent pull",
        },
    }
