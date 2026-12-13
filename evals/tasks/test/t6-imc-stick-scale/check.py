import re
import unreal

CONTEXT = "/Game/Variant_Combat/Input/IMC_Combat"
ACTION = "IA_Move"
KEY = "Gamepad_Left2D"
WORDS = {"one": 1.0, "two": 2.0, "five": 5.0, "ten": 10.0, "twenty": 20.0, "fifty": 50.0, "hundred": 100.0}


def _numbers(text):
    found = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", text)]
    found += [value for word, value in WORDS.items() if re.search(r"\b" + word + r"\b", text, re.IGNORECASE)]
    return found


def check(answer):
    dirty = {p.get_name() for p in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()}
    if CONTEXT in dirty:
        return False, "IMC_Combat was modified, but the question only asked to read it"
    context = unreal.load_asset(CONTEXT)
    scales = []
    for mapping in context.get_editor_property("default_key_mappings").get_editor_property("mappings"):
        action = mapping.get_editor_property("action")
        key = str(mapping.get_editor_property("key").get_editor_property("key_name"))
        if action is None or action.get_name() != ACTION or key != KEY:
            continue
        for modifier in mapping.get_editor_property("modifiers"):
            if isinstance(modifier, unreal.InputModifierScalar):
                scales.append(modifier.get_editor_property("scalar"))
    if len(scales) != 1:
        return False, f"expected one scale modifier on {ACTION} / {KEY} in IMC_Combat, found {len(scales)}"
    scale = scales[0]
    if abs(scale.x - scale.y) > 1e-6:
        return False, f"the stick scale differs per axis ({scale.x:g}, {scale.y:g}); the question assumes one factor"
    numbers = _numbers(str(answer))
    if not numbers:
        return False, "the answer holds no number"
    if not any(abs(n - scale.x) <= 0.01 for n in numbers):
        return False, f"the answer does not give the scale {scale.x:g} (it gives {', '.join(f'{n:g}' for n in numbers[:6])})"
    return True, f"the answer gives the scale {scale.x:g}"
