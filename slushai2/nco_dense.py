"""NCO instant dense topology — TripoSR guide -> Printara-class dense mesh.

CANONICAL PATH: this module is the *guide engine* behind
slushai2/nco.py (``cli nco --mode guide``, NCO-DENSE.md), which adds
the 5120/20480 residual closure this module alone does not compute.
Direct use (``cli dense``, pipeline remesh) remains supported.

Downstream stage for the TripoSR CPU guide (triposr_guide.py): the guide
(16k triangles at mc192) is densified to the Printara preset tiers
(Draft ~300k / Print Ready ~2M / Print Ready Max ~5M triangles,
presets.py) in closed form — no iterative solver, no GPU, seconds on CPU.
That is the "instant" part: each level is one vectorized pass with exact
counts known before it runs.

Geometry mathematics: Loop subdivision (Loop 1987; Warren beta weights).
Each level replaces every triangle with 4, edge vertices at
3/8(a+b) + 1/8(opposite1+opposite2), old vertices at
(1-n*beta)v + beta*sum(neighbours), beta = (1/n)(5/8-(3/8+cos(2pi/n)/4)^2).
The surface converges to the smooth Loop limit surface of the guide, so
the dense mesh is smooth where midpoint subdivision (mesh.subdivide)
stays faceted. Vertex colours ride the same weights.

NCO mathematics (from the immutables, starship-nco-math-2026-11-22.md):
- P97 addressing: every dense vertex gets a deterministic NCO address in
  the 291-door x 7,021-lane space (2,043,111 addresses):
  door = i // 7021, lane = i % 7021,
  p97_state = (door*37 + lane*13) mod 97.
  Addresses are unique by construction and decode exactly; the 97 rune
  states partition the dense mesh into 97 deterministic work lanes.
- Closure residuals, checked every level and required to be exactly 0
  (the R=0 / INV=0 closure discipline of the 5120/20480 schemes):
  face-count closure F' - 4F, vertex closure V' - (V+E), Euler invariant
  (V-E+F) unchanged, manifold residual max|edge_face_count - 2|.
  A nonzero residual raises instead of shipping a broken dense mesh.

Honest scope: dense topology is not dense detail. Loop subdivision
smooths and densifies the guide's shape; it cannot invent the back,
texture or fine detail a strong generator (TRELLIS/Hunyuan) adds.
Printara's own 5M is likewise dense remesh of a smaller learned output
(printara-pipeline-research-2026-12-06.md). Detail quality still comes
from the guide/strong pair + inject ratio; this stage makes that shape
print-dense, watertight and one-shell, instantly.
"""
import json
import math
import os
import struct
import time

import numpy as np

DOORS = 291
LANES = 7021
P97_CAPACITY = DOORS * LANES          # 2,043,111 addresses
RUNES = 97


def p97_addresses(n):
    """Deterministic NCO P97 addresses for n vertices + verification."""
    i = np.arange(n, dtype=np.int64)
    door, lane = i // LANES, i % LANES
    state = (door * 37 + lane * 13) % RUNES
    hist = np.bincount(state, minlength=RUNES)
    return {
        "vertices": int(n),
        "capacity": P97_CAPACITY,
        "within_capacity": bool(n <= P97_CAPACITY),
        "doors_used": int(door.max()) + 1 if n else 0,
        "address_collisions": int(n - len(np.unique(door * LANES + lane))),
        "decode_exact": bool(np.array_equal(door * LANES + lane, i)),
        "rune_lane_min": int(hist.min()) if n else 0,
        "rune_lane_max": int(hist.max()) if n else 0,
        "rule": "door=i//7021, lane=i%7021, p97=(door*37+lane*13) mod 97",
    }


def _edges(faces):
    """Unique undirected edges + per-face edge ids + opposite vertices."""
    e = np.stack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]],
                 axis=1)                                   # F x 3 x 2
    opp = np.stack([faces[:, 2], faces[:, 0], faces[:, 1]], axis=1)
    flat = e.reshape(-1, 2)
    key = np.minimum(flat[:, 0], flat[:, 1]).astype(np.int64) * (1 << 32) \
        + np.maximum(flat[:, 0], flat[:, 1])
    uniq, inverse = np.unique(key, return_inverse=True)
    edges = np.stack([uniq >> 32, uniq & 0xFFFFFFFF], axis=1).astype(np.int64)
    return edges, inverse.reshape(-1, 3), opp


def closure(verts, faces):
    """Exact topological closure residuals (all must be 0 / invariant)."""
    edges, _face_edges, _opp = _edges(faces)
    counts = np.bincount(_face_edges.ravel(), minlength=len(edges))
    return {
        "vertices": int(len(verts)),
        "edges": int(len(edges)),
        "faces": int(len(faces)),
        "euler_V_minus_E_plus_F": int(len(verts) - len(edges) + len(faces)),
        "manifold_residual": int(np.abs(counts - 2).max()) if len(counts) else 0,
        "boundary_edges": int((counts == 1).sum()),
        "watertight": bool(len(counts) and (counts == 2).all()),
    }


def loop_subdivide(verts, faces, colours=None):
    """One Loop level. Returns (verts, faces, colours) with F' = 4F."""
    v = np.asarray(verts, float)
    f = np.asarray(faces, np.int64)
    edges, face_edges, opp = _edges(f)
    n_old, n_edge = len(v), len(edges)

    # edge vertices: 3/8(a+b) + 1/8(opp1+opp2); boundary edges midpoint
    opp_sum = np.zeros((n_edge, 3))
    opp_cnt = np.zeros(n_edge)
    flat_e, flat_o = face_edges.ravel(), opp.ravel()
    for k in range(3):
        opp_sum[:, k] = np.bincount(flat_e, v[flat_o, k], n_edge)
    opp_cnt = np.bincount(flat_e, minlength=n_edge).astype(float)
    interior = opp_cnt == 2
    edge_v = 0.5 * (v[edges[:, 0]] + v[edges[:, 1]])
    edge_v[interior] = (3.0 / 8.0) * (v[edges[interior, 0]]
                                       + v[edges[interior, 1]]) \
        + (1.0 / 8.0) * opp_sum[interior]

    # old vertices: Warren beta by valence (boundary verts keep position
    # blended toward boundary neighbours only, simplified: keep as-is)
    neigh_sum = np.zeros_like(v)
    valence = np.zeros(n_old)
    for a, b in ((edges[:, 0], edges[:, 1]), (edges[:, 1], edges[:, 0])):
        for k in range(3):
            neigh_sum[:, k] += np.bincount(a, v[b, k], n_old)
        valence += np.bincount(a, minlength=n_old)
    n = np.maximum(valence, 1)
    beta = (5.0 / 8.0 - (3.0 / 8.0 + 0.25 * np.cos(2 * np.pi / n)) ** 2) / n
    boundary = np.zeros(n_old, bool)
    if (~interior).any():
        boundary[np.unique(edges[~interior].ravel())] = True
    old_v = (1 - n * beta)[:, None] * v + beta[:, None] * neigh_sum
    old_v[boundary] = v[boundary]

    new_v = np.vstack([old_v, edge_v])
    ev = face_edges + n_old                       # edge-vertex ids per face
    a, b, c = f[:, 0], f[:, 1], f[:, 2]
    ab, bc, ca = ev[:, 0], ev[:, 1], ev[:, 2]
    new_f = np.vstack([
        np.stack([a, ab, ca], 1), np.stack([ab, b, bc], 1),
        np.stack([ca, bc, c], 1), np.stack([ab, bc, ca], 1)])

    new_c = None
    if colours is not None:
        col = np.asarray(colours, float)
        edge_c = 0.5 * (col[edges[:, 0]] + col[edges[:, 1]])
        old_c = (1 - n * beta)[:, None] * col + beta[:, None] * np.stack(
            [np.bincount(edges[:, 0], col[edges[:, 1], k], n_old)
             + np.bincount(edges[:, 1], col[edges[:, 0], k], n_old)
             for k in range(3)], axis=1)
        old_c[boundary] = col[boundary]
        new_c = np.vstack([old_c, edge_c])
    return new_v, new_f, new_c


def levels_for_target(faces, target):
    """Loop levels whose face count lands closest (log scale) to target."""
    levels, count = 0, faces
    while count < target and levels < 8:
        # take the level only if it lands closer to target than stopping
        if abs(math.log(count * 4 / target)) > abs(math.log(count / target)) \
                and levels > 0:
            break
        count *= 4
        levels += 1
    return levels


def densify(verts, faces, colours=None, target_triangles=2000000,
            levels=None):
    """Guide -> dense topology. Returns (verts, faces, colours, report).

    Raises ValueError on any nonzero closure residual.
    """
    t0 = time.time()
    v, f, c = np.asarray(verts, float), np.asarray(faces, np.int64), colours
    if levels is None:
        levels = levels_for_target(len(f), int(target_triangles))
    history = [closure(v, f)]
    for _ in range(levels):
        prev = history[-1]
        v, f, c = loop_subdivide(v, f, c)
        now = closure(v, f)
        residuals = {
            "face_closure_F_minus_4Fprev": now["faces"] - 4 * prev["faces"],
            "vertex_closure_V_minus_Vprev_Eprev":
                now["vertices"] - (prev["vertices"] + prev["edges"]),
            "euler_delta": now["euler_V_minus_E_plus_F"]
                           - prev["euler_V_minus_E_plus_F"],
            "manifold_residual": now["manifold_residual"],
        }
        now["residuals"] = residuals
        if any(residuals.values()):
            raise ValueError(f"NCO dense closure residual nonzero: {residuals}")
        history.append(now)
    report = {
        "stage": "nco_instant_dense_topology",
        "method": "Loop subdivision (Warren beta) + NCO P97 addressing "
                  "+ exact closure residuals (R=0)",
        "target_triangles": int(target_triangles),
        "levels": int(levels),
        "seconds": round(time.time() - t0, 3),
        "history": history,
        "final": history[-1],
        "p97": p97_addresses(len(v)),
        "detail_note": "dense topology, not dense detail: smooth Loop "
                       "limit surface of the guide; detail still comes "
                       "from guide/strong generator + inject ratio",
    }
    return v, f, c, report


def save_obj_coloured(path, verts, faces, colours=None, header=""):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w") as fh:
        if header:
            fh.write(f"# {header}\n")
        if colours is not None:
            data = np.hstack([verts, np.clip(colours, 0, 255) / 255.0])
            np.savetxt(fh, data, fmt="v %.6f %.6f %.6f %.4f %.4f %.4f")
        else:
            np.savetxt(fh, verts, fmt="v %.6f %.6f %.6f")
        np.savetxt(fh, faces + 1, fmt="f %d %d %d")


def save_stl(path, verts, faces):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tris = verts[faces].astype(np.float32)
    normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    ln = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = (normals / np.where(ln == 0, 1, ln)).astype(np.float32)
    rec = np.zeros(len(faces), dtype=[("n", "<3f4"), ("v", "<9f4"),
                                       ("attr", "<u2")])
    rec["n"] = normals
    rec["v"] = tris.reshape(len(faces), 9)
    with open(path, "wb") as fh:
        fh.write(b"SlushAI NCO dense topology".ljust(80, b"\0"))
        fh.write(struct.pack("<I", len(faces)))
        rec.tofile(fh)


def densify_obj(guide_obj, out_obj, preset="print_ready",
                target_triangles=None, write_stl=True):
    """File-level stage: TripoSR guide OBJ -> dense OBJ (+STL) + report."""
    from .presets import get as get_preset
    from .triposr_guide import load_obj_colours

    if target_triangles is None:
        target_triangles = get_preset(preset)["target_triangles"]
    verts, faces, colours = load_obj_colours(guide_obj)
    v, f, c, report = densify(verts, faces, colours,
                              target_triangles=target_triangles)
    save_obj_coloured(out_obj, v, f, c,
                      header="SlushAI NCO instant dense topology from "
                             f"{os.path.basename(guide_obj)}")
    report.update({"guide_obj": os.path.abspath(guide_obj),
                   "dense_obj": os.path.abspath(out_obj),
                   "preset": preset,
                   "dense_obj_bytes": os.path.getsize(out_obj)})
    if write_stl:
        stl = os.path.splitext(out_obj)[0] + ".stl"
        save_stl(stl, v, f)
        report["dense_stl"] = os.path.abspath(stl)
        report["dense_stl_bytes"] = os.path.getsize(stl)
    return report
