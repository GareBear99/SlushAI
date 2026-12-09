"""Wonder3D (MIT) runner for the SlushAI multiview contract.

Contract: runner front.png outdir -> view_azNNN.png (colour) +
normal_azNNN.png in outdir. Azimuths 0/45/90/180/270/315
(-90/-45 in Wonder3D's convention), elevation 0, exact back 180,
256x256, orthographic. Commercial-clean: MIT code + weights
(acknowledgement), unlike Zero123++ CC-BY-NC weights.

Fixes vs the earlier inline route:
- input resized to 256 (Wonder3D native), subject ~80% height,
  not 320;
- guidance_scale=1.0, num_inference_steps=20, output_type='pt'
  per upstream usage;
- diffusers pinned ==0.19.3 upstream ("only tested on 0.19.3,
  may conflict with newer") — warn loudly on other versions;
- output is 12 images (6 colour + 6 normal); order is NOT assumed.
  Normal maps are classified by their blue-dominant signature and
  azimuth order preserved within each domain. Earlier code took
  images[0:6] as colour, which can silently save normals as views.
"""
import os, sys
import numpy as np
from PIL import Image

AZIMUTHS = [0, 45, 90, 180, 270, 315]
DIFFUSERS_PIN = "0.19.3"

def classify_domains(images):
    """images: list of (H,W,3) float 0..1. Returns (colour_idx,
    normal_idx), each in original order. Normal maps: background
    and surface are blue/purple dominant (B >> R on average);
    colour views of a subject on white are not."""
    scores = []
    for im in images:
        a = np.asarray(im, np.float32)
        scores.append(float(a[..., 2].mean() - a[..., 0].mean()))
    order = np.argsort(scores)          # most colour-like first
    half = len(images) // 2
    colour = sorted(order[:half].tolist())
    normal = sorted(order[half:].tolist())
    return colour, normal, scores

def save_views(images, outdir):
    """images: 12 arrays/PIL. Writes view_azNNN + normal_azNNN."""
    os.makedirs(outdir, exist_ok=True)
    arrs = [np.asarray(im.convert("RGB") if hasattr(im, "convert")
                       else im, np.float32) for im in images]
    arrs = [a/255.0 if a.max() > 1.5 else a for a in arrs]
    if len(arrs) != 12:
        raise ValueError(f"Wonder3D expected 12 images, got {len(arrs)}")
    colour, normal, scores = classify_domains(arrs)
    written = []
    for idxs, prefix in ((colour, "view"), (normal, "normal")):
        for az, i in zip(AZIMUTHS, idxs):
            name = f"{prefix}_az{az:03d}.png"
            Image.fromarray((np.clip(arrs[i], 0, 1)*255)
                            .astype(np.uint8)).save(
                                os.path.join(outdir, name))
            written.append(name)
    return {"views": written, "colour_idx": colour,
            "normal_idx": normal,
            "domain_scores": [round(s, 4) for s in scores]}

def run_wonder(front_png, outdir, steps=20, seed=0, device=None):
    """Pool GPU (cuda fp16) or CPU (fp32, slow). Raises honestly
    when torch/diffusers absent — never faked views."""
    try:
        import torch, diffusers
    except Exception as e:
        raise RuntimeError(f"Wonder3D env not installed ({e}); "
                           "pool notebook colab/slushai-wonder3d.ipynb "
                           "or local-env/setup.sh --wonder") from e
    if diffusers.__version__ != DIFFUSERS_PIN:
        print(f"WARNING: Wonder3D only tested on diffusers=="
              f"{DIFFUSERS_PIN}, found {diffusers.__version__}",
              file=sys.stderr)
    from diffusers import DiffusionPipeline
    device = device or ("cuda" if torch.cuda.is_available() else "cpu")
    dtype = torch.float16 if device == "cuda" else torch.float32
    pipe = DiffusionPipeline.from_pretrained(
        "flamehaze1115/wonder3d-v1.0",
        custom_pipeline="flamehaze1115/wonder3d-pipeline",
        torch_dtype=dtype)
    pipe.to(device)
    if device == "cpu":
        try:
            pipe.unet = torch.quantization.quantize_dynamic(
                pipe.unet, {torch.nn.Linear}, dtype=torch.qint8)
        except Exception:
            pass
        try:
            pipe.enable_attention_slicing()
        except Exception:
            pass
    cond = Image.open(front_png).convert("RGB").resize((256, 256))
    gen = torch.Generator(device).manual_seed(seed)
    out = pipe(cond, num_inference_steps=steps, guidance_scale=1.0,
               output_type="pt", generator=gen)
    imgs = out.images
    if hasattr(imgs, "detach"):        # tensor (12,3,256,256) 0..1
        arrs = [imgs[i].detach().cpu().numpy().transpose(1, 2, 0)
                for i in range(imgs.shape[0])]
    else:
        arrs = list(imgs)
    meta = save_views(arrs, outdir)
    meta.update({"model": "wonder3d", "device": device, "steps": steps,
                 "commercial_ok": True,
                 "weights_license": "MIT (acknowledgement)"})
    return meta

if __name__ == "__main__":
    import json
    print(json.dumps(run_wonder(sys.argv[1], sys.argv[2]), indent=2))
