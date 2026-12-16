# FlexForge

**Status: Alpha (`v1.7.0`)** — Early testing release. Pose-driven muscle workflows are under active testing and refinement; behavior may change between builds.

![CI](https://github.com/PieroFra/FlexForge/actions/workflows/ci.yml/badge.svg)

FlexForge is a Blender add-on that builds anatomical muscle systems on existing character rigs: it detects the rig convention, creates the full set of helper bones with one click, skins the mesh you already have, drives the muscles from pose (bone stretch), manages their weight painting, bakes bounce, and exports engine-ready glTF (.glb) for Godot and Unity.

## Quick Install

- **Recommended Blender Version:** **Blender 5.2 LTS** (tested locally & CI) · **Minimum:** **Blender 4.2 LTS** (`blender_manifest.toml`).

1. **Blender Extensions (Recommended):** open `Edit > Preferences > Get Extensions`, search **FlexForge** ([extensions.blender.org/add-ons/flexforge](https://extensions.blender.org/add-ons/flexforge/)), and click **Install**.
2. **GitHub Release ZIP (Alternative):** download `flexforge-1.7.0.zip` from the [v1.7.0 Release](https://github.com/PieroFra/FlexForge/releases/tag/v1.7.0) and install via `Edit > Preferences > Get Extensions > Install from Disk...` (root-manifest extension package).
3. Enable **FlexForge** and open **3D Viewport > Sidebar (`N`) > FlexForge**.

## Demo & 5-Step Workflow (Short Demo)

- **Multi-angle demo**: [Watch multi-angle demo (MP4)](docs/media/flexforge_1_6_2_multiangle.mp4)

0. **Detect & Full Body (Single Undo)** — run *Detect rig* on the selected armature to see the convention and which presets match, then run *Create full body*: FlexForge runs the complete end-to-end pipeline in **one undo step** — helper bone creation, capsule skinning, shape-key + driver baking, deformation verification, and LOD-aware engine budget checks (with rollback on error and budget warnings when limits are exceeded).
1. **Create & Bind** — open the FlexForge panel in the Sidebar (N-panel), pick a target rig and muscle preset, then *Create Muscle* and *Bind Muscles*. FlexForge creates the helper bones and binds them: it adds the missing `muscle_*` vertex groups and writes the weights onto the mesh you already have (no muscle mesh is generated).
2. **Pose & Adjust** — pose the rig: muscles contract and bulge driven by the armature (`drive_by_pose`). Tweak the *Muscle Bulge Controls* (bulge scale, directional bias, smoothing) until the flex looks right.
3. **Apply Engine Budget** — run *Apply engine budget* to fit the character to the game budget for the chosen LOD: influences per vertex (max 4), baked shape keys and deform bones, with a readable report (`shape_keys=2/10 bones=5/60 within_budget=yes`).
4. **Bounce & Export** — run *Bake Skin Bounce* to bake the secondary motion onto the timeline, then *Export glTF (.glb)* with the weight budget applied (max 4 influences) for Godot or Unity.

## Concrete Example of the Result

Verified on `Xbot.glb` (`67` Mixamo bones, `15,901` verts `Beta_Surface` + `12,473` verts `Beta_Joints`) in Blender `5.2.0 LTS`:

- **`detect_rig`:** identifies `type=mixamo` (`coverage=1.00`, `9/9` muscle presets matched).
- **`apply_full_body` + `verify`:** adds `44` helper bones across `9` presets, skins and bakes `36` shape keys + `36` pose drivers, and caps vertex influences at `max_influences=4` (`over_budget=0`).
- **`export_gltf` + `clear_muscles`:** exports engine-ready `.glb` (`111` bones, `2` meshes, `max_influences=4`), and `clear_muscles` removes all `44` helpers cleanly (`0` `muscle_*` bones left).

## Release & Publication Status

| Channel | Status |
|---|---|
| **Blender Extensions** | `v1.6.2` — **Approved & Live** on [extensions.blender.org/add-ons/flexforge](https://extensions.blender.org/add-ons/flexforge/) (Min Blender `4.2.0`) |
| **GitHub Release** | [`v1.6.2`](https://github.com/PieroFra/FlexForge/releases/tag/v1.6.2) (`flexforge-1.6.2.zip` Alpha, 100% free GPL-3.0-or-later) |
| **Local Validated** | `v1.6.2` (HEAD `0fd8451`) — `303/303` checks across `27` suites on Blender `5.2.0 LTS` (`ALL_GATES_OK 4/4`), Godot `4.7.2` E2E (`FULLBODY_GODOT_E2E_OK`), clean install & `1.6.1 -> 1.6.2` upgrade verified |

## Current Limitations (Alpha)

- **Bounce is baked to the timeline**, not live: secondary motion only appears after baking, not while dragging a pose in real time.
- **Linked meshes** (library overrides / linked data) require *Make Local* before baking shape keys.
- **No muscle mesh is generated**: FlexForge builds helper bones and skins the mesh you already have.
## Features & Weight Toolkit

- **One-click full body (single undo)**: detect the rig convention (standard, Mixamo, Bip01, Auto-Rig Pro aliases) and run helper creation, capsule skinning, shape-key baking, verification, and engine budget in a single undoable operator.
- Pose-driven muscle contraction with bulge controls (scale, taper, directional bias).
- Muscle presets (biceps and more), custom bone picker, preset from active mesh.
- Weight toolkit: **limit influences** (max 4), **weight transfer** (nearest-vertex with L/R mapping), **cleanup weights**, **mirror weights** (spatial X-axis mirroring), multi-rig bone aliases (`Bip01`, L/R).
- **Engine budget first**: one button fits a character to the game budget per LOD (influences, shape keys, bones, VRAM estimate, driver costs) with `REPORT` / `MUTE` / `PRUNE` shape-key policies and a readable report — no competitor does this as a primary feature.
- **Pose driver bake & engine-safe drivers**: bake pose-driven `flexforge_*` shape keys to exportable morph animation keyframes (`Bake pose drivers`, non-destructive `keep_drivers`/`mute_drivers`), with optional `Engine-safe drivers` (`is_simple_expression=True` linear ramps).
- Deformation verification, shape-key baking, skin bounce baking, one-click muscle cleanup.
- glTF (.glb) export with explicit mesh+armature selection, `export_morph=True` / `export_animations=True`, and weight budget enforced before export.
- Interface in English; minimum supported Blender version: 4.2.

## Running Tests

Each suite runs headless inside Blender (`-b --factory-startup`):

```bash
blender -b --factory-startup --python tests/test_bootstrap.py
```

Run every `tests/test_*.py` file; the CI matrix (`.github/workflows/ci.yml`) runs them all on Blender 4.2.3 and 5.2.0, on Ubuntu and Windows, and additionally builds and validates the extension zip.

Install from a build: install `dist/flexforge-1.7.0.zip` in Blender via *Edit > Preferences > Get Extensions > Install from Disk...* (root-manifest extension package).

## Changelog

### 1.7.0 (alpha)

- **Pose-driver baking (`flexforge.bake_pose_drivers`)**: samples driven `flexforge_*` shape keys across the frame range into exportable morph keyframes (`keep_drivers` + `mute_drivers` non-destructive defaults).
- **glTF morph animation export**: `export_glb` requests `export_morph=True` and `export_animations=True` via RNA property filtering (`filter_gltf_kwargs`), verified end-to-end in Godot 4.7.2 (`anims >= 1`).
- **Shape-key importance budget (`shape_budget.py`)**: ranks `flexforge_*` keys by displacement score and estimates blendshape VRAM (`12 B/delta`), supporting `REPORT`, `MUTE`, and `PRUNE` policies.
- **Engine-safe simple drivers (`engine_safe`)**: generates call-free linear ramps clamped by F-Curve `LIMITS` modifiers (`is_simple_expression=True`) with `count_driver_costs`.

### 1.6.2 (alpha)

- **Directional pose drivers**: each muscle family now reads the rotation axis that actually moves the insertion bone toward its anatomical target (`_DRIVER_TARGETS`), instead of a generic rest-angle fallback that fired on any rotation. Verified on a real demo rig: the deltoid activates on arm abduction only, the pectoral/latissimus on the opposite rotation and on shoulder abduction.
- **Deltoid shoulder cap**: the deltoid chain now spans the first 40% of the insertion bone and the `STRETCH_TO` uses `head_tail = 0.40`, so the cap sits on the humeral head instead of running to the joint.
- **Bake keeps muscle weights**: `apply_muscle_bake` computes the shape deltas on the full muscle weights and collapses the skeletal ones afterwards, so baking no longer loses muscle influence; `apply_muscle_skinning(include_bake_weights=True)` returns the unstripped weights for the bake.
- **Torso side planes**: a capsule can carry several half-space planes; torso helper chains get a lateral plane through the chain head plus, when the family anatomy splits the masked vertices front/back, a second one — opposite-side helpers stop bleeding into each other.
- **Bind radius floor**: a radius at the default no longer loses against an importer's 0.1 `EditBone` envelope (`bind_radius=0.15` used to bind nothing).
- **Tests**: 303 checks across 27 suites, 0 failures.
