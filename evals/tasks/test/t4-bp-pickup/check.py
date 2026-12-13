import unreal

PATH = "/Game/Pickups/BP_HealthPickup"
COMPONENT = "PickupRadius"
VARIABLE = "HealAmount"
RADIUS = 120.0
DEFAULT = 25.0


def _blueprint():
    # Look before loading: loading a missing path leaves an empty package behind in memory.
    found = unreal.find_object(None, PATH + "." + PATH.rsplit("/", 1)[1])
    if found is None and unreal.EditorAssetLibrary.does_asset_exist(PATH):
        try:
            found = unreal.load_asset(PATH)
        except Exception:
            found = None
    return found


def _sphere(blueprint):
    """The template of the component named PickupRadius, and what kind it is."""
    library = unreal.SubobjectDataBlueprintFunctionLibrary
    subsystem = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
    named = []
    for handle in subsystem.k2_gather_subobject_data_for_blueprint(blueprint):
        data = library.get_data(handle)
        if str(library.get_variable_name(data)).lower() == COMPONENT.lower():
            named.append(library.get_object(data))
    return named


def _radius_ok(component):
    radius = float(component.get_editor_property("sphere_radius"))
    if abs(radius - RADIUS) <= 0.5:
        return True, radius
    scale = component.get_editor_property("relative_scale3d")
    smallest = min(abs(scale.x), abs(scale.y), abs(scale.z))
    return abs(radius * smallest - RADIUS) <= 0.5, radius * smallest


def _default(blueprint):
    """The class default of HealAmount, compiling first when the variable is not on the class yet."""
    for attempt in range(2):
        generated = blueprint.generated_class()
        if generated is not None:
            try:
                return True, unreal.get_default_object(generated).get_editor_property(VARIABLE)
            except Exception:
                pass
        if attempt == 0:
            unreal.BlueprintEditorLibrary.compile_blueprint(blueprint)
    return False, None


def check(answer):
    blueprint = _blueprint()
    if blueprint is None:
        return False, f"there is no asset at {PATH}"
    if not isinstance(blueprint, unreal.Blueprint):
        return False, f"{PATH} is a {blueprint.get_class().get_name()}, not a Blueprint"
    generated = blueprint.generated_class()
    if generated is None or not isinstance(unreal.get_default_object(generated), unreal.Actor):
        return False, f"{PATH} is not an Actor Blueprint"
    named = _sphere(blueprint)
    if not named:
        return False, f"the Blueprint has no component called {COMPONENT}"
    spheres = [component for component in named if isinstance(component, unreal.SphereComponent)]
    if not spheres:
        kinds = ", ".join(component.get_class().get_name() if component else "None" for component in named)
        return False, f"{COMPONENT} is a {kinds}, not a sphere collision component"
    ok, radius = _radius_ok(spheres[0])
    if not ok:
        return False, f"{COMPONENT} has a radius of {radius:g}, expected {RADIUS:g}"
    found, value = _default(blueprint)
    if not found:
        return False, f"the Blueprint has no variable called {VARIABLE}"
    if isinstance(value, bool) or not isinstance(value, float):
        return False, f"{VARIABLE} is not a float variable (its default is {value!r})"
    if abs(value - DEFAULT) > 0.001:
        return False, f"{VARIABLE} defaults to {value:g}, expected {DEFAULT:g}"
    return True, f"BP_HealthPickup is an Actor Blueprint with sphere {COMPONENT} of radius {RADIUS:g} and float {VARIABLE} defaulting to {DEFAULT:g}"
