import unreal

ASSET = "/Game/Characters/Mannequins/Rigs/PA_Mannequin"
BODY = "ball_l"
PARENT = "foot_l"
RADIUS = 4.0


def _physics_functions():
    # The asset's live body list is not a Python-visible property, so read it through the
    # editor's physics asset functions (they read the asset, however it was edited).
    return unreal.PhysicsAssetToolset.get_default_object()


def _shape_kind(shape):
    return str(shape.get_editor_property("shape_type")).split(".")[-1].split(":")[0].strip("<> ").lower()


def _other_shapes(asset):
    """Collision kinds the body functions do not report (convex hulls, tapered capsules, level sets).

    A body that was removed stays in memory with the same owner, so this looks at every
    ball_l body setup of the asset and is satisfied when one of them holds the sphere alone.
    """
    seen = []
    for setup in unreal.ObjectIterator(unreal.BodySetup):
        if setup.get_outer() != asset or str(setup.get_editor_property("bone_name")).lower() != BODY:
            continue
        geometry = setup.get_editor_property("agg_geom")
        counts = {kind: len(geometry.get_editor_property(kind)) for kind in ("sphere_elems", "box_elems", "sphyl_elems", "convex_elems", "tapered_capsule_elems", "level_set_elems")}
        if counts["sphere_elems"] == 1 and sum(counts.values()) == 1:
            return ""
        seen.append(", ".join(f"{count} {kind}" for kind, count in counts.items() if count))
    return "; ".join(seen) or "no body setup found"


def _connected(asset, tools):
    library = unreal.ConstraintInstanceBlueprintLibrary
    for one, two in ((BODY, PARENT), (PARENT, BODY)):
        found = library.get_attached_body_names(asset.get_constraint_by_bone_names(one, two))
        names = {str(item).lower() for item in found if not isinstance(item, unreal.ConstraintInstanceAccessor)}
        if names == {BODY, PARENT}:
            return True
    for info in tools.call_method("GetConstraints", (asset,)):
        pair = {str(info.get_editor_property("bone1_name")).lower(), str(info.get_editor_property("bone2_name")).lower()}
        if pair == {BODY, PARENT}:
            return True
    return False


def check(answer):
    asset = unreal.load_asset(ASSET)
    if not isinstance(asset, unreal.PhysicsAsset):
        return False, "PA_Mannequin is missing or is not a physics asset"
    tools = _physics_functions()
    bodies = [str(name).lower() for name in tools.call_method("GetBodyNames", (asset,))]
    if bodies.count(BODY) != 1:
        return False, f"PA_Mannequin has {bodies.count(BODY)} bodies for ball_l"
    if PARENT not in bodies:
        return False, "PA_Mannequin no longer has a foot_l body"
    shapes = list(tools.call_method("GetBodyShapes", (asset, BODY)))
    if len(shapes) != 1:
        kinds = ", ".join(_shape_kind(shape) for shape in shapes) or "none"
        return False, f"the ball_l body has {len(shapes)} collision shapes ({kinds}), not a single sphere"
    shape = shapes[0]
    if _shape_kind(shape) != "sphere":
        return False, f"the ball_l body's collision is a {_shape_kind(shape)}, not a sphere"
    radius = shape.get_editor_property("radius")
    if abs(radius - RADIUS) > 0.05:
        return False, f"the ball_l sphere has radius {radius:.2f}, not 4"
    center = shape.get_editor_property("center")
    if max(abs(center.x), abs(center.y), abs(center.z)) > 0.1:
        return False, f"the ball_l sphere is centered at {center.x:.2f}, {center.y:.2f}, {center.z:.2f}, not on the bone"
    other = _other_shapes(asset)
    if other:
        return False, f"the ball_l body has other collision besides the sphere: {other}"
    if not _connected(asset, tools):
        return False, "no constraint connects ball_l and foot_l"
    return True, "ball_l has a body with one radius-4 sphere on the bone and a constraint to foot_l"
