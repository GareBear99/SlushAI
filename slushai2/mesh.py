"""OBJ/STL mesh IO + repair stats, pure python/numpy."""
import numpy as np, struct
class Mesh:
 def __init__(self,v,f): self.v=np.asarray(v,float); self.f=np.asarray(f,int)
 @property
 def triangles(self): return len(self.f)
 def bounds(self): return self.v.min(0),self.v.max(0)
 def watertight(self):
  from collections import Counter
  e=Counter()
  for a,b,c in self.f:
   for x,y in ((a,b),(b,c),(c,a)): e[tuple(sorted((int(x),int(y))))]+=1
  return bool(e) and all(v==2 for v in e.values())
 def components(self):
  parent=list(range(len(self.v)))
  def find(x):
   while parent[x]!=x: parent[x]=parent[parent[x]];x=parent[x]
   return x
  for a,b,c in self.f:
   for x,y in ((a,b),(b,c)):
    rx,ry=find(int(x)),find(int(y))
    if rx!=ry: parent[rx]=ry
  used=set(int(i) for tri in self.f for i in tri)
  return len(set(find(i) for i in used))
 def largest_component(self):
  from collections import Counter,defaultdict
  parent=list(range(len(self.v)))
  def find(x):
   while parent[x]!=x: parent[x]=parent[parent[x]];x=parent[x]
   return x
  for a,b,c in self.f:
   for x,y in ((a,b),(b,c)):
    rx,ry=find(int(x)),find(int(y))
    if rx!=ry: parent[rx]=ry
  roots=[find(int(a)) for a,b,c in self.f]; keep_root=Counter(roots).most_common(1)[0][0]
  faces=[f for f,r in zip(self.f,roots) if r==keep_root]
  return Mesh(self.v,faces).compact()
 def compact(self):
  used=sorted(set(int(i) for tri in self.f for i in tri)); remap={o:n for n,o in enumerate(used)}
  return Mesh(self.v[used],[[remap[int(i)] for i in tri] for tri in self.f])
 def scale_to_height_mm(self,height_mm):
  lo,hi=self.bounds(); h=hi[1]-lo[1]
  if h<=0: raise ValueError("zero height")
  s=height_mm/h; v=(self.v-lo)*s; return Mesh(v,self.f)
 def subdivide(self):
  """Loop-style midpoint subdivision x4 triangles (dense remesh upsample step)."""
  cache={}; verts=list(self.v); faces=[]
  def mid(a,b):
   k=tuple(sorted((int(a),int(b))))
   if k not in cache: cache[k]=len(verts); verts.append((self.v[a]+self.v[b])/2)
   return cache[k]
  for a,b,c in self.f:
   ab,bc,ca=mid(a,b),mid(b,c),mid(c,a)
   faces+=[(a,ab,ca),(ab,b,bc),(ca,bc,c),(ab,bc,ca)]
  return Mesh(np.array(verts),faces)
 def remesh_to(self,target):
  m=self.largest_component()
  while m.triangles*4<=target and m.triangles<target: m=m.subdivide()
  return m
 def save_obj(self,path):
  with open(path,"w") as fh:
   for x,y,z in self.v: fh.write(f"v {x} {y} {z}\n")
   for a,b,c in self.f: fh.write(f"f {a+1} {b+1} {c+1}\n")
 def save_stl(self,path):
  with open(path,"wb") as fh:
   fh.write(b"SlushAI2.0".ljust(80,b"\0")); fh.write(struct.pack("<I",len(self.f)))
   for a,b,c in self.f:
    n=np.cross(self.v[b]-self.v[a],self.v[c]-self.v[a]); ln=np.linalg.norm(n); n=n/ln if ln else n
    fh.write(struct.pack("<3f",*n))
    for i in (a,b,c): fh.write(struct.pack("<3f",*self.v[i]))
    fh.write(struct.pack("<H",0))
def load_obj(path):
 v=[];f=[]
 for line in open(path):
  p=line.split()
  if not p: continue
  if p[0]=="v": v.append([float(x) for x in p[1:4]])
  elif p[0]=="f": f.append([int(x.split("/")[0])-1 for x in p[1:4]])
 return Mesh(v,f)
def stats(m):
 lo,hi=m.bounds()
 return {"vertices":len(m.v),"triangles":m.triangles,"watertight":m.watertight(),
 "components":m.components(),"bounds_mm_or_units":[[float(x) for x in lo],[float(x) for x in hi]]}
