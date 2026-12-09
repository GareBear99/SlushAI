"""Local CPU multi-view environment for SlushAI (Gary, 2026-12-07:
"not if we setup an environment for it" / "proceed until you have
that working ... keep up with slush ai").

Local-first, pool-fallback: synthesize() in multiview.py tries this
module before the SLUSHAI_MULTIVIEW_CMD pool runner.

How it works without a GPU:
- View cache keyed by SHA-256 of the cleaned front reference +
  model + steps + seed. A reference synthesizes ONCE; every later
  run is a local cache hit in milliseconds, no GPU, no pool.
  Cache entries carry provenance (local_cpu vs pool_seed) — a
  pool-seeded entry is never relabeled as locally synthesized.
- First synthesis on CPU: Zero123++ v1.2 (weights CC-BY-NC-4.0,
  NON-COMMERCIAL gate) or Wonder3D (MIT, commercial-clean) via
  diffusers, dynamic-int8-quantized Linear layers, attention
  slicing, bounded threads. Honest cost: SD-class diffusion on
  CPU is minutes-to-tens-of-minutes per tile and needs ~6-10GB
  RAM fp32 (less quantized); the pool T4 did the avatar tile in
  36.7s. Cache is what makes local push-to-start practical.
- No torch/diffusers installed -> MultiviewUnavailable with the
  setup command, never faked views. Setup: local-env/setup.sh
  (Intel Mac instructions: local-env/MAC-INTEL.md).
"""
import hashlib, json, os, shutil, time

CACHE_ENV = "SLUSHAI_VIEW_CACHE"
MODELS = {
    "zero123plus-v1.2": {
        "hf": "sudo-ai/zero123plus-v1.2",
        "custom_pipeline": "sudo-ai/zero123plus-pipeline",
        "weights_license": "CC-BY-NC-4.0 (NON-COMMERCIAL ONLY)",
        "commercial_ok": False, "default_steps": 28},
    "wonder3d": {
        "hf": "flamehaze1115/wonder3d-v1.0",
        "custom_pipeline": "flamehaze1115/wonder3d-pipeline",
        "weights_license": "MIT (acknowledgement)",
        "commercial_ok": True, "default_steps": 20},
    "slushview-v0": {
        "hf": None, "custom_pipeline": None,
        "weights_license": "ours (own architecture, own data)",
        "commercial_ok": True, "default_steps": 8},
}

def cache_dir():
    return os.environ.get(CACHE_ENV) or os.path.expanduser(
        "~/.cache/slushai/views")

def cache_key(cleaned_front, model="zero123plus-v1.2", steps=None, seed=0):
    h = hashlib.sha256()
    h.update(open(cleaned_front, "rb").read())
    h.update(f"|{model}|{steps or MODELS[model]['default_steps']}|{seed}"
             .encode())
    return h.hexdigest()

def _entry(key):
    return os.path.join(cache_dir(), key)

def cache_lookup(cleaned_front, outdir, model="zero123plus-v1.2",
                 steps=None, seed=0):
    """Copy cached tile/views into outdir. Returns meta dict or None."""
    key = cache_key(cleaned_front, model, steps, seed)
    src = _entry(key)
    meta_p = os.path.join(src, "cache-meta.json")
    if not os.path.exists(meta_p):
        return None
    meta = json.load(open(meta_p))
    os.makedirs(outdir, exist_ok=True)
    for name in os.listdir(src):
        if name.endswith(".png"):
            shutil.copy(os.path.join(src, name),
                        os.path.join(outdir, name))
    meta = dict(meta, cache="hit", cache_key=key)
    return meta

def cache_store(cleaned_front, viewdir, model="zero123plus-v1.2",
                steps=None, seed=0, source="local_cpu", extra=None):
    key = cache_key(cleaned_front, model, steps, seed)
    dst = _entry(key)
    os.makedirs(dst, exist_ok=True)
    for name in os.listdir(viewdir):
        if name.endswith(".png") and name != "front.png":
            shutil.copy(os.path.join(viewdir, name),
                        os.path.join(dst, name))
    meta = {"cache_key": key, "model": model, "source": source,
            "steps": steps or MODELS[model]["default_steps"],
            "seed": seed, "stored_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "weights_license": MODELS[model]["weights_license"],
            "commercial_ok": MODELS[model]["commercial_ok"]}
    if extra:
        meta.update(extra)
    json.dump(meta, open(os.path.join(dst, "cache-meta.json"), "w"),
              indent=2)
    return meta

def cpu_runtime_available():
    try:
        import torch, diffusers  # noqa
        return True, f"torch {torch.__version__} diffusers {diffusers.__version__}"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"

def synthesize_cpu(cleaned_front, outdir, model="zero123plus-v1.2",
                   steps=None, seed=0):
    """First-synthesis on CPU. Raises MultiviewUnavailable honestly
    when the local environment is not installed."""
    from .multiview import MultiviewUnavailable
    if model == "slushview-v0":
        ok, detail = True, "numpy proof runner"
    else:
        ok, detail = cpu_runtime_available()
    if not ok:
        raise MultiviewUnavailable(
            "local CPU multi-view env not installed "
            f"({detail}); run local-env/setup.sh "
            "(Intel Mac: local-env/MAC-INTEL.md), or use pool runner")
    if model == "slushview-v0":
        # ours: numpy proof runner today, int8 distilled student later;
        # no torch needed, commercial-clean, cache still applies
        import sys as _sys
        _sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
        from slushview.runner import synthesize as _sv
        t0 = time.time()
        meta = _sv(cleaned_front, outdir)
        return {"source": "local_cpu", "model": model,
                "steps": steps or MODELS[model]["default_steps"],
                "seconds": round(time.time() - t0, 3),
                "slushview_source": meta["source"]}
    if model == "wonder3d":
        from .wonder_runner import run_wonder
        t0 = time.time()
        meta = run_wonder(cleaned_front, outdir,
                          steps=steps or MODELS[model]["default_steps"],
                          seed=seed, device="cpu")
        return {"source": "local_cpu", "model": model,
                "steps": meta["steps"],
                "seconds": round(time.time() - t0, 1)}
    import torch
    from diffusers import DiffusionPipeline, EulerAncestralDiscreteScheduler
    from PIL import Image
    spec = MODELS[model]
    steps = steps or spec["default_steps"]
    torch.set_num_threads(max(1, (os.cpu_count() or 4) - 1))
    t0 = time.time()
    pipe = DiffusionPipeline.from_pretrained(
        spec["hf"], custom_pipeline=spec["custom_pipeline"],
        torch_dtype=torch.float32)
    if model.startswith("zero123"):
        pipe.scheduler = EulerAncestralDiscreteScheduler.from_config(
            pipe.scheduler.config, timestep_spacing="trailing")
    pipe.to("cpu")
    # dynamic int8 on Linear layers: the CPU memory/speed lever that
    # does not change the model architecture or outputs' provenance
    try:
        pipe.unet = torch.quantization.quantize_dynamic(
            pipe.unet, {torch.nn.Linear}, dtype=torch.qint8)
    except Exception:
        pass  # quantization is an optimization, never a gate
    try:
        pipe.enable_attention_slicing()
    except Exception:
        pass
    cond = Image.open(cleaned_front).convert("RGB").resize((320, 320))
    gen = torch.Generator("cpu").manual_seed(seed)
    result = pipe(cond, num_inference_steps=steps, generator=gen)
    os.makedirs(outdir, exist_ok=True)
    img = result.images[0]
    img.save(os.path.join(outdir, "tile.png"))
    return {"source": "local_cpu", "model": model, "steps": steps,
            "seconds": round(time.time() - t0, 1)}

def synthesize_local(cleaned_front, outdir, model="zero123plus-v1.2",
                     steps=None, seed=0):
    """Cache-first local synthesis. Returns (meta) and leaves
    tile.png / view_azNNN.png in outdir for multiview.synthesize
    to split/label. Raises MultiviewUnavailable on cache miss
    without a CPU runtime."""
    hit = cache_lookup(cleaned_front, outdir, model, steps, seed)
    if hit:
        return hit
    meta = synthesize_cpu(cleaned_front, outdir, model, steps, seed)
    stored = cache_store(cleaned_front, outdir, model, steps, seed,
                         source="local_cpu",
                         extra={"seconds": meta["seconds"]})
    return dict(stored, cache="miss-synthesized")

def status():
    ok, detail = cpu_runtime_available()
    entries = []
    d = cache_dir()
    if os.path.isdir(d):
        for k in sorted(os.listdir(d)):
            mp = os.path.join(d, k, "cache-meta.json")
            if os.path.exists(mp):
                entries.append(json.load(open(mp)))
    return {"local_cpu_runtime": ok, "runtime_detail": detail,
            "cache_dir": d, "cache_entries": len(entries),
            "entries": entries,
            "models": {k: {"weights_license": v["weights_license"],
                           "commercial_ok": v["commercial_ok"]}
                       for k, v in MODELS.items()},
            "order": "local cache -> local CPU -> pool GPU fallback"}
