import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from slushai2.nco_dense import densify, levels_for_target, p97_addresses


def test():
    # octahedron: closed, Euler 2
    v = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0],
                  [0, -1, 0], [0, 0, 1], [0, 0, -1]], float)
    f = np.array([[0, 2, 4], [2, 1, 4], [1, 3, 4], [3, 0, 4],
                  [2, 0, 5], [1, 2, 5], [3, 1, 5], [0, 3, 5]])
    c = np.tile(np.array([200.0, 100, 50]), (6, 1))
    dv, df, dc, rep = densify(v, f, c, target_triangles=1000)
    assert rep["levels"] == 3 and len(df) == 8 * 64, rep["levels"]
    assert rep["final"]["watertight"] and rep["final"]["manifold_residual"] == 0
    assert rep["final"]["euler_V_minus_E_plus_F"] == 2
    for h in rep["history"][1:]:
        assert not any(h["residuals"].values()), h["residuals"]
    assert dc.shape == (len(dv), 3)
    # Loop smoothing shrinks the octahedron toward its limit surface
    assert np.abs(dv).max() < 1.0

    # preset tier selection from a 16,032-tri guide
    assert levels_for_target(16032, 300000) == 2        # 256,512 draft
    assert levels_for_target(16032, 2000000) == 3       # 1,026,048 print_ready
    assert levels_for_target(16032, 5000000) == 4       # 4,104,192 max

    # P97 addressing: unique, exact decode, 97 lanes populated
    p = p97_addresses(513026)
    assert p["within_capacity"] and p["address_collisions"] == 0
    assert p["decode_exact"] and p["rune_lane_min"] > 0
    print(json.dumps({"levels": rep["levels"], "final": rep["final"],
                      "p97": p, "seconds": rep["seconds"]}, indent=2))
    print("PASS")


if __name__ == "__main__":
    test()
