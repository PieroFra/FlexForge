# Deterministic headless test of the FlexForge rig detection helper.
# Pure functions on bone name lists, no bpy objects needed beyond the
# package import, so they run identically inside and outside Blender.

import sys
import traceback
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))


def _install_bpy_stub():
    """Install the shared bpy stub only if the real module is missing."""
    try:
        import bpy  # noqa: F401
        return False
    except ImportError:
        pass
    stub_folder = "/tmp/flexforge_test"
    if stub_folder not in sys.path:
        sys.path.insert(0, stub_folder)
    from flexforge_stub import installa_stub_bpy as install_bpy_stub
    return install_bpy_stub(props_default=True, con_ops=True)


_STUBBED = _install_bpy_stub()

from flexforge import i18n, rig_detect  # noqa: E402


def test_detect_standard():
    bones = [
        "upper_arm.L", "upper_arm.R", "forearm.L", "forearm.R",
        "shoulder.L", "shoulder.R", "thigh.L", "thigh.R",
        "shin.L", "shin.R", "foot.L", "foot.R",
        "spine", "spine.001", "spine.002",
    ]
    report = rig_detect.detect_rig(bones)
    assert report["rig_type"] == "standard", report
    assert report["coverage"] == 1.0, report
    assert report["preset_ids"] == [
        "biceps", "triceps", "deltoid", "pectoral",
        "latissimus", "quadriceps", "hamstring", "calf", "gluteus",
    ], report


def test_detect_mixamo():
    bones = [
        "mixamorig:Hips", "mixamorig:LeftArm", "mixamorig:RightArm",
        "mixamorig:LeftForeArm", "mixamorig:RightForeArm",
        "mixamorig:LeftShoulder", "mixamorig:RightShoulder",
        "mixamorig:LeftUpLeg", "mixamorig:RightUpLeg",
        "mixamorig:LeftLeg", "mixamorig:RightLeg",
        "mixamorig:LeftFoot", "mixamorig:RightFoot",
        "mixamorig:Spine", "mixamorig:Spine1", "mixamorig:Spine2",
    ]
    report = rig_detect.detect_rig(bones)
    assert report["rig_type"] == "mixamo", report
    assert report["coverage"] == 1.0, report
    assert "biceps" in report["preset_ids"], report
    assert "pectoral" in report["preset_ids"], report


def test_detect_bip01():
    bones = [
        "Bip01 L UpperArm", "Bip01 R UpperArm",
        "Bip01 L Forearm", "Bip01 R Forearm",
        "Bip01 L Clavicle", "Bip01 R Clavicle",
        "Bip01 L Thigh", "Bip01 R Thigh",
        "Bip01 L Calf", "Bip01 R Calf",
        "Bip01 L Foot", "Bip01 R Foot",
        "Bip01 Spine", "Bip01 Pelvis", "Bip01 Spine1", "Bip01 Spine2",
    ]
    report = rig_detect.detect_rig(bones)
    assert report["rig_type"] == "bip01", report
    assert report["coverage"] == 1.0, report
    assert "gluteus" in report["preset_ids"], report


def test_detect_unknown():
    report = rig_detect.detect_rig(["totally_unknown", "another_one"])
    assert report["rig_type"] == "unknown", report
    assert report["coverage"] == 0.0, report
    assert report["preset_ids"] == [], report
    assert report["missing"] != 0, report


def test_detect_partial():
    bones = ["upper_arm.L", "forearm.L"]  # only biceps sides
    report = rig_detect.detect_rig(bones)
    assert report["rig_type"] == "standard", report
    assert report["coverage"] < 1.0, report
    assert "biceps" in report["preset_ids"], report
    assert "quadriceps" not in report["preset_ids"], report
    # full report message is readable
    message = rig_detect.detect_message(report)
    assert "biceps" in message, message
    assert "coverage" in message, message


def test_resolved_bones_for_preset():
    bones = ["mixamorig:LeftArm", "mixamorig:RightArm", "mixamorig:LeftForeArm"]
    resolved = rig_detect.resolved_bones_for_preset("biceps", bones, mirror_lr=True)
    assert resolved["origin"] == "mixamorig:LeftArm", resolved
    assert resolved["insertion"] == "mixamorig:LeftForeArm", resolved
    # mirrored counterparts resolved too
    assert resolved["origin_r"] == "mixamorig:RightArm", resolved

    single = rig_detect.resolved_bones_for_preset("biceps", bones, mirror_lr=False)
    assert single["origin"] == "mixamorig:LeftArm", single
    assert "origin_r" not in single, single


def test_invalid_preset_error():
    error = None
    try:
        rig_detect.resolved_bones_for_preset("nope", ["a", "b"])
    except rig_detect.RigDetectError as exception:
        error = exception
    assert error is not None, "expected RigDetectError with unknown preset"


_MIXAMO_NAMES = [
    "mixamorig:Hips", "mixamorig:LeftArm", "mixamorig:RightArm",
    "mixamorig:LeftForeArm", "mixamorig:RightForeArm",
    "mixamorig:LeftShoulder", "mixamorig:RightShoulder",
    "mixamorig:LeftUpLeg", "mixamorig:RightUpLeg",
    "mixamorig:LeftLeg", "mixamorig:RightLeg",
    "mixamorig:LeftFoot", "mixamorig:RightFoot",
    "mixamorig:Spine", "mixamorig:Spine1", "mixamorig:Spine2",
]

_MIXAMO_PARENTS = {
    "mixamorig:Hips": "",
    "mixamorig:Spine": "mixamorig:Hips",
    "mixamorig:Spine1": "mixamorig:Spine",
    "mixamorig:Spine2": "mixamorig:Spine1",
    "mixamorig:LeftShoulder": "mixamorig:Spine1",
    "mixamorig:RightShoulder": "mixamorig:Spine1",
    "mixamorig:LeftArm": "mixamorig:LeftShoulder",
    "mixamorig:RightArm": "mixamorig:RightShoulder",
    "mixamorig:LeftForeArm": "mixamorig:LeftArm",
    "mixamorig:RightForeArm": "mixamorig:RightArm",
    "mixamorig:LeftUpLeg": "mixamorig:Hips",
    "mixamorig:RightUpLeg": "mixamorig:Hips",
    "mixamorig:LeftLeg": "mixamorig:LeftUpLeg",
    "mixamorig:RightLeg": "mixamorig:RightUpLeg",
    "mixamorig:LeftFoot": "mixamorig:LeftLeg",
    "mixamorig:RightFoot": "mixamorig:RightLeg",
}


def test_detect_topology_ok():
    report = rig_detect.detect_rig(_MIXAMO_NAMES, _MIXAMO_PARENTS)
    assert report["topology_ok"] is True, report
    assert report["topology_checked"] == 7, report
    assert report["coverage"] == 1.0, report
    assert len(report["preset_ids"]) == 9, report


def test_detect_topology_rejects_wrong_chain():
    chain = dict(_MIXAMO_PARENTS)
    chain["mixamorig:LeftForeArm"] = "mixamorig:LeftLeg"
    report = rig_detect.detect_rig(_MIXAMO_NAMES, chain)
    assert report["topology_ok"] is False, report
    assert "forearm.L" in report["topology_bad"], report
    assert "biceps" not in report["preset_ids"], report
    assert "triceps" not in report["preset_ids"], report
    assert "deltoid" in report["preset_ids"], report


def test_detect_topology_without_parents():
    report = rig_detect.detect_rig(_MIXAMO_NAMES)
    assert report["topology_ok"] is None, report
    assert len(report["preset_ids"]) == 9, report


def test_arp_leg_aliases_no_collision():
    names = [
        "DEF_Pelvis", "DEF_Spine", "DEF_Spine.1", "DEF_Spine.2", "DEF_Chest",
        "DEF_Shoulder.L", "DEF_UpperArm.L", "DEF_ForeArm.L",
        "DEF_Leg.L", "DEF_ForeLeg.L", "DEF_Foot.L",
    ]
    parents = {
        "DEF_Pelvis": "",
        "DEF_Spine": "DEF_Pelvis",
        "DEF_Spine.1": "DEF_Spine",
        "DEF_Spine.2": "DEF_Spine.1",
        "DEF_Chest": "DEF_Spine.2",
        "DEF_Shoulder.L": "DEF_Spine.2",
        "DEF_UpperArm.L": "DEF_Shoulder.L",
        "DEF_ForeArm.L": "DEF_UpperArm.L",
        "DEF_Leg.L": "DEF_Pelvis",
        "DEF_ForeLeg.L": "DEF_Leg.L",
        "DEF_Foot.L": "DEF_ForeLeg.L",
    }
    report = rig_detect.detect_rig(names, parents)
    assert report["rig_type"] == "standard", report
    assert report["coverage"] == 1.0, report
    assert len(report["preset_ids"]) == 9, report
    assert report["topology_ok"] is True, report
    assert report["matched_bones"]["thigh.L"] == "DEF_Leg.L", report
    assert report["matched_bones"]["shin.L"] == "DEF_ForeLeg.L", report
    quadriceps = rig_detect.resolved_bones_for_preset("quadriceps", names)
    assert quadriceps["origin"] != quadriceps["insertion"], quadriceps
    assert quadriceps["origin"] == "DEF_Leg.L", quadriceps
    assert quadriceps["insertion"] == "DEF_ForeLeg.L", quadriceps


def test_missing_presets_mapping():
    empty = rig_detect.detect_rig([])
    assert set(empty["missing_presets"].keys()) == set(rig_detect._PRESET_BONES.keys()), empty
    assert empty["missing_presets"]["biceps"] == ["upper_arm.L", "forearm.L"], empty

    full = rig_detect.detect_rig(_MIXAMO_NAMES, _MIXAMO_PARENTS)
    assert full["missing_presets"] == {}, full

    partial = rig_detect.detect_rig(["upper_arm.L", "forearm.L"])
    assert "biceps" not in partial["missing_presets"], partial
    assert "triceps" not in partial["missing_presets"], partial
    assert partial["missing_presets"]["deltoid"] == ["shoulder.L"], partial
    assert partial["missing_presets"]["quadriceps"] == ["thigh.L", "shin.L"], partial

    bad_chain = dict(_MIXAMO_PARENTS)
    bad_chain["mixamorig:LeftForeArm"] = "mixamorig:LeftLeg"
    bad = rig_detect.detect_rig(_MIXAMO_NAMES, bad_chain)
    assert bad["missing_presets"]["biceps"] == ["forearm.L"], bad
    assert bad["missing_presets"]["triceps"] == ["forearm.L"], bad
    assert "deltoid" not in bad["missing_presets"], bad


def test_rig_coverage_summary_and_i18n():
    from types import SimpleNamespace

    assert rig_detect.rig_coverage_summary(None) == "Rig: select armature"
    assert rig_detect.rig_coverage_summary(SimpleNamespace(type="MESH")) == "Rig: select armature"

    full_bones = [
        SimpleNamespace(name=name, parent=SimpleNamespace(name=parent) if parent else None)
        for name, parent in _MIXAMO_PARENTS.items()
    ]
    full_arm = SimpleNamespace(type="ARMATURE", data=SimpleNamespace(bones=full_bones))
    full_summary = rig_detect.rig_coverage_summary(full_arm)
    assert full_summary == "Rig: mixamo | 9/9 presets", full_summary
    assert len(full_summary) <= 55, full_summary

    one_missing_bones = [b for b in full_bones if b.name != "mixamorig:LeftFoot"]
    one_missing_arm = SimpleNamespace(type="ARMATURE", data=SimpleNamespace(bones=one_missing_bones))
    one_missing_summary = rig_detect.rig_coverage_summary(one_missing_arm)
    assert one_missing_summary == "Rig: mixamo | 8/9 (missing: calf)", one_missing_summary
    assert len(one_missing_summary) <= 55, one_missing_summary

    partial_bones = [SimpleNamespace(name=n, parent=None) for n in ("upper_arm.L", "forearm.L")]
    partial_arm = SimpleNamespace(type="ARMATURE", data=SimpleNamespace(bones=partial_bones))
    partial_summary = rig_detect.rig_coverage_summary(partial_arm)
    assert partial_summary.startswith("Rig: standard | 2/9 (missing: "), partial_summary
    assert "+5" in partial_summary, partial_summary
    assert len(partial_summary) <= 55, partial_summary

    if _STUBBED:
        return
    import bpy

    view = bpy.context.preferences.view
    previous = view.language
    view.language = "it_IT"
    try:
        i18n.register_translations()
        assert rig_detect.rig_coverage_summary(None) == "Rig: seleziona un'armatura"
        assert rig_detect.rig_coverage_summary(full_arm) == "Rig: mixamo | 9/9 preset"
        assert rig_detect.rig_coverage_summary(one_missing_arm) == "Rig: mixamo | 8/9 (mancanti: calf)"
    finally:
        view.language = previous
        i18n.unregister_translations()


def test_detect_rig_operator_accepts_rigged_mesh():
    if _STUBBED:
        return
    import bpy
    import flexforge

    was_registered = hasattr(bpy.types, "FLEXFORGE_PT_main")
    if not was_registered:
        flexforge.register()

    rig_data = bpy.data.armatures.new("FFDetectRig")
    rig = bpy.data.objects.new("FFDetectRig", rig_data)
    mesh_data = bpy.data.meshes.new("FFDetectMesh")
    mesh = bpy.data.objects.new("FFDetectMesh", mesh_data)
    unrigged_data = bpy.data.meshes.new("FFUnriggedMesh")
    unrigged = bpy.data.objects.new("FFUnriggedMesh", unrigged_data)
    collection = bpy.context.scene.collection
    collection.objects.link(rig)
    collection.objects.link(mesh)
    collection.objects.link(unrigged)
    try:
        for obj in bpy.context.view_layer.objects:
            obj.select_set(False)
        bpy.context.view_layer.objects.active = rig
        rig.select_set(True)
        if bpy.context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        bpy.ops.object.mode_set(mode="EDIT")
        created_bones = {}
        for name in _MIXAMO_NAMES:
            bone = rig_data.edit_bones.new(name)
            bone.head = (0.0, 0.0, 0.0)
            bone.tail = (0.0, 0.0, 1.0)
            created_bones[name] = bone
        for name, parent_name in _MIXAMO_PARENTS.items():
            if parent_name:
                created_bones[name].parent = created_bones[parent_name]
        bpy.ops.object.mode_set(mode="OBJECT")

        # 1. Active MESH with Armature modifier
        mod = mesh.modifiers.new(name="Armature", type="ARMATURE")
        mod.object = rig
        bpy.context.view_layer.objects.active = mesh
        assert bpy.ops.flexforge.detect_rig() == {"FINISHED"}

        # 2. Active MESH parented to armature (without modifier)
        mesh.modifiers.remove(mod)
        mesh.parent = rig
        bpy.context.view_layer.objects.active = mesh
        assert bpy.ops.flexforge.detect_rig() == {"FINISHED"}

        # 3. Unrigged MESH still rejected cleanly
        bpy.context.view_layer.objects.active = unrigged
        try:
            res = bpy.ops.flexforge.detect_rig()
            assert res == {"CANCELLED"}, res
        except RuntimeError as error:
            assert "An active armature is required" in str(error), str(error)
    finally:
        if bpy.context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        bpy.data.objects.remove(unrigged, do_unlink=True)
        bpy.data.objects.remove(mesh, do_unlink=True)
        bpy.data.objects.remove(rig, do_unlink=True)
        bpy.data.meshes.remove(unrigged_data)
        bpy.data.meshes.remove(mesh_data)
        bpy.data.armatures.remove(rig_data)
        if not was_registered:
            flexforge.unregister()


def _main():
    tests = [
        test_detect_topology_ok,
        test_detect_topology_rejects_wrong_chain,
        test_detect_topology_without_parents,
        test_arp_leg_aliases_no_collision,
        test_detect_standard,
        test_detect_mixamo,
        test_detect_bip01,
        test_detect_unknown,
        test_detect_partial,
        test_resolved_bones_for_preset,
        test_invalid_preset_error,
        test_missing_presets_mapping,
        test_rig_coverage_summary_and_i18n,
        test_detect_rig_operator_accepts_rigged_mesh,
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
