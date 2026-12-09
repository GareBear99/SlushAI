import os,sys,json,shutil
sys.path.insert(0,os.path.join(os.path.dirname(__file__),".."))
from PIL import Image,ImageDraw
from slushai2.multiview import (split_zero123pp_tile,build_manifest,consistency,
                                synthesize,MultiviewUnavailable,MultiviewHold,
                                ZERO123PP_TILES)
from slushai2.mesh import Mesh
from slushai2.pipeline import run

def subject(path,w=160,h=240,colour=(180,60,30),size=400):
    im=Image.new("RGB",(size,size),(255,255,255)); d=ImageDraw.Draw(im)
    d.ellipse([(size-w)//2,(size-h)//2,(size+w)//2,(size+h)//2],fill=colour)
    im.save(path)

def tile(path):
    # 3 rows x 2 cols of 320px views, same subject each (consistent set)
    im=Image.new("RGB",(640,960),(255,255,255)); d=ImageDraw.Draw(im)
    for i in range(6):
        r,c=divmod(i,2); x,y=c*320,r*320
        d.ellipse([x+90,y+40,x+230,y+280],fill=(180,60,30))
    im.save(path)

def test(tmp="/tmp/slushai2-multiview"):
    shutil.rmtree(tmp,ignore_errors=True); os.makedirs(tmp)
    # tile split: six labeled views, true azimuths, synthesized provenance
    tile(f"{tmp}/tile.png")
    views=split_zero123pp_tile(f"{tmp}/tile.png",f"{tmp}/mv")
    assert [v["azimuth"] for v in views]==[t["azimuth"] for t in ZERO123PP_TILES]
    assert all(v["provenance"]=="synthesized" for v in views)
    # manifest: front uploaded, cardinal right/left exact, back approx flagged
    subject(f"{tmp}/front.png")
    m=build_manifest(f"{tmp}/front.png",f"{tmp}/mv",synthesized=views)
    assert m["views"][0]["provenance"]=="uploaded"
    assert m["cardinal"]["right"]["exact"] and m["cardinal"]["right"]["azimuth"]==90
    assert m["cardinal"]["left"]["exact"] and m["cardinal"]["left"]["azimuth"]==270
    assert not m["cardinal"]["back"]["exact"] and m["cardinal"]["back"]["off_by_degrees"]==30
    assert m["model_info"]["commercial_ok"] is False  # CC-BY-NC gate visible
    # consistent set fuses
    rec=consistency(m,f"{tmp}/mv")
    assert rec["action"]=="fuse", rec
    # alien side (tiny green blob) conflicts -> HOLD, not a guess
    subject(f"{tmp}/alien.png",w=40,h=40,colour=(20,200,60))
    m2=build_manifest(f"{tmp}/front.png",f"{tmp}/mv2",
                      uploaded={"left":f"{tmp}/alien.png",
                                "right":f"{tmp}/front.png",
                                "back":f"{tmp}/front.png"})
    assert all(v["provenance"]=="uploaded" for v in m2["views"])
    rec2=consistency(m2,f"{tmp}/mv2")
    assert rec2["action"]=="hold", rec2
    # no runner configured -> honest unavailable, never faked views
    os.environ.pop("SLUSHAI_MULTIVIEW_CMD",None)
    try:
        synthesize(f"{tmp}/front.png",f"{tmp}/mv3")
        raise AssertionError("expected MultiviewUnavailable")
    except MultiviewUnavailable: pass
    # pipeline: uploaded consistent sides fuse; alien side holds; force overrides
    v=[(0,0,0),(1,0,0),(1,1,0),(0,1,0),(0,0,1),(1,0,1),(1,1,1),(0,1,1)]
    f=[(0,1,2),(0,2,3),(4,6,5),(4,7,6),(0,4,5),(0,5,1),(1,5,6),(1,6,2),
       (2,6,7),(2,7,3),(3,7,4),(3,4,0)]
    Mesh(v,f).save_obj(f"{tmp}/raw.obj")
    sides={k:f"{tmp}/front.png" for k in ("left","right","back")}
    r=run(f"{tmp}/front.png",f"{tmp}/out1",preset_name="draft",
          mesh_obj=f"{tmp}/raw.obj",view_files=sides)
    assert r["multiview"]["consistency"]["action"]=="fuse"
    bad=dict(sides,left=f"{tmp}/alien.png")
    try:
        run(f"{tmp}/front.png",f"{tmp}/out2",preset_name="draft",
            mesh_obj=f"{tmp}/raw.obj",view_files=bad)
        raise AssertionError("expected MultiviewHold")
    except MultiviewHold as e:
        assert json.load(open(f"{tmp}/out2/report.json"))["multiview"]["consistency"]["action"]=="hold"
    r=run(f"{tmp}/front.png",f"{tmp}/out3",preset_name="draft",
          mesh_obj=f"{tmp}/raw.obj",view_files=bad,multiview_force=True)
    assert r["multiview"]["consistency"]["action"]=="hold"  # recorded, overridden
    # auto with no runner: manifest-only, note recorded, no fake views
    r=run(f"{tmp}/front.png",f"{tmp}/out4",preset_name="draft",
          mesh_obj=f"{tmp}/raw.obj")
    assert "synthesis_unavailable" in r["multiview"]
    assert len(r["multiview"]["views"])==1
    print(json.dumps({"cardinal":m["cardinal"],
                      "fuse_checks":[c["name"]+":"+c["verdict"] for c in rec["checks"]],
                      "hold_checks":[c["name"]+":"+c["verdict"] for c in rec2["checks"]]},
                     indent=2))
    print("PASS")
if __name__=="__main__": test()
