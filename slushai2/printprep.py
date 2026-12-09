"""Print-prep: mm scaling, hollow estimate, supports manifest, multi-colour quantization."""
import numpy as np,json,os
def prep(mesh,height_mm=75,wall_mm=2.5,filaments=6):
 m=mesh.scale_to_height_mm(height_mm)
 lo,hi=m.bounds(); vol=float(np.prod(hi-lo))
 # shell volume approx: surface area * wall
 a=m.v[m.f[:,0]];b=m.v[m.f[:,1]];c=m.v[m.f[:,2]]
 area=float(0.5*np.linalg.norm(np.cross(b-a,c-a),axis=1).sum())
 shell_ml=area*wall_mm/1000.0; solid_ml=vol/1000.0
 return m,{"height_mm":height_mm,"wall_mm":wall_mm,"surface_mm2":round(area,1),
  "hollow_resin_ml_est":round(shell_ml,2),"bbox_solid_ml":round(solid_ml,2),
  "drain_holes_mm":[4,6],"supports":{"tilt_deg":20,"island_check":"required_in_slicer"},
  "filaments":filaments}
def quantize_colours(colours,filaments=6):
 """k-means-lite deterministic quantization to filament palette."""
 c=np.asarray(colours,float); idx=np.linspace(0,len(c)-1,min(filaments,len(c))).astype(int)
 centres=c[idx].copy()
 for _ in range(20):
  d=((c[:,None,:]-centres[None])**2).sum(2); lab=d.argmin(1)
  for k in range(len(centres)):
   if (lab==k).any(): centres[k]=c[lab==k].mean(0)
 return centres.astype(int).tolist(),lab.tolist()
