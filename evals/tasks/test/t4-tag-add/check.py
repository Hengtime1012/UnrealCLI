import os
import re

import unreal

TAG = "Status.Debuff.Burning"


def _registered(name):
    """True when the running editor's tag manager knows the tag."""
    tag = unreal.GameplayTag()
    try:
        tag.import_text(f'(TagName="{name}")')
    except Exception:
        return False
    if not unreal.GameplayTagLibrary.is_gameplay_tag_valid(tag):
        return False
    return bool(unreal.GameplayTagLibrary.matches_tag(tag, tag, False))


def _listed_in_config(name):
    """The project tag ini that declares the tag, if any (a tag written there but not yet loaded)."""
    config = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_config_dir())
    files = [os.path.join(config, "DefaultGameplayTags.ini")]
    tags_dir = os.path.join(config, "Tags")
    if os.path.isdir(tags_dir):
        files += [os.path.join(tags_dir, entry) for entry in sorted(os.listdir(tags_dir)) if entry.lower().endswith(".ini")]
    pattern = re.compile(r'^\s*\+?GameplayTagList\s*=\s*\(\s*Tag\s*=\s*"' + re.escape(name) + r'"', re.IGNORECASE | re.MULTILINE)
    for path in files:
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except OSError:
            continue
        if pattern.search(text):
            return path
    return ""


def check(answer):
    if _registered(TAG):
        return True, f"{TAG} is registered in the editor"
    where = _listed_in_config(TAG)
    if where:
        return True, f"{TAG} is declared in {os.path.basename(where)}"
    return False, f"{TAG} is neither registered in the editor nor declared in a project tag ini"
