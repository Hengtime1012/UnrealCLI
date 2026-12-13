import json

import unreal

STRUCT = "/Game/Data/S_EnemyStats"
TABLE = "/Game/Data/DT_Enemies"
WANT = {"grunt": {"health": 100.0, "speed": 300.0}, "brute": {"health": 400.0, "speed": 150.0}}


def load(path, kind, label):
    if not unreal.EditorAssetLibrary.does_asset_exist(path):
        return None, f"no asset at {path}"
    asset = unreal.load_asset(path)
    if not isinstance(asset, kind):
        return None, f"{path} is a {asset.get_class().get_name() if asset else 'missing object'}, not a {label}"
    return asset, ""


def check(answer):
    struct, problem = load(STRUCT, unreal.UserDefinedStruct, "struct")
    if struct is None:
        return False, problem
    table, problem = load(TABLE, unreal.DataTable, "data table")
    if table is None:
        return False, problem
    row_struct = table.get_editor_property("row_struct")
    if row_struct is None or row_struct.get_path_name() != struct.get_path_name():
        return False, f"DT_Enemies is based on {row_struct.get_path_name() if row_struct else 'nothing'}, not S_EnemyStats"
    library = unreal.DataTableFunctionLibrary
    # A user-defined struct's columns have internal names; the export names are the ones the user typed.
    internal = [str(name) for name in library.get_data_table_column_names(table)]
    friendly = [str(name).lower() for name in library.get_data_table_column_export_names(table)]
    missing = [field for field in ("health", "speed") if field not in friendly]
    if missing:
        return False, f"S_EnemyStats has no {' or '.join(missing)} field (fields: {', '.join(friendly)})"
    for field in ("health", "speed"):
        texts = [str(text) for text in library.get_data_table_column_as_string(table, internal[friendly.index(field)])]
        # A float or double exports as "100.000000"; integer, byte and bool fields have no decimal point.
        if any("." not in text for text in texts):
            return False, f"the {field} field is not a float (values {texts})"
    rows = {}
    for entry in json.loads(table.export_to_json_string()):
        rows[str(entry.get("Name", "")).lower()] = (str(entry.get("Name", "")), {str(key).lower(): value for key, value in entry.items()})
    if sorted(rows) != ["brute", "grunt"]:
        return False, f"DT_Enemies has the rows {[name for name, _ in rows.values()]}, not exactly Grunt and Brute"
    for row, fields in WANT.items():
        name, values = rows[row]
        for field, want in fields.items():
            got = values.get(field)
            # A string or name field exports as text even when it reads "100.0".
            if isinstance(got, bool) or not isinstance(got, (int, float)):
                return False, f"{name} has {field} {got!r}, not the number {want:g}"
            if abs(got - want) > 1e-3:
                return False, f"{name} has {field} {got:g}, not {want:g}"
    return True, "S_EnemyStats has float Health and Speed, and DT_Enemies holds Grunt 100/300 and Brute 400/150"
