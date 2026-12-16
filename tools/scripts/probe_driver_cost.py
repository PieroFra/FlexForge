# Headless cost probe of the FlexForge pose drivers.
# Builds a Mixamo-like rig + mesh, applies the full-body preset, animates the
# forearm and the shin over 120 frames, then times the depsgraph update twice:
# with the standard `min/max` expressions and with the engine-safe ramp plus
# the `LIMITS` modifier. Prints one machine-readable line and nothing else.
import sys
import time
from pathlib import Path

import bpy

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import flexforge  # noqa: E402
from flexforge.muscle_drivers import (  # noqa: E402
    attach_pose_drivers,
    count_driver_costs,
)

FRAME_START = 1
FRAME_END = 120
DRIVEN_BONES = ("mixamorig:LeftForeArm", "mixamorig:LeftLeg")
FINAL_ANGLE = (1.0, 0.8, 0.8)

MIXAMO_SPEC = {
    "name": "MixamoXbotLike",
    "parents": {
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
    },
    "heads": {
        "mixamorig:Hips": (0.0, 0.0, 0.0),
        "mixamorig:Spine": (0.0, 0.0, 1.0),
        "mixamorig:Spine1": (0.0, 0.0, 2.0),
        "mixamorig:Spine2": (0.0, 0.0, 3.0),
        "mixamorig:LeftUpLeg": (0.0, -1.0, 0.0),
        "mixamorig:LeftLeg": (0.0, -1.0, -1.0),
        "mixamorig:LeftFoot": (0.0, -1.0, -2.0),
        "mixamorig:LeftShoulder": (0.2, 0.5, 2.5),
        "mixamorig:LeftArm": (0.2, 0.9, 2.5),
        "mixamorig:LeftForeArm": (0.2, 1.3, 2.4),
        "mixamorig:RightUpLeg": (0.0, 1.0, 0.0),
        "mixamorig:RightLeg": (0.0, 1.0, -1.0),
        "mixamorig:RightFoot": (0.0, 1.0, -2.0),
        "mixamorig:RightShoulder": (-0.2, 0.5, 2.5),
        "mixamorig:RightArm": (-0.2, 0.9, 2.5),
        "mixamorig:RightForeArm": (-0.2, 1.3, 2.4),
    },
}


def _build_rig_and_mesh(spec):
    """A 16 bone rig with one box of skin per bone head, middle and tail."""
    rig_data = bpy.data.armatures.new(spec["name"] + "Arm")
    rig = bpy.data.objects.new(spec["name"] + "Arm", rig_data)
    bpy.context.scene.collection.objects.link(rig)
    for obj in bpy.context.view_layer.objects:
        obj.select_set(False)
    bpy.context.view_layer.objects.active = rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    for name, parent_name in spec["parents"].items():
        head = spec["heads"][name]
        edit_bone = rig_data.edit_bones.new(name)
        edit_bone.parent = rig_data.edit_bones.get(parent_name) if parent_name else None
        edit_bone.head = head
        edit_bone.tail = (head[0], head[1], head[2] + 0.8)
    bpy.ops.object.mode_set(mode="OBJECT")

    verts, faces, vert_bones = [], [], []
    offsets = (
        (-0.04, -0.04, -0.04), (0.04, -0.04, -0.04),
        (0.04, 0.04, -0.04), (-0.04, 0.04, -0.04),
        (-0.04, -0.04, 0.04), (0.04, -0.04, 0.04),
        (0.04, 0.04, 0.04), (-0.04, 0.04, 0.04),
    )
    box_faces = (
        (0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4),
        (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7),
    )
    for bone in rig.data.bones:
        middle = tuple(
            (bone.head_local[i] + bone.tail_local[i]) * 0.5 for i in range(3)
        )
        for point in (tuple(bone.head_local), middle, tuple(bone.tail_local)):
            base = len(verts)
            for dx, dy, dz in offsets:
                verts.append((point[0] + dx, point[1] + dy, point[2] + dz))
                vert_bones.append(bone.name)
            for face in box_faces:
                faces.append(tuple(base + index for index in face))

    mesh_data = bpy.data.meshes.new(spec["name"] + "Mesh")
    mesh_data.from_pydata(verts, [], faces)
    mesh_data.update()
    mesh = bpy.data.objects.new(spec["name"] + "Mesh", mesh_data)
    bpy.context.scene.collection.objects.link(mesh)
    mesh.parent = rig
    mesh.modifiers.new(name="Armature", type="ARMATURE").object = rig
    for bone in rig.data.bones:
        mesh.vertex_groups.new(name=bone.name)
    for index, bone_name in enumerate(vert_bones):
        mesh.vertex_groups[bone_name].add([index], 1.0, "REPLACE")
    return rig, mesh


def _animate_pose(rig):
    """Keyframe the forearm and the shin from rest to a bent pose."""
    scene = bpy.context.scene
    scene.frame_start = FRAME_START
    scene.frame_end = FRAME_END
    for bone_name in DRIVEN_BONES:
        pose_bone = rig.pose.bones.get(bone_name)
        if pose_bone is None:
            continue
        pose_bone.rotation_mode = "XYZ"
        pose_bone.rotation_euler = (0.0, 0.0, 0.0)
        pose_bone.keyframe_insert(data_path="rotation_euler", frame=FRAME_START)
        pose_bone.rotation_euler = FINAL_ANGLE
        pose_bone.keyframe_insert(data_path="rotation_euler", frame=FRAME_END)
    scene.frame_set(FRAME_START)


def _measure(mesh, rig, engine_safe):
    """Attach one driver flavour and time the 120 frame updates in ms."""
    scene = bpy.context.scene
    created = attach_pose_drivers(mesh, rig, engine_safe=engine_safe)
    assert created > 0, "no driver attached (engine_safe=%r)" % engine_safe
    costs = count_driver_costs(mesh)
    started = time.perf_counter()
    for frame in range(FRAME_START, FRAME_END + 1):
        scene.frame_set(frame)
        bpy.context.evaluated_depsgraph_get().update()
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return elapsed_ms, costs


def _drop_scene(rig, mesh):
    """Remove the probe objects, their data and the actions they created."""
    scene = bpy.context.scene
    scene.frame_start = FRAME_START
    scene.frame_end = 250
    scene.frame_set(FRAME_START)
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    if mesh is None and rig is None:
        return
    mesh_data = getattr(mesh, "data", None)
    rig_data = getattr(rig, "data", None)
    shape_keys = getattr(mesh_data, "shape_keys", None)
    actions = []
    for owner in (rig, shape_keys):
        animation = getattr(owner, "animation_data", None)
        action = getattr(animation, "action", None)
        if action is not None:
            actions.append(action)
    for obj in (mesh, rig):
        if obj is not None:
            bpy.data.objects.remove(obj, do_unlink=True)
    if mesh_data is not None and mesh_data.users == 0:
        bpy.data.meshes.remove(mesh_data)
    if rig_data is not None and rig_data.users == 0:
        bpy.data.armatures.remove(rig_data)
    for action in actions:
        if action.users == 0:
            bpy.data.actions.remove(action)


def main():
    flexforge.register()
    rig = None
    mesh = None
    try:
        rig, mesh = _build_rig_and_mesh(MIXAMO_SPEC)
        bpy.context.view_layer.objects.active = rig
        result = bpy.ops.flexforge.apply_full_body(mirror_lr=True, bind_radius=0.8)
        assert result == {"FINISHED"}, result
        _animate_pose(rig)
        standard_ms, costs_std = _measure(mesh, rig, engine_safe=False)
        engine_safe_ms, costs_safe = _measure(mesh, rig, engine_safe=True)
        print(
            "DRIVER_PROBE_OK | standard_ms=%.2f | engine_safe_ms=%.2f | drivers=%d"
            " | scripted_std=%d | scripted_safe=%d"
            % (
                standard_ms,
                engine_safe_ms,
                costs_std["drivers"],
                costs_std["scripted_python_drivers"],
                costs_safe["scripted_python_drivers"],
            )
        )
    finally:
        _drop_scene(rig, mesh)
        flexforge.unregister()
    return 0


if __name__ == "__main__":
    sys.exit(main())
