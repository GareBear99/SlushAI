import json
import os
import shutil
import sys
import tempfile

import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PIL import Image

ROOT = os.path.join(os.path.dirname(__file__), "..")
ZERO123_AVATAR = os.path.join(ROOT, "pool-result", "avatar-multiview")
PROOF_AVATAR = os.path.join(ROOT, "slushview-proof", "avatar", "multiview")


def _subject_image(colour=(200, 80, 160), size=256, box=(90, 40, 166, 216)):
    im = Image.new("RGB", (size, size), (255, 255, 255))
    px = im.load()
    for y in range(box[1], box[3]):
        for x in range(box[0], box[2]):
            px[x, y] = colour
    return im


def test_ssim_and_psnr_sanity():
    from slushview.benchmark import psnr, ssim
    a = np.random.default_rng(1).random((64, 64, 3)).astype(np.float32)
    assert abs(ssim(a, a) - 1.0) < 1e-6
    assert psnr(a, a) == float("inf")
    noisy = np.clip(a + np.random.default_rng(0).normal(0, 0.05, a.shape),
                    0, 1).astype(np.float32)
    assert ssim(a, noisy) < 0.99
    assert 15 < psnr(a, noisy) < 35


def test_real_avatar_sets_and_controller_parity():
    """Benchmark verdict must match the canonical controller on the
    real sets, and the flags must expose what the controller misses:
    the proof set fuses yet is fully collapsed/grey."""
    from slushview.benchmark import score_view_set
    from slushai2.multiview import build_manifest, consistency

    z = score_view_set(ZERO123_AVATAR, latency_seconds=36.7)
    assert z["consistency"]["action"] == "fuse"
    assert z["exact_back"] is False
    assert z["cardinal"]["back"]["off_by_degrees"] == 30
    assert z["diversity"]["near_duplicate_pairs"] == []
    assert z["aggregate_vs_front"]["colour_distance"]["mean"] < 0.10
    assert z["latency"]["synthesis_seconds"] == 36.7

    p = score_view_set(PROOF_AVATAR)
    assert p["consistency"]["action"] == "fuse"  # controller is generous
    assert p["exact_back"] is True and p["n_views"] == 8
    # ...but every pair is a near-duplicate grey blob: flags must say so
    assert len(p["diversity"]["near_duplicate_pairs"]) == 28
    assert any("collapse" in f for f in p["flags"])
    assert any("colour drift" in f for f in p["flags"])
    assert p["aggregate_vs_front"]["saturation_ratio"]["mean"] < 0.2

    # fronts differ -> not a same-reference comparison
    assert z["front"]["sha256"] != p["front"]["sha256"]

    # parity with canonical controller (same thresholds/signals)
    for d, rep in ((ZERO123_AVATAR, z), (PROOF_AVATAR, p)):
        manifest = json.load(open(os.path.join(d, "multiview.json")))
        canon = consistency(manifest, d)
        assert canon["action"] == rep["consistency"]["action"], d
        assert [c["detail"] for c in canon["checks"]] == \
               [c["detail"] for c in rep["consistency"]["checks"]], d


def test_tile_split_in_memory():
    from slushview.benchmark import score_view_set
    with tempfile.TemporaryDirectory() as d:
        shutil.copy(os.path.join(ZERO123_AVATAR, "tile.png"),
                    os.path.join(d, "tile.png"))
        shutil.copy(os.path.join(ZERO123_AVATAR, "front.png"),
                    os.path.join(d, "front.png"))
        r = score_view_set(d)
        assert r["source"] == "tile_split_in_memory"
        assert r["azimuths"] == [30, 90, 150, 210, 270, 330]
        assert r["consistency"]["action"] == "fuse"


def test_ground_truth_exact_azimuth_only():
    from slushview.benchmark import score_view_set
    with tempfile.TemporaryDirectory() as d:
        gt = os.path.join(d, "gt")
        os.makedirs(gt)
        for name in os.listdir(ZERO123_AVATAR):
            if name.startswith("view_az"):
                shutil.copy(os.path.join(ZERO123_AVATAR, name),
                            os.path.join(gt, name))
        r = score_view_set(ZERO123_AVATAR, gt_dir=gt)
        g = r["ground_truth"]
        assert g["mean_ssim_uniform11"] == 1.0
        assert g["mean_psnr"] is None  # identical -> inf -> null
        assert g["mean_copy_front_psnr"] < 15  # copy-front is bad here
        # proof set vs Zero123 GT dir: only az090/270 overlap exactly
        r2 = score_view_set(PROOF_AVATAR, gt_dir=gt)
        assert r2["ground_truth"]["matched_azimuths"] == [90, 270]
        assert 180 in r2["ground_truth"]["unmatched_azimuths"]


def test_hold_and_empty():
    from slushview.benchmark import score_view_set
    with tempfile.TemporaryDirectory() as d:
        _subject_image().save(os.path.join(d, "front.png"))
        # alien sides: tiny dark dots, wrong height/coverage/colour
        for az in (90, 180, 270):
            _subject_image(colour=(10, 10, 10),
                           box=(120, 120, 136, 136)).save(
                os.path.join(d, f"view_az{az:03d}.png"))
        r = score_view_set(d)
        assert r["consistency"]["action"] == "hold"
        assert r["exact_back"] is True
        assert r["latency"]["synthesis_seconds"] is None  # never invented


if __name__ == "__main__":
    for name, fn in sorted(list(globals().items())):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
    print("ALL PASS")
