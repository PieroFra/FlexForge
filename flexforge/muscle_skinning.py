# FlexForge — capsule auto-skinning of the muscle helpers.
# The pure capsule math lives in `.muscle_capsule` and is re-imported here so
# the operator and existing callers keep the same names; this module keeps the
# bpy side: bone collection, group creation and the operator.

import bpy

from .armatura import armature_of_mesh
from .muscle import MUSCLE_PREFIX
from .muscle_anatomy import ANATOMY_DIRECTIONS, muscle_family_from_bone
from .muscle_shape import shape_key_name_for_bone
from .muscle_side import (
    is_torso_bone,
    passes_side,
    passes_side_planes,
    side_direction,
    unit_vector,
)
from .muscle_capsule import (
    DEFAULT_BONE_RADIUS,
    DEFAULT_INTENSITY,
    DEFAULT_RADIUS,
    FOOT_EXCLUDE_TOKENS,
    SkinningError,
    _capsule_radius,
    _capsule_side,
    _chain_length,
    _distance,
    _excluded_vertices,
    _mask_vertices,
    _preserve_skeletal,
    _segment_of,
    bone_radius,
    capsule_weight,
    compute_muscle_weights,
    is_excluded_bone,
    segment_distance,
)
from .weights import (
    EPS,
    MAX_INFLUENCES_DEFAULT,
    MAX_INFLUENCES_MIN,
    WeightsError,
    read_weights,
    write_weights,
)

def _bone_segment(bone):
    """Local head/tail of a bone, falling back on the global head/tail."""
    head = getattr(bone, "head_local", None) or getattr(bone, "head", None)
    tail = getattr(bone, "tail_local", None) or getattr(bone, "tail", None)
    return tuple(head), tuple(tail)

def _armature_to_mesh_matrix(obj, armature):
    """Armature local space to mesh local space, with its uniform scale.

    A rig carrying `scale=(0.01,) * 3` and a 90 degree rotation (any FBX/GLB
    import) lives in a different space than the mesh: bone head/tail and the
    capsule radius must travel through this matrix. Returns `(None, 1.0)` when
    the objects have no world matrix, so the fake objects keep working.
    """
    world = getattr(armature, "matrix_world", None)
    mesh_world = getattr(obj, "matrix_world", None) if obj is not None else None
    if world is None or mesh_world is None:
        return None, 1.0
    matrix = mesh_world.inverted() @ world
    return matrix, max(abs(value) for value in matrix.to_scale()) or 1.0

def _matrix_point(matrix, point):
    """Apply a 4x4 matrix to a point; mathutils is imported on demand."""
    from mathutils import Vector
    return tuple(matrix @ Vector(tuple(point)))

def _mesh_unit_scale(obj):
    """Mesh-local units per metre: `1 / world scale`, or 1.0 without a matrix.

    The default capsule radii are authored in metres, while a GLB/FBX import in
    centimetres keeps its coordinates 100x larger and carries `scale=0.01`: a
    0.1 m default then reads as 1 mm on the centimetre mesh and binds nothing.
    This factor brings the metre-based defaults into the mesh-local unit. A
    metre rig (the usual case, and every fake object without a world matrix)
    returns 1.0, so its result is unchanged.
    """
    world = getattr(obj, "matrix_world", None)
    if world is None:
        return 1.0
    scale = max(abs(value) for value in world.to_scale()) or 1.0
    return 1.0 / scale

def resolve_unit_scale(obj, segments, diagonal=0.0):
    """Mesh-local unit scale of `obj`, with a span heuristic as fallback.

    The world matrix is authoritative when the mesh is scaled. When the matrix
    reads 1.0 (e.g. a centimetre rig baked into its coordinates by
    `transform_apply`), long helper chains on an oversized mesh mean the local
    unit is not the metre the defaults are authored in. Malformed segment
    entries are skipped. Returns 1.0 on every metre-scale rig.
    """
    world_scale = _mesh_unit_scale(obj)
    if abs(world_scale - 1.0) > 1e-3:
        return world_scale
    spans = []
    for value in dict(segments).values():
        try:
            head, tail = _segment_of(value)
            spans.append(_distance(head, tail))
        except (TypeError, IndexError, ValueError):
            continue
    if diagonal > 15.0 and spans:
        sorted_spans = sorted(spans)
        median_span = sorted_spans[len(sorted_spans) // 2]
        if median_span > 2.0:
            return max(1.0, median_span / 0.15)
    return 1.0

def _reported_bone_radius(bone):
    """True when the rest bone carries an explicit envelope radius."""
    return any(
        isinstance(getattr(bone, key, None), (int, float))
        and getattr(bone, key) > 0.0
        for key in ("head_radius", "tail_radius")
    )

def _parent_owner(bone):
    """Nearest non-muscle ancestor of a helper (its origin bone), or ''."""
    parent = getattr(bone, "parent", None)
    while parent is not None:
        name = str(getattr(parent, "name", ""))
        if not name.startswith(MUSCLE_PREFIX):
            return name
        parent = getattr(parent, "parent", None)
    return ""

def _owner_bones(bone, bones):
    """Non-muscle origin (parent) and insertion (nearest head to the tail)."""
    origin = _parent_owner(bone)
    owners = [origin] if origin else []
    tail = _bone_segment(bone)[1]
    others = [other for other in bones if not str(
        other.name).startswith(MUSCLE_PREFIX) and str(other.name) not in owners]
    if others:
        nearest = min(others, key=lambda item: _distance(_bone_segment(item)[0], tail))
        owners.append(str(nearest.name))
    return owners

def _mesh_diagonal(coordinates):
    """Bounding-box diagonal of the local vertex cloud, 0.0 when degenerate."""
    if not coordinates:
        return 0.0
    spans = [max(point[axis] for point in coordinates)
             - min(point[axis] for point in coordinates) for axis in range(3)]
    return sum(span * span for span in spans) ** 0.5

def _attach_torso_side_planes(segments, torso_names, existing_weights,
                              coordinates, bone_masks):
    """Give the torso helper chains explicit half-space side planes.

    Torso helpers are grouped by their shape-key name (a chain of spine
    segments shares one group). A chain gets its lateral plane through the
    chain head; when the anatomy direction of the family splits the chain's
    masked vertices into a front and a back half-space, that plane is added
    too, so opposite-side helpers never claim the same vertices.
    """
    groups = {}
    for name in torso_names:
        groups.setdefault(shape_key_name_for_bone(name), []).append(name)
    for key_name in sorted(groups):
        seg_names = sorted(groups[key_name])
        chain_head = segments[seg_names[0]]["head_local"]
        chain_tail = segments[seg_names[-1]]["tail_local"]
        dx = chain_tail[0] - chain_head[0]
        dz = chain_tail[2] - chain_head[2]
        lateral = unit_vector((dx, 0.0, dz)) or side_direction(chain_head, chain_tail)
        planes = [(chain_head, lateral)] if lateral is not None else []
        family = muscle_family_from_bone(key_name)
        if family in ANATOMY_DIRECTIONS:
            anat = ANATOMY_DIRECTIONS[family]
            chain_mask = set()
            for sname in seg_names:
                chain_mask.update(
                    _mask_vertices(existing_weights, set(bone_masks.get(sname, ())))
                )
            check_coords = [coordinates[i] for i in chain_mask] if chain_mask \
                else coordinates
            has_front = any(
                sum((p[k] - chain_head[k]) * anat[k] for k in range(3)) > 1e-4
                for p in check_coords
            )
            has_back = any(
                sum((p[k] - chain_head[k]) * anat[k] for k in range(3)) < -1e-4
                for p in check_coords
            )
            if has_front and has_back:
                planes.append((chain_head, anat))
        for sname in seg_names:
            segments[sname]["side_planes"] = planes

def apply_muscle_skinning(obj, armature=None, radius=DEFAULT_RADIUS,
                          intensity=DEFAULT_INTENSITY,
                          max_influences=MAX_INFLUENCES_DEFAULT,
                          preserve_skeletal=True,
                          include_bake_weights=False):
    """Create the missing `muscle_*` groups, skin the mesh and write weights.

    `radius` and `intensity` are the operator values: `radius` is expressed in
    metres (the 0.15 m default) and, like the metre-based default bone envelope,
    is converted into the mesh-local unit through the mesh world scale, so a
    rig imported in centimetres (object scale 0.01) binds the same vertices as
    the same rig in metres. A rest bone that reports its own `head_radius`/
    `tail_radius` keeps them, converted from armature-local to mesh-local by the
    armature-to-mesh matrix.
    """
    if obj is None or getattr(obj, "type", None) != "MESH":
        raise SkinningError("An active mesh is required: select it first.")
    if (getattr(obj, "library", None) is not None
            or getattr(getattr(obj, "data", None), "library", None) is not None):
        raise SkinningError(
            "Cannot bind muscles on library-linked mesh '%s': make it local first."
            % getattr(obj, "name", "mesh")
        )
    if radius <= 0.0:
        raise SkinningError("The capsule radius must be greater than zero.")
    if armature is None:
        armature = armature_of_mesh(obj)
    if armature is None or getattr(armature, "type", None) != "ARMATURE":
        raise SkinningError("An armature is required: add an Armature modifier.")

    matrix, scale = _armature_to_mesh_matrix(obj, armature)
    bones = list(armature.data.bones)
    segments = {}
    bone_masks = {}
    torso_names = []
    for bone in bones:
        if bone.use_deform and bone.name.startswith(MUSCLE_PREFIX):
            head, tail = _bone_segment(bone)
            if matrix is not None:
                head, tail = _matrix_point(matrix, head), _matrix_point(matrix, tail)
            envelope = bone_radius(bone) * scale if _reported_bone_radius(bone) else 0.0
            # Raw envelope here: the default-radius floor is applied only after
            # the unit scale is resolved, so a scale=(1, 1, 1) centimetre rig
            # is never clamped down to a metre-sized 0.1.
            segment = {"head_local": head, "tail_local": tail,
                       "radius": envelope}
            if is_torso_bone(_parent_owner(bone)):
                segment["side_filter"] = True
                torso_names.append(bone.name)
            segments[bone.name] = segment
            bone_masks[bone.name] = _owner_bones(bone, bones)
    if not segments:
        raise SkinningError(
            "No deforming '%s*' helper bones on the armature." % MUSCLE_PREFIX
        )

    present = {group.name for group in obj.vertex_groups}
    for name in sorted(set(segments) - present):
        obj.vertex_groups.new(name=name)

    coordinates = [tuple(vertex.co) for vertex in obj.data.vertices]
    diagonal = _mesh_diagonal(coordinates)
    unit_scale = resolve_unit_scale(obj, segments, diagonal)
    for name in segments:
        # A default envelope reported by an importer (0.1 on a rig whose local
        # unit is the centimetre) is 1 mm of real skin: the capsule is never
        # thinner than the metre-based default expressed in the mesh unit, so
        # a centimetre rig reaches the skin while a metre rig keeps the same
        # 0.1 (`max(0.1, 0.1)`).
        segments[name]["radius"] = max(segments[name]["radius"],
                                       DEFAULT_BONE_RADIUS * unit_scale)
    existing = read_weights(obj)
    _attach_torso_side_planes(segments, torso_names, existing, coordinates,
                              bone_masks)
    report = compute_muscle_weights(
        existing, coordinates, segments, radius, intensity,
        max_influences, bone_masks, FOOT_EXCLUDE_TOKENS,
        diagonal, unit_scale, preserve_skeletal=preserve_skeletal,
    )
    write_weights(obj, report["weights"])
    if include_bake_weights:
        if not preserve_skeletal:
            report["bake_weights"] = report["weights"]
        else:
            bake_report = compute_muscle_weights(
                existing, coordinates, segments, radius, intensity,
                max_influences, bone_masks, FOOT_EXCLUDE_TOKENS,
                diagonal, unit_scale, preserve_skeletal=False,
            )
            report["bake_weights"] = bake_report["weights"]
    return report

def skinning_message(report):
    """Muscle skinning summary line, in English and unambiguous."""
    return (
        "FlexForge - skinning: vertices=%d vertices_bound=%d muscles_bound=%d"
        % (report["vertices"], report["vertices_bound"], report["muscles_bound"])
    )

class FLEXFORGE_OT_bind_muscles(bpy.types.Operator):
    """Skin the active mesh on the muscle helper capsules."""

    bl_idname = "flexforge.bind_muscles"
    bl_label = "Bind muscles"
    bl_description = (
        "Bind the deforming muscle_* helper bones to the active mesh with a "
        "volumetric capsule falloff and print the report to the console"
    )
    bl_options = {"REGISTER", "UNDO"}

    radius: bpy.props.FloatProperty(name="Radius", default=DEFAULT_RADIUS,
                                    min=0.001, max=10.0)
    intensity: bpy.props.FloatProperty(name="Intensity", default=DEFAULT_INTENSITY,
                                       min=0.0, max=1.0)
    max_influences: bpy.props.IntProperty(name="Max influences",
                                          default=MAX_INFLUENCES_DEFAULT,
                                          min=MAX_INFLUENCES_MIN, max=8)

    def execute(self, context):
        obj = context.view_layer.objects.active
        if obj is None or obj.type != "MESH":
            self.report(
                {"ERROR"},
                "An active mesh is required: select the object and try again.",
            )
            return {"CANCELLED"}

        radius = getattr(self, "radius", DEFAULT_RADIUS)
        if not isinstance(radius, (int, float)) or radius <= 0.0:
            radius = DEFAULT_RADIUS
        intensity = getattr(self, "intensity", DEFAULT_INTENSITY)
        if not isinstance(intensity, (int, float)) or intensity < 0.0:
            intensity = DEFAULT_INTENSITY
        max_influences = getattr(self, "max_influences", None)
        if not isinstance(max_influences, int) or max_influences < MAX_INFLUENCES_MIN:
            max_influences = MAX_INFLUENCES_DEFAULT

        try:
            report = apply_muscle_skinning(
                obj, radius=radius, intensity=intensity,
                max_influences=max_influences,
            )
        except (SkinningError, WeightsError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

        message = skinning_message(report)
        print(message)
        self.report({"INFO"}, message)
        return {"FINISHED"}
