#!/usr/bin/env python3
"""V1 = current release model (detail-texture 369k). V2 = TripoSR mc256 donor pass.
Feather-combine: transfer V2 high-frequency learned detail into V1,
front-gated (back exactly untouched), distance-feathered, no smoothing after."""
import json, os, shutil, sys, time
import numpy as np
from PIL import Image
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_detail_restore import (load_coloured, save_coloured, render,
    turntable_gif, transfer_detail, roughness, manifold_stats, vertex_normals)
ROOT=os.path.dirname(os.path.abspath(__file__))
OUT=os.path.join(ROOT,"proof/v2-feather-combine-20261209"); os.makedirs(OUT,exist_ok=True)
STAMP=time.strftime("%Y%m%d-%H%M%S"); t0=time.time()
V1=os.path.join(ROOT,"proof/detail-texture-20261209/model-detail-texture.obj")
V2=os.path.join(ROOT,"proof/detail-restore-20261209/human-donor-mc256.obj")
shutil.copyfile(V2, os.path.join(OUT,"model-v2-donor-mc256.obj"))
v1,f1,c1=load_coloured(V1); v2,f2,c2=load_coloured(V2)
vn=vertex_normals(v1,f1); front=vn[:,2]>0.45; back=vn[:,2]<=0.05
def pink(c,m):
    cc=c[m]; return float(((cc[:,0]>150)&(cc[:,0]-cc[:,1]>25)&(cc[:,0]-cc[:,2]>15)).mean()) if len(cc) else 0
combined,info=transfer_detail(v2,f2,v1,f1,ratio=1.0)
save_coloured(os.path.join(OUT,"model-v1-v2-feather-combined.obj"),combined,f1,c1,
 header="Slush V1 release model + V2 mc256 donor feather-combined, back gate, no smoothing after")
cells=[render(v1,f1,c1,az=0,matcap="grey",label="V1 release model UNTEXTURED"),
 render(v2,f2,c2,az=0,matcap="grey",label="V2 mc256 donor UNTEXTURED"),
 render(v2,f2,c2,az=0,matcap=None,label="V2 mc256 donor colour"),
 render(combined,f1,c1,az=0,matcap="grey",label="V1+V2 feather combined UNTEXTURED"),
 render(combined,f1,c1,az=0,matcap=None,label="V1+V2 feather combined colour"),
 render(combined,f1,c1,az=180,matcap=None,label="combined back (gate untouched)"),
 render(v1,f1,c1,az=0,matcap="grey",zoom=(0,0.36,0.16),label="face closeup V1"),
 render(combined,f1,c1,az=0,matcap="grey",zoom=(0,0.36,0.16),label="face closeup V1+V2")]
w,h=cells[0].size; sheet=Image.new("RGB",(4*w,2*h))
for i,im in enumerate(cells): sheet.paste(im,((i%4)*w,(i//4)*h))
panel=os.path.join(OUT,f"v2-feather-panel-{STAMP}.png"); sheet.save(panel)
gif=turntable_gif(os.path.join(OUT,f"v2-feather-stages-{STAMP}.gif"),
 [("V1 release",v1,f1,c1,"grey"),("V2 donor mc256",v2,f2,c2,"grey"),
  ("V1+V2 feather combined",combined,f1,c1,"grey"),
  ("V1+V2 feather combined colour",combined,f1,c1,None)],frames_per_stage=8)
report={"stamp":STAMP,"seconds":round(time.time()-t0,1),
 "v1_release_model":{**manifold_stats(v1,f1),"source":V1,"roughness_front":roughness(v1,f1,front),"roughness_back":roughness(v1,f1,back)},
 "v2_model_pass":{**manifold_stats(v2,f2),"source":V2,"mc_resolution":256,"roughness":roughness(v2,f2),
   "note":"TripoSR CPU donor, foreground 0.85, skimage marching cubes; thin full-body subject so 14,310 verts vs frame-filling horror face"},
 "feather_combine":info,
 "combined":{**manifold_stats(combined,f1),"roughness_front":roughness(combined,f1,front),
   "roughness_back":roughness(combined,f1,back),
   "back_vertices_moved":int((np.linalg.norm(combined-v1,axis=1)[back]>0).sum()),
   "back_pink_frac":pink(c1,back),"front_pink_frac":pink(c1,front),
   "smoothing_after_detail":"none"},
 "panel":panel,"gif":gif,
 "honest":"V2 detail is learned TripoSR density detail transferred front-only; full-body donor face is small fraction of samples, colour hallucinates and is not transferred (V1 colour kept), back theorized and untouched."}
json.dump(report,open(os.path.join(OUT,f"report-{STAMP}.json"),"w"),indent=1)
print(json.dumps(report,indent=1))
