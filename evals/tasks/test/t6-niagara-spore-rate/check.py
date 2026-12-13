import unreal

SYSTEM = "/Game/LevelPrototyping/Interactable/JumpPad/Assets/NS_JumpPad"
EMITTER = "Spores"
RATE = 40.0
SIBLING, SIBLING_RATE = "Bands", 5.0  # the other emitter with a SpawnRate module; it must keep its rate
SPAWN_RATE_SCRIPT = "/Niagara/Modules/Emitter/SpawnRate.SpawnRate"
TOOLS = "NiagaraToolsets.NiagaraToolset_System."

# The module inputs are read through the editor's Niagara tools (the Python API does not
# expose them). Calls must be awaited at the top level, so the readings are taken here.
_found = {"error": "", "emitter_enabled": None, "modules": [], "user": {}, "sibling": None}
try:
    _system = unreal.load_asset(SYSTEM)
    for _variable in (await call_tool(TOOLS + "GetUserVariables", system=_system))["userVariables"]:
        _found["user"][str(_variable["name"])] = _variable["defaultValue"]
    _topology = await call_tool(TOOLS + "GetEmitterTopology", emitterRef={"system": _system, "emitterName": EMITTER})
    _found["emitter_enabled"] = bool(_topology["bEnabled"])
    for _module in _topology["emitterUpdateScript"]["modules"]:
        if str((_module["moduleScript"] or {}).get("refPath", "")) != SPAWN_RATE_SCRIPT:
            continue
        _values = await call_tool(
            TOOLS + "GetModuleInputValues",
            moduleRef={"system": _system, "emitterName": EMITTER, "scriptName": "EmitterUpdateScript", "moduleName": _module["moduleName"]},
        )
        _rate = [entry["value"] for entry in _values["inputs"] if str(entry["name"]) == "SpawnRate"]
        _found["modules"].append({"name": str(_module["moduleName"]), "enabled": bool(_module["enabled"]), "rate": _rate[0] if _rate else None})
    _values = await call_tool(
        TOOLS + "GetModuleInputValues",
        moduleRef={"system": _system, "emitterName": SIBLING, "scriptName": "EmitterUpdateScript", "moduleName": "SpawnRate"},
    )
    _rate = [entry["value"] for entry in _values["inputs"] if str(entry["name"]) == "SpawnRate"]
    if _rate and str((_rate[0]["struct"] or {}).get("refPath", "")).endswith("NiagaraFloat"):
        _found["sibling"] = float((_rate[0]["value"] or {}).get("value", -1.0))
except Exception as _error:
    _found["error"] = str(_error)[:300]


def check(answer):
    if _found["error"]:
        return False, f"could not read the emitters of {SYSTEM}: {_found['error']}"
    if _found["sibling"] is None or abs(_found["sibling"] - SIBLING_RATE) > 0.01:
        return False, f"the {SIBLING} emitter's spawn rate changed (now {_found['sibling']}); only {EMITTER} was to change"
    if not _found["emitter_enabled"]:
        return False, f"the {EMITTER} emitter is disabled"
    enabled = [m for m in _found["modules"] if m["enabled"]]
    if len(enabled) != 1:
        return False, f"the {EMITTER} emitter has {len(enabled)} enabled SpawnRate modules"
    rate = enabled[0]["rate"] or {}
    kind = str((rate.get("struct") or {}).get("refPath", ""))
    source = "a plain value"
    if kind.endswith("NiagaraExt_StackInputData_Linked"):
        # Also accept the input linked to a user parameter whose default is the requested rate.
        name = str(((rate.get("value") or {}).get("linkedVariable") or {}).get("name", ""))
        if name not in _found["user"]:
            return False, f"the spawn rate is linked to {name or 'an unknown parameter'}, not to a user parameter"
        rate = _found["user"][name] or {}
        kind = str((rate.get("struct") or {}).get("refPath", ""))
        source = f"user parameter {name}"
    if not kind.endswith("NiagaraFloat"):
        return False, f"the spawn rate is not a plain value ({kind or 'unknown'})"
    value = float((rate.get("value") or {}).get("value", -1.0))
    if abs(value - RATE) > 0.01:
        return False, f"the {EMITTER} spawn rate is {value:g}"
    return True, f"the {EMITTER} emitter spawns {value:g} particles per second ({source})"
