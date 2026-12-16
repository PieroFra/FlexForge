# FlexForge - engine budget helper (pure, no bpy objects).
# Reports and fits the budget a game-ready character must respect: influences
# per vertex (default 4), baked shape keys, exported bones, driver costs and
# blendshape VRAM per LOD level. The operator lives here too, at the bottom.

import bpy

from .armatura import armature_of_mesh
from .shape_budget import apply_shape_key_policy, estimate_blendshape_vram_bytes
from .weights import MAX_INFLUENCES_DEFAULT, MAX_INFLUENCES_MIN, WeightsError, budget_report, limit_influences

# Default budgets (game-ready character, LOD1).
DEFAULT_MAX_SHAPE_KEYS = 10
DEFAULT_MAX_BONES = 60

# LOD levels: LOD0 is the hero mesh (unlimited), higher LODs use the caps.
LOD_LEVELS = (0, 1, 2, 3)


class BudgetError(WeightsError):
    """Engine budget domain error, with an English message."""


def lod_budgets(lod, max_shape_keys=DEFAULT_MAX_SHAPE_KEYS, max_bones=DEFAULT_MAX_BONES):
    """Return the (shape_keys, bones) budgets of `lod`; LOD 0 has no cap."""
    if lod not in LOD_LEVELS:
        raise BudgetError("Unknown LOD level %r: expected one of %s." % (lod, LOD_LEVELS))
    if not isinstance(max_shape_keys, int) or isinstance(max_shape_keys, bool) or max_shape_keys < 1:
        raise BudgetError("max_shape_keys must be an int >= 1.")
    if not isinstance(max_bones, int) or isinstance(max_bones, bool) or max_bones < 1:
        raise BudgetError("max_bones must be an int >= 1.")
    if lod == 0:
        return (10 ** 9, 10 ** 9)
    return (max_shape_keys, max_bones)


def engine_budget_report(weights, shape_keys, bones, max_influences=MAX_INFLUENCES_DEFAULT, max_shape_keys=DEFAULT_MAX_SHAPE_KEYS, max_bones=DEFAULT_MAX_BONES, lod=1, drivers=0, scripted_python_drivers=0, vram_bytes=0):
    """Budget report for weights, shape key names, bone names and GPU cost.

    Only the counts of `shape_keys`/`bones` are reported; the LOD caps are
    echoed back for the message.
    """
    if max_influences < MAX_INFLUENCES_MIN:
        raise BudgetError("The maximum number of influences must be at least %d." % MAX_INFLUENCES_MIN)
    shape_keys = list(shape_keys)
    bones = list(bones)
    keys_cap, bones_cap = lod_budgets(lod, max_shape_keys, max_bones)
    base = budget_report(weights, max_influences)
    within = (base["over_budget"] == 0 and len(shape_keys) <= keys_cap
              and len(bones) <= bones_cap)
    return {
        "vertices": base["vertices"],
        "over_budget": base["over_budget"],
        "max_influences": base["max_influences"],
        "shape_keys": len(shape_keys),
        "bones": len(bones),
        "within_budget": within,
        "lod": lod,
        "max_shape_keys": keys_cap,
        "max_bones": bones_cap,
        "drivers": int(drivers),
        "scripted_python_drivers": int(scripted_python_drivers),
        "vram_bytes": int(vram_bytes),
    }


def fit_engine_budget(weights, shape_keys, bones, max_influences=MAX_INFLUENCES_DEFAULT, max_shape_keys=DEFAULT_MAX_SHAPE_KEYS, max_bones=DEFAULT_MAX_BONES, lod=1):
    """Fit weights, keys and bones to the LOD budget; never mutates the inputs.

    Returns {weights, shape_keys, bones, report} with the fitted report.
    """
    if not isinstance(max_influences, int) or isinstance(max_influences, bool) or max_influences < MAX_INFLUENCES_MIN:
        raise BudgetError("The maximum number of influences must be at least %d." % MAX_INFLUENCES_MIN)
    shape_keys = list(shape_keys)
    bones = list(bones)
    keys_cap, bones_cap = lod_budgets(lod, max_shape_keys, max_bones)
    fitted_weights = limit_influences(weights, max_influences)
    fitted_keys = shape_keys[:keys_cap]
    fitted_bones = bones[:bones_cap]
    report = engine_budget_report(
        fitted_weights, fitted_keys, fitted_bones,
        max_influences, max_shape_keys, max_bones, lod,
    )
    return {
        "weights": fitted_weights,
        "shape_keys": fitted_keys,
        "bones": fitted_bones,
        "report": report,
    }


def budget_message(report):
    """Engine budget summary line, in English and unambiguous."""
    message = (
        "FlexForge - budget: vertices=%d over_budget=%d max_influences=%d "
        "shape_keys=%d/%d bones=%d/%d within_budget=%s lod=%d"
        % (
            report["vertices"],
            report["over_budget"],
            report["max_influences"],
            report["shape_keys"],
            report["max_shape_keys"],
            report["bones"],
            report["max_bones"],
            "yes" if report["within_budget"] else "no",
            report["lod"],
        )
    )
    if report.get("drivers") or report.get("vram_bytes"):
        message += " drivers=%d scripted=%d vram_bytes=%d" % (
            report.get("drivers", 0),
            report.get("scripted_python_drivers", 0),
            report.get("vram_bytes", 0),
        )
    return message


def _flexforge_keys(obj):
    """Baked FlexForge shape key names of a mesh (flexforge_* minus Basis)."""
    keys = []
    shape_keys = getattr(getattr(obj, "data", None), "shape_keys", None)
    if shape_keys is None:
        return keys
    for kb in getattr(shape_keys, "key_blocks", ()):
        name = str(getattr(kb, "name", ""))
        if name.startswith("flexforge_") and name != "flexforge_Basis":
            keys.append(name)
    return keys


def _driver_costs(obj):
    """Driver counts of a mesh; zeroes until muscle_drivers exposes them."""
    try:
        from .muscle_drivers import count_driver_costs
    except ImportError:
        return {"drivers": 0, "scripted_python_drivers": 0, "simple_drivers": 0}
    return count_driver_costs(obj)


def apply_engine_budget(obj, max_influences=MAX_INFLUENCES_DEFAULT, max_shape_keys=DEFAULT_MAX_SHAPE_KEYS, max_bones=DEFAULT_MAX_BONES, lod=1, armature=None, shape_policy="REPORT"):
    """Apply the LOD budget to a mesh and return the fitted report.

    Fits the live weights, the flexforge_* keys and the deform bones of the
    (optional) armature and writes the limited weights back. The keys follow
    `shape_policy`: REPORT ranks only, MUTE/PRUNE act over the LOD cap.
    """
    from .weights import read_weights, write_weights

    armature = armature if armature is not None else armature_of_mesh(obj)
    deform_bones = getattr(getattr(armature, "data", None), "bones", ()) if armature is not None else ()
    bones = [bone.name for bone in deform_bones if getattr(bone, "use_deform", False)]
    keys_cap, _ = lod_budgets(lod, max_shape_keys, max_bones)
    try:
        policy_report = apply_shape_key_policy(obj, keys_cap, policy=shape_policy)
    except ValueError as error:
        raise BudgetError(str(error))
    weights = read_weights(obj)
    keys = _flexforge_keys(obj)
    result = fit_engine_budget(
        weights, keys, bones,
        max_influences, max_shape_keys, max_bones, lod,
    )
    write_weights(obj, result["weights"])
    driver_costs = _driver_costs(obj)
    num_verts = len(getattr(getattr(obj, "data", None), "vertices", ()) or ())
    result["report"] = engine_budget_report(
        result["weights"], keys, bones,
        max_influences, max_shape_keys, max_bones, lod,
        drivers=driver_costs["drivers"],
        scripted_python_drivers=driver_costs["scripted_python_drivers"],
        vram_bytes=estimate_blendshape_vram_bytes(num_verts, len(keys)),
    )
    result["shape_policy"] = policy_report
    return result


class FLEXFORGE_OT_apply_budget(bpy.types.Operator):
    """Fit the active mesh to the engine budget (LOD) and print the report."""

    bl_idname = "flexforge.apply_budget"
    bl_label = "Apply engine budget"
    bl_description = "Fit the active mesh weights, baked keys and deform bones to the engine budget for the chosen LOD and print the report"
    bl_options = {"REGISTER", "UNDO"}

    max_influences: bpy.props.IntProperty(
        name="Max influences",
        default=MAX_INFLUENCES_DEFAULT,
        min=MAX_INFLUENCES_MIN,
        max=8,
    )
    max_shape_keys: bpy.props.IntProperty(
        name="Max shape keys",
        default=DEFAULT_MAX_SHAPE_KEYS,
        min=1,
        max=64,
    )
    max_bones: bpy.props.IntProperty(
        name="Max bones",
        default=DEFAULT_MAX_BONES,
        min=1,
        max=256,
    )
    lod: bpy.props.EnumProperty(
        name="LOD",
        description="LOD level: 0 is the hero mesh (no cap), higher LODs shrink the budget",
        items=(
            ("0", "LOD 0 (hero)", ""),
            ("1", "LOD 1", ""),
            ("2", "LOD 2", ""),
            ("3", "LOD 3", ""),
        ),
        default="1",
    )
    shape_policy: bpy.props.EnumProperty(
        name="Shape policy",
        description="What to do with the flexforge_* keys over the LOD cap",
        items=(
            ("REPORT", "Report only", ""),
            ("MUTE", "Mute excess keys", ""),
            ("PRUNE", "Prune excess keys (keep top-K)", ""),
        ),
        default="REPORT",
    )

    def execute(self, context):
        obj = context.view_layer.objects.active
        if obj is None or obj.type != "MESH":
            self.report({"ERROR"}, "An active mesh is required: select the object and try again.")
            return {"CANCELLED"}
        try:
            lod_level = int(getattr(self, "lod", "1"))
        except (TypeError, ValueError):
            lod_level = 1
        try:
            result = apply_engine_budget(
                obj,
                getattr(self, "max_influences", MAX_INFLUENCES_DEFAULT),
                getattr(self, "max_shape_keys", DEFAULT_MAX_SHAPE_KEYS),
                getattr(self, "max_bones", DEFAULT_MAX_BONES),
                lod_level,
                shape_policy=getattr(self, "shape_policy", "REPORT"),
            )
        except WeightsError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        message = budget_message(result["report"])
        print(message)
        self.report({"INFO"}, message)
        return {"FINISHED"}
