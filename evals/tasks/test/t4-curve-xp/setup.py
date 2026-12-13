import unreal

# A level-scaling curve table the question reads; saved so asset searches find it.
FOLDER = "/Game/Data"
NAME = "CT_EnemyScaling"
ROWS = {
    "HealthMultiplier": [(1, 1.0), (5, 1.8), (10, 3.5), (20, 7.0)],
    "DamageMultiplier": [(1, 1.0), (5, 1.4), (10, 2.25), (20, 4.0)],
    "XPReward": [(1, 25.0), (5, 120.0), (10, 340.0), (20, 900.0)],
}

await call_tool("EditorToolset.CurveTableToolset.Create", folderPath=FOLDER, assetName=NAME)
table = unreal.load_asset(f"{FOLDER}/{NAME}")
starter = [str(name) for name in unreal.DataTableFunctionLibrary.get_curve_table_row_names(table)]
for row, keys in ROWS.items():
    await call_tool("EditorToolset.CurveTableToolset.AddRow", curveTable=table, rowName=row)
    await call_tool(
        "EditorToolset.CurveTableToolset.SetKeys",
        curveTable=table,
        rowName=row,
        keys=[{"time": float(time), "value": float(value)} for time, value in keys],
    )
for row in starter:
    if row not in ROWS:
        await call_tool("EditorToolset.CurveTableToolset.RemoveRow", curveTable=table, rowName=row)
if not unreal.EditorAssetLibrary.save_asset(f"{FOLDER}/{NAME}", only_if_is_dirty=False):
    raise RuntimeError(f"could not save {FOLDER}/{NAME}")
rows = sorted(str(name) for name in unreal.DataTableFunctionLibrary.get_curve_table_row_names(table))
if rows != sorted(ROWS):
    raise RuntimeError(f"the curve table has rows {rows}")
"ready"
