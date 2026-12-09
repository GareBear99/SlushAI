import os, sys, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import numpy as np
from slushai2.feather import (METHODS, feather_blend, confidence_maps,
                              inject_schedule, closest_guide_surface)
from slushai2.feather_benchmark import scenarios, run_benchmark, _roughness
from slushai2.inject import blend, _norm, nearest_guide
from slushai2.controller import sense, decide


def test():
    sc = list(scenarios())
    name, guide, strong, truth = sc[1]  # B_wrong_back
    # every method: topology preserved, watertight, ratio 0 = identity
    for method in METHODS:
        out, info = feather_blend(guide, strong, 0.5, method,
                                  return_info=True)
        assert out.triangles == strong.triangles
        assert out.watertight() and out.components() == 1, method
        assert 0.0 <= info["weight_min"] <= info["weight_max"] <= 1.0
        ident = feather_blend(guide, strong, 0.0, method)
        assert np.allclose(ident.v, strong.v), method
    # bad method / ratio rejected
    for bad in (lambda: feather_blend(guide, strong, 0.5, "nope"),
                lambda: feather_blend(guide, strong, 1.5, "fused")):
        try:
            bad(); raise AssertionError("expected ValueError")
        except ValueError:
            pass
    # surface target is closer than vertex snap (the seam-noise fix)
    g, s = _norm(guide), _norm(strong)
    idx, vdist = nearest_guide(s, g)
    target, sdist, gn = closest_guide_surface(s, g, guide.f, idx)
    assert sdist.mean() < vdist.mean() * 0.85, (sdist.mean(), vdist.mean())
    assert np.allclose(np.linalg.norm(gn, axis=1), 1.0, atol=1e-6)
    # confidence maps in [0,1]; back vertices trusted less than front
    maps, _, _, _ = confidence_maps(guide, strong)
    for k, v in maps.items():
        assert v.min() >= 0.0 and v.max() <= 1.0, k
    from slushai2.feather import vertex_normals
    nz = vertex_normals(s, strong.f)[:, 2]
    assert maps["view"][nz > 0.7].mean() > maps["view"][nz < -0.7].mean() + 0.4
    # fused displacement is far smoother than uniform vertex-snap
    uni = blend(guide, strong, 0.5)
    fused = feather_blend(guide, strong, 0.5, "fused")
    assert _roughness(strong, fused) < _roughness(strong, uni) * 0.25
    # inject.blend delegates feather methods identically
    assert np.allclose(blend(guide, strong, 0.5, "fused").v, fused.v)
    # controller picks a feather method and records it
    rec = decide(sense({"subject_pixels": 50000}, guide, strong,
                       strong_available=True))
    assert rec["feather_method"] in ("fused", "frequency"), rec
    assert rec["decisions"]["feather"] == rec["feather_method"]
    assert decide(sense(strong_available=True))["feather_method"] == "uniform"
    # generator schedule: texture/paint zero, structure strongest,
    # azimuth trust decays to the back, scales follow the ratio
    sch = inject_schedule(0.5, "fused")
    assert sch["trellis2"]["texture_slat"]["scale"] == 0.05
    assert sch["hunyuan"]["paint"]["geometry_scale"] == 0.0
    assert sch["trellis2"]["sparse_structure"]["scale"] == 0.5
    assert sch["trellis2"]["shape_slat"]["scale"] < 0.5
    az = sch["multiview_synthesis"]["azimuth_trust"]
    assert az["0"] > az["90"] > az["180"]
    assert inject_schedule(0.0)["trellis2"]["sparse_structure"]["scale"] == 0.0
    # benchmark: fused beats uniform on aggregate synthetic truth
    result = run_benchmark(ratios=(0.5,))
    assert result["summary"]["fused"]["mean_score"] > \
        result["summary"]["uniform"]["mean_score"] + 0.5, result["summary"]
    assert result["summary"]["fused"]["all_watertight"]
    print(json.dumps(result["summary"], indent=2))
    print("PASS")


if __name__ == "__main__":
    test()
