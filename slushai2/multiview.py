"""Auto multi-view side synthesis for SlushAI 2.0.

Printara gets all the sides by synthesizing left/right/back views from
one cleaned front reference before reconstruction. Ours, honestly:

- Synthesis (pool GPU): Zero123++ v1.2 primary — six consistent views
  in ONE tiled pass (azimuths 30/90/150/210/270/330 relative to front,
  elevations +20/-10, FOV 30), ~5GB VRAM, fits Colab T4 / Kaggle.
  Code Apache-2.0 but WEIGHTS CC-BY-NC-4.0: non-commercial only,
  flagged in every manifest. Commercial-clean fallback slot:
  Wonder3D (MIT, six views 256x256 + normals, azimuths
  0/45/90/180/-90/-45). SV3D/Era3D rejected: gated NC community
  license / AGPL + >=16GB. See MULTIVIEW.md for sources.
- Reconstruction consumer: Hunyuan3D-2mv takes LABELED front/back/
  left/right views (~6GB shape, Tencent Community License, EU/UK/
  South Korea excluded). Official TRELLIS.2 is single-image only;
  it keeps the front + TripoSR inject-guide path. Community
  multi-view TRELLIS.2 conditioning exists but is not official.
- Synthesized sides are GENERATED EVIDENCE, not true hidden-side
  sight. Every view carries provenance: uploaded vs synthesized,
  model, azimuth/elevation. The minor controller consistency-checks
  the set (silhouette proportions, colour, coverage vs front) and
  HOLDS instead of guessing on conflict. No driving-intelligence
  claim: Gary's equation / LLMBuilder 3.0 does not exist yet.
- GPU rule unchanged: pool only when worker lanes full, Colab first,
  Kaggle reserve, stop-and-gate, no idle.
"""
import json, os, shutil, subprocess
import numpy as np
from PIL import Image

CARDINAL = {  # azimuth degrees relative to front, our convention
    "front": 0, "right": 90, "back": 180, "left": 270,
}
# Zero123++ v1.2 fixed tile: 3 rows x 2 cols, row-major order.
ZERO123PP_TILES = [
    {"azimuth": 30, "elevation": 20}, {"azimuth": 90, "elevation": -10},
    {"azimuth": 150, "elevation": 20}, {"azimuth": 210, "elevation": -10},
    {"azimuth": 270, "elevation": 20}, {"azimuth": 330, "elevation": -10},
]
MODELS = {
    "zero123plus-v1.2": {"vram_gb": 5, "code_license": "Apache-2.0",
        "weights_license": "CC-BY-NC-4.0 (NON-COMMERCIAL ONLY)",
        "commercial_ok": False, "views": "6 tiled, one pass"},
    "wonder3d": {"vram_gb": None, "code_license": "MIT",
        "weights_license": "MIT (acknowledgement)",
        "commercial_ok": True, "views": "6 at 256x256 + normals"},
    "slushview-v0": {"vram_gb": 5, "code_license": "ours",
        "weights_license": "ours (own architecture, own data)",
        "commercial_ok": True,
        "views": "8 tiled 45deg steps, exact 90/180/270, + normals"},
}

class MultiviewUnavailable(RuntimeError): pass
class MultiviewHold(RuntimeError):
    """Controller held the view set instead of guessing."""
    def __init__(self, record):
        super().__init__("multiview HOLD: " + "; ".join(record["reasons"]))
        self.record = record

def split_zero123pp_tile(tile_png, outdir):
    """Split the 3x2 Zero123++ tile into six labeled view files."""
    im = Image.open(tile_png).convert("RGB")
    if im.width % 2 or im.height % 3:
        raise ValueError(f"tile {im.size} is not a 3x2 grid")
    w, h = im.width // 2, im.height // 3
    os.makedirs(outdir, exist_ok=True); views = []
    for i, cam in enumerate(ZERO123PP_TILES):
        r, c = divmod(i, 2)
        name = f"view_az{cam['azimuth']:03d}.png"
        im.crop((c*w, r*h, (c+1)*w, (r+1)*h)).save(os.path.join(outdir, name))
        views.append({"file": name, "azimuth": cam["azimuth"],
                      "elevation": cam["elevation"],
                      "provenance": "synthesized", "model": "zero123plus-v1.2"})
    return views

def _cardinal_map(views):
    """Nearest synthesized/uploaded view per cardinal slot. Zero123++
    has no exact 180 back: 150/210 flank it, flagged approximate —
    never silently relabeled as a true back view."""
    out = {}
    for slot, az in CARDINAL.items():
        best = min(views, key=lambda v: min(abs(v["azimuth"]-az),
                                            360-abs(v["azimuth"]-az)),
                   default=None)
        if best is None: out[slot] = None; continue
        off = min(abs(best["azimuth"]-az), 360-abs(best["azimuth"]-az))
        out[slot] = {"file": best["file"], "azimuth": best["azimuth"],
                     "provenance": best["provenance"],
                     "exact": off == 0, "off_by_degrees": off}
    return out

def build_manifest(cleaned_front, outdir, uploaded=None, synthesized=None,
                   model="zero123plus-v1.2"):
    """Manifest with per-view provenance. uploaded: {slot: path} for
    real photos of sides; synthesized: view dicts from a splitter."""
    os.makedirs(outdir, exist_ok=True)
    shutil.copy(cleaned_front, os.path.join(outdir, "front.png"))
    views = [{"file": "front.png", "azimuth": 0, "elevation": 0,
              "provenance": "uploaded", "model": None}]
    for slot, path in (uploaded or {}).items():
        if slot not in CARDINAL or slot == "front":
            raise ValueError(f"bad uploaded view slot {slot!r}")
        name = f"{slot}.png"
        # frame uploaded sides exactly like the front, or framing
        # differences alone would trip the consistency controller
        from .cleanup import clean_reference
        clean_reference(path, os.path.join(outdir, name))
        views.append({"file": name, "azimuth": CARDINAL[slot],
                      "elevation": 0, "provenance": "uploaded", "model": None})
    views += list(synthesized or [])
    m = {"views": views, "cardinal": _cardinal_map(views),
         "synthesis_model": model if synthesized else None,
         "model_info": MODELS.get(model) if synthesized else None,
         "honest_note": "synthesized sides are generated evidence, "
                        "not true hidden-side sight"}
    json.dump(m, open(os.path.join(outdir, "multiview.json"), "w"), indent=2)
    return m

def synthesize(cleaned_front, outdir, model="zero123plus-v1.2", steps=None, seed=0):
    """Local-first, pool-fallback (Gary 2026-12-07 local env):
    1) local view cache (hash of cleaned front) — milliseconds
    2) local CPU synthesis (local_multiview, quantized diffusers)
    3) pool runner SLUSHAI_MULTIVIEW_CMD (Colab/Kaggle GPU)
    Runner contract: CMD front.png outdir -> writes tile.png
    (Zero123++ 3x2) or view_azNNN.png files into outdir.
    Raises honestly when nothing is available — no faked views.
    SLUSHAI_MULTIVIEW_LOCAL=off skips local (pool-only)."""
    os.makedirs(outdir, exist_ok=True)
    local_meta = None
    if os.environ.get("SLUSHAI_MULTIVIEW_LOCAL") != "off":
        from .local_multiview import synthesize_local
        try:
            local_meta = synthesize_local(cleaned_front, outdir, model, steps, seed)
        except MultiviewUnavailable:
            local_meta = None  # fall through to pool
    if local_meta is None:
        cmd = os.environ.get("SLUSHAI_MULTIVIEW_CMD")
        if not cmd or not shutil.which(cmd.split()[0]):
            raise MultiviewUnavailable(
                "no multi-view synthesis available: local cache miss "
                "and no local CPU env (local-env/setup.sh), and no "
                "pool runner SLUSHAI_MULTIVIEW_CMD configured")
        subprocess.run(cmd.split() + [cleaned_front, outdir], check=True)
    tile = os.path.join(outdir, "tile.png")
    source = (local_meta or {}).get("source", "pool_gpu")
    cache = (local_meta or {}).get("cache")
    if os.path.exists(tile):
        views = split_zero123pp_tile(tile, outdir)
        for v in views:
            v["source"] = source; v["cache"] = cache
        return views
    views = []
    for name in sorted(os.listdir(outdir)):
        if name.startswith("view_az") and name.endswith(".png"):
            az = int(name[7:10])
            views.append({"file": name, "azimuth": az, "elevation": 0,
                          "provenance": "synthesized", "model": model,
                          "source": source, "cache": cache})
    if not views:
        raise MultiviewUnavailable("synthesis runner produced no views")
    return views

def view_signals(path):
    """Plain per-view signals: subject coverage, silhouette proportions,
    mean subject colour. Background = corner colour (cleanup style)."""
    im = Image.open(path).convert("RGB"); a = np.asarray(im).astype(np.int16)
    corners = np.stack([a[0,0], a[0,-1], a[-1,0], a[-1,-1]])
    bg = np.median(corners, axis=0)
    mask = np.sqrt(((a-bg)**2).sum(axis=2)) > 40
    if mask.sum() < 50:
        return {"subject_pixels": int(mask.sum()), "empty": True}
    ys, xs = np.where(mask)
    h, w = ys.max()-ys.min()+1, xs.max()-xs.min()+1
    return {"subject_pixels": int(mask.sum()), "empty": False,
            "coverage": round(float(mask.mean()), 4),
            "height_frac": round(float(h/a.shape[0]), 4),
            "width_frac": round(float(w/a.shape[1]), 4),
            "aspect_h_w": round(float(h/max(w,1)), 4),
            "centroid": [round(float(xs.mean()/a.shape[1]),4),
                         round(float(ys.mean()/a.shape[0]),4)],
            "mean_colour": [round(float(c),1) for c in a[mask].mean(axis=0)]}

def consistency(manifest, outdir):
    """Minor-controller check of the view set vs the front reference.
    Two agreeing sources (proportions + colour/coverage) fuse; an
    egregious conflict holds instead of guessing. Thresholds are
    generous: a real back legitimately differs in colour/width, but
    height, coverage and colour family must stay the same object."""
    sig = {v["file"]: view_signals(os.path.join(outdir, v["file"]))
           for v in manifest["views"]}
    front = sig["front.png"]; checks, reasons = [], []
    def check(name, verdict, detail):
        checks.append({"name": name, "verdict": verdict, "detail": detail})
    if front.get("empty"):
        check("front", "conflict", "front reference has no subject")
    for slot in ("left", "right", "back"):
        c = manifest["cardinal"].get(slot)
        if not c:
            check(slot, "conflict", f"no {slot} view in set"); continue
        s = sig[c["file"]]
        if s.get("empty"):
            check(slot, "conflict", f"{slot} view ({c['file']}) is empty"); continue
        hr = s["height_frac"] / max(front["height_frac"], 1e-9)
        cr = s["coverage"] / max(front["coverage"], 1e-9)
        cd = float(np.linalg.norm(np.array(s["mean_colour"]) -
                                  np.array(front["mean_colour"]))) / 441.7
        bad = []
        if not 0.55 <= hr <= 1.8: bad.append(f"height ratio {hr:.2f}")
        if not 0.25 <= cr <= 4.0: bad.append(f"coverage ratio {cr:.2f}")
        if cd > 0.45: bad.append(f"colour distance {cd:.2f}")
        if bad:
            check(slot, "conflict",
                  f"{slot} disagrees with front: " + ", ".join(bad))
        else:
            check(slot, "agree",
                  f"{slot} height {hr:.2f}x coverage {cr:.2f}x colour {cd:.2f}"
                  + ("" if c["exact"] else
                     f" (azimuth {c['azimuth']} approx, off {c['off_by_degrees']}deg)"))
    conflict = any(c["verdict"] == "conflict" for c in checks)
    if conflict:
        reasons.append("view set conflicts with front reference; "
                       "holding instead of guessing")
    else:
        reasons.append("left/right/back agree with front on proportions, "
                       "coverage and colour family")
    return {"action": "hold" if conflict else "fuse", "checks": checks,
            "signals": sig, "reasons": reasons,
            "intelligence": "minor controller only; no driving intelligence claimed"}
