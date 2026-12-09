"""SlushAI 2.0 end-to-end: cleanup -> multiview -> generate -> remesh -> texture -> print-prep.
Inject ratio: TripoSR guide injected into the strong path at a tunable
ratio, governed by the minor controller (controller.py)."""
import json,os
from .cleanup import clean_reference
from .multiview import (build_manifest,synthesize,consistency,
                        MultiviewUnavailable,MultiviewHold)
from .generators import pick,status as gen_status
from .mesh import load_obj,stats
from .presets import get as preset
from .texture import bake
from .printprep import prep,quantize_colours
from .controller import sense,decide,InjectHold
from .inject import blend,silhouette_iou,depth_agreement
from .feather import feather_blend,inject_schedule
import numpy as np
def run(image,outdir,preset_name="print_ready",height_mm=75,generator=None,mesh_obj=None,
        inject_ratio="auto",guide_mesh=None,multiview="auto",view_files=None,
        multiview_force=False,inject_feather="auto"):
 """mesh_obj: bring-your-own generated mesh (spike/compare path) bypassing generator.
 inject_ratio: "auto" (minor controller decides, may HOLD), a float in
 [0,1] (explicit, overrides hold), or None (no injection).
 guide_mesh: TripoSR draft OBJ injected as guide.
 inject_feather: "auto" (controller picks, fused/frequency measured
 default), a feather.METHODS name, or "uniform" for the original
 scalar pull. Generator-side runs also write inject-schedule.json
 (stage/timestep/view feather contract) beside the report.
 multiview: "auto" (synthesize sides if pool runner configured, else
 manifest-only, never faked), "synthesize" (require runner), "off".
 view_files: {left/right/back: path} real uploaded side photos.
 Controller consistency-checks the set and HOLDs on conflict unless
 multiview_force overrides by hand."""
 os.makedirs(outdir,exist_ok=True); p=preset(preset_name); report={"preset":preset_name,"target_triangles":p["target_triangles"],"texture_size":p["texture"],"credits":p["credits"]}
 cleaned=os.path.join(outdir,"reference_clean.png")
 report["cleanup"]=clean_reference(image,cleaned)
 mvdir=os.path.join(outdir,"multiview"); synth=None; mv_note=None
 if multiview!="off" and not view_files:
  try: synth=synthesize(cleaned,mvdir)
  except MultiviewUnavailable as e:
   if multiview=="synthesize": raise
   mv_note=str(e)
 report["multiview"]=build_manifest(cleaned,mvdir,uploaded=view_files,synthesized=synth)
 if mv_note: report["multiview"]["synthesis_unavailable"]=mv_note
 if synth or view_files:
  rec=consistency(report["multiview"],mvdir)
  report["multiview"]["consistency"]=rec
  if rec["action"]=="hold" and not multiview_force:
   json.dump(report,open(os.path.join(outdir,"report.json"),"w"),indent=2)
   raise MultiviewHold(rec)
  if rec["action"]=="hold": rec["reasons"].append("hold overridden by hand (multiview_force)")
  # SlushView learning ledger: every run is a training signal,
  # license-gated (NC outputs signal-only, never pixel targets)
  try:
   import sys as _s; _s.path.insert(0, os.path.join(os.path.dirname(__file__),".."))
   from slushview.learning import LearningLedger
   _model = report["multiview"].get("synthesis_model") or "uploaded"
   _views = {v["file"]: os.path.join(mvdir, v["file"])
             for v in report["multiview"]["views"]}
   report["slushview_learning"] = LearningLedger().log_run(
       cleaned, _model, views=_views,
       consistency={"action": rec["action"], "reasons": rec["reasons"]},
       outcome=rec["action"])
  except Exception as _e:
   report["slushview_learning"] = {"error": str(_e)}
 report["generators"]=gen_status()
 guide=load_obj(guide_mesh) if guide_mesh else None
 explicit=None if inject_ratio in ("auto",None) else float(inject_ratio)
 ratio=None; record=None
 if mesh_obj:
  report["generator"]="external_mesh"; raw=mesh_obj
  mesh=load_obj(raw)
  if inject_ratio is not None and guide is not None:
   record=decide(sense(report["cleanup"],guide,mesh,strong_available=True),explicit)
   report["inject"]={"mode":"local_blend","controller":record}
   if record["action"]=="hold":
    json.dump(report,open(os.path.join(outdir,"report.json"),"w"),indent=2)
    raise InjectHold(record)
   ratio=record["ratio"]
   feather_method=(record["feather_method"] if inject_feather=="auto"
                   else inject_feather)
   before=stats(mesh)
   mesh,feather_info=feather_blend(guide,mesh,ratio,feather_method,
                                   return_info=True)
   report["inject"].update({"ratio":ratio,"feather":feather_info,
    "before":before,"after":stats(mesh),
    "silhouette_iou_vs_guide":round(silhouette_iou(guide,mesh),4),
    "depth_agreement_vs_guide":round(depth_agreement(guide,mesh),4)})
 else:
  g=pick(generator); report["generator"]=g.name
  if inject_ratio is not None and guide is not None:
   record=decide(sense(report["cleanup"],guide,None,strong_available=True),explicit)
   report["inject"]={"mode":"generator_side","controller":record}
   if record["action"]=="hold":
    json.dump(report,open(os.path.join(outdir,"report.json"),"w"),indent=2)
    raise InjectHold(record)
   ratio=record["ratio"]; report["inject"]["ratio"]=ratio
   feather_method=(record["feather_method"] if inject_feather=="auto"
                   else inject_feather)
   schedule=inject_schedule(ratio,feather_method)
   schedule_path=os.path.join(outdir,"inject-schedule.json")
   json.dump(schedule,open(schedule_path,"w"),indent=2)
   report["inject"].update({"feather_method":feather_method,
                            "schedule":schedule_path})
  raw=g.generate(cleaned,os.path.join(outdir,"raw.obj"),
                 inject_ratio=ratio,guide_obj=guide_mesh,
                 inject_schedule=(os.path.join(outdir,"inject-schedule.json")
                                  if guide is not None and inject_ratio is not None
                                  else None),
                 multiview=os.path.join(mvdir,"multiview.json")
                 if (synth or view_files) else None)
  mesh=load_obj(raw)
 report["raw_mesh"]=stats(mesh)
 # NCO instant dense topology: Loop subdivision + P97 addressing +
 # exact closure residuals, to the preset's Printara triangle tier.
 from .nco_dense import densify as _nco_densify
 from .mesh import Mesh as _Mesh
 _base=mesh.largest_component()
 _v,_f,_c,_dense_report=_nco_densify(_base.v,_base.f,None,
                                     target_triangles=p["target_triangles"])
 dense=_Mesh(_v,_f); report["remeshed"]=stats(dense)
 report["nco_dense"]=_dense_report
 tex=bake(dense,cleaned,os.path.join(outdir,"texture"),size=p["texture"]); report["texture"]=tex
 printed,prep_report=prep(dense,height_mm=height_mm); report["printprep"]=prep_report
 colours=np.load(os.path.join(outdir,"texture","vertex_colours.npy"))
 palette,labels=quantize_colours(colours,filaments=6)
 report["multicolour"]={"filaments":6,"palette_rgb":palette}
 printed.save_obj(os.path.join(outdir,"model.obj")); printed.save_stl(os.path.join(outdir,"model.stl"))
 report["final_mesh"]=stats(printed)
 json.dump(report,open(os.path.join(outdir,"report.json"),"w"),indent=2)
 return report
