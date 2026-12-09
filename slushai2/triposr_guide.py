"""TripoSR CPU guide path — the local draft/guide generator for inject ratio.

Wires the TripoSR copy + weights + venv that already exist on this machine
into SlushAI 2.0, instead of requiring a hand-set SLUSHAI_TRIPOSR_CMD:

  weights : stabilityai/TripoSR HF cache snapshot (model.ckpt + config.yaml)
            or $SLUSHAI_TRIPOSR_WEIGHTS (a dir holding both files)
  vendor  : TripoSR source tree (tsr/ package)
            or $SLUSHAI_TRIPOSR_VENDOR
  python  : a venv python with torch CPU + skimage + trimesh + transformers
            or $SLUSHAI_TRIPOSR_PYTHON

Marching cubes: the vendor code imports torchmcubes, which is not installed
here (its git build failed in the venv; see slushai-sculpt report 2026-12-03)
and whose CPU build was the Mac extraction stall. The worker therefore
injects a torchmcubes-compatible stub backed by
skimage.measure.marching_cubes (Lewiner, topologically correct) before
importing tsr. No vendor files are modified, no build is needed, and the
density field / threshold / vertex colours are exactly TripoSR's own.

Background removal: rembg/onnxruntime is not usable in the venv, so the
input is prepared here instead — subject mask (saturation/darkness, which
separates a subject from a neutral grey/white studio background + floor,
with a corner-colour fallback), largest component, square canvas,
foreground ratio 0.85, composited on 0.5 grey (TripoSR's own convention
in run.py). Vertex-colour mesh out; no texture bake (xatlas absent, and a
guide mesh does not need it).

Honesty: probe() reports every missing piece by name; run_guide() raises
TripoSRUnavailable listing the exact blockers instead of faking a mesh.
The worker runs with HF_HUB_OFFLINE=1, so a run never silently downloads.
"""
import glob
import json
import math
import os
import subprocess
import sys
import time

HOME = os.path.expanduser("~")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TripoSRUnavailable(RuntimeError):
    def __init__(self, blockers):
        self.blockers = list(blockers)
        super().__init__("TripoSR CPU guide unavailable: " + "; ".join(self.blockers))


def _first_existing(candidates):
    for c in candidates:
        if c and os.path.exists(c):
            return c
    return None


def _weights_dir():
    env = os.environ.get("SLUSHAI_TRIPOSR_WEIGHTS")
    if env:
        return env if os.path.isdir(env) else None
    roots = []
    if os.environ.get("HF_HOME"):
        roots.append(os.path.join(os.environ["HF_HOME"], "hub"))
    roots.append(os.path.join(HOME, ".cache", "huggingface", "hub"))
    for root in roots:
        snaps = sorted(glob.glob(os.path.join(
            root, "models--stabilityai--TripoSR", "snapshots", "*")))
        for snap in snaps:
            if (os.path.exists(os.path.join(snap, "model.ckpt"))
                    and os.path.exists(os.path.join(snap, "config.yaml"))):
                return snap
    return None


def _vendor_dir():
    env = os.environ.get("SLUSHAI_TRIPOSR_VENDOR")
    if env:
        return env if os.path.isdir(os.path.join(env, "tsr")) else None
    return _first_existing([
        os.path.join(ROOT, "vendors", "TripoSR"),
        os.path.join(HOME, "workspace", "slushai-repo-check", "vendors", "TripoSR"),
        os.path.join(HOME, "workspace", "TripoSR"),
    ])


def _python():
    env = os.environ.get("SLUSHAI_TRIPOSR_PYTHON")
    if env:
        return env if os.path.exists(env) else None
    return _first_existing([
        os.path.join(ROOT, ".venv-cpu", "bin", "python"),
        os.path.join(HOME, "workspace", "slushai-sculpt", "triposr-venv", "bin", "python"),
        os.path.join(ROOT, ".venv", "bin", "python"),
    ])


def _site_packages(python):
    """site-packages dirs for a venv python, without running it."""
    if not python:
        return []
    venv = os.path.dirname(os.path.dirname(os.path.realpath(python))) \
        if os.path.basename(os.path.dirname(python)) == "bin" else None
    # python may be a symlink into /usr/bin; the venv root is the link's home
    venv = os.path.dirname(os.path.dirname(os.path.abspath(python)))
    return sorted(glob.glob(os.path.join(venv, "lib", "python*", "site-packages")))


def _pkg_present(python, name):
    for sp in _site_packages(python):
        if os.path.isdir(os.path.join(sp, name)):
            return True
    return False


REQUIRED_PKGS = ("torch", "skimage", "trimesh", "transformers", "einops", "omegaconf")


def probe():
    """What is actually here, and exactly what is missing if anything is."""
    weights, vendor, python = _weights_dir(), _vendor_dir(), _python()
    blockers = []
    if not weights:
        blockers.append("weights: no stabilityai/TripoSR snapshot "
                        "(model.ckpt+config.yaml) in HF cache; "
                        "set SLUSHAI_TRIPOSR_WEIGHTS")
    if not vendor:
        blockers.append("vendor code: no TripoSR source tree (tsr/) found; "
                        "set SLUSHAI_TRIPOSR_VENDOR")
    pkgs = {}
    if not python:
        blockers.append("python: no TripoSR venv found; set SLUSHAI_TRIPOSR_PYTHON")
    else:
        for name in REQUIRED_PKGS:
            pkgs[name] = _pkg_present(python, name)
            if not pkgs[name]:
                blockers.append(f"venv package missing: {name} (in {python})")
    ckpt_bytes = None
    if weights:
        try:
            ckpt_bytes = os.path.getsize(os.path.join(weights, "model.ckpt"))
        except OSError:
            pass
    return {
        "available": not blockers,
        "blockers": blockers,
        "python": python,
        "vendor": vendor,
        "weights": weights,
        "weights_bytes": ckpt_bytes,
        "packages": pkgs,
        "torchmcubes": _pkg_present(python, "torchmcubes") if python else False,
        "marching_cubes_backend": "skimage.measure.marching_cubes (Lewiner) "
                                  "via torchmcubes-compatible stub",
        "device": "cpu",
    }


def prepare_input(src, out, size=512, foreground_ratio=0.85):
    """Subject on 0.5-grey square canvas, TripoSR input convention.

    Mask: saturation (max-min channel) or darkness separates a subject from
    a neutral studio background/floor where corner-colour distance fails
    (the floor is a different grey than the wall, so it reads as subject).
    Falls back to corner-colour distance when that mask is implausible.
    """
    import numpy as np
    from PIL import Image

    im = Image.open(src).convert("RGB")
    a = np.asarray(im).astype(np.int16)
    sat = a.max(axis=2) - a.min(axis=2)
    lum = a.mean(axis=2)
    mask = (sat > 12) | (lum < 180)
    method = "saturation_or_dark"
    frac = float(mask.mean())
    if frac < 0.005 or frac > 0.6:
        corners = np.stack([a[0, 0], a[0, -1], a[-1, 0], a[-1, -1]])
        bg = np.median(corners, axis=0)
        mask = np.sqrt(((a - bg) ** 2).sum(axis=2)) > 40
        method = "corner_colour_fallback"
    try:
        from scipy import ndimage
        mask = ndimage.binary_closing(mask, np.ones((3, 3)))
        lab, n = ndimage.label(mask)
        if n:
            sizes = ndimage.sum_labels(mask, lab, range(1, n + 1))
            mask = lab == (1 + int(np.argmax(sizes)))
        mask = ndimage.binary_fill_holes(mask)
    except ImportError:
        pass
    if mask.sum() < 100:
        raise ValueError(f"no subject found in {src}")
    ys, xs = np.where(mask)
    y0, y1, x0, x1 = int(ys.min()), int(ys.max()) + 1, int(xs.min()), int(xs.max()) + 1
    crop = np.asarray(im)[y0:y1, x0:x1].astype(np.float32)
    cmask = mask[y0:y1, x0:x1][..., None].astype(np.float32)
    # composite subject on 0.5 grey before resizing (run.py convention)
    comp = crop * cmask + 127.5 * (1.0 - cmask)
    subject = Image.fromarray(comp.astype(np.uint8))
    scale = (size * foreground_ratio) / max(subject.width, subject.height)
    subject = subject.resize(
        (max(1, round(subject.width * scale)), max(1, round(subject.height * scale))),
        Image.LANCZOS)
    canvas = Image.new("RGB", (size, size), (128, 128, 128))
    canvas.paste(subject, ((size - subject.width) // 2, (size - subject.height) // 2))
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    canvas.save(out)
    return {"out": out, "method": method, "subject_pixels": int(mask.sum()),
            "bbox": [x0, y0, x1, y1], "size": size,
            "foreground_ratio": foreground_ratio,
            "subject_px_in_canvas": [subject.width, subject.height]}


def run_guide(image, out_obj, mc_resolution=128, chunk_size=16384,
              timeout=1800, threads=None):
    """Run TripoSR on CPU; write guide OBJ (vertex colours) + return report.

    Raises TripoSRUnavailable with the exact blockers when the local
    weights/code/venv are not all present. Never fakes a mesh.
    """
    info = probe()
    if not info["available"]:
        raise TripoSRUnavailable(info["blockers"])
    out_obj = os.path.abspath(out_obj)
    os.makedirs(os.path.dirname(out_obj), exist_ok=True)
    prepared = os.path.join(os.path.dirname(out_obj), "triposr-input.png")
    prep = prepare_input(image, prepared)
    worker = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "triposr_worker.py")
    cmd = [info["python"], worker, prepared, out_obj,
           "--vendor", info["vendor"], "--weights", info["weights"],
           "--mc-resolution", str(int(mc_resolution)),
           "--chunk-size", str(int(chunk_size))]
    env = dict(os.environ)
    env["HF_HUB_OFFLINE"] = "1"          # cached weights only, no downloads
    env["TRANSFORMERS_OFFLINE"] = "1"
    nthreads = str(threads or os.cpu_count() or 4)
    for var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        env[var] = nthreads
    t0 = time.time()
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          timeout=timeout, env=env)
    wall = time.time() - t0
    if proc.returncode != 0 or not os.path.exists(out_obj):
        tail = [ln[:300] for ln in (proc.stdout + "\n" + proc.stderr).strip().splitlines()[-25:]]
        raise TripoSRUnavailable(
            [f"worker exit {proc.returncode}"] + tail)
    worker_report = None
    for line in reversed(proc.stdout.strip().splitlines()):
        try:
            worker_report = json.loads(line)
            break
        except ValueError:
            continue
    from .mesh import load_obj, stats
    mesh_stats = stats(load_obj(out_obj))
    return {
        "guide_obj": out_obj,
        "source_image": os.path.abspath(image),
        "prepared_input": prep,
        "mc_resolution": int(mc_resolution),
        "chunk_size": int(chunk_size),
        "device": "cpu",
        "wall_seconds": round(wall, 2),
        "probe": {k: info[k] for k in
                  ("python", "vendor", "weights", "weights_bytes",
                   "marching_cubes_backend")},
        "worker": worker_report,
        "mesh": mesh_stats,
        "role": "TripoSR draft/guide for inject ratio (not final quality)",
    }


def load_obj_colours(path):
    """Vertices, faces, per-vertex colours (0-255) from a TripoSR OBJ."""
    import numpy as np
    verts, cols, faces = [], [], []
    for line in open(path):
        p = line.split()
        if not p:
            continue
        if p[0] == "v":
            verts.append([float(x) for x in p[1:4]])
            cols.append([float(x) * 255.0 for x in p[4:7]]
                        if len(p) >= 7 else [180.0, 180.0, 180.0])
        elif p[0] == "f":
            faces.append([int(x.split("/")[0]) - 1 for x in p[1:4]])
    return np.array(verts), np.array(faces), np.array(cols)


def render_views(obj_path, azimuths=(0, 40, 90, 180), width=500, height=640):
    """Vertex-splat renders (painter's order) at the given azimuths.

    TripoSR OBJ is Y-up; azimuth 0 looks along -Z at the front the model
    inferred from the input image. Colours are the mesh's vertex colours.
    """
    import numpy as np
    from PIL import Image

    verts, faces, cols = load_obj_colours(obj_path)
    vn = np.zeros_like(verts)
    fn = np.cross(verts[faces[:, 1]] - verts[faces[:, 0]],
                  verts[faces[:, 2]] - verts[faces[:, 0]])
    for i in range(3):
        np.add.at(vn, faces[:, i], fn)
    vn /= (np.linalg.norm(vn, axis=1, keepdims=True) + 1e-9)
    centre = (verts.min(0) + verts.max(0)) / 2.0
    extent = float((verts.max(0) - verts.min(0)).max()) or 1.0
    v = (verts - centre) / extent          # longest axis -> [-0.5, 0.5]
    images = {}
    for az in azimuths:
        a = math.radians(az)
        u = v[:, 0] * math.cos(a) + v[:, 2] * math.sin(a)
        depth = -v[:, 0] * math.sin(a) + v[:, 2] * math.cos(a)
        cam = np.array([math.sin(a), 0.25, math.cos(a)])
        cam /= np.linalg.norm(cam)
        shade = 0.62 + 0.5 * np.clip(np.abs(vn @ cam), 0, 1)
        px = ((u + 0.56) / 1.12 * (width - 1)).astype(int)
        py = ((0.56 - v[:, 1]) / 1.12 * (height - 1)).astype(int)
        img = np.tile(np.array([16.0, 16, 22]), (height, width, 1))
        r = 2 if len(v) < 60000 else 1
        for i in np.argsort(depth):
            x, y = px[i], py[i]
            if r <= x < width - r and r <= y < height - r:
                img[y - r:y + r + 1, x - r:x + r + 1] = cols[i] * shade[i]
        images[az] = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))
    return images
