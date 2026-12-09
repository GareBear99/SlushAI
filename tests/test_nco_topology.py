import os, sys, json, shutil
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import numpy as np
from PIL import Image
from slushai2.mesh import Mesh, load_obj
from slushai2 import nco_topology as N


def _sphere(levels=3):
    v = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1)
                  for z in (-1, 1)], float)
    f = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5),
         (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4),
         (1, 5, 7), (1, 7, 3)]
    m = Mesh(v, f)
    for _ in range(levels):
        m = m.subdivide()
    return Mesh(m.v / np.linalg.norm(m.v, axis=1, keepdims=True), m.f)


def test(tmp="/tmp/slushai2-nco-topology"):
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    m = _sphere()                      # 768 tris, watertight
    assert N.mesh_checks(m)["one_shell"]

    # residual formula: exact Stage121 weights + retention 1/(1+r)
    res = N.triangle_residuals(m)
    r_expect = (0.32 * np.minimum(res["area_dev"], 4)
                + 0.32 * np.minimum(res["centroid_dev"], 4)
                + 0.22 * res["normal_dev"]
                + 0.14 * np.minimum(res["pressure_dev"], 1))
    assert np.allclose(res["residual"], r_expect)
    assert np.allclose(res["retention"], 1.0 / (1.0 + res["residual"]))
    # deviation inputs are real (not self-neighbour zeros)
    assert res["normal_dev"].mean() > 0.001
    assert res["pressure_dev"].mean() > 0.001
    # a spiked vertex raises residual near the spike vs the smooth sphere
    spiked = Mesh(m.v.copy(), m.f.copy())
    spiked.v[0] *= 2.5
    assert (N.triangle_residuals(spiked)["residual"].max()
            > 2 * res["residual"].max())

    # closure: exact 5120/20480 when the mesh is big enough, R=0 INV=0
    big = _sphere(5)                   # 12288 tris
    rb = N.triangle_residuals(big)
    cl = N.ownership_closure(rb["residual"], rb["centroid"])
    assert cl["ownership_triangles"] == 5120, cl
    assert cl["witnesses_total"] == 20480
    assert cl["lane_counts"] == [5120] * 4
    assert cl["R_unexplained_residual"] == 0
    assert cl["INV_inverse_failures"] == 0
    assert cl["exact_5120_20480"] and cl["closure_exact"]
    assert cl["group_size_max"] - cl["group_size_min"] <= 1
    # modular lane kernel itself: encode/decode round-trips
    for lane, a in enumerate(N.LANE_A):
        assert (a * N.LANE_INV[lane]) % N.MOD == 1
    # small mesh: ownership shrinks honestly, closure still exact
    cl_small = N.ownership_closure(res["residual"], res["centroid"])
    assert cl_small["ownership_triangles"] == len(m.f)
    assert not cl_small["exact_5120_20480"] and cl_small["closure_exact"]

    # conforming adaptive pass: random marking stays watertight, Euler 2
    rng = np.random.default_rng(0)
    mark = rng.random(len(m.f)) < 0.3
    out, _, _, _, _, info = N.subdivide_adaptive(
        m, None, res["residual"], mark, np.arange(len(m.f)),
        np.zeros(len(m.v), int))
    chk = N.mesh_checks(out)
    assert chk["watertight"] and chk["euler_characteristic"] == 2, chk
    assert set(info["pattern_histogram"]) == {str(p) for p in range(8)}

    # densify to target: watertight one shell, volume/bounds not inflated
    cols = np.tile(np.array([200., 120, 90]), (len(m.v), 1))
    dense, dcols, dinfo = N.densify(m, cols, 20000)
    dchk = N.mesh_checks(dense)
    assert dchk["triangles"] >= 20000
    assert dchk["one_shell"] and dchk["degenerate_triangles"] == 0
    assert abs(dchk["signed_volume"] / N.mesh_checks(m)["signed_volume"]
               - 1) < 0.02
    assert np.abs(dense.v).max() <= 1.01          # no inflation
    assert dcols.shape == (len(dense.v), 3)
    assert (dinfo["projection"]["parent_surface_distance_after_mean"]
            < dinfo["projection"]["parent_surface_distance_before_mean"])

    # pinch-edge repair: two tetrahedra sharing one edge (4 tris/edge)
    v = np.array([[0, 0, 0], [1, 0, 0], [0.5, 1, 0], [0.5, 0, 1],
                  [0.5, -1, 0], [0.5, 0, -1]], float)
    f = [(0, 1, 2), (1, 0, 3), (0, 2, 3), (1, 3, 2),      # tet A
         (1, 0, 4), (0, 1, 5), (1, 4, 5), (0, 5, 4)]      # tet B
    pinch = Mesh(v, f)
    assert N.mesh_checks(pinch)["nonmanifold_edges"] == 1
    fixed, _, rinfo = N.repair_nonmanifold(pinch)
    assert rinfo["pinch_edges_repaired"] == 1
    assert N.mesh_checks(fixed)["watertight"]

    # end-to-end run on a coloured OBJ with small tier targets
    src = os.path.join(tmp, "coarse.obj")
    N.save_obj_fast(big, np.tile(np.array([180., 100, 140]),
                                 (len(big.v), 1)), src)
    out_dir = os.path.join(tmp, "out")
    rep = N.run_nco_topology(src, out_dir, tiers=("draft",),
                             targets={"draft": 30000})
    assert rep["closure"]["exact_5120_20480"]
    assert rep["tiers"]["draft"]["checks"]["one_shell"]
    assert rep["tiers"]["draft"]["checks"]["triangles"] >= 30000
    assert json.load(open(os.path.join(out_dir, "report.json"))) == rep
    dm = load_obj(os.path.join(out_dir, "draft", "model.obj"))
    assert dm.triangles == rep["tiers"]["draft"]["checks"]["triangles"]
    assert os.path.getsize(os.path.join(out_dir, "draft",
                                        "model.stl")) == \
        84 + 50 * dm.triangles
    gif = Image.open(os.path.join(out_dir, "turntable.gif"))
    assert getattr(gif, "n_frames", 1) >= 12
    assert os.path.getsize(os.path.join(out_dir, "panel.png")) > 5000
    assert any("not learned detail" in s for s in rep["honest_quality"])

    print(json.dumps({"closure": {k: cl[k] for k in
                                  ("ownership_triangles",
                                   "witnesses_total",
                                   "R_unexplained_residual",
                                   "INV_inverse_failures")},
                      "dense": dchk}, indent=2))
    print("PASS")


if __name__ == "__main__":
    test()
