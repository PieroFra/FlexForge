# FlexForge - bake muscle weights into corrective shape keys.
# The pure delta math lives in muscle_shape and is re-exported here, so
# `muscle_bake.compute_muscle_shape_deltas` keeps working; this module owns the
# Blender pass that creates `Basis` + corrective keys and the operator.
# APIs used are present on Blender 4.2 and 5.3.

import bpy

from .armatura import armature_of_mesh
from .muscle import MUSCLE_PREFIX
from .muscle_anatomy import smooth_shape_deltas
from .muscle_skinning import (_armature_to_mesh_matrix, _matrix_point,
                              _mesh_diagonal, resolve_unit_scale)
from .muscle_drivers import (attach_pose_drivers, contraction_axis_for_muscle,
                             DEFAULT_MAX_ANGLE_RAD, STRETCH_TO_CONSTRAINT,
                             _driver_bone_pair)
from .muscle_shape import (BakeError, DEFAULT_BONE_RADIUS, DEFAULT_DISPLACEMENT,
                           MAX_DISPLACEMENT_RATIO, SHAPE_KEY_PREFIX,
                           _chain_endpoints, _segment_geometry, bone_radius,
                           compute_muscle_shape_deltas, joint_envelope,
                           shape_key_name_for_bone)
from .weights import (EPS, MAX_INFLUENCES_DEFAULT, limit_influences, read_weights, write_weights)

BASIS_KEY_NAME = "Basis"
# Insertion bones carrying these tokens are axial, not a crossing joint: their
# muscles keep the full amplitude (the spine bends as a whole, not at a hinge).
_TORSO_INSERTION_TOKENS = ("spine", "pelvis", "chest", "torso", "ribcage",
                           "thorax", "neck", "head")

def _hinge_insertion_bone(armature, obj, key_name, chain_head, chain_sq):
    """Insertion bone of a hinge-crossing muscle, or None.

    The distal attenuation applies only when the muscle crosses a joint:
    origin and insertion differ, the insertion is not an axial bone, and the
    chain does not start on the insertion itself (the deltoid caps on the
    upper arm, whose vertices carry full insertion weight)."""
    bones = getattr(getattr(armature, "data", None), "bones", None) or []
    origin, insertion = _driver_bone_pair(armature, bones, key_name)
    if not insertion or insertion == origin:
        return None
    if any(token in str(insertion).lower()
           for token in _TORSO_INSERTION_TOKENS):
        return None
    if "deltoid" in str(key_name).lower():
        return None
    insertion_bone = None
    for bone in bones:
        if str(getattr(bone, "name", "")) == str(insertion):
            insertion_bone = bone
            break
    if insertion_bone is None:
        return None
    ins_head = (getattr(insertion_bone, "head_local", None)
                or getattr(insertion_bone, "head", None))
    if ins_head is None:
        return None
    ins_head = tuple(ins_head)
    matrix, _scale = _armature_to_mesh_matrix(obj, armature)
    if matrix is not None:
        ins_head = _matrix_point(matrix, ins_head)
    chain_len = float(chain_sq) ** 0.5
    if chain_len <= 0.0:
        return None
    gap = sum((chain_head[i] - ins_head[i]) ** 2 for i in range(3)) ** 0.5
    if gap <= 0.15 * chain_len:
        return None
    return str(insertion)

def _non_muscle_ancestor(name, bone_parents):
    """First non-`muscle_*` parent of a helper bone, or None."""
    seen = set()
    current = bone_parents.get(name)
    while current is not None and str(current) not in seen:
        if not str(current).startswith(MUSCLE_PREFIX):
            return current
        seen.add(str(current))
        current = bone_parents.get(current)
    return None

def collapse_muscle_weights_to_parent(weights, bone_parents,
                                      max_influences=MAX_INFLUENCES_DEFAULT):
    """Strip `muscle_*` weights, falling back to the ancestor only when no skeletal weight exists."""
    collapsed = {}
    for vertex, groups in weights.items():
        skeletal = {}
        muscles = {}
        for name, weight in groups.items():
            if abs(weight) <= EPS:
                continue
            if str(name).startswith(MUSCLE_PREFIX):
                muscles[name] = muscles.get(name, 0.0) + weight
            else:
                skeletal[name] = skeletal.get(name, 0.0) + weight
        if skeletal:
            collapsed[vertex] = skeletal
            continue
        merged = {}
        for name, weight in muscles.items():
            target = _non_muscle_ancestor(name, bone_parents)
            if target is not None:
                merged[target] = merged.get(target, 0.0) + weight
        collapsed[vertex] = merged
    return limit_influences(collapsed, max_influences)

def _muscle_segments_of_armature(armature, obj=None, unit_scale=1.0):
    """Return ({bone: (head, tail)}, {bone: parent_name}, {bone: radius}).

    With `obj` the head/tail and the envelope are moved into the mesh space, so
    a rig scaled to centimetres and turned 90 degrees still maps its capsules.
    Under the metre-based default (scaled by `unit_scale`) the segment length
    is a firmer floor, standard bones keep their own envelope untouched.
    """
    segments = {}
    bone_parents = {}
    radii = {}
    matrix, scale = _armature_to_mesh_matrix(obj, armature)
    bones = getattr(getattr(armature, "data", None), "bones", None) or []
    for bone in bones:
        name = getattr(bone, "name", "")
        parent = getattr(bone, "parent", None)
        bone_parents[name] = getattr(parent, "name", None)
        if not str(name).startswith(MUSCLE_PREFIX):
            continue
        head = getattr(bone, "head_local", None) or getattr(bone, "head", None)
        tail = getattr(bone, "tail_local", None) or getattr(bone, "tail", None)
        if head is None or tail is None:
            raise BakeError("Bone '%s' has no rest head/tail." % name)
        if matrix is not None:
            head, tail = _matrix_point(matrix, head), _matrix_point(matrix, tail)
        segments[name] = (tuple(head), tuple(tail))
        # A tiny FBX envelope (e.g. 1 mm after transform_apply) would squash the
        # bulge cap to nothing: under the metre-based default the segment
        # length is a firmer floor, standard bones keep their own envelope.
        radius = bone_radius(bone) * scale
        if radius < DEFAULT_BONE_RADIUS * unit_scale:
            span = sum((tuple(tail)[i] - tuple(head)[i]) ** 2
                       for i in range(3)) ** 0.5
            radius = max(radius, 0.5 * span)
        radii[name] = radius
    return segments, bone_parents, radii

def apply_one_hot_values(created_keys):
    """Zero every baked key but the active one: one muscle at a time.

    Blender makes the last key active: it gets 1.0, the others stay at 0.0.
    """
    if not created_keys:
        return 0
    for key in created_keys:
        key.value = 0.0
    created_keys[-1].value = 1.0
    return len(created_keys)

def _weld_coincident_deltas(bucket, coordinates, diagonal):
    """Average the deltas of vertices sharing the same XYZ coordinate.

    glTF/FBX meshes split UV/normal seams into several vertex indices at the
    exact same location; smoothing over mesh edges alone lets those copies
    diverge and tear zigzag cracks on the surface. The tolerance is
    scale-invariant relative to the mesh diagonal.
    """
    tol = max(1e-6, float(diagonal) * 1e-6)
    groups = {}
    for vertex, co in coordinates.items():
        quantized = (round(co[0] / tol), round(co[1] / tol), round(co[2] / tol))
        groups.setdefault(quantized, []).append(vertex)
    for group in groups.values():
        if len(group) < 2 or not any(vertex in bucket for vertex in group):
            continue
        avg = tuple(sum(bucket.get(vertex, (0.0, 0.0, 0.0))[i]
                        for vertex in group) / len(group)
                    for i in range(3))
        if sum(c * c for c in avg) > 1e-12:
            for vertex in group:
                bucket[vertex] = avg
        else:
            for vertex in group:
                bucket.pop(vertex, None)

def apply_muscle_bake(obj, armature=None, displacement=DEFAULT_DISPLACEMENT,
                      strip_muscle_weights=True,
                      max_influences=MAX_INFLUENCES_DEFAULT,
                      max_displacement_ratio=MAX_DISPLACEMENT_RATIO,
                      drive_by_pose=False,
                      anatomical_taper=False,
                      directional_bias=False,
                      smooth_iterations=0, bake_weights=None, engine_safe=False):
    """Create `Basis` + one corrective key per muscle on the active mesh.

    The segments of a muscle share its key, which is one-hot: 1.0 on the last
    baked muscle, 0.0 on the others. With `strip_muscle_weights` the helper
    weights go on the parent bone and the `muscle_*` groups are removed.
    `max_displacement_ratio` is the share of the bone envelope the push may
    reach. With `drive_by_pose` every corrective key also gets a pose driver.
    With `anatomical_taper` the push follows a fusiform curve, zero at the
    tendons and one at the belly of the muscle. With `directional_bias` the push
    follows the anatomical side of the muscle family, and with
    `smooth_iterations` above zero the deltas are Laplacian-smoothed over the
    mesh edges before the keys are created. With `engine_safe` the pose drivers
    stay simple linear expressions where the family allows it.
    Return {shape_keys, vertices_displaced, stripped_muscles, drivers_added}.
    """
    if getattr(obj, "type", None) != "MESH":
        raise BakeError("The active object is not a mesh.")
    if (getattr(obj, "library", None) is not None
            or getattr(getattr(obj, "data", None), "library", None) is not None):
        raise BakeError(
            "Cannot bake shape keys on library-linked mesh '%s': make it local first."
            % getattr(obj, "name", "mesh")
        )
    if armature is None:
        armature = armature_of_mesh(obj)
    if armature is None or getattr(armature, "type", None) != "ARMATURE":
        raise BakeError("An armature is required: add an Armature modifier or pass one.")
    segments, bone_parents, _raw_radii = _muscle_segments_of_armature(armature, obj)
    if not segments:
        raise BakeError("No 'muscle_' bones found in the armature.")
    skeletal_weights = read_weights(obj)
    weights = bake_weights if bake_weights is not None else skeletal_weights
    coordinates = {vertex.index: (vertex.co[0], vertex.co[1], vertex.co[2])
                   for vertex in obj.data.vertices}
    diagonal = _mesh_diagonal(list(coordinates.values()))
    unit_scale = resolve_unit_scale(obj, segments, diagonal)
    segments, bone_parents, radii = _muscle_segments_of_armature(
        armature, obj, unit_scale=unit_scale)
    # The displacement is authored in metres: bring it into the mesh unit so
    # a centimetre rig bulges with the same proportion of the limb.
    effective_displacement = float(displacement) * unit_scale
    deltas = compute_muscle_shape_deltas(
        coordinates, weights, segments, effective_displacement, radii,
        max_displacement_ratio,
        anatomical_taper=anatomical_taper,
        directional_bias=directional_bias,
        weight_falloff=bool(anatomical_taper),
        joint_margin=(0.15 if anatomical_taper else 0.0))
    shape_keys = getattr(obj.data, "shape_keys", None)
    if shape_keys is None or BASIS_KEY_NAME not in getattr(
            shape_keys, "key_blocks", {}):
        obj.shape_key_add(name=BASIS_KEY_NAME, from_mix=False)
    shapes = {}
    for bone_name in sorted(deltas):
        bucket = shapes.setdefault(shape_key_name_for_bone(bone_name), {})
        for vertex, delta in deltas[bone_name].items():
            accumulated = bucket.get(vertex, (0.0, 0.0, 0.0))
            bucket[vertex] = tuple(accumulated[i] + delta[i] for i in range(3))
    if smooth_iterations > 0:
        edges = [(edge.vertices[0], edge.vertices[1])
                 for edge in getattr(obj.data, "edges", [])]
        for key_name in shapes:
            shapes[key_name] = smooth_shape_deltas(shapes[key_name], edges,
                                                   iterations=smooth_iterations)
    if anatomical_taper:
        # Laplacian smoothing must not bleed deltas into the joint zones, and
        # hinge-crossing muscles must not push on insertion-weighted skin.
        chain_geometry = _segment_geometry(segments, radii)
        chain_bones = {}
        for bone_name in sorted(deltas):
            chain_bones.setdefault(
                shape_key_name_for_bone(bone_name), []).append(bone_name)
        guards = {}
        for key_name, chain in chain_bones.items():
            chain_head, chain_axis, chain_sq = _chain_endpoints(
                chain, chain_geometry)
            insertion = _hinge_insertion_bone(
                armature, obj, key_name, chain_head, chain_sq)
            guards[key_name] = (chain_head, chain_axis, chain_sq, insertion)
        for key_name in sorted(shapes):
            chain_head, chain_axis, chain_sq, insertion = guards[key_name]
            bucket = shapes[key_name]
            if smooth_iterations > 0:
                for vertex, delta in bucket.items():
                    envelope = joint_envelope(coordinates[vertex], chain_head,
                                              chain_axis, chain_sq,
                                              joint_margin=0.15)
                    bucket[vertex] = tuple(
                        delta[i] * envelope for i in range(3))
            kept = {}
            for vertex, delta in bucket.items():
                if insertion is not None:
                    ins_w = float(skeletal_weights.get(vertex, {}).get(
                        insertion, 0.0))
                    scale_ins = max(0.0, 1.0 - 2.0 * max(0.0, ins_w - 0.25))
                    delta = tuple(delta[i] * scale_ins for i in range(3))
                magnitude = sum(c * c for c in delta) ** 0.5
                if magnitude > 1e-6:
                    kept[vertex] = delta
            shapes[key_name] = kept
    # Weld seam copies before any pruning or key write so a delta dropped by
    # the 1e-6 pruning cannot be averaged back in.
    for key_name in shapes:
        _weld_coincident_deltas(shapes[key_name], coordinates, diagonal)
    displaced = set()
    created = []
    for key_name in sorted(shapes):
        key_blocks = getattr(getattr(obj.data, "shape_keys", None), "key_blocks", None)
        if key_blocks and key_name in key_blocks:
            existing = key_blocks[key_name]
            try:
                existing.driver_remove("value")
            except Exception:
                pass
            obj.shape_key_remove(existing)
        key = obj.shape_key_add(name=key_name, from_mix=False)
        created.append(key)
        for vertex, delta in shapes[key_name].items():
            base = coordinates[vertex]
            key.data[vertex].co = tuple(base[i] + delta[i] for i in range(3))
            displaced.add(vertex)
    apply_one_hot_values(created)
    drivers_added = 0
    if drive_by_pose:
        drivers_added = attach_pose_drivers(obj, armature, engine_safe=engine_safe)
    stripped = 0
    if strip_muscle_weights:
        collapsed = collapse_muscle_weights_to_parent(skeletal_weights,
                                                      bone_parents,
                                                      max_influences)
        write_weights(obj, collapsed)
        for group in list(obj.vertex_groups):
            if str(group.name).startswith(MUSCLE_PREFIX):
                obj.vertex_groups.remove(group)
                stripped += 1
    return {"shape_keys": len(created), "vertices_displaced": len(displaced),
            "stripped_muscles": stripped, "drivers_added": drivers_added}

def bake_message(report):
    """Bake summary line, in English and unambiguous."""
    return ("FlexForge - bake: shape_keys=%d vertices_displaced=%d stripped_muscles=%d"
            % (report["shape_keys"], report["vertices_displaced"], report["stripped_muscles"]))

class FLEXFORGE_OT_bake_shape_keys(bpy.types.Operator):
    """Bake the muscle helpers into corrective shape keys."""

    bl_idname = "flexforge.bake_shape_keys"
    bl_label = "Bake shape keys"
    bl_description = ("Create Basis + corrective shape keys from the muscle_* bones and optionally move their weights to the parent bone")
    bl_options = {"REGISTER", "UNDO"}

    displacement: bpy.props.FloatProperty(name="Displacement", default=DEFAULT_DISPLACEMENT, min=0.001, max=5.0)
    strip_muscle_weights: bpy.props.BoolProperty(name="Strip muscle weights", default=True)
    max_influences: bpy.props.IntProperty(name="Max influences", default=MAX_INFLUENCES_DEFAULT, min=1, max=8)
    max_displacement_ratio: bpy.props.FloatProperty(name="Max displacement ratio", default=MAX_DISPLACEMENT_RATIO, min=0.01, max=1.0)
    drive_by_pose: bpy.props.BoolProperty(name="Drive by pose", default=False)
    anatomical_taper: bpy.props.BoolProperty(name="Anatomical taper", default=False)
    directional_bias: bpy.props.BoolProperty(name="Directional bias", default=False)
    smooth_iterations: bpy.props.IntProperty(name="Smooth iterations", default=0, min=0, max=5)
    engine_safe: bpy.props.BoolProperty(name="Engine-safe drivers", default=False)

    def execute(self, context):
        obj = context.view_layer.objects.active
        if obj is None or obj.type != "MESH":
            self.report({"ERROR"}, "An active mesh is required: select the object and try again.")
            return {"CANCELLED"}
        displacement = getattr(self, "displacement", DEFAULT_DISPLACEMENT)
        if not isinstance(displacement, (int, float)) or displacement <= 0.0:
            displacement = DEFAULT_DISPLACEMENT
        max_influences = getattr(self, "max_influences", MAX_INFLUENCES_DEFAULT)
        if not isinstance(max_influences, int) or max_influences < 1:
            max_influences = MAX_INFLUENCES_DEFAULT
        strip = bool(getattr(self, "strip_muscle_weights", True))
        max_displacement_ratio = getattr(self, "max_displacement_ratio",
                                         MAX_DISPLACEMENT_RATIO)
        if (not isinstance(max_displacement_ratio, (int, float))
                or max_displacement_ratio <= 0.0):
            max_displacement_ratio = MAX_DISPLACEMENT_RATIO
        try:
            report = apply_muscle_bake(obj, displacement=displacement,
                                       strip_muscle_weights=strip,
                                       max_influences=max_influences,
                                       max_displacement_ratio=max_displacement_ratio,
                                       drive_by_pose=bool(getattr(self, "drive_by_pose", False)),
                                       anatomical_taper=bool(getattr(self, "anatomical_taper", False)),
                                       directional_bias=bool(getattr(self, "directional_bias", False)),
                                       smooth_iterations=int(getattr(self, "smooth_iterations", 0)),
                                       engine_safe=bool(getattr(self, "engine_safe", False)))
        except BakeError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        message = bake_message(report)
        print(message)
        self.report({"INFO"}, message)
        return {"FINISHED"}
