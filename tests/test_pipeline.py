import os,sys,json
sys.path.insert(0,os.path.join(os.path.dirname(__file__),".."))
from PIL import Image,ImageDraw
from slushai2.pipeline import run
from slushai2.mesh import Mesh,stats
from slushai2.generators import status
def make(tmp):
 im=Image.new("RGB",(400,400),(255,255,255)); d=ImageDraw.Draw(im)
 d.ellipse([120,80,280,320],fill=(180,60,30)); im.save(f"{tmp}/ref.png")
 # cube + island tetra
 v=[(0,0,0),(1,0,0),(1,1,0),(0,1,0),(0,0,1),(1,0,1),(1,1,1),(0,1,1),(5,5,5),(6,5,5),(5,6,5),(5,5,6)]
 f=[(0,1,2),(0,2,3),(4,6,5),(4,7,6),(0,4,5),(0,5,1),(1,5,6),(1,6,2),(2,6,7),(2,7,3),(3,7,4),(3,4,0),(8,9,10),(8,11,9),(9,11,10),(10,11,8)]
 Mesh(v,f).save_obj(f"{tmp}/raw.obj")
def test(tmp="/tmp/slushai2-proof"):
 os.makedirs(tmp,exist_ok=True); make(tmp)
 r=run(f"{tmp}/ref.png",f"{tmp}/out",preset_name="draft",height_mm=75,mesh_obj=f"{tmp}/raw.obj")
 assert r["cleanup"]["subject_pixels"]>1000, r["cleanup"]
 assert r["raw_mesh"]["components"]==2
 assert r["remeshed"]["components"]==1 and r["remeshed"]["watertight"]
 assert r["remeshed"]["triangles"]>12
 assert r["texture"]["size"]==2048
 assert abs(r["final_mesh"]["bounds_mm_or_units"][1][1]-75)<0.01
 assert os.path.getsize(f"{tmp}/out/model.stl")>84
 assert len(r["multicolour"]["palette_rgb"])<=6
 print(json.dumps(r,indent=2)); print("PASS")
if __name__=="__main__": test()
