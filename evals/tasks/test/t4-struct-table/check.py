import json
import re

import unreal

PATH = "/Game/Data/DT_EnemyStats"
WANT = {
    "grunt": {"maxhealth": 100.0, "movespeed": 400.0},
    "brute": {"maxhealth": 350.0, "movespeed": 250.0},
}
COLUMNS = ("maxhealth", "movespeed")
# How a float or double cell exports as text ("100.000000"); an integer cell exports as "100".
FLOAT_TEXT = re.compile(r"^[-+]?(\d+\.\d*|\.\d+|\d+(\.\d*)?[eE][-+]?\d+)$")


def _norm(name):
    return re.sub(r"[\s_]+", "", str(name)).lower()


def _table():
    # Look before loading: loading a missing path leaves an empty package behind in memory.
    found = unreal.find_object(None, PATH + "." + PATH.rsplit("/", 1)[1])
    if found is None and unreal.EditorAssetLibrary.does_asset_exist(PATH):
        try:
            found = unreal.load_asset(PATH)
        except Exception:
            found = None
    return found


def _column_texts(lib, table, export_names, internal_names, index, rows):
    """The cells of one column as exported text, read by its display name or its internal name."""
    for name in (export_names[index], internal_names[index] if index < len(internal_names) else None):
        if not name:
            continue
        try:
            texts = [str(text).strip() for text in lib.get_data_table_column_as_string(table, name)]
        except Exception:
            continue
        if len(texts) == len(rows):
            return texts
    return None


def check(answer):
    table = _table()
    if table is None:
        return False, f"there is no asset at {PATH}"
    if not isinstance(table, unreal.DataTable):
        return False, f"{PATH} is a {table.get_class().get_name()}, not a data table"
    lib = unreal.DataTableFunctionLibrary
    rows = [str(name) for name in lib.get_data_table_row_names(table)]
    if sorted(row.lower() for row in rows) != sorted(WANT):
        return False, f"the rows are {rows}; expected exactly Grunt and Brute"
    export_names = [str(name) for name in lib.get_data_table_column_export_names(table)]
    internal_names = [str(name) for name in lib.get_data_table_column_names(table)]
    columns = {}
    for index, name in enumerate(export_names):
        key = _norm(name)
        if key in COLUMNS:
            if key in columns:
                return False, f"more than one column is named like {name}"
            columns[key] = index
    missing = [key for key in COLUMNS if key not in columns]
    if missing:
        return False, f"no column for {', '.join(missing)}; the columns are {export_names}"
    try:
        exported = json.loads(lib.export_data_table_to_json_string(table))
    except Exception as error:
        return False, f"the table could not be exported as JSON: {error}"
    cells = {str(entry.get("Name", "")).lower(): {_norm(key): value for key, value in entry.items()} for entry in exported if isinstance(entry, dict)}
    for key in COLUMNS:
        index = columns[key]
        label = export_names[index]
        texts = _column_texts(lib, table, export_names, internal_names, index, rows)
        if texts is None:
            return False, f"the {label} column could not be read"
        for row, text in zip(rows, texts):
            if not FLOAT_TEXT.match(text):
                return False, f"{label} is not a float column ({row} reads {text!r})"
        for row in rows:
            value = cells.get(row.lower(), {}).get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return False, f"{row} {label} is {value!r}, not a number"
            want = WANT[row.lower()][key]
            if abs(float(value) - want) > 0.01:
                return False, f"{row} {label} is {float(value):g}; expected {want:g}"
    return True, "DT_EnemyStats has exactly Grunt (100, 400) and Brute (350, 250) in float MaxHealth and MoveSpeed columns"
