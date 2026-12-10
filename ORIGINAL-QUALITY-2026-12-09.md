# Original SlushAI quality — what was actually missing (2026-12-09)

Gary: "you obviously didnt achieve original slushai" / "go get original
slushai quality producing first". He was right. Three properties of the
original photos were missing, none of them vertex count:

1. **Real background removal.** Original runner: rembg ON, foreground
   0.85, composite on 0.5 grey. Recent runs used a saturation/darkness
   mask (rembg/onnxruntime absent in the TripoSR venv), so a frame-filling
   face became a flat square plaque. Fix: separate `.venv-rembg`
   (rembg[cpu], u2net = original default session), vendor-exact
   resize_foreground(0.85) + grey composite.
2. **Relief amplitude.** TripoSR alone at mc320 (182,909 verts) gives
   shallow relief; feather transfers displaced 0.001-0.006. Original
   relief reads deep untextured. Fix: image-guided displacement on the
   TripoSR base — blurred shading field + band-pass detail, field-smoothed
   and graph-smoothed displacement (not mesh smoothing), front+mask gated,
   amp 0.04, p95 |disp| 0.0085. Eye/nose/teeth/stitches read as geometry.
3. **Viewer lighting.** Proof renders used frontal washed shading or
   vertex splats. Original viewer: dark directional matcap. Fix:
   directional flat-shaded matcap render (grey + purple), light upper-left.

Proof: `proof/original-quality-20261209/` — rembg panel, inputs,
horror-original-mc320.obj (182,909 v / 365,816 f), smoothdisp OBJ,
disp-panel.png (base vs displaced, grey/purple, az 0/+35/-35).
Input honesty: source is the 86x94 screenshot thumbnail; original file
would sharpen detail further. Silhouette still slab-sided because the
thumbnail subject touches the frame edges; fg65 run tests margin/rounding.
Nothing pushed/released/updated.

fg65 test: 124,378 verts, depth 0.44, watertight but 58 components and
hollow side view — worse. fg85 mc320 + smooth displacement is the keeper.
