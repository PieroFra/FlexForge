# GUI Gate Report — `FlexForge`

- **Date**: 2026-12-05
- **Addon**: `FlexForge` (`flexforge`) `1.6.2`
- **Blender**: `5.2.0 LTS` (`hash=fbe6228777e7`)
- **Evidence Class**: `(b)` scripted run in real Blender 5.2 GUI with isolated profile and automatic capture
- **Isolated Profile**: `%TEMP%\opencode\flexforge_gui\g2_52\` (`BLENDER_USER_CONFIG`, `BLENDER_USER_SCRIPTS`, `GATE_STDOUT` redirected to `evidence\gate_console.txt`, stderr to `evidence\gate_stderr.txt`)

## 1. Full Headless Gates (`tools\scripts\run_gates.ps1`, `check_versions.py`, `hardcoded_paths.py`)

### Exact Commands
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "c:\Users\checc\Desktop\BLENDER ADDONS\FlexForge\tools\scripts\run_gates.ps1"
& "C:\Program Files\Blender Foundation\Blender 5.2\5.2\python\bin\python.exe" "c:\Users\checc\Desktop\BLENDER ADDONS\FlexForge\tools\scripts\check_versions.py"
& "C:\Program Files\Blender Foundation\Blender 5.2\5.2\python\bin\python.exe" "c:\Users\checc\Desktop\BLENDER ADDONS\FlexForge\tools\scripts\hardcoded_paths.py" --root "c:\Users\checc\Desktop\BLENDER ADDONS\FlexForge"
```

### Verbatim Output
```text
GATE_OK | gate=1 | py_compile | files=29
RISULTATO passati=303 falliti=0 totale=303
GATE_OK | gate=2 | tests | RISULTATO passati=303 falliti=0 totale=303
INSTALL_OK | zip=flexforge-1.6.2.zip profile=C:\Users\checc\AppData\Local\Temp\flexforge_isolated_z6hs2s6c
GATE_OK | gate=3 | install_isolated
ZIP_AUDIT_OK | sha256=1687e6607e8de61570e422f5e0e412d7cc5357d7d9e49895568c4f2f8d631d0b | files=30
GATE_OK | gate=4 | audit_zip
ALL_GATES_OK | gates=4/4 | zip=flexforge-1.6.2.zip | task=
VERSION_CHECK_OK version 1.6.2
HARDCODED_PATH_OK
```
(27 test suites in `run_tests.ps1`, `303` checks passed, `0` failed.)

---

## 2. Real Blender 5.2 GUI Gate (`FLEXFORGE_PT_main` + All 15 `flexforge.*` Operators + Bip01 + Lifecycle)

### Exact Commands
```powershell
$tag = "g2_52"
$base = "$env:TEMP\opencode\flexforge_gui\$tag"
$env:BLENDER_USER_CONFIG = "$base\config"
$env:BLENDER_USER_SCRIPTS = "$base\scripts"
$env:GATE_STDOUT = "$base\evidence\gate_console.txt"
$bl = "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"
$p = Start-Process -FilePath $bl -ArgumentList @('--factory-startup', '--python', "$base\scripts\gate_driver.py") -RedirectStandardOutput $env:GATE_STDOUT -RedirectStandardError "$base\evidence\gate_stderr.txt" -PassThru
```

### Checklist
- [x] Isolated profile (`BLENDER_USER_CONFIG`, `BLENDER_USER_SCRIPTS`), `--factory-startup`, real visible GUI window
- [x] Real asset `_esperimenti/demo_hq/dl/Xbot.glb` (`Armature`, `67` bones; `Beta_Surface`, `15901` verts) + synthetic `Bip01Rig` (`Bip01 Pelvis`..`Bip01 L/R Foot` + `Bip01Mesh`)
- [x] Panel `FLEXFORGE_PT_main` drawn in `VIEW_3D` `UI` sidebar (`FlexForge` tab)
- [x] `flexforge.detect_rig` on `Xbot` -> `FINISHED` (`type=mixamo coverage=1.00 matched=9 missing=0`)
- [x] `flexforge.apply_full_body` on `Xbot` -> `FINISHED` (`44` bones on `9` presets, `meshes=2`, `shape_keys=36`, `drivers=36`)
- [x] `flexforge.clear_muscles` on `Xbot` -> `FINISHED` (`bones=44 groups=0 shape_keys=36`)
- [x] `flexforge.create_muscle_preset` (`preset="biceps"`, `mirror_lr=True`) -> `FINISHED` (`4` segments)
- [x] `flexforge.bind_muscles` on `Beta_Surface` -> `FINISHED` (`vertices_bound=1726 muscles_bound=4`)
- [x] `flexforge.verify` on `Beta_Surface` -> `FINISHED` (`over_budget=0 max_influences=4 helpers_present=4 valid=yes`)
- [x] `flexforge.limit_weights` -> `FINISHED` (`over_budget=0`)
- [x] `flexforge.cleanup_weights` -> `FINISHED` (`zero_removed=0 orphan_groups=0 over_budget_removed=0`)
- [x] `flexforge.mirror_weights` -> `FINISHED` (`mirrored=204 over_budget=0`)
- [x] `flexforge.weight_transfer` (`Beta_Surface` -> `XbotTransferTarget`) -> `FINISHED` (`transferred=15901 out_of_range=0`)
- [x] `flexforge.apply_budget` (`lod="1"`) -> `FINISHED` (`vertices=15901 over_budget=0 max_influences=4`)
- [x] `flexforge.bake_shape_keys` (`drive_by_pose=True`, `smooth_iterations=2`) -> `FINISHED` (`shape_keys=2 vertices_displaced=1858 stripped_muscles=4`)
- [x] `flexforge.bake_bounce` (`frames=1..10`) -> `FINISHED` (`keys=2 frames=10`)
- [x] `flexforge.export_gltf` (`xbot_flexforge_gui.glb`, `2714780` bytes) -> `FINISHED`
- [x] `flexforge.create_biceps` + `flexforge.detect_rig` (`type=bip01`) + `flexforge.clear_muscles` + `flexforge.apply_full_body` on `Bip01Rig` -> `FINISHED`
- [x] Disable/re-enable lifecycle (`unregister` -> assert clean removal -> `register` -> `DRAW_WIN_SWAP` -> `flexforge.detect_rig` `FINISHED`)
- [x] Screenshots saved in `%TEMP%\opencode\flexforge_gui\g2_52\evidence\` (`panel_before.png` `2065984` bytes, `panel_after.png` `2063055` bytes)
- [x] Clean exit (`gate_stderr.txt` = `0` bytes; PID `7560` exited cleanly)

### Verbatim Console Log (`gate_console.txt` excerpt)
```text
FLEXFORGE_GUI_GATE_START | ts=2026-12-05 01:25:04 | blender=5.2.0 LTS | hash=fbe6228777e7
ADDON_LOADED | name=FlexForge | version=(1, 6, 2)
01:25:04 | INFO: Data are loaded, start creating Blender stuff
01:25:04 | INFO: Blender create Mesh node Mesh
01:25:04 | INFO: Blender create Mesh node Mesh.001
01:25:04 | INFO: glTF import finished in 0.19s
ASSET_LOADED | asset=Xbot.glb | arm=Armature bones=67 | mesh=Beta_Surface verts=15901
Info: Saved as "flexforge_gate_scene.blend"
Warning: 2 Ã— Draw window and swap: 12.9659 ms, average: 6.48295000 ms
Warning: 2 Ã— Draw window and swap: 8.4112 ms, average: 4.20560000 ms
PANEL_BEFORE | FLEXFORGE_PT_main | active=Armature
FlexForge - rig: type=mixamo coverage=1.00 matched=9 missing=0 presets=biceps,triceps,deltoid,pectoral,latissimus,quadriceps,hamstring,calf,gluteus
OP_01_OK | flexforge.detect_rig | res=FINISHED (Xbot)
FlexForge - rig: type=mixamo coverage=1.00 matched=9 missing=0 presets=biceps,triceps,deltoid,pectoral,latissimus,quadriceps,hamstring,calf,gluteus | created 44 bones on 9 presets | meshes=2 shape_keys=36 drivers=36 | warnings=4
OP_02_OK | flexforge.apply_full_body | res=FINISHED (Xbot)
Info: FlexForge - cleared: bones=44 groups=0 shape_keys=36
OP_03_OK | flexforge.clear_muscles | res=FINISHED (Xbot)
Info: Created 4 segments: muscle_biceps_01, muscle_biceps_02, muscle_biceps_r_01, muscle_biceps_r_02
OP_04_OK | flexforge.create_muscle_preset | res=FINISHED preset=biceps mirror_lr=True
FlexForge - skinning: vertices=15901 vertices_bound=1726 muscles_bound=4
OP_05_OK | flexforge.bind_muscles | res=FINISHED mesh=Beta_Surface
FlexForge - verify: vertices=15901 over_budget=0 max_influences=4 helpers_present=4 valid=yes
OP_06_OK | flexforge.verify | res=FINISHED
FlexForge - weights: vertices=15901 over_budget=0 max_influences=4
OP_07_OK | flexforge.limit_weights | res=FINISHED
FlexForge - cleanup: vertices=15901 zero_removed=0 orphan_groups=0 over_budget_removed=0
OP_08_OK | flexforge.cleanup_weights | res=FINISHED
FlexForge - mirror: vertices=15901 mirrored=204 over_budget=0 max_influences=4
OP_09_OK | flexforge.mirror_weights | res=FINISHED
FlexForge - transfer: vertices=15901 transferred=15901 out_of_range=0 ignored_groups=0
OP_10_OK | flexforge.weight_transfer | res=FINISHED
FlexForge - budget: vertices=15901 over_budget=0 max_influences=4 shape_keys=0/10 bones=71/60 within_budget=no lod=1
OP_11_OK | flexforge.apply_budget | res=FINISHED lod=1
FlexForge - bake: shape_keys=2 vertices_displaced=1858 stripped_muscles=4
OP_12_OK | flexforge.bake_shape_keys | res=FINISHED
FlexForge - bounce: keys=2 frames=10
OP_13_OK | flexforge.bake_bounce | res=FINISHED
01:25:13 | INFO: Finished glTF 2.0 export in 1.1728827953338623 s
FlexForge - glTF: file=C:\Users\checc\AppData\Local\Temp\opencode\flexforge_gui\g2_52\evidence\xbot_flexforge_gui.glb bones=71 meshes=2 max_influences=4
OP_14_OK | flexforge.export_gltf | res=FINISHED bytes=2714780
FlexForge - rig: type=bip01 coverage=1.00 matched=9 missing=0 presets=biceps,triceps,deltoid,pectoral,latissimus,quadriceps,hamstring,calf,gluteus
Info: Created 2 segments: muscle_biceps_01, muscle_biceps_02
Info: FlexForge - cleared: bones=2 groups=0 shape_keys=0
FlexForge - rig: type=bip01 coverage=1.00 matched=9 missing=0 presets=biceps,triceps,deltoid,pectoral,latissimus,quadriceps,hamstring,calf,gluteus | created 44 bones on 9 presets | meshes=1 shape_keys=0 drivers=0 | warnings=1
OP_15_OK | flexforge.create_biceps+Bip01 | res=FINISHED
Warning: 2 Ã— Draw window and swap: 8.7237 ms, average: 4.36185000 ms
Warning: 2 Ã— Draw window and swap: 5.8537 ms, average: 2.92685000 ms
FlexForge - rig: type=mixamo coverage=1.00 matched=9 missing=0 presets=biceps,triceps,deltoid,pectoral,latissimus,quadriceps,hamstring,calf,gluteus
LIFECYCLE_OK | unregister->register->redraw->detect_rig=FINISHED
VERDICT: GATE PASS - 2026-12-05 - Blender 5.2.0 LTS - match 15/15
```

## VERDICT: GATE PASS - 2026-12-05 - Blender 5.2.0 LTS - match 15/15

## Discrepancies / Notes
- None. Note that `flexforge.apply_budget` takes `lod` as an `EnumProperty` string (`"0"`, `"1"`, `"2"`, `"3"`). On `Xbot.glb` (`67` base bones + `4` biceps helpers = `71` bones), `apply_budget(lod="1")` accurately reports `within_budget=no` (`bones=71/60`) while fitting vertex influences to `4` (`over_budget=0`).
