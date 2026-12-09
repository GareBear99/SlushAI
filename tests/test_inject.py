import os,sys,json
sys.path.insert(0,os.path.join(os.path.dirname(__file__), ".."))
import numpy as np
from PIL import Image,ImageDraw
from slushai2.mesh import Mesh
from slushai2.inject import blend,sweep,silhouette_iou
from slushai2.controller import sense,decide,InjectHold
from slushai2.pipeline import run

def cube(sx=1,sy=1,sz=1,sub=0):
 v=[(0,0,0),(1,0,0),(1,1,0),(0,1,0),(0,0,1),(1,0,1),(1,1,1),(0,1,1)]
 f=[(0,1,2),(0,2,3),(4,6,5),(4,7,6),(0,4,5),(0,5,1),(1,5,6),(1,6,2),(2,6,7),(2,7,3),(3,7,4),(3,4,0)]
 m=Mesh([(x*sx,y*sy,z*sz) for x,y,z in v],f)
 for _ in range(sub): m=m.subdivide()
 return m

def guide_mesh():  # TripoSR-like draft: solid but blobby proportions
 m=cube(1,1.4,0.7,sub=2)
 c=m.v.mean(0); m.v=c+(m.v-c)*np.array([0.85,1.0,0.8])  # squash = draft blob
 return m
def strong_mesh():  # strong reconstruction: taller, detailed, watertight
 return cube(1,1.6,0.9,sub=3)

def test(tmp="/tmp/slushai2-inject"):
 os.makedirs(tmp,exist_ok=True)
 g,s=guide_mesh(),strong_mesh()
 # blend endpoints + monotonic pull toward guide
 assert np.allclose(blend(g,s,0.0).v,s.v)
 assert silhouette_iou(g,blend(g,s,1.0))>0.95
 rows=sweep(g,s)["rows"]
 disp=[r["mean_displacement_from_strong"] for r in rows]
 iou=[r["silhouette_iou_vs_guide"] for r in rows]
 assert disp==sorted(disp) and disp[0]==0 and disp[-1]>0.05, disp
 assert iou[-1]>=iou[0], iou
 assert all(r["components"]==1 for r in rows)
 # controller: corroborated solid guide fuses a mid-high ratio
 rec=decide(sense({"subject_pixels":50000},g,s,strong_available=True))
 assert rec["action"]=="fuse" and 0.1<=rec["ratio"]<=0.75, rec
 # no guide -> free strong; no strong -> draft only flagged
 assert decide(sense(strong_available=True))["ratio"]==0.0
 assert decide(sense(guide=g))["ratio"]==1.0
 # solid guide strongly disagreeing with strong -> HOLD, not a guess
 alien=cube(3,0.4,0.4,sub=2)  # wide slab vs tall guide: IoU low
 rec=decide(sense({"subject_pixels":50000},g,alien,strong_available=True))
 assert rec["action"]=="hold" and rec["ratio"] is None, rec
 # explicit ratio overrides hold by hand
 rec=decide(sense({"subject_pixels":50000},g,alien,strong_available=True),explicit_ratio=0.3)
 assert rec["action"]=="fuse" and rec["ratio"]==0.3
 # pipeline integration: explicit + auto + hold
 im=Image.new("RGB",(400,400),(255,255,255)); d=ImageDraw.Draw(im)
 d.ellipse([120,80,280,320],fill=(180,60,30)); im.save(f"{tmp}/ref.png")
 g.save_obj(f"{tmp}/guide.obj"); s.save_obj(f"{tmp}/strong.obj"); alien.save_obj(f"{tmp}/alien.obj")
 r=run(f"{tmp}/ref.png",f"{tmp}/out1",preset_name="draft",mesh_obj=f"{tmp}/strong.obj",
       guide_mesh=f"{tmp}/guide.obj",inject_ratio=0.5)
 assert r["inject"]["mode"]=="local_blend" and r["inject"]["ratio"]==0.5
 assert r["inject"]["controller"]["action"]=="fuse"
 r=run(f"{tmp}/ref.png",f"{tmp}/out2",preset_name="draft",mesh_obj=f"{tmp}/strong.obj",
       guide_mesh=f"{tmp}/guide.obj",inject_ratio="auto")
 assert 0.1<=r["inject"]["ratio"]<=0.75
 try:
  run(f"{tmp}/ref.png",f"{tmp}/out3",preset_name="draft",mesh_obj=f"{tmp}/alien.obj",
      guide_mesh=f"{tmp}/guide.obj",inject_ratio="auto")
  raise AssertionError("expected InjectHold")
 except InjectHold as e:
  assert e.record["action"]=="hold"
  assert json.load(open(f"{tmp}/out3/report.json"))["inject"]["controller"]["action"]=="hold"
 print(json.dumps({"sweep_rows":rows,"auto_ratio":r["inject"]["ratio"]},indent=2))
 print("PASS")
if __name__=="__main__": test()
