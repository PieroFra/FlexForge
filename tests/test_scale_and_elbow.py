# Headless test of unit-scale resolution and joint behaviour of the FlexForge
# muscle bake on centimetre rigs: the rigs a GLB/FBX import produces when the
# asset is authored in centimetres. Covers the unit-scale fallback heuristics,
# the proportionality of the bicep displacement to the bone length, the rim
# weight falloff, the zero-pinch guard at the elbow joint and the deltoid
# preservation, the weld of coincident UV-seam vertices under edge smoothing,
# plus the optional end-to-end run on the real rigged human GLB.

import math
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


_FAKE = _install_bpy_stub()

import bpy  # noqa: E402

from flexforge import (  # noqa: E402
    muscle,
    muscle_bake,
    muscle_presets,
    muscle_shape,
    muscle_skinning,
)
from flexforge.fullbody_pipeline import run_full_body_pipeline  # noqa: E402

# Centimetre rig: a T-pose arm along +X at height z=140, upper arm 28 units,
# forearm 24 units, plus a vertical torso chain used by the unit-scale spans.
_RING_RADIUS = 4.5
_RING_CORNERS = 8
_SHOULDER_HEAD = (0.0, 0.0, 140.0)
_SHOULDER_TAIL = (18.0, 0.0, 140.0)
_UPPER_ARM_HEAD = (18.0, 0.0, 140.0)
_UPPER_ARM_TAIL = (46.0, 0.0, 140.0)
_FOREARM_TAIL = (70.0, 0.0, 140.0)
_TORSO_ANCHORS = ((0.0, 0.0, 0.0), (0.0, 0.0, 175.0))


def _link(obj):
    bpy.context.scene.collection.objects.link(obj)


def _make_armature(name, bones):
    """Build an armature from [(name, head, tail, parent_name)] entries."""
    arm_data = bpy.data.armatures.new(name)
    arm = bpy.data.objects.new(name, arm_data)
    _link(arm)
    bpy.context.view_layer.objects.active = arm
    arm.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    created = {}
    for bone_name, head, tail, parent_name in bones:
        bone = arm_data.edit_bones.new(bone_name)
        bone.head = head
        bone.tail = tail
        bone.use_deform = True
        bone.head_radius = 0.0
        bone.tail_radius = 0.0
        if parent_name is not None:
            bone.parent = created[parent_name]
        created[bone_name] = bone
    bpy.ops.object.mode_set(mode="OBJECT")
    return arm, arm_data


def _torso_bones(forearm_len):
    """Hips -> Spine2 torso chain, shoulder, upper arm and forearm."""
    return [
        ("Hips", (0.0, 0.0, 100.0), (0.0, 0.0, 110.0), None),
        ("Spine", (0.0, 0.0, 110.0), (0.0, 0.0, 120.0), "Hips"),
        ("Spine1", (0.0, 0.0, 120.0), (0.0, 0.0, 130.0), "Spine"),
        ("Spine2", (0.0, 0.0, 130.0), (0.0, 0.0, 140.0), "Spine1"),
        ("shoulder.L", _SHOULDER_HEAD, _SHOULDER_TAIL, "Spine2"),
        ("upper_arm.L", _UPPER_ARM_HEAD, _UPPER_ARM_TAIL, "shoulder.L"),
        ("forearm.L", _UPPER_ARM_TAIL,
         (_UPPER_ARM_TAIL[0] + forearm_len, 0.0, 140.0), "upper_arm.L"),
    ]


def _arm_only_bones():
    """Shoulder -> upper arm -> forearm, no torso chain."""
    return [
        ("shoulder.L", _SHOULDER_HEAD, _SHOULDER_TAIL, None),
        ("upper_arm.L", _UPPER_ARM_HEAD, _UPPER_ARM_TAIL, "shoulder.L"),
        ("forearm.L", _UPPER_ARM_TAIL, _FOREARM_TAIL, "upper_arm.L"),
    ]


def _build_arm_mesh(name, arm, x_start, x_end, step, weight_fn, anchor_bone):
    """Tube of radius 4.5 around the arm axis plus two far torso anchors.

    Every ring vertex gets the weights returned by `weight_fn(x)`; the two
    anchors (tagged x = -1) are weighted on `anchor_bone` so the mesh diagonal
    spans the torso without ever entering a capsule reach.
    """
    coords = []
    tags = []
    count = int(round((x_end - x_start) / step)) + 1
    for index in range(count):
        x = x_start + index * step
        for corner in range(_RING_CORNERS):
            angle = math.pi * 2.0 * corner / _RING_CORNERS
            coords.append((x, _RING_RADIUS * math.cos(angle),
                           140.0 + _RING_RADIUS * math.sin(angle)))
            tags.append(x)
    for anchor in _TORSO_ANCHORS:
        coords.append(anchor)
        tags.append(-1.0)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(coords, [], [])
    obj = bpy.data.objects.new(name, mesh)
    _link(obj)
    groups = {}
    for vertex in mesh.vertices:
        x = tags[vertex.index]
        pairs = (weight_fn(x) if x >= 0.0 else ((anchor_bone, 1.0),))
        for bone_name, weight in pairs:
            group = groups.get(bone_name)
            if group is None:
                group = obj.vertex_groups.new(name=bone_name)
                groups[bone_name] = group
            group.add([vertex.index], weight, "REPLACE")
    modifier = obj.modifiers.new(name="Armature", type="ARMATURE")
    modifier.object = arm
    bpy.context.view_layer.update()
    return obj, mesh


def _upper_forearm_weights(x):
    """Upper arm mesh: upper_arm.L on the arm, forearm.L past the elbow."""
    if x < 46.0:
        return (("upper_arm.L", 1.0),)
    return (("forearm.L", 1.0),)


def _build_seam_mesh(name, arm, weight_fn, anchor_bone):
    """Tube with edges around the arm plus two coincident seam vertex pairs.

    Same ring layout as `_build_arm_mesh`, but with ring and column edges so
    the Laplacian smoothing has real topology to diffuse over, plus two
    duplicate vertices at the exact coordinates of anterior belly vertices
    (corner 4, the -Y side) the way a UV/normal split seam does. The
    duplicates carry no edges, so smoothing alone would diverge them from
    their twins.
    """
    coords = []
    tags = []
    ring_starts = []
    count = int(round((70.0 - 16.0) / 4.0)) + 1
    for index in range(count):
        x = 16.0 + index * 4.0
        ring_starts.append(len(coords))
        for corner in range(_RING_CORNERS):
            angle = math.pi * 2.0 * corner / _RING_CORNERS
            coords.append((x, _RING_RADIUS * math.cos(angle),
                           140.0 + _RING_RADIUS * math.sin(angle)))
            tags.append(x)
    for anchor in _TORSO_ANCHORS:
        coords.append(anchor)
        tags.append(-1.0)
    edges = []
    for ring in range(count):
        base = ring_starts[ring]
        for corner in range(_RING_CORNERS):
            edges.append((base + corner, base + (corner + 1) % _RING_CORNERS))
            if ring + 1 < count:
                edges.append((base + corner,
                              base + _RING_CORNERS + corner))
    seam_pairs = []
    for x in (28.0, 36.0):
        ring = int(round((x - 16.0) / 4.0))
        twin = ring_starts[ring] + 4
        seam_pairs.append((twin, len(coords)))
        coords.append(tuple(coords[twin]))
        tags.append(tags[twin])
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(coords, edges, [])
    obj = bpy.data.objects.new(name, mesh)
    _link(obj)
    groups = {}
    for vertex in mesh.vertices:
        x = tags[vertex.index]
        pairs = (weight_fn(x) if x >= 0.0 else ((anchor_bone, 1.0),))
        for bone_name, weight in pairs:
            group = groups.get(bone_name)
            if group is None:
                group = obj.vertex_groups.new(name=bone_name)
                groups[bone_name] = group
            group.add([vertex.index], weight, "REPLACE")
    modifier = obj.modifiers.new(name="Armature", type="ARMATURE")
    modifier.object = arm
    bpy.context.view_layer.update()
    return obj, mesh, seam_pairs


def _shoulder_arm_weights(x):
    """Shoulder -> upper arm -> forearm, with deltoid cap and elbow zone."""
    if x < 18.0:
        return (("shoulder.L", 1.0),)
    if x < 46.0:
        t = (x - 18.0) / 28.0
        if t <= 0.35:
            return (("upper_arm.L", 1.0),)
        if t >= 0.85:
            return (("forearm.L", 0.9), ("upper_arm.L", 0.1))
        return (("upper_arm.L", 1.0),)
    return (("forearm.L", 1.0),)


def _remove_scene(obj, mesh, arm, arm_data):
    try:
        bpy.ops.object.mode_set(mode="OBJECT")
    except RuntimeError:
        pass
    for datablock, collection in ((obj, bpy.data.objects),
                                  (arm, bpy.data.objects),
                                  (mesh, bpy.data.meshes),
                                  (arm_data, bpy.data.armatures)):
        if datablock is not None:
            collection.remove(datablock, do_unlink=True)


def _max_disp(obj, key_names):
    """First present shape key among `key_names` and its max delta magnitude."""
    blocks = getattr(getattr(obj.data, "shape_keys", None), "key_blocks", None)
    if not blocks:
        return None, 0.0
    basis = blocks[0].data
    for name in key_names:
        if name not in blocks:
            continue
        block = blocks[name]
        magnitude = 0.0
        for index in range(len(block.data)):
            delta = block.data[index].co
            base = basis[index].co
            magnitude = max(magnitude, math.sqrt(
                (delta.x - base.x) ** 2 + (delta.y - base.y) ** 2
                + (delta.z - base.z) ** 2))
        return name, magnitude
    return None, 0.0


def _skeletal_weight(vertex, by_index, bone_name):
    return sum(element.weight for element in vertex.groups
               if by_index.get(element.group) == bone_name)


def test_resolve_unit_scale_variants():
    """The unit scale comes from the matrix when scaled, else the span ratio."""
    mesh = bpy.data.meshes.new("ff_unit_mesh")
    mesh.from_pydata([(0.0, 0.0, 0.0)], [], [])
    obj = bpy.data.objects.new("ff_unit_mesh", mesh)
    _link(obj)
    long_segments = {"muscle_biceps_01":
                     ((0.0, 0.0, 0.0), (0.0, 0.0, 14.3))}
    try:
        obj.scale = (1.0, 1.0, 1.0)
        bpy.context.view_layer.update()
        unit = muscle_skinning.resolve_unit_scale(obj, long_segments,
                                                  diagonal=200.0)
        assert unit > 80.0, unit

        unit = muscle_skinning.resolve_unit_scale(
            obj, {"muscle_biceps_01": ((0.0, 0.0, 0.0), (0.0, 0.0, 0.15))},
            diagonal=2.0)
        assert unit == 1.0, unit

        obj.scale = (0.01, 0.01, 0.01)
        bpy.context.view_layer.update()
        unit = muscle_skinning.resolve_unit_scale(obj, long_segments,
                                                  diagonal=200.0)
        assert abs(unit - 100.0) < 1e-3, unit
    finally:
        _remove_scene(obj, mesh, None, None)


def _bicep_cm_case(scale):
    """Full bicep bake on a centimetre rig; return the max displacement."""
    arm, arm_data = _make_armature("ff_cm_arm", _torso_bones(24.0))
    obj, mesh = _build_arm_mesh("ff_cm_mesh", arm, 16.0, 70.0, 4.0,
                                _upper_forearm_weights, "upper_arm.L")
    arm.scale = scale
    obj.scale = scale
    bpy.context.view_layer.update()
    try:
        bpy.context.view_layer.objects.active = arm
        arm.select_set(True)
        bpy.ops.object.mode_set(mode="EDIT")
        created = muscle_presets.create_preset_muscles(
            arm, preset_id="biceps", mirror_lr=False)
        edit_bones = arm_data.edit_bones
        for _spec, names in created:
            assert names, names
            for name in names:
                assert name.startswith(muscle.MUSCLE_PREFIX), name
                bone = edit_bones.get(name)
                assert bone is not None, name
                seg_len = math.sqrt(
                    (bone.tail[0] - bone.head[0]) ** 2
                    + (bone.tail[1] - bone.head[1]) ** 2
                    + (bone.tail[2] - bone.head[2]) ** 2)
                assert bone.head_radius >= 0.4 * seg_len - 1e-9, (
                    name, bone.head_radius, seg_len)
        bpy.ops.object.mode_set(mode="OBJECT")

        muscle_skinning.apply_muscle_skinning(obj, arm)
        report = muscle_bake.apply_muscle_bake(
            obj, arm, anatomical_taper=True, smooth_iterations=2)
        key_name, max_disp = _max_disp(
            obj, ("flexforge_biceps", "flexforge_biceps_l"))
        assert key_name is not None, report
        assert max_disp / 28.0 >= 0.03, (key_name, max_disp)
        return max_disp
    finally:
        _remove_scene(obj, mesh, arm, arm_data)


def test_cm_scale_bicep_displacement_proportional_to_bone_length():
    """A 28-unit upper arm must bulge in proportion, applied or not."""
    _bicep_cm_case((1.0, 1.0, 1.0))
    _bicep_cm_case((0.01, 0.01, 0.01))


def test_weight_falloff_eliminates_rim_step_cliff():
    """weight_falloff fades rim vertices out; the legacy path keeps them."""
    segment = {"muscle_biceps_01": ((0.0, 0.0, 0.0), (0.0, 0.0, 10.0))}
    coordinates = {0: (3.0, 0.0, 5.0), 1: (3.0, 0.0, 0.5)}
    weights = {0: {"muscle_biceps_01": 0.8},
               1: {"muscle_biceps_01": 0.001}}

    falloff = muscle_shape.compute_muscle_shape_deltas(
        coordinates, weights, segment, weight_falloff=True)
    belly = falloff["muscle_biceps_01"][0]
    rim = falloff["muscle_biceps_01"][1]
    belly_mag = max(abs(component) for component in belly)
    rim_mag = max(abs(component) for component in rim)
    assert rim_mag < 0.01 * belly_mag, (belly_mag, rim_mag)

    legacy = muscle_shape.compute_muscle_shape_deltas(
        coordinates, weights, segment, weight_falloff=False)
    legacy_rim = legacy["muscle_biceps_01"][1]
    legacy_rim_mag = max(abs(component) for component in legacy_rim)
    assert legacy_rim_mag > 0.0, legacy_rim
    assert legacy_rim_mag >= 0.5 * belly_mag, (belly_mag, legacy_rim_mag)


def test_elbow_joint_zero_pinch_and_deltoid_preserved():
    """No bicep delta on forearm-dominated vertices, deltoid still bulges."""
    arm, arm_data = _make_armature("ff_elbow_arm", _arm_only_bones())
    obj, mesh = _build_arm_mesh("ff_elbow_mesh", arm, 4.0, 70.0, 4.0,
                                _shoulder_arm_weights, "shoulder.L")
    try:
        bpy.context.view_layer.objects.active = arm
        arm.select_set(True)
        bpy.ops.object.mode_set(mode="EDIT")
        muscle_presets.create_preset_muscles(
            arm, preset_id="biceps", mirror_lr=False)
        muscle_presets.create_preset_muscles(
            arm, preset_id="deltoid", mirror_lr=False)
        bpy.ops.object.mode_set(mode="OBJECT")

        muscle_skinning.apply_muscle_skinning(obj, arm)
        muscle_bake.apply_muscle_bake(
            obj, arm, anatomical_taper=True, smooth_iterations=2)

        biceps_key, biceps_disp = _max_disp(
            obj, ("flexforge_biceps", "flexforge_biceps_l"))
        assert biceps_key is not None, biceps_key
        assert biceps_disp > 0.5, (biceps_key, biceps_disp)

        by_index = {group.index: group.name for group in obj.vertex_groups}
        blocks = obj.data.shape_keys.key_blocks
        block = blocks[biceps_key]
        basis = blocks[0].data
        for vertex in obj.data.vertices:
            forearm_weight = _skeletal_weight(vertex, by_index, "forearm.L")
            if forearm_weight < 0.75:
                continue
            delta = block.data[vertex.index].co
            base = basis[vertex.index].co
            magnitude = max(abs(delta.x - base.x), abs(delta.y - base.y),
                            abs(delta.z - base.z))
            assert magnitude <= 1e-6, (vertex.index, forearm_weight, magnitude)

        deltoid_key, deltoid_disp = _max_disp(
            obj, ("flexforge_deltoid", "flexforge_deltoid_l"))
        assert deltoid_key is not None, deltoid_key
        assert deltoid_disp > 0.3, (deltoid_key, deltoid_disp)
    finally:
        _remove_scene(obj, mesh, arm, arm_data)


def test_coincident_seam_vertices_stay_welded():
    """UV-seam copies at the same XYZ bake identical, non-divergent deltas."""
    arm, arm_data = _make_armature("ff_seam_arm", _arm_only_bones())
    obj, mesh, seam_pairs = _build_seam_mesh(
        "ff_seam_mesh", arm, _shoulder_arm_weights, "shoulder.L")
    try:
        bpy.context.view_layer.objects.active = arm
        arm.select_set(True)
        bpy.ops.object.mode_set(mode="EDIT")
        muscle_presets.create_preset_muscles(
            arm, preset_id="biceps", mirror_lr=False)
        bpy.ops.object.mode_set(mode="OBJECT")

        muscle_skinning.apply_muscle_skinning(obj, arm)
        muscle_bake.apply_muscle_bake(
            obj, arm, anatomical_taper=True, smooth_iterations=2)

        key_name, max_disp = _max_disp(
            obj, ("flexforge_biceps", "flexforge_biceps_l"))
        assert key_name is not None, key_name
        assert max_disp > 0.5, (key_name, max_disp)

        blocks = obj.data.shape_keys.key_blocks
        block = blocks[key_name]
        basis = blocks[0].data
        for twin, copy in seam_pairs:
            twin_delta = tuple(block.data[twin].co[i] - basis[twin].co[i]
                               for i in range(3))
            copy_delta = tuple(block.data[copy].co[i] - basis[copy].co[i]
                               for i in range(3))
            twin_mag = max(abs(c) for c in twin_delta)
            assert twin_mag > 0.1, (twin, twin_delta)
            difference = max(abs(twin_delta[i] - copy_delta[i])
                             for i in range(3))
            assert difference <= 1e-6, (twin, copy, twin_delta, copy_delta)
    finally:
        _remove_scene(obj, mesh, arm, arm_data)


def test_dense_mesh_with_inner_joint_cap_still_binds_outer_skin():
    """Dense Xbot-like mesh: the r=0.6 inner caps must not throttle the r=5.0 skin."""
    arm, arm_data = _make_armature("ff_dense_arm", _torso_bones(24.0))
    coords = []
    tags = []
    # Two inner joint-cap vertices hugging the bone axis at x = 18.0 + 5.0.
    for offset in (0.6, -0.6):
        coords.append((23.0, offset, 140.0))
        tags.append(23.0)
    # Forty outer skin ring vertices on the bicep belly: 5 rings x 8 corners,
    # radius 5.0, across x = 24..40.
    for index in range(5):
        x = 24.0 + index * 4.0
        for corner in range(8):
            angle = math.pi * 2.0 * corner / 8.0
            coords.append((x, 5.0 * math.cos(angle),
                           140.0 + 5.0 * math.sin(angle)))
            tags.append(x)
    for anchor in _TORSO_ANCHORS:
        coords.append(anchor)
        tags.append(-1.0)
    mesh = bpy.data.meshes.new("ff_dense_mesh")
    mesh.from_pydata(coords, [], [])
    obj = bpy.data.objects.new("ff_dense_mesh", mesh)
    _link(obj)
    groups = {}
    for vertex in mesh.vertices:
        x = tags[vertex.index]
        pairs = (("upper_arm.L", 1.0),)
        for bone_name, weight in pairs:
            group = groups.get(bone_name)
            if group is None:
                group = obj.vertex_groups.new(name=bone_name)
                groups[bone_name] = group
            group.add([vertex.index], weight, "REPLACE")
    modifier = obj.modifiers.new(name="Armature", type="ARMATURE")
    modifier.object = arm
    bpy.context.view_layer.update()
    try:
        bpy.context.view_layer.objects.active = arm
        arm.select_set(True)
        bpy.ops.object.mode_set(mode="EDIT")
        muscle_presets.create_preset_muscles(
            arm, preset_id="biceps", mirror_lr=False)
        bpy.ops.object.mode_set(mode="OBJECT")

        muscle_skinning.apply_muscle_skinning(obj, arm)
        report = muscle_bake.apply_muscle_bake(
            obj, arm, anatomical_taper=True, smooth_iterations=2)

        key_name, max_disp = _max_disp(
            obj, ("flexforge_biceps", "flexforge_biceps_l"))
        assert key_name is not None, report
        assert max_disp / 28.0 >= 0.03, (key_name, max_disp)
    finally:
        _remove_scene(obj, mesh, arm, arm_data)


def test_real_human_muscles_glb_cm_scale_if_present():
    """End-to-end on the real rigged human GLB, when the asset is present."""
    glb = (BASE.parent / "_VIDEO_STUDIO" / "antigravity_handoff"
           / "03_asset" / "human-muscles-rigged.glb")
    if not glb.is_file():
        return
    if _FAKE:
        return
    try:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.gltf(filepath=str(glb),
                                  bone_heuristic="TEMPERANCE")
        meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
        arms = [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]
        assert meshes and arms, (len(meshes), len(arms))
        mesh = meshes[0]
        arm = arms[0]

        # The imported cm-scale GLB keeps the mesh parented to the armature
        # with a 0.01 scale: mesh local coords and bone lengths share the
        # centimetre unit, so the pipeline runs on the raw import.
        assert all(abs(s - 0.01) < 1e-4 for s in arm.scale), tuple(arm.scale)
        assert mesh.parent == arm, mesh.parent
        height = max(vertex.co.z for vertex in mesh.data.vertices) \
            - min(vertex.co.z for vertex in mesh.data.vertices)
        assert 170.0 <= height <= 190.0, height

        run_full_body_pipeline(arm, [mesh], lod=0, max_shape_keys=200,
                               max_bones=200)

        upper = None
        for bone in arm.data.bones:
            if bone.name.split(":")[-1] == "RightArm":
                upper = bone
                break
        assert upper is not None, [b.name for b in arm.data.bones]
        right_arm_len = (upper.tail_local - upper.head_local).length
        assert right_arm_len > 0.0, right_arm_len

        blocks = getattr(getattr(mesh.data, "shape_keys", None),
                         "key_blocks", None)
        assert blocks, "No shape keys after the full body pipeline."
        biceps_key, biceps_disp = _max_disp(mesh, ("flexforge_biceps_r",))
        assert biceps_key is not None, list(blocks.keys())
        assert biceps_disp / right_arm_len >= 0.03, (biceps_disp,
                                                     right_arm_len)

        deltoid_key, deltoid_disp = _max_disp(mesh, ("flexforge_deltoid_r",))
        assert deltoid_key is not None, list(blocks.keys())
        assert deltoid_disp / right_arm_len >= 0.003, (deltoid_disp,
                                                       right_arm_len)

        by_index = {group.index: group.name for group in mesh.vertex_groups}
        block = blocks[biceps_key]
        basis = blocks[0].data
        for vertex in mesh.data.vertices:
            forearm_weight = _skeletal_weight(vertex, by_index,
                                              "RightForeArm")
            if forearm_weight < 0.75:
                continue
            delta = block.data[vertex.index].co
            base = basis[vertex.index].co
            magnitude = max(abs(delta.x - base.x), abs(delta.y - base.y),
                            abs(delta.z - base.z))
            assert magnitude <= 1e-6, (vertex.index, forearm_weight, magnitude)
    finally:
        bpy.ops.wm.read_factory_settings(use_empty=True)


def _main():
    tests = [
        test_resolve_unit_scale_variants,
        test_cm_scale_bicep_displacement_proportional_to_bone_length,
        test_weight_falloff_eliminates_rim_step_cliff,
        test_elbow_joint_zero_pinch_and_deltoid_preserved,
        test_coincident_seam_vertices_stay_welded,
        test_dense_mesh_with_inner_joint_cap_still_binds_outer_skin,
        test_real_human_muscles_glb_cm_scale_if_present,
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
