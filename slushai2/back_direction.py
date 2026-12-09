"""Theorized back direction + feather upscale for SlushAI.

Gary's direction (2026-12-09): get the blocky back direction
*theorized, not assumed* first -- a back that is not a second front --
then the feathering components can upscale the blocky model; they
cannot fix both faces being front. Something like Zero123++ then
finishes the upscale views.

Why this module exists: SlushView-Human views read front at every
azimuth (az090/180/270 still show face/breast features), so the CPU
mesh inherited front features on its back (measured: back-facing
vertices carry ~16x the pink front-feature fraction of front-facing
ones). Feathering a front-front mesh only sharpens the error.

Theorized back, from anatomy + the front picture, not from the
hallucinated az180 view:
- hair mass covers the back of the head and falls over the upper
  back (colour sampled from the front picture's hair, dark);
- no face, no breast features on the back (front-feature colour is
  feathered out to skin);
- spine groove down the centre back, shoulder-blade pair, gluteal
  pair, calf pair: signed displacements along the surface normal,
  each a Gaussian component in (height band, lateral offset);
- front-feature protrusions mirrored onto the back are flattened
  toward the graph-smoothed surface before the components apply.

Every component is multiplied by a per-vertex feather weight
w_back (normal-facing, graph-smoothed, same machinery as
feather.py), so the theorized back fades at the rim instead of
tearing a seam, and the known front is untouched (w=0 there).

Feather upscale: Loop subdivision x2 of the direction-fixed blocky
mesh, then fused feather_blend toward the TripoSR guide at low
ratio -- guide holds silhouette/proportions, direction-fixed strong
side keeps its back. Zero123++ (CC-BY-NC, pool GPU) is the named
finisher for view detail; it is NOT run here (no pool runner on
this VM) and no Zero123++ quality is claimed. The contract it will
consume is written by back_contract(): theorized back azimuths with
per-azimuth trust, so 123++ refines a correct-direction back
instead of inventing a second front.
"""
import numpy as np

from .feather import feather_blend, smooth_field, vertex_normals
from .mesh import Mesh
from .nco_dense import loop_subdivide


def _ss(a, b, x):
    # reversed edges (a > b) are a falling smoothstep; do not clamp
    # the denominator positive or the weight inverts (measured bug)
    t = np.clip((x - a) / (b - a if b != a else 1e-12), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def _band(y, lo, hi, soft=0.04):
    return _ss(lo - soft, lo + soft, y) * (1 - _ss(hi - soft, hi + soft, y))


def _gauss(x, mu, sig):
    return np.exp(-0.5 * ((x - mu) / max(sig, 1e-9)) ** 2)


def front_sign(mesh, colours):
    """Which z side is the known front? NOT pink: the hallucinated
    back carries MORE front-feature pink (0.025) than the real front
    (0.002) -- that is the front-front disease itself. Use the head:
    back of head is hair-dark, front is pale face. Front = side with
    less dark colour in the head band (measured dark frac +z 0.115
    vs -z 0.184, and renders confirm front is +z here)."""
    n = vertex_normals(mesh.v, mesh.f)
    lo, hi = mesh.bounds()
    y = (mesh.v[:, 1] - lo[1]) / (hi[1] - lo[1])
    c = np.asarray(colours, float)
    dark = (c.mean(1) < 110) & (y > 0.82)
    pos = dark[n[:, 2] > 0.5].mean() if np.any(n[:, 2] > 0.5) else 0
    neg = dark[n[:, 2] < -0.5].mean() if np.any(n[:, 2] < -0.5) else 0
    return 1.0 if pos <= neg else -1.0


def back_weight(mesh, colours=None, sign=None):
    """Feather weight: 1 on true back, 0 on known front, smooth rim."""
    n = vertex_normals(mesh.v, mesh.f)
    s = sign if sign is not None else (
        front_sign(mesh, colours) if colours is not None else 1.0)
    w = _ss(0.15, -0.45, s * n[:, 2])
    return np.clip(smooth_field(w, mesh.f, iterations=10), 0, 1), n


def theorize_back(mesh, colours):
    """Apply theorized back direction. colours 0..255 (n,3).
    Returns (mesh, colours, info). Front vertices are untouched."""
    v = mesh.v.copy()
    c = np.asarray(colours, float).copy()
    lo, hi = mesh.bounds()
    H = hi[1] - lo[1]
    y = (v[:, 1] - lo[1]) / H              # 0 feet .. 1 crown
    cx = 0.5 * (lo[0] + hi[0])
    x = (v[:, 0] - cx) / H                 # lateral, height units
    sign = front_sign(mesh, c)
    w, n = back_weight(mesh, sign=sign)

    # 1) flatten mirrored front protrusions on the back: pull back
    #    vertices toward the graph-smoothed surface, feathered.
    smooth_v = smooth_field(v, mesh.f, iterations=14)
    flat = _band(y, 0.55, 1.0)             # head/chest mirror zone
    v = v + (smooth_v - v) * (0.55 * w * flat)[:, None]

    # 2) anatomical components, signed along normal (+ out of back)
    n = vertex_normals(v, mesh.f)
    comp = np.zeros(len(v))
    parts = {}
    parts["spine_groove"] = -0.006 * _band(y, 0.50, 0.84) * _gauss(x, 0, 0.012)
    parts["shoulder_blades"] = 0.005 * _band(y, 0.70, 0.84) * (
        _gauss(x, -0.045, 0.028) + _gauss(x, 0.045, 0.028))
    parts["gluteal_pair"] = 0.009 * _band(y, 0.40, 0.53) * (
        _gauss(x, -0.042, 0.034) + _gauss(x, 0.042, 0.034))
    parts["gluteal_fold"] = -0.004 * _band(y, 0.385, 0.425) * _gauss(x, 0, 0.07)
    parts["calf_pair"] = 0.005 * _band(y, 0.10, 0.30) * (
        _gauss(x, -0.038, 0.026) + _gauss(x, 0.038, 0.026))
    parts["hair_mass"] = 0.007 * _band(y, 0.68, 1.0) * _gauss(x, 0, 0.075)
    parts["heel"] = 0.003 * _band(y, 0.0, 0.06) * _gauss(x, 0, 0.08)
    for k, d in parts.items():
        comp += d * H
    v = v + n * (comp * w)[:, None]

    # 3) colour: hair over back head/upper back, skin elsewhere,
    #    front-feature pink feathered out on the back.
    front = w < 0.05
    dark = c.mean(1) < 90
    hair = np.median(c[front & dark & (y > 0.8)], axis=0) \
        if np.any(front & dark & (y > 0.8)) else np.array([35., 28, 30])
    skin = np.median(c[front & ~dark & (y > 0.3) & (y < 0.7)], axis=0)
    hair_zone = w * _band(y, 0.66, 1.01, soft=0.06) * _gauss(x, 0, 0.11)
    # strand falloff: hair thins toward its lower edge, not a hard cap
    hair_zone *= 0.35 + 0.65 * _ss(0.66, 0.86, y)
    c = c * (1 - hair_zone[:, None]) + hair * hair_zone[:, None]
    pink = (c[:, 0] > 150) & (c[:, 0] - c[:, 1] > 45)
    kill = w * pink * (1 - hair_zone)
    c = c * (1 - kill[:, None]) + skin * kill[:, None]
    # dark artifact patches on back limbs/thighs are not hair below
    # the hair zone: feather them to skin too
    artifact = w * (c.mean(1) < 110) * (1 - _band(y, 0.62, 1.01, soft=0.05))
    artifact = smooth_field(artifact, mesh.f, iterations=6)
    c = c * (1 - artifact[:, None]) + skin * artifact[:, None]
    # spine/glute shading so the groove reads in vertex colour too
    shade = 1 - 0.18 * w * _band(y, 0.42, 0.84) * _gauss(x, 0, 0.014)
    c = np.clip(c * shade[:, None], 0, 255)

    info = {"front_sign_z": sign,
            "back_weight_mean": float(w.mean()),
            "back_vertices_w>0.5": int((w > 0.5).sum()),
            "front_vertices_untouched": int((w < 0.01).sum()),
            "components": {k: float(np.abs(d).max()) for k, d in parts.items()},
            "hair_colour": hair.round(1).tolist(),
            "skin_colour": skin.round(1).tolist()}
    return Mesh(v, mesh.f), c, info


def feather_upscale(mesh, colours, guide=None, levels=2, ratio=0.25):
    """Loop-upscale the direction-fixed blocky mesh, then fused
    feather toward the guide (silhouette lock, back preserved by
    the view/detail confidence in feather.py)."""
    v, f, c = mesh.v, mesh.f, np.asarray(colours, float)
    for _ in range(levels):
        v, f, c = loop_subdivide(v, f, c)
    strong = Mesh(v, f)
    info = {"upscaled_verts": int(len(v)), "upscaled_tris": int(len(f)),
            "levels": levels}
    if guide is not None:
        strong, finfo = feather_blend(guide, strong, ratio,
                                      method="fused", return_info=True)
        info["feather"] = {k: finfo[k] for k in finfo
                           if isinstance(finfo[k], (int, float, str))}
        info["feather_ratio"] = ratio
    return strong, c, info


def back_contract():
    """What Zero123++ consumes to finish the upscale: theorized
    direction first, per-azimuth trust, front never re-invented."""
    return {
        "stage": "theorized-back -> feather upscale -> zero123pp finish",
        "direction": "back theorized from anatomy + front hair/skin; "
                     "az180 is hair mass/spine/glutes/calves, never a "
                     "second front (no face/breast features)",
        "azimuth_trust": {"0": 1.0, "45": 0.8, "90": 0.55, "135": 0.4,
                          "180": 0.35, "225": 0.4, "270": 0.55, "315": 0.8},
        "zero123pp": "CC-BY-NC signal-only, pool GPU; refine views "
                     "conditioned on theorized back, do not replace "
                     "direction; not run on this VM",
    }
