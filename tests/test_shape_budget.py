# Deterministic headless test of the FlexForge shape key budget.
# Runs inside Blender: the score/vram helpers are pure, rank and policy run on
# real meshes with real shape keys, drivers and custom properties.

import math
import sys
import traceback
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

import bpy  # noqa: E402

from flexforge import engine_budget, shape_budget  # noqa: E402


def _make_mesh(name):
    """A four-vertex mesh object linked to the scene, active and selected."""
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(
        [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (2.0, 0.0, 0.0), (3.0, 0.0, 0.0)],
        [],
        [(0, 1, 2, 3)],
    )
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    for other in bpy.context.view_layer.objects:
        other.select_set(False)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    return obj, mesh


def _drop(obj, mesh):
    """Remove the test object and its mesh from the file."""
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.meshes.remove(mesh)


def _add_key(obj, name, offsets):
    """Add a shape key moving vertex i by offsets[i] along X from the basis."""
    key = obj.shape_key_add(name=name, from_mix=False)
    for index, offset in enumerate(offsets):
        basis = obj.data.vertices[index].co
        key.data[index].co = (basis[0] + offset, basis[1], basis[2])
    return key


def _ranked_mesh(name):
    """Mesh with Basis and three flexforge_* keys of growing displacement."""
    obj, mesh = _make_mesh(name)
    obj.shape_key_add(name="Basis", from_mix=False)
    _add_key(obj, "flexforge_big", (2.0, 2.0, 2.0, 2.0))
    _add_key(obj, "flexforge_mid", (1.0, 1.0, 0.0, 0.0))
    _add_key(obj, "flexforge_small", (0.1, 0.0, 0.0, 0.0))
    return obj, mesh


def test_score_shape_key_zero_delta():
    basis = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0)]
    assert shape_budget.score_shape_key(basis, list(basis)) == 0.0
    assert shape_budget.score_shape_key([], []) == 0.0
    # A displacement under the epsilon does not count as a displaced vertex.
    assert shape_budget.score_shape_key([(0.0, 0.0, 0.0)], [(1e-9, 0.0, 0.0)]) == 0.0


def test_score_shape_key_displaced_formula():
    basis = [(0.0, 0.0, 0.0)] * 4
    key = [(1.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 0.0)]
    # max_displacement 1.0 * sqrt(3 displaced vertices) * range 1.0
    assert abs(shape_budget.score_shape_key(basis, key) - math.sqrt(3)) < 1e-9
    assert abs(shape_budget.score_shape_key(basis, key, 0.5) - 0.5 * math.sqrt(3)) < 1e-9
    # The longest displacement dominates, the count only scales by sqrt.
    wide = [(0.0, 0.0, 0.0), (0.0, 0.0, 0.0)]
    wide_key = [(3.0, 0.0, 0.0), (1.0, 0.0, 0.0)]
    assert abs(shape_budget.score_shape_key(wide, wide_key) - 3.0 * math.sqrt(2)) < 1e-9


def test_score_shape_key_non_finite_guard():
    nan = float("nan")
    inf = float("inf")
    basis = [(0.0, 0.0, 0.0), (nan, 0.0, 0.0), (0.0, 0.0, 0.0)]
    key = [(2.0, 0.0, 0.0), (2.0, 0.0, 0.0), (inf, 0.0, 0.0)]
    # Only the first vertex has finite coordinates on both sides.
    assert abs(shape_budget.score_shape_key(basis, key) - 2.0) < 1e-9
    assert shape_budget.score_shape_key([(nan, 0.0, 0.0)], [(inf, 0.0, 0.0)]) == 0.0
    assert shape_budget.score_shape_key([(0.0, 0.0, 0.0)], [(1.0, 0.0, 0.0)], nan) == 0.0
    assert shape_budget.score_shape_key([(0.0, 0.0, 0.0)], [(1.0, 0.0, 0.0)], inf) == 0.0


def test_score_shape_key_pose_range_guard():
    basis = [(0.0, 0.0, 0.0)]
    key = [(1.0, 0.0, 0.0)]
    assert shape_budget.score_shape_key(basis, key, 0.0) == 0.0
    assert shape_budget.score_shape_key(basis, key, -2.0) == 0.0
    assert shape_budget.score_shape_key(basis, key, "not a number") == 0.0


def test_estimate_blendshape_vram_bytes():
    assert shape_budget.estimate_blendshape_vram_bytes(1000, 3) == 36000
    assert shape_budget.estimate_blendshape_vram_bytes(10.9, 2) == 240
    assert shape_budget.estimate_blendshape_vram_bytes(0, 5) == 0
    assert shape_budget.estimate_blendshape_vram_bytes(500, 0) == 0
    assert shape_budget.estimate_blendshape_vram_bytes(-5, 3) == 0
    assert shape_budget.estimate_blendshape_vram_bytes(500, -3) == 0


def test_rank_shape_keys_descending():
    obj, mesh = _ranked_mesh("flexforge_rank")
    try:
        _add_key(obj, "flexforge_Basis", (0.5, 0.0, 0.0, 0.0))
        obj.shape_key_add(name="jaw", from_mix=False)
        ranked = shape_budget.rank_shape_keys(obj)
        names = [entry["name"] for entry in ranked]
        assert names == ["flexforge_big", "flexforge_mid", "flexforge_small"], names
        assert ranked[0]["score"] > ranked[1]["score"] > ranked[2]["score"], ranked
        assert ranked[0]["vram_bytes"] == 4 * 12, ranked[0]
        assert ranked[0]["muted"] is False, ranked[0]
        # active_ranges lifts the score of the given key only.
        lifted = shape_budget.rank_shape_keys(
            obj, active_ranges={"flexforge_small": 100.0}
        )
        assert lifted[0]["name"] == "flexforge_small", lifted
    finally:
        _drop(obj, mesh)


def test_apply_shape_key_policy_report_leaves_keys_alone():
    obj, mesh = _ranked_mesh("flexforge_policy_report")
    try:
        obj["flexforge_big_scale"] = 1.0
        report = shape_budget.apply_shape_key_policy(obj, 1, policy="REPORT")
        names = [block.name for block in obj.data.shape_keys.key_blocks]
        assert names == ["Basis", "flexforge_big", "flexforge_mid", "flexforge_small"], names
        assert report["policy"] == "REPORT", report
        assert report["total_keys"] == 3, report
        assert report["kept"] == ["flexforge_big"], report
        assert report["excess"] == ["flexforge_mid", "flexforge_small"], report
        assert report["muted"] == 0, report
        assert report["pruned"] == 0, report
        assert report["vram_bytes"] == 4 * 12 * 3, report
        assert obj.data.shape_keys.key_blocks["flexforge_small"].mute is False
        assert obj["flexforge_big_scale"] == 1.0
    finally:
        _drop(obj, mesh)


def test_apply_shape_key_policy_mute():
    obj, mesh = _ranked_mesh("flexforge_policy_mute")
    try:
        report = shape_budget.apply_shape_key_policy(obj, 2, policy="MUTE")
        blocks = obj.data.shape_keys.key_blocks
        assert len(blocks) == 4, [block.name for block in blocks]
        assert blocks["flexforge_big"].mute is False
        assert blocks["flexforge_mid"].mute is False
        assert blocks["flexforge_small"].mute is True
        assert report["kept"] == ["flexforge_big", "flexforge_mid"], report
        assert report["excess"] == ["flexforge_small"], report
        assert report["muted"] == 1, report
        assert report["pruned"] == 0, report
        assert report["vram_bytes"] == 4 * 12 * 3, report
        # A wider cap unmutes what MUTE had muted.
        shape_budget.apply_shape_key_policy(obj, 3, policy="MUTE")
        assert blocks["flexforge_small"].mute is False
    finally:
        _drop(obj, mesh)


def test_apply_shape_key_policy_prune():
    obj, mesh = _ranked_mesh("flexforge_policy_prune")
    try:
        obj.shape_key_add(name="jaw", from_mix=False)
        obj["flexforge_big_scale"] = 1.0
        obj["flexforge_mid_scale"] = 1.0
        obj["flexforge_small_scale"] = 1.0
        obj.data.shape_keys.key_blocks["flexforge_small"].driver_add("value")
        report = shape_budget.apply_shape_key_policy(obj, 1, policy="PRUNE")
        names = [block.name for block in obj.data.shape_keys.key_blocks]
        assert names == ["Basis", "flexforge_big", "jaw"], names
        assert report["kept"] == ["flexforge_big"], report
        assert report["excess"] == ["flexforge_mid", "flexforge_small"], report
        assert report["pruned"] == 2, report
        assert report["muted"] == 0, report
        assert report["vram_bytes"] == 4 * 12 * 1, report
        assert "flexforge_big_scale" in obj
        assert "flexforge_small_scale" not in obj, list(obj.keys())
        assert "flexforge_mid_scale" not in obj, list(obj.keys())
        drivers = getattr(obj.data.shape_keys.animation_data, "drivers", []) or []
        assert len(drivers) == 0, [driver.data_path for driver in drivers]
    finally:
        _drop(obj, mesh)


def test_apply_shape_key_policy_rejects_unknown_policy():
    obj, mesh = _make_mesh("flexforge_policy_bad")
    try:
        obj.shape_key_add(name="Basis", from_mix=False)
        error = None
        try:
            shape_budget.apply_shape_key_policy(obj, 1, policy="BOGUS")
        except ValueError as exception:
            error = exception
        assert error is not None, "expected ValueError with policy='BOGUS'"
        assert str(error) == "Unknown shape policy: 'BOGUS'", str(error)
    finally:
        _drop(obj, mesh)


def test_apply_engine_budget_mute():
    obj, mesh = _ranked_mesh("flexforge_budget_mute")
    try:
        result = engine_budget.apply_engine_budget(
            obj, max_shape_keys=2, lod=1, shape_policy="MUTE"
        )
        report = result["report"]
        assert report["shape_keys"] == 3, report
        assert report["drivers"] == 0, report
        assert report["scripted_python_drivers"] == 0, report
        assert report["vram_bytes"] == 4 * 12 * 3, report
        assert result["shape_policy"]["policy"] == "MUTE", result["shape_policy"]
        assert result["shape_policy"]["muted"] == 1, result["shape_policy"]
        assert obj.data.shape_keys.key_blocks["flexforge_small"].mute is True
        assert obj.data.shape_keys.key_blocks["flexforge_big"].mute is False
        message = engine_budget.budget_message(report)
        assert message.endswith("drivers=0 scripted=0 vram_bytes=144"), message
    finally:
        _drop(obj, mesh)


def test_apply_engine_budget_prune():
    obj, mesh = _ranked_mesh("flexforge_budget_prune")
    try:
        result = engine_budget.apply_engine_budget(
            obj, max_shape_keys=2, lod=1, shape_policy="PRUNE"
        )
        names = [block.name for block in obj.data.shape_keys.key_blocks]
        assert names == ["Basis", "flexforge_big", "flexforge_mid"], names
        assert result["report"]["shape_keys"] == 2, result["report"]
        assert result["report"]["vram_bytes"] == 4 * 12 * 2, result["report"]
        assert result["shape_policy"]["pruned"] == 1, result["shape_policy"]
        assert result["shape_policy"]["vram_bytes"] == 4 * 12 * 2, result["shape_policy"]
    finally:
        _drop(obj, mesh)


def test_apply_engine_budget_rejects_unknown_shape_policy():
    obj, mesh = _ranked_mesh("flexforge_budget_bad_policy")
    try:
        error = None
        try:
            engine_budget.apply_engine_budget(obj, shape_policy="BOGUS")
        except engine_budget.BudgetError as exception:
            error = exception
        assert error is not None, "expected BudgetError with shape_policy='BOGUS'"
        assert "Unknown shape policy" in str(error), str(error)
        # Nothing was pruned: the mesh still has all three keys.
        assert len(obj.data.shape_keys.key_blocks) == 4
    finally:
        _drop(obj, mesh)


def _main():
    tests = [
        test_score_shape_key_zero_delta,
        test_score_shape_key_displaced_formula,
        test_score_shape_key_non_finite_guard,
        test_score_shape_key_pose_range_guard,
        test_estimate_blendshape_vram_bytes,
        test_rank_shape_keys_descending,
        test_apply_shape_key_policy_report_leaves_keys_alone,
        test_apply_shape_key_policy_mute,
        test_apply_shape_key_policy_prune,
        test_apply_shape_key_policy_rejects_unknown_policy,
        test_apply_engine_budget_mute,
        test_apply_engine_budget_prune,
        test_apply_engine_budget_rejects_unknown_shape_policy,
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
