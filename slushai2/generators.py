"""Generator adapters. TRELLIS.2 primary (MIT, ~24GB VRAM, official
single-image), Hunyuan3D-2mv labeled multi-view consumer (license
check), TripoSR draft fallback. Adapters raise honestly when weights/GPU absent
instead of faking output."""
import os,shutil,subprocess
class GeneratorUnavailable(RuntimeError): pass
class Base:
 name="base"; vram_gb=0
 def available(self): return False,"not configured"
 def generate(self,front_png,out_obj,inject_ratio=None,guide_obj=None,multiview=None,inject_schedule=None): raise GeneratorUnavailable(self.name)
 def _cmd(self,env,front_png,out_obj,inject_ratio,guide_obj,multiview=None,inject_schedule=None):
  # inject ratio = TripoSR guide conditioning strength for the runner
  cmd=os.environ[env].split()+[front_png,out_obj]
  if inject_ratio is not None: cmd+=["--inject-ratio",str(inject_ratio)]
  if guide_obj: cmd+=["--guide",guide_obj]
  if inject_schedule: cmd+=["--inject-schedule",inject_schedule]
  if multiview: cmd+=["--multiview",multiview]
  return cmd
class Trellis2(Base):
 name="trellis2-4b"; vram_gb=24
 def available(self):
  cmd=os.environ.get("SLUSHAI_TRELLIS_CMD")
  return (bool(cmd and shutil.which(cmd.split()[0])), "set SLUSHAI_TRELLIS_CMD to TRELLIS.2 runner" if not cmd else cmd)
 def generate(self,front_png,out_obj,inject_ratio=None,guide_obj=None,multiview=None,inject_schedule=None):
  ok,why=self.available()
  if not ok: raise GeneratorUnavailable(f"TRELLIS.2 unavailable: {why}")
  subprocess.run(self._cmd("SLUSHAI_TRELLIS_CMD",front_png,out_obj,inject_ratio,guide_obj,multiview,inject_schedule),check=True)
  return out_obj
class Hunyuan(Base):
 name="hunyuan3d-2.1"; vram_gb=16
 def available(self):
  cmd=os.environ.get("SLUSHAI_HUNYUAN_CMD")
  return (bool(cmd), "set SLUSHAI_HUNYUAN_CMD; Hunyuan3D-2mv consumes labeled front/back/left/right views; Tencent Community License (EU/UK/South Korea excluded)")
 def generate(self,front_png,out_obj,inject_ratio=None,guide_obj=None,multiview=None,inject_schedule=None):
  ok,why=self.available()
  if not ok: raise GeneratorUnavailable(f"Hunyuan unavailable: {why}")
  subprocess.run(self._cmd("SLUSHAI_HUNYUAN_CMD",front_png,out_obj,inject_ratio,guide_obj,multiview,inject_schedule),check=True)
  return out_obj
class TripoSR(Base):
 # CPU guide/draft generator: local weights+vendor+venv via triposr_guide
 # (skimage marching cubes, no GPU, no torchmcubes build). An explicit
 # SLUSHAI_TRIPOSR_CMD runner still takes precedence when set.
 name="triposr-draft"; vram_gb=0
 def available(self):
  cmd=os.environ.get("SLUSHAI_TRIPOSR_CMD")
  if cmd: return (True, cmd)
  from .triposr_guide import probe
  info=probe()
  if info["available"]:
   return (True, f"local CPU guide: {info['python']} + {info['vendor']} + cached weights")
  return (False, "; ".join(info["blockers"]))
 def generate(self,front_png,out_obj,inject_ratio=None,guide_obj=None,multiview=None,inject_schedule=None):
  if os.environ.get("SLUSHAI_TRIPOSR_CMD"):
   subprocess.run(self._cmd("SLUSHAI_TRIPOSR_CMD",front_png,out_obj,inject_ratio,guide_obj,multiview,inject_schedule),check=True)
   return out_obj
  from .triposr_guide import run_guide,TripoSRUnavailable
  try:
   run_guide(front_png,out_obj,
             mc_resolution=int(os.environ.get("SLUSHAI_TRIPOSR_MC","128")))
  except TripoSRUnavailable as e:
   raise GeneratorUnavailable(f"TripoSR unavailable: {e}")
  return out_obj
ORDER=[Trellis2(),Hunyuan(),TripoSR()]
def pick(preferred=None):
 for g in ORDER:
  if preferred and g.name!=preferred: continue
  ok,_=g.available()
  if ok: return g
 raise GeneratorUnavailable("no generator configured: "+", ".join(f"{g.name}({g.available()[1]})" for g in ORDER))
def status(): return [{"name":g.name,"vram_gb":g.vram_gb,"available":g.available()[0],"note":g.available()[1]} for g in ORDER]
