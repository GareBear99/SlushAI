"""Local CPU multi-view env: cache, provenance, honesty, order."""
import json, os, sys, tempfile, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["SLUSHAI_VIEW_CACHE"] = tempfile.mkdtemp()
from PIL import Image
from slushai2 import local_multiview as lm
from slushai2.multiview import synthesize, MultiviewUnavailable

tmp = tempfile.mkdtemp()
front = os.path.join(tmp, "front.png")
Image.new("RGB", (320, 320), (200, 120, 40)).save(front)
tile_dir = os.path.join(tmp, "poolviews"); os.makedirs(tile_dir)
Image.new("RGB", (640, 960), (180, 110, 50)).save(
    os.path.join(tile_dir, "tile.png"))

# seed cache from pool views: provenance stays pool_seed
meta = lm.cache_store(front, tile_dir, source="pool_seed")
assert meta["source"] == "pool_seed" and meta["commercial_ok"] is False
assert "NON-COMMERCIAL" in meta["weights_license"]

# cache hit through synthesize(): local first, no pool env needed
os.environ.pop("SLUSHAI_MULTIVIEW_CMD", None)
t0 = time.time()
views = synthesize(front, os.path.join(tmp, "out1"))
dt = time.time() - t0
assert len(views) == 6 and views[0]["source"] == "pool_seed"
assert views[0]["cache"] == "hit" and dt < 2, dt
az = sorted(v["azimuth"] for v in views)
assert az == [30, 90, 150, 210, 270, 330], az

# different reference = different key = miss, honest unavailable
# (no torch in this env) instead of faked views
front2 = os.path.join(tmp, "front2.png")
Image.new("RGB", (320, 320), (40, 200, 120)).save(front2)
try:
    synthesize(front2, os.path.join(tmp, "out2"))
    raise AssertionError("expected MultiviewUnavailable")
except MultiviewUnavailable as e:
    assert "setup.sh" in str(e) or "pool" in str(e)

# status reports cache + runtime honesty
st = lm.status()
assert st["cache_entries"] == 1 and st["order"].startswith("local cache")
print("test_local_multiview PASS cache-hit %.3fs" % dt)
