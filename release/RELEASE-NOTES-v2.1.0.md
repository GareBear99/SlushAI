# SlushAI v2.1.0 — original-quality route, framed donors, proper texture

![Stages](https://raw.githubusercontent.com/GareBear99/SlushAI/main/preview/slushai-v21-stages-20261209.gif)

![Complete panel](https://raw.githubusercontent.com/GareBear99/SlushAI/main/preview/slushai-v21-complete-panel-20261209.png)

![Original-quality human](https://raw.githubusercontent.com/GareBear99/SlushAI/main/preview/slushai-v21-original-quality-human-20261209.png)

## What changed since v2.0.0 (V1 model)
- Original SlushAI properties restored: real background removal (rembg,
  foreground 0.85, 0.5-grey composite), TripoSR mc320 direct,
  image-guided smooth displacement, mesh never smoothed after detail,
  dark directional matcap viewer.
- Detail restore: horror-face regression 128,049 verts, eye/nose/
  stitched mouth/teeth as geometry untextured.
- V2 pass feather-combined, then framed head donor 71,438 verts and
  torso donor 89,070 verts (mc320, original route), feather-transferred
  region/front gated, back exactly 0 vertices moved, back pink 0.0.
- Proper texture: exact-photo front projection (delight, alpha-gated),
  theorized hair-mass/skin back, hallucinated vertex colour discarded,
  4096 basecolor + normal + roughness.
- Complete model: 100,440 verts / 200,880 tris, watertight manifold,
  0 boundary/nonmanifold edges, GLB parsed back verified
  (POSITION/NORMAL/TEXCOORD_0/COLOR_0 + embedded texture).
- Speed: 124s complete framed+texture stage, CPU only.
- SlushView stays separate (views only, own repo):
  https://github.com/GareBear99/SlushView

## Honest limits
Proportions remain TripoSR-thickened; face geometry is framed-donor
relief, not Printara-clean face detail; back is theorized; UV direct
coverage 12.7% before nearest fill. No GPU, no Zero123++/TRELLIS/
Hunyuan in this release path.

## Assets
Zip contains complete model OBJ/MTL + GLB, 4096 textures, stage
panel/GIF, report JSON, generators, and pipeline docs.
