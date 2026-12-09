import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PIL import Image, ImageDraw

from slushai2.triposr_guide import prepare_input, probe, render_views
from slushai2.mesh import Mesh


def test(tmp="/tmp/slushai2-triposr-guide"):
    os.makedirs(tmp, exist_ok=True)

    # probe reports structure + exact blockers, never a bare boolean
    info = probe()
    assert set(info) >= {"available", "blockers", "python", "vendor",
                         "weights", "packages", "marching_cubes_backend"}
    assert info["available"] == (not info["blockers"])
    if not info["available"]:
        assert all(isinstance(b, str) and b for b in info["blockers"])

    # studio image: white wall + grey floor + saturated subject.
    # Corner-colour cleanup would eat the floor as subject; prep must not.
    im = Image.new("RGB", (640, 360), (238, 238, 238))
    d = ImageDraw.Draw(im)
    d.rectangle([0, 260, 640, 360], fill=(209, 209, 209))   # floor
    d.ellipse([290, 40, 350, 120], fill=(30, 20, 20))       # head/hair
    d.rectangle([300, 120, 340, 330], fill=(245, 205, 190))  # body
    src = f"{tmp}/studio.png"
    im.save(src)
    prep = prepare_input(src, f"{tmp}/prepared.png")
    assert prep["method"] == "saturation_or_dark", prep
    x0, y0, x1, y1 = prep["bbox"]
    assert x1 - x0 < 120 and y1 > 300, prep["bbox"]  # subject only, no floor slab
    out = Image.open(prep["out"])
    assert out.size == (512, 512)
    assert out.getpixel((2, 2)) == (128, 128, 128)   # 0.5-grey convention

    # render_views on a coloured cube OBJ
    v = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0),
         (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
    f = [(0, 1, 2), (0, 2, 3), (4, 6, 5), (4, 7, 6), (0, 4, 5), (0, 5, 1),
         (1, 5, 6), (1, 6, 2), (2, 6, 7), (2, 7, 3), (3, 7, 4), (3, 4, 0)]
    cube = f"{tmp}/cube.obj"
    with open(cube, "w") as fh:
        for x, y, z in v:
            fh.write(f"v {x} {y} {z} 0.8 0.3 0.2\n")
        for a, b, c in f:
            fh.write(f"f {a+1} {b+1} {c+1}\n")
    views = render_views(cube, azimuths=(0, 180))
    assert set(views) == {0, 180}
    assert views[0].size == (500, 640)

    print(json.dumps({"probe_available": info["available"],
                      "blockers": info["blockers"], "prep": prep}, indent=2))
    print("PASS")


if __name__ == "__main__":
    test()
