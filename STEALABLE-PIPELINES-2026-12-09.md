# Stealable pipeline ideas for Slush — 2026-12-09

Architecture only, no code/art/weights copied. Gary: need a bit of both/all.

## Core lesson
Back direction first (theorized, not front-assumed), then feather upscale. Both faces front = unfixable downstream.

## Meshy
- Auto multi-view from single/scene: extract object, generate front/side/back, user can inspect/replace views before 3D.
- Multi-view slots 1-4, symmetry_mode off/auto/on, pose T/A, image enhancement/bg removal.
- Separate geometry vs texture: geometry_resolution, should_texture false for shape check, texture 2K/4K/8K by role, multi-view texture reads all views, PBR normal/rough/metal.
- Smart Topology vs Standard dense; remesh quad/tri target polycount texture carries over; rig limit gate.
- Batch + agent splitting scene into props.

## Printara
- Enhanced reference first: cleanup, normalize lighting, auto multi-view set from single enhanced photo.
- Draft vs Print Ready tiers; shape-only cheaper; texture 2K/4K/8K separate pass.
- Multi-view front/left/right/back when back matters (cape/backpack).
- Inspect matcap vs PBR; segment parts; animate pose; texture grey model later.
- Print prep: mm height/scale presets, hollow+drain, supports tilt, splitter seams/joints/assembly, multi-colour 3MF per-triangle filament, diorama separate models composed, studio render/360 curation.
- Watertight one closed shell as contract.

## Tripo
- Front+back alone improves; 2-4 views ordered front/left/back/right.
- Independent geometry_quality and texture_quality tiers; delight (remove baked lighting) before texturing; texture_alignment original vs geometry; orientation align_image; auto_size real dimensions.
- Native quad Smart Mesh 500-25k, tri to 50k; segmentation 3 precision levels; texture upscale 1K->4K/8K; local texture edits/style transfer.
- Fast draft seconds, refine minutes: two-speed UX.

## Rodin/Hyper3D, CSM, Luma, Kaedim
- Rodin: quality-over-speed hero tier, material distinction, API batch/webhooks.
- CSM: controllability, retopology of scans, LODs, image-to-kit/worlds.
- Luma: 4-variant preview-then-refine; video-to-3D capture as extra evidence.
- Kaedim: human-in-loop review gate for production-critical (Slush: Gary review gate).

## Open routes
- Zero123++ 6-view consistency (CC-BY-NC signal only), Wonder3D colour+normal joint 6 views -> SDF (MIT), InstantMesh sparse-view LRM + FlexiCubes regular faces, TRELLIS SLAT/O-Voxel PBR, Hunyuan shape DiT + Paint separate, TripoSR feed-forward CPU draft guide, SF3D/SPAR3D fast.
- Native 3D latent diffusion is winning recipe; multi-view diffusion is evidence layer.

## Slush synthesis (steal all)
1. Cleanup/enhance, symmetry/pose detect.
2. Theorize back direction: SlushView + Zero123++ signal + symmetry, produce inspectable 4 views; reject both-front (back/front similarity, face/hair markers, normal facing).
3. TripoSR CPU blocky guide with correct back.
4. Feather fused inject guide into strong (TRELLIS/Hunyuan pool) ; view/rim/distance/normal/detail weights.
5. NCO dense topology tiers draft/print/game; quad smart topology separate.
6. Delight + multi-view 8K PBR texture projection, texture alignment choice.
7. Segment parts, hollow/supports/splitter/multi-colour 3MF, diorama compose, studio render.
8. Variant preview-then-refine, Gary review gate, batch.

Sources: meshy.ai/features/image-to-3d, printara.co/ai-3d-generator + faq, tripo3d.ai/features/image-to-3d-model, wavespeed Tripo H3.1, builderai/chengjianglong surveys.
