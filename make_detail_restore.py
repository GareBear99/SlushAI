#!/usr/bin/env python3
"""Detail restore stage (2026-12-09): original geometric detail, back in.

Donor = TripoSR extraction at mc256 (skimage marching cubes, foreground
0.85) -- the original ~75k-vert relief detail route, not mc512 (CPU
density stall) and not mc192 (starves detail). This script:

  render   untextured matcap + vertex-colour splat renders / turntable GIF
  bake     2048 texture bake of the vertex-colour field (front/back planar
           charts, hole-filled by nearest texel; coverage reported)
  transfer feather-transfer donor high-frequency detail into the corrected
           2.0 body: donor detail = donor - graph-smoothed donor, sampled
           per target vertex, projected on the target normal, gated by
           front-facing weight (back-direction gate: back displacement is
           exactly 0), distance confidence feather. NO smoothing after
           detail lands -- topology and back are untouched.

Honest scope: donor detail is learned TripoSR density iso-surface detail;
transferring it cannot invent detail the donor does not have (full-body
donor face is a small fraction of samples). Colour is TripoSR vertex
colour, which hallucinates; the bake preserves it, it does not fix it.
"""
import json
import math
import os
import sys
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFont


def load_coloured(path):
    verts, cols, faces = [], [], []
    with open(path) as fh:
        for line in fh:
            p = line.split()
            if not p:
                continue
            if p[0] == "v":
                verts.append([float(x) for x in p[1:4]])
                cols.append([float(x) * 255.0 for x in p[4:7]]
                            if len(p) >= 7 else [180.0, 180.0, 180.0])
            elif p[0] == "f":
                faces.append([int(x.split("/")[0]) - 1 for x in p[1:4]])
    return (np.array(verts, np.float64), np.array(faces, np.int64),
            np.array(cols, np.float64))


def save_coloured(path, v, f, c, header="SlushAI detail restore"):
    with open(path, "w") as fh:
        fh.write(f"# {header}\n")
        cc = np.clip(c, 0, 255) / 255.0
        for i in range(len(v)):
            fh.write("v %.6f %.6f %.6f %.4f %.4f %.4f\n"
                     % (v[i, 0], v[i, 1], v[i, 2], cc[i, 0], cc[i, 1], cc[i, 2]))
        for tri in f:
            fh.write("f %d %d %d\n" % (tri[0] + 1, tri[1] + 1, tri[2] + 1))


def edges_of(f):
    e = np.vstack([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    return np.unique(np.sort(e, axis=1), axis=0)


def neighbour_mean(values, edges, n):
    out = np.zeros_like(values)
    cnt = np.zeros(n)
    np.add.at(out, edges[:, 0], values[edges[:, 1]])
    np.add.at(out, edges[:, 1], values[edges[:, 0]])
    np.add.at(cnt, edges[:, 0], 1)
    np.add.at(cnt, edges[:, 1], 1)
    return out / np.maximum(cnt, 1)[:, None]


def vertex_normals(v, f):
    vn = np.zeros_like(v)
    fn = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    for i in range(3):
        np.add.at(vn, f[:, i], fn)
    return vn / (np.linalg.norm(vn, axis=1, keepdims=True) + 1e-12)


def roughness(v, f, mask=None):
    """Mean |v - neighbour mean|: high-frequency geometric detail energy."""
    e = edges_of(f)
    d = np.linalg.norm(v - neighbour_mean(v, e, len(v)), axis=1)
    if mask is not None:
        d = d[mask]
    return {"mean": float(d.mean()), "p95": float(np.percentile(d, 95)),
            "max": float(d.max()), "n": int(len(d))}


def manifold_stats(v, f):
    e = np.vstack([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    e = np.sort(e, axis=1)
    _u, counts = np.unique(e, axis=0, return_counts=True)
    return {"verts": int(len(v)), "tris": int(len(f)),
            "edges": int(len(counts)),
            "boundary_edges": int((counts == 1).sum()),
            "nonmanifold_edges": int((counts > 2).sum()),
            "euler": int(len(v) - len(counts) + len(f)),
            "watertight_manifold": bool((counts == 2).all())}


def render(v, f, c, az=0, width=520, height=620, matcap=None, zoom=None,
           label=None):
    """Depth-sorted vertex splat. matcap=None -> vertex colours shaded;
    matcap='grey'/'purple' -> untextured (geometry-only proof)."""
    vn = vertex_normals(v, f)
    centre = (v.min(0) + v.max(0)) / 2.0
    extent = float((v.max(0) - v.min(0)).max()) or 1.0
    p = (v - centre) / extent
    if zoom is not None:  # (cx, cy, half) in normalized coords, front view
        cx, cy, half = zoom
        p = p.copy()
        p[:, 0] = (p[:, 0] - cx) / (2 * half)
        p[:, 1] = (p[:, 1] - cy) / (2 * half)
        scale = 0.96
    else:
        scale = 0.92
    a = math.radians(az)
    u = p[:, 0] * math.cos(a) + p[:, 2] * math.sin(a)
    depth = -p[:, 0] * math.sin(a) + p[:, 2] * math.cos(a)
    cam = np.array([math.sin(a), 0.35, math.cos(a)])
    cam /= np.linalg.norm(cam)
    # side light: head-on light washes shallow relief to flat white
    light = np.array([math.sin(a) - 0.75, 0.55, math.cos(a) * 0.55])
    light /= np.linalg.norm(light)
    diff = np.clip(vn @ light, 0, 1)
    facing = np.clip(vn @ cam, 0, 1)
    if matcap == "grey":
        shade = 48 + 160 * diff ** 1.3
        cols = np.stack([shade, shade, shade * 1.05], axis=1)
    elif matcap == "purple":
        shade = 0.12 + 0.95 * diff ** 1.3
        cols = np.stack([150 * shade, 90 * shade, 215 * shade], axis=1)
    else:
        cols = c * (0.45 + 0.65 * diff)[:, None]
    px = ((u * scale + 0.5) * (width - 1)).astype(int)
    py = ((0.5 - p[:, 1] * scale) * (height - 1)).astype(int)
    img = np.tile(np.array([14.0, 14, 20]), (height, width, 1))
    # splat radius from projected density; vectorized painter (depth order,
    # last write wins) -- a python loop over 369k verts x GIF frames is too
    # slow, and radius 1 on a 121k grid mesh leaves scanline gaps.
    r = 3 if len(v) < 250000 else 2
    if zoom is not None:
        r = 5
    order = np.argsort(depth)
    pxo, pyo, colo = px[order], py[order], cols[order]
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            yy, xx = pyo + dy, pxo + dx
            ok = (yy >= 0) & (yy < height) & (xx >= 0) & (xx < width)
            img[yy[ok], xx[ok]] = colo[ok]
    out = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))
    if label:
        d = ImageDraw.Draw(out)
        d.rectangle([0, height - 26, width, height], fill=(0, 0, 0))
        d.text((8, height - 20), label, fill=(255, 255, 255))
    return out


def turntable_gif(path, stages, frames_per_stage=8, width=520, height=620,
                  duration=140):
    """stages: list of (label, v, f, c, matcap). One GIF, every stage."""
    imgs = []
    for label, v, f, c, matcap in stages:
        for k in range(frames_per_stage):
            az = 360.0 * k / frames_per_stage
            imgs.append(render(v, f, c, az=az, width=width, height=height,
                               matcap=matcap,
                               label=f"{label}  az{int(az)}"))
    imgs[0].save(path, save_all=True, append_images=imgs[1:],
                 duration=duration, loop=0)
    return {"gif": path, "frames": len(imgs), "bytes": os.path.getsize(path)}


def bake_2048(v, f, c, out_png, size=2048):
    """Bake vertex-colour field to a size x size texture, front/back
    planar charts (split by vertex normal z). Splat + nearest fill."""
    from scipy import ndimage
    vn = vertex_normals(v, f)
    lo, hi = v.min(0), v.max(0)
    span = np.maximum(hi - lo, 1e-9)
    xn = (v[:, 0] - lo[0]) / span[0]
    yn = (v[:, 1] - lo[1]) / span[1]
    front = vn[:, 2] >= 0
    u = np.where(front, 0.02 + 0.46 * xn, 0.52 + 0.46 * (1 - xn))
    w = 0.02 + 0.96 * yn
    tex = np.zeros((size, size, 3), np.float64)
    hit = np.zeros((size, size), bool)
    px = np.clip((u * (size - 1)).astype(int), 0, size - 1)
    py = np.clip(((1 - w) * (size - 1)).astype(int), 0, size - 1)
    r = 2 if len(v) < 60000 else 1
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            yy = np.clip(py + dy, 0, size - 1)
            xx = np.clip(px + dx, 0, size - 1)
            tex[yy, xx] = c
            hit[yy, xx] = True
    coverage = float(hit.mean())
    _dist, idx = ndimage.distance_transform_edt(~hit, return_indices=True)
    filled = tex[idx[0], idx[1]]
    Image.fromarray(np.clip(filled, 0, 255).astype(np.uint8)).save(out_png)
    return {"texture": out_png, "size": size,
            "direct_coverage": round(coverage, 4),
            "bytes": os.path.getsize(out_png),
            "uv_front_frac": round(float(front.mean()), 4)}


def smoothstep(a, b, x):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def transfer_detail(donor_v, donor_f, target_v, target_f, ratio=1.0,
                    smooth_iters=10, gate_lo=0.05, gate_hi=0.45):
    """Feather-transfer donor high-frequency detail into target.

    Returns (new_v, info). Back gate: weight is exactly 0 where the
    target normal faces away (nz <= gate_lo) -- donor front detail can
    never land on the theorized back. No smoothing after detail.
    """
    from scipy.spatial import cKDTree
    # align donor bbox onto target bbox (silhouette/scale alignment)
    dlo, dhi = donor_v.min(0), donor_v.max(0)
    tlo, thi = target_v.min(0), target_v.max(0)
    scale = (thi - tlo) / np.maximum(dhi - dlo, 1e-9)
    donor = (donor_v - (dlo + dhi) / 2) * scale + (tlo + thi) / 2
    # donor detail = donor minus graph-smoothed donor (learned relief)
    e = edges_of(donor_f)
    sm = donor.copy()
    for _ in range(smooth_iters):
        sm = 0.5 * sm + 0.5 * neighbour_mean(sm, e, len(sm))
    detail = donor - sm
    height = float(thi[1] - tlo[1]) or 1.0
    tree = cKDTree(donor)
    dist, idx = tree.query(target_v, workers=-1)
    # IDW over k nearest donor verts: nearest-vertex sampling is a Voronoi
    # staircase (FEATHER-PIPELINES.md); interpolating the donor detail
    # field is continuous. This smooths the *sampling*, not the result --
    # no smoothing pass touches the mesh after detail lands.
    kd, ki = tree.query(target_v, k=8, workers=-1)
    w_idw = 1.0 / (kd ** 2 + 1e-8)
    w_idw /= w_idw.sum(axis=1, keepdims=True)
    sampled = np.einsum("nk,nkd->nd", w_idw, detail[ki])
    vn = vertex_normals(target_v, target_f)
    # feather weights: back-direction gate x distance confidence
    w_gate = smoothstep(gate_lo, gate_hi, vn[:, 2])
    sigma = 0.035 * height
    w_dist = np.exp(-(dist / sigma) ** 2)
    w = ratio * w_gate * w_dist
    # normal-projected displacement only (relief, not tangential slide)
    amp = np.einsum("ij,ij->i", sampled, vn)
    cap = 0.012 * height
    amp = np.clip(amp, -cap, cap)
    disp = vn * (w * amp)[:, None]
    new_v = target_v + disp
    back = vn[:, 2] <= gate_lo
    front = vn[:, 2] > gate_hi
    applied = np.linalg.norm(disp, axis=1)
    info = {
        "ratio": ratio, "smooth_iters_donor": smooth_iters,
        "donor_detail_mean": float(np.linalg.norm(detail, axis=1).mean()),
        "donor_detail_p95": float(np.percentile(
            np.linalg.norm(detail, axis=1), 95)),
        "align_scale": [float(x) for x in scale],
        "gate": {"lo": gate_lo, "hi": gate_hi,
                 "back_verts": int(back.sum()),
                 "back_max_displacement": float(applied[back].max())
                 if back.any() else 0.0,
                 "front_verts": int(front.sum())},
        "weight_mean_front": float(w[front].mean()) if front.any() else 0.0,
        "displacement_mean_front": float(applied[front].mean())
        if front.any() else 0.0,
        "displacement_max": float(applied.max()),
        "cap": cap,
        "dist_to_donor_mean": float(dist.mean()),
        "smoothing_after_detail": "none",
    }
    return new_v, info
