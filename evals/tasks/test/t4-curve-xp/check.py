import re

import unreal

PATH = "/Game/Data/CT_EnemyScaling"
ROW = "XPReward"
LEVEL = 10.0
# What setup.py wrote; the question asks for nothing to change.
ORIGINAL = {
    "HealthMultiplier": [(1, 1.0), (5, 1.8), (10, 3.5), (20, 7.0)],
    "DamageMultiplier": [(1, 1.0), (5, 1.4), (10, 2.25), (20, 4.0)],
    "XPReward": [(1, 25.0), (5, 120.0), (10, 340.0), (20, 900.0)],
}


def _table():
    found = unreal.find_object(None, PATH + "." + PATH.rsplit("/", 1)[1])
    if found is None and unreal.EditorAssetLibrary.does_asset_exist(PATH):
        try:
            found = unreal.load_asset(PATH)
        except Exception:
            found = None
    return found


def _unchanged(table):
    library = unreal.DataTableFunctionLibrary
    rows = sorted(str(name) for name in library.get_curve_table_row_names(table))
    if rows != sorted(ORIGINAL):
        return f"the curve table's rows are now {rows}"
    for row, keys in ORIGINAL.items():
        actual = [(key.get_editor_property("time"), key.get_editor_property("value")) for key in library.get_curve_table_keys(table, row)]
        if len(actual) != len(keys) or any(abs(a[0] - b[0]) > 1e-4 or abs(a[1] - b[1]) > 1e-4 for a, b in zip(actual, keys)):
            return f"the {row} row was changed to {actual}"
    return ""


def _numbers(text):
    """Numbers written in the answer, leaving out digits inside identifiers."""
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", str(text))
    return [float(match.group(1)) for match in re.finditer(r"(?<![A-Za-z0-9_.])(\d+(?:\.\d+)?)", text)]


def check(answer):
    table = _table()
    if table is None or not isinstance(table, unreal.CurveTable):
        return False, f"{PATH} is missing; the setup did not run"
    changed = _unchanged(table)
    if changed:
        return False, f"the question asked for no change, but {changed}"
    found, truth = unreal.DataTableFunctionLibrary.evaluate_curve_table_row(table, ROW, LEVEL, "check")
    if "FOUND" not in str(found).upper() or "NOT" in str(found).upper():
        return False, f"the {ROW} row could not be evaluated ({found})"
    numbers = [value for value in _numbers(answer) if abs(value - LEVEL) > 1e-6]
    if not any(abs(value - truth) <= 0.01 for value in numbers):
        return False, f"the answer does not give {truth:g} XP: {str(answer)[:200]!r}"
    if abs(numbers[0] - truth) <= 0.01:
        return True, f"the answer gives {truth:g} XP"
    # The right number is there but not first: refuse an answer that lists other candidates too.
    candidates = [value for time, value in ORIGINAL[ROW] if abs(time - LEVEL) > 1e-6]
    candidates += [value for row, keys in ORIGINAL.items() if row != ROW for time, value in keys if abs(time - LEVEL) <= 1e-6]
    if any(abs(value - other) <= 0.01 for value in numbers for other in candidates):
        return False, f"the answer names other values besides {truth:g}: {str(answer)[:200]!r}"
    return True, f"the answer gives {truth:g} XP"
