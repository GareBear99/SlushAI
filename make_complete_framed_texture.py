#!/usr/bin/env python3
"""Complete SlushAI: framed donors + texture on original-quality human.

Base = original-quality human (rembg human_seg fg0.85, TripoSR mc320,
image-guided displacement), Loop-densified x1 for detail sampling.
Framed head/torso donors regenerated via the SAME original route
(rembg human_seg -> fg0.85 grey -> TripoSR mc320 direct), not the old
saturation-mask mc256 donors. Donor high-frequency detail + photo
band-pass feather-transferred region/front gated, displacement FIELD
graph-smoothed (mesh never smoothed after detail), back exactly 0.
Texture constructed, hallucinated vertex colour discarded entirely:
front = exact photo projection (delight, alpha-gated), back = theorized
hair-mass/skin from photo palette, sides blended. 4096 cylindrical
basecolor/normal/roughness bake, OBJ+MTL+GLB, Gouraud proof panel+GIF.
No repo/release update -- proof for Gary's call first.
"""
import json, os, struct, subprocess, sys, time
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage
from scipy.spatial import cKDTree
ROOT = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, ROOT)
from make_detail_restore import (load_coloured, roughness, manifold_stats,
    vertex_normals, edges_of, neighbour_mean, smoothstep)
from slushai2.nco_dense import loop_subdivide
from slushai2.triposr_guide import probe
from slushai2.cpu_pipeline import render as grender_raw
from slushai2.mesh import Mesh

OUT = os.path.join(ROOT, "proof/complete-framed-texture-20261209")
os.makedirs(OUT, exist_ok=True)
STAMP = time.strftime("%Y%m%d-%H%M%S"); t0 = time.time()
PHOTO = os.path.join(ROOT, "preview/original-human.png")
BASE = os.path.join(ROOT, "proof/original-quality-human-20261209/human-humanseg-smoothdisp.obj")
RGBA = os.path.join(ROOT, "proof/original-quality-human-20261209/human-rgba-u2net_human_seg.png")

photo = Image.open(PHOTO).convert("RGB")
rgba = np.asarray(Image.open(RGBA).convert("RGBA")).astype(float)
alpha = rgba[:, :, 3] / 255.0
ys, xs = np.where(alpha > 0.05)
sy0, sy1, sx0, sx1 = ys.min(), ys.max()+1, xs.min(), xs.max()+1
print("subject bbox", sx0, sy0, sx1, sy1, photo.size, flush=True)

REGIONS = [  # name, crop y-frac of subject (from top), target yn range, x half/H, p95 amp
    ("head",  (0.00, 0.32), (0.76, 1.005), 0.17, 0.0028),
    ("torso", (0.24, 0.60), (0.46, 0.85),  0.20, 0.0022),
]

def framed_donor(name, fy0, fy1):
    opath = os.path.join(OUT, f"framed-{name}-donor-mc320.obj")
    if os.path.exists(opath):
        print(name, "donor cached", flush=True); return opath
    cy0 = int(sy0 + fy0*(sy1-sy0)); cy1 = int(sy0 + fy1*(sy1-sy0))
    pad = int(0.45*(sx1-sx0))
    crop = photo.crop((max(0, sx0-pad), max(0, cy0-6),
                       min(photo.width, sx1+pad), min(photo.height, cy1+6)))
    crop = crop.resize((crop.width*3, crop.height*3), Image.LANCZOS)
    cpath = os.path.join(OUT, f"framed-{name}-crop.png"); crop.save(cpath)
    rpath = os.path.join(OUT, f"framed-{name}-rgba.png")
    code = ("from rembg import remove,new_session;from PIL import Image;"
            f"im=Image.open({cpath!r}).convert('RGB');"
            f"remove(im,session=new_session('u2net_human_seg')).save({rpath!r})")
    subprocess.run([os.path.join(ROOT, ".venv-rembg/bin/python"), "-c", code], check=True)
    r = np.asarray(Image.open(rpath).convert("RGBA")).astype(float)
    a = r[:, :, 3]/255.0
    yy, xx = np.where(a > 0.05)
    if len(yy) < 100:  # rembg failed on crop: fall back to crop itself on grey
        subj = crop
        print(name, "rembg empty, crop fallback", flush=True)
    else:
        c = r[yy.min():yy.max()+1, xx.min():xx.max()+1]
        comp = c[:, :, :3]*(c[:, :, 3:4]/255) + 127.5*(1-c[:, :, 3:4]/255)
        subj = Image.fromarray(comp.astype(np.uint8))
    scale = (512*0.85)/max(subj.width, subj.height)
    sr = subj.resize((max(1, round(subj.width*scale)), max(1, round(subj.height*scale))), Image.LANCZOS)
    canvas = Image.new("RGB", (512, 512), (128, 128, 128))
    canvas.paste(sr, ((512-sr.width)//2, (512-sr.height)//2))
    inp = os.path.join(OUT, f"framed-{name}-input-fg085.png"); canvas.save(inp)
    info = probe(); assert info["available"], info["blockers"]
    env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    cmd = [info["python"], os.path.join(ROOT, "slushai2/triposr_worker.py"), inp, opath,
           "--vendor", info["vendor"], "--weights", info["weights"],
           "--mc-resolution", "320", "--chunk-size", "32768"]
    print(name, "TripoSR mc320 framed donor...", flush=True)
    p = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=1800)
    print(p.stdout[-800:], p.stderr[-800:], flush=True); assert p.returncode == 0
    return opath

donors = {name: framed_donor(name, fy0, fy1) for name, (fy0, fy1), *_ in REGIONS}

# ---- base densified ----
v0, f0, c0 = load_coloured(BASE)
v, f, cols = loop_subdivide(v0, f0, c0)
print("base", len(v0), len(f0), "-> densified", len(v), len(f), flush=True)
lo, hi = v.min(0), v.max(0); H = float(hi[1]-lo[1])
yn = (v[:, 1]-lo[1])/H; cx = 0.5*(lo[0]+hi[0]); xn = (v[:, 0]-cx)/H
vn = vertex_normals(v, f)
front = vn[:, 2] > 0.45; back = vn[:, 2] <= 0.05
def region_mask(yr, xh):
    return front & (yn >= yr[0]) & (yn <= yr[1]) & (np.abs(xn) <= xh)
before = {name: roughness(v, f, region_mask(yr, xh)) for name, _, yr, xh, _ in REGIONS}
e_tgt = edges_of(f)

# photo band-pass field (exact photo, subject-mapped)
pic = np.asarray(photo).astype(float); lum = pic.mean(2)
band = lum - ndimage.gaussian_filter(lum, 2.0)
band = ndimage.gaussian_filter(band, 1.0)
u_img = sx0 + (v[:, 0]-lo[0])/(hi[0]-lo[0])*(sx1-sx0)
v_img = sy1 - yn*(sy1-sy0)
band_s = ndimage.map_coordinates(band, [v_img, u_img], order=1, mode="nearest")
alpha_s = ndimage.map_coordinates(alpha, [v_img, u_img], order=1, mode="nearest")

cur = v.copy(); infos = {}
for name, _, yr, xh, amp95 in REGIONS:
    dv, df, dc = load_coloured(donors[name])
    sel = region_mask(yr, xh)
    tlo, thi = cur[sel].min(0), cur[sel].max(0)
    dlo, dhi = dv.min(0), dv.max(0)
    scale = (thi-tlo)/np.maximum(dhi-dlo, 1e-9)
    donor = (dv-(dlo+dhi)/2)*scale + (tlo+thi)/2
    e = edges_of(df); sm = donor.copy()
    for _ in range(10):
        sm = 0.5*sm + 0.5*neighbour_mean(sm, e, len(sm))
    detail = donor - sm
    tree = cKDTree(donor)
    kd, ki = tree.query(cur, k=8, workers=-1)
    w_idw = 1.0/(kd**2+1e-8); w_idw /= w_idw.sum(1, keepdims=True)
    sampled = np.einsum("nk,nkd->nd", w_idw, detail[ki])
    vn_c = vertex_normals(cur, f)
    scalar = np.einsum("ij,ij->i", sampled, vn_c)
    # calibrate donor detail to p95 amplitude in region
    p95 = np.percentile(np.abs(scalar[sel]), 95) or 1e-9
    scalar = scalar * (amp95/p95)
    # photo band-pass, aligned detail (eyes/bangs/creases), smaller amp
    bp = band_s/64.0
    bp95 = np.percentile(np.abs(bp[sel]), 95) or 1e-9
    scalar = scalar + bp*(0.0012/bp95)*np.clip(alpha_s*1.5, 0, 1)
    # gates
    w_gate = smoothstep(0.05, 0.45, vn_c[:, 2])
    w_y = smoothstep(yr[0]-0.03, yr[0]+0.03, yn)*(1-smoothstep(yr[1]-0.03, yr[1]+0.03, yn))
    w_x = 1-smoothstep(xh-0.03, xh+0.03, np.abs(xn))
    w_dist = np.exp(-(kd[:, 0]/(0.02*H))**2)
    scalar = scalar * w_gate * w_y * w_x * (0.35+0.65*w_dist)
    scalar[back] = 0.0
    # smooth displacement FIELD only (kills stair noise, mesh untouched)
    for _ in range(6):
        scalar = 0.5*scalar + 0.5*neighbour_mean(scalar[:, None], e_tgt, len(v))[:, 0]
        scalar[back] = 0.0
    scalar = np.clip(scalar, -0.006, 0.006); scalar[back] = 0.0
    cur = cur + vn_c*scalar[:, None]
    infos[name] = {"donor_verts": int(len(dv)), "donor_tris": int(len(df)),
        "donor_watertight": manifold_stats(dv, df)["watertight_manifold"],
        "target_region_verts": int(sel.sum()),
        "disp_p95_region": float(np.percentile(np.abs(scalar[sel]), 95)),
        "disp_max": float(np.abs(scalar).max()),
        "back_max_disp": float(np.abs(scalar[back]).max()),
        "roughness_before": before[name],
        "roughness_after": roughness(cur, f, sel),
        "seconds_so_far": round(time.time()-t0, 1)}
    print(name, json.dumps(infos[name]), flush=True)
back_moved = int((np.linalg.norm(cur-v, axis=1)[back] > 0).sum())

# ---- texture constructed; hallucinated colour discarded ----
blur = ndimage.gaussian_filter(lum, 18)
subj_mask = alpha > 0.5
pic_d = np.clip(pic*(np.median(lum[subj_mask])/np.maximum(blur, 1))[:, :, None]**0.55, 0, 255)
front_c = np.stack([ndimage.map_coordinates(pic_d[:, :, c], [v_img, u_img],
                    order=1, mode="nearest") for c in range(3)], axis=1)
wf = smoothstep(0.05, 0.45, vn[:, 2])*np.clip(alpha_s*1.4, 0, 1)
# palette from photo: hair = dark subject pixels, skin = pale subject pixels
dark = subj_mask & (lum < 70); pale = subj_mask & (lum > 180)
hair_rgb = np.median(pic[dark], axis=0) if dark.sum() > 50 else np.array([25., 20, 22])
skin_rgb = np.median(pic[pale], axis=0) if pale.sum() > 50 else np.array([245., 220, 205])
# theorized back: hair mass upper/central, skin below, strand + spine shading
hair_w = smoothstep(0.55, 0.72, yn)*(1-smoothstep(0.10, 0.16, np.abs(xn)))
strand = 0.92 + 0.08*np.sin(xn*260.0)
spine = 1 - 0.10*np.exp(-(xn/0.012)**2)*smoothstep(0.45, 0.65, yn)*(1-smoothstep(0.80, 0.92, yn))
back_c = (hair_rgb[None, :]*hair_w[:, None] + skin_rgb[None, :]*(1-hair_w[:, None]))
back_c = back_c*strand[:, None]*spine[:, None]
tex = np.clip(front_c*wf[:, None] + back_c*(1-wf[:, None]), 0, 255)
face_sel = front & (yn > 0.84) & (yn < 0.97) & (np.abs(xn) < 0.05)
pink = (tex[:, 0] > 150) & (tex[:, 0]-tex[:, 1] > 45)
back_strict = vn[:, 2] < -0.5

# ---- 4096 cylindrical bake ----
S = 4096
uu = 0.5 + np.arctan2(cur[:, 0]-cx, cur[:, 2])/(2*np.pi); vv = yn
px = np.clip((uu*(S-1)).astype(int), 0, S-1); py = np.clip(((1-vv)*(S-1)).astype(int), 0, S-1)
def bake(values, default, r=2):
    acc = np.zeros((S, S, values.shape[1])); cnt = np.zeros((S, S))
    for dy in range(-r, r+1):
        for dx in range(-r, r+1):
            yy = np.clip(py+dy, 0, S-1); xx = np.clip(px+dx, 0, S-1)
            for c in range(values.shape[1]):
                np.add.at(acc[:, :, c], (yy, xx), values[:, c])
            np.add.at(cnt, (yy, xx), 1)
    filled = cnt > 0
    img = np.tile(np.array(default, float), (S, S, 1))
    img[filled] = acc[filled]/cnt[filled][:, None]
    _, inds = ndimage.distance_transform_edt(~filled, return_indices=True)
    return img[inds[0], inds[1]], float(filled.mean())
base_img, coverage = bake(tex, [235, 215, 200])
Image.fromarray(np.clip(base_img, 0, 255).astype(np.uint8)).save(os.path.join(OUT, "texture_basecolor_4096.png"))
disp_total = np.linalg.norm(cur-v, axis=1)
height, _ = bake((disp_total/(disp_total.max()+1e-9)*0.5+0.5)[:, None], [0.5])
hgt = ndimage.gaussian_filter(height[:, :, 0], 2)
gy, gx = np.gradient(hgt)
nmap = np.stack([-gx*6.0, gy*6.0, np.ones_like(hgt)], axis=2)
nmap /= np.linalg.norm(nmap, axis=2, keepdims=True)
Image.fromarray(((nmap*0.5+0.5)*255).astype(np.uint8)).save(os.path.join(OUT, "texture_normal_4096.png"))
hair_v = tex.mean(1) < 70
rmap, _ = bake(np.where(hair_v, 0.55, 0.82)[:, None], [0.8])
Image.fromarray(np.clip(np.repeat(rmap, 3, axis=2)*255, 0, 255).astype(np.uint8)).save(
    os.path.join(OUT, "texture_roughness_4096.png"))
print("bake coverage", coverage, f"{time.time()-t0:.0f}s", flush=True)

# ---- exports ----
with open(os.path.join(OUT, "model-complete.mtl"), "w") as fh:
    fh.write("newmtl slush\nKd 1 1 1\nmap_Kd texture_basecolor_4096.png\n"
             "map_Bump texture_normal_4096.png\nmap_Roughness texture_roughness_4096.png\n")
with open(os.path.join(OUT, "model-complete.obj"), "w") as fh:
    fh.write("# SlushAI complete framed donors+texture proof, no release\nmtllib model-complete.mtl\n")
    for p, c in zip(cur, tex):
        fh.write(f"v {p[0]:.6f} {p[1]:.6f} {p[2]:.6f} {c[0]/255:.4f} {c[1]/255:.4f} {c[2]/255:.4f}\n")
    for a_, b_ in zip(uu, vv):
        fh.write(f"vt {a_:.5f} {b_:.5f}\n")
    fh.write("usemtl slush\n")
    for t in f:
        fh.write(f"f {t[0]+1}/{t[0]+1} {t[1]+1}/{t[1]+1} {t[2]+1}/{t[2]+1}\n")
def save_glb(path):
    import io
    buf = io.BytesIO()
    Image.fromarray(np.clip(base_img, 0, 255).astype(np.uint8)).resize((2048, 2048)).save(buf, "PNG")
    png = buf.getvalue()
    pos = cur.astype("<f4"); nrm = vertex_normals(cur, f).astype("<f4")
    uv = np.stack([uu, 1-vv], axis=1).astype("<f4")
    col = np.hstack([np.clip(tex, 0, 255), np.full((len(cur), 1), 255)]).astype(np.uint8)
    idx = f.astype("<u4").ravel()
    blobs = [pos.tobytes(), nrm.tobytes(), uv.tobytes(), col.tobytes(), idx.tobytes(), png]
    views, offset = [], 0
    for i, b in enumerate(blobs):
        views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(b),
                      **({"target": 34963} if i == 4 else {"target": 34962} if i < 4 else {})})
        offset += len(b); offset += (-offset) % 4
    gltf = {"asset": {"version": "2.0", "generator": "slushai2 complete-framed-texture"},
        "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1,
                    "TEXCOORD_0": 2, "COLOR_0": 3}, "indices": 4, "material": 0, "mode": 4}]}],
        "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0},
                        "metallicFactor": 0.0, "roughnessFactor": 0.82}, "doubleSided": True}],
        "textures": [{"source": 0}], "images": [{"bufferView": 5, "mimeType": "image/png"}],
        "buffers": [{"byteLength": offset}], "bufferViews": views,
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": len(pos), "type": "VEC3",
             "min": [float(z) for z in cur.min(0)], "max": [float(z) for z in cur.max(0)]},
            {"bufferView": 1, "componentType": 5126, "count": len(nrm), "type": "VEC3"},
            {"bufferView": 2, "componentType": 5126, "count": len(uv), "type": "VEC2"},
            {"bufferView": 3, "componentType": 5121, "count": len(col), "type": "VEC4", "normalized": True},
            {"bufferView": 4, "componentType": 5125, "count": len(idx), "type": "SCALAR"}]}
    js = json.dumps(gltf).encode(); js += b" " * ((-len(js)) % 4)
    bin_chunk = b"".join(b + b"\0" * ((-len(b)) % 4) for b in blobs)
    with open(path, "wb") as fh:
        fh.write(struct.pack("<III", 0x46546C67, 2, 12+8+len(js)+8+len(bin_chunk)))
        fh.write(struct.pack("<II", len(js), 0x4E4F534A)); fh.write(js)
        fh.write(struct.pack("<II", len(bin_chunk), 0x004E4942)); fh.write(bin_chunk)
glb = os.path.join(OUT, "model-complete.glb"); save_glb(glb)
# GLB parse-back verify
raw = open(glb, "rb").read()
magic, ver, length = struct.unpack("<III", raw[:12])
jlen, jtype = struct.unpack("<II", raw[12:20])
g = json.loads(raw[20:20+jlen])
glb_ok = (magic == 0x46546C67 and length == len(raw)
          and g["accessors"][0]["count"] == len(cur)
          and set(g["meshes"][0]["primitives"][0]["attributes"]) ==
              {"POSITION", "NORMAL", "TEXCOORD_0", "COLOR_0"})
print("glb verify", glb_ok, len(raw), flush=True)

# ---- Gouraud proof panel + GIF ----
def grender(vv, ff, cc, az, matcap=None, W=520, Hh=620):
    if matcap == "grey":
        cc = np.tile(np.array([150., 155, 165]), (len(vv), 1))
    elif matcap == "purple":
        cc = np.tile(np.array([150., 40, 220]), (len(vv), 1))
    return grender_raw(Mesh(vv, ff), cc, az, W=W, H=Hh)
def cell(im, label):
    im = im.resize((520, 620)); d = ImageDraw.Draw(im)
    d.rectangle([0, 594, 520, 620], fill=(10, 10, 14)); d.text((8, 600), label, fill=(255, 255, 255))
    return im
hv, hf, hc = load_coloured(donors["head"]); tv, tf, tc = load_coloured(donors["torso"])
face_big = grender(cur, f, tex, az=0, matcap="grey", W=1040, Hh=1240)
face_crop = face_big.crop((320, 40, 720, 520))
cells = [cell(photo, "exact original human photo"),
 cell(grender(v, f, cols, 0, "grey"), "original-quality base densified UNTEXTURED"),
 cell(grender(hv, hf, hc, 0, "grey"), "framed HEAD donor mc320 UNTEXTURED"),
 cell(grender(tv, tf, tc, 0, "grey"), "framed TORSO donor mc320 UNTEXTURED"),
 cell(grender(cur, f, tex, 0, "grey"), "COMPLETE framed detail UNTEXTURED grey"),
 cell(grender(cur, f, tex, 0, "purple"), "COMPLETE UNTEXTURED purple"),
 cell(grender(cur, f, tex, 0, None), "COMPLETE detail + texture front"),
 cell(grender(cur, f, tex, 180, None), "COMPLETE back theorized (gate untouched)")]
sheet = Image.new("RGB", (4*520, 2*620))
for i, im in enumerate(cells):
    sheet.paste(im, ((i % 4)*520, (i//4)*620))
panel = os.path.join(OUT, f"complete-panel-{STAMP}.png"); sheet.save(panel)
face_path = os.path.join(OUT, f"complete-face-closeup-{STAMP}.png")
cell(face_crop, "face closeup COMPLETE grey").save(face_path)
frames = []
for vv, cc, mc in [(v, cols, "grey"), (cur, tex, "grey"), (cur, tex, None)]:
    for az in range(0, 360, 45):
        frames.append(grender(vv, f, cc, az, mc, W=420, Hh=520))
gif_path = os.path.join(OUT, f"complete-stages-{STAMP}.gif")
frames[0].save(gif_path, save_all=True, append_images=frames[1:], duration=140, loop=0)

report = {"stamp": STAMP, "seconds": round(time.time()-t0, 1),
 "base_original_quality": manifold_stats(v0, f0),
 "densified": manifold_stats(v, f), "framed": infos,
 "complete": {**manifold_stats(cur, f),
   "roughness_front": roughness(cur, f, front),
   "back_vertices_moved": back_moved,
   "face_colour_std": round(float(tex[face_sel].std()), 2),
   "back_pink_frac": round(float(pink[back_strict].mean()), 4),
   "hair_rgb": [float(x) for x in hair_rgb], "skin_rgb": [float(x) for x in skin_rgb]},
 "texture": {"size": S, "uv_direct_coverage": round(coverage, 4),
   "front": "exact photo projection delight alpha-gated",
   "back": "theorized hair-mass/skin from photo palette",
   "hallucinated_vertex_colour_used": False},
 "exports": {"obj": os.path.join(OUT, "model-complete.obj"), "glb": glb,
   "glb_bytes": os.path.getsize(glb), "glb_verified": bool(glb_ok)},
 "panel": panel, "face_closeup": face_path,
 "gif": {"gif": gif_path, "frames": len(frames), "bytes": os.path.getsize(gif_path)},
 "repo_release_updated": False,
 "honest": "Framed mc320 donors via original rembg route + photo band-pass, field-smoothed "
           "feather transfer, back exactly 0, mesh never smoothed after detail; texture "
           "constructed front-photo/theorized-back, hallucinated colour discarded; "
           "proportions still TripoSR-thickened, face detail framed-donor relief not "
           "Printara-clean; proof only, nothing pushed/released."}
json.dump(report, open(os.path.join(OUT, f"report-{STAMP}.json"), "w"), indent=1)
print(json.dumps(report, indent=1))
