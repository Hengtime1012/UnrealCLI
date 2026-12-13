import re

import unreal

MESH = "/Game/LevelPrototyping/Meshes/SM_QuarterCylinder"
LEVEL = "/Game/ThirdPerson/Lvl_ThirdPerson"
LEVEL_ACTORS = "/Game/__ExternalActors__/ThirdPerson/Lvl_ThirdPerson/"
SMALL = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
         "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60}
WORDS = re.compile(r"\b(" + "|".join(TENS) + r")(?:[\s-]+(" + "|".join(SMALL[1:10]) + r"))?\b|\b(" + "|".join(SMALL) + r")\b")


def uses_mesh(actor):
    for component in actor.get_components_by_class(unreal.StaticMeshComponent):
        mesh = component.get_editor_property("static_mesh")
        if mesh is not None and mesh.get_outermost().get_name() == MESH:
            return True
    return False


def truth():
    """Actors in the level that use the mesh: counted in the open level, or in the asset registry if another level is open."""
    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    if world is not None and world.get_outermost().get_name() == LEVEL:
        actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_all_level_actors()
        return sum(1 for actor in actors if uses_mesh(actor)), "the open level"
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    registry.wait_for_completion()
    referencers = registry.get_referencers(MESH, unreal.AssetRegistryDependencyOptions())
    return sum(1 for name in referencers if str(name).startswith(LEVEL_ACTORS)), "the asset registry"


def numbers(text):
    """Whole numbers in the answer, as digits or English words; digits inside names such as SM_Cube20 do not count."""
    found = [int(digits) for digits in re.findall(r"(?<![\w.])(\d+)(?!\w)(?!\.\d)", text)]
    for tens, unit, small in WORDS.findall(text.lower()):
        found.append(TENS[tens] + (SMALL.index(unit) if unit else 0) if tens else SMALL.index(small))
    return found


def check(answer):
    count, source = truth()
    if count <= 0:
        return False, f"could not count the actors that use SM_QuarterCylinder in {source}"
    given = numbers(answer or "")
    if count not in given:
        return False, f"{count} actors use SM_QuarterCylinder ({source}); the answer gives {given or 'no number'}"
    dirty = [package.get_name() for package in unreal.EditorLoadingAndSavingUtils.get_dirty_map_packages()]
    dirty += [package.get_name() for package in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()]
    if dirty:
        return False, f"the answer is right, but the question was read-only and these packages were modified: {', '.join(sorted(dirty)[:5])}"
    return True, f"the answer gives {count}, the number of actors that use SM_QuarterCylinder ({source}), and nothing was modified"
