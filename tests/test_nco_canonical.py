import os, sys, json, shutil
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import numpy as np
from PIL import Image
from slushai2.mesh import Mesh, load_obj
from slushai2 import nco, nco_topology as topo


def _sphere(levels=5):
    v = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1)
                  for z in (-1, 1)], float)
    f = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5),
         (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4),
         (1, 5, 7), (1, 7, 3)]
    m = Mesh(v, f)
    for _ in range(levels):
        m = m.subdivide()
    return Mesh(m.v / np.linalg.norm(m.v, axis=1, keepdims=True), m.f)


def test(tmp="/tmp/slushai2-nco-canonical"):
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    big = _sphere()                      # 12,288 tris, watertight
    src = os.path.join(tmp, "coarse.obj")
    topo.save_obj_fast(big, np.tile(np.array([180., 100, 140]),
                                    (len(big.v), 1)), src)

    # tier table is the canonical one (draft aligned to presets.py)
    assert nco.TIERS == {"draft": 300_000, "print_dense": 850_000,
                         "print_ready": 2_000_000,
                         "print_ready_max": 5_000_000}
    assert nco.resolve_mode("auto") == "adaptive"
    assert nco.resolve_mode("guide") == "guide"

    for mode in ("adaptive", "guide"):
        out = os.path.join(tmp, mode)
        rep = nco.run_nco(src, out, mode=mode, tiers=("draft",),
                          targets={"draft": 40000})
        assert rep["schema"] == "slush-nco-canonical/1"
        assert rep["mode"] == mode
        # BOTH accountings present in BOTH modes (the unification)
        cl = rep["closure_5120_20480"]
        assert cl["ownership_triangles"] == 5120
        assert cl["witnesses_total"] == 20480
        assert cl["R_unexplained_residual"] == 0
        assert cl["INV_inverse_failures"] == 0
        tier = rep["tiers"]["draft"]
        assert tier["p97"]["address_collisions"] == 0
        assert tier["p97"]["decode_exact"]
        assert tier["p97"]["within_capacity"]
        assert tier["checks"]["one_shell"], tier["checks"]
        assert json.load(open(os.path.join(out, "report.json"))) == rep
        dm = load_obj(os.path.join(out, "draft", "model.obj"))
        assert dm.triangles == tier["checks"]["triangles"]
        assert os.path.getsize(os.path.join(
            out, "draft", "model.stl")) == 84 + 50 * dm.triangles
        gif = Image.open(os.path.join(out, "turntable.gif"))
        assert getattr(gif, "n_frames", 1) >= 12
        assert os.path.getsize(os.path.join(out, "panel.png")) > 5000
        assert any("not learned detail" in s
                   for s in rep["honest_quality"])
        if mode == "adaptive":
            assert dm.triangles >= 40000       # lands on/above target
            assert "nco_topology" in tier["engine"]
        else:
            # uniform Loop: exact 4x levels, log-closest to target
            assert dm.triangles == 12288 * 4     # 49,152
            assert tier["levels"] == 1
            for h in tier["history"][1:]:
                assert not any(h["residuals"].values())

    # legacy multi-tier form through the canonical CLI entry
    out = os.path.join(tmp, "legacy")
    assert nco.main([src, "--out", out, "--tiers", "draft,print_dense",
                     "--target", "draft=20000",
                     "--target", "print_dense=30000",
                     "--no-render"]) == 0
    rep = json.load(open(os.path.join(out, "report.json")))
    assert set(rep["tiers"]) == {"draft", "print_dense"}
    assert rep["mode"] == "adaptive"           # auto default

    print(json.dumps({"adaptive_tris":
                      rep["tiers"]["print_dense"]["checks"]["triangles"]},
                     indent=2))
    print("PASS")


if __name__ == "__main__":
    test()
