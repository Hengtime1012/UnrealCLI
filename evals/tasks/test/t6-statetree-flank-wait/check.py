import re
import unreal

TREE = "/Game/Variant_Combat/Blueprints/AI/ST_CombatEnemy"
STATE = "Wait After Flank"
DURATION, DEVIATION = 1.5, 0.5
# The other states' Delay tasks as the sandbox ships them; the edit must not spill onto them.
OTHER_DELAYS = {
    "Default": (1.0, 0.0),
    "Idling": (0.5, 0.2),
    "Wait After Evasion": (0.3, 0.2),
    "Wait after Landing": (0.3, 0.2),
    "Wait After Melee": (0.5, 0.25),
}


def _editor_data(tree):
    for data in unreal.ObjectIterator(unreal.StateTreeEditorData):
        if data.get_outer() == tree:
            return data
    return unreal.find_object(None, tree.get_path_name() + ":StateTreeEditorData_0")


def _states(state, found):
    found.append(state)
    for child in state.get_editor_property("children"):
        _states(child, found)
    return found


def _field(text, name):
    match = re.search(r"\b" + name + r"=([^,)]+)", text)
    return match.group(1).strip() if match else None


def _delays(state):
    found = []
    for task in state.get_editor_property("tasks"):
        node = task.get_editor_property("node")
        kind = node.get_struct_type() if node else None
        if kind is not None and kind.get_name() == "StateTreeDelayTask":
            found.append(task)
    return found


def check(answer):
    tree = unreal.load_asset(TREE)
    data = _editor_data(tree) if tree else None
    if data is None:
        return False, f"could not read the editor data of {TREE}"
    states = []
    for root in data.get_editor_property("sub_trees"):
        _states(root, states)
    for state in states:
        name = str(state.get_editor_property("name"))
        if name not in OTHER_DELAYS:
            continue
        for task in _delays(state):
            text = task.get_editor_property("instance").export_text()
            pair = (float(_field(text, "Duration") or -1), float(_field(text, "RandomDeviation") or -1))
            if any(abs(a - b) > 0.001 for a, b in zip(pair, OTHER_DELAYS[name])):
                return False, f"the {name} state's delay was changed too ({pair[0]:g} s, deviation {pair[1]:g} s)"
    named = [s for s in states if str(s.get_editor_property("name")) == STATE]
    if len(named) != 1:
        return False, f"{len(named)} states are named {STATE}"
    delays = _delays(named[0])
    if len(delays) != 1:
        return False, f"the {STATE} state has {len(delays)} Delay tasks"
    node_text = delays[0].get_editor_property("node").export_text()
    if (_field(node_text, "bTaskEnabled") or "True").lower() == "false":
        return False, f"the Delay task in {STATE} is disabled"
    text = delays[0].get_editor_property("instance").export_text()
    duration, deviation, forever = _field(text, "Duration"), _field(text, "RandomDeviation"), _field(text, "bRunForever")
    if duration is None or deviation is None:
        return False, f"could not read the Delay task settings ({text[:200]})"
    if (forever or "False").lower() == "true":
        return False, f"the Delay task in {STATE} runs forever"
    if abs(float(duration) - DURATION) > 0.001 or abs(float(deviation) - DEVIATION) > 0.001:
        return False, f"the Delay task in {STATE} waits {float(duration):g} s with a random deviation of {float(deviation):g} s"
    return True, f"{STATE} waits {float(duration):g} s with a random deviation of {float(deviation):g} s"
