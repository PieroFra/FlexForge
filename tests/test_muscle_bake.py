# Deterministic headless test of the FlexForge muscle bake.
# The pure functions run on plain dicts, the Blender pass runs on fake objects
# shaped like Mesh/VertexGroup; one test builds real shape keys inside Blender.

import math
import sys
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

from flexforge import muscle_bake, muscle_shape  # noqa: E402


class _FakeGroupElement:
    """Minimal element of `MeshVertex.groups`."""

    def __init__(self, group, weight):
        self.group = group
        self.weight = weight


class _FakeGroup:
    """Fake VertexGroup that writes into the mesh weight map."""

    def __init__(self, mesh, name, index):
        self._mesh = mesh
        self.name = name
        self.index = index

    def add(self, indices, weight, mode="REPLACE"):
        for index in indices:
            self._mesh.weights.setdefault(index, {})[self.index] = weight

    def remove(self, indices):
        for index in indices:
            self._mesh.weights.setdefault(index, {}).pop(self.index, None)


class _FakeGroups(list):
    """Fake vertex group collection with the real `remove(group)` call."""

    def remove(self, group):
        for index, item in enumerate(self):
            if item is group or item.name == getattr(group, "name", None):
                del self[index]
                return
        raise ValueError("vertex group not found: %r" % (group,))


class _FakeVertex:
    """Fake vertex with coordinates and groups read from the fake mesh."""

    def __init__(self, mesh, index, coordinates):
        self._mesh = mesh
        self.index = index
        self.co = coordinates

    @property
    def groups(self):
        present = self._mesh.weights.get(self.index, {})
        return [
            _FakeGroupElement(index, weight)
            for index, weight in sorted(present.items())
        ]


class _FakeShapeKey:
    """Fake shape key block: one `.data[i].co` per vertex, plus its `value`."""

    def __init__(self, name, coordinates):
        self.name = name
        self.value = 0.0
        self.slider_max = 1.0
        self.id_properties = {}
        self.drivers = []
        self.drivers_removed = []
        self.data = [
            types.SimpleNamespace(co=tuple(coordinates[i]))
            for i in range(len(coordinates))
        ]

    def __contains__(self, key):
        return key in self.id_properties

    def __getitem__(self, key):
        return self.id_properties[key]

    def __setitem__(self, key, value):
        self.id_properties[key] = value

    def get(self, key, default=None):
        return self.id_properties.get(key, default)

    def id_properties_ui(self, name):
        return _FakeIdPropertiesUI(self.id_properties, name)

    def driver_remove(self, path):
        self.drivers_removed.append(path)
        self.drivers = []

    def driver_add(self, path):
        fcurve = _FakeFCurve(path)
        self.drivers.append(fcurve)
        return fcurve


class _FakeIdPropertiesUI:
    """Fake result of `id_properties_ui(name)` with the real `update()`."""

    def __init__(self, properties, name):
        self._properties = properties
        self._name = name

    def update(self, **settings):
        self._properties.setdefault("__ui__%s" % self._name, {}).update(settings)
        return dict(settings)


class _FakeDriverTarget:
    """One target slot of a driver variable."""

    def __init__(self):
        self.id = None
        self.id_type = "OBJECT"
        self.bone_target = ""
        self.data_path = ""


class _FakeDriverVariable:
    """Driver variable with the two ROTATION_DIFF target slots."""

    def __init__(self):
        self.name = ""
        self.type = ""
        self.targets = [_FakeDriverTarget(), _FakeDriverTarget()]


class _FakeDriverVariables(list):
    """`driver.variables` with the real `new()` call."""

    def new(self):
        variable = _FakeDriverVariable()
        self.append(variable)
        return variable


class _FakeDriver:
    """Fake driver: type, expression and variables."""

    def __init__(self):
        self.type = ""
        self.expression = ""
        self.variables = _FakeDriverVariables()


class _FakeFCurve:
    """Fake fcurve returned by `key_block.driver_add(path)`."""

    def __init__(self, data_path):
        self.data_path = data_path
        self.driver = _FakeDriver()


class _FakeObject:
    """Fake mesh object with indexed vertices, groups and shape keys."""

    def __init__(self, weights_per_vertex, coordinates=None):
        self.type = "MESH"
        self.modifiers = []
        self.parent = None
        self.id_properties = {}
        self.shape_keys_created = []
        names = []
        for weight_groups in weights_per_vertex.values():
            for name in weight_groups:
                if name not in names:
                    names.append(name)
        self.vertex_groups = _FakeGroups()
        for index, name in enumerate(names):
            self.vertex_groups.append(_FakeGroup(self, name, index))
        indices = {group.name: group.index for group in self.vertex_groups}
        count = len(weights_per_vertex)
        self.weights = {index: {} for index in range(count)}
        for vertex, weight_groups in weights_per_vertex.items():
            self.weights[vertex] = {
                indices[name]: weight
                for name, weight in weight_groups.items()
                if weight != 0.0
            }
        if coordinates is None:
            coordinates = [(0.0, 0.0, 0.0) for _ in range(count)]
        self.data = types.SimpleNamespace(
            vertices=[
                _FakeVertex(self, index, coordinates[index])
                for index in range(count)
            ]
        )

    def weights_by_name(self, vertex):
        names = {group.index: group.name for group in self.vertex_groups}
        return {
            names[index]: weight
            for index, weight in self.weights.get(vertex, {}).items()
        }

    def __contains__(self, key):
        return key in self.id_properties

    def __getitem__(self, key):
        return self.id_properties[key]

    def __setitem__(self, key, value):
        self.id_properties[key] = value

    def get(self, key, default=None):
        return self.id_properties.get(key, default)

    def id_properties_ui(self, name):
        return _FakeIdPropertiesUI(self.id_properties, name)

    def shape_key_add(self, name="Key", from_mix=False):
        coordinates = [tuple(vertex.co) for vertex in self.data.vertices]
        key = _FakeShapeKey(name, coordinates)
        self.shape_keys_created.append(key)
        return key


class _FakeQuaternion:
    """Quaternion with the subset used by the rest-angle math."""

    def __init__(self, w=1.0, x=0.0, y=0.0, z=0.0):
        self.w = w
        self.x = x
        self.y = y
        self.z = z

    def _multiply(self, other):
        w1, x1, y1, z1 = self.w, self.x, self.y, self.z
        w2, x2, y2, z2 = other.w, other.x, other.y, other.z
        return _FakeQuaternion(
            w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
            w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
            w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
            w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
        )

    def rotation_difference(self, other):
        conjugate = _FakeQuaternion(self.w, -self.x, -self.y, -self.z)
        return conjugate._multiply(other)

    @property
    def angle(self):
        return 2.0 * math.acos(min(1.0, abs(self.w)))


class _FakeMatrix:
    """Rest matrix fake: only `to_quaternion()` is used by the driver pass."""

    def __init__(self, quaternion=None):
        self._quaternion = quaternion or _FakeQuaternion()

    def to_quaternion(self):
        return self._quaternion


class _FakeBone:
    """Fake rest bone with head/tail, parent and rest matrix."""

    def __init__(self, name, head, tail, parent=None, matrix_local=None):
        self.name = name
        self.head_local = head
        self.tail_local = tail
        self.parent = parent
        self.matrix_local = matrix_local or _FakeMatrix()


class _FakeArmature:
    """Fake armature object with a rest bone list and optional pose bones."""

    def __init__(self, bones, pose_bones=None):
        self.type = "ARMATURE"
        self.data = types.SimpleNamespace(bones=bones)
        self.pose = types.SimpleNamespace(bones=list(pose_bones or []))


class _FakeContext:
    """Minimal context with the only active object used by the operator."""

    def __init__(self, obj):
        self.view_layer = types.SimpleNamespace(
            objects=types.SimpleNamespace(active=obj)
        )


def _muscle_armature():
    parent = _FakeBone("upper_arm.L", (0.0, 0.0, 0.0), (0.0, 1.0, 0.0))
    muscle = _FakeBone(
        "muscle_biceps_01", (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), parent
    )
    return _FakeArmature([parent, muscle])


def test_shape_key_name_for_bone():
    assert (
        muscle_bake.shape_key_name_for_bone("muscle_biceps_01")
        == "flexforge_biceps"
    )
    assert (
        muscle_bake.shape_key_name_for_bone("muscle_quad_12")
        == "flexforge_quad"
    )
    # A name without the helper prefix keeps the same deterministic rule.
    assert muscle_bake.shape_key_name_for_bone("biceps") == "flexforge_biceps"
    assert muscle_bake.SHAPE_KEY_PREFIX == "flexforge_"


def test_shape_key_name_errors():
    error = None
    try:
        muscle_bake.shape_key_name_for_bone("muscle_")
    except muscle_bake.BakeError as exception:
        error = exception
    assert error is not None, "expected BakeError with an empty name"
    assert "shape key name" in str(error), str(error)


def test_compute_deltas_radial():
    coordinates = {0: (0.2, 0.5, 0.0), 1: (0.0, -0.5, 0.0)}
    weights = {0: {"muscle_biceps_01": 0.5}, 1: {"muscle_biceps_01": 1.0}}
    segments = {"muscle_biceps_01": ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0))}
    deltas = muscle_bake.compute_muscle_shape_deltas(
        coordinates, weights, segments, 0.05
    )
    assert list(deltas) == ["muscle_biceps_01"], deltas
    # One segment: 0.05 capped at 0.3 * the default 0.1 bone radius = 0.03, and
    # the bucket peak (0.5) is renormalized to 1.0 so it reaches the cap.
    first = deltas["muscle_biceps_01"][0]
    assert abs(first[0] - 0.03) < 1e-9, first  # 1.0 * 0.03 outward on X
    assert abs(first[1]) < 1e-9 and abs(first[2]) < 1e-9, first
    # The vertex is behind the head: clamped, so the radial points down.
    second = deltas["muscle_biceps_01"][1]
    assert abs(second[1] + 0.03) < 1e-9, second
    assert abs(second[0]) < 1e-9, second

    # Two segments of the same muscle: the displacement is split between them.
    split = {
        "muscle_biceps_01": ((0.0, 0.0, 0.0), (0.0, 0.5, 0.0)),
        "muscle_biceps_02": ((0.0, 0.5, 0.0), (0.0, 1.0, 0.0)),
    }
    pair = muscle_bake.compute_muscle_shape_deltas(
        {0: (0.2, 0.25, 0.0)}, {0: {"muscle_biceps_01": 1.0}}, split, 0.06,
        {"muscle_biceps_01": 1.0, "muscle_biceps_02": 1.0},
    )
    assert abs(pair["muscle_biceps_01"][0][0] - 0.03) < 1e-9, pair
    # The spike guard: the bone radius caps the push at 0.3 * 0.05 = 0.015.
    clamped = muscle_bake.compute_muscle_shape_deltas(
        {0: (0.2, 0.25, 0.0)}, {0: {"muscle_biceps_01": 1.0}},
        {"muscle_biceps_01": ((0.0, 0.0, 0.0), (0.0, 0.5, 0.0))}, 0.06,
        {"muscle_biceps_01": 0.05},
    )
    assert abs(clamped["muscle_biceps_01"][0][0] - 0.015) < 1e-9, clamped


def test_compute_deltas_on_axis_fallback():
    coordinates = {0: (0.0, 0.5, 0.0)}
    weights = {0: {"muscle_biceps_01": 1.0}}
    segments = {"muscle_biceps_01": ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0))}
    first = muscle_bake.compute_muscle_shape_deltas(
        coordinates, weights, segments, 0.05
    )
    second = muscle_bake.compute_muscle_shape_deltas(
        coordinates, weights, segments, 0.05
    )
    delta = first["muscle_biceps_01"][0]
    assert delta == second["muscle_biceps_01"][0], (delta, second)
    assert abs(delta[0] - 0.03) < 1e-9, delta  # deterministic X fallback
    assert abs(delta[1]) < 1e-9 and abs(delta[2]) < 1e-9, delta


def test_compute_deltas_errors():
    segments = {"muscle_biceps_01": ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0))}
    for bad in (0.0, -0.1):
        error = None
        try:
            muscle_bake.compute_muscle_shape_deltas(
                {0: (0.1, 0.5, 0.0)}, {0: {}}, segments, bad
            )
        except muscle_bake.BakeError as exception:
            error = exception
        assert error is not None, "expected BakeError with displacement=%r" % bad
        assert "displacement" in str(error), str(error)

    error = None
    try:
        muscle_bake.compute_muscle_shape_deltas({}, {}, {})
    except muscle_bake.BakeError as exception:
        error = exception
    assert error is not None, "expected BakeError with empty segments"

    error = None
    degenerate = {"muscle_biceps_01": ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))}
    try:
        muscle_bake.compute_muscle_shape_deltas({0: (0.1, 0.0, 0.0)}, {0: {}}, degenerate)
    except muscle_bake.BakeError as exception:
        error = exception
    assert error is not None, "expected BakeError with a degenerate segment"
    assert "Degenerate" in str(error), str(error)


def test_muscle_shape_bone_radius_from_envelope():
    bone = types.SimpleNamespace(head_radius=0.04, tail_radius=0.09)
    assert abs(muscle_shape.bone_radius(bone) - 0.09) < 1e-9
    # Only positive numbers count: zeros and junk fall back to the default.
    empty = types.SimpleNamespace()
    assert muscle_shape.DEFAULT_BONE_RADIUS == 0.1, muscle_shape.DEFAULT_BONE_RADIUS
    assert muscle_shape.bone_radius(empty) == muscle_shape.DEFAULT_BONE_RADIUS
    zeroed = types.SimpleNamespace(head_radius=0.0, tail_radius=-0.5)
    assert muscle_shape.bone_radius(zeroed) == muscle_shape.DEFAULT_BONE_RADIUS
    junk = types.SimpleNamespace(head_radius="0.2", tail_radius=None)
    assert muscle_shape.bone_radius(junk) == muscle_shape.DEFAULT_BONE_RADIUS
    # An explicit fallback is used only when the envelope has no usable radius.
    assert abs(muscle_shape.bone_radius(empty, 0.25) - 0.25) < 1e-9
    assert abs(muscle_shape.bone_radius(bone, 0.25) - 0.09) < 1e-9


def test_muscle_shape_weights_are_one_hot():
    segments = {"muscle_biceps_01": ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0))}
    coordinates = {index: (0.5, 0.5, 0.0) for index in range(4)}
    weights = {
        0: {"muscle_biceps_01": 0.0},
        1: {"muscle_biceps_01": 1e-9},
        2: {"muscle_biceps_01": 1.0},
        3: {"upper_arm.L": 1.0},
    }
    deltas = muscle_shape.compute_muscle_shape_deltas(
        coordinates, weights, segments, 0.05
    )
    # Only the vertex that really carries the weight moves: zero, sub-EPS and
    # other-bone vertices are dropped, not kept as zero-length entries.
    assert sorted(deltas["muscle_biceps_01"]) == [2], deltas
    assert abs(deltas["muscle_biceps_01"][2][0] - 0.03) < 1e-9, deltas
    # No vertex on the helper at all: the bone never appears in the result.
    empty = muscle_shape.compute_muscle_shape_deltas(
        coordinates, {3: {"upper_arm.L": 1.0}}, segments, 0.05
    )
    assert empty == {}, empty


def test_muscle_shape_projection_clamp():
    segments = {"muscle_biceps_01": ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0))}
    points = {0: (0.3, 4.0, 0.0), 1: (0.3, -4.0, 0.0), 2: (0.3, 0.5, 0.0)}
    weights = {index: {"muscle_biceps_01": 1.0} for index in points}
    deltas = muscle_shape.compute_muscle_shape_deltas(
        points, weights, segments, 0.05
    )["muscle_biceps_01"]

    def radial(point, closest, amplitude=0.03):
        offset = [point[i] - closest[i] for i in range(3)]
        length = math.sqrt(sum(component ** 2 for component in offset))
        return [amplitude * component / length for component in offset]

    # Beyond the tail the projection clamps to the tail itself, so the radial
    # direction leans back instead of growing along the axis.
    tail = radial((0.3, 4.0, 0.0), (0.0, 1.0, 0.0))
    for axis in range(3):
        assert abs(deltas[0][axis] - tail[axis]) < 1e-9, (deltas[0], tail)
    assert 0.0 < tail[0] < 0.03 and tail[1] < 0.03, tail
    # Before the head the projection clamps to the head.
    head = radial((0.3, -4.0, 0.0), (0.0, 0.0, 0.0))
    for axis in range(3):
        assert abs(deltas[1][axis] - head[axis]) < 1e-9, (deltas[1], head)
    assert head[1] < 0.0, head
    # Inside the segment nothing clamps: the radial is exactly perpendicular.
    assert abs(deltas[2][0] - 0.03) < 1e-9, deltas[2]
    assert abs(deltas[2][1]) < 1e-9 and abs(deltas[2][2]) < 1e-9, deltas[2]


def test_muscle_shape_split_over_segments():
    names = ["muscle_pec_01", "muscle_pec_02", "muscle_pec_03"]
    segments = [(name, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0)) for name in names]
    coordinates = {0: (0.5, 0.5, 0.0)}
    weights = {0: {name: 1.0 for name in names}}
    deltas = muscle_shape.compute_muscle_shape_deltas(
        coordinates, weights, segments, 0.06
    )
    assert sorted(deltas) == names, deltas
    total = 0.0
    for name in names:
        delta = deltas[name][0]
        assert abs(delta[0]) < 1e-9 and abs(delta[2]) < 1e-9, delta
        # 0.06 split over three segments: 0.02 each, under the 0.03 spike cap.
        assert abs(delta[1] - 0.02) < 1e-9, delta
        total += delta[1]
    assert abs(total - 0.06) < 1e-9, total
    # The tuple form is the same input: one segment, no split, cap on 0.03.
    listed = muscle_shape.compute_muscle_shape_deltas(
        coordinates, weights, [("muscle_pec_01", (0.0, 0.0, 0.0), (1.0, 0.0, 0.0))],
        0.06,
    )
    assert sorted(listed) == ["muscle_pec_01"], listed
    assert abs(listed["muscle_pec_01"][0][1] - 0.03) < 1e-9, listed


def test_muscle_shape_displacement_cap():
    segments = {"muscle_biceps_01": ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0))}
    coordinates = {0: (0.5, 0.5, 0.0)}
    weights = {0: {"muscle_biceps_01": 0.5}}
    wide = muscle_shape.compute_muscle_shape_deltas(
        coordinates, weights, segments, 1.0, {"muscle_biceps_01": 0.2}
    )
    # The peak segment of the vertex is renormalized to the cap: 0.3 * 0.2.
    assert abs(wide["muscle_biceps_01"][0][0] - 0.06) < 1e-9, wide
    tight = muscle_shape.compute_muscle_shape_deltas(
        coordinates, weights, segments, 1.0, {"muscle_biceps_01": 0.04}
    )
    assert abs(tight["muscle_biceps_01"][0][0] - 0.012) < 1e-9, tight
    # A junk radius falls back to the default 0.1 instead of dropping the cap.
    junk = muscle_shape.compute_muscle_shape_deltas(
        coordinates, weights, segments, 1.0, {"muscle_biceps_01": -1.0}
    )
    assert abs(junk["muscle_biceps_01"][0][0] - 0.03) < 1e-9, junk


def test_compute_deltas_peak_normalization():
    segments = {"muscle_biceps_01": ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0))}
    coordinates = {0: (0.5, 0.5, 0.0), 1: (0.5, 0.5, 0.0)}
    weights = {
        0: {"muscle_biceps_01": 0.361},
        1: {"muscle_biceps_01": 0.12},
    }
    # Under the cap (0.02 < 0.03): the heaviest vertex of the bucket is
    # renormalized to the full amplitude, the lighter one to the same value.
    deltas = muscle_shape.compute_muscle_shape_deltas(
        coordinates, weights, segments, 0.02
    )["muscle_biceps_01"]
    assert abs(deltas[0][0] - 0.02) < 1e-9, deltas
    assert abs(deltas[1][0] - 0.02) < 1e-9, deltas
    assert abs(deltas[0][1]) < 1e-9 and abs(deltas[1][1]) < 1e-9, deltas
    # Inside one vertex the scale follows the peak segment, not the sum: the
    # secondary segment gets exactly a third of the dominant delta vector.
    split = {
        "muscle_biceps_01": ((0.0, 0.0, 0.0), (0.0, 0.5, 0.0)),
        "muscle_biceps_02": ((0.0, 0.5, 0.0), (0.0, 1.0, 0.0)),
    }
    mixed = muscle_shape.compute_muscle_shape_deltas(
        {0: (0.5, 0.25, 0.0)},
        {0: {"muscle_biceps_01": 0.3, "muscle_biceps_02": 0.1}},
        split, 0.04,
    )
    dominant = mixed["muscle_biceps_01"][0]
    secondary = mixed["muscle_biceps_02"][0]
    length = math.sqrt(sum(value ** 2 for value in dominant))
    assert abs(length - 0.02) < 1e-9, dominant
    for axis in range(3):
        assert abs(secondary[axis] - dominant[axis] / 3.0) < 1e-9, mixed


def test_compute_deltas_max_displacement_ratio():
    segments = {"muscle_biceps_01": ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0))}
    coordinates = {0: (0.5, 0.5, 0.0)}
    weights = {0: {"muscle_biceps_01": 1.0}}
    default = muscle_shape.compute_muscle_shape_deltas(
        coordinates, weights, segments, 1.0, {"muscle_biceps_01": 0.1}
    )
    assert abs(default["muscle_biceps_01"][0][0] - 0.03) < 1e-9, default
    wider = muscle_shape.compute_muscle_shape_deltas(
        coordinates, weights, segments, 1.0, {"muscle_biceps_01": 0.1},
        max_displacement_ratio=0.5,
    )
    assert abs(wider["muscle_biceps_01"][0][0] - 0.05) < 1e-9, wider
    for bad in (0.0, -0.2):
        error = None
        try:
            muscle_shape.compute_muscle_shape_deltas(
                coordinates, weights, segments, 1.0, None, bad
            )
        except muscle_shape.BakeError as exception:
            error = exception
        assert error is not None, "expected BakeError with ratio=%r" % bad
        assert "max displacement ratio" in str(error), str(error)


def test_muscle_shape_blends_adjacent_segments():
    # Two segments of the same muscle meeting at (0, 1, 0) at a right angle.
    segments = {
        "muscle_pec_01": ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
        "muscle_pec_02": ((0.0, 1.0, 0.0), (1.0, 1.0, 0.0)),
    }
    coordinates = {0: (0.5, 1.0, 0.0)}
    weights = {0: {"muscle_pec_01": 0.5, "muscle_pec_02": 0.5}}
    deltas = muscle_shape.compute_muscle_shape_deltas(
        coordinates, weights, segments, 0.06,
        {"muscle_pec_01": 0.1, "muscle_pec_02": 0.1},
    )
    first = deltas["muscle_pec_01"][0]
    second = deltas["muscle_pec_02"][0]
    # Equal weights and equal envelopes: the seam sees no step at all.
    for axis in range(3):
        assert abs(first[axis] - second[axis]) < 1e-9, (first, second)
    length = math.sqrt(sum(value ** 2 for value in first))
    assert abs(length - 0.03) < 1e-9, length
    # The direction is the normalized blend of both radials (+X and -Y), not
    # the direction of either segment alone.
    assert abs(first[0] - 0.03 / math.sqrt(2.0)) < 1e-9, first
    assert abs(first[1] + 0.03 / math.sqrt(2.0)) < 1e-9, first
    assert abs(first[2]) < 1e-9, first


def test_muscle_shape_blends_adjacent_envelope():
    names = ["muscle_pec_01", "muscle_pec_02"]
    segments = [(name, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0)) for name in names]
    coordinates = {0: (0.5, 0.5, 0.0)}
    weights = {0: {name: 0.5 for name in names}}
    deltas = muscle_shape.compute_muscle_shape_deltas(
        coordinates, weights, segments, 1.0,
        {"muscle_pec_01": 0.1, "muscle_pec_02": 0.4},
    )
    # The envelope is blended (0.25) before the 0.3 cap and the peak segment is
    # renormalized to 1.0, so both segments push 0.3 * 0.25.
    for name in names:
        delta = deltas[name][0]
        assert abs(delta[1] - 0.3 * 0.25) < 1e-9, (name, delta)
        assert abs(delta[0]) < 1e-9 and abs(delta[2]) < 1e-9, delta


def test_muscle_shape_single_segment_keeps_own_direction():
    segments = {
        "muscle_pec_01": ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
        "muscle_pec_02": ((0.0, 1.0, 0.0), (1.0, 1.0, 0.0)),
    }
    coordinates = {0: (0.5, 1.0, 0.0)}
    weights = {0: {"muscle_pec_01": 1.0}}
    deltas = muscle_shape.compute_muscle_shape_deltas(
        coordinates, weights, segments, 0.06,
        {"muscle_pec_01": 0.1, "muscle_pec_02": 0.1},
    )
    # A vertex weighted on one segment only keeps that segment's own radial:
    # the blend never drags in a bone it is not weighted on.
    assert list(deltas) == ["muscle_pec_01"], deltas
    delta = deltas["muscle_pec_01"][0]
    assert abs(delta[0] - 0.03) < 1e-9, delta
    assert abs(delta[1]) < 1e-9 and abs(delta[2]) < 1e-9, delta


def test_collapse_weights_to_parent():
    bone_parents = {
        "muscle_biceps_01": "muscle_biceps_00",
        "muscle_biceps_00": "upper_arm.L",
        "upper_arm.L": "root",
    }
    weights = {0: {"muscle_biceps_01": 0.6, "muscle_biceps_00": 0.4}}
    collapsed = muscle_bake.collapse_muscle_weights_to_parent(
        weights, bone_parents
    )
    assert collapsed[0] == {"upper_arm.L": 1.0}, collapsed
    assert weights[0]["muscle_biceps_01"] == 0.6, "the input must not change"
    # Helper bones without a non-muscle ancestor are dropped, not invented.
    orphan = muscle_bake.collapse_muscle_weights_to_parent(
        {0: {"muscle_orphan_01": 1.0}}, bone_parents
    )
    assert orphan[0] == {}, orphan


def test_collapse_weights_influence_limit():
    bone_parents = {"muscle_biceps_01": "upper_arm.L"}
    weights = {
        0: {
            "muscle_biceps_01": 0.1,
            "a": 0.2,
            "b": 0.25,
            "c": 0.25,
            "d": 0.2,
        }
    }
    collapsed = muscle_bake.collapse_muscle_weights_to_parent(
        weights, bone_parents, 4
    )
    limited = collapsed[0]
    assert len(limited) == 4, limited
    assert "upper_arm.L" not in limited, limited
    assert abs(sum(limited.values()) - 1.0) < 1e-6, limited


def test_bake_message():
    report = {
        "shape_keys": 2,
        "vertices_displaced": 7,
        "stripped_muscles": 3,
    }
    expected = (
        "FlexForge - bake: shape_keys=2 vertices_displaced=7 "
        "stripped_muscles=3"
    )
    assert muscle_bake.bake_message(report) == expected, (
        muscle_bake.bake_message(report)
    )


def test_bake_uses_span_floor_when_bone_radius_is_tiny():
    parent = _FakeBone("upper_arm.L", (0.0, 0.0, 0.0), (0.0, 1.0, 0.0))
    muscle = _FakeBone(
        "muscle_biceps_01", (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), parent
    )
    # Real FBX rig scaled to millimetres: the envelope alone would cap the push
    # at 0.3 * 0.001 = 0.0003 and the bulge would vanish.
    muscle.head_radius = 0.001
    muscle.tail_radius = 0.001
    armature = _FakeArmature([parent, muscle])
    obj = _FakeObject(
        {0: {"muscle_biceps_01": 1.0}}, coordinates=[(0.1, 0.5, 0.0)]
    )
    report = muscle_bake.apply_muscle_bake(obj, armature)
    assert report["vertices_displaced"] == 1, report
    key = obj.shape_keys_created[1]
    delta = key.data[0].co[0] - 0.1
    # A quarter of the 1.0 segment (0.25) allows the full 0.05 displacement.
    assert delta >= 0.05 - 1e-9, delta
    assert delta > 0.0003 + 1e-6, "the bulge was squashed to the tiny cap"


def test_apply_fake_mesh():
    parent = _FakeBone("upper_arm.L", (0.0, 0.0, 0.0), (0.0, 1.0, 0.0))
    first_segment = _FakeBone(
        "muscle_biceps_01", (0.0, 0.0, 0.0), (0.0, 0.5, 0.0), parent
    )
    second_segment = _FakeBone(
        "muscle_biceps_02", (0.0, 0.5, 0.0), (0.0, 1.0, 0.0), first_segment
    )
    triceps = _FakeBone(
        "muscle_triceps_01", (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), parent
    )
    armature = _FakeArmature(
        [parent, first_segment, second_segment, triceps]
    )
    obj = _FakeObject(
        {
            0: {
                "upper_arm.L": 0.5,
                "muscle_biceps_01": 0.25,
                "muscle_biceps_02": 0.25,
            },
            1: {"muscle_triceps_01": 1.0},
        },
        coordinates=[(0.1, 0.5, 0.0), (0.0, 0.25, 0.0)],
    )
    report = muscle_bake.apply_muscle_bake(obj, armature)
    assert report == {
        "shape_keys": 2,
        "vertices_displaced": 2,
        "stripped_muscles": 3,
        "drivers_added": 0,
    }, report
    # One key per muscle, never per segment, and exactly one key is active.
    names = [key.name for key in obj.shape_keys_created]
    assert names == ["Basis", "flexforge_biceps", "flexforge_triceps"], names
    biceps = obj.shape_keys_created[1]
    triceps_key = obj.shape_keys_created[2]
    assert biceps.value == 0.0, biceps.value
    assert triceps_key.value == 1.0, triceps_key.value
    # 0.05 split over two segments, peak weight 0.25 renormalized to 1.0 each:
    # +0.025 per segment, +0.05 on X in total.
    assert abs(biceps.data[0].co[0] - 0.15) < 1e-9, biceps.data[0].co
    assert tuple(biceps.data[1].co) == (0.0, 0.25, 0.0), biceps.data[1].co
    assert tuple(triceps_key.data[0].co) == (0.1, 0.5, 0.0), triceps_key
    assert abs(triceps_key.data[1].co[0] - 0.03) < 1e-9, triceps_key.data[1].co
    assert [group.name for group in obj.vertex_groups] == ["upper_arm.L"]
    assert obj.weights_by_name(0) == {"upper_arm.L": 1.0}, obj.weights_by_name(0)
    assert obj.weights_by_name(1) == {"upper_arm.L": 1.0}, obj.weights_by_name(1)


def test_apply_requires_armature():
    obj = _FakeObject({0: {"muscle_biceps_01": 1.0}})
    error = None
    try:
        muscle_bake.apply_muscle_bake(obj)
    except muscle_bake.BakeError as exception:
        error = exception
    assert error is not None, "expected BakeError without an armature"
    assert "armature" in str(error), str(error)

    non_mesh = types.SimpleNamespace(type="EMPTY")
    error = None
    try:
        muscle_bake.apply_muscle_bake(non_mesh, _muscle_armature())
    except muscle_bake.BakeError as exception:
        error = exception
    assert error is not None, "expected BakeError on a non-mesh object"
    assert "mesh" in str(error), str(error)


def test_operator_bake_shape_keys():
    cls = muscle_bake.FLEXFORGE_OT_bake_shape_keys
    assert cls.bl_idname == "flexforge.bake_shape_keys", cls.bl_idname
    assert cls.bl_label == "Bake shape keys", cls.bl_label
    assert "REGISTER" in cls.bl_options, cls.bl_options
    assert "UNDO" in cls.bl_options, cls.bl_options
    annotations = getattr(cls, "__annotations__", {})
    for name in ("displacement", "strip_muscle_weights", "max_influences",
                 "max_displacement_ratio"):
        assert name in annotations, "missing property: %s" % name


def _fake_operator(displacement=0.05, strip=True, max_influences=4):
    """Fake operator with the real execute, like the other tests."""

    class _Operator:
        execute = muscle_bake.FLEXFORGE_OT_bake_shape_keys.execute

        def __init__(self):
            self.displacement = displacement
            self.strip_muscle_weights = strip
            self.max_influences = max_influences
            self.reported = []

        def report(self, levels, message):
            self.reported.append((levels, message))

    return _Operator()


def test_operator_execute_cancelled():
    operator = _fake_operator()
    assert operator.execute(_FakeContext(None)) == {"CANCELLED"}
    assert operator.reported[0][0] == {"ERROR"}, operator.reported
    assert "active mesh" in operator.reported[0][1], operator.reported

    operator = _fake_operator()
    non_mesh = types.SimpleNamespace(type="EMPTY")
    assert operator.execute(_FakeContext(non_mesh)) == {"CANCELLED"}
    assert "active mesh" in operator.reported[0][1], operator.reported

    operator = _fake_operator()
    obj = _FakeObject({0: {"muscle_biceps_01": 1.0}})
    assert operator.execute(_FakeContext(obj)) == {"CANCELLED"}
    assert operator.reported[0][0] == {"ERROR"}, operator.reported
    assert "armature" in operator.reported[0][1], operator.reported


def test_operator_execute_finished():
    obj = _FakeObject(
        {
            0: {"upper_arm.L": 0.5, "muscle_biceps_01": 0.5},
            1: {"muscle_biceps_01": 1.0},
        },
        coordinates=[(0.1, 0.5, 0.0), (0.0, 0.25, 0.0)],
    )
    obj.parent = _muscle_armature()
    operator = _fake_operator()
    outcome = operator.execute(_FakeContext(obj))
    assert outcome == {"FINISHED"}, outcome
    assert operator.reported[0][0] == {"INFO"}, operator.reported
    assert "FlexForge - bake" in operator.reported[0][1], operator.reported
    assert [key.name for key in obj.shape_keys_created] == [
        "Basis",
        "flexforge_biceps",
    ], obj.shape_keys_created
    key = obj.shape_keys_created[1]
    assert key.value == 1.0, key.value
    assert abs(key.data[0].co[0] - 0.13) < 1e-9, key.data[0].co  # 0.1 + 1.0 * 0.03
    assert abs(key.data[1].co[0] - 0.03) < 1e-9, key.data[1].co  # on-axis fallback


def test_apply_real_blender():
    armature_data = bpy.data.armatures.new("flexforge_bake_arm")
    armature = bpy.data.objects.new("flexforge_bake_arm", armature_data)
    bpy.context.scene.collection.objects.link(armature)
    bpy.context.view_layer.objects.active = armature
    armature.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    parent_bone = armature_data.edit_bones.new("upper_arm.L")
    parent_bone.head = (0.0, 0.0, 0.0)
    parent_bone.tail = (0.0, 1.0, 0.0)
    muscle_bone = armature_data.edit_bones.new("muscle_biceps_01")
    muscle_bone.head = (0.0, 0.0, 0.0)
    muscle_bone.tail = (0.0, 1.0, 0.0)
    muscle_bone.parent = parent_bone
    # Explicit envelope radius: the spike guard caps the push at 0.3 * 0.1.
    for bone in (parent_bone, muscle_bone):
        bone.head_radius = 0.1
        bone.tail_radius = 0.1
    bpy.ops.object.mode_set(mode="OBJECT")

    mesh = bpy.data.meshes.new("flexforge_bake_mesh")
    mesh.from_pydata([(0.1, 0.5, 0.0), (0.0, 0.25, 0.0)], [], [(0, 1)])
    obj = bpy.data.objects.new("flexforge_bake_mesh", mesh)
    bpy.context.scene.collection.objects.link(obj)
    parent_group = obj.vertex_groups.new(name="upper_arm.L")
    muscle_group = obj.vertex_groups.new(name="muscle_biceps_01")
    parent_group.add([0], 0.5, "REPLACE")
    muscle_group.add([0], 0.5, "REPLACE")
    muscle_group.add([1], 1.0, "REPLACE")
    modifier = obj.modifiers.new(name="Armature", type="ARMATURE")
    modifier.object = armature

    try:
        report = muscle_bake.apply_muscle_bake(obj)
        assert report == {
            "shape_keys": 1,
            "vertices_displaced": 2,
            "stripped_muscles": 1,
            "drivers_added": 0,
        }, report
        keys = obj.data.shape_keys.key_blocks
        assert keys[0].name == "Basis", keys[0].name
        assert keys[1].name == "flexforge_biceps", keys[1].name
        assert abs(keys[1].value - 1.0) < 1e-6, keys[1].value
        first = keys[1].data[0].co
        assert abs(first[0] - 0.13) < 1e-5, tuple(first)  # 0.1 + 1.0 * 0.03
        second = keys[1].data[1].co
        assert abs(second[0] - 0.03) < 1e-5, tuple(second)  # on-axis fallback
        assert [group.name for group in obj.vertex_groups] == ["upper_arm.L"], (
            [group.name for group in obj.vertex_groups]
        )
        names = {group.index: group.name for group in obj.vertex_groups}
        for vertex in obj.data.vertices:
            total = 0.0
            for element in vertex.groups:
                if names[element.group] == "upper_arm.L":
                    total += element.weight
            assert abs(total - 1.0) < 1e-5, (vertex.index, total)
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.objects.remove(armature, do_unlink=True)
        bpy.data.meshes.remove(mesh)
        bpy.data.armatures.remove(armature_data)


def test_apply_muscle_bake_with_scaled_rotated_armature():
    """A rig with scale 0.01 and a 90 degree turn on X must still bake.

    Same shape as the skinning regression: without bringing the bone head/tail
    and the envelope into the mesh space the segments stay at the armature
    origin, so the keys are created but no vertex is displaced.
    """
    from mathutils import Matrix

    armature_data = bpy.data.armatures.new("flexforge_bake_scaled_arm")
    armature = bpy.data.objects.new("flexforge_bake_scaled_arm", armature_data)
    bpy.context.scene.collection.objects.link(armature)
    bpy.context.view_layer.objects.active = armature
    armature.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    parent_bone = armature_data.edit_bones.new("upper_arm.L")
    parent_bone.head = (0.0, 0.0, 0.0)
    parent_bone.tail = (0.0, 10.0, 0.0)
    muscle_bone = armature_data.edit_bones.new("muscle_biceps_01")
    muscle_bone.head = (0.0, 0.0, 0.0)
    muscle_bone.tail = (0.0, 10.0, 0.0)
    muscle_bone.parent = parent_bone
    for bone in (parent_bone, muscle_bone):
        bone.head_radius = 2.0
        bone.tail_radius = 2.0
    bpy.ops.object.mode_set(mode="OBJECT")
    armature.matrix_world = (Matrix.Rotation(math.pi / 2.0, 4, "X")
                             @ Matrix.Diagonal((0.01, 0.01, 0.01, 1.0)))

    mesh = bpy.data.meshes.new("flexforge_bake_scaled_mesh")
    mesh.from_pydata(
        [(0.005, 0.0, 0.01), (0.005, 0.0, 0.05), (0.005, 0.0, 0.09)],
        [], [(0, 1), (1, 2)],
    )
    obj = bpy.data.objects.new("flexforge_bake_scaled_mesh", mesh)
    bpy.context.scene.collection.objects.link(obj)
    assert tuple(obj.scale) == (1.0, 1.0, 1.0), tuple(obj.scale)
    parent_group = obj.vertex_groups.new(name="upper_arm.L")
    muscle_group = obj.vertex_groups.new(name="muscle_biceps_01")
    for index in range(3):
        parent_group.add([index], 0.5, "REPLACE")
        muscle_group.add([index], 0.5, "REPLACE")
    modifier = obj.modifiers.new(name="Armature", type="ARMATURE")
    modifier.object = armature

    try:
        report = muscle_bake.apply_muscle_bake(obj)
        assert report["shape_keys"] >= 1, report
        assert report["vertices_displaced"] > 0, report
        keys = obj.data.shape_keys.key_blocks
        assert keys[0].name == "Basis", keys[0].name
        moved = [
            vertex.index for vertex in obj.data.vertices
            if tuple(keys[1].data[vertex.index].co) != tuple(vertex.co)
        ]
        assert len(moved) == report["vertices_displaced"], (moved, report)
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.objects.remove(armature, do_unlink=True)
        bpy.data.meshes.remove(mesh)
        bpy.data.armatures.remove(armature_data)


def _shape_key_driver_paths(obj):
    """Data paths of the drivers stored on the mesh shape keys."""
    animation = getattr(getattr(obj.data, "shape_keys", None), "animation_data",
                        None)
    if animation is None:
        return set()
    return {fcurve.data_path for fcurve in animation.drivers}


def test_rebake_replaces_existing_key_and_clears_old_driver():
    """A second bake reuses the key name and drops the stale pose driver."""
    armature_data = bpy.data.armatures.new("flexforge_rebake_arm")
    armature = bpy.data.objects.new("flexforge_rebake_arm", armature_data)
    bpy.context.scene.collection.objects.link(armature)
    bpy.context.view_layer.objects.active = armature
    armature.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    origin_bone = armature_data.edit_bones.new("upper_arm.L")
    origin_bone.head = (0.0, 0.0, 0.0)
    origin_bone.tail = (0.0, 1.0, 0.0)
    insertion_bone = armature_data.edit_bones.new("forearm.L")
    insertion_bone.head = (0.0, 1.0, 0.0)
    insertion_bone.tail = (0.0, 2.0, 0.0)
    insertion_bone.parent = origin_bone
    muscle_bone = armature_data.edit_bones.new("muscle_biceps_01")
    muscle_bone.head = (0.0, 0.0, 0.0)
    muscle_bone.tail = (0.0, 1.0, 0.0)
    muscle_bone.parent = origin_bone
    # Wide envelope: the 0.3 * 0.4 cap sits above both bake displacements.
    for bone in (origin_bone, insertion_bone, muscle_bone):
        bone.head_radius = 0.4
        bone.tail_radius = 0.4
    bpy.ops.object.mode_set(mode="OBJECT")
    constraint = armature.pose.bones["muscle_biceps_01"].constraints.new(
        type="STRETCH_TO"
    )
    constraint.subtarget = "forearm.L"

    mesh = bpy.data.meshes.new("flexforge_rebake_mesh")
    mesh.from_pydata([(0.1, 0.5, 0.0), (0.0, 0.25, 0.0)], [], [(0, 1)])
    obj = bpy.data.objects.new("flexforge_rebake_mesh", mesh)
    bpy.context.scene.collection.objects.link(obj)
    parent_group = obj.vertex_groups.new(name="upper_arm.L")
    muscle_group = obj.vertex_groups.new(name="muscle_biceps_01")
    parent_group.add([0], 0.5, "REPLACE")
    muscle_group.add([0], 0.5, "REPLACE")
    muscle_group.add([1], 1.0, "REPLACE")
    modifier = obj.modifiers.new(name="Armature", type="ARMATURE")
    modifier.object = armature

    try:
        first = muscle_bake.apply_muscle_bake(
            obj, armature, displacement=0.05, strip_muscle_weights=False,
            drive_by_pose=True,
        )
        assert first["drivers_added"] == 1, first
        paths = _shape_key_driver_paths(obj)
        assert 'key_blocks["flexforge_biceps"].value' in paths, paths

        second = muscle_bake.apply_muscle_bake(
            obj, armature, displacement=0.08, strip_muscle_weights=False,
            drive_by_pose=False,
        )
        assert second["shape_keys"] == 1, second
        assert second["drivers_added"] == 0, second

        names = [key.name for key in obj.data.shape_keys.key_blocks]
        assert names == ["Basis", "flexforge_biceps"], names
        assert not any(name.startswith("flexforge_biceps.") for name in names), names
        # The old pose driver is gone, not left on the replaced key.
        assert _shape_key_driver_paths(obj) == set(), _shape_key_driver_paths(obj)
        # The rebuilt key carries the new displacement: 0.1 + 0.08 on X.
        key = obj.data.shape_keys.key_blocks["flexforge_biceps"]
        assert abs(key.data[0].co[0] - 0.18) < 1e-5, tuple(key.data[0].co)
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.objects.remove(armature, do_unlink=True)
        bpy.data.meshes.remove(mesh)
        bpy.data.armatures.remove(armature_data)


def _rotate_z_quaternion():
    """Quaternion of a 90 degree turn about Z: its angle is pi / 2."""
    half = math.sqrt(0.5)
    return _FakeQuaternion(half, 0.0, 0.0, half)


def test_attach_pose_drivers_creates_rotation_diff():
    origin = _FakeBone("upper_arm.L", (0.0, 0.0, 0.0), (0.0, 1.0, 0.0))
    insertion = _FakeBone(
        "forearm.L", (0.0, 1.0, 0.0), (0.0, 2.0, 0.0),
        matrix_local=_FakeMatrix(_rotate_z_quaternion()),
    )
    muscle = _FakeBone(
        "muscle_biceps_01", (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), origin
    )
    constraint = types.SimpleNamespace(type="STRETCH_TO", subtarget="forearm.L")
    armature = _FakeArmature(
        [origin, insertion, muscle],
        pose_bones=[
            types.SimpleNamespace(
                name="muscle_biceps_01", constraints=[constraint]
            )
        ],
    )
    obj = _FakeObject({0: {"muscle_biceps_01": 1.0}})
    obj.shape_key_add(name="Basis")
    key = obj.shape_key_add(name="flexforge_biceps")
    obj.data.shape_keys = types.SimpleNamespace(key_blocks=obj.shape_keys_created)

    assert muscle_bake.attach_pose_drivers(obj, armature) == 1
    assert key.drivers_removed == ["value"], key.drivers_removed
    assert len(key.drivers) == 1, key.drivers
    assert key.drivers[0].data_path == "value", key.drivers[0].data_path
    driver = key.drivers[0].driver
    assert driver.type == "SCRIPTED", driver.type
    variable = driver.variables[0]
    assert variable.name == "ang", variable.name
    assert variable.type == "ROTATION_DIFF", variable.type
    assert variable.targets[0].id is armature
    assert variable.targets[0].bone_target == "upper_arm.L"
    assert variable.targets[1].id is armature
    assert variable.targets[1].bone_target == "forearm.L"
    # The user-editable bulge scale rides along as the second driver variable.
    scale_variable = driver.variables[1]
    assert scale_variable.name == "scale", scale_variable.name
    assert scale_variable.type == "SINGLE_PROP", scale_variable.type
    assert scale_variable.targets[0].id_type == "OBJECT"
    assert scale_variable.targets[0].id is obj
    assert scale_variable.targets[0].data_path == '["flexforge_biceps_scale"]', (
        scale_variable.targets[0].data_path
    )
    # The scale is a custom property of the mesh, not of the shape key.
    assert obj["flexforge_biceps_scale"] == 1.0, obj.id_properties
    assert scale_variable.targets[0].id is not obj.data.shape_keys
    # Rest angle pi / 2 and the 1.5708 rad default, both with 6 decimals.
    assert driver.expression == (
        "min(1.0, max(0.0, abs(ang - 1.570796) / 1.570800)) * scale"
    ), driver.expression

    # A second call replaces the driver instead of stacking another one.
    assert muscle_bake.attach_pose_drivers(obj, armature, max_angle_rad=1.0) == 1
    assert key.drivers_removed == ["value", "value"], key.drivers_removed
    assert len(key.drivers) == 1, key.drivers
    assert key.drivers[0].driver.expression == (
        "min(1.0, max(0.0, abs(ang - 1.570796) / 1.000000)) * scale"
    ), key.drivers[0].driver.expression
    assert "drive_by_pose" in getattr(
        muscle_bake.FLEXFORGE_OT_bake_shape_keys, "__annotations__", {}
    )


def test_attach_pose_drivers_ignores_missing_targets():
    origin = _FakeBone("upper_arm.L", (0.0, 0.0, 0.0), (0.0, 1.0, 0.0))
    # No STRETCH_TO constraint, no parent at all, and a constraint that points
    # back at the origin bone: none of them may get a driver.
    no_constraint = _FakeBone(
        "muscle_biceps_01", (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), origin
    )
    no_parent = _FakeBone("muscle_triceps_01", (0.0, 0.0, 0.0), (0.0, 1.0, 0.0))
    self_target = _FakeBone(
        "muscle_quad_01", (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), origin
    )
    armature = _FakeArmature(
        [origin, no_constraint, no_parent, self_target],
        pose_bones=[
            types.SimpleNamespace(
                name="muscle_quad_01",
                constraints=[
                    types.SimpleNamespace(
                        type="STRETCH_TO", subtarget="upper_arm.L"
                    )
                ],
            ),
            types.SimpleNamespace(
                name="muscle_triceps_01",
                constraints=[
                    types.SimpleNamespace(type="STRETCH_TO", subtarget="forearm.L")
                ],
            ),
        ],
    )
    obj = _FakeObject({0: {"muscle_biceps_01": 1.0}})
    for name in ("flexforge_biceps", "flexforge_triceps", "flexforge_quad",
                 "Custom"):
        obj.shape_key_add(name=name)
    obj.data.shape_keys = types.SimpleNamespace(key_blocks=obj.shape_keys_created)

    assert muscle_bake.attach_pose_drivers(obj, armature) == 0
    for key in obj.shape_keys_created:
        assert key.drivers == [], (key.name, key.drivers)
        assert key.drivers_removed == [], (key.name, key.drivers_removed)


def test_attach_pose_drivers_rejects_non_positive_max_angle():
    obj = _FakeObject({0: {"muscle_biceps_01": 1.0}})
    obj.shape_key_add(name="Basis")
    key = obj.shape_key_add(name="flexforge_biceps")
    obj.data.shape_keys = types.SimpleNamespace(key_blocks=obj.shape_keys_created)
    armature = _FakeArmature([])

    for bad in (0.0, -1.5708, -0.25):
        error = None
        try:
            muscle_bake.attach_pose_drivers(obj, armature, max_angle_rad=bad)
        except muscle_bake.BakeError as exception:
            error = exception
        assert error is not None, "expected BakeError with max_angle_rad=%r" % bad
        assert str(error) == "max_angle_rad must be positive.", str(error)
    # The invalid angle stops the call before anything is touched.
    assert key.drivers == [], key.drivers
    assert key.drivers_removed == [], key.drivers_removed

    # The default and a positive angle still go through.
    origin = _FakeBone("upper_arm.L", (0.0, 0.0, 0.0), (0.0, 1.0, 0.0))
    insertion = _FakeBone("forearm.L", (0.0, 1.0, 0.0), (0.0, 2.0, 0.0))
    muscle = _FakeBone(
        "muscle_biceps_01", (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), origin
    )
    constraint = types.SimpleNamespace(type="STRETCH_TO", subtarget="forearm.L")
    good = _FakeArmature(
        [origin, insertion, muscle],
        pose_bones=[
            types.SimpleNamespace(
                name="muscle_biceps_01", constraints=[constraint]
            )
        ],
    )
    assert muscle_bake.attach_pose_drivers(obj, good, max_angle_rad=0.5) == 1


def test_anatomical_taper_zero_at_joints_peak_at_center():
    segments = {"muscle_biceps_01": ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0))}
    points = {0: (0.5, 0.0, 0.0), 1: (0.5, 0.5, 0.0), 2: (0.5, 1.0, 0.0)}
    weights = {index: {"muscle_biceps_01": 1.0} for index in points}
    tapered = muscle_shape.compute_muscle_shape_deltas(
        points, weights, segments, 0.05, anatomical_taper=True
    )["muscle_biceps_01"]
    # sin(pi * 0) and sin(pi * 1) vanish: the bulge dies at both tendons.
    for vertex in (0, 2):
        assert all(abs(value) < 1e-12 for value in tapered[vertex]), tapered
    # t = 0.5 is the belly of the muscle: the full spike cap, 0.3 * 0.1.
    assert abs(tapered[1][0] - 0.03) < 1e-9, tapered[1]
    assert abs(tapered[1][1]) < 1e-9 and abs(tapered[1][2]) < 1e-9, tapered[1]
    # The flag defaults to False: the old radial bulge is bit for bit the same.
    plain = muscle_shape.compute_muscle_shape_deltas(
        points, weights, segments, 0.05
    )["muscle_biceps_01"]
    explicit = muscle_shape.compute_muscle_shape_deltas(
        points, weights, segments, 0.05, anatomical_taper=False
    )["muscle_biceps_01"]
    for vertex in points:
        assert tuple(plain[vertex]) == tuple(explicit[vertex]), plain
        assert abs(plain[vertex][0] - 0.03) < 1e-9, plain  # no taper at all
    # The bake operator exposes the option, defaulting to False.
    annotations = getattr(
        muscle_bake.FLEXFORGE_OT_bake_shape_keys, "__annotations__", {}
    )
    assert "anatomical_taper" in annotations, annotations


def test_anatomical_taper_spans_multi_segment_chain():
    segments = {
        "muscle_pec_01": ((0.0, 0.0, 0.0), (0.0, 0.5, 0.0)),
        "muscle_pec_02": ((0.0, 0.5, 0.0), (0.0, 1.0, 0.0)),
    }
    points = {0: (0.5, 0.25, 0.0), 1: (0.5, 0.5, 0.0), 2: (0.5, 1.0, 0.0)}
    # Vertex 0 hangs on the first segment only, vertex 2 on the last one: the
    # taper is still measured along the whole head->tail of the muscle, not
    # along the single segment they are weighted on.
    weights = {
        0: {"muscle_pec_01": 1.0},
        1: {"muscle_pec_01": 0.5, "muscle_pec_02": 0.5},
        2: {"muscle_pec_02": 1.0},
    }
    deltas = muscle_shape.compute_muscle_shape_deltas(
        points, weights, segments, 0.05, anatomical_taper=True
    )
    # 0.05 split over two segments is 0.025, under the 0.03 spike cap.
    quarter = deltas["muscle_pec_01"][0]
    assert abs(quarter[0] - 0.025 * math.sin(math.pi * 0.25)) < 1e-9, quarter
    assert abs(quarter[1]) < 1e-9 and abs(quarter[2]) < 1e-9, quarter
    # The seam sits at t = 0.5 of the chain: the peak, on both segments.
    for name in ("muscle_pec_01", "muscle_pec_02"):
        seam = deltas[name][1]
        assert abs(seam[0] - 0.025) < 1e-9, (name, seam)
        assert abs(seam[1]) < 1e-9, (name, seam)
    assert all(abs(value) < 1e-12 for value in deltas["muscle_pec_02"][2]), (
        deltas
    )


def test_apply_muscle_bake_smooth_iterations_blends_edges():
    parent = _FakeBone("upper_arm.L", (0.0, 0.0, 0.0), (0.0, 1.0, 0.0))
    muscle = _FakeBone(
        "muscle_biceps_01", (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), parent
    )
    armature = _FakeArmature([parent, muscle])
    # Only vertex 0 carries the helper: vertex 1 is a plain neighbour linked by
    # one edge, so the Laplacian pass is the only thing that can move it.
    plain = _FakeObject(
        {0: {"muscle_biceps_01": 1.0}, 1: {}},
        coordinates=[(0.1, 0.5, 0.0), (0.3, 0.5, 0.0)],
    )
    plain.data.edges = [types.SimpleNamespace(vertices=(0, 1))]
    report = muscle_bake.apply_muscle_bake(plain, armature)
    assert report["vertices_displaced"] == 1, report
    assert abs(plain.shape_keys_created[1].data[0].co[0] - 0.13) < 1e-9, (
        plain.shape_keys_created[1].data[0].co
    )
    assert abs(plain.shape_keys_created[1].data[1].co[0] - 0.3) < 1e-9, (
        plain.shape_keys_created[1].data[1].co
    )

    smoothed = _FakeObject(
        {0: {"muscle_biceps_01": 1.0}, 1: {}},
        coordinates=[(0.1, 0.5, 0.0), (0.3, 0.5, 0.0)],
    )
    smoothed.data.edges = [types.SimpleNamespace(vertices=(0, 1))]
    report = muscle_bake.apply_muscle_bake(smoothed, armature,
                                           smooth_iterations=1)
    # One pass at factor 0.5 splits the 0.03 spike between the two ends of the
    # edge: each one ends up with half of it, and both vertices are displaced.
    assert report["vertices_displaced"] == 2, report
    key = smoothed.shape_keys_created[1]
    assert abs(key.data[0].co[0] - (0.1 + 0.015)) < 1e-9, key.data[0].co
    assert abs(key.data[1].co[0] - (0.3 + 0.015)) < 1e-9, key.data[1].co
    assert abs(key.data[0].co[1] - 0.5) < 1e-9, key.data[0].co
    assert abs(key.data[1].co[1] - 0.5) < 1e-9, key.data[1].co
    annotations = getattr(
        muscle_bake.FLEXFORGE_OT_bake_shape_keys, "__annotations__", {}
    )
    assert "smooth_iterations" in annotations, annotations


def test_directional_bias_favors_anatomical_side():
    segments = {"muscle_biceps_01": ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0))}
    points = {0: (0.5, -0.5, 0.0), 1: (0.5, 0.5, 0.0)}
    weights = {vertex: {"muscle_biceps_01": 1.0} for vertex in points}
    plain = muscle_shape.compute_muscle_shape_deltas(
        points, weights, segments, 0.05
    )["muscle_biceps_01"]
    # The flag defaults to False: both sides of the muscle push the same cap.
    assert abs(plain[0][1] + 0.03) < 1e-9, plain[0]
    assert abs(plain[1][1] - 0.03) < 1e-9, plain[1]

    # The biceps bulges forward (-Y): the front vertex keeps the full push.
    biased = muscle_shape.compute_muscle_shape_deltas(
        points, weights, segments, 0.05, directional_bias=True
    )["muscle_biceps_01"]
    assert abs(biased[0][1] + 0.03) < 1e-9, biased[0]
    # The back one keeps only the 0.15 floor: 0.03 * 0.15.
    assert abs(biased[1][1] - 0.0045) < 1e-9, biased[1]
    assert abs(biased[1][1]) < abs(biased[0][1]), biased

    # A posterior muscle mirrors the bias on the other side.
    triceps = {"muscle_triceps_01": ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0))}
    back = muscle_shape.compute_muscle_shape_deltas(
        points, {vertex: {"muscle_triceps_01": 1.0} for vertex in points},
        triceps, 0.05, directional_bias=True,
    )["muscle_triceps_01"]
    assert abs(back[1][1] - 0.03) < 1e-9, back[1]
    assert abs(back[0][1] + 0.0045) < 1e-9, back[0]

    # A bone without an anatomical family is left untouched by the flag.
    unknown = {"muscle_forearm_01": ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0))}
    same = muscle_shape.compute_muscle_shape_deltas(
        points, {vertex: {"muscle_forearm_01": 1.0} for vertex in points},
        unknown, 0.05, directional_bias=True,
    )["muscle_forearm_01"]
    assert abs(same[1][1] - 0.03) < 1e-9, same[1]
    assert abs(same[0][1] + 0.03) < 1e-9, same[0]

    annotations = getattr(
        muscle_bake.FLEXFORGE_OT_bake_shape_keys, "__annotations__", {}
    )
    assert "directional_bias" in annotations, annotations


def test_pose_driver_exposes_editable_bulge_scale():
    """The bulge ceiling is a per-key property, not a driver edit."""
    from mathutils import Quaternion

    armature_data = bpy.data.armatures.new("flexforge_scale_arm")
    armature = bpy.data.objects.new("flexforge_scale_arm", armature_data)
    bpy.context.scene.collection.objects.link(armature)
    bpy.context.view_layer.objects.active = armature
    armature.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    origin_bone = armature_data.edit_bones.new("upper_arm.L")
    origin_bone.head = (0.0, 0.0, 0.0)
    origin_bone.tail = (0.0, 1.0, 0.0)
    insertion_bone = armature_data.edit_bones.new("forearm.L")
    insertion_bone.head = (0.0, 1.0, 0.0)
    insertion_bone.tail = (0.0, 2.0, 0.0)
    insertion_bone.parent = origin_bone
    muscle_bone = armature_data.edit_bones.new("muscle_biceps_01")
    muscle_bone.head = (0.0, 0.0, 0.0)
    muscle_bone.tail = (0.0, 1.0, 0.0)
    muscle_bone.parent = origin_bone
    for bone in (origin_bone, insertion_bone, muscle_bone):
        bone.head_radius = 0.4
        bone.tail_radius = 0.4
    bpy.ops.object.mode_set(mode="OBJECT")
    constraint = armature.pose.bones["muscle_biceps_01"].constraints.new(
        type="STRETCH_TO"
    )
    constraint.subtarget = "forearm.L"

    mesh = bpy.data.meshes.new("flexforge_scale_mesh")
    mesh.from_pydata([(0.1, 0.5, 0.0), (0.0, 0.25, 0.0)], [], [(0, 1)])
    obj = bpy.data.objects.new("flexforge_scale_mesh", mesh)
    bpy.context.scene.collection.objects.link(obj)
    parent_group = obj.vertex_groups.new(name="upper_arm.L")
    muscle_group = obj.vertex_groups.new(name="muscle_biceps_01")
    parent_group.add([0], 0.5, "REPLACE")
    muscle_group.add([0], 0.5, "REPLACE")
    muscle_group.add([1], 1.0, "REPLACE")
    modifier = obj.modifiers.new(name="Armature", type="ARMATURE")
    modifier.object = armature

    def refresh():
        owner = obj.data.shape_keys
        tag = getattr(owner, "update_tag", None)
        if tag is not None:
            tag()
        bpy.context.view_layer.update()

    def evaluated_value():
        depsgraph = bpy.context.evaluated_depsgraph_get()
        evaluated = obj.evaluated_get(depsgraph)
        return evaluated.data.shape_keys.key_blocks["flexforge_biceps"].value

    try:
        report = muscle_bake.apply_muscle_bake(
            obj, armature, strip_muscle_weights=False, drive_by_pose=True
        )
        assert report["drivers_added"] == 1, report
        shape_keys = obj.data.shape_keys
        key = shape_keys.key_blocks["flexforge_biceps"]
        # Shape keys cannot hold ID properties: the scale is on the mesh.
        assert "flexforge_biceps_scale" in obj, list(obj.keys())
        assert abs(obj["flexforge_biceps_scale"] - 1.0) < 1e-6, (
            obj["flexforge_biceps_scale"]
        )
        assert key.slider_max >= 3.0 - 1e-6, key.slider_max
        assert obj["flexforge_biceps_scale"] >= 0.0, obj["flexforge_biceps_scale"]

        driver = shape_keys.animation_data.drivers[0].driver
        names = [variable.name for variable in driver.variables]
        assert "scale" in names, names
        scale_variable = driver.variables["scale"]
        assert scale_variable.type == "SINGLE_PROP", scale_variable.type
        target = scale_variable.targets[0]
        assert target.id_type == "OBJECT", target.id_type
        assert target.id == obj, target.id
        assert target.data_path == '["flexforge_biceps_scale"]', target.data_path

        # 90 degrees between origin and insertion saturates the angle term.
        pose_bone = armature.pose.bones["forearm.L"]
        pose_bone.rotation_mode = "QUATERNION"
        pose_bone.rotation_quaternion = Quaternion((0.0, 0.0, 1.0), math.pi / 2.0)
        refresh()
        assert abs(evaluated_value() - 1.0) < 1e-4, evaluated_value()

        # Rising the property scales the bake without touching the driver.
        obj["flexforge_biceps_scale"] = 1.8
        refresh()
        assert abs(evaluated_value() - 1.8) < 1e-4, evaluated_value()
        obj["flexforge_biceps_scale"] = 0.5
        refresh()
        assert abs(evaluated_value() - 0.5) < 1e-4, evaluated_value()
        assert driver.expression.endswith(" * scale"), driver.expression
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.objects.remove(armature, do_unlink=True)
        bpy.data.meshes.remove(mesh)
        bpy.data.armatures.remove(armature_data)


def test_settings_drive_by_pose_defaults_true():
    from flexforge import settings

    annotations = getattr(settings.FlexForgeSettings, "__annotations__", {})
    assert "drive_by_pose" in annotations, annotations
    prop = annotations["drive_by_pose"]
    assert prop.keywords["default"] is True, prop.keywords


def test_collapse_weights_preserves_skeletal_without_ancestor_leak():
    """Skeletal vertices must keep their original bone distribution without helper parent leak."""
    bone_parents = {
        "muscle_latissimus_01": "spine.001",
        "muscle_pectoral_01": "spine.002",
        "muscle_biceps_01": "upper_arm.L",
        "muscle_triceps_01": "upper_arm.L",
    }
    weights = {
        0: {
            "upper_arm.L": 0.2,
            "muscle_latissimus_01": 0.4,
            "muscle_pectoral_01": 0.4,
        },
        1: {
            "forearm.L": 0.4,
            "muscle_biceps_01": 0.3,
            "muscle_triceps_01": 0.3,
        },
        2: {"muscle_biceps_01": 0.6, "muscle_triceps_01": 0.4},
    }
    collapsed = muscle_bake.collapse_muscle_weights_to_parent(weights, bone_parents)
    assert collapsed[0] == {"upper_arm.L": 1.0}, collapsed[0]
    assert "spine.001" not in collapsed[0], collapsed[0]
    assert "spine.002" not in collapsed[0], collapsed[0]
    assert collapsed[1] == {"forearm.L": 1.0}, collapsed[1]
    assert collapsed[2] == {"upper_arm.L": 1.0}, collapsed[2]


def test_contraction_axis_opposite_signs_for_antagonists():
    """Agonist and antagonist muscles on the same limb segment must have opposite driver signs."""
    from flexforge.muscle_drivers import contraction_axis_for_muscle

    forearm = _FakeBone("forearm.L", (0.0, 0.0, 1.0), (0.0, 0.0, 0.0))
    biceps_axis, biceps_sign = contraction_axis_for_muscle("flexforge_biceps.L", forearm)
    triceps_axis, triceps_sign = contraction_axis_for_muscle("flexforge_triceps.L", forearm)
    assert biceps_axis == triceps_axis and biceps_axis is not None, (biceps_axis, triceps_axis)
    assert biceps_sign == -triceps_sign and biceps_sign != 0, (biceps_sign, triceps_sign)

    shin = _FakeBone("shin.L", (0.0, 0.0, 1.0), (0.0, 0.0, 0.0))
    quad_axis, quad_sign = contraction_axis_for_muscle("flexforge_quadriceps.L", shin)
    ham_axis, ham_sign = contraction_axis_for_muscle("flexforge_hamstring.L", shin)
    assert quad_axis == ham_axis and quad_axis is not None, (quad_axis, ham_axis)
    assert quad_sign == -ham_sign and quad_sign != 0, (quad_sign, ham_sign)

    collinear = _FakeBone("forearm.L", (0.0, 0.0, 0.0), (0.0, -1.0, 0.0))
    assert contraction_axis_for_muscle("flexforge_biceps", collinear) is None


def test_pose_driver_antagonist_exclusivity_real_blender():
    """Bending a joint in one direction activates the agonist while keeping the antagonist at 0."""
    armature_data = bpy.data.armatures.new("flexforge_antag_arm")
    armature = bpy.data.objects.new("flexforge_antag_arm", armature_data)
    bpy.context.scene.collection.objects.link(armature)
    bpy.context.view_layer.objects.active = armature
    armature.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    origin_bone = armature_data.edit_bones.new("upper_arm.L")
    origin_bone.head = (0.0, 0.0, 0.0)
    origin_bone.tail = (0.0, 0.0, -1.0)
    insertion_bone = armature_data.edit_bones.new("forearm.L")
    insertion_bone.head = (0.0, 0.0, -1.0)
    insertion_bone.tail = (0.0, 0.0, -2.0)
    insertion_bone.parent = origin_bone
    biceps_bone = armature_data.edit_bones.new("muscle_biceps_01")
    biceps_bone.head = (0.0, -0.05, 0.0)
    biceps_bone.tail = (0.0, -0.05, -1.0)
    biceps_bone.parent = origin_bone
    triceps_bone = armature_data.edit_bones.new("muscle_triceps_01")
    triceps_bone.head = (0.0, 0.05, 0.0)
    triceps_bone.tail = (0.0, 0.05, -1.0)
    triceps_bone.parent = origin_bone
    for bone in (origin_bone, insertion_bone, biceps_bone, triceps_bone):
        bone.head_radius = 0.2
        bone.tail_radius = 0.2
    bpy.ops.object.mode_set(mode="OBJECT")
    for helper_name in ("muscle_biceps_01", "muscle_triceps_01"):
        constraint = armature.pose.bones[helper_name].constraints.new(type="STRETCH_TO")
        constraint.subtarget = "forearm.L"

    mesh = bpy.data.meshes.new("flexforge_antag_mesh")
    mesh.from_pydata([(0.1, 0.0, -1.5), (-0.1, 0.0, -1.5)], [], [])
    obj = bpy.data.objects.new("flexforge_antag_mesh", mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.vertex_groups.new(name="upper_arm.L").add([0, 1], 0.5, "REPLACE")
    obj.vertex_groups.new(name="muscle_biceps_01").add([0], 0.5, "REPLACE")
    obj.vertex_groups.new(name="muscle_triceps_01").add([1], 0.5, "REPLACE")
    modifier = obj.modifiers.new(name="Armature", type="ARMATURE")
    modifier.object = armature

    def evaluate_keys():
        owner = obj.data.shape_keys
        if getattr(owner, "update_tag", None) is not None:
            owner.update_tag()
        bpy.context.view_layer.update()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        blocks = obj.evaluated_get(depsgraph).data.shape_keys.key_blocks
        return blocks["flexforge_biceps"].value, blocks["flexforge_triceps"].value

    try:
        report = muscle_bake.apply_muscle_bake(
            obj, armature, strip_muscle_weights=False, drive_by_pose=True
        )
        assert report["drivers_added"] == 2, report
        from flexforge.muscle_drivers import contraction_axis_for_muscle

        ins_rest = armature.data.bones["forearm.L"]
        rot_axis, bic_sign = contraction_axis_for_muscle("flexforge_biceps", ins_rest)
        assert rot_axis in ("ROT_X", "ROT_Y", "ROT_Z") and bic_sign != 0, (rot_axis, bic_sign)
        axis_idx = {"ROT_X": 0, "ROT_Y": 1, "ROT_Z": 2}[rot_axis]
        pose_bone = armature.pose.bones["forearm.L"]
        pose_bone.rotation_mode = "XYZ"

        # Flexion: biceps contracts, triceps stays at 0.
        euler = [0.0, 0.0, 0.0]
        euler[axis_idx] = bic_sign * (math.pi / 2.0)
        pose_bone.rotation_euler = tuple(euler)
        bic_val, tri_val = evaluate_keys()
        assert bic_val > 0.5, (bic_val, tri_val)
        assert tri_val == 0.0, (bic_val, tri_val)

        # Extension: triceps contracts, biceps stays at 0.
        euler[axis_idx] = -bic_sign * (math.pi / 2.0)
        pose_bone.rotation_euler = tuple(euler)
        bic_val, tri_val = evaluate_keys()
        assert bic_val == 0.0, (bic_val, tri_val)
        assert tri_val > 0.5, (bic_val, tri_val)
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.objects.remove(armature, do_unlink=True)
        bpy.data.meshes.remove(mesh)
        bpy.data.armatures.remove(armature_data)


def test_deltoid_shoulder_cap_placement():
    """The deltoid chain caps on the upper arm and its stretch starts at 40%."""
    from flexforge.muscle_presets import create_preset_muscles, setup_preset_constraints

    armature_data = bpy.data.armatures.new("flexforge_deltoid_arm")
    armature = bpy.data.objects.new("flexforge_deltoid_arm", armature_data)
    bpy.context.scene.collection.objects.link(armature)
    bpy.context.view_layer.objects.active = armature
    armature.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    shoulder_bone = armature_data.edit_bones.new("shoulder.L")
    shoulder_bone.head = (0.025, 0.005, 1.360)
    shoulder_bone.tail = (0.158, 0.005, 1.335)
    upper_arm_bone = armature_data.edit_bones.new("upper_arm.L")
    upper_arm_bone.head = (0.158, 0.005, 1.335)
    upper_arm_bone.tail = (0.294, 0.000, 1.091)
    upper_arm_bone.parent = shoulder_bone
    created = create_preset_muscles(armature, "deltoid", mirror_lr=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    setup_preset_constraints(armature, created)
    try:
        insertion = armature.data.bones["upper_arm.L"]
        expected_tail = tuple(
            insertion.head_local[i]
            + 0.40 * (insertion.tail_local[i] - insertion.head_local[i])
            for i in range(3)
        )
        head_local = armature.data.bones["muscle_deltoid_01"].head_local
        for axis in range(3):
            assert abs(head_local[axis] - (0.158, 0.005, 1.335)[axis]) < 1e-4, head_local
        tail_local = armature.data.bones["muscle_deltoid_02"].tail_local
        for axis in range(3):
            assert abs(tail_local[axis] - expected_tail[axis]) < 1e-4, tail_local
        head_tail = armature.pose.bones["muscle_deltoid_01"].constraints[0].head_tail
        assert abs(head_tail - 0.40) < 1e-4, head_tail
    finally:
        bpy.data.objects.remove(armature, do_unlink=True)
        bpy.data.armatures.remove(armature_data)


def test_contraction_axis_humanrig_knee_ankle_shoulder():
    """Real HumanRig bones resolve the expected rotation axis and sign per joint."""
    armature_data = bpy.data.armatures.new("flexforge_axis_arm")
    armature = bpy.data.objects.new("flexforge_axis_arm", armature_data)
    bpy.context.scene.collection.objects.link(armature)
    bpy.context.view_layer.objects.active = armature
    armature.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    up = (0.0, -1.0, 0.0)
    bone_specs = [
        ("shoulder.L", (0.025, 0.005, 1.360), (0.158, 0.005, 1.335), up),
        ("upper_arm.L", (0.158, 0.005, 1.335), (0.294, 0.000, 1.091), up),
        ("upper_arm.R", (-0.158, 0.005, 1.335), (-0.294, 0.000, 1.091), up),
        ("shin.L", (0.139, 0.017, 0.448), (0.172, 0.059, 0.064), up),
        ("foot.L", (0.172, 0.059, 0.064), (0.227, -0.053, 0.015), (0.0, 0.0, 1.0)),
        ("foot.R", (-0.172, 0.059, 0.064), (-0.227, -0.053, 0.015), (0.0, 0.0, 1.0)),
    ]
    for name, head, tail, roll_up in bone_specs:
        bone = armature_data.edit_bones.new(name)
        bone.head = head
        bone.tail = tail
        bone.align_roll(roll_up)
    armature_data.edit_bones["upper_arm.L"].parent = armature_data.edit_bones["shoulder.L"]
    bpy.ops.object.mode_set(mode="OBJECT")
    from flexforge.muscle_drivers import contraction_axis_for_muscle

    expected = [
        ("flexforge_quadriceps", "shin.L", "ROT_X", -1.0),
        ("flexforge_hamstring", "shin.L", "ROT_X", 1.0),
        ("flexforge_calf", "foot.L", "ROT_X", -1.0),
        ("flexforge_calf_r", "foot.R", "ROT_X", -1.0),
        ("flexforge_deltoid", "upper_arm.L", "ROT_Z", 1.0),
        ("flexforge_deltoid_r", "upper_arm.R", "ROT_Z", -1.0),
    ]
    try:
        for key_name, bone_name, axis, sign in expected:
            got = contraction_axis_for_muscle(
                key_name, armature.data.bones[bone_name]
            )
            assert got == (axis, sign), (key_name, got)
    finally:
        bpy.data.objects.remove(armature, do_unlink=True)
        bpy.data.armatures.remove(armature_data)


def test_pose_drivers_squat_and_athletic_activation_real_blender():
    """Squat and athletic poses of a real HumanRig rig fire the directional drivers."""
    armature_data = bpy.data.armatures.new("flexforge_poses_arm")
    armature = bpy.data.objects.new("flexforge_poses_arm", armature_data)
    bpy.context.scene.collection.objects.link(armature)
    bpy.context.view_layer.objects.active = armature
    armature.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    up = (0.0, -1.0, 0.0)
    bone_specs = [
        ("spine", (0.0, 0.011, 0.987), (0.0, 0.011, 1.170), up, None),
        ("spine.002", (0.0, 0.011, 1.170), (0.0, 0.005, 1.360), up, "spine"),
        ("shoulder.L", (0.025, 0.005, 1.360), (0.158, 0.005, 1.335), up, "spine.002"),
        ("shoulder.R", (-0.025, 0.005, 1.360), (-0.158, 0.005, 1.335), up, "spine.002"),
        ("upper_arm.L", (0.158, 0.005, 1.335), (0.294, 0.000, 1.091), up, "shoulder.L"),
        ("upper_arm.R", (-0.158, 0.005, 1.335), (-0.294, 0.000, 1.091), up, "shoulder.R"),
        ("thigh.L", (0.093, 0.011, 0.525), (0.139, 0.017, 0.448), up, "spine"),
        ("shin.L", (0.139, 0.017, 0.448), (0.172, 0.059, 0.064), up, "thigh.L"),
        ("foot.L", (0.172, 0.059, 0.064), (0.227, -0.053, 0.015), (0.0, 0.0, 1.0), "shin.L"),
    ]
    helper_specs = [
        ("muscle_quadriceps_01", "thigh.L", "shin.L"),
        ("muscle_calf_01", "shin.L", "foot.L"),
        ("muscle_gluteus_01", "spine", "thigh.L"),
        ("muscle_deltoid_01", "shoulder.L", "upper_arm.L"),
        ("muscle_deltoid_r_01", "shoulder.R", "upper_arm.R"),
        ("muscle_pectoral_01", "spine.002", "upper_arm.L"),
    ]
    heads_tails = {}
    for name, head, tail, roll_up, parent in bone_specs:
        bone = armature_data.edit_bones.new(name)
        bone.head = head
        bone.tail = tail
        bone.align_roll(roll_up)
        if parent:
            bone.parent = armature_data.edit_bones[parent]
        heads_tails[name] = (tuple(head), tuple(tail))
    for name, parent_name, insertion_name in helper_specs:
        bone = armature_data.edit_bones.new(name)
        bone.head = heads_tails[parent_name][0]
        bone.tail = heads_tails[insertion_name][0]
        bone.head_radius = 0.2
        bone.tail_radius = 0.2
        bone.parent = armature_data.edit_bones[parent_name]
    bpy.ops.object.mode_set(mode="OBJECT")
    for name, _parent_name, insertion_name in helper_specs:
        constraint = armature.pose.bones[name].constraints.new(type="STRETCH_TO")
        constraint.subtarget = insertion_name

    mesh = bpy.data.meshes.new("flexforge_poses_mesh")
    mesh.from_pydata([
        (0.116, 0.014, 0.486),
        (0.155, 0.038, 0.256),
        (0.047, 0.011, 0.756),
        (0.092, 0.005, 1.348),
        (-0.092, 0.005, 1.348),
        (0.079, 0.008, 1.253),
    ], [], [])
    obj = bpy.data.objects.new("flexforge_poses_mesh", mesh)
    bpy.context.scene.collection.objects.link(obj)
    groups = [
        ("muscle_quadriceps_01", [0]),
        ("muscle_calf_01", [1]),
        ("muscle_gluteus_01", [2]),
        ("muscle_deltoid_01", [3]),
        ("muscle_deltoid_r_01", [4]),
        ("muscle_pectoral_01", [5]),
    ]
    for group_name, indices in groups:
        obj.vertex_groups.new(name=group_name).add(indices, 0.5, "REPLACE")
    obj.vertex_groups.new(name="spine").add([0, 1, 2, 3, 4, 5], 0.5, "REPLACE")
    modifier = obj.modifiers.new(name="Armature", type="ARMATURE")
    modifier.object = armature

    def evaluate_keys():
        owner = obj.data.shape_keys
        if getattr(owner, "update_tag", None) is not None:
            owner.update_tag()
        obj.update_tag()
        bpy.context.view_layer.update()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        return obj.evaluated_get(depsgraph).data.shape_keys.key_blocks

    try:
        report = muscle_bake.apply_muscle_bake(
            obj, armature, strip_muscle_weights=False, drive_by_pose=True
        )
        assert report["drivers_added"] == 6, report

        for bone_name in ("shin.L", "foot.L", "thigh.L", "upper_arm.L", "upper_arm.R"):
            armature.pose.bones[bone_name].rotation_mode = "XYZ"

        # Squat: knee flexion drives the quadriceps.
        armature.pose.bones["shin.L"].rotation_euler = (
            math.radians(-86.0), 0.0, 0.0)
        blocks = evaluate_keys()
        assert blocks["flexforge_quadriceps"].value > 0.3, \
            blocks["flexforge_quadriceps"].value

        # Ankle: plantar and dorsiflexion both fire the calf (short absolute range).
        for angle in (28.0, -26.0):
            armature.pose.bones["foot.L"].rotation_euler = (
                math.radians(angle), 0.0, 0.0)
            blocks = evaluate_keys()
            assert blocks["flexforge_calf"].value > 0.3, \
                (angle, blocks["flexforge_calf"].value)

        # Hip: deep flexion and late extension fire the gluteus, the mid range rests.
        for angle, expected_zero in ((-18.0, False), (24.0, True), (58.0, False)):
            armature.pose.bones["thigh.L"].rotation_euler = (
                math.radians(angle), 0.0, 0.0)
            blocks = evaluate_keys()
            gluteus_value = blocks["flexforge_gluteus"].value
            if expected_zero:
                assert gluteus_value == 0.0, (angle, gluteus_value)
            else:
                assert gluteus_value > 0.3, (angle, gluteus_value)

        # Athletic raise: both deltoid keys activate on their mirrored bones.
        armature.pose.bones["upper_arm.L"].rotation_euler = (
            math.radians(10.0), math.radians(-75.0), math.radians(64.0))
        armature.pose.bones["upper_arm.R"].rotation_euler = (
            math.radians(10.0), math.radians(75.0), math.radians(-64.0))
        blocks = evaluate_keys()
        assert blocks["flexforge_deltoid"].value > 0.5, \
            blocks["flexforge_deltoid"].value
        assert blocks["flexforge_deltoid_r"].value > 0.5, \
            blocks["flexforge_deltoid_r"].value

        # Adduction: the pectoral fires as the arm comes down.
        armature.pose.bones["upper_arm.L"].rotation_euler = (
            0.0, 0.0, math.radians(-35.0))
        blocks = evaluate_keys()
        assert blocks["flexforge_pectoral"].value > 0.3, \
            blocks["flexforge_pectoral"].value

        # The user-editable scale multiplies the driver output proportionally.
        armature.pose.bones["shin.L"].rotation_euler = (
            math.radians(-86.0), 0.0, 0.0)
        blocks = evaluate_keys()
        full_value = blocks["flexforge_quadriceps"].value
        assert full_value > 0.3, full_value
        obj["flexforge_quadriceps_scale"] = 0.5
        blocks = evaluate_keys()
        scaled_value = blocks["flexforge_quadriceps"].value
        assert abs(scaled_value - full_value * 0.5) < 1e-3, (full_value, scaled_value)
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.objects.remove(armature, do_unlink=True)
        bpy.data.meshes.remove(mesh)
        bpy.data.armatures.remove(armature_data)


def _main():
    tests = [
        test_shape_key_name_for_bone,
        test_shape_key_name_errors,
        test_compute_deltas_radial,
        test_compute_deltas_on_axis_fallback,
        test_compute_deltas_errors,
        test_muscle_shape_bone_radius_from_envelope,
        test_muscle_shape_weights_are_one_hot,
        test_muscle_shape_projection_clamp,
        test_muscle_shape_split_over_segments,
        test_muscle_shape_displacement_cap,
        test_compute_deltas_peak_normalization,
        test_compute_deltas_max_displacement_ratio,
        test_muscle_shape_blends_adjacent_segments,
        test_muscle_shape_blends_adjacent_envelope,
        test_muscle_shape_single_segment_keeps_own_direction,
        test_collapse_weights_to_parent,
        test_collapse_weights_influence_limit,
        test_bake_message,
        test_bake_uses_span_floor_when_bone_radius_is_tiny,
        test_apply_fake_mesh,
        test_apply_requires_armature,
        test_operator_bake_shape_keys,
        test_operator_execute_cancelled,
        test_operator_execute_finished,
        test_apply_real_blender,
        test_apply_muscle_bake_with_scaled_rotated_armature,
        test_rebake_replaces_existing_key_and_clears_old_driver,
        test_attach_pose_drivers_creates_rotation_diff,
        test_attach_pose_drivers_ignores_missing_targets,
        test_attach_pose_drivers_rejects_non_positive_max_angle,
        test_anatomical_taper_zero_at_joints_peak_at_center,
        test_anatomical_taper_spans_multi_segment_chain,
        test_directional_bias_favors_anatomical_side,
        test_apply_muscle_bake_smooth_iterations_blends_edges,
        test_pose_driver_exposes_editable_bulge_scale,
        test_settings_drive_by_pose_defaults_true,
        test_collapse_weights_preserves_skeletal_without_ancestor_leak,
        test_contraction_axis_opposite_signs_for_antagonists,
        test_pose_driver_antagonist_exclusivity_real_blender,
        test_deltoid_shoulder_cap_placement,
        test_contraction_axis_humanrig_knee_ankle_shoulder,
        test_pose_drivers_squat_and_athletic_activation_real_blender,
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
