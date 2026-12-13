import unreal

PATH = "/Game/Blueprints/BP_HealthPickup"


def components(blueprint):
    """(variable name, template) for every component the Blueprint has."""
    subsystem = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
    library = unreal.SubobjectDataBlueprintFunctionLibrary
    found = []
    for handle in subsystem.k2_gather_subobject_data_for_blueprint(blueprint):
        data = library.get_data(handle)
        template = library.get_object_for_blueprint(data, blueprint)
        if isinstance(template, unreal.ActorComponent):
            found.append((str(library.get_variable_name(data)), template))
    return found


def check(answer):
    if not unreal.EditorAssetLibrary.does_asset_exist(PATH):
        return False, f"no asset at {PATH}"
    blueprint = unreal.load_asset(PATH)
    if not isinstance(blueprint, unreal.Blueprint):
        return False, f"{PATH} is not a Blueprint"
    # Compile first, so a correct change the agent left uncompiled still counts.
    unreal.BlueprintEditorLibrary.compile_blueprint(blueprint)
    generated = blueprint.generated_class()
    defaults = unreal.get_default_object(generated) if generated else None
    if not isinstance(defaults, unreal.Actor):
        return False, "BP_HealthPickup is not an actor Blueprint"
    found = components(blueprint)
    named = [template for name, template in found if name.lower() == "pickupradius"]
    if len(named) != 1:
        return False, f"{len(named)} components are named PickupRadius (components: {', '.join(sorted(name for name, _ in found))})"
    sphere = named[0]
    if not isinstance(sphere, unreal.SphereComponent):
        return False, f"PickupRadius is a {sphere.get_class().get_name()}, not a sphere collision component"
    scale = sphere.get_editor_property("relative_scale3d")
    radius = sphere.get_editor_property("sphere_radius") * min(abs(scale.x), abs(scale.y), abs(scale.z))
    if abs(radius - 150.0) > 0.5:
        return False, f"PickupRadius has a radius of {radius:g}"
    try:
        heal = defaults.get_editor_property("HealAmount")
    except Exception:
        return False, "BP_HealthPickup has no HealAmount variable"
    if not isinstance(heal, float):
        return False, f"HealAmount is of type {type(heal).__name__}, not float"
    if abs(heal - 25.0) > 1e-3:
        return False, f"HealAmount defaults to {heal:g}"
    return True, "BP_HealthPickup has a PickupRadius sphere of radius 150 and a float HealAmount defaulting to 25"
