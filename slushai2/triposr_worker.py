#!/usr/bin/env python3
"""TripoSR CPU worker — runs ONLY inside the TripoSR venv (torch present).

Invoked by slushai2.triposr_guide.run_guide as a subprocess so the main
pipeline python never needs torch. Injects a torchmcubes-compatible stub
backed by skimage.measure.marching_cubes before importing the vendor tsr
package: torchmcubes is not installed in the venv (git build failed,
2026-12-03) and its CPU build was the Mac extraction stall. The density
field, threshold and vertex colours are TripoSR's own; only the isosurface
extraction library differs (Lewiner marching cubes, topologically correct).

Prints one JSON line (last line of stdout) with timings + mesh metrics.
"""
import argparse
import json
import os
import sys
import time
import types


def install_marching_cubes_stub():
    """torchmcubes.marching_cubes(level, thresh) -> (verts, faces) tensors.

    Vendor contract (tsr/models/isosurface.py): level is a (res,res,res)
    float tensor, positive inside the object; returned verts are in voxel
    index coordinates, faces index into them. skimage returns exactly that.
    """
    import numpy as np
    import torch
    from skimage.measure import marching_cubes as sk_marching_cubes

    def marching_cubes(level, thresh=0.0):
        volume = level.detach().cpu().numpy().astype(np.float32)
        verts, faces, _normals, _values = sk_marching_cubes(
            volume, level=float(thresh), gradient_direction="descent",
            allow_degenerate=False)
        return (torch.from_numpy(np.ascontiguousarray(verts, dtype=np.float32)),
                torch.from_numpy(np.ascontiguousarray(faces, dtype=np.int64)))

    stub = types.ModuleType("torchmcubes")
    stub.marching_cubes = marching_cubes
    stub.__slushai_stub__ = "skimage.measure.marching_cubes"
    sys.modules["torchmcubes"] = stub


def remap_checkpoint_keys(ckpt):
    """transformers>=5 renamed ViT encoder keys; TripoSR's checkpoint uses
    the transformers 4.35 names it was saved with. Exact 1:1 rename, shapes
    verified by strict load afterwards — no weights are altered.
      encoder.layer.N.attention.attention.query -> layers.N.attention.q_proj
      ... key/value -> k_proj/v_proj, attention.output.dense -> o_proj,
      intermediate.dense -> mlp.fc1, output.dense -> mlp.fc2,
      layernorm_before/after keep their names under layers.N.
    """
    import re
    rules = [
        (r"\.encoder\.layer\.(\d+)\.attention\.attention\.query\.",
         r".layers.\1.attention.q_proj."),
        (r"\.encoder\.layer\.(\d+)\.attention\.attention\.key\.",
         r".layers.\1.attention.k_proj."),
        (r"\.encoder\.layer\.(\d+)\.attention\.attention\.value\.",
         r".layers.\1.attention.v_proj."),
        (r"\.encoder\.layer\.(\d+)\.attention\.output\.dense\.",
         r".layers.\1.attention.o_proj."),
        (r"\.encoder\.layer\.(\d+)\.intermediate\.dense\.",
         r".layers.\1.mlp.fc1."),
        (r"\.encoder\.layer\.(\d+)\.output\.dense\.",
         r".layers.\1.mlp.fc2."),
        (r"\.encoder\.layer\.(\d+)\.(layernorm_(?:before|after))\.",
         r".layers.\1.\2."),
    ]
    out, changed = {}, 0
    for key, value in ckpt.items():
        new = key
        for pattern, repl in rules:
            new = re.sub(pattern, repl, new)
        changed += new != key
        out[new] = value
    return out, changed


def load_model(TSR, weights_dir):
    """TSR.from_pretrained equivalent with checkpoint key remapping, so the
    venv's transformers 5.x can load the 4.35-era checkpoint strictly."""
    import torch
    from omegaconf import OmegaConf
    cfg = OmegaConf.load(os.path.join(weights_dir, "config.yaml"))
    OmegaConf.resolve(cfg)
    model = TSR(cfg)
    ckpt = torch.load(os.path.join(weights_dir, "model.ckpt"),
                      map_location="cpu")
    ckpt, remapped = remap_checkpoint_keys(ckpt)
    model.load_state_dict(ckpt, strict=True)
    return model, remapped


def main(argv=None):
    ap = argparse.ArgumentParser(prog="triposr_worker")
    ap.add_argument("image")
    ap.add_argument("out_obj")
    ap.add_argument("--vendor", required=True)
    ap.add_argument("--weights", required=True,
                    help="dir holding config.yaml + model.ckpt")
    ap.add_argument("--mc-resolution", type=int, default=128)
    ap.add_argument("--chunk-size", type=int, default=16384)
    a = ap.parse_args(argv)

    import torch
    torch.set_num_threads(os.cpu_count() or 4)

    install_marching_cubes_stub()
    sys.path.insert(0, a.vendor)
    from PIL import Image
    from tsr.system import TSR

    report = {"device": "cpu", "torch": torch.__version__,
              "mc_resolution": a.mc_resolution, "chunk_size": a.chunk_size,
              "marching_cubes_backend": "skimage (torchmcubes stub)"}

    t0 = time.time()
    model, remapped = load_model(TSR, a.weights)
    report["checkpoint_keys_remapped"] = remapped
    model.renderer.set_chunk_size(a.chunk_size)
    model.to("cpu")
    model.eval()
    report["load_seconds"] = round(time.time() - t0, 2)
    report["parameters"] = int(sum(p.numel() for p in model.parameters()))

    image = Image.open(a.image).convert("RGB")
    t0 = time.time()
    with torch.no_grad():
        scene_codes = model([image], device="cpu")
    report["inference_seconds"] = round(time.time() - t0, 2)

    t0 = time.time()
    meshes = model.extract_mesh(scene_codes, True, resolution=a.mc_resolution)
    report["extract_seconds"] = round(time.time() - t0, 2)
    mesh = meshes[0]

    # Winding: skimage and torchmcubes may disagree on face orientation.
    # A closed mesh with negative signed volume is inside-out; flip it.
    flipped = False
    try:
        if mesh.is_watertight and mesh.volume < 0:
            mesh.invert()
            flipped = True
    except Exception:
        pass
    report["faces_flipped_for_outward_normals"] = flipped
    report["raw_bounds_triposr_axes"] = [[float(x) for x in row]
                                         for row in mesh.bounds]
    # TripoSR exports with +X as up (head at +X, measured on the human
    # proof: extents 0.96 x 0.31 x 0.18). SlushAI meshes are Y-up
    # (mesh.scale_to_height_mm, inject silhouette), so rotate +90 deg
    # about Z: (x, y, z) -> (-y, x, z). Proper rotation, front stays +Z.
    import numpy as np
    rot = np.eye(4)
    rot[:3, :3] = [[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]]
    mesh.apply_transform(rot)
    report["orientation"] = "Y-up (rotated +90deg about Z from TripoSR +X-up)"

    os.makedirs(os.path.dirname(os.path.abspath(a.out_obj)), exist_ok=True)
    mesh.export(a.out_obj)

    try:
        components = len(mesh.split(only_watertight=False))
    except Exception:
        components = None
    report.update({
        "vertices": int(len(mesh.vertices)),
        "faces": int(len(mesh.faces)),
        "watertight": bool(mesh.is_watertight),
        "components": components,
        "bounds": [[float(x) for x in row] for row in mesh.bounds],
        "extents": [float(x) for x in mesh.extents],
        "volume": float(mesh.volume) if mesh.is_watertight else None,
        "vertex_colours": bool(getattr(mesh.visual, "vertex_colors", None) is not None),
        "out_obj": os.path.abspath(a.out_obj),
        "out_bytes": os.path.getsize(a.out_obj),
    })
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
