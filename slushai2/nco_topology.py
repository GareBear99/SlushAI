"""NCO mathematics instant dense topology for the Slush human CPU pipeline.

CANONICAL PATH: this module is the *adaptive engine* behind
slushai2/nco.py (``cli nco --mode adaptive|auto``, NCO-DENSE.md),
which adds P97 vertex addressing this module alone does not compute.
Its legacy CLI/report (``python3 -m slushai2.nco_topology``,
schema slush-nco-topology/1, draft=220k) remains supported; canonical
tier targets live in nco.TIERS (draft=300k).

Grounding (~/workspace/nco-finish-scope-2026-11-19.md, Piece 1/2):
  * per-triangle residual
        r = 0.32*min(area_dev,4) + 0.32*min(centroid_dev,4)
          + 0.22*normal_dev + 0.14*min(pressure_dev,1)
    retention = 1/(1+r)                       (Stage121 siphon formula)
  * 5,120 ownership triangles, 20,480 quad witnesses (4 per ownership
    triangle), closure R=0 (unexplained residual) and INV=0 (modular
    witness encode/decode inverse failures), modular witness lanes
        MOD = 4294967291, LANE_A = [419, 3467, 7021, 97],
        encode (LANE_A[q]*w + b) % MOD, decode with pow(a,-1,MOD).
  * Printara quality target (printara-pipeline-research-2026-12-06.md):
    dense, watertight, one closed shell; tiers Draft ~200-500k tris,
    Print Ready 2-5M tris; texture is a separate pass.

Adaptation to a real mesh, stated plainly: the coarse CPU mesh has far
more than 5,120 triangles, so the 5,120 ownership triangles are an
accounting layer -- a deterministic Morton-order partition of the coarse
triangles into exactly 5,120 ownership groups, each witnessed by 4
modular lanes carrying that group's quantized residual.  Closure R=0 /
INV=0 therefore verifies the residual accounting and the witness
encode/decode exactly; by construction it cannot, and does not, certify
geometric quality (the NCO scope doc itself flags R=0 as a kernel
accounting identity).  Retention is reused as a geometric weight: low
residual (high retention) surface is held to the coarse surface, high
residual surface is allowed more Loop/Taubin smoothing.

Densification is conforming adaptive Loop/midpoint subdivision: marked
(high-residual) triangles split all three edges, neighbours sharing a
split edge get the matching 2-/3-triangle template, so no T-junction
cracks are introduced and a watertight input stays watertight.  New
vertices start at the retention blend of edge midpoint and the Loop
edge rule; old vertices move retention-weighted toward the Loop vertex
rule.  After the target is reached, retention-weighted Taubin smoothing
(lambda/mu, volume-preserving to first order) removes voxel stair-steps,
then vertices are blended back toward their parent coarse triangle
(closest point on that triangle of the original surface) so the dense
surface cannot inflate away from the coarse shape.

Honest scope: dense triangles are not learned detail.  Subdivision +
smoothing redistributes the coarse shape over more triangles; it adds
no hair, face, cloth or back detail, and vertex colours interpolated
from the coarse mesh are not a Printara-class 2K/4K/8K texture pass.
What it does deliver is the Printara *topology* contract at CPU speed:
one watertight manifold shell at Draft / dense triangle counts, with
measured timings, ready for a real texture pass and print repair.

CLI:
  python3 -m slushai2.nco_topology [MODEL.obj] --out DIR
      [--tiers draft,print_dense] [--target NAME=TRIS ...]
  python3 -m slushai2.cli nco [MODEL.obj] --out DIR
  python3 -m slushai2.cpu_pipeline PICTURE --nco-topology ...
      (densifies the pipeline's final mesh into OUT/nco/)
"""
import argparse
import hashlib
import json
import math
import os
import struct
import sys
import time

import numpy as np

from .mesh import Mesh

# --- NCO constants (nco-finish-scope-2026-11-19.md, Piece 2, item 2c) ---
OWNERSHIP_TRIANGLES = 5120
QUAD_WITNESSES = 4
MOD = 4294967291
LANE_A = [419, 3467, 7021, 97]
LANE_INV = [pow(a, -1, MOD) for a in LANE_A]
RESIDUAL_QUANTUM = 1_000_000  # micro-residual integer units for witnesses

# Printara tiers (printara-pipeline-research-2026-12-06.md line 32:
# Draft ~200-500k, Print Ready 2-5M).  print_dense is the CPU-feasible
# dense tier measured here (~850k); it is NOT Printara Print Ready.
TIERS = {"draft": 220_000, "print_dense": 850_000}

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_INPUT = os.path.join(
    ROOT, "proof", "cpu-pipeline-20261209", "model.obj")


# ------------------------------------------------------------------ IO
def load_obj_coloured(path):
    """OBJ with optional per-vertex colours (`v x y z r g b`, 0..1).
    Returns (Mesh, colours float (V,3) in 0..255 or None)."""
    verts, cols, faces = [], [], []
    with open(path) as fh:
        for line in fh:
            p = line.split()
            if not p:
                continue
            if p[0] == "v":
                verts.append([float(x) for x in p[1:4]])
                if len(p) >= 7:
                    cols.append([float(x) * 255.0 for x in p[4:7]])
            elif p[0] == "f":
                faces.append([int(x.split("/")[0]) - 1 for x in p[1:4]])
    mesh = Mesh(np.array(verts, float), np.array(faces, int))
    colours = (np.array(cols, float)
               if len(cols) == len(verts) and cols else None)
    return mesh, colours


def _fmt_lines(prefix, columns):
    """Vectorised 'prefix c0 c1 ...' lines; columns = [(array, fmt)]."""
    lines = np.full(len(columns[0][0]), prefix)
    for arr, fmt in columns:
        lines = np.char.add(np.char.add(lines, " "),
                            np.char.mod(fmt, arr))
    return lines


def save_obj_fast(mesh, colours, path, header="Slush NCO dense topology"):
    """Vectorised OBJ write (python-loop writes are minutes at 850k)."""
    v = mesh.v
    cols = [(v[:, k], "%.5f") for k in range(3)]
    if colours is not None:
        c = np.clip(colours, 0, 255) / 255.0
        cols += [(c[:, k], "%.3f") for k in range(3)]
    lines = _fmt_lines("v", cols)
    f = mesh.f + 1
    flines = _fmt_lines("f", [(f[:, k], "%d") for k in range(3)])
    with open(path, "w") as fh:
        fh.write(f"# {header}\n")
        fh.write("\n".join(lines.tolist()))
        fh.write("\n")
        fh.write("\n".join(flines.tolist()))
        fh.write("\n")


def save_stl_fast(mesh, path):
    """Binary STL, vectorised (Mesh.save_stl loops in python)."""
    a, b, c = mesh.v[mesh.f[:, 0]], mesh.v[mesh.f[:, 1]], mesh.v[mesh.f[:, 2]]
    n = np.cross(b - a, c - a)
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    n = n / np.maximum(ln, 1e-30)
    rec = np.zeros(len(mesh.f), dtype=[("n", "<3f4"), ("a", "<3f4"),
                                       ("b", "<3f4"), ("c", "<3f4"),
                                       ("attr", "<u2")])
    rec["n"], rec["a"], rec["b"], rec["c"] = n, a, b, c
    with open(path, "wb") as fh:
        fh.write(b"SlushAI2.0 NCO dense topology".ljust(80, b"\0"))
        fh.write(struct.pack("<I", len(mesh.f)))
        fh.write(rec.tobytes())


# ------------------------------------------------------------- topology
def _edges(faces):
    """All directed half-edges grouped: returns (unique_sorted_edges,
    inverse (3F,) mapping each of [ab,bc,ca] incidences to its edge id,
    counts per edge)."""
    e = np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    es = np.sort(e, axis=1).astype(np.int64)
    # 1-D int64 key unique is far faster than np.unique(axis=0) at
    # dense-tier sizes (2.5M half-edges); vertex ids << 2^31 here.
    n = int(es.max()) + 1 if len(es) else 1
    key = es[:, 0] * n + es[:, 1]
    uniq_key, inverse, counts = np.unique(
        key, return_inverse=True, return_counts=True)
    uniq = np.column_stack([uniq_key // n, uniq_key % n])
    return uniq, inverse.ravel(), counts


def mesh_checks(mesh):
    """Watertight / manifold / component / volume accounting."""
    v, f = mesh.v, mesh.f
    edges, _, counts = _edges(f)
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    volume = float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)
    components = _components(len(v), edges)
    lo, hi = mesh.bounds()
    return {
        "vertices": int(len(v)),
        "triangles": int(len(f)),
        "edges": int(len(edges)),
        "euler_characteristic": int(len(v) - len(edges) + len(f)),
        "components": int(components),
        "boundary_edges": int((counts == 1).sum()),
        "nonmanifold_edges": int((counts != 2).sum()),
        "edge_count_histogram": {
            str(int(k)): int((counts == k).sum())
            for k in np.unique(counts)},
        "watertight": bool(len(f) and (counts == 2).all()),
        "one_shell": bool(len(f) and (counts == 2).all()
                          and components == 1),
        "degenerate_triangles": int((area < 1e-14).sum()),
        "signed_volume": volume,
        "surface_area": float(area.sum()),
        "bounds": [[float(x) for x in lo], [float(x) for x in hi]],
    }


def _components(n_verts, edges):
    try:
        from scipy import sparse
        from scipy.sparse.csgraph import connected_components
        g = sparse.csr_matrix(
            (np.ones(len(edges)), (edges[:, 0], edges[:, 1])),
            shape=(n_verts, n_verts))
        n, labels = connected_components(g, directed=False)
        used = np.unique(edges)
        return int(len(np.unique(labels[used]))) if len(used) else 0
    except Exception:
        parent = list(range(n_verts))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        for x, y in edges:
            rx, ry = find(int(x)), find(int(y))
            if rx != ry:
                parent[rx] = ry
        return len({find(int(x)) for x in np.unique(edges)})


def repair_nonmanifold(mesh, colours=None):
    """Repair pinch edges (edge shared by >2 triangles, e.g. voxel
    corner-touches where the surface touches itself) by vertex fan
    splitting: around each endpoint of a nonmanifold edge, incident
    faces are grouped into fans connected through manifold edges at
    that vertex; extra fans get a duplicated vertex (same position /
    colour).  This separates the touching sheets topologically without
    moving geometry and without breaking any other edge -- unlike
    duplicating the edge endpoints in the pinch triangles only, which
    orphans their other edges.  Returns (mesh, colours, info)."""
    from collections import defaultdict
    v = [row.copy() for row in mesh.v]
    cols = None if colours is None else [row.copy() for row in colours]
    f = mesh.f.copy()
    edges, _, counts = _edges(f)
    bad_edges = edges[counts > 2]
    bad_verts = sorted({int(x) for e in bad_edges for x in e})
    splits = []
    for x in bad_verts:
        # fan groups of faces at x, connected via manifold edges (x,y)
        e_now, _, c_now = _edges(f)
        cnt = {tuple(e): int(c_now[i]) for i, e in enumerate(e_now)}
        faces = np.where((f == x).any(1))[0]
        parent = {int(t): int(t) for t in faces}

        def find(a):
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a
        by_neighbour = defaultdict(list)
        for t in faces:
            for y in f[t]:
                if y != x and cnt.get(tuple(sorted((x, int(y)))), 0) == 2:
                    by_neighbour[int(y)].append(int(t))
        for ts in by_neighbour.values():
            for t in ts[1:]:
                ra, rb = find(ts[0]), find(t)
                if ra != rb:
                    parent[ra] = rb
        groups = defaultdict(list)
        for t in faces:
            groups[find(int(t))].append(int(t))
        groups = sorted(groups.values(), key=len, reverse=True)
        for group in groups[1:]:
            nv = len(v)
            v.append(mesh.v[x].copy())
            if cols is not None:
                cols.append(colours[x].copy())
            for t in group:
                f[t] = [nv if i == x else int(i) for i in f[t]]
            splits.append({"vertex": int(x), "new_vertex": int(nv),
                           "fan_faces": len(group),
                           "fan_sizes": [len(g) for g in groups]})
    out = Mesh(np.array(v, float), f)
    out_cols = None if cols is None else np.array(cols, float)
    return out, out_cols, {
        "nonmanifold_edges_before": int(len(bad_edges)),
        "pinch_edges_repaired": int(len(bad_edges)),
        "vertex_fan_splits": splits,
        "vertices_added": int(len(v) - len(mesh.v))}


# ------------------------------------------------------------- residual
def triangle_residuals(mesh):
    """NCO per-triangle residual + retention (Stage121 formula).

    Deviation definitions on a real mesh (the NCO files define the
    formula, not these mesh inputs):
      area_dev     |log(area / median area)|
      centroid_dev | ||centroid - mean neighbour centroid|| / sqrt(area)
                     - median of that ratio |   (spacing irregularity)
      normal_dev   1 - dot(normal, mean neighbour normal)   in [0,2]
      pressure_dev mean over edges of (1 - dot(n, n_neighbour))/2,
                   the dihedral "pressure" across the triangle, in [0,1]
    Neighbours are edge-adjacent triangles (manifold edges only).
    """
    v, f = mesh.v, mesh.f
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    centroid = (a + b + c) / 3.0
    cross = np.cross(b - a, c - a)
    twice_area = np.linalg.norm(cross, axis=1)
    area = 0.5 * twice_area
    normal = cross / np.maximum(twice_area, 1e-30)[:, None]

    edges, inverse, counts = _edges(f)
    tri_of = np.tile(np.arange(len(f)), 3)
    # manifold edge -> the two incident triangles
    order = np.argsort(inverse, kind="stable")
    sorted_eid = inverse[order]
    starts = np.searchsorted(sorted_eid, np.arange(len(edges)))
    manifold = counts == 2
    t1 = tri_of[order[starts[manifold]]]
    t2 = tri_of[order[starts[manifold] + 1]]

    def neighbour_mean(values):
        acc = np.column_stack([
            np.bincount(np.concatenate([t1, t2]),
                        np.concatenate([values[t2, k], values[t1, k]]),
                        minlength=len(f)) for k in range(3)])
        deg = np.bincount(np.concatenate([t1, t2]), minlength=len(f))
        return acc / np.maximum(deg, 1)[:, None], deg

    mean_centroid, deg = neighbour_mean(centroid)
    mean_normal, _ = neighbour_mean(normal)
    mn_len = np.linalg.norm(mean_normal, axis=1)
    mean_normal_u = mean_normal / np.maximum(mn_len, 1e-30)[:, None]
    has_nb = deg > 0

    med_area = float(np.median(area)) or 1e-30
    area_dev = np.abs(np.log(np.maximum(area, 1e-30) / med_area))
    spacing = (np.linalg.norm(centroid - mean_centroid, axis=1)
               / np.sqrt(np.maximum(area, 1e-30)))
    centroid_dev = np.abs(spacing - np.median(spacing[has_nb])) \
        if has_nb.any() else np.zeros(len(f))
    normal_dev = np.where(
        has_nb, 1.0 - np.einsum("ij,ij->i", normal, mean_normal_u), 0.0)
    # pressure: mean dihedral bend across manifold edges
    bend = 0.5 * (1.0 - np.einsum("ij,ij->i", normal[t1], normal[t2]))
    pressure = np.bincount(np.concatenate([t1, t2]),
                           np.concatenate([bend, bend]),
                           minlength=len(f)) / np.maximum(deg, 1)

    r = (0.32 * np.minimum(area_dev, 4.0)
         + 0.32 * np.minimum(centroid_dev, 4.0)
         + 0.22 * normal_dev
         + 0.14 * np.minimum(pressure, 1.0))
    return {
        "residual": r,
        "retention": 1.0 / (1.0 + r),
        "area_dev": area_dev, "centroid_dev": centroid_dev,
        "normal_dev": normal_dev, "pressure_dev": pressure,
        "area": area, "centroid": centroid, "normal": normal,
    }


def _summary(x):
    return {"min": float(np.min(x)), "mean": float(np.mean(x)),
            "median": float(np.median(x)),
            "p90": float(np.percentile(x, 90)),
            "max": float(np.max(x))}


# ------------------------------------------------- ownership + witnesses
def _morton_order(points):
    """Deterministic space-filling order of centroids (10 bits/axis)."""
    lo, hi = points.min(0), points.max(0)
    span = np.maximum(hi - lo, 1e-30)
    q = np.clip(((points - lo) / span * 1023).astype(np.int64), 0, 1023)
    code = np.zeros(len(points), dtype=np.int64)
    for bit in range(10):
        for axis in range(3):
            code |= ((q[:, axis] >> bit) & 1) << (3 * bit + axis)
    return np.argsort(code, kind="stable")


def ownership_closure(residual, centroid,
                      ownership_target=OWNERSHIP_TRIANGLES):
    """Partition triangles into exactly `ownership_target` ownership
    groups (fewer only if the mesh itself is smaller), 4 modular
    witness lanes per group, and verify closure R=0 / INV=0.

    Each group's triangles are dealt to the 4 lanes by descending
    residual (round-robin, so lanes balance); lane q's witness value w
    is the lane's quantized residual sum in micro-units.  Encoding is
    the Stage A kernel: enc = (LANE_A[q]*w + b) % MOD with a
    deterministic per-witness offset b; decoding multiplies by the
    modular inverse.  R = total quantized residual - sum of decoded
    witnesses; INV = decode mismatches.  Both are accounting checks.
    """
    n_tri = len(residual)
    n_own = int(min(ownership_target, n_tri))
    order = _morton_order(centroid)
    groups = np.array_split(order, n_own)
    quantised = np.rint(residual * RESIDUAL_QUANTUM).astype(np.int64)

    witness_w = np.zeros((n_own, QUAD_WITNESSES), dtype=np.int64)
    group_sizes = np.zeros(n_own, dtype=int)
    for gi, group in enumerate(groups):
        group_sizes[gi] = len(group)
        ranked = group[np.argsort(-residual[group], kind="stable")]
        for lane in range(QUAD_WITNESSES):
            witness_w[gi, lane] = int(quantised[ranked[lane::4]].sum())

    encoded = np.zeros_like(witness_w)
    decoded = np.zeros_like(witness_w)
    inverse_failures = 0
    for gi in range(n_own):
        for lane in range(QUAD_WITNESSES):
            w = int(witness_w[gi, lane])
            offset = (gi * 2654435761 + lane * 2246822519) % MOD
            enc = (LANE_A[lane] * w + offset) % MOD
            dec = ((enc - offset) * LANE_INV[lane]) % MOD
            encoded[gi, lane] = enc
            decoded[gi, lane] = dec
            if dec != w:
                inverse_failures += 1

    total_q = int(quantised.sum())
    decoded_q = int(decoded.sum())
    return {
        "ownership_triangles": n_own,
        "ownership_target": int(ownership_target),
        "coarse_triangles_partitioned": int(n_tri),
        "group_size_min": int(group_sizes.min()),
        "group_size_max": int(group_sizes.max()),
        "quad_witnesses_per_ownership": QUAD_WITNESSES,
        "witnesses_total": int(n_own * QUAD_WITNESSES),
        "lane_counts": [int(n_own)] * QUAD_WITNESSES,
        "modulus": MOD,
        "lane_multipliers": LANE_A,
        "residual_quantum": RESIDUAL_QUANTUM,
        "total_quantised_residual": total_q,
        "decoded_quantised_residual": decoded_q,
        "R_unexplained_residual": int(total_q - decoded_q),
        "INV_inverse_failures": int(inverse_failures),
        "exact_5120_20480": bool(n_own == OWNERSHIP_TRIANGLES
                                 and n_own * QUAD_WITNESSES == 20480),
        "closure_exact": bool(total_q == decoded_q
                              and inverse_failures == 0),
        "encoded_witnesses_sha256": hashlib.sha256(
            encoded.astype("<i8").tobytes()).hexdigest(),
        "note": ("R=0/INV=0 verify residual accounting + modular "
                 "witness encode/decode exactly; they are accounting "
                 "identities by construction and do not certify "
                 "geometric quality."),
    }


# --------------------------------------------------------- subdivision
# Conforming templates by split-edge pattern (ab=1, bc=2, ca=4).
# Vertices: a,b,c corners; x=mid(ab), y=mid(bc), z=mid(ca).
_TEMPLATES = {
    0: [("a", "b", "c")],
    1: [("a", "x", "c"), ("x", "b", "c")],
    2: [("a", "b", "y"), ("a", "y", "c")],
    4: [("a", "b", "z"), ("z", "b", "c")],
    3: [("x", "b", "y"), ("a", "x", "y"), ("a", "y", "c")],
    5: [("a", "x", "z"), ("x", "b", "c"), ("x", "c", "z")],
    6: [("z", "y", "c"), ("a", "b", "y"), ("a", "y", "z")],
    7: [("a", "x", "z"), ("x", "b", "y"), ("z", "y", "c"),
        ("x", "y", "z")],
}


def _vertex_retention(mesh, tri_retention):
    acc = np.bincount(mesh.f.ravel(),
                      np.repeat(tri_retention, 3), minlength=len(mesh.v))
    deg = np.bincount(mesh.f.ravel(), minlength=len(mesh.v))
    return acc / np.maximum(deg, 1)


def subdivide_adaptive(mesh, colours, tri_residual, mark, parent_tri,
                       vertex_parent):
    """One conforming adaptive Loop/midpoint pass.

    `mark` triangles split all 3 edges; neighbours sharing a split edge
    use the matching template (no cracks).  Positions: new edge vertex
    = retention blend of midpoint and Loop edge rule; old vertex moves
    (1-retention) of the way to its Loop vertex-rule position (boundary
    / nonmanifold vertices stay put).  `parent_tri` / `vertex_parent`
    track, for every face/vertex, the coarse-mesh triangle it descends
    from, for later projection onto the original surface.
    Returns (mesh, colours, child_residual, child_parent, vertex_parent,
    info)."""
    v, f = mesh.v, mesh.f
    n_v, n_f = len(v), len(f)
    retention = 1.0 / (1.0 + tri_residual)
    v_ret = _vertex_retention(mesh, retention)

    edges, inverse, counts = _edges(f)
    edge_of = inverse.reshape(3, n_f).T          # columns ab, bc, ca
    split_edge = np.zeros(len(edges), bool)
    split_edge[np.unique(edge_of[mark])] = True
    pattern = ((split_edge[edge_of[:, 0]] * 1)
               + (split_edge[edge_of[:, 1]] * 2)
               + (split_edge[edge_of[:, 2]] * 4)).astype(int)

    # --- new edge vertices (Loop edge rule, retention-blended)
    split_ids = np.where(split_edge)[0]
    mid_index = -np.ones(len(edges), dtype=np.int64)
    mid_index[split_ids] = n_v + np.arange(len(split_ids))
    ex, ey = edges[split_ids, 0], edges[split_ids, 1]
    midpoint = 0.5 * (v[ex] + v[ey])
    # opposite vertices of incident triangles, per edge
    opp = np.vstack([f[:, 2], f[:, 0], f[:, 1]])       # opp of ab,bc,ca
    tri_of = np.tile(np.arange(n_f), 3)
    opp_sum = np.column_stack([
        np.bincount(inverse, v[opp.ravel(), k], minlength=len(edges))
        for k in range(3)])[split_ids]
    inc = counts[split_ids]
    loop_edge = midpoint.copy()
    interior = inc == 2
    loop_edge[interior] = (0.375 * (v[ex[interior]] + v[ey[interior]])
                           + 0.125 * opp_sum[interior])
    # edge retention: mean retention of incident triangles
    ret_sum = np.bincount(inverse, np.repeat(retention, 3),
                          minlength=len(edges))[split_ids]
    edge_ret = ret_sum / np.maximum(inc, 1)
    new_pos = (edge_ret[:, None] * midpoint
               + (1.0 - edge_ret[:, None]) * loop_edge)
    # parent coarse triangle of each new vertex: first incident triangle
    first_row = np.full(len(edges), -1, dtype=np.int64)
    order = np.argsort(inverse, kind="stable")
    starts = np.searchsorted(inverse[order], np.arange(len(edges)))
    first_row = tri_of[order[starts]]
    new_parent = parent_tri[first_row[split_ids]]

    # --- old vertices toward Loop vertex rule, retention-weighted
    deg = np.bincount(edges.ravel(), minlength=n_v).astype(float)
    nbr_sum = np.column_stack([
        np.bincount(np.concatenate([edges[:, 0], edges[:, 1]]),
                    np.concatenate([v[edges[:, 1], k], v[edges[:, 0], k]]),
                    minlength=n_v) for k in range(3)])
    n = np.maximum(deg, 1.0)
    beta = np.where(
        n == 3, 3.0 / 16.0,
        (5.0 / 8.0 - (3.0 / 8.0 + 0.25 * np.cos(2 * np.pi / n)) ** 2) / n)
    loop_vert = (1.0 - n * beta)[:, None] * v + beta[:, None] * nbr_sum
    boundary = np.zeros(n_v, bool)
    boundary[np.unique(edges[counts != 2])] = True
    move = np.where(boundary, 0.0, 1.0 - v_ret)
    old_pos = v + move[:, None] * (loop_vert - v)

    verts = np.vstack([old_pos, new_pos])
    v_parent = np.concatenate([vertex_parent, new_parent])
    if colours is not None:
        new_cols = 0.5 * (colours[ex] + colours[ey])
        out_cols = np.vstack([colours, new_cols])
    else:
        out_cols = None

    # --- child faces by pattern
    slots = {"a": f[:, 0], "b": f[:, 1], "c": f[:, 2],
             "x": mid_index[edge_of[:, 0]],
             "y": mid_index[edge_of[:, 1]],
             "z": mid_index[edge_of[:, 2]]}
    child_faces, child_src = [], []
    for pat, template in _TEMPLATES.items():
        rows = np.where(pattern == pat)[0]
        if not len(rows):
            continue
        for tri in template:
            child_faces.append(np.column_stack(
                [slots[s][rows] for s in tri]))
            child_src.append(rows)
    faces = np.vstack(child_faces).astype(np.int64)
    src = np.concatenate(child_src)
    info = {"triangles_before": int(n_f),
            "triangles_after": int(len(faces)),
            "marked_triangles": int(mark.sum()),
            "split_edges": int(split_edge.sum()),
            "new_vertices": int(len(split_ids)),
            "pattern_histogram": {str(p): int((pattern == p).sum())
                                  for p in range(8) if (pattern == p).any()}}
    return (Mesh(verts, faces), out_cols, tri_residual[src],
            parent_tri[src], v_parent, info)


def taubin_smooth(mesh, vertex_retention, pairs=2, lam=0.5, mu=-0.53):
    """Retention-weighted Taubin smoothing: per-vertex step scale
    clip(1.2*(1-retention), 0.05, 0.6) -- trustworthy (low-residual)
    surface barely moves, voxel stair-steps (high residual) smooth.
    lambda/mu pair is volume-preserving to first order, unlike plain
    Laplacian shrinkage."""
    v = mesh.v.copy()
    edges, _, counts = _edges(mesh.f)
    boundary = np.zeros(len(v), bool)
    boundary[np.unique(edges[counts != 2])] = True
    scale = np.clip(1.2 * (1.0 - vertex_retention), 0.05, 0.6)
    scale[boundary] = 0.0
    deg = np.bincount(edges.ravel(), minlength=len(v)).astype(float)
    for _ in range(pairs):
        for step in (lam, mu):
            nbr = np.column_stack([
                np.bincount(np.concatenate([edges[:, 0], edges[:, 1]]),
                            np.concatenate([v[edges[:, 1], k],
                                            v[edges[:, 0], k]]),
                            minlength=len(v)) for k in range(3)])
            avg = nbr / np.maximum(deg, 1)[:, None]
            v = v + (step * scale)[:, None] * (avg - v)
    return Mesh(v, mesh.f)


def _closest_on_triangles(points, a, b, c):
    """Closest point on each triangle (a,b,c) to its paired point.
    Vectorised Ericson (Real-Time Collision Detection 5.1.5)."""
    ab, ac, ap = b - a, c - a, points - a
    d1 = np.einsum("ij,ij->i", ab, ap)
    d2 = np.einsum("ij,ij->i", ac, ap)
    out = np.empty_like(points)
    done = np.zeros(len(points), bool)

    def put(mask, value):
        nonlocal done
        m = mask & ~done
        out[m] = value[m] if value.ndim == 2 else value
        done |= m

    put((d1 <= 0) & (d2 <= 0), a)
    bp = points - b
    d3 = np.einsum("ij,ij->i", ab, bp)
    d4 = np.einsum("ij,ij->i", ac, bp)
    put((d3 >= 0) & (d4 <= d3), b)
    vc = d1 * d4 - d3 * d2
    t = d1 / np.maximum(d1 - d3, 1e-30)
    put((vc <= 0) & (d1 >= 0) & (d3 <= 0), a + t[:, None] * ab)
    cp = points - c
    d5 = np.einsum("ij,ij->i", ab, cp)
    d6 = np.einsum("ij,ij->i", ac, cp)
    put((d6 >= 0) & (d5 <= d6), c)
    vb = d5 * d2 - d1 * d6
    t = d2 / np.maximum(d2 - d6, 1e-30)
    put((vb <= 0) & (d2 >= 0) & (d6 <= 0), a + t[:, None] * ac)
    va = d3 * d6 - d5 * d4
    t = (d4 - d3) / np.maximum((d4 - d3) + (d5 - d6), 1e-30)
    put((va <= 0) & (d4 - d3 >= 0) & (d5 - d6 >= 0),
        b + t[:, None] * (c - b))
    # face region: barycentric projection
    denom = np.maximum(va + vb + vc, 1e-30)
    vv, ww = vb / denom, vc / denom
    face_pt = a + vv[:, None] * ab + ww[:, None] * ac
    put(np.ones(len(points), bool), face_pt)
    return out


def project_to_coarse(mesh, coarse, vertex_parent, vertex_retention,
                      strength=0.5):
    """Blend each vertex toward the closest point on its parent coarse
    triangle: pos += strength*retention*(proj-pos).  High-retention
    surface is pulled back to the original; high-residual surface keeps
    more of its smoothing.  Returns (mesh, distance stats)."""
    pf = coarse.f[vertex_parent]
    proj = _closest_on_triangles(
        mesh.v, coarse.v[pf[:, 0]], coarse.v[pf[:, 1]], coarse.v[pf[:, 2]])
    dist_before = np.linalg.norm(mesh.v - proj, axis=1)
    w = (strength * vertex_retention)[:, None]
    v = mesh.v + w * (proj - mesh.v)
    dist_after = np.linalg.norm(v - proj, axis=1)
    stats = {
        "parent_surface_distance_before_mean": float(dist_before.mean()),
        "parent_surface_distance_before_max": float(dist_before.max()),
        "parent_surface_distance_after_mean": float(dist_after.mean()),
        "parent_surface_distance_after_max": float(dist_after.max()),
        "projection_strength": strength,
        "note": ("distance to the vertex's parent coarse triangle, "
                 "not a global closest-point query"),
    }
    return Mesh(v, mesh.f), stats


# -------------------------------------------------------------- densify
def densify(coarse, colours, target_triangles, taubin_pairs=2,
            projection_strength=0.5, max_passes=8):
    """Adaptive subdivision to >= target triangles, then retention-
    weighted Taubin + parent-surface projection.  Full passes while
    x4 stays under target; the final pass marks only the highest-
    residual triangles needed to reach the target (residual recomputed
    each pass, so marking follows the current surface)."""
    t0 = time.time()
    mesh, cols = coarse, colours
    parent_tri = np.arange(len(coarse.f))
    vertex_parent = np.full(len(coarse.v), -1, dtype=np.int64)
    # each coarse vertex's parent: first incident triangle
    order = np.argsort(coarse.f.ravel(), kind="stable")
    first = np.searchsorted(coarse.f.ravel()[order],
                            np.arange(len(coarse.v)))
    vertex_parent = (order[first] // 3).astype(np.int64)

    passes = []
    while len(mesh.f) < target_triangles and len(passes) < max_passes:
        tp = time.time()
        res = triangle_residuals(mesh)["residual"]
        n_f = len(mesh.f)
        if n_f * 4 <= target_triangles:
            mark = np.ones(n_f, bool)
            mode = "full"
        else:
            # marked tri: +3 children, plus partial splits in
            # neighbours; 3.6 net per marked tri is the planning rate,
            # the loop re-marks if it lands short.
            need = int(math.ceil((target_triangles - n_f) / 3.6))
            need = min(need, n_f)
            thresh = np.partition(res, n_f - need)[n_f - need] \
                if need < n_f else -np.inf
            mark = res >= thresh
            if mark.sum() > need * 1.5:  # ties: keep exactly top-need
                top = np.argpartition(res, n_f - need)[n_f - need:]
                mark = np.zeros(n_f, bool)
                mark[top] = True
            mode = "adaptive-top-residual"
        mesh, cols, _, parent_tri, vertex_parent, info = \
            subdivide_adaptive(mesh, cols, res, mark, parent_tri,
                               vertex_parent)
        info.update({"pass": len(passes), "mode": mode,
                     "seconds": round(time.time() - tp, 3)})
        passes.append(info)

    t_sub = time.time() - t0
    final_res = triangle_residuals(mesh)
    v_ret = _vertex_retention(mesh, final_res["retention"])

    t1 = time.time()
    mesh = taubin_smooth(mesh, v_ret, pairs=taubin_pairs)
    t_taubin = time.time() - t1

    t1 = time.time()
    mesh, proj_stats = project_to_coarse(
        mesh, coarse, vertex_parent, v_ret,
        strength=projection_strength)
    t_proj = time.time() - t1

    info = {
        "target_triangles": int(target_triangles),
        "passes": passes,
        "final_residual": _summary(final_res["residual"]),
        "final_residual_note": ("mean rises vs coarse because mixed "
                                "subdivision levels make triangle areas "
                                "differ ~4x (area_dev term); it is not a "
                                "surface-quality regression"),
        "final_retention": _summary(final_res["retention"]),
        "projection": proj_stats,
        "timings_s": {"subdivision": round(t_sub, 3),
                      "taubin": round(t_taubin, 3),
                      "projection": round(t_proj, 3),
                      "total": round(time.time() - t0, 3)},
    }
    return mesh, cols, info


# ------------------------------------------------------------ rendering
def _render(mesh, colours, az_deg, W=440, H=560):
    from .cpu_pipeline import render, vertex_normals
    return render(mesh, colours, az_deg, W, H,
                  normals=vertex_normals(mesh))


def save_panel(coarse, coarse_cols, tiers_out, path, caption_lines):
    """Coarse vs each dense tier, front / 3-4 / side / back."""
    from PIL import Image, ImageDraw
    from .cpu_pipeline import _font
    rows = [("COARSE (input)", coarse, coarse_cols)] + [
        (f"{name.upper()} {len(m.f):,} tris", m, c)
        for name, m, c in tiers_out]
    azs = [(0, "front"), (40, "3/4"), (90, "side"), (180, "back")]
    cw, ch, top, left = 330, 420, 142, 210
    panel = Image.new("RGB", (left + cw * len(azs) + 10,
                              top + ch * len(rows) + 30), (16, 16, 22))
    d = ImageDraw.Draw(panel)
    d.text((20, 16), "SLUSH NCO DENSE TOPOLOGY  (5120 ownership / "
                     "20480 quad witnesses)", fill=(255, 255, 255),
           font=_font(30, bold=True))
    for i, line in enumerate(caption_lines):
        d.text((20, 56 + i * 26), line, fill=(170, 180, 200),
               font=_font(19))
    for r, (label, m, c) in enumerate(rows):
        y = top + r * ch
        d.text((16, y + ch // 2 - 30), label.replace(" ", "\n", 1),
               fill=(255, 255, 255), font=_font(21, bold=True))
        for i, (az, lab) in enumerate(azs):
            im = _render(m, c, az, cw - 8, ch - 34)
            panel.paste(im, (left + i * cw, y))
            if r == 0:
                d.text((left + i * cw + 8, y - 2), lab,
                       fill=(255, 255, 255), font=_font(18))
    panel.save(path)


def save_turntable(mesh, colours, path, frames=36):
    from .cpu_pipeline import save_turntable as _st
    return _st(mesh, colours, path, frames=frames)


# ------------------------------------------------------------------ run
def run_nco_topology(input_obj=DEFAULT_INPUT, out="nco-out",
                     tiers=("draft", "print_dense"), targets=None,
                     render=True, export_stl=True):
    t_all = time.time()
    os.makedirs(out, exist_ok=True)
    targets = dict(TIERS, **(targets or {}))

    coarse_raw, colours_raw = load_obj_coloured(input_obj)
    coarse, colours, repair_info = repair_nonmanifold(
        coarse_raw, colours_raw)
    coarse_checks = mesh_checks(coarse)
    res = triangle_residuals(coarse)
    closure = ownership_closure(res["residual"], res["centroid"])

    tier_reports, tiers_out = {}, []
    for name in tiers:
        target = int(targets[name])
        mesh, cols, info = densify(coarse, colours, target)
        checks = mesh_checks(mesh)
        tdir = os.path.join(out, name)
        os.makedirs(tdir, exist_ok=True)
        t_exp = time.time()
        save_obj_fast(mesh, cols, os.path.join(tdir, "model.obj"),
                      f"Slush NCO dense topology tier={name} "
                      f"target={target} from {os.path.basename(input_obj)}")
        files = {"model.obj": os.path.getsize(
            os.path.join(tdir, "model.obj"))}
        if export_stl:
            save_stl_fast(mesh, os.path.join(tdir, "model.stl"))
            files["model.stl"] = os.path.getsize(
                os.path.join(tdir, "model.stl"))
        info["export_seconds"] = round(time.time() - t_exp, 3)
        info["files_bytes"] = files
        # shape fidelity vs coarse: volume / bounds drift, not detail
        info["volume_ratio_vs_coarse"] = (
            checks["signed_volume"] / coarse_checks["signed_volume"]
            if coarse_checks["signed_volume"] else None)
        info["checks"] = checks
        tier_reports[name] = info
        tiers_out.append((name, mesh, cols))
        print(f"[nco] {name}: {checks['triangles']:,} tris, "
              f"watertight={checks['watertight']} "
              f"one_shell={checks['one_shell']} "
              f"in {info['timings_s']['total']}s",
              file=sys.stderr, flush=True)

    outputs = {}
    if render and tiers_out:
        # turntable of the densest tier, panel of coarse vs all tiers
        name, mesh, cols = tiers_out[-1]
        n_frames = save_turntable(mesh, cols,
                                  os.path.join(out, "turntable.gif"))
        caption = [
            f"input {os.path.basename(input_obj)}: "
            f"{coarse_checks['triangles']:,} tris -> "
            + ", ".join(f"{n} {len(m.f):,} tris "
                        f"({tier_reports[n]['timings_s']['total']}s)"
                        for n, m, _ in tiers_out),
            f"closure R={closure['R_unexplained_residual']} "
            f"INV={closure['INV_inverse_failures']}  "
            f"ownership {closure['ownership_triangles']} / witnesses "
            f"{closure['witnesses_total']}  CPU only",
            "dense tris != learned detail: subdivision of the coarse "
            "shape, vertex colours only, no texture pass",
        ]
        save_panel(coarse, colours, tiers_out,
                   os.path.join(out, "panel.png"), caption)
        outputs = {"turntable.gif": {"frames": n_frames,
                                     "tier": name},
                   "panel.png": {}}
        for fn in outputs:
            outputs[fn]["bytes"] = os.path.getsize(os.path.join(out, fn))

    report = {
        "schema": "slush-nco-topology/1",
        "input": os.path.abspath(input_obj),
        "grounding": {
            "nco": "nco-finish-scope-2026-11-19.md Piece 1/2: residual "
                   "formula + retention 1/(1+r), 5120 ownership / "
                   "20480 quad witnesses, R=0 INV=0, modular lanes "
                   "MOD=4294967291 LANE_A=[419,3467,7021,97]",
            "printara": "printara-pipeline-research-2026-12-06.md: "
                        "dense watertight one-shell, Draft 200-500k / "
                        "Print Ready 2-5M tris, texture separate pass",
        },
        "coarse": {"checks_before_repair": mesh_checks(coarse_raw),
                   "repair": repair_info,
                   "checks": coarse_checks,
                   "residual": _summary(res["residual"]),
                   "retention": _summary(res["retention"]),
                   "residual_components_mean": {
                       k: float(res[k].mean()) for k in
                       ("area_dev", "centroid_dev", "normal_dev",
                        "pressure_dev")}},
        "closure": closure,
        "tiers": tier_reports,
        "outputs": outputs,
        "timings_s": {"total": round(time.time() - t_all, 3)},
        "gpu": "none, CPU only",
        "honest_quality": [
            "Dense triangles are not learned detail: adaptive Loop/"
            "midpoint subdivision + retention-weighted Taubin + "
            "projection onto the coarse surface redistributes the "
            "coarse shape over more triangles. No hair/face/cloth/back "
            "detail is created; the back is exactly as weak as the "
            "coarse CPU mesh's hallucinated back.",
            "Not Printara-equal: print_dense (~850k) is below "
            "Printara Print Ready (2-5M tris) and there is no texture "
            "pass -- vertex colours are interpolated from the coarse "
            "mesh, not 2K/4K/8K PBR. The topology contract (dense, "
            "watertight, one shell) is what is delivered here.",
            "Closure R=0 / INV=0 verify the 5120-group residual "
            "accounting and modular witness encode/decode; they are "
            "accounting identities by construction, not a geometry "
            "quality certificate.",
            "Projection distance is measured to each vertex's parent "
            "coarse triangle, not a global closest-point query; "
            "self-intersection is not checked.",
        ],
    }
    with open(os.path.join(out, "report.json"), "w") as fh:
        json.dump(report, fh, indent=2)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="slush-nco",
        description="NCO 5120/20480 residual-witness accounting + "
                    "adaptive dense subdivision (Draft / print_dense)")
    ap.add_argument("input", nargs="?", default=DEFAULT_INPUT,
                    help="coarse OBJ (default proof cpu-pipeline model)")
    ap.add_argument("--out", default="nco-out")
    ap.add_argument("--tiers", default="draft,print_dense",
                    help="comma list from " + ",".join(TIERS))
    ap.add_argument("--target", action="append", default=[],
                    metavar="NAME=TRIS", help="override a tier target")
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--no-stl", action="store_true")
    a = ap.parse_args(argv)
    targets = {}
    for item in a.target:
        name, _, val = item.partition("=")
        targets[name.strip()] = int(val)
    tiers = tuple(t.strip() for t in a.tiers.split(",") if t.strip())
    report = run_nco_topology(a.input, a.out, tiers=tiers,
                              targets=targets, render=not a.no_render,
                              export_stl=not a.no_stl)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
