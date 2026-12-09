"""End-to-end CPU picture -> model pipeline (no GPU generator).

    picture
      -> SlushView-Human 8 azimuth views   (slushview/human_runner.py,
         torch in .venv-sv, bridged by subprocess; or --views-dir)
      -> CPU voxel mesh variants           (method of
         make_cpu_mesh_correct_human.py, generalised + parameterised)
           envelope : input-silhouette thickness envelope only
           hull     : soft visual hull (view votes) + az000 thickness
           fused    : envelope trimmed by view votes (the proof mesh)
           full     : fused with depth-inflated thickness prior
                      (strong candidate: bolder form for the feather
                      to trust-split against the envelope guide;
                      envelope-vs-fused feathering is a near-no-op,
                      measured displacement ~2e-5)
      -> fused feather inject              (slushai2/feather.py)
           guide  = TripoSR/external OBJ if given (--guide-obj /
                    $SLUSH_TRIPOSR_OBJ), else the envelope variant
                    (front silhouette is the most trustworthy shape)
           strong = full variant (default), fused, or hull
      -> model.obj / model.stl / model.glb (vertex colours),
         turntable.gif, panel.png, report.json

Honest scope: this is a silhouette-envelope reconstruction, not a
generator. Depth is a thickness prior capped well below height, the
back colour is the model's hallucinated az180 view, and feathering
between two CPU variants only redistributes trust between them -- it
cannot invent the detail a strong GPU generator would. When a real
TripoSR guide (or a strong mesh) exists, pass it in and the same
feather stage does the real inject.

CLI: python3 -m slushai2.cpu_pipeline PICTURE --out DIR [options]
     python3 -m slushai2.cli cpu PICTURE --out DIR [options]
"""
import argparse
import hashlib
import json
import math
import os
import struct
import subprocess
import sys
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage

from .feather import METHODS as FEATHER_METHODS, feather_blend
from .inject import _norm
from .mesh import Mesh, load_obj, stats as mesh_stats

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AZS = list(range(0, 360, 45))


# ---------------------------------------------------------------- views
def _bg_colour(img):
    h, w = img.shape[:2]
    k = max(2, min(h, w) // 20)
    corners = np.concatenate([img[:k, :k].reshape(-1, 3),
                              img[:k, -k:].reshape(-1, 3),
                              img[-k:, :k].reshape(-1, 3),
                              img[-k:, -k:].reshape(-1, 3)])
    return np.median(corners, axis=0)


def load_masked(path, thresh=30.0):
    """Image + foreground mask vs corner background colour (the proof
    script assumed white; corner-median generalises it). Largest
    component only, as in the proof."""
    img = np.asarray(Image.open(path).convert("RGB")).astype(float)
    bg = _bg_colour(img)
    raw = np.sqrt(((img - bg) ** 2).sum(2)) > thresh
    mask = ndimage.binary_closing(raw, np.ones((3, 3)))
    lab, n = ndimage.label(mask)
    if n:
        sizes = ndimage.sum_labels(mask, lab, range(1, n + 1))
        mask = lab == (1 + int(np.argmax(sizes)))
    if not mask.any():
        raise ValueError(f"no foreground found in {path} "
                         f"(background {bg.round(0)}, thresh {thresh})")
    ys, xs = np.where(mask)
    return {"img": img, "mask": mask, "raw": raw, "bg": bg,
            "bb": (int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max()))}


def synthesize_views(picture, views_dir, weights=None, python=None,
                     model_px=None):
    """Run SlushView-Human in the torch venv (system python has scipy
    but no torch; the venv has torch but no scipy)."""
    python = (python or os.environ.get("SLUSHVIEW_PYTHON")
              or (os.path.join(ROOT, ".venv-sv", "bin", "python")
                  if os.path.exists(os.path.join(
                      ROOT, ".venv-sv", "bin", "python")) else sys.executable))
    cmd = [python, "-m", "slushview.human_runner",
           os.path.abspath(picture), os.path.abspath(views_dir)]
    if weights or model_px:
        # human_runner contract: PICTURE OUTDIR [WEIGHTS [PX]]; empty
        # weights arg = runner default (96px weights when present)
        cmd.append(os.path.abspath(weights) if weights else "")
    if model_px:
        cmd.append(str(int(model_px)))
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(
            "SlushView-Human view synthesis failed "
            f"({python}); pass --views-dir with pre-made views to skip it.\n"
            + proc.stderr[-2000:])
    return json.loads(proc.stdout)


def load_views(views_dir):
    views = []
    for az in AZS:
        v = load_masked(os.path.join(views_dir, f"view_az{az:03d}.png"))
        v["az"] = az
        views.append(v)
    return views


# ------------------------------------------------------------- occupancy
class Grid:
    """y 0..1 up, x -0.5..0.5, z -depth/2..depth/2 (proof: depth 0.48,
    thickness half-cap 0.072, so real depth <= 0.144 of height)."""

    def __init__(self, ny=200, nx=184, nz=72, depth=0.48):
        self.ny, self.nx, self.nz, self.depth = ny, nx, nz, depth
        self.ys = (np.arange(ny) + .5) / ny
        self.xs = (np.arange(nx) + .5) / nx - .5
        self.zs = (np.arange(nz) + .5) / nz * depth - depth / 2

    @property
    def shape(self):
        return (self.ny, self.nx, self.nz)


def view_votes(views, grid):
    X, Z = np.meshgrid(grid.xs, grid.zs, indexing="ij")
    votes = np.zeros(grid.shape, np.uint8)
    for v in views:
        a = math.radians(v["az"])
        U = X * math.cos(a) - Z * math.sin(a)
        x0, x1, y0, y1 = v["bb"]
        scale, cx = (y1 - y0 + 1), (x0 + x1) / 2
        u = np.rint(cx + U * scale).astype(int)
        H, W = v["mask"].shape
        ok = (u >= 0) & (u < W)
        uc = np.clip(u, 0, W - 1)
        for iy, y in enumerate(grid.ys):
            vp = int(round(y1 - y * scale))
            if 0 <= vp < H:
                votes[iy] += (ok & v["mask"][vp, uc])
    return votes


def thickness_half(masked, grid, cap=0.072, floor=0.0):
    """Half-thickness field (ny,nx) from a silhouette distance
    transform: thick where the silhouette is wide, thin at limbs/rim.
    Proof formula: 0.48*sqrt(edt*0.10), capped."""
    x0, x1, y0, y1 = masked["bb"]
    scale, cx = (y1 - y0 + 1), (x0 + x1) / 2
    edt = ndimage.distance_transform_edt(masked["raw"]) / scale
    thick = np.zeros((grid.ny, grid.nx))
    for iy, y in enumerate(grid.ys):
        vp = int(round(y1 - y * scale))
        u = np.rint(cx + grid.xs * scale).astype(int)
        ok = (u >= 0) & (u < edt.shape[1])
        if 0 <= vp < edt.shape[0]:
            thick[iy, ok] = edt[vp, u[ok]]
    half = np.clip(0.48 * np.sqrt(np.maximum(thick, 0) * 0.10), floor, cap)
    half = ndimage.gaussian_filter(half, 1.2)
    return thick, half


def largest_component(occ):
    lab, n = ndimage.label(occ)
    if n == 0:
        return occ
    sizes = ndimage.sum_labels(occ, lab, range(1, n + 1))
    return lab == (1 + int(np.argmax(sizes)))


def occupancy_variants(picture_masked, views, grid, vote_min=7,
                       depth_scale=1.8):
    """The three CPU variants. `fused` reproduces the proof mesh
    occupancy exactly (envelope, vote-trimmed); `envelope` and `hull`
    are its two parents, kept as feather guide/strong candidates."""
    votes = view_votes(views, grid)
    az = np.abs(grid.zs)[None, None, :]
    # hull: soft visual hull + az000-view thickness (proof pre-union)
    _, half_view = thickness_half(views[0], grid, floor=0.006)
    hull = (votes >= vote_min) & (az <= half_view[:, :, None])
    # envelope: input picture silhouette thickness only
    thick_pic, half_pic = thickness_half(picture_masked, grid)
    envelope = (thick_pic[:, :, None] > 0) & (az <= half_pic[:, :, None])
    # fused: envelope, trimmed where views disagree (proof final)
    fused = envelope & ((votes >= 2) | (az <= (half_pic * 0.65)[:, :, None]))
    half_full = np.minimum(half_pic * depth_scale, 0.10)
    full = ((thick_pic[:, :, None] > 0) & (az <= half_full[:, :, None])
            & ((votes >= 2) | (az <= (half_full * 0.65)[:, :, None])))
    return {"votes": votes,
            "hull": largest_component(hull),
            "envelope": largest_component(envelope),
            "fused": largest_component(fused),
            "full": largest_component(full)}


# ----------------------------------------------------------------- mesh
def surface_colours(occ, grid, colour_views):
    """Per-surface-voxel colours: best-facing of front picture /
    az180 view, as in the proof. colour_views: [{az,img,raw,bb}]."""
    surf = occ & ~ndimage.binary_erosion(occ)
    gy, gx, gz = np.gradient(ndimage.gaussian_filter(occ.astype(float), 1.0))
    iy, ix, iz = np.where(surf)
    pts = np.stack([grid.xs[ix], grid.ys[iy], grid.zs[iz]], 1)
    nrm = -np.stack([gx[iy, ix, iz], gy[iy, ix, iz], gz[iy, ix, iz]], 1)
    nrm /= (np.linalg.norm(nrm, axis=1, keepdims=True) + 1e-9)
    cols = np.tile(np.array([150., 90, 90]), (len(pts), 1))
    best = np.full(len(pts), -9.)
    for v in colour_views:
        a = math.radians(v["az"])
        cam = np.array([math.sin(a), 0, math.cos(a)])
        facing = nrm @ cam
        x0, x1, y0, y1 = v["bb"]
        sc, cxv = (y1 - y0 + 1), (x0 + x1) / 2
        U = pts[:, 0] * math.cos(a) - pts[:, 2] * math.sin(a)
        u = np.rint(cxv + U * sc).astype(int)
        w = np.rint(y1 - pts[:, 1] * sc).astype(int)
        H, W = v["img"].shape[:2]
        ok = (u >= 0) & (u < W) & (w >= 0) & (w < H)
        valid = np.zeros(len(pts), bool)
        valid[ok] = v["raw"][w[ok], u[ok]]
        facing = facing - np.where(valid, 0, 1.5)
        take = ok & (facing > best)
        cols[take] = v["img"][w[take], u[take]]
        best[take] = facing[take]
    cols = np.clip(cols, 0, 255)
    cols[(cols > 235).all(1)] = [96, 64, 88]  # bg-white -> dark mauve
    return {(int(a), int(b), int(c)): cols[i]
            for i, (a, b, c) in enumerate(zip(iy, ix, iz))}


_DIRS = [((0, 1, 0), [(1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1)]),
         ((0, -1, 0), [(0, 0, 1), (0, 1, 1), (0, 1, 0), (0, 0, 0)]),
         ((1, 0, 0), [(0, 1, 1), (1, 1, 1), (1, 1, 0), (0, 1, 0)]),
         ((-1, 0, 0), [(0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)]),
         ((0, 0, 1), [(0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]),
         ((0, 0, -1), [(1, 0, 0), (0, 0, 0), (0, 1, 0), (1, 1, 0)])]


def mesh_from_occ(occ, grid, colmap=None, smooth_iters=6, smooth_lam=0.35):
    """Shared-vertex voxel-surface mesh + Laplacian smoothing (proof
    method, smoothing vectorised). Returns (Mesh, vertex_colours|None)."""
    ny, nx, nz = grid.shape
    dx, dy, dz = (grid.xs[1] - grid.xs[0], grid.ys[1] - grid.ys[0],
                  grid.zs[1] - grid.zs[0])
    vindex, verts, vcols, tris = {}, [], [], []

    def vid(corner, col):
        if corner not in vindex:
            vindex[corner] = len(verts)
            cx_, cy_, cz_ = corner
            verts.append((grid.xs[0] + (cx_ - .5) * dx,
                          grid.ys[0] + (cy_ - .5) * dy,
                          grid.zs[0] + (cz_ - .5) * dz))
            vcols.append(col)
        return vindex[corner]

    padded = np.pad(occ, 1)
    grey = np.array([170., 170, 180])
    for (oy, ox, oz), corners in _DIRS:
        nb = padded[1 + oy:1 + oy + ny, 1 + ox:1 + ox + nx, 1 + oz:1 + oz + nz]
        fy, fx, fz = np.where(occ & ~nb)
        for a, b, c in zip(fy, fx, fz):
            col = colmap.get((int(a), int(b), int(c)), grey) \
                if colmap else grey
            ids = [vid((b + cx_, a + cy_, c + cz_), col)
                   for (cx_, cy_, cz_) in corners]
            tris.append((ids[0], ids[1], ids[2]))
            tris.append((ids[0], ids[2], ids[3]))
    verts = np.array(verts, float)
    tris = np.array(tris, int)
    if smooth_iters and len(tris):
        e = np.unique(np.sort(np.vstack(
            [tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]]), axis=1),
            axis=0)
        for _ in range(smooth_iters):
            acc = np.column_stack([
                np.bincount(e[:, 0], verts[e[:, 1], k], len(verts))
                + np.bincount(e[:, 1], verts[e[:, 0], k], len(verts))
                for k in range(3)])
            deg = (np.bincount(e[:, 0], minlength=len(verts))
                   + np.bincount(e[:, 1], minlength=len(verts)))
            verts = verts + smooth_lam * (acc / np.maximum(deg, 1)[:, None]
                                          - verts)
    mesh = Mesh(verts, tris)
    cols_arr = np.array(vcols, float) if colmap else None
    if mesh.components() > 1:
        from collections import Counter
        parent = list(range(len(verts)))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        for a, b, c in tris:
            for x, y in ((a, b), (b, c)):
                rx, ry = find(int(x)), find(int(y))
                if rx != ry:
                    parent[rx] = ry
        keep_root = Counter(find(int(a)) for a, b, c in tris) \
            .most_common(1)[0][0]
        keep = np.array([find(int(a)) == keep_root for a, b, c in tris])
        tris = tris[keep]
        used = np.unique(tris)
        remap = {int(o): i for i, o in enumerate(used)}
        tris = np.vectorize(remap.get)(tris)
        mesh = Mesh(verts[used], tris)
        if cols_arr is not None:
            cols_arr = cols_arr[used]
    return mesh, cols_arr


# --------------------------------------------------------------- exports
def vertex_normals(mesh):
    fn = np.cross(mesh.v[mesh.f[:, 1]] - mesh.v[mesh.f[:, 0]],
                  mesh.v[mesh.f[:, 2]] - mesh.v[mesh.f[:, 0]])
    vn = np.column_stack([
        sum(np.bincount(mesh.f[:, k], fn[:, j], len(mesh.v))
            for k in range(3)) for j in range(3)])
    return vn / (np.linalg.norm(vn, axis=1, keepdims=True) + 1e-9)


def silhouette_iou_fast(a, b, px=160):
    """Front-silhouette IoU, PIL polygon raster (inject.silhouette_iou
    is exact but ~13s/mesh in pure python; this is the same filled-
    triangle occupancy at 160px, milliseconds)."""
    def sil(m):
        pts = _norm(m)[:, :2] * (px - 1)
        im = Image.new("1", (px, px), 0)
        d = ImageDraw.Draw(im)
        for tri in m.f:
            d.polygon([tuple(pts[i]) for i in tri], fill=1)
        return np.asarray(im, bool)
    sa, sb = sil(a), sil(b)
    union = (sa | sb).sum()
    return float((sa & sb).sum() / union) if union else 0.0


def save_obj_coloured(mesh, vcols, path, header="Slush CPU pipeline"):
    with open(path, "w") as f:
        f.write(f"# {header}\n")
        if vcols is None:
            for v in mesh.v:
                f.write(f"v {v[0]:.5f} {v[1]:.5f} {v[2]:.5f}\n")
        else:
            for v, c in zip(mesh.v, vcols):
                f.write(f"v {v[0]:.5f} {v[1]:.5f} {v[2]:.5f} "
                        f"{c[0]/255:.3f} {c[1]/255:.3f} {c[2]/255:.3f}\n")
        for t in mesh.f:
            f.write(f"f {t[0]+1} {t[1]+1} {t[2]+1}\n")


def save_glb(mesh, vcols, path):
    """Binary glTF 2.0, no deps: POSITION + NORMAL + COLOR_0 (ubyte
    normalised) + uint32 indices, one PBR material. Y-up = our frame."""
    pos = mesh.v.astype("<f4")
    nrm = vertex_normals(mesh).astype("<f4")
    if vcols is None:
        vcols = np.tile(np.array([170., 170, 180]), (len(mesh.v), 1))
    col = np.hstack([np.clip(vcols, 0, 255),
                     np.full((len(mesh.v), 1), 255)]).astype(np.uint8)
    idx = mesh.f.astype("<u4").ravel()
    blobs = [pos.tobytes(), nrm.tobytes(), col.tobytes(), idx.tobytes()]
    views, offset = [], 0
    for i, b in enumerate(blobs):
        views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(b),
                      **({"target": 34963} if i == 3 else {"target": 34962})})
        offset += len(b)
        offset += (-offset) % 4
    lo, hi = mesh.bounds()
    gltf = {
        "asset": {"version": "2.0", "generator": "slushai2 cpu_pipeline"},
        "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{
            "attributes": {"POSITION": 0, "NORMAL": 1, "COLOR_0": 2},
            "indices": 3, "material": 0, "mode": 4}]}],
        "materials": [{"pbrMetallicRoughness": {
            "baseColorFactor": [1, 1, 1, 1], "metallicFactor": 0.0,
            "roughnessFactor": 0.9}, "doubleSided": True}],
        "buffers": [{"byteLength": offset}],
        "bufferViews": views,
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": len(pos),
             "type": "VEC3", "min": [float(x) for x in lo],
             "max": [float(x) for x in hi]},
            {"bufferView": 1, "componentType": 5126, "count": len(nrm),
             "type": "VEC3"},
            {"bufferView": 2, "componentType": 5121, "count": len(col),
             "type": "VEC4", "normalized": True},
            {"bufferView": 3, "componentType": 5125, "count": len(idx),
             "type": "SCALAR"}],
    }
    js = json.dumps(gltf).encode()
    js += b" " * ((-len(js)) % 4)
    bin_chunk = b""
    for b in blobs:
        bin_chunk += b + b"\0" * ((-len(b)) % 4)
    total = 12 + 8 + len(js) + 8 + len(bin_chunk)
    with open(path, "wb") as f:
        f.write(struct.pack("<III", 0x46546C67, 2, total))
        f.write(struct.pack("<II", len(js), 0x4E4F534A))
        f.write(js)
        f.write(struct.pack("<II", len(bin_chunk), 0x004E4942))
        f.write(bin_chunk)


# -------------------------------------------------------------- rendering
def render(mesh, vcols, az_deg, W=520, H=640, bg=(16, 16, 22),
           normals=None):
    """Gouraud triangle render (proof renderer, bounds-fitted).

    Replaces the old vertex-splat painter, which drew a 5x5px square
    per vertex and made every proof look blocky regardless of mesh
    density. Triangles are backface-culled, depth-sorted far-to-near,
    and vertex colour x smooth-normal shading is barycentrically
    interpolated across each face (matplotlib tripcolor, one pass per
    channel plus an alpha pass for the silhouette mask).
    """
    verts = mesh.v
    vn = vertex_normals(mesh) if normals is None else normals
    a = math.radians(az_deg)
    u = verts[:, 0] * math.cos(a) - verts[:, 2] * math.sin(a)
    depth = verts[:, 0] * math.sin(a) + verts[:, 2] * math.cos(a)
    cam = np.array([math.sin(a), .35, math.cos(a)])
    cam /= np.linalg.norm(cam)
    shade = .45 + .65 * np.clip(vn @ cam, 0, 1)
    cols = vcols if vcols is not None else np.tile(
        np.array([170., 170, 180]), (len(verts), 1))
    shaded = np.clip(cols * shade[:, None], 0, 255) / 255.0
    lo, hi = mesh.bounds()
    span = max(hi[1] - lo[1], np.ptp(u), 1e-9) * 1.06
    cy = (hi[1] + lo[1]) / 2
    # square-ish data window matching W/H aspect so nothing stretches
    half_w = span / 2 * (W / H if W < H else 1.0)
    half_h = span / 2 * (H / W if H < W else 1.0)
    xlim = (-half_w, half_w)
    ylim = (cy - half_h, cy + half_h)
    faces = mesh.f
    fn = np.cross(verts[faces[:, 1]] - verts[faces[:, 0]],
                  verts[faces[:, 2]] - verts[faces[:, 0]])
    faces = faces[fn @ cam > 0]
    faces = faces[np.argsort(depth[faces].mean(axis=1))]
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.tri import Triangulation
    except Exception:
        # fallback: 1px splats (never the old 5x5 blocks)
        px = ((u - xlim[0]) / (xlim[1] - xlim[0]) * (W - 1)).astype(int)
        py = ((ylim[1] - verts[:, 1]) / (ylim[1] - ylim[0])
              * (H - 1)).astype(int)
        img = np.tile(np.array(bg, float), (H, W, 1))
        ok = (px >= 0) & (px < W) & (py >= 0) & (py < H)
        order = np.argsort(depth[ok])
        img[py[ok][order], px[ok][order]] = shaded[ok][order] * 255
        return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))
    tri = Triangulation(u, verts[:, 1], faces)
    channels = []
    for values in (shaded[:, 0], shaded[:, 1], shaded[:, 2],
                   np.ones(len(verts))):
        fig = plt.figure(figsize=(W / 100, H / 100), dpi=100)
        ax = fig.add_axes([0, 0, 1, 1])
        ax.set_axis_off()
        fig.patch.set_facecolor("black")
        ax.set_facecolor("black")
        ax.tripcolor(tri, values, shading="gouraud",
                     vmin=0, vmax=1, cmap="gray")
        ax.set_xlim(*xlim)
        ax.set_ylim(*ylim)
        ax.set_aspect("equal")
        fig.canvas.draw()
        buf = np.asarray(fig.canvas.buffer_rgba())[:, :, 0].astype(float)
        channels.append(buf / 255.0)
        plt.close(fig)
    img = np.stack(channels[:3], axis=2)
    img[channels[3] < 0.5] = np.array(bg, float) / 255.0
    return Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8))

def save_turntable(mesh, vcols, path, frames=36, duration=90):
    vn = vertex_normals(mesh)
    imgs = [render(mesh, vcols, a, normals=vn) for a in
            np.linspace(0, 360, frames, endpoint=False)]
    # Shared palette from several frames so small vivid regions
    # (hair/face) keep palette entries (GIF palettes are frequency-
    # allocated; per-frame adaptive palettes flicker).
    sheet = Image.new("RGB", (imgs[0].width * 2, imgs[0].height * 2))
    for i, im in enumerate(imgs[::max(1, frames // 4)][:4]):
        sheet.paste(im, ((i % 2) * im.width, (i // 2) * im.height))
    pal = sheet.quantize(colors=256, method=Image.MEDIANCUT)
    q = [im.quantize(palette=pal, dither=Image.NONE) for im in imgs]
    q[0].save(path, save_all=True, append_images=q[1:],
              duration=duration, loop=0)
    return len(imgs)


def _font(size, bold=False):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    try:
        return ImageFont.truetype(f"/usr/share/fonts/truetype/dejavu/{name}",
                                  size)
    except Exception:
        return ImageFont.load_default()


def save_panel(picture_path, views_dir, mesh, vcols, path, caption):
    cells = []
    vn = vertex_normals(mesh)
    pic = Image.open(picture_path).convert("RGB")
    cells.append(("INPUT PICTURE", pic))
    side = os.path.join(views_dir, "view_az090.png")
    if os.path.exists(side):
        cells.append(("SLUSHVIEW az090", Image.open(side).convert("RGB")))
    for az, lab in ((0, "MESH front"), (40, "MESH 3/4"),
                    (90, "MESH side"), (180, "MESH back")):
        cells.append((lab, render(mesh, vcols, az, 440, 560,
                                   normals=vn)))
    cw, ch, top, bot = 440, 560, 104, 40
    panel = Image.new("RGB", (cw * len(cells) + 20, top + ch + bot),
                      (16, 16, 22))
    d = ImageDraw.Draw(panel)
    d.text((20, 18), "SLUSH  PICTURE -> SLUSHVIEW-HUMAN -> CPU MESH "
                     "-> FUSED FEATHER", fill=(255, 255, 255),
           font=_font(30, bold=True))
    d.text((20, 60), caption, fill=(170, 180, 200), font=_font(20))
    for i, (lab, im) in enumerate(cells):
        im2 = im.copy()
        im2.thumbnail((cw - 16, ch))
        x = 10 + i * cw + (cw - 16 - im2.width) // 2
        panel.paste(im2, (x, top + (ch - im2.height) // 2))
        d.text((20 + i * cw, top + ch + 8), lab, fill=(255, 255, 255),
               font=_font(20))
    panel.save(path)


# ------------------------------------------------------------------ main
def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _stats(m):
    from collections import Counter
    e = Counter()
    for a, b, c in m.f:
        for x, y in ((a, b), (b, c), (c, a)):
            e[tuple(sorted((int(x), int(y))))] += 1
    return {**mesh_stats(m),
            "nonmanifold_edges": int(sum(1 for v in e.values() if v != 2))}


def run_pipeline(picture, out, views_dir=None, weights=None,
                 model_px=None,
                 guide_obj=None, guide="auto", strong="full",
                 ratio=0.35, feather_method="fused",
                 grid=(200, 184, 72), vote_min=7, smooth_iters=6,
                 depth_scale=1.8,
                 export_variants=True, nco_topology=False,
                 nco_tiers=("print_dense",), nco_targets=None,
                 nco_mode="auto"):
    t_all = time.time()
    timings = {}
    os.makedirs(out, exist_ok=True)
    warnings = []

    # 1. views
    t0 = time.time()
    if views_dir:
        views_source = {"source": "provided-views-dir",
                        "views_dir": os.path.abspath(views_dir)}
        front_path = os.path.join(views_dir, "front.png")
        if not os.path.exists(front_path):
            front_path = picture
    else:
        views_dir = os.path.join(out, "views")
        views_source = synthesize_views(picture, views_dir, weights,
                                        model_px=model_px)
        front_path = os.path.join(views_dir, "front.png")
    print("[slush-cpu] views...", file=sys.stderr, flush=True)
    views = load_views(views_dir)
    pic = load_masked(front_path, thresh=25.0)
    timings["views_s"] = round(time.time() - t0, 3)
    view_areas = {str(v["az"]): int(v["mask"].sum()) for v in views}
    if view_areas["90"] > 0.8 * view_areas["0"]:
        warnings.append("side views barely narrow vs front "
                        "(SlushView-Human limitation); depth comes from "
                        "the thickness prior, not the side silhouettes")

    # 2. CPU mesh variants
    t0 = time.time()
    g = Grid(*grid)
    print("[slush-cpu] cpu mesh variants...", file=sys.stderr, flush=True)
    occ = occupancy_variants(pic, views, g, vote_min=vote_min,
                             depth_scale=depth_scale)
    colour_views = [dict(az=0, img=pic["img"], raw=pic["raw"],
                         bb=pic["bb"]),
                    dict(az=180, img=views[4]["img"],
                         raw=views[4]["raw"], bb=views[4]["bb"])]
    variants, variant_cols = {}, {}
    for name in ("envelope", "hull", "fused", "full"):
        colmap = surface_colours(occ[name], g, colour_views) \
            if name in ("fused", "full") else None
        variants[name], variant_cols[name] = mesh_from_occ(
            occ[name], g, colmap, smooth_iters=smooth_iters)
    timings["cpu_mesh_s"] = round(time.time() - t0, 3)

    # 3. fused feather inject
    t0 = time.time()
    guide_obj = guide_obj or os.environ.get("SLUSH_TRIPOSR_OBJ")
    if guide_obj:
        guide_mesh, guide_source = load_obj(guide_obj), \
            f"external-obj:{os.path.abspath(guide_obj)} (TripoSR slot)"
        glo, ghi = guide_mesh.bounds()
        if abs((ghi[1] - glo[1]) / max(ghi[0] - glo[0], 1e-9)
               - 1 / max(np.ptp(variants[strong].v[:, 0]), 1e-9)) > 2:
            warnings.append("guide aspect differs strongly from strong; "
                            "feather normalises by span -- check guide "
                            "frame (y-up, front +z assumed)")
    else:
        gname = "envelope" if guide == "auto" else guide
        guide_mesh, guide_source = variants[gname], f"cpu-variant:{gname}"
    strong_mesh = variants[strong]
    strong_cols = variant_cols[strong]
    if strong_cols is None:  # hull strong: borrow fused colouring by
        # nearest fused vertex (same grid, close surfaces)
        from .inject import nearest_guide
        idx, _ = nearest_guide(strong_mesh.v, variants["fused"].v)
        strong_cols = variant_cols["fused"][idx]
    print("[slush-cpu] feather inject...", file=sys.stderr, flush=True)
    final, feather_info = feather_blend(
        guide_mesh, strong_mesh, ratio, feather_method, return_info=True)
    assert len(final.v) == len(strong_mesh.v)  # topology preserved
    disp = np.linalg.norm(final.v - strong_mesh.v, axis=1)
    timings["feather_s"] = round(time.time() - t0, 3)

    # 4. exports + renders
    t0 = time.time()
    print("[slush-cpu] exports + renders...", file=sys.stderr, flush=True)
    outputs = {}
    save_obj_coloured(final, strong_cols, os.path.join(out, "model.obj"),
                      "Slush CPU pipeline: SlushView-Human views -> CPU "
                      f"mesh ({strong}) -> {feather_method} feather "
                      f"r={ratio} guide={guide_source}")
    final.save_stl(os.path.join(out, "model.stl"))
    save_glb(final, strong_cols, os.path.join(out, "model.glb"))
    n_frames = save_turntable(final, strong_cols,
                              os.path.join(out, "turntable.gif"))
    caption = (f"guide={guide_source}  strong=cpu-{strong}  "
               f"feather={feather_method} r={ratio}  "
               f"{len(final.v)} verts / {final.triangles} tris  CPU only")
    save_panel(front_path, views_dir, final, strong_cols,
               os.path.join(out, "panel.png"), caption)
    if export_variants:
        vdir = os.path.join(out, "variants")
        os.makedirs(vdir, exist_ok=True)
        for name, m in variants.items():
            save_obj_coloured(m, variant_cols[name],
                              os.path.join(vdir, f"{name}.obj"),
                              f"Slush CPU variant {name} (pre-feather)")
    for name in ("model.obj", "model.stl", "model.glb",
                 "turntable.gif", "panel.png"):
        p = os.path.join(out, name)
        outputs[name] = {"bytes": os.path.getsize(p), "sha256": _sha256(p)}
    timings["export_render_s"] = round(time.time() - t0, 3)

    lo, hi = final.bounds()
    height = float(hi[1] - lo[1])
    nco_report = None
    if nco_topology:
        # Canonical NCO dense topology on the final mesh
        # (slushai2/nco.py, NCO-DENSE.md): 5120/20480 closure + P97
        # addressing, adaptive residual subdivision (auto) to the
        # requested tier(s) under OUT/nco/.  Dense tris are not
        # learned detail -- see nco/report.json honest_quality.
        from .nco import run_nco as run_nco_topology
        print("[slush-cpu] nco dense topology...", file=sys.stderr,
              flush=True)
        t0 = time.time()
        full = run_nco_topology(os.path.join(out, "model.obj"),
                                os.path.join(out, "nco"), mode=nco_mode,
                                tiers=tuple(nco_tiers),
                                targets=nco_targets)
        timings["nco_topology_s"] = round(time.time() - t0, 3)
        nco_report = {
            "canonical": "slushai2/nco.py (NCO-DENSE.md)",
            "mode": full["mode"],
            "closure_5120_20480": full["closure_5120_20480"],
            "tiers": {name: {"checks": t["checks"],
                             "timings_s": t["timings_s"],
                             "volume_ratio_vs_coarse":
                                 t["volume_ratio_vs_coarse"]}
                      for name, t in full["tiers"].items()},
            "p97": {name: t["p97"] for name, t in full["tiers"].items()},
            "report": "nco/report.json",
            "honest_quality": full["honest_quality"],
        }
    report = {
        "schema": "slush-cpu-pipeline/1",
        "picture": os.path.abspath(picture),
        "views": {**views_source, "mask_areas": view_areas},
        "grid": list(grid), "vote_min": vote_min,
        "variants": {name: {"voxels": int(occ[name].sum()),
                            **_stats(m)}
                     for name, m in variants.items()},
        "feather": {**feather_info, "guide_source": guide_source,
                    "strong_source": f"cpu-variant:{strong}",
                    "displacement_mean": round(float(disp.mean()), 5),
                    "displacement_max": round(float(disp.max()), 5),
                    "silhouette_iou_guide_strong":
                        round(silhouette_iou_fast(guide_mesh, strong_mesh), 4),
                    "silhouette_iou_guide_final":
                        round(silhouette_iou_fast(guide_mesh, final), 4)},
        "final_mesh": _stats(final),
        "proportions": {
            "height": round(height, 4),
            "width_over_height": round(float(hi[0] - lo[0]) / height, 4),
            "depth_over_height": round(float(hi[2] - lo[2]) / height, 4)},
        "turntable_frames": n_frames,
        "outputs": outputs,
        "timings_s": {**timings,
                      "total": round(time.time() - t_all, 3)},
        "nco_topology": nco_report,
        "gpu": "none, CPU only",
        "warnings": warnings,
        "honest_quality": [
            "Silhouette-envelope reconstruction, not a GPU generator: "
            "front silhouette/colour are the input's, depth is a "
            "thickness prior (depth/height in proportions), side "
            "profile is thin and prior-shaped.",
            "Back colour/shape come from SlushView-Human's hallucinated "
            f"az180 view ({views_source.get('model_px', '?')}px model, "
            "upscaled to 256px views); hair/back detail is washed out.",
            "Feather inject between CPU variants redistributes trust "
            "(guide silhouette vs strong form); it adds no new detail. "
            "Pass --guide-obj <TripoSR OBJ> for the real guide slot.",
            "Vertex colours only (no UV/texture); OBJ/STL/GLB carry "
            "the same mesh, STL drops colour by format.",
        ],
    }
    with open(os.path.join(out, "report.json"), "w") as f:
        json.dump(report, f, indent=2)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="slush-cpu",
        description="Picture -> SlushView-Human views -> CPU mesh -> "
                    "fused feather inject -> OBJ/STL/GLB + GIF + panel")
    ap.add_argument("picture")
    ap.add_argument("--out", default="slush-cpu-out")
    ap.add_argument("--views-dir",
                    help="pre-made view_azNNN.png dir (skip SlushView)")
    ap.add_argument("--weights",
                    help="SlushView-Human .pt weights (default: "
                         "slushview-human-96 96px weights when present, "
                         "else the old 64px weights)")
    ap.add_argument("--model-px", type=int,
                    help="SlushView-Human input resolution (default: "
                         "inferred from weights name, 96 for -96)")
    ap.add_argument("--guide-obj",
                    help="external guide OBJ (TripoSR draft slot); "
                         "default $SLUSH_TRIPOSR_OBJ or envelope variant")
    ap.add_argument("--guide", default="auto",
                    choices=["auto", "envelope", "hull"],
                    help="CPU variant used as guide when no --guide-obj")
    ap.add_argument("--strong", default="full",
                    choices=["full", "fused", "hull"])
    ap.add_argument("--ratio", type=float, default=0.35,
                    help="inject ratio r in [0,1]")
    ap.add_argument("--feather-method", default="fused",
                    choices=list(FEATHER_METHODS))
    ap.add_argument("--grid", type=int, nargs=3, default=[200, 184, 72],
                    metavar=("NY", "NX", "NZ"))
    ap.add_argument("--vote-min", type=int, default=7)
    ap.add_argument("--depth-scale", type=float, default=1.8,
                    help="thickness inflation for the full/strong variant")
    ap.add_argument("--smooth-iters", type=int, default=6)
    ap.add_argument("--no-variants", action="store_true",
                    help="skip exporting pre-feather variant OBJs")
    ap.add_argument("--nco-topology", action="store_true",
                    help="after the pipeline, run canonical NCO dense "
                         "topology (slushai2/nco.py) on model.obj "
                         "into OUT/nco/")
    ap.add_argument("--nco-mode", default="auto",
                    choices=["auto", "adaptive", "guide"],
                    help="NCO engine: auto/adaptive = residual "
                         "5120/20480 adaptive (CPU mesh), guide = "
                         "uniform Loop+P97 (smooth learned guide)")
    ap.add_argument("--nco-tiers", default="print_dense",
                    help="comma list of NCO tiers (draft,print_dense,"
                         "print_ready,print_ready_max)")
    a = ap.parse_args(argv)
    report = run_pipeline(
        a.picture, a.out, views_dir=a.views_dir, weights=a.weights,
        model_px=a.model_px,
        guide_obj=a.guide_obj, guide=a.guide, strong=a.strong,
        ratio=a.ratio, feather_method=a.feather_method,
        grid=tuple(a.grid), vote_min=a.vote_min,
        depth_scale=a.depth_scale,
        smooth_iters=a.smooth_iters,
        export_variants=not a.no_variants,
        nco_topology=a.nco_topology, nco_mode=a.nco_mode,
        nco_tiers=tuple(t.strip() for t in a.nco_tiers.split(",")
                        if t.strip()))
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
