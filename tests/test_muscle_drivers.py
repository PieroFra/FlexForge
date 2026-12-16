# Deterministic headless test of the FlexForge pose-driver cost guards.
# Two flavours of the same driver: the default `min/max` expression and the
# engine-safe ramp plus a `LIMITS` modifier. The engine-safe path must stay
# call-free and simple, the non-linear families must fall back to SCRIPTED,
# and the cost counter must tell a full Python expression apart.
# No external dependency: if bpy is missing the shared stub is installed.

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


_install_bpy_stub()

import bpy  # noqa: E402

from flexforge.muscle_drivers import (  # noqa: E402
    DEFAULT_MAX_ANGLE_RAD,
    MAX_BULGE_SCALE,
    attach_pose_drivers,
    contraction_axis_for_muscle,
    count_driver_costs,
)
from flexforge.muscle_shape import BakeError  # noqa: E402

_ROT_AXIS_INDEX = {"ROT_X": 0, "ROT_Y": 1, "ROT_Z": 2}
# Measured on Blender 5.2: the power operator is outside the simple-expression
# grammar (`is_simple_expression` False), while `round(ang)` and the comparison
# operators are accepted as simple. `ang ** 0.5` evaluates without a runtime
# error, so it isolates the classification from the evaluation.
SCRIPTED_EXPRESSION = "ang ** 0.5"
_ZERO_COSTS = {"drivers": 0, "scripted_python_drivers": 0, "simple_drivers": 0}


def _new_armature(name, bones):
    """Armature object from (name, head, tail, parent) tuples, linked in scene."""
    armature_data = bpy.data.armatures.new(name)
    armature = bpy.data.objects.new(name, armature_data)
    bpy.context.scene.collection.objects.link(armature)
    for obj in bpy.context.view_layer.objects:
        obj.select_set(False)
    bpy.context.view_layer.objects.active = armature
    armature.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    created = {}
    for bone_name, head, tail, parent_name in bones:
        edit_bone = armature_data.edit_bones.new(bone_name)
        edit_bone.head = head
        edit_bone.tail = tail
        edit_bone.parent = created.get(parent_name)
        edit_bone.head_radius = 0.2
        edit_bone.tail_radius = 0.2
        created[bone_name] = edit_bone
    bpy.ops.object.mode_set(mode="OBJECT")
    return armature, armature_data


def _add_stretch_to(armature, bone_name, subtarget):
    """The insertion link the driver pair lookup reads from the pose bone."""
    constraint = armature.pose.bones[bone_name].constraints.new(type="STRETCH_TO")
    constraint.subtarget = subtarget
    return constraint


def _muscle_rig(name, helper_name, origin, insertion, head, middle, tail):
    """Origin, insertion and one muscle helper laid along a straight chain.

    The hinge axis is the cross product of the insertion bone direction and the
    family target, so a bone parallel to its target (a Y bone for the posterior
    biceps target) has no hinge and the driver falls back to ROTATION_DIFF.
    These fixtures keep the chain along X, where the hinge resolves.
    """
    return _new_armature(name, (
        (origin, head, middle, None),
        (insertion, middle, tail, origin),
        (helper_name, head, middle, origin),
    ))


def _new_mesh(name, key_names=()):
    """Two vertex mesh, with `Basis` plus `key_names` only when keys are asked."""
    mesh_data = bpy.data.meshes.new(name)
    mesh_data.from_pydata([(0.1, 0.5, 0.0), (0.0, 0.25, 0.0)], [], [(0, 1)])
    mesh_data.update()
    obj = bpy.data.objects.new(name, mesh_data)
    bpy.context.scene.collection.objects.link(obj)
    if key_names:
        obj.shape_key_add(name="Basis", from_mix=False)
        for key_name in key_names:
            obj.shape_key_add(name=key_name, from_mix=False)
    return obj, mesh_data


def _driver_fcurves(obj):
    """The driver fcurves stored on the mesh shape keys."""
    animation = getattr(getattr(obj.data, "shape_keys", None), "animation_data",
                        None)
    return list(getattr(animation, "drivers", None) or ())


def _flush():
    """Force the animation system to evaluate the drivers."""
    bpy.context.view_layer.update()
    bpy.context.evaluated_depsgraph_get().update()


def _driven_value(obj, key_name):
    """Value of a shape key read from the evaluated object."""
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    return evaluated.data.shape_keys.key_blocks[key_name].value


def _euler_about(rot_axis, angle):
    """Rotation euler whose only non-zero component is `rot_axis`."""
    values = [0.0, 0.0, 0.0]
    values[_ROT_AXIS_INDEX[rot_axis]] = angle
    return tuple(values)


def _cleanup(objects=(), meshes=(), armatures=()):
    """Remove the objects and their data even when a case failed midway."""
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    for obj in objects:
        if obj is not None:
            bpy.data.objects.remove(obj, do_unlink=True)
    for mesh_data in meshes:
        if mesh_data is not None and mesh_data.users == 0:
            bpy.data.meshes.remove(mesh_data)
    for armature_data in armatures:
        if armature_data is not None and armature_data.users == 0:
            bpy.data.armatures.remove(armature_data)


def test_attach_pose_drivers_default_vs_engine_safe():
    """The call-free ramp clamps at the same limits as the min/max expression."""
    armature, armature_data = _muscle_rig(
        "flexforge_probe_arm", "muscle_biceps_01", "upper_arm.L", "forearm.L",
        (0.2, 0.9, 2.5), (0.7, 0.9, 2.5), (1.2, 0.9, 2.5),
    )
    _add_stretch_to(armature, "muscle_biceps_01", "forearm.L")
    obj, mesh_data = _new_mesh("flexforge_probe_mesh", ("flexforge_biceps",))
    try:
        assert attach_pose_drivers(obj, armature) == 1
        fcurves = _driver_fcurves(obj)
        assert len(fcurves) == 1, fcurves
        assert fcurves[0].data_path == 'key_blocks["flexforge_biceps"].value', (
            fcurves[0].data_path
        )
        standard = fcurves[0].driver
        assert standard.type == "SCRIPTED", standard.type
        assert "min(1.0, max(0.0" in standard.expression, standard.expression
        # The default path clamps inside the expression: no fcurve modifier.
        assert [modifier.type for modifier in fcurves[0].modifiers if modifier.type != "GENERATOR"] == [], (
            [modifier.type for modifier in fcurves[0].modifiers]
        )
        costs = count_driver_costs(obj)
        assert costs == {"drivers": 1, "scripted_python_drivers": 0,
                         "simple_drivers": 1}, costs

        assert attach_pose_drivers(obj, armature, engine_safe=True) == 1
        fcurves = _driver_fcurves(obj)
        assert len(fcurves) == 1, fcurves
        engine_safe = fcurves[0].driver
        assert "min(" not in engine_safe.expression, engine_safe.expression
        assert "max(" not in engine_safe.expression, engine_safe.expression
        assert engine_safe.is_simple_expression is True
        limits = [modifier for modifier in fcurves[0].modifiers
                  if modifier.type == "LIMITS"]
        assert len(limits) == 1, [modifier.type for modifier in fcurves[0].modifiers]
        assert limits[0].min_y == 0.0, limits[0].min_y
        assert limits[0].max_y == MAX_BULGE_SCALE, limits[0].max_y

        axis = contraction_axis_for_muscle(
            "flexforge_biceps", armature.data.bones["forearm.L"]
        )
        assert axis is not None, "biceps must resolve a hinge axis"
        rot_axis, sign = axis
        pose_bone = armature.pose.bones["forearm.L"]
        pose_bone.rotation_mode = "XYZ"

        # Negative angle: the ramp goes under zero, LIMITS clamps it there.
        pose_bone.rotation_euler = _euler_about(rot_axis, -sign * 0.5)
        _flush()
        clamped = _driven_value(obj, "flexforge_biceps")
        assert abs(clamped) < 1e-6, clamped

        # Half of max_angle_rad is half of the ramp: 0.7854 / 1.5708 = 0.5.
        pose_bone.rotation_euler = _euler_about(
            rot_axis, sign * DEFAULT_MAX_ANGLE_RAD * 0.5
        )
        _flush()
        raised = _driven_value(obj, "flexforge_biceps")
        assert abs(raised - 0.5) < 1e-3, raised
    finally:
        _cleanup((obj, armature), (mesh_data,), (armature_data,))


def test_engine_safe_fallback_families():
    """Non-linear and multi-variable families stay SCRIPTED under engine_safe."""
    armature, armature_data = _new_armature(
        "flexforge_fallback_arm",
        (
            # Leg along Y and arm along X: both hinge cross products resolve.
            ("thigh.L", (0.0, -1.0, 0.0), (0.0, -2.0, 0.0), None),
            ("shin.L", (0.0, -2.0, 0.0), (0.0, -3.0, 0.0), "thigh.L"),
            ("spine.001", (0.0, 0.0, 0.0), (0.0, 0.0, 1.0), None),
            ("upper_arm.L", (0.2, 0.9, 2.5), (0.7, 0.9, 2.5), "spine.001"),
            ("forearm.L", (0.7, 0.9, 2.5), (1.2, 0.9, 2.5), "upper_arm.L"),
            ("muscle_calf_01", (0.0, -1.0, 0.0), (0.0, -2.0, 0.0), "thigh.L"),
            ("muscle_pectoral_01", (0.2, 0.9, 2.5), (0.7, 0.9, 2.5), "spine.001"),
            ("muscle_custom_01", (0.2, 0.9, 2.5), (0.7, 0.9, 2.5), "upper_arm.L"),
        ),
    )
    _add_stretch_to(armature, "muscle_calf_01", "shin.L")
    _add_stretch_to(armature, "muscle_pectoral_01", "upper_arm.L")
    # The insertion must differ from the helper parent, else no pair is found.
    _add_stretch_to(armature, "muscle_custom_01", "forearm.L")
    obj, mesh_data = _new_mesh(
        "flexforge_fallback_mesh",
        ("flexforge_calf", "flexforge_pectoral", "flexforge_custom"),
    )
    try:
        assert attach_pose_drivers(obj, armature, engine_safe=True) == 3
        fcurves = _driver_fcurves(obj)
        assert len(fcurves) == 3, fcurves
        by_key = {fcurve.data_path.split('"')[1]: fcurve for fcurve in fcurves}
        assert set(by_key) == {"flexforge_calf", "flexforge_pectoral",
                               "flexforge_custom"}, sorted(by_key)
        for key_name, fcurve in by_key.items():
            driver = fcurve.driver
            assert driver.type == "SCRIPTED", (key_name, driver.type)
            assert "min(1.0, max(0.0" in driver.expression, driver.expression
            # No LIMITS on the fallback: the expression itself does the clamping.
            assert [modifier.type for modifier in fcurve.modifiers if modifier.type != "GENERATOR"] == [], (
                key_name, [modifier.type for modifier in fcurve.modifiers]
            )
            assert len(driver.variables) >= 2, (
                key_name, [variable.name for variable in driver.variables]
            )
        # The calf branch really ran: the ROTATION_DIFF fallback writes
        # `abs(ang - <rest>) /`, the calf ramp writes `abs(ang) /`.
        assert "abs(ang) /" in by_key["flexforge_calf"].driver.expression, (
            by_key["flexforge_calf"].driver.expression
        )
        # The unknown family keeps the two-bone angle instead of a hinge ramp.
        assert by_key["flexforge_custom"].driver.variables[0].type == (
            "ROTATION_DIFF"
        ), by_key["flexforge_custom"].driver.variables[0].type
        costs = count_driver_costs(obj)
        assert costs["drivers"] == 3, costs
        assert (costs["scripted_python_drivers"] + costs["simple_drivers"]) == 3, (
            costs
        )
    finally:
        _cleanup((obj, armature), (mesh_data,), (armature_data,))


def test_count_driver_costs_scripted_python():
    """A full Python expression counts as scripted; a keyless mesh counts zero."""
    armature, armature_data = _new_armature(
        "flexforge_scripted_arm",
        (
            ("upper_arm.L", (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), None),
            ("forearm.L", (0.0, 1.0, 0.0), (0.0, 2.0, 0.0), "upper_arm.L"),
        ),
    )
    obj, mesh_data = _new_mesh("flexforge_scripted_mesh", ("flexforge_custom",))
    bare, bare_data = _new_mesh("flexforge_no_keys_mesh")
    try:
        key_block = obj.data.shape_keys.key_blocks["flexforge_custom"]
        driver = key_block.driver_add("value").driver
        driver.type = "SCRIPTED"
        variable = driver.variables.new()
        variable.name = "ang"
        variable.type = "TRANSFORMS"
        variable.targets[0].id = armature
        variable.targets[0].bone_target = "forearm.L"
        variable.targets[0].transform_type = "ROT_X"
        variable.targets[0].transform_space = "LOCAL_SPACE"
        driver.expression = SCRIPTED_EXPRESSION
        assert driver.is_simple_expression is False, driver.expression
        costs = count_driver_costs(obj)
        assert costs == {"drivers": 1, "scripted_python_drivers": 1,
                         "simple_drivers": 0}, costs

        # Keys but no drivers: the same zero as a mesh without shape keys.
        key_block.driver_remove("value")
        assert count_driver_costs(obj) == _ZERO_COSTS, count_driver_costs(obj)
        assert getattr(bare.data, "shape_keys", None) is None
        assert count_driver_costs(bare) == _ZERO_COSTS, count_driver_costs(bare)
    finally:
        _cleanup((obj, armature, bare), (mesh_data, bare_data), (armature_data,))


def test_invalid_max_angle_raises():
    """max_angle_rad <= 0.0 is rejected before any driver is touched."""
    armature, armature_data = _muscle_rig(
        "flexforge_angle_arm", "muscle_biceps_01", "upper_arm.L", "forearm.L",
        (0.2, 0.9, 2.5), (0.7, 0.9, 2.5), (1.2, 0.9, 2.5),
    )
    _add_stretch_to(armature, "muscle_biceps_01", "forearm.L")
    obj, mesh_data = _new_mesh("flexforge_angle_mesh", ("flexforge_biceps",))
    try:
        for bad in (0.0, -1.5708, -0.25):
            for engine_safe in (False, True):
                error = None
                try:
                    attach_pose_drivers(obj, armature, max_angle_rad=bad,
                                        engine_safe=engine_safe)
                except BakeError as exception:
                    error = exception
                assert error is not None, (
                    "expected BakeError with max_angle_rad=%r engine_safe=%r"
                    % (bad, engine_safe)
                )
                assert str(error) == "max_angle_rad must be positive.", str(error)
        assert _driver_fcurves(obj) == [], _driver_fcurves(obj)

        # A positive angle still goes through, engine-safe included.
        assert attach_pose_drivers(obj, armature, max_angle_rad=0.5) == 1
        assert len(_driver_fcurves(obj)) == 1, _driver_fcurves(obj)
        assert attach_pose_drivers(obj, armature, max_angle_rad=0.5,
                                   engine_safe=True) == 1
        assert len(_driver_fcurves(obj)) == 1, _driver_fcurves(obj)
    finally:
        _cleanup((obj, armature), (mesh_data,), (armature_data,))


def _main():
    tests = [
        test_attach_pose_drivers_default_vs_engine_safe,
        test_engine_safe_fallback_families,
        test_count_driver_costs_scripted_python,
        test_invalid_max_angle_raises,
    ]
    passed = 0
    failed = 0
    for case in tests:
        try:
            case()
        except Exception:
            failed += 1
            traceback.print_exc()
        else:
            passed += 1
    total = passed + failed
    print("RISULTATO passati=%d falliti=%d totale=%d" % (passed, failed, total))
    return 1 if failed > 0 else 0


if __name__ == "__main__":
    sys.exit(_main())
