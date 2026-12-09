"""Reference cleanup: background removal by corner-colour distance, framing, normalize.
Prevents SlushAI Nov12 background-inversion: subject kept, background removed."""
from PIL import Image
import numpy as np, os
def clean_reference(inp,out,size=1024):
 im=Image.open(inp).convert("RGB"); a=np.asarray(im).astype(np.int16)
 corners=np.stack([a[0,0],a[0,-1],a[-1,0],a[-1,-1]]); bg=np.median(corners,axis=0)
 dist=np.sqrt(((a-bg)**2).sum(axis=2)); mask=dist>40
 if mask.sum()<100: raise ValueError("no subject found against background")
 ys,xs=np.where(mask); y0,y1,x0,x1=ys.min(),ys.max(),xs.min(),xs.max()
 pad=int(0.08*max(x1-x0,y1-y0))+4
 x0,y0=max(0,x0-pad),max(0,y0-pad); x1,y1=min(a.shape[1],x1+pad),min(a.shape[0],y1+pad)
 crop=im.crop((x0,y0,x1,y1)); cm=Image.fromarray((mask[y0:y1,x0:x1]*255).astype(np.uint8))
 canvas=Image.new("RGBA",(size,size),(255,255,255,255))
 crop.thumbnail((int(size*0.92),int(size*0.92))); cm=cm.resize(crop.size)
 rgba=crop.convert("RGBA"); rgba.putalpha(cm)
 # composite subject on white (generator-friendly), keep alpha in file
 canvas.alpha_composite(rgba,((size-crop.width)//2,(size-crop.height)//2))
 os.makedirs(os.path.dirname(out) or ".",exist_ok=True); canvas.save(out)
 return {"out":out,"subject_pixels":int(mask.sum()),"bbox":[int(x0),int(y0),int(x1),int(y1)],"bg":[int(v) for v in bg]}
def multiview_manifest(cleaned,outdir):
 """Auto multi-view slot manifest. Real view synthesis is generator-side (TRELLIS/Hunyuan);
 front is the cleaned reference, other slots declared for the adapter to fill."""
 import json,shutil,os
 os.makedirs(outdir,exist_ok=True); shutil.copy(cleaned,os.path.join(outdir,"front.png"))
 m={"front":"front.png","left":None,"right":None,"back":None,"synthesis":"generator_adapter"}
 json.dump(m,open(os.path.join(outdir,"multiview.json"),"w"),indent=2); return m
