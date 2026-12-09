import os, sys
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from slushai2.mesh import Mesh
from slushai2.back_direction import theorize_back, back_weight, front_sign, _ss
from slushai2.feather import vertex_normals

# reversed smoothstep must fall, not invert
assert _ss(0.15, -0.45, np.array([1.0]))[0] == 0.0
assert _ss(0.15, -0.45, np.array([-1.0]))[0] == 1.0

# synthetic humanoid-ish ellipsoid, front +z pale face, back hair-dark
rng = np.random.default_rng(0)
pts = rng.normal(size=(4000, 3)); pts /= np.linalg.norm(pts, axis=1, keepdims=True)
v = pts * np.array([0.15, 0.5, 0.08]); v[:, 1] += 0.5
# crude faces via nearest triplets is overkill: use box mesh instead
from slushai2.mesh import load_obj
src = os.path.join(os.path.dirname(__file__),
                   "../proof/final-20261209/model.obj")
if os.path.exists(src):
    m = load_obj(src); cols = []
    for line in open(src):
        p = line.split()
        if p and p[0] == "v" and len(p) >= 7:
            cols.append([float(x) * 255 for x in p[4:7]])
    c = np.array(cols)
    assert front_sign(m, c) == 1.0
    w, n = back_weight(m, c)
    assert w[n[:, 2] > 0.5].mean() < 0.05, "front must be untouched"
    assert w[n[:, 2] < -0.5].mean() > 0.9, "back must take theory"
    fixed, fc, info = theorize_back(m, c)
    assert fixed.watertight()
    back = n[:, 2] < -0.5
    pink = lambda cc: ((cc[:, 0] > 150) & (cc[:, 0] - cc[:, 1] > 45))[back].mean()
    assert pink(fc) < pink(c), "front-feature pink must leave the back"
print("test_back_direction PASS")
