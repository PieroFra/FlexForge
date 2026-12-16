# FlexForge - bake of the pose-driven `flexforge_*` shape keys.
# The drivers keep the bulge reactive inside Blender, but glTF ships morph
# animation only when the key blocks carry real keyframes: this pass samples
# the driven value over the scene range and writes it back as an F-Curve.
# APIs used are present on Blender 4.2 and 5.2.

import math

import bpy

from .muscle_bounce import find_flexforge_keys
from .muscle_drivers import scale_prop_name

BASIS_KEY_NAME = "flexforge_Basis"


class AnimBakeError(Exception):
    """Raised when the pose drivers cannot be baked on the given object."""


def _driver_path(key_name):
    """F-Curve data path of the value of the shape key `key_name`."""
    return 'key_blocks["%s"].value' % key_name


def _find_driver(shape_keys, key_name):
    """Driver F-Curve of the shape key `key_name`, or None."""
    animation_data = getattr(shape_keys, "animation_data", None)
    data_path = _driver_path(key_name)
    for fcurve in getattr(animation_data, "drivers", None) or ():
        if getattr(fcurve, "data_path", None) == data_path:
            return fcurve
    return None


def _finite(value):
    """`value` as a float, with NaN and the infinities folded to 0.0."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


def _sample(keys, frames, scene):
    """Value of every key on every frame, with the scene frame restored."""
    sampled = {key.name: [] for key in keys}
    initial = scene.frame_current
    try:
        for frame in frames:
            scene.frame_set(frame)
            for key in keys:
                sampled[key.name].append(_finite(key.value))
    finally:
        scene.frame_set(initial)
    return sampled


def _remove_driver(key, obj, report):
    """Drop the driver and the bulge slider of one key about to be baked."""
    try:
        removed = key.driver_remove("value")
    except Exception:
        removed = False
    if removed:
        report["drivers_removed"] += 1
    # The slider only fed the driver removed above: with plain keyframes back
    # in charge there is nothing left for it to scale.
    prop = scale_prop_name(key.name)
    if prop in obj:
        del obj[prop]


def _write_keyframes(key, frames, values, report):
    """Turn one sampled series into keyframes on its shape key."""
    for frame, value in zip(frames, values):
        # Keyframes above the slider ceiling would be clamped on load, so the
        # ceiling follows the sampled peak.
        if hasattr(key, "slider_max") and value > key.slider_max:
            key.slider_max = value
        key.value = value
        key.keyframe_insert("value", frame=frame)
        report["keyframes"] += 1


def bake_pose_drivers(obj, armature=None, frame_start=None, frame_end=None,
                      keep_drivers=True, mute_drivers=True, scene=None):
    """Sample the pose-driven `flexforge_*` keys into plain keyframes.

    Each key is read on every frame of the range, with its driver still live,
    then written back as keyframes on the same key block. With
    `keep_drivers` (the default) the driver is kept and muted, so the baked
    F-Curve drives the exported morph while the interactive bulge can be
    restored by unmuting it; with `keep_drivers=False` the driver and its
    bulge slider are removed instead. `armature` is accepted for symmetry with
    the other muscle passes and is not needed to sample.
    Return {"keys": n_keys, "frames": n_frames, "keyframes": n_keyframes,
    "drivers_kept": n_muted, "drivers_removed": n_removed}.
    """
    if getattr(obj, "type", None) != "MESH":
        raise AnimBakeError(
            "An active mesh is required: select the object and try again.")
    if getattr(obj, "library", None) is not None:
        raise AnimBakeError(
            "The mesh is linked from a library: make it local first.")
    if getattr(getattr(obj, "data", None), "library", None) is not None:
        raise AnimBakeError(
            "The mesh data is linked from a library: make it local first.")
    scene = scene or getattr(bpy.context, "scene", None)
    if scene is None:
        raise AnimBakeError(
            "No scene available: the shape keys cannot be sampled.")
    start = int(scene.frame_start if frame_start is None else frame_start)
    end = int(scene.frame_end if frame_end is None else frame_end)
    keys = [key for key in find_flexforge_keys(obj)
            if key.name != BASIS_KEY_NAME]
    report = {
        "keys": len(keys),
        "frames": 0 if start > end else (end - start + 1),
        "keyframes": 0,
        "drivers_kept": 0,
        "drivers_removed": 0,
    }
    if not keys or start > end:
        return report
    frames = list(range(start, end + 1))
    # Sample before touching anything: muting a driver kills the live value
    # that is about to be baked.
    sampled = _sample(keys, frames, scene)
    shape_keys = obj.data.shape_keys
    for key in keys:
        if keep_drivers:
            driver = _find_driver(shape_keys, key.name)
            if driver is not None:
                driver.mute = bool(mute_drivers)
                report["drivers_kept"] += 1
        else:
            _remove_driver(key, obj, report)
        _write_keyframes(key, frames, sampled[key.name], report)
    return report


def anim_bake_message(report):
    """Anim bake summary line, in English and unambiguous."""
    return ("FlexForge - anim bake: keys=%d frames=%d keyframes=%d"
            " kept=%d removed=%d" % (report["keys"], report["frames"],
                                     report["keyframes"],
                                     report["drivers_kept"],
                                     report["drivers_removed"]))


class FLEXFORGE_OT_bake_pose_drivers(bpy.types.Operator):
    """Bake the pose-driven flexforge_* shape keys into exportable keyframes."""

    bl_idname = "flexforge.bake_pose_drivers"
    bl_label = "Bake pose drivers"
    bl_description = ("Sample pose-driven flexforge_* shape keys over the scene range into exportable keyframes")
    bl_options = {"REGISTER", "UNDO"}

    keep_drivers: bpy.props.BoolProperty(name="Keep drivers", default=True)
    mute_drivers: bpy.props.BoolProperty(name="Mute drivers", default=True)

    def execute(self, context):
        obj = context.view_layer.objects.active
        if obj is None or obj.type != "MESH":
            self.report({"ERROR"}, "An active mesh is required: select the object and try again.")
            return {"CANCELLED"}
        try:
            report = bake_pose_drivers(obj,
                                       keep_drivers=self.keep_drivers,
                                       mute_drivers=self.mute_drivers,
                                       scene=context.scene)
        except AnimBakeError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        if report["keys"] == 0:
            self.report({"WARNING"}, "No flexforge_* shape keys found on the active mesh.")
            return {"CANCELLED"}
        if report["frames"] == 0:
            self.report({"WARNING"}, "Scene frame range is empty (frame_start > frame_end).")
            return {"CANCELLED"}
        message = anim_bake_message(report)
        print(message)
        self.report({"INFO"}, message)
        return {"FINISHED"}
