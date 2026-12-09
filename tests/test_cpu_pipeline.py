import os, sys, json, struct, shutil
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import numpy as np
from PIL import Image, ImageDraw
from slushai2.cpu_pipeline import run_pipeline, save_glb, load_masked
from slushai2.mesh import Mesh, load_obj


def _synthetic_views(d):
    """White-bg humanoid-ish silhouettes: width narrows at the sides."""
    os.makedirs(d, exist_ok=True)
    widths = {0: 70, 45: 55, 90: 34, 135: 55, 180: 68, 225: 55,
              270: 34, 315: 55}
    for az, w in widths.items():
        im = Image.new("RGB", (256, 256), (255, 255, 255))
        dr = ImageDraw.Draw(im)
        cx = 128
        dr.ellipse([cx - w // 3, 18, cx + w // 3, 66],
                   fill=(40, 30, 30))                       # head/hair
        dr.polygon([(cx - w // 2, 70), (cx + w // 2, 70),
                    (cx + w // 3, 150), (cx - w // 3, 150)],
                   fill=(220, 180, 170))                    # torso
        dr.rectangle([cx - w // 3, 150, cx - 4, 238],
                     fill=(210, 170, 160))                  # legs
        dr.rectangle([cx + 4, 150, cx + w // 3, 238],
                     fill=(210, 170, 160))
        im.save(os.path.join(d, f"view_az{az:03d}.png"))
    shutil.copy(os.path.join(d, "view_az000.png"),
                os.path.join(d, "front.png"))


def _parse_glb(path):
    data = open(path, "rb").read()
    magic, version, total = struct.unpack("<III", data[:12])
    assert magic == 0x46546C67 and version == 2 and total == len(data)
    jlen, jtype = struct.unpack("<II", data[12:20])
    assert jtype == 0x4E4F534A
    gltf = json.loads(data[20:20 + jlen])
    blen, btype = struct.unpack("<II", data[20 + jlen:28 + jlen])
    assert btype == 0x004E4942 and 28 + jlen + blen == len(data)
    return gltf


def test(tmp="/tmp/slushai2-cpu-pipeline"):
    shutil.rmtree(tmp, ignore_errors=True)
    views = os.path.join(tmp, "views-in")
    _synthetic_views(views)
    out = os.path.join(tmp, "out")
    r = run_pipeline(os.path.join(views, "front.png"), out,
                     views_dir=views, grid=(72, 64, 28), ratio=0.35)
    # all deliverables present and non-trivial
    for name in ("model.obj", "model.stl", "model.glb",
                 "turntable.gif", "panel.png", "report.json"):
        assert os.path.getsize(os.path.join(out, name)) > 500, name
    assert json.load(open(os.path.join(out, "report.json"))) == r
    # mesh sanity: one watertight component, plausible proportions
    fm = r["final_mesh"]
    assert fm["components"] == 1, fm  # voxel corner-touches can
    # leave a few nonmanifold edges; counted in report, not hidden
    assert fm["nonmanifold_edges"] < 0.02 * fm["triangles"], fm
    assert 0.03 < r["proportions"]["depth_over_height"] < 0.35
    assert r["proportions"]["width_over_height"] > 0.15
    # feather actually moved the strong mesh toward the guide
    assert r["feather"]["guide_source"] == "cpu-variant:envelope"
    assert r["feather"]["displacement_mean"] > 0
    assert (r["feather"]["silhouette_iou_guide_final"]
            >= r["feather"]["silhouette_iou_guide_strong"] - 0.02)
    assert 0 < r["feather"]["weight_mean"] <= 1
    # variants exported; final topology == strong topology
    for name in ("envelope", "hull", "fused", "full"):
        m = load_obj(os.path.join(out, "variants", f"{name}.obj"))
        assert m.triangles == r["variants"][name]["triangles"]
    assert fm["triangles"] == r["variants"]["full"]["triangles"]
    # GLB parses, accessor counts match the mesh
    gltf = _parse_glb(os.path.join(out, "model.glb"))
    acc = gltf["accessors"]
    assert acc[0]["count"] == fm["vertices"]
    assert acc[3]["count"] == fm["triangles"] * 3
    assert gltf["meshes"][0]["primitives"][0]["attributes"].keys() == \
        {"POSITION", "NORMAL", "COLOR_0"}
    # GIF is a real multi-frame turntable
    gif = Image.open(os.path.join(out, "turntable.gif"))
    assert getattr(gif, "n_frames", 1) == r["turntable_frames"] >= 12
    # ratio 0 = identity through the whole pipeline
    r0 = run_pipeline(os.path.join(views, "front.png"),
                      os.path.join(tmp, "out0"), views_dir=views,
                      grid=(48, 44, 20), ratio=0.0)
    assert r0["feather"]["displacement_mean"] == 0.0
    # external guide OBJ (TripoSR slot) is honoured + labelled
    guide = Mesh(np.array([[x, y, z] for x in (-.2, .2)
                           for y in (0, 1) for z in (-.1, .1)]),
                 [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5),
                  (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6),
                  (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)])
    gpath = os.path.join(tmp, "guide.obj")
    guide.save_obj(gpath)
    rg = run_pipeline(os.path.join(views, "front.png"),
                      os.path.join(tmp, "outg"), views_dir=views,
                      grid=(48, 44, 20), guide_obj=gpath)
    assert rg["feather"]["guide_source"].startswith("external-obj:")
    # mask: non-white background is handled via corner colour
    im = Image.new("RGB", (64, 64), (30, 60, 90))
    ImageDraw.Draw(im).ellipse([20, 8, 44, 56], fill=(230, 200, 190))
    p = os.path.join(tmp, "darkbg.png")
    im.save(p)
    assert 300 < load_masked(p)["mask"].sum() < 1500
    print(json.dumps({"final": fm, "feather": r["feather"],
                      "proportions": r["proportions"]}, indent=2))
    print("PASS")


if __name__ == "__main__":
    test()
