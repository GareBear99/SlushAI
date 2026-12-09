"""Separate texture pass: project cleaned reference colour onto UV-less mesh as
vertex-colour bake + sized texture sheet placeholder manifest (2K/4K/8K tiers).
Real PBR paint comes from TRELLIS.2/Hunyuan paint pass when GPU runner present."""
from PIL import Image
import numpy as np,json,os
def bake(mesh,front_png,outdir,size=8192):
 os.makedirs(outdir,exist_ok=True)
 im=Image.open(front_png).convert("RGB"); a=np.asarray(im)
 lo,hi=mesh.bounds(); span=np.maximum(hi-lo,1e-9); uv=(mesh.v-lo)/span
 xs=np.clip((uv[:,0]*(a.shape[1]-1)).astype(int),0,a.shape[1]-1)
 ys=np.clip(((1-uv[:,1])*(a.shape[0]-1)).astype(int),0,a.shape[0]-1)
 colours=a[ys,xs]
 sheet=Image.new("RGB",(size,size),(128,128,128))
 # scatter vertex colours into sheet (proof of pass; generator paint replaces this)
 sa=np.asarray(sheet).copy(); n=len(colours); side=int(np.ceil(np.sqrt(n)))
 for i,c in enumerate(colours):
  y,x=divmod(i,side); sa[min(size-1,y*max(1,size//side)),min(size-1,x*max(1,size//side))]=c
 Image.fromarray(sa).save(os.path.join(outdir,"texture_basecolor.png"))
 manifest={"size":size,"maps":["basecolor"],"vertex_colours":int(n),
  "note":"projection bake; TRELLIS.2/Hunyuan PBR paint supersedes when runner present"}
 json.dump(manifest,open(os.path.join(outdir,"texture.json"),"w"),indent=2)
 np.save(os.path.join(outdir,"vertex_colours.npy"),colours)
 return manifest
