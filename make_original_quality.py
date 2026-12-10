"""Original SlushAI quality: rembg(u2net) -> fg0.85 -> grey -> TripoSR mc320,
rendered Gouraud matcap grey/purple + vertex colour, like Gary's photos.
No smoothing, no feather transfer, no subdivision."""
import os, sys, json, time
import numpy as np
from PIL import Image, ImageDraw
ROOT=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,ROOT)
from slushai2.mesh import load_obj
from slushai2.cpu_pipeline import render
OUT=os.path.join(ROOT,"proof/original-quality-20261209")
obj=os.path.join(OUT,"horror-original-mc320.obj")
mesh=load_obj(obj)
# vertex colours from obj
cols=[]
for line in open(obj):
    p=line.split()
    if p and p[0]=="v": cols.append([float(x)*255 for x in p[4:7]] if len(p)>=7 else [180]*3)
cols=np.array(cols)
print("verts",len(mesh.v),"faces",len(mesh.f),"extents",mesh.v.max(0)-mesh.v.min(0))
ts=time.strftime("%Y%m%d-%H%M%S")
grey=np.tile(np.array([150.,155,165]),(len(mesh.v),1))
purple=np.tile(np.array([150.,40,220]),(len(mesh.v),1))
tiles=[]; labels=[]
for name,c,az in [("input",None,0),("grey az0",grey,0),("purple az0",purple,0),("colour az0",cols,0),
                  ("grey az35",grey,35),("purple az-35",purple,-35),("grey az90",grey,90),("grey az180",grey,180)]:
    if name=="input":
        im=Image.open(os.path.join(OUT,"horror-input-u2net-fg085.png")).convert("RGB").resize((520,640))
    else:
        im=render(mesh,c,az,W=520,H=640)
    tiles.append(im); labels.append(name)
panel=Image.new("RGB",(520*4,640*2+40),(10,10,14)); d=ImageDraw.Draw(panel)
for i,(im,lab) in enumerate(zip(tiles,labels)):
    x,y=(i%4)*520,(i//4)*(640+20); panel.paste(im,(x,y)); d.text((x+8,y+644),lab,fill=(255,255,255))
panel.save(os.path.join(OUT,f"original-quality-panel-{ts}.png"))
frames=[render(mesh,purple,az,W=640,H=640) for az in range(0,360,15)]
frames[0].save(os.path.join(OUT,f"original-quality-turntable-{ts}.gif"),save_all=True,append_images=frames[1:],duration=90,loop=0)
json.dump({"verts":int(len(mesh.v)),"faces":int(len(mesh.f)),"extents":[float(x) for x in mesh.v.max(0)-mesh.v.min(0)],"panel":f"original-quality-panel-{ts}.png","gif":f"original-quality-turntable-{ts}.gif"},open(os.path.join(OUT,f"report-{ts}.json"),"w"),indent=1)
print(ts)
