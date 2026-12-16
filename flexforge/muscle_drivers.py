# FlexForge - pose drivers for the baked corrective shape keys.
# Kept apart from muscle_bake so the bake module stays short; the math is a
# ROTATION_DIFF between the parent (`origin`) and the `STRETCH_TO` subtarget.
# APIs used are present on Blender 4.2 and 5.3.

from .muscle import MUSCLE_PREFIX
from .muscle_anatomy import _normalize
from .muscle_shape import SHAPE_KEY_PREFIX, BakeError, shape_key_name_for_bone

STRETCH_TO_CONSTRAINT = "STRETCH_TO"
DEFAULT_MAX_ANGLE_RAD = 1.5708
DEFAULT_BULGE_SCALE = 1.0
MAX_BULGE_SCALE = 3.0
_ROT_AXES = ("ROT_X", "ROT_Y", "ROT_Z")

_DRIVER_FAMILIES = (
    "biceps", "triceps", "deltoid", "pectoral", "latissimus",
    "quadriceps", "hamstring", "calf", "gluteus",
)
_DRIVER_TARGETS = {
    "biceps": (0.0, -1.0, 0.0),
    "triceps": (0.0, 1.0, 0.0),
    "deltoid": (0.0, 0.0, 1.0),
    "pectoral": (0.0, -1.0, 0.0),
    "latissimus": (0.0, 1.0, 0.0),
    "quadriceps": (0.0, 1.0, 0.0),
    "hamstring": (0.0, -1.0, 0.0),
    "calf": (0.0, 0.0, -1.0),
    "gluteus": (0.0, 1.0, 0.0),
}
_SHORT_RANGE_RAD = 0.785398


def _driver_family_from_key(key_name):
    """Return the muscle family token embedded in a shape key name, or None."""
    for token in str(key_name or "").lower().replace(".", "_").split("_"):
        if token in _DRIVER_FAMILIES:
            return token
    return None


def scale_prop_name(key_name):
    """Custom property on the mesh object holding the bulge scale of a key."""
    return "%s_scale" % key_name


def _hinge_axis_for_target(insertion_bone, target):
    """Return the insertion rotation axis and sign moving the bone toward `target`."""
    if insertion_bone is None:
        return None
    head = getattr(insertion_bone, "head_local", None)
    tail = getattr(insertion_bone, "tail_local", None)
    if head is None or tail is None:
        return None
    bone_dir = _normalize((
        tail[0] - head[0], tail[1] - head[1], tail[2] - head[2],
    ))
    if bone_dir is None:
        return None
    hinge = _normalize((
        bone_dir[1] * target[2] - bone_dir[2] * target[1],
        bone_dir[2] * target[0] - bone_dir[0] * target[2],
        bone_dir[0] * target[1] - bone_dir[1] * target[0],
    ))
    if hinge is None:
        return None
    matrix = getattr(insertion_bone, "matrix_local", None)
    try:
        axes = [
            _normalize((matrix[0][i], matrix[1][i], matrix[2][i]))
            for i in range(3)
        ]
    except (TypeError, IndexError, KeyError):
        axes = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    if any(axis is None for axis in axes):
        return None
    best_index = 0
    best_dot = 0.0
    for index, axis in enumerate(axes):
        dot = axis[0] * hinge[0] + axis[1] * hinge[1] + axis[2] * hinge[2]
        if abs(dot) > abs(best_dot):
            best_dot = dot
            best_index = index
    if abs(best_dot) <= 1e-5:
        return None
    return _ROT_AXES[best_index], (1.0 if best_dot > 0.0 else -1.0)

def contraction_axis_for_muscle(key_name, insertion_bone):
    """Return the insertion rotation axis and sign for directional contraction."""
    family = _driver_family_from_key(key_name)
    if family not in _DRIVER_TARGETS:
        return None
    return _hinge_axis_for_target(insertion_bone, _DRIVER_TARGETS[family])

def _driver_bone_pair(armature, bones, key_name):
    """(origin, insertion) bone names driving a shape key, or (None, None)."""
    pose_bones = getattr(getattr(armature, "pose", None), "bones", None) or []
    for bone in bones:
        bone_name = getattr(bone, "name", "")
        origin = getattr(getattr(bone, "parent", None), "name", None)
        if (not origin or not str(bone_name).startswith(MUSCLE_PREFIX)
                or shape_key_name_for_bone(bone_name) != key_name):
            continue
        for pose_bone in pose_bones:
            if getattr(pose_bone, "name", None) != bone_name:
                continue
            for constraint in getattr(pose_bone, "constraints", None) or []:
                insertion = getattr(constraint, "subtarget", "")
                if (getattr(constraint, "type", None) == STRETCH_TO_CONSTRAINT
                        and insertion != origin):
                    return origin, insertion
    return None, None

def _limit_bulge(fcurve):
    """Clamp a linear driver curve to `[0.0, MAX_BULGE_SCALE]`."""
    try:
        modifier = fcurve.modifiers.new(type="LIMITS")
        modifier.use_min_y = True
        modifier.min_y = 0.0
        modifier.use_max_y = True
        modifier.max_y = MAX_BULGE_SCALE
    except AttributeError:
        pass

def attach_pose_drivers(obj, armature, max_angle_rad=DEFAULT_MAX_ANGLE_RAD,
                        engine_safe=False):
    """Drive each `flexforge_*` key from the angle of its muscle bone.

    Needs parent (`origin`) and `STRETCH_TO` subtarget (`insertion`). With
    `engine_safe=True`, single-axis linear families use a call-free ramp +
    `LIMITS` modifier (`is_simple_expression=True`); non-linear/multi-var
    families (`calf`, `gluteus`, `pectoral`, `latissimus`, `ROTATION_DIFF`)
    fall back to `SCRIPTED`.
    """
    if max_angle_rad <= 0.0:
        raise BakeError("max_angle_rad must be positive.")
    bones = getattr(getattr(armature, "data", None), "bones", None) or []
    by_name = {getattr(bone, "name", ""): bone for bone in bones}
    shape_keys = getattr(getattr(obj, "data", None), "shape_keys", None)
    key_blocks = getattr(shape_keys, "key_blocks", None) or []
    created = 0
    for key_block in key_blocks:
        key_name = getattr(key_block, "name", "")
        if not str(key_name).startswith(SHAPE_KEY_PREFIX):
            continue
        origin, insertion = _driver_bone_pair(armature, bones, key_name)
        if origin not in by_name or insertion not in by_name:
            continue
        ins_bone = by_name[insertion]
        contraction_axis = contraction_axis_for_muscle(key_name, ins_bone)
        # The slider ceiling must leave room for the user-editable scale. Shape
        # keys cannot hold ID properties, so the scale lives on the mesh object.
        key_block.slider_max = max(float(getattr(key_block, "slider_max", 1.0)),
                                   MAX_BULGE_SCALE)
        prop_name = scale_prop_name(key_name)
        obj[prop_name] = float(obj.get(prop_name, DEFAULT_BULGE_SCALE))
        try:
            obj.id_properties_ui(prop_name).update(
                min=0.0, max=MAX_BULGE_SCALE, soft_min=0.0, soft_max=2.0)
        except AttributeError:
            pass
        key_block.driver_remove("value")
        fcurve = key_block.driver_add("value")
        driver = fcurve.driver
        driver.type = "SCRIPTED"
        variable = driver.variables.new()
        variable.name = "ang"
        if contraction_axis is not None:
            rot_axis, sign = contraction_axis
            family = _driver_family_from_key(key_name)
            variable.type = "TRANSFORMS"
            variable.targets[0].id = armature
            variable.targets[0].bone_target = insertion
            variable.targets[0].transform_type = rot_axis
            variable.targets[0].transform_space = "LOCAL_SPACE"
            s_pos = "" if sign > 0 else "-"
            s_neg = "-" if sign > 0 else ""
            if family == "calf":
                cap = min(max_angle_rad, _SHORT_RANGE_RAD)
                expr = "min(1.0, max(0.0, abs(ang) / %.6f)) * scale" % cap
            elif family == "gluteus":
                cap = min(max_angle_rad, _SHORT_RANGE_RAD)
                expr = ("min(1.0, max(0.0, max(%sang, max(0.0, %sang - 0.55))"
                        " / %.6f)) * scale" % (s_pos, s_neg, cap))
            elif family in ("pectoral", "latissimus"):
                abd_axis = _hinge_axis_for_target(ins_bone,
                                                  _DRIVER_TARGETS["deltoid"])
                if abd_axis is not None and abd_axis[0] != rot_axis:
                    abd_var = driver.variables.new()
                    abd_var.name = "abd"
                    abd_var.type = "TRANSFORMS"
                    abd_var.targets[0].id = armature
                    abd_var.targets[0].bone_target = insertion
                    abd_var.targets[0].transform_type = abd_axis[0]
                    abd_var.targets[0].transform_space = "LOCAL_SPACE"
                    abd_add = "-abd" if abd_axis[1] > 0 else "abd"
                    expr = ("min(1.0, max(0.0, (max(0.0, %sang)"
                            " + max(0.0, %s)) / %.6f)) * scale"
                            % (s_pos, abd_add, max_angle_rad))
                else:
                    expr = "min(1.0, max(0.0, %sang / %.6f)) * scale" % (
                        s_pos, max_angle_rad)
            elif engine_safe:
                expr = "%sang * %.6f * scale" % (s_pos, 1.0 / max_angle_rad)
                _limit_bulge(fcurve)
            else:
                expr = "min(1.0, max(0.0, %sang / %.6f)) * scale" % (
                    s_pos, max_angle_rad)
        else:
            rest_angle = by_name[origin].matrix_local.to_quaternion().rotation_difference(
                ins_bone.matrix_local.to_quaternion()).angle
            variable.type = "ROTATION_DIFF"
            variable.targets[0].id = armature
            variable.targets[0].bone_target = origin
            variable.targets[1].id = armature
            variable.targets[1].bone_target = insertion
            expr = ("min(1.0, max(0.0, abs(ang - %.6f) / %.6f)) * scale"
                    % (rest_angle, max_angle_rad))
        scale_var = driver.variables.new()
        scale_var.name = "scale"
        scale_var.type = "SINGLE_PROP"
        scale_var.targets[0].id_type = "OBJECT"
        scale_var.targets[0].id = obj
        scale_var.targets[0].data_path = '["%s"]' % prop_name
        driver.expression = expr
        created += 1
    return created

def count_driver_costs(obj):
    """Count total, non-simple Python scripted, and simple shape-key drivers."""
    shape_keys = getattr(getattr(obj, "data", None), "shape_keys", None)
    fcurves = getattr(getattr(shape_keys, "animation_data", None), "drivers",
                      None) or ()
    total = 0
    scripted_python = 0
    for fcurve in fcurves:
        total += 1
        driver = getattr(fcurve, "driver", fcurve)
        if (getattr(driver, "type", "") == "SCRIPTED"
                and not bool(getattr(driver, "is_simple_expression", False))):
            scripted_python += 1
    return {"drivers": total, "scripted_python_drivers": scripted_python,
            "simple_drivers": total - scripted_python}
