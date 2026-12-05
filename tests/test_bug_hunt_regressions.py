# Regression & edge-case suite for FlexForge bug hunt (runs in Blender 4.2+/5.2+).
import math
import shutil
import sys
import tempfile
import traceback
import types
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

import bpy  # noqa: E402

import flexforge  # noqa: E402
from flexforge import (  # noqa: E402
    engine_budget,
    export_gltf,
    fullbody_pipeline,
    muscle,
    muscle_bake,
    muscle_bounce,
    muscle_clear,
    muscle_presets,
    muscle_skinning,
    rig_detect,
    weights_mirror,
)


def _ensure_registered():
    if not hasattr(bpy.types, "FLEXFORGE_PT_main"):
        flexforge.register()


def _reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _ensure_registered()


def _make_standard_rig_and_mesh(parent_mesh=True, rig_scale=1.0):
    _reset()
    arm_data = bpy.data.armatures.new("FFTestRig")
    arm = bpy.data.objects.new("FFTestRig", arm_data)
    bpy.context.scene.collection.objects.link(arm)
    arm.scale = (rig_scale, rig_scale, rig_scale)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    b1 = arm_data.edit_bones.new("upper_arm.L")
    b1.head = (0.0, 0.0, 1.0)
    b1.tail = (0.0, 0.0, 0.5)
    b2 = arm_data.edit_bones.new("forearm.L")
    b2.head = (0.0, 0.0, 0.5)
    b2.tail = (0.0, 0.0, 0.0)
    b2.parent = b1
    b3 = arm_data.edit_bones.new("upper_arm.R")
    b3.head = (-0.5, 0.0, 1.0)
    b3.tail = (-0.5, 0.0, 0.5)
    b4 = arm_data.edit_bones.new("forearm.R")
    b4.head = (-0.5, 0.0, 0.5)
    b4.tail = (-0.5, 0.0, 0.0)
    b4.parent = b3
    bpy.ops.object.mode_set(mode="OBJECT")

    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.2, location=(0.0, 0.0, 0.75))
    mesh = bpy.context.active_object
    mesh.name = "FFTestBody"
    if parent_mesh:
        mesh.parent = arm
    mod = mesh.modifiers.new(name="Armature", type="ARMATURE")
    mod.object = arm
    vg = mesh.vertex_groups.new(name="upper_arm.L")
    vg.add(list(range(len(mesh.data.vertices))), 1.0, "REPLACE")
    bpy.context.view_layer.update()
    return arm, mesh


def test_export_gltf_blend_relative_path_on_windows():
    assert export_gltf._validate_path("//flexforge_export.glb") == "//flexforge_export.glb"

    tmp = Path(tempfile.mkdtemp(prefix="ff_rel_exp_"))
    try:
        arm, mesh = _make_standard_rig_and_mesh()
        bpy.context.view_layer.objects.active = mesh
        # Unsaved .blend with // prefix must fail clearly, not with missing file name
        try:
            export_gltf.export_glb(bpy.context, "//flexforge_export.glb")
            raise AssertionError("Expected ExportError for // path on unsaved .blend")
        except export_gltf.ExportError as err:
            assert "Save" in str(err) or "absolute" in str(err), str(err)

        # Saved .blend resolves //flexforge_export.glb next to the .blend file
        blend_path = tmp / "scene.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
        bpy.context.view_layer.objects.active = mesh
        res = bpy.ops.flexforge.export_gltf()
        assert res == {"FINISHED"}, res
        expected_glb = tmp / "flexforge_export.glb"
        assert expected_glb.is_file() and expected_glb.stat().st_size > 0, expected_glb
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_export_gltf_weight_cap_and_reimport():
    tmp = Path(tempfile.mkdtemp(prefix="ff_cap_exp_"))
    try:
        arm, mesh = _make_standard_rig_and_mesh()
        for i in range(6):
            g = mesh.vertex_groups.new(name="extra_%d" % i)
            g.add([0], 0.2, "REPLACE")
        bpy.context.view_layer.objects.active = mesh
        out_glb = tmp / "capped.glb"
        res = bpy.ops.flexforge.export_gltf(path=str(out_glb), max_influences=4)
        assert res == {"FINISHED"}, res
        assert out_glb.is_file() and out_glb.stat().st_size > 0

        _reset()
        bpy.ops.import_scene.gltf(filepath=str(out_glb))
        reimp = [o for o in bpy.data.objects if o.type == "MESH"][0]
        assert max(len(v.groups) for v in reimp.data.vertices) <= 4
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_engine_budget_unparented_and_live_over_budget():
    arm, mesh = _make_standard_rig_and_mesh(parent_mesh=False)
    bpy.context.view_layer.objects.active = mesh
    res = engine_budget.apply_engine_budget(
        mesh, max_influences=4, max_shape_keys=2, max_bones=2, lod=1
    )
    report = res["report"]
    # Rig has 4 deform bones and mesh is NOT parented to arm (Armature modifier only).
    assert report["bones"] == 4, report
    assert report["within_budget"] is False, report

    # LOD 0 has no cap
    lod0 = engine_budget.apply_engine_budget(
        mesh, max_influences=4, max_shape_keys=2, max_bones=2, lod=0
    )
    assert lod0["report"]["within_budget"] is True, lod0["report"]


def test_clear_muscles_removes_scale_props_and_clears_from_armature():
    arm, mesh = _make_standard_rig_and_mesh()
    bpy.context.view_layer.objects.active = arm
    assert bpy.ops.flexforge.create_muscle_preset(preset="biceps", mirror_lr=False) == {"FINISHED"}
    bpy.context.view_layer.objects.active = mesh
    assert bpy.ops.flexforge.bind_muscles() == {"FINISHED"}
    assert bpy.ops.flexforge.bake_shape_keys(drive_by_pose=True) == {"FINISHED"}
    assert "flexforge_biceps_scale" in mesh

    # Clearing from active ARMATURE must also clear deformed mesh data & scale props
    bpy.context.view_layer.objects.active = arm
    assert bpy.ops.flexforge.clear_muscles() == {"FINISHED"}
    assert "flexforge_biceps_scale" not in mesh, list(mesh.keys())
    assert not [b for b in arm.data.bones if b.name.startswith("muscle_")]
    assert not [g for g in mesh.vertex_groups if g.name.startswith("muscle_")]
    sk = mesh.data.shape_keys
    assert sk is None or not [k for k in sk.key_blocks if k.name.startswith("flexforge_")]


def test_pose_mode_restored_across_operators():
    arm, mesh = _make_standard_rig_and_mesh()
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="POSE")
    assert bpy.ops.flexforge.create_biceps() == {"FINISHED"}
    assert arm.mode == "POSE", arm.mode

    assert bpy.ops.flexforge.create_muscle_preset(preset="triceps", mirror_lr=False) == {"FINISHED"}
    assert arm.mode == "POSE", arm.mode

    assert bpy.ops.flexforge.clear_muscles() == {"FINISHED"}
    assert arm.mode == "POSE", arm.mode


def test_mirror_weights_infix_names():
    assert weights_mirror.group_side("mixamorig:LeftArm") == "L"
    assert weights_mirror.group_side("mixamorig:RightArm") == "R"
    assert weights_mirror.group_side("Bip01 L UpperArm") == "L"
    assert weights_mirror.group_side("Bip01 R UpperArm") == "R"
    assert weights_mirror.group_side("J_Bip_L_UpperArm") == "L"
    assert weights_mirror.group_side("J_Bip_R_UpperArm") == "R"

    _reset()
    mdata = bpy.data.meshes.new("InfixMirror")
    mdata.from_pydata([(1.0, 0.0, 0.0), (-1.0, 0.0, 0.0)], [], [])
    mobj = bpy.data.objects.new("InfixMirror", mdata)
    bpy.context.scene.collection.objects.link(mobj)
    gl = mobj.vertex_groups.new(name="Bip01 L UpperArm")
    mobj.vertex_groups.new(name="Bip01 R UpperArm")
    gl.add([0], 1.0, "REPLACE")
    bpy.context.view_layer.objects.active = mobj
    assert bpy.ops.flexforge.mirror_weights() == {"FINISHED"}
    by_idx = {g.index: g.name for g in mobj.vertex_groups}
    v1_groups = {by_idx[el.group]: el.weight for el in mobj.data.vertices[1].groups}
    assert abs(v1_groups.get("Bip01 R UpperArm", 0.0) - 1.0) < 1e-6, v1_groups


def test_detect_rig_without_clavicle():
    names = [
        "upper_arm.L", "upper_arm.R", "forearm.L", "forearm.R",
        "spine", "spine.001", "spine.002",
    ]
    parents = {
        "spine": "",
        "spine.001": "spine",
        "spine.002": "spine.001",
        "upper_arm.L": "spine.002",
        "upper_arm.R": "spine.002",
        "forearm.L": "upper_arm.L",
        "forearm.R": "upper_arm.R",
    }
    report = rig_detect.detect_rig(names, parents)
    assert report["rig_type"] == "standard", report
    assert report["topology_ok"] is True, report
    assert "biceps" in report["preset_ids"], report
    assert "pectoral" in report["preset_ids"], report


def test_linked_mesh_rejected_cleanly():
    tmp = Path(tempfile.mkdtemp(prefix="ff_linked_"))
    try:
        arm, mesh = _make_standard_rig_and_mesh()
        bpy.context.view_layer.objects.active = arm
        bpy.ops.flexforge.create_muscle_preset(preset="biceps", mirror_lr=False)
        bpy.context.view_layer.objects.active = mesh
        bpy.ops.flexforge.bind_muscles()
        lib_blend = tmp / "lib.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(lib_blend))

        _reset()
        with bpy.data.libraries.load(str(lib_blend), link=True) as (_df, dt):
            dt.objects = ["FFTestRig", "FFTestBody"]
        for obj in dt.objects:
            bpy.context.scene.collection.objects.link(obj)
        linked_mesh = bpy.data.objects["FFTestBody"]

        for fn, exc_cls in (
            (lambda: muscle_bake.apply_muscle_bake(linked_mesh), muscle_bake.BakeError),
            (lambda: muscle_skinning.apply_muscle_skinning(linked_mesh), muscle_skinning.SkinningError),
            (lambda: muscle_clear.clear_flexforge_data(linked_mesh), muscle_clear.ClearError),
        ):
            try:
                fn()
                raise AssertionError("Expected %s on linked mesh" % exc_cls.__name__)
            except exc_cls as err:
                assert "linked" in str(err).lower() or "local" in str(err).lower(), str(err)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_bake_bounce_timeline_edges():
    arm, mesh = _make_standard_rig_and_mesh()
    mesh.shape_key_add(name="Basis", from_mix=False)
    mesh.shape_key_add(name="flexforge_biceps", from_mix=False)
    bpy.context.view_layer.objects.active = mesh

    # Single-frame & negative start frames
    bpy.context.scene.frame_start = -5
    bpy.context.scene.frame_end = -5
    assert bpy.ops.flexforge.bake_bounce() == {"FINISHED"}

    # Empty frame range via direct operator execute with inverted fake scene
    class _Op:
        execute = muscle_bounce.FLEXFORGE_OT_bake_bounce.execute
        stiffness = 0.35
        damping = 0.28
        overshoot_limit = 1.35

        def __init__(self):
            self.reported = []

        def report(self, level, msg):
            self.reported.append((level, msg))

    op = _Op()
    fake_ctx = types.SimpleNamespace(
        view_layer=types.SimpleNamespace(objects=types.SimpleNamespace(active=mesh)),
        scene=types.SimpleNamespace(frame_start=10, frame_end=5, frame_current=1, frame_set=lambda _f: None),
    )
    assert op.execute(fake_ctx) == {"CANCELLED"}


def test_realistic_bip01_full_pipeline_and_rollback():
    _reset()
    bip01_heads = {
        "Bip01 Pelvis": (0.0, 0.0, 0.9),
        "Bip01 Spine": (0.0, 0.0, 1.0),
        "Bip01 Spine1": (0.0, 0.0, 1.2),
        "Bip01 Spine2": (0.0, 0.0, 1.4),
        "Bip01 L Clavicle": (0.05, 0.0, 1.45),
        "Bip01 L UpperArm": (0.2, 0.0, 1.45),
        "Bip01 L Forearm": (0.45, 0.0, 1.45),
        "Bip01 R Clavicle": (-0.05, 0.0, 1.45),
        "Bip01 R UpperArm": (-0.2, 0.0, 1.45),
        "Bip01 R Forearm": (-0.45, 0.0, 1.45),
        "Bip01 L Thigh": (0.1, 0.0, 0.85),
        "Bip01 L Calf": (0.1, 0.0, 0.45),
        "Bip01 L Foot": (0.1, 0.0, 0.08),
        "Bip01 R Thigh": (-0.1, 0.0, 0.85),
        "Bip01 R Calf": (-0.1, 0.0, 0.45),
        "Bip01 R Foot": (-0.1, 0.0, 0.08),
    }
    bip01_parents = {
        "Bip01 Pelvis": "",
        "Bip01 Spine": "Bip01 Pelvis",
        "Bip01 Spine1": "Bip01 Spine",
        "Bip01 Spine2": "Bip01 Spine1",
        "Bip01 L Clavicle": "Bip01 Spine2",
        "Bip01 L UpperArm": "Bip01 L Clavicle",
        "Bip01 L Forearm": "Bip01 L UpperArm",
        "Bip01 R Clavicle": "Bip01 Spine2",
        "Bip01 R UpperArm": "Bip01 R Clavicle",
        "Bip01 R Forearm": "Bip01 R UpperArm",
        "Bip01 L Thigh": "Bip01 Pelvis",
        "Bip01 L Calf": "Bip01 L Thigh",
        "Bip01 L Foot": "Bip01 L Calf",
        "Bip01 R Thigh": "Bip01 Pelvis",
        "Bip01 R Calf": "Bip01 R Thigh",
        "Bip01 R Foot": "Bip01 R Calf",
    }
    arm_data = bpy.data.armatures.new("Bip01")
    arm = bpy.data.objects.new("Bip01", arm_data)
    bpy.context.scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    for name, parent_name in bip01_parents.items():
        eb = arm_data.edit_bones.new(name)
        h = bip01_heads[name]
        eb.head = h
        eb.tail = (h[0], h[1], h[2] + 0.15)
        if parent_name:
            eb.parent = arm_data.edit_bones[parent_name]
    bpy.ops.object.mode_set(mode="OBJECT")

    verts, faces, vbones = [], [], []
    offs = (
        (-0.04, -0.04, -0.04), (0.04, -0.04, -0.04), (0.04, 0.04, -0.04), (-0.04, 0.04, -0.04),
        (-0.04, -0.04, 0.04), (0.04, -0.04, 0.04), (0.04, 0.04, 0.04), (-0.04, 0.04, 0.04),
    )
    bfaces = ((0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7))
    for bone in arm.data.bones:
        mid = tuple((bone.head_local[i] + bone.tail_local[i]) * 0.5 for i in range(3))
        for pt in (tuple(bone.head_local), mid, tuple(bone.tail_local)):
            base = len(verts)
            for dx, dy, dz in offs:
                verts.append((pt[0] + dx, pt[1] + dy, pt[2] + dz))
                vbones.append(bone.name)
            for f in bfaces:
                faces.append((base + f[0], base + f[1], base + f[2], base + f[3]))

    mdata = bpy.data.meshes.new("Bip01Body")
    mdata.from_pydata(verts, [], faces)
    mdata.update()
    mesh = bpy.data.objects.new("Bip01Body", mdata)
    bpy.context.scene.collection.objects.link(mesh)
    mesh.modifiers.new(name="Armature", type="ARMATURE").object = arm
    for b in arm.data.bones:
        mesh.vertex_groups.new(name=b.name)
    for i, bn in enumerate(vbones):
        mesh.vertex_groups[bn].add([i], 1.0, "REPLACE")

    # 1. detect_rig on Bip01
    bpy.context.view_layer.objects.active = arm
    assert bpy.ops.flexforge.detect_rig() == {"FINISHED"}

    # 2. apply_full_body + single-undo
    bpy.ops.ed.undo_push(message="Before Bip01 Full Body")
    assert bpy.ops.flexforge.apply_full_body("EXEC_DEFAULT", True, bind_radius=0.3) == {"FINISHED"}
    assert any(b.name.startswith("muscle_") for b in arm.data.bones)
    assert any(k.startswith("flexforge_") and k.endswith("_scale") for k in mesh.keys())
    assert bpy.ops.ed.undo() == {"FINISHED"}
    arm = bpy.data.objects["Bip01"]
    mesh = bpy.data.objects["Bip01Body"]
    assert not any(b.name.startswith("muscle_") for b in arm.data.bones)
    assert not any(k.startswith("flexforge_") for k in mesh.keys())

    # 3. Rollback after bake cleans flexforge_*_scale props too
    orig_validate = fullbody_pipeline.validate_deformation
    def _boom(*_a, **_kw):
        raise fullbody_pipeline.FullBodyError("forced post-bake rollback")
    fullbody_pipeline.validate_deformation = _boom
    try:
        try:
            fullbody_pipeline.run_full_body_pipeline(arm, [mesh], bind_radius=0.3)
            raise AssertionError("Expected FullBodyError")
        except fullbody_pipeline.FullBodyError:
            pass
    finally:
        fullbody_pipeline.validate_deformation = orig_validate
    assert not any(k.startswith("flexforge_") for k in mesh.keys()), list(mesh.keys())
    assert not any(b.name.startswith("muscle_") for b in arm.data.bones)


def test_weight_transfer_cleanup_limit_real_meshes():
    _reset()
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
    ref = bpy.context.active_object
    ref.name = "TransferRef"
    for gname, w in (
        ("arm.L", 0.4), ("spine", 0.3), ("chest", 0.2),
        ("neck", 0.09), ("head", 0.01), ("noise", 1e-8),
    ):
        g = ref.vertex_groups.new(name=gname)
        g.add(list(range(len(ref.data.vertices))), w, "REPLACE")

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
    tgt = bpy.context.active_object
    tgt.name = "TransferTgt"
    for gname in ("arm.R", "spine", "chest", "neck", "head", "noise", "unused_orphan"):
        tgt.vertex_groups.new(name=gname)

    bpy.ops.object.select_all(action="DESELECT")
    ref.select_set(True)
    tgt.select_set(True)
    bpy.context.view_layer.objects.active = tgt
    assert bpy.ops.flexforge.weight_transfer(invert_lr=True, max_distance=0.05, max_influences=4) == {"FINISHED"}
    by_idx = {g.index: g.name for g in tgt.vertex_groups}
    v0 = {by_idx[el.group]: el.weight for el in tgt.data.vertices[0].groups}
    assert "arm.R" in v0 and len(v0) <= 4, v0
    assert abs(sum(v0.values()) - 1.0) < 1e-5, v0

    # Add sub-EPS noise & 5th group, test cleanup_weights & limit_weights
    tgt.vertex_groups["noise"].add([0], 1e-8, "REPLACE")
    tgt.vertex_groups["head"].add([0], 0.05, "REPLACE")
    assert bpy.ops.flexforge.cleanup_weights(max_influences=4) == {"FINISHED"}
    v0_clean = {by_idx[el.group]: el.weight for el in tgt.data.vertices[0].groups}
    assert "noise" not in v0_clean and len(v0_clean) <= 4, v0_clean

    tgt.vertex_groups["head"].add([0], 0.25, "REPLACE")
    assert bpy.ops.flexforge.limit_weights(max_influences=3) == {"FINISHED"}
    v0_lim = {by_idx[el.group]: el.weight for el in tgt.data.vertices[0].groups}
    assert len(v0_lim) <= 3 and abs(sum(v0_lim.values()) - 1.0) < 1e-5, v0_lim


def test_bind_muscles_varied_unit_scale():
    counts = []
    for unit in (1.0, 100.0, 0.1):
        scale = 1.0 / unit
        _reset()
        arm_data = bpy.data.armatures.new("ScaleRig")
        arm = bpy.data.objects.new("ScaleRig", arm_data)
        bpy.context.scene.collection.objects.link(arm)
        bpy.context.view_layer.objects.active = arm
        bpy.ops.object.mode_set(mode="EDIT")
        parent = arm_data.edit_bones.new("upper_arm.L")
        parent.head = (0.0, 0.0, 0.0)
        parent.tail = (0.0, 0.0, 1.0 * unit)
        helper = arm_data.edit_bones.new("muscle_biceps_01")
        helper.head = (0.0, 0.0, 0.0)
        helper.tail = (0.0, 0.0, 0.5 * unit)
        helper.parent = parent
        helper.use_deform = True
        for eb in (parent, helper):
            eb.head_radius = 0.0
            eb.tail_radius = 0.0
        bpy.ops.object.mode_set(mode="OBJECT")
        arm.scale = (scale, scale, scale)

        coords = [(0.05 * unit, 0.0, z * unit) for z in (0.05, 0.15, 0.25, 0.35, 0.45)]
        coords.append((0.25 * unit, 0.0, 0.25 * unit))
        mdata = bpy.data.meshes.new("ScaleMesh")
        mdata.from_pydata(coords, [], [])
        mesh = bpy.data.objects.new("ScaleMesh", mdata)
        bpy.context.scene.collection.objects.link(mesh)
        mesh.scale = (scale, scale, scale)
        mesh.vertex_groups.new(name="upper_arm.L").add(list(range(len(coords))), 1.0, "REPLACE")
        mesh.modifiers.new(name="Armature", type="ARMATURE").object = arm
        bpy.context.view_layer.update()
        bpy.context.view_layer.objects.active = mesh
        assert bpy.ops.flexforge.bind_muscles() == {"FINISHED"}
        by_idx = {g.index: g.name for g in mesh.vertex_groups}
        bound = sum(
            1 for v in mesh.data.vertices
            if any(by_idx.get(el.group) == "muscle_biceps_01" and el.weight > 1e-6 for el in v.groups)
        )
        counts.append(bound)
    assert counts == [5, 5, 5], counts


def _main():
    tests = [
        test_export_gltf_blend_relative_path_on_windows,
        test_export_gltf_weight_cap_and_reimport,
        test_engine_budget_unparented_and_live_over_budget,
        test_clear_muscles_removes_scale_props_and_clears_from_armature,
        test_pose_mode_restored_across_operators,
        test_mirror_weights_infix_names,
        test_detect_rig_without_clavicle,
        test_linked_mesh_rejected_cleanly,
        test_bake_bounce_timeline_edges,
        test_realistic_bip01_full_pipeline_and_rollback,
        test_weight_transfer_cleanup_limit_real_meshes,
        test_bind_muscles_varied_unit_scale,
    ]
    passed = failed = 0
    for case in tests:
        try:
            case()
        except Exception:
            failed += 1
            traceback.print_exc()
        else:
            passed += 1
    print("RISULTATO passati=%d falliti=%d totale=%d" % (passed, failed, passed + failed))
    return 1 if failed > 0 else 0


if __name__ == "__main__":
    sys.exit(_main())
