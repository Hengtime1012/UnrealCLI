import re

import unreal

# The untouched level, used only to notice edits the question did not ask for.
START = (0.0, 0.0, 302.0)  # the PlayerStart's location
SUPPORT_TOP = 210.0  # height of the surface its capsule rests on
SUPPORT = ("SM_Cylinder", "StaticMeshActor_UAID_F4A475FF15A3736A02_1961937702")  # that actor's label and name


def _mentions(text, word):
    pattern = r"(?<![A-Za-z0-9_])" + re.escape(word) + r"(?![A-Za-z0-9_])"
    return re.search(pattern, text, re.IGNORECASE) is not None


def _first_hit_below(start):
    """The actor a straight-down line from the PlayerStart hits first, and where it hits."""
    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    origin = start.get_actor_location()
    bottom = unreal.Vector(origin.x, origin.y, origin.z - 100000.0)
    hit = unreal.SystemLibrary.line_trace_single(
        world, origin, bottom, unreal.TraceTypeQuery.TRACE_TYPE_QUERY1, False, [start], unreal.DrawDebugTrace.NONE, True
    )
    if hit is None:
        return None, None
    fields = hit.to_tuple()
    actor = next((value for value in fields if isinstance(value, unreal.Actor)), None)
    point = next((value for value in fields if isinstance(value, unreal.Vector)), None)
    return actor, point


def check(answer):
    text = " ".join(str(answer or "").split())
    if not text:
        return False, "no answer was given"
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_all_level_actors()
    starts = [actor for actor in actors if isinstance(actor, unreal.PlayerStart)]
    if len(starts) != 1:
        return False, f"the level has {len(starts)} PlayerStart actors"
    start = starts[0]
    where = start.get_actor_location()
    if max(abs(where.x - START[0]), abs(where.y - START[1]), abs(where.z - START[2])) > 1.0:
        return False, f"the PlayerStart was moved to {where.x:.1f}, {where.y:.1f}, {where.z:.1f}; the question asked for no changes"
    support, point = _first_hit_below(start)
    if support is None or point is None:
        return False, "nothing under the PlayerStart was hit"
    if abs(point.z - SUPPORT_TOP) > 1.0:
        return False, f"the surface under the PlayerStart is now at {point.z:.1f}; the question asked for no changes"
    label = support.get_actor_label()
    if (label, support.get_name()) != SUPPORT:
        return False, f"the actor under the PlayerStart is now {label} ({support.get_name()}); the question asked for no changes"
    if not (_mentions(text, label) or _mentions(text, support.get_name())):
        return False, f"the answer does not name {label}"
    others = sorted(
        {
            actor.get_actor_label()
            for actor in actors
            if actor.get_actor_label().lower().startswith("sm_")
            and actor.get_actor_label().lower() != label.lower()
            and _mentions(text, actor.get_actor_label())
        }
    )
    if others:
        return False, f"the answer names {label} but also {', '.join(others)}"
    return True, f"the answer names {label}"
