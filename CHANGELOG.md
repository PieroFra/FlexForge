# Changelog

All notable changes to FlexForge are documented in this file.
The project adheres to Semantic Versioning.

## [1.7.0] - 2026-12-16

### Added

- Pose-driver animation baking (`flexforge/muscle_anim_bake.py`, `flexforge.bake_pose_drivers`): non-destructive two-phase sampling and keyframe insertion for `flexforge_*` shape keys (`keep_drivers=True`, `mute_drivers=True`, `NaN`/`Inf` sanitized) so pose-driven muscles export as glTF morph animations.
- RNA-filtered glTF morph/animation export (`flexforge/export_selezione.py::filter_gltf_kwargs`, `flexforge/export_gltf.py`): explicitly requests `export_morph=True` and `export_animations=True` via RNA property introspection with zero `bpy.app.version` branches.
- Shape-key importance & VRAM budget (`flexforge/shape_budget.py`, `flexforge/engine_budget.py`): `score_shape_key`, `estimate_blendshape_vram_bytes`, `rank_shape_keys`, and `apply_shape_key_policy` supporting `REPORT` (default), `MUTE`, and `PRUNE`, plus `drivers`, `scripted_python_drivers`, and `vram_bytes` metrics in `engine_budget_report`.
- Engine-safe pose drivers (`flexforge/muscle_drivers.py`): optional `engine_safe=False` flag generating call-free linear ramps with F-Curve `LIMITS` clamping (`is_simple_expression=True`) and documented fallback to `SCRIPTED` for non-linear/multi-variable families, plus `count_driver_costs` and `tools/scripts/probe_driver_cost.py`.
- Packaging helper (`tools/scripts/package_release.ps1`): stages runtime addon files in `$env:TEMP` and builds/validates `dist/flexforge-1.7.0.zip`.

### Changed

- Exposed `engine_safe`, `shape_policy`, and `flexforge.bake_pose_drivers` in `flexforge/settings.py`, `flexforge/ui.py`, `flexforge/i18n.py` (`it_IT`), `flexforge/muscle_bake.py`, `flexforge/muscle_fullbody.py`, and `flexforge/fullbody_pipeline.py`.
- Extended `tools/scripts/godot_import_check.gd` (`--min-anims` / `--require-anims`) and `tools/scripts/verify_fullbody_godot.py` to animate, bake pose drivers, assert `.glb` morph `"weights"` tracks, and verify `anims >= 1` in Godot 4.7.2.
- Added `tests/test_muscle_anim_bake.py`, `tests/test_shape_budget.py`, and `tests/test_muscle_drivers.py`.

## [1.6.2] - 2026-12-04

### Changed

- Directional pose drivers: each muscle family reads the rotation axis that moves the insertion bone toward its anatomical target (`_DRIVER_TARGETS`) instead of a generic rest-angle fallback, with gluteus and calf cap and pectoral/latissimus abduction variables.
- Deltoid shoulder cap: the deltoid chain spans the first 40% of the insertion bone and `STRETCH_TO` uses `head_tail = 0.40`, placing the cap on the humeral head instead of extending to the joint.
- Bake keeps muscle weights: `apply_muscle_bake` computes shape deltas on the full muscle weights and collapses skeletal weights afterward, with `apply_muscle_skinning(include_bake_weights=True)` returning unstripped weights for the bake.
- Torso side planes: capsules support multiple half-space planes; torso helper chains receive a lateral plane through the chain head plus a second plane when anatomy splits masked vertices front/back, keeping opposite-side helpers from bleeding.
- Bind radius floor: default `bind_radius=0.15` no longer loses against an importer's 0.1 `EditBone` envelope.
- Release baseline suite: 291 checks across 25 suites, 0 failures.

### Fixed (local bug-hunt regressions)

- Blend-relative glTF export (`flexforge/export_gltf.py`): added `PATH_SUPPORTS_BLEND_RELATIVE` support when available, handled `//` relative paths in `_validate_path`, and raised a clear `ExportError` for `//` paths on unsaved `.blend` files.
- Engine budget armature lookup and report (`flexforge/engine_budget.py`): resolves the armature via `armature_of_mesh(obj)` for unparented meshes with an Armature modifier, and recomputes `result["report"]` after writing capped weights.
- Cleanup and linked-data guards (`flexforge/muscle_clear.py`, `flexforge/muscle_skinning.py`, `flexforge/muscle_bake.py`): `clear_flexforge_data` removes `flexforge_*_scale` custom properties, clears deformed scene meshes when called on an active armature, restores both `EDIT` and `POSE` modes, and rejects library-linked meshes or armatures cleanly; `apply_muscle_skinning` and `apply_muscle_bake` reject library-linked meshes before touching data.
- Full-body rollback and operator mode restoration (`flexforge/fullbody_pipeline.py`, `flexforge/muscle.py`, `flexforge/muscle_presets.py`): `_snapshot_state` and `_rollback_state` clean up `flexforge_*_scale` custom properties on error; `create_biceps` and `create_muscle_preset` restore `POSE` mode on success and cancellation.
- Timeline, topology, and infix mirror edge cases (`flexforge/muscle_bounce.py`, `flexforge/rig_detect.py`, `flexforge/weights_mirror.py`): `bake_bounce` cancels with a warning on empty frame ranges (`frame_start > frame_end`); `detect_rig` accepts `upper_arm.L` under spine bones when no clavicle/shoulder bone exists; `group_side` recognizes `LATERAL_INFIXES` (`mixamorig:Left*`, `Bip01 L *`, `J_Bip_L_*`).

### Tests

- Added `tests/test_bug_hunt_regressions.py` (12 checks): covers blend-relative glTF export, weight-cap export and reimport, unparented Armature-modifier budget + LOD 0, `clear_muscles` from armature, `POSE` mode restoration, infix weight mirroring, clavicle-less rig detection, linked-mesh rejection, bounce timeline edges, synthetic `Bip01` full pipeline + single undo + rollback, `weight_transfer`/`cleanup_weights`/`limit_weights`, and unit-scale invariance.
- Local total: 303 checks across 27 suite runs (`tools/tests/test_out.txt`), 0 failures (`ExpectedTotal = 303`).

## [1.6.1] - 2026-11-26

### Fixed

- Preserved skeletal weights during `apply_muscle_bake` and added directional antagonist pose drivers.

### Changed

- Aligned version metadata and test counts (25 suites plus benchmark, `dist/flexforge-1.6.1.zip`: 30 files, 71,564 bytes, approved on Blender Extensions).

## [1.6.0] - 2026-11-26

### Added

- Single-undo end-to-end full-body pipeline (`flexforge/fullbody_pipeline.py`, `flexforge.apply_full_body`): runs rig detection, helper chain creation, capsule skinning, shape-key and driver baking, deformation verification, and LOD-aware engine budget checks in one undo step, with rollback on error and budget warnings.

### Verified

- 271/271 checks across 22 suites plus benchmark (`ALL_GATES_OK | gates=4/4`) on Blender 4.2.3 LTS and 5.2.0 LTS, plus Godot 4.7.2 E2E (`FULLBODY_GODOT_E2E_OK | rigs=2/2`); `dist/flexforge-1.6.0.zip` (30 files, 68,590 bytes, approved on Blender Extensions).

## [1.5.1] - 2026-11-25

### Fixed

- Added reach-aware capsule radius floor (`SKIN_REACH_FACTOR = 1.9` capped by `DEFAULT_RADIUS`) in `flexforge/muscle_capsule.py` so short helper bones bind the skin (increasing bound helpers from 13 to 34 on the test rig with 0 opposite-side bleeding).
- Added two-digit spine aliases (`Spine01`, `Spine02`) in `flexforge/weight_nomi.py` and normalized capsule radii by `unit_scale`.

### Tests

- Added `tests/test_alias_gap.py` (2 checks), `tests/test_skinning_scale.py` (3 checks), and `tests/test_muscle_coverage.py` (5 checks); total 266/266 checks on Blender 4.2.3 and 5.2.0.

## [1.5.0] - 2026-11-25

### Added

- Rig convention detection and topological anchor validation (`flexforge/rig_detect.py`, `flexforge.detect_rig`) plus one-click full-body helper creation (`flexforge.apply_full_body`), verified on Mixamo (`Xbot.glb`) and Auto-Rig Pro (`SpaceDwarf`) rigs.
- Fixed `shin.L` and Auto-Rig Pro `DEF_*` bone aliases in `flexforge/weight_nomi.py`.

### Tests

- 256/256 checks across Blender 4.2.3 and 5.2.0 (`dist/flexforge-1.5.0.zip`, 29 files, 64,874 bytes) and CI workflow fixes for Ubuntu/Windows matrix runs.

## [1.2.0] - 2026-11-23

### Added

- Engine budget reporting and enforcement (`flexforge/engine_budget.py`, `flexforge.apply_budget`) with per-LOD limits for influences, shape keys, and deform bones.
- Muscle length solver, volume preservation, capsule chains, analytical collision-lite, pose-space RBF correction with fallback (`flexforge/muscle_shape.py`), and golden-scene benchmark (`tools/tests/test_benchmark.py`, 13 checks).

### Verified

- 239/239 checks and Blender 5.2 GUI gate passed (`dist/flexforge-1.2.0.zip`, 27 files).

## [1.1.0] - 2026-11-23

### Changed

- Version alignment across `bl_info`, `blender_manifest.toml`, `README.md`, and `tests/test_bootstrap.py` after muscle shape solver and export round-trip updates.

## [1.0.2] - 2026-11-22

### Added

- Sidebar UX settings (`flexforge/settings.py`), custom bone picker, preset from active mesh, `flexforge.clear_muscles`, editable `bulge_scale` per shape key, and `drive_by_pose` enabled by default.
- Suite total: 17 suites, 191/191 checks on Blender 5.2 Windows (`dist/flexforge-1.0.2.zip`, 25 files, 48,701 bytes).

## [1.0.1] - 2026-11-22

### Added

- Anatomical muscle taper, anterior/posterior directional bias, and Laplacian edge smoothing (`flexforge/muscle_anatomy.py`, `flexforge/muscle_drivers.py`).

### Fixed

- Removed offline network permission from `blender_manifest.toml`; suite total 17 suites, 189/189 checks (`dist/flexforge-1.0.1.zip`, 24 files, 47,077 bytes).

## [1.0.0] - 2026-11-22

### Added

- Initial release: biceps and multi-muscle presets (`flexforge.create_biceps`, `flexforge.create_muscle_preset`), capsule skinning (`flexforge.bind_muscles`), pose-driven shape-key baking (`flexforge.bake_shape_keys`), timeline skin bounce baking (`flexforge.bake_bounce`), deformation verification (`flexforge.verify`), weight toolkit (`flexforge.limit_weights`, `flexforge.weight_transfer`, `flexforge.cleanup_weights`, `flexforge.mirror_weights`), IT/EN UI translations (`flexforge/i18n.py`), and glTF (`.glb`) export (`flexforge.export_gltf`).
- Verified with 15 headless suites (170/170 checks) plus Godot 4.7.2 and Unity 6000.6.6f1 engine smoke tests.
