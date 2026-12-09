import argparse,json,sys
from .pipeline import run
from .generators import status
from .mesh import load_obj
from .inject import sweep
from .feather import METHODS as FEATHER_METHODS
from .controller import InjectHold
from .multiview import MultiviewHold,MultiviewUnavailable
def main(argv=None):
 if (argv if argv is not None else sys.argv[1:])[:1]==["cpu"]:
  from .cpu_pipeline import main as cpu_main
  return cpu_main((argv if argv is not None else sys.argv[1:])[1:])
 if (argv if argv is not None else sys.argv[1:])[:1]==["nco"]:
  # canonical NCO dense topology (slushai2/nco.py, NCO-DENSE.md):
  # --mode adaptive|guide|auto, --tier draft|print_dense|print_ready|
  # print_ready_max; legacy --tiers/--target forms still accepted.
  from .nco import main as nco_main
  return nco_main((argv if argv is not None else sys.argv[1:])[1:])
 ap=argparse.ArgumentParser(prog="slushai2")
 sub=ap.add_subparsers(dest="cmd",required=True)
 sub.add_parser("status")
 r=sub.add_parser("run"); r.add_argument("image"); r.add_argument("--out",default="out")
 r.add_argument("--preset",default="print_ready"); r.add_argument("--height-mm",type=float,default=75)
 r.add_argument("--generator"); r.add_argument("--mesh",help="external generated OBJ (spike path)")
 r.add_argument("--guide",help="TripoSR draft OBJ injected as guide")
 r.add_argument("--inject-ratio",default="auto",
   help="auto (minor controller decides, may HOLD), float in [0,1], or none")
 r.add_argument("--multiview",default="auto",choices=["auto","synthesize","off"],
   help="auto: synthesize sides if pool runner set; synthesize: require it; off")
 r.add_argument("--view-left"); r.add_argument("--view-right"); r.add_argument("--view-back")
 r.add_argument("--inject-feather",default="auto",
   choices=["auto"]+list(FEATHER_METHODS),
   help="auto (controller picks measured default), uniform (original "
        "scalar pull), or a feather method")
 r.add_argument("--multiview-force",action="store_true",
   help="override a multi-view consistency HOLD by hand")
 v=sub.add_parser("views",help="push-to-start local multi-view sides "
   "(cache -> local CPU -> pool fallback)")
 v.add_argument("image"); v.add_argument("--out",default="views-out")
 v.add_argument("--model",default="zero123plus-v1.2",
   choices=["zero123plus-v1.2","wonder3d","slushview-v0"])
 v.add_argument("--steps",type=int); v.add_argument("--seed",type=int,default=0)
 sub.add_parser("views-status",help="local CPU env + view cache status")
 sub.add_parser("guide-status",help="TripoSR CPU guide weights/code/venv probe")
 gd=sub.add_parser("guide",help="TripoSR CPU draft/guide mesh for inject ratio")
 gd.add_argument("image"); gd.add_argument("--out",default="guide.obj")
 gd.add_argument("--mc-resolution",type=int,default=128)
 gd.add_argument("--chunk-size",type=int,default=16384)
 gd.add_argument("--dense-preset",choices=["draft","print_ready","print_ready_max"],
   help="feed guide straight into NCO instant dense topology at this preset")
 dn=sub.add_parser("dense",help="legacy alias: guide-mode NCO dense (uniform Loop+P97) guide OBJ -> dense OBJ/STL file; canonical path is `nco --mode guide`")
 dn.add_argument("guide"); dn.add_argument("--out",default="dense.obj")
 dn.add_argument("--preset",default="print_ready",
   choices=["draft","print_ready","print_ready_max"])
 dn.add_argument("--target-triangles",type=int)
 dn.add_argument("--no-stl",action="store_true")
 sc=sub.add_parser("seed-cache",help="seed view cache from existing "
   "views dir (provenance kept, e.g. pool_seed)")
 sc.add_argument("image"); sc.add_argument("viewdir")
 sc.add_argument("--model",default="zero123plus-v1.2")
 sc.add_argument("--source",default="pool_seed")
 s=sub.add_parser("sweep",help="measure inject ratios guide vs strong")
 s.add_argument("guide"); s.add_argument("strong")
 s.add_argument("--ratios",default="0,0.25,0.5,0.75,1")
 s.add_argument("--methods",default="uniform",
   help="comma list of feather methods to sweep, e.g. uniform,fused")
 a=ap.parse_args(argv)
 if a.cmd=="status": print(json.dumps(status(),indent=2)); return 0
 if a.cmd=="guide-status":
  from .triposr_guide import probe
  print(json.dumps(probe(),indent=2)); return 0
 if a.cmd=="guide":
  from .triposr_guide import run_guide,TripoSRUnavailable
  try:
   rep=run_guide(a.image,a.out,mc_resolution=a.mc_resolution,
                 chunk_size=a.chunk_size)
   if a.dense_preset:
    from .nco_dense import densify_obj
    import os as _os
    dense_out=_os.path.splitext(a.out)[0]+"-dense.obj"
    rep["nco_dense"]=densify_obj(a.out,dense_out,preset=a.dense_preset)
   print(json.dumps(rep,indent=2))
  except TripoSRUnavailable as e:
   print(json.dumps({"status":"UNAVAILABLE","blockers":e.blockers},indent=2))
   return 4
  return 0
 if a.cmd=="dense":
  from .nco_dense import densify_obj
  print(json.dumps(densify_obj(a.guide,a.out,preset=a.preset,
    target_triangles=a.target_triangles,write_stl=not a.no_stl),indent=2))
  return 0
 if a.cmd=="views-status":
  from .local_multiview import status as mv_status
  print(json.dumps(mv_status(),indent=2)); return 0
 if a.cmd=="seed-cache":
  from .local_multiview import cache_store
  print(json.dumps(cache_store(a.image,a.viewdir,a.model,
                               source=a.source),indent=2)); return 0
 if a.cmd=="views":
  import os,time
  from .cleanup import clean_reference
  from .multiview import synthesize,build_manifest,consistency
  os.makedirs(a.out,exist_ok=True); t0=time.time()
  cleaned=os.path.join(a.out,"reference_clean.png")
  clean_reference(a.image,cleaned)
  try:
   synth=synthesize(cleaned,os.path.join(a.out,"multiview"),a.model,a.steps,a.seed)
  except MultiviewUnavailable as e:
   print(json.dumps({"status":"UNAVAILABLE","multiview":str(e)},indent=2))
   return 4
  mvdir=os.path.join(a.out,"multiview")
  man=build_manifest(cleaned,mvdir,synthesized=synth,model=a.model)
  man["consistency"]=consistency(man,mvdir)
  man["seconds"]=round(time.time()-t0,3)
  json.dump(man,open(os.path.join(mvdir,"multiview.json"),"w"),indent=2)
  print(json.dumps(man,indent=2)); return 0
 if a.cmd=="sweep":
  ratios=[float(x) for x in a.ratios.split(",")]
  print(json.dumps(sweep(load_obj(a.guide),load_obj(a.strong),ratios,
                       methods=tuple(a.methods.split(","))),indent=2)); return 0
 ratio=None if a.inject_ratio=="none" else a.inject_ratio
 try:
  views={k:v for k,v in [("left",a.view_left),("right",a.view_right),
                         ("back",a.view_back)] if v} or None
  print(json.dumps(run(a.image,a.out,a.preset,a.height_mm,a.generator,a.mesh,
                       inject_ratio=ratio,guide_mesh=a.guide,
                       multiview=a.multiview,view_files=views,
                       multiview_force=a.multiview_force,inject_feather=a.inject_feather),indent=2))
 except InjectHold as e:
  print(json.dumps({"status":"HOLD","controller":e.record},indent=2)); return 3
 except MultiviewHold as e:
  print(json.dumps({"status":"HOLD","multiview":e.record},indent=2)); return 3
 except MultiviewUnavailable as e:
  print(json.dumps({"status":"UNAVAILABLE","multiview":str(e)},indent=2)); return 4
 return 0
if __name__=="__main__": sys.exit(main())
