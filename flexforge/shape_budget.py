# FlexForge - baked shape key budget: rank the flexforge_* keys by how much
# they displace the mesh and apply a REPORT / MUTE / PRUNE policy to the keys
# over the LOD cap. No bpy import: the obj passed in is only duck-typed.

import math

KEY_PREFIX = "flexforge_"
BASIS_KEY_NAME = KEY_PREFIX + "Basis"
SHAPE_KEY_POLICIES = ("REPORT", "MUTE", "PRUNE")
# A vertex moved by less than this is not displaced.
DELTA_EPSILON = 1e-6
# Bytes per vertex per blendshape delta on the GPU (3 floats of 4 bytes).
VRAM_BYTES_PER_VERTEX = 12

try:
    from .muscle_drivers import scale_prop_name
except ImportError:  # keep this module importable without the driver module
    def scale_prop_name(key_name):
        """Custom property on the mesh object holding the bulge scale of a key."""
        return "%s_scale" % key_name


def _finite_coordinates(values):
    """Coordinate as a tuple of floats, or None when any value is not finite."""
    try:
        coords = tuple(float(value) for value in values)
    except (TypeError, ValueError):
        return None
    if not coords or not all(math.isfinite(value) for value in coords):
        return None
    return coords


def score_shape_key(basis_coords, key_coords, active_pose_range=1.0):
    """Displacement score of a key: max delta * sqrt(displaced verts) * range.

    Vertices with a non-finite coordinate on either side are skipped. An
    `active_pose_range` that is not finite or not positive scores 0.0.
    """
    try:
        pose_range = float(active_pose_range)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(pose_range) or pose_range <= 0.0:
        return 0.0
    displaced = 0
    longest = 0.0
    for basis, key in zip(basis_coords, key_coords):
        basis_co = _finite_coordinates(basis)
        key_co = _finite_coordinates(key)
        if basis_co is None or key_co is None or len(basis_co) != len(key_co):
            continue
        distance = math.dist(basis_co, key_co)
        if distance > DELTA_EPSILON:
            displaced += 1
            if distance > longest:
                longest = distance
    return float(longest * math.sqrt(displaced) * pose_range)


def estimate_blendshape_vram_bytes(num_verts, num_keys):
    """GPU bytes of `num_keys` blendshapes on a `num_verts` mesh (12 B/delta)."""
    return max(0, int(num_verts)) * VRAM_BYTES_PER_VERTEX * max(0, int(num_keys))


def rank_shape_keys(obj, active_ranges=None):
    """FlexForge keys of a mesh, best score first and ties sorted by name."""
    data = getattr(obj, "data", None)
    shape_keys = getattr(data, "shape_keys", None)
    if shape_keys is None:
        return []
    key_blocks = list(getattr(shape_keys, "key_blocks", ()) or ())
    if not key_blocks:
        return []
    basis_block = next(
        (block for block in key_blocks if getattr(block, "name", "") == "Basis"),
        key_blocks[0],
    )
    basis_coords = [tuple(point.co) for point in getattr(basis_block, "data", ()) or ()]
    if not basis_coords:
        basis_coords = [tuple(vertex.co) for vertex in getattr(data, "vertices", ()) or ()]
    ranges = dict(active_ranges or {})
    ranked = []
    for key_block in key_blocks:
        name = str(getattr(key_block, "name", ""))
        if not name.startswith(KEY_PREFIX) or name == BASIS_KEY_NAME:
            continue
        score = score_shape_key(
            basis_coords,
            [tuple(point.co) for point in getattr(key_block, "data", ()) or ()],
            ranges.get(name, 1.0),
        )
        ranked.append({
            "name": name,
            "score": score,
            "vram_bytes": estimate_blendshape_vram_bytes(len(basis_coords), 1),
            "muted": bool(getattr(key_block, "mute", False)),
        })
    ranked.sort(key=lambda entry: (-entry["score"], entry["name"]))
    return ranked


def _remove_key(obj, key_block, name):
    """Remove a key block with its driver and the `_scale` custom property."""
    try:
        key_block.driver_remove("value")
    except Exception:
        pass
    obj.shape_key_remove(key_block)
    prop = scale_prop_name(name)
    if hasattr(obj, "__contains__") and prop in obj:
        del obj[prop]


def _mute_excess(key_blocks, kept_names, excess_names):
    """Unmute the kept keys, mute the excess ones; return how many got muted."""
    muted = 0
    for key_block in key_blocks:
        name = str(getattr(key_block, "name", ""))
        if name in kept_names:
            key_block.mute = False
        elif name in excess_names:
            key_block.mute = True
            muted += 1
    return muted


def apply_shape_key_policy(obj, max_shape_keys, policy="REPORT", active_ranges=None):
    """Apply REPORT / MUTE / PRUNE to the flexforge_* keys over the cap.

    REPORT only ranks, MUTE mutes the excess keys, PRUNE removes them with
    their driver and the `_scale` property of the object. Keys outside the
    flexforge_ prefix are never touched. Returns the ranked keys, the names
    kept and dropped, the counts and the estimated VRAM of the active keys.
    """
    if policy not in SHAPE_KEY_POLICIES:
        raise ValueError("Unknown shape policy: %r" % (policy,))
    ranked = rank_shape_keys(obj, active_ranges=active_ranges)
    cap = max(0, int(max_shape_keys))
    kept = ranked[:cap]
    excess = ranked[cap:]
    kept_names = {entry["name"] for entry in kept}
    excess_names = {entry["name"] for entry in excess}
    data = getattr(obj, "data", None)
    shape_keys = getattr(data, "shape_keys", None)
    key_blocks = getattr(shape_keys, "key_blocks", None)
    muted = 0
    pruned = 0
    if policy == "MUTE" and key_blocks is not None:
        muted = _mute_excess(key_blocks, kept_names, excess_names)
    elif policy == "PRUNE" and key_blocks is not None:
        for key_block in list(key_blocks):
            name = str(getattr(key_block, "name", ""))
            if name in excess_names:
                _remove_key(obj, key_block, name)
                pruned += 1
    num_verts = len(getattr(data, "vertices", ()) or ())
    active_count = len(kept) if policy == "PRUNE" else len(ranked)
    return {
        "policy": policy,
        "total_keys": len(ranked),
        "kept": [entry["name"] for entry in kept],
        "excess": [entry["name"] for entry in excess],
        "muted": muted,
        "pruned": pruned,
        "vram_bytes": estimate_blendshape_vram_bytes(num_verts, active_count),
        "ranked": ranked,
    }
