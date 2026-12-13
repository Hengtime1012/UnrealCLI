import re

import unreal

ACTION = "/Game/Input/Actions/IA_Jump"

DASHES = chr(0x2013) + chr(0x2014)
QUOTES = (chr(0x2018), chr(0x2019))
# A clause that says a controller is NOT one of them uses one of these words.
NEGATION = re.compile(
    r"\b(not|no|never|neither|nor|none|without|lacks?|lacking|except|excluding|excluded|exclude|missing|"
    r"cannot|isn't|aren't|doesn't|don't|didn't|hasn't|haven't|won't|can't)\b|n't\b"
)
# A controller that must stay out of the answer may also be explained away with "unlike" ...
EXCLUSION = re.compile(NEGATION.pattern + r"|\bunlike\b")
# ... or with "only" or "instead" after its name ("X only adds IMC_Combat"), but not before it ("only these: ... X").
AFTERWARD = re.compile(r"\b(only|instead)\b")
# Sentences.
SENTENCE = re.compile(r"\.(?=\s|$)|[;!?\n]")
# Also cut at colons, dashes, brackets, commas and contrast words: one list item or short clause each.
FINE = re.compile(
    SENTENCE.pattern + r"|[:()\[\]{},]|\s[-" + DASHES + r"]+\s|[" + DASHES + r"]|\b(?:but|while|whereas|although|however)\b"
)
BRACKETED = re.compile(r"[(\[{]([^()\[\]{}]*)[)\]}]")


def _normal(text):
    text = str(text or "")
    for quote in QUOTES:
        text = text.replace(quote, "'")
    return text.lower()


def _compact(text):
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def _parts(text, splitter):
    return [part for part in splitter.split(text) if part and part.strip()]


def _units(text):
    """Each sentence with its bracketed asides taken out, and each aside on its own."""
    units = []
    for sentence in _parts(text, SENTENCE):
        asides = []
        body = sentence
        while True:
            found = BRACKETED.search(body)
            if not found:
                break
            asides.append(found.group(1))
            body = body[: found.start()] + " " + body[found.end():]
        units.append(re.sub(r"[()\[\]{}]", " ", body))
        units.extend(asides)
    return [unit for unit in units if unit.strip()]


def _keys(name):
    """Strong key (the asset name without BP_), its variant word, and a prefix of that word."""
    strong = _compact(name)
    if strong.startswith("bp") and not strong.startswith("bpi"):
        strong = strong[2:]
    variant = strong.replace("playercontroller", "").replace("controller", "")
    weak = variant[: max(6, len(variant) - 3)] if variant else strong
    return strong, variant, weak


def asserted_expected(answer, name):
    """True if some clause names this controller without negating it."""
    strong, _variant, weak = _keys(name)
    for sentence in _parts(_normal(answer), SENTENCE):
        has_controller_word = "controller" in _compact(sentence)
        for fine in _parts(sentence, FINE):
            if NEGATION.search(fine):
                continue
            flat = _compact(fine)
            if strong in flat:
                return True
            # Plain words ("the third-person, platforming and side-scrolling player controllers").
            if weak and weak in flat and has_controller_word and "character" not in flat:
                return True
    return False


def _names_excluded(unit, strong, variant, weak):
    flat = _compact(unit)
    if strong in flat or (variant and variant + "controller" in flat):
        return True
    if weak and "controller" in flat:
        for fine in _parts(unit, FINE):
            small = _compact(fine)
            if weak in small and "imc" not in small and "context" not in small and "character" not in small:
                return True
    return False


def asserted_excluded(answer, name):
    """True if a sentence (or an aside) names this controller as one of them, not explained away."""
    strong, variant, weak = _keys(name)
    for unit in _units(_normal(answer)):
        if EXCLUSION.search(unit):
            continue
        cue = AFTERWARD.search(unit)
        if cue and _names_excluded(unit[: cue.start()], strong, variant, weak):
            continue
        if _names_excluded(unit, strong, variant, weak):
            return True
    return False


def _registry():
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    try:
        registry.wait_for_completion()
    except Exception:
        pass
    return registry


def _assets(registry, package, class_package, class_name):
    found = registry.get_assets(
        unreal.ARFilter(
            package_paths=[package],
            recursive_paths=True,
            class_paths=[unreal.TopLevelAssetPath(class_package, class_name)],
            recursive_classes=True,
        )
    )
    return list(found)


def _dependencies(registry, package):
    options = unreal.AssetRegistryDependencyOptions(
        include_soft_package_references=True,
        include_hard_package_references=True,
        include_searchable_names=False,
        include_soft_management_references=False,
        include_hard_management_references=False,
    )
    return {str(name) for name in (registry.get_dependencies(package, options) or [])}


def _mapped_actions(context):
    try:
        mappings = context.get_editor_property("default_key_mappings").get_editor_property("mappings")
    except Exception:
        mappings = context.get_editor_property("mappings")
    actions = set()
    for mapping in mappings:
        action = mapping.get_editor_property("action")
        if action:
            actions.add(action.get_outermost().get_name())
    return actions


def _player_controllers(registry):
    """Blueprint packages whose class is a player controller, by package."""
    base = unreal.PlayerController.static_class()
    found = {}
    for data in _assets(registry, "/Game", "/Script/Engine", "Blueprint"):
        parent = " ".join(str(data.get_tag_value(tag) or "") for tag in ("ParentClass", "NativeParentClass"))
        if "controller" not in parent.lower():
            continue
        package = str(data.package_name)
        generated = unreal.EditorAssetLibrary.load_blueprint_class(package)
        if generated and unreal.MathLibrary.class_is_child_of(generated, base):
            found[package] = str(data.asset_name)
    return found


def check(answer):
    # Read what the task left unsaved before this check loads anything itself.
    dirty_now = {package.get_name() for package in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()}
    registry = _registry()
    if not registry.get_assets_by_package_name(ACTION):
        return False, f"{ACTION} is missing from the project"
    contexts = {str(data.package_name) for data in _assets(registry, "/Game", "/Script/EnhancedInput", "InputMappingContext")}
    controllers = _player_controllers(registry)
    if not controllers:
        return False, "the project has no player controller Blueprints"

    changed = sorted(dirty_now & ({ACTION} | contexts | set(controllers)))
    if changed:
        return False, f"the question was read-only, but these assets were changed: {', '.join(changed)}"

    jump_contexts = {package for package in contexts if ACTION in _mapped_actions(unreal.load_asset(package))}
    expected = sorted(name for package, name in controllers.items() if _dependencies(registry, package) & jump_contexts)
    others = sorted(name for name in controllers.values() if name not in expected)
    if not expected:
        return False, "no player controller adds a mapping context with the jump action; the project is not as expected"

    missing = [name for name in expected if not asserted_expected(answer, name)]
    extra = [name for name in others if asserted_excluded(answer, name)]
    if missing or extra:
        problems = []
        if missing:
            problems.append(f"missing {', '.join(missing)}")
        if extra:
            problems.append(f"wrongly includes {', '.join(extra)}")
        return False, f"{'; '.join(problems)} (expected {', '.join(expected)})"
    return True, f"named {', '.join(expected)} and none of {', '.join(others) or 'the others'}"
