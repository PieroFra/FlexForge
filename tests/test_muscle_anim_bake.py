# Deterministic headless test of the FlexForge pose-driver bake.
# The NaN/Inf sanitising path runs on fake keys, everything else bakes real
# shape keys inside Blender and reads the morph animation back from a .glb.

import json
import math
import os
import shutil
import struct
import sys
import tempfile
import traceback
import types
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

    installed = install_bpy_stub(props_default=True)
    return installed


_install_bpy_stub()

import bpy  # noqa: E402

from flexforge import muscle_anim_bake  # noqa: E402

# The evaluated value of a shape key is clamped to its slider range, which
# starts at [0.0, 1.0]: a ramp that tops out on 1.0 keeps the samples honest.
DRIVER_EXPRESSION = "f / 10.0"


def _make_mesh_object(name):
    """Triangle mesh with a Basis key, linked into the active scene."""
    scene = bpy.context.scene
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0)],
                     [], [(0, 1, 2)])
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    obj.shape_key_add(name="Basis", from_mix=False)
    return obj


def _add_driver_key(obj, key_name, expression=DRIVER_EXPRESSION):
    """Shape key driven by the scene frame through a simple expression."""
    scene = bpy.context.scene
    key = obj.shape_key_add(name=key_name, from_mix=False)
    curve = key.driver_add("value")
    curve.driver.type = "SCRIPTED"
    variable = curve.driver.variables.new()
    variable.name = "f"
    variable.type = "SINGLE_PROP"
    variable.targets[0].id_type = "SCENE"
    variable.targets[0].id = scene
    variable.targets[0].data_path = "frame_current"
    curve.driver.expression = expression
    return key


def _drop(*objects):
    """Remove objects and their meshes from the file."""
    for obj in objects:
        mesh = getattr(obj, "data", None)
        bpy.data.objects.remove(obj, do_unlink=True)
        if isinstance(mesh, bpy.types.Mesh):
            bpy.data.meshes.remove(mesh)


def _action_fcurves(action):
    """F-Curves of an action, on the 4.2 and on the slotted 5.x action API."""
    legacy = getattr(action, "fcurves", None)
    if legacy is not None:
        return list(legacy)
    collected = []
    for layer in getattr(action, "layers", None) or []:
        for strip in getattr(layer, "strips", None) or []:
            for channelbag in getattr(strip, "channelbags", None) or []:
                collected.extend(channelbag.fcurves)
    return collected


def _glb_json(path):
    """JSON chunk of a binary glTF file."""
    with open(path, "rb") as handle:
        data = handle.read()
    assert data[:4] == b"glTF", data[:4]
    chunk_length, chunk_type = struct.unpack_from("<II", data, 12)
    assert chunk_type == 0x4E4F534A, chunk_type
    return json.loads(data[20:20 + chunk_length].decode("utf-8"))


def _restore_scene():
    scene = bpy.context.scene
    scene.frame_set(1)
    scene.frame_start = 1
    scene.frame_end = 250


def test_operator_definition():
    operator = muscle_anim_bake.FLEXFORGE_OT_bake_pose_drivers
    assert operator.bl_idname == "flexforge.bake_pose_drivers", operator.bl_idname
    assert operator.bl_label == "Bake pose drivers", operator.bl_label
    assert operator.bl_description == (
        "Sample pose-driven flexforge_* shape keys over the scene range"
        " into exportable keyframes"
    ), operator.bl_description
    assert set(operator.bl_options) == {"REGISTER", "UNDO"}, operator.bl_options
    annotations = getattr(operator, "__annotations__", {})
    for name in ("keep_drivers", "mute_drivers"):
        assert name in annotations, "missing property: %s" % name
    # RNA properties exist only once the class is registered: check the
    # defaults on the real thing, not on the declaration.
    bpy.utils.register_class(operator)
    try:
        properties = bpy.ops.flexforge.bake_pose_drivers.get_rna_type().properties
        assert properties["keep_drivers"].default is True, (
            properties["keep_drivers"].default
        )
        assert properties["mute_drivers"].default is True, (
            properties["mute_drivers"].default
        )
    finally:
        bpy.utils.unregister_class(operator)


def test_non_mesh_and_empty_cases():
    scene = bpy.context.scene
    scene.frame_start = 1
    scene.frame_end = 10
    armature = bpy.data.armatures.new("flexforge_anim_bake_arm")
    rig = bpy.data.objects.new("flexforge_anim_bake_arm", armature)
    scene.collection.objects.link(rig)
    plain = _make_mesh_object("flexforge_anim_bake_plain")
    basis_only = _make_mesh_object("flexforge_anim_bake_basis")
    basis_only.shape_key_add(name="flexforge_Basis", from_mix=False)
    empty_range = _make_mesh_object("flexforge_anim_bake_range_empty")
    _add_driver_key(empty_range, "flexforge_biceps")

    try:
        for target in (rig, None):
            try:
                muscle_anim_bake.bake_pose_drivers(target, scene=scene)
            except muscle_anim_bake.AnimBakeError:
                continue
            raise AssertionError("expected AnimBakeError for %r" % (target,))

        scene.frame_set(4)
        report = muscle_anim_bake.bake_pose_drivers(plain, scene=scene)
        assert report == {"keys": 0, "frames": 10, "keyframes": 0,
                          "drivers_kept": 0, "drivers_removed": 0}, report
        assert scene.frame_current == 4, scene.frame_current
        assert getattr(plain.data.shape_keys, "animation_data", None) is None

        # A key called flexforge_Basis is the rest shape, never a muscle.
        report = muscle_anim_bake.bake_pose_drivers(basis_only, scene=scene)
        assert report == {"keys": 0, "frames": 10, "keyframes": 0,
                          "drivers_kept": 0, "drivers_removed": 0}, report

        # Empty range: a real key, no keyframe, and no frame left changed. The
        # range is passed explicitly because Blender keeps frame_start <=
        # frame_end on the scene itself.
        report = muscle_anim_bake.bake_pose_drivers(
            empty_range, frame_start=10, frame_end=1, scene=scene
        )
        assert report == {"keys": 1, "frames": 0, "keyframes": 0,
                          "drivers_kept": 0, "drivers_removed": 0}, report
        assert scene.frame_current == 4, scene.frame_current
        animation_data = getattr(empty_range.data.shape_keys, "animation_data", None)
        assert animation_data is not None and animation_data.action is None, animation_data
    finally:
        _restore_scene()
        _drop(rig, plain, basis_only, empty_range)
        bpy.data.armatures.remove(armature)


def test_bake_pose_drivers_keep_and_mute():
    scene = bpy.context.scene
    scene.frame_start = 1
    scene.frame_end = 10
    obj = _make_mesh_object("flexforge_anim_bake_keep")
    _add_driver_key(obj, "flexforge_biceps")
    key = obj.data.shape_keys.key_blocks["flexforge_biceps"]
    obj["flexforge_biceps_scale"] = 1.0

    try:
        scene.frame_set(4)
        report = muscle_anim_bake.bake_pose_drivers(
            obj, keep_drivers=True, mute_drivers=True, scene=scene
        )
        assert report == {"keys": 1, "frames": 10, "keyframes": 10,
                          "drivers_kept": 1, "drivers_removed": 0}, report
        animation_data = obj.data.shape_keys.animation_data
        assert animation_data is not None, "the baked keyframes must exist"
        drivers = list(animation_data.drivers)
        assert len(drivers) == 1, [driver.data_path for driver in drivers]
        assert drivers[0].data_path == 'key_blocks["flexforge_biceps"].value', (
            drivers[0].data_path
        )
        assert drivers[0].mute is True, drivers[0].mute
        # Keeping the driver keeps the bulge slider it feeds, too.
        assert "flexforge_biceps_scale" in obj, list(obj.keys())
        curves = _action_fcurves(animation_data.action)
        assert len(curves) == 1, [curve.data_path for curve in curves]
        assert len(curves[0].keyframe_points) == 10, len(curves[0].keyframe_points)
        assert [point.co[0] for point in curves[0].keyframe_points] == [
            float(frame) for frame in range(1, 11)
        ]
        assert scene.frame_current == 4, scene.frame_current
        # The muted driver no longer overrides: the baked curve drives the key.
        for frame in range(1, 11):
            scene.frame_set(frame)
            value = float(key.value)
            assert abs(value - frame / 10.0) < 1e-6, (frame, value)
    finally:
        _restore_scene()
        _drop(obj)


def test_bake_pose_drivers_remove_drivers():
    scene = bpy.context.scene
    scene.frame_start = 1
    scene.frame_end = 10
    obj = _make_mesh_object("flexforge_anim_bake_remove")
    _add_driver_key(obj, "flexforge_biceps")
    key = obj.data.shape_keys.key_blocks["flexforge_biceps"]
    obj["flexforge_biceps_scale"] = 1.0

    try:
        scene.frame_set(2)
        report = muscle_anim_bake.bake_pose_drivers(
            obj, keep_drivers=False, scene=scene
        )
        assert report == {"keys": 1, "frames": 10, "keyframes": 10,
                          "drivers_kept": 0, "drivers_removed": 1}, report
        assert "flexforge_biceps_scale" not in obj, list(obj.keys())
        animation_data = obj.data.shape_keys.animation_data
        assert animation_data is not None, "the baked keyframes must exist"
        assert len(list(animation_data.drivers)) == 0, [
            driver.data_path for driver in animation_data.drivers
        ]
        curves = _action_fcurves(animation_data.action)
        assert len(curves) == 1, [curve.data_path for curve in curves]
        assert len(curves[0].keyframe_points) == 10, len(curves[0].keyframe_points)
        assert scene.frame_current == 2, scene.frame_current
        for frame in (1, 5, 10):
            scene.frame_set(frame)
            assert abs(float(key.value) - frame / 10.0) < 1e-6, (frame, key.value)
    finally:
        _restore_scene()
        _drop(obj)


class _FakeScene:
    """Scene stub that only moves the current frame."""

    def __init__(self, start, end, current=3):
        self.frame_start = start
        self.frame_end = end
        self.frame_current = current
        self.visited = []

    def frame_set(self, frame):
        self.frame_current = int(frame)
        self.visited.append(self.frame_current)


class _FakeKey:
    """Shape key stub whose value comes from a per-frame series."""

    def __init__(self, name, scene, series):
        self.name = name
        self.slider_max = 1.0
        self.inserted = []
        self._scene = scene
        self._series = series
        self._assigned = None

    @property
    def value(self):
        return self._series[self._scene.frame_current]

    @value.setter
    def value(self, value):
        self._assigned = float(value)

    def keyframe_insert(self, data_path, frame=None):
        self.inserted.append((frame, self._assigned))
        return True


def test_nan_inf_guard_pure_or_mock():
    series = {1: float("nan"), 2: float("inf"), 3: 0.25,
              4: -0.5, 5: float("-inf"), 6: 1.75}
    scene = _FakeScene(1, 6)
    key = _FakeKey("flexforge_biceps", scene, series)
    basis = _FakeKey("flexforge_Basis", scene, series)
    obj = types.SimpleNamespace(
        type="MESH",
        data=types.SimpleNamespace(
            shape_keys=types.SimpleNamespace(key_blocks=[basis, key])
        ),
    )

    report = muscle_anim_bake.bake_pose_drivers(obj, scene=scene)
    assert report == {"keys": 1, "frames": 6, "keyframes": 6,
                      "drivers_kept": 0, "drivers_removed": 0}, report
    assert key.inserted == [(1, 0.0), (2, 0.0), (3, 0.25),
                            (4, -0.5), (5, 0.0), (6, 1.75)], key.inserted
    assert basis.inserted == [], basis.inserted
    for frame, value in key.inserted:
        assert math.isfinite(value), (frame, value)
    # The slider ceiling follows the peak of the sanitised series.
    assert key.slider_max == 1.75, key.slider_max
    # The initial frame is restored even on the fake scene.
    assert scene.frame_current == 3, scene.frame_current


def test_bake_pose_drivers_glb_morph_export():
    scene = bpy.context.scene
    scene.frame_start = 1
    scene.frame_end = 10
    obj = _make_mesh_object("flexforge_anim_bake_glb")
    _add_driver_key(obj, "flexforge_biceps")
    operator = muscle_anim_bake.FLEXFORGE_OT_bake_pose_drivers
    folder = tempfile.mkdtemp(prefix="flexforge_anim_bake_")
    path = os.path.join(folder, "flexforge_anim_bake.glb")

    try:
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.utils.register_class(operator)
        try:
            outcome = bpy.ops.flexforge.bake_pose_drivers(
                keep_drivers=True, mute_drivers=True
            )
        finally:
            bpy.utils.unregister_class(operator)
        assert outcome == {"FINISHED"}, outcome

        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        exported = bpy.ops.export_scene.gltf(
            filepath=path,
            export_format="GLB",
            use_selection=True,
            export_morph=True,
            export_animations=True,
        )
        assert exported == {"FINISHED"}, exported
        payload = _glb_json(path)
        assert payload.get("meshes"), payload.get("meshes")
        paths = [channel["target"]["path"]
                 for animation in payload.get("animations", [])
                 for channel in animation["channels"]]
        assert "weights" in paths, paths
    finally:
        _restore_scene()
        _drop(obj)
        shutil.rmtree(folder, ignore_errors=True)


def test_frame_range_override_and_message():
    scene = bpy.context.scene
    scene.frame_start = 1
    scene.frame_end = 250
    obj = _make_mesh_object("flexforge_anim_bake_range")
    _add_driver_key(obj, "flexforge_biceps")
    key = obj.data.shape_keys.key_blocks["flexforge_biceps"]

    try:
        scene.frame_set(7)
        report = muscle_anim_bake.bake_pose_drivers(
            obj, frame_start=2, frame_end=5, scene=scene
        )
        assert report == {"keys": 1, "frames": 4, "keyframes": 4,
                          "drivers_kept": 1, "drivers_removed": 0}, report
        assert scene.frame_current == 7, scene.frame_current
        assert (scene.frame_start, scene.frame_end) == (1, 250), (
            scene.frame_start, scene.frame_end
        )
        curves = _action_fcurves(obj.data.shape_keys.animation_data.action)
        assert len(curves) == 1, [curve.data_path for curve in curves]
        assert [point.co[0] for point in curves[0].keyframe_points] == [
            2.0, 3.0, 4.0, 5.0
        ]
        assert muscle_anim_bake.anim_bake_message(report) == (
            "FlexForge - anim bake: keys=1 frames=4 keyframes=4"
            " kept=1 removed=0"
        ), muscle_anim_bake.anim_bake_message(report)
        for frame in range(2, 6):
            scene.frame_set(frame)
            assert abs(float(key.value) - frame / 10.0) < 1e-6, (frame, key.value)
    finally:
        _restore_scene()
        _drop(obj)


def _fake_operator(reported):
    """Operator instance with `execute` taken from the real class."""

    class _Operator:
        execute = muscle_anim_bake.FLEXFORGE_OT_bake_pose_drivers.execute
        keep_drivers = True
        mute_drivers = True

        def report(self, levels, message):
            reported.append((levels, message))

    return _Operator()


def test_operator_cancel_paths():
    scene = bpy.context.scene
    scene.frame_start = 1
    scene.frame_end = 10
    empty = types.SimpleNamespace(
        view_layer=types.SimpleNamespace(
            objects=types.SimpleNamespace(active=None)
        )
    )
    reported = []
    outcome = _fake_operator(reported).execute(empty)
    assert outcome == {"CANCELLED"}, outcome
    assert reported[0][0] == {"ERROR"}, reported

    reported = []
    outcome = _fake_operator(reported).execute(
        types.SimpleNamespace(
            view_layer=types.SimpleNamespace(
                objects=types.SimpleNamespace(
                    active=types.SimpleNamespace(type="ARMATURE")
                )
            ),
            scene=scene,
        )
    )
    assert outcome == {"CANCELLED"}, outcome
    assert reported[0][0] == {"ERROR"}, reported

    plain = _make_mesh_object("flexforge_anim_bake_operator_plain")
    keyed = _make_mesh_object("flexforge_anim_bake_operator_keyed")
    _add_driver_key(keyed, "flexforge_biceps")
    try:
        bpy.context.view_layer.objects.active = plain
        reported = []
        outcome = _fake_operator(reported).execute(bpy.context)
        assert outcome == {"CANCELLED"}, outcome
        assert reported[0][0] == {"WARNING"}, reported
        assert "No flexforge_*" in reported[0][1], reported

        bpy.context.view_layer.objects.active = keyed
        # Blender keeps frame_start <= frame_end on the scene itself, so the
        # inverted range is handed to the operator through a scene stub.
        reported = []
        outcome = _fake_operator(reported).execute(
            types.SimpleNamespace(
                view_layer=bpy.context.view_layer,
                scene=types.SimpleNamespace(frame_start=10, frame_end=1),
            )
        )
        assert outcome == {"CANCELLED"}, outcome
        assert reported[0][0] == {"WARNING"}, reported
        assert "frame range is empty" in reported[0][1], reported
    finally:
        _restore_scene()
        _drop(plain, keyed)


def _main():
    tests = [
        test_operator_definition,
        test_non_mesh_and_empty_cases,
        test_bake_pose_drivers_keep_and_mute,
        test_bake_pose_drivers_remove_drivers,
        test_nan_inf_guard_pure_or_mock,
        test_bake_pose_drivers_glb_morph_export,
        test_frame_range_override_and_message,
        test_operator_cancel_paths,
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
