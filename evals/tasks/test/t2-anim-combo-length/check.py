import re

import unreal

MONTAGE = "/Game/Variant_Combat/Anims/AM_ComboAttack"
TOLERANCE = 0.05  # seconds: accepts 3.7, 3.67 and 3.667
# A number that is not part of an identifier such as MM_Attack_03; a comma may be the decimal mark.
NUMBER = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?)\s*(milliseconds?|msecs?|ms)?", re.IGNORECASE)


def _seconds_mentioned(answer):
    values = []
    for match in NUMBER.finditer(answer or ""):
        value = float(match.group(1).replace(",", "."))
        values.append(value / 1000.0 if match.group(2) else value)
    return values


def _segment_packages(montage):
    packages = set()
    for track in montage.get_editor_property("slot_anim_tracks"):
        for segment in track.get_editor_property("anim_track").get_editor_property("anim_segments"):
            reference = segment.get_editor_property("anim_reference")
            if reference is not None:
                packages.add(reference.get_outermost().get_name())
    return packages


def check(answer):
    montage = unreal.load_asset(MONTAGE)
    if not isinstance(montage, unreal.AnimMontage):
        return False, "AM_ComboAttack is missing or is not a montage"
    # The question is read-only: the montage and the animations it plays must be unchanged.
    dirty = {package.get_name() for package in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()}
    changed = sorted(({MONTAGE} | _segment_packages(montage)) & dirty)
    if changed:
        return False, "the question was read-only, but these assets were modified: " + ", ".join(changed)
    truth = montage.get_play_length()
    said = _seconds_mentioned(answer)
    if not said:
        return False, f"the answer gives no number (the montage is {truth:.3f} s long)"
    if any(abs(value - truth) <= TOLERANCE for value in said):
        return True, f"the answer gives the montage's length of {truth:.3f} s"
    return False, "the answer says " + ", ".join(f"{value:g}" for value in said) + f"; the montage is {truth:.3f} s long"
