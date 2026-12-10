#!/usr/bin/env python3
"""Apply original-quality pipeline to exact original human photo.
rembg u2net -> fg0.85 -> 0.5 grey -> TripoSR mc320 direct worker ->
image-guided smooth displacement amp0.04 front+mask gated, mesh never
smoothed -> dark directional matcap renders. No repo/release update."""
import json, os, subprocess, sys, time
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage
ROOT=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,ROOT)
from make_detail_restore import load_coloured, save_coloured, render, turntable_gif, roughness, manifold_stats, vertex_normals, edges_of, neighbour_mean, smoothstep
from slushai2.triposr_guide import probe
OUT=os.path.join(ROOT,"proof/original-quality-human-20261209"); os.makedirs(OUT,exist_ok=True)
PHOTO=os.path.join(ROOT,"preview/original-human.png"); t0=time.time(); STAMP=time.strftime("%Y%m%d-%H%M%S")

# 1 rembg u2net in its venv
rgba_path=os.path.join(OUT,"human-rgba-u2net_human_seg.png")
if not os.path.exists(rgba_path):
    code=("from rembg import remove,new_session;from PIL import Image;"
          f"im=Image.open({PHOTO!r}).convert('RGB');"
          f"remove(im,session=new_session('u2net_human_seg')).save({rgba_path!r})")
    subprocess.run([os.path.join(ROOT,".venv-rembg/bin/python"),"-c",code],check=True)
rgba=Image.open(rgba_path).convert("RGBA"); alpha=np.asarray(rgba)[:,:,3].astype(float)/255
ys,xs=np.where(alpha>0.05); y0,y1,x0,x1=ys.min(),ys.max()+1,xs.min(),xs.max()+1
crop=np.asarray(rgba)[y0:y1,x0:x1].astype(float)
comp=crop[:,:,:3]*(crop[:,:,3:4]/255)+127.5*(1-crop[:,:,3:4]/255)
subj=Image.fromarray(comp.astype(np.uint8))
scale=(512*0.85)/max(subj.width,subj.height)
subj_r=subj.resize((max(1,round(subj.width*scale)),max(1,round(subj.height*scale))),Image.LANCZOS)
canvas=Image.new("RGB",(512,512),(128,128,128)); canvas.paste(subj_r,((512-subj_r.width)//2,(512-subj_r.height)//2))
inp=os.path.join(OUT,"human-input-humanseg-fg085.png"); canvas.save(inp)
# alpha on same canvas for mask gating
am=Image.fromarray((crop[:,:,3]).astype(np.uint8)).resize(subj_r.size,Image.LANCZOS)
acanvas=Image.new("L",(512,512),0); acanvas.paste(am,((512-subj_r.width)//2,(512-subj_r.height)//2))
acanvas.save(os.path.join(OUT,"human-alpha-canvas.png"))
print("rembg bbox",x0,y0,x1,y1,"canvas subj",subj_r.size,flush=True)

# 2 TripoSR mc320 direct (bypass saturation mask prepare_input)
obj=os.path.join(OUT,"human-humanseg-mc320.obj")
if not os.path.exists(obj):
    info=probe(); assert info["available"],info["blockers"]
    env=dict(os.environ,HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1")
    cmd=[info["python"],os.path.join(ROOT,"slushai2/triposr_worker.py"),inp,obj,
         "--vendor",info["vendor"],"--weights",info["weights"],
         "--mc-resolution","320","--chunk-size","32768"]
    print("running TripoSR mc320...",flush=True)
    p=subprocess.run(cmd,capture_output=True,text=True,env=env,timeout=1800)
    print(p.stdout[-2000:],p.stderr[-2000:],flush=True); assert p.returncode==0
v,f,cols=load_coloured(obj); print("base",len(v),len(f),v.min(0),v.max(0),flush=True)

# 3 image-guided displacement
img=np.asarray(canvas).astype(float); lum=img.mean(2)
mask=np.asarray(acanvas).astype(float)/255
blur=ndimage.gaussian_filter(lum,6); band=lum-ndimage.gaussian_filter(lum,2.5)
field=ndimage.gaussian_filter(0.7*(blur-127.5)/127.5+0.6*band/64,1.5)
# mesh coords: x right, y up, extent ~[-.5,.5]; image u=(x+.5), v=(.5-y) scaled by fg mapping approx via bbox of mesh
lo,hi=v.min(0),v.max(0)
u=(v[:,0]-lo[0])/(hi[0]-lo[0]); vv=1-(v[:,1]-lo[1])/(hi[1]-lo[1])
# subject occupies fg85 centred: map mesh bbox to subject rect in canvas
sx0=(512-subj_r.width)/2/512; sx1=sx0+subj_r.width/512; sy0=(512-subj_r.height)/2/512; sy1=sy0+subj_r.height/512
px=(sx0+u*(sx1-sx0))*511; py=(sy0+vv*(sy1-sy0))*511
samp=ndimage.map_coordinates(field,[py,px],order=1,mode="nearest")
msamp=ndimage.map_coordinates(mask,[py,px],order=1,mode="nearest")
vn=vertex_normals(v,f); front=smoothstep(0.05,0.5,vn[:,2]); back=vn[:,2]<=-0.05
raw=np.clip(samp,-1,1)*front*np.clip(msamp*1.5,0,1)
scale_disp=0.0085/max(np.percentile(np.abs(raw[front>0.5]),95),1e-9)
disp_scalar=raw*min(scale_disp,0.04)
e=edges_of(f)
for _ in range(8):  # smooth displacement field only, never mesh
    disp_scalar=0.5*disp_scalar+0.5*neighbour_mean(disp_scalar[:,None],e,len(v))[:,0]
disp_scalar[back]=0.0
cur=v+vn*disp_scalar[:,None]
applied=np.abs(disp_scalar)
out_obj=os.path.join(OUT,"human-humanseg-smoothdisp.obj"); save_coloured(out_obj,cur,f,cols,"SlushAI original-quality human displaced")
print("disp mean front",applied[front>0.5].mean(),"p95",np.percentile(applied,95),"max",applied.max(),"back moved",int((applied[back]>0).sum()),flush=True)

# 4 panel + gif matcap (Gouraud, not splat)
from slushai2.cpu_pipeline import render as grender_raw
from slushai2.mesh import Mesh
def grender(vv,ff,cc,az,matcap=None):
    cols=np.tile(np.array([150.,155,165]),(len(vv),1)) if matcap=="grey" else np.tile(np.array([150.,40,220]),(len(vv),1)) if matcap=="purple" else cc
    return grender_raw(Mesh(vv,ff),cols,az,W=520,H=620)
cells=[]
def cell(im,label):
    im=im.resize((520,620)); d=ImageDraw.Draw(im); d.rectangle([0,596,520,620],fill=(10,10,14)); d.text((8,602),label,fill=(255,255,255)); return im
cells.append(cell(Image.open(PHOTO).convert("RGB"),"exact original human photo"))
cells.append(cell(canvas,"rembg human_seg fg0.85 grey"))
cells.append(cell(grender(v,f,cols,az=0,matcap="grey"),"base mc320 UNTEXTURED grey"))
cells.append(cell(grender(cur,f,cols,az=0,matcap="grey"),"displaced UNTEXTURED grey"))
cells.append(cell(grender(cur,f,cols,az=0,matcap="purple"),"displaced UNTEXTURED purple"))
cells.append(cell(grender(cur,f,cols,az=0,matcap=None),"displaced vertex colour front"))
cells.append(cell(grender(cur,f,cols,az=35,matcap="grey"),"displaced grey az35"))
cells.append(cell(grender(cur,f,cols,az=180,matcap="grey"),"displaced grey BACK az180"))
sheet=Image.new("RGB",(4*520,2*620))
for i,im in enumerate(cells): sheet.paste(im,((i%4)*520,(i//4)*620))
panel=os.path.join(OUT,f"original-quality-human-panel-{STAMP}.png"); sheet.save(panel)
frames=[]
for vv,cc,mc in [(v,cols,"grey"),(cur,cols,"grey"),(cur,cols,None)]:
    for az in range(0,360,45): frames.append(grender(vv,f,cc,az=az,matcap=mc))
gif_path=os.path.join(OUT,f"original-quality-human-turntable-{STAMP}.gif")
frames[0].save(gif_path,save_all=True,append_images=frames[1:],duration=140,loop=0)
gif={"gif":gif_path,"frames":len(frames),"bytes":os.path.getsize(gif_path)}
report={"stamp":STAMP,"seconds":round(time.time()-t0,1),"photo":PHOTO,"rembg":"u2net_human_seg fg0.85 grey (u2net ate pale torso alpha0.46 vs human_seg0.885)",
 "base":manifold_stats(v,f),"displaced":manifold_stats(cur,f),
 "extents":[float(x) for x in hi-lo],
 "disp":{"amp":0.04,"mean_front":float(applied[front>0.5].mean()),"p95":float(np.percentile(applied,95)),"max":float(applied.max()),"back_moved":int((applied[back]>0).sum())},
 "roughness_base_front":roughness(v,f,front>0.5),"roughness_disp_front":roughness(cur,f,front>0.5),
 "panel":panel,"gif":gif,"obj":out_obj,"base_obj":obj,"repo_release_updated":False,
 "honest":"Original-quality path on exact human photo; thin full-body subject so face is small fraction of mc320 samples vs frame-filling horror face; displacement image-guided front+mask gated, back 0; no smoothing, no repo/release update."}
json.dump(report,open(os.path.join(OUT,f"report-{STAMP}.json"),"w"),indent=1)
print(json.dumps(report,indent=1))
