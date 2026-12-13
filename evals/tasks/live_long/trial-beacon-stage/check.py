"""Objective headless Unreal Engine 5.9 grader for the Trial Beacon Stage task.

Run inside UnrealEditor-Cmd.exe via -ExecutePythonScript=check.py on a closed,
saved project copy. If UCLI_CHECK_OUT is set in the environment, writes the
structured verdict JSON there; always prints CHECK_JSON:<json> to stdout.
"""

import glob
import json
import os
import re
import traceback

import unreal


def near(a, b, tol):
    try:
        return abs(float(a) - float(b)) <= tol
    except Exception:
        return False


def vec_near(v, target, tol):
    return near(v.x, target[0], tol) and near(v.y, target[1], tol) and near(v.z, target[2], tol)


def norm_pkg(path):
    if not path:
        return ""
    return str(path).split(".", 1)[0].rstrip("/")


def load_if_exists(path):
    if not unreal.EditorAssetLibrary.does_asset_exist(path):
        return None
    return unreal.load_asset(path)


def record(results, name, passed, detail):
    results.append({"name": name, "passed": bool(passed), "detail": str(detail)})


def run_checks():
    results = []
    project_dir = unreal.Paths.project_dir()

    level_sys = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    actor_sys = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    sm_sys = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)
    subobj_sys = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
    subobj_lib = unreal.SubobjectDataBlueprintFunctionLibrary

    # 1. Material Instance exists & parent
    mi = load_if_exists("/Game/TrialChamber/MI_TrialBeacon")
    if isinstance(mi, unreal.MaterialInstanceConstant):
        parent = mi.get_editor_property("parent")
        parent_pkg = norm_pkg(parent.get_path_name()) if parent else ""
        ok = parent_pkg == "/Game/LevelPrototyping/Materials/M_FlatCol"
        record(results, "mi_beacon_exists_and_parent", ok, f"parent={parent_pkg}")
    else:
        record(results, "mi_beacon_exists_and_parent", False, f"asset={type(mi).__name__ if mi else None}")

    # 2. Material Instance parameters (overridden, not only inherited)
    if isinstance(mi, unreal.MaterialInstanceConstant):
        try:
            mel = unreal.MaterialEditingLibrary
            bc = mel.get_material_instance_vector_parameter_value(mi, "Base Color")
            met = mel.get_material_instance_scalar_parameter_value(mi, "Metallic")
            rgh = mel.get_material_instance_scalar_parameter_value(mi, "Roughness")
            vec_overrides = {str(p.parameter_info.name) for p in mi.get_editor_property("vector_parameter_values")}
            sca_overrides = {str(p.parameter_info.name) for p in mi.get_editor_property("scalar_parameter_values")}
            ok = (
                "Base Color" in vec_overrides
                and "Metallic" in sca_overrides
                and "Roughness" in sca_overrides
                and near(bc.r, 0.1, 0.03)
                and near(bc.g, 0.85, 0.03)
                and near(bc.b, 0.95, 0.03)
                and near(met, 0.85, 0.02)
                and near(rgh, 0.2, 0.02)
            )
            record(
                results,
                "mi_beacon_params",
                ok,
                f"BaseColor=({bc.r:.3f},{bc.g:.3f},{bc.b:.3f},{bc.a:.3f}) Met={met:.3f} Rgh={rgh:.3f} overrides={sorted(vec_overrides | sca_overrides)}",
            )
        except Exception as e:
            record(results, "mi_beacon_params", False, f"error: {e}")
    else:
        record(results, "mi_beacon_params", False, "MI_TrialBeacon missing")

    # 3. Static Mesh pedestal: exists, material slot 0, Nanite, collision complexity
    sm = load_if_exists("/Game/TrialChamber/SM_TrialPedestal")
    if isinstance(sm, unreal.StaticMesh):
        try:
            mat0 = sm.get_material(0)
            mat0_pkg = norm_pkg(mat0.get_path_name()) if mat0 else ""
            nanite = sm_sys.get_nanite_settings(sm)
            nanite_on = bool(nanite.enabled)
            coll = sm_sys.get_collision_complexity(sm)
            coll_ok = coll == unreal.CollisionTraceFlag.CTF_USE_COMPLEX_AS_SIMPLE
            ok = (mat0_pkg == "/Game/TrialChamber/MI_TrialBeacon") and nanite_on and coll_ok
            record(results, "sm_pedestal_mesh", ok, f"mat0={mat0_pkg} nanite={nanite_on} collision={coll}")
        except Exception as e:
            record(results, "sm_pedestal_mesh", False, f"error: {e}")
    else:
        record(results, "sm_pedestal_mesh", False, f"asset={type(sm).__name__ if sm else None}")

    # 4. Blueprint exists, Actor parent, compiled cleanly
    bp = load_if_exists("/Game/TrialChamber/BP_TrialBeacon")
    gen_cls = None
    if isinstance(bp, unreal.Blueprint):
        try:
            parent_cls = bp.get_blueprint_parent_class()
            parent_name = parent_cls.get_name() if parent_cls else ""
            gen_cls = bp.generated_class()
            status = bp.get_editor_property("status")
            status_str = str(status)
            cdo_check = unreal.get_default_object(gen_cls) if gen_cls is not None else None
            is_actor = isinstance(cdo_check, unreal.Actor)
            compiled_ok = ("ERROR" not in status_str.upper()) and (gen_cls is not None)
            ok = is_actor and compiled_ok
            record(
                results,
                "bp_beacon_exists_compiled",
                ok,
                f"parent={parent_name} is_actor={is_actor} status={status_str}",
            )
        except Exception as e:
            record(results, "bp_beacon_exists_compiled", False, f"error: {e}")
    else:
        record(results, "bp_beacon_exists_compiled", False, f"asset={type(bp).__name__ if bp else None}")

    # 5. Blueprint components (PedestalMesh, BeaconLight, ActivationTrigger)
    if isinstance(bp, unreal.Blueprint):
        try:
            handles = subobj_sys.k2_gather_subobject_data_for_blueprint(bp)
            comps = {}
            for h in handles:
                data = subobj_lib.get_data(h)
                if not subobj_lib.is_component(data):
                    continue
                obj = subobj_lib.get_object_for_blueprint(data, bp)
                vname = str(subobj_lib.get_variable_name(data))
                if obj is not None:
                    comps[vname] = obj
            issues = []

            pm = comps.get("PedestalMesh")
            if not isinstance(pm, unreal.StaticMeshComponent):
                issues.append(f"PedestalMesh={type(pm).__name__ if pm else None}")
            else:
                pm_mesh = pm.get_editor_property("static_mesh")
                pm_mesh_pkg = norm_pkg(pm_mesh.get_path_name()) if pm_mesh else ""
                if pm_mesh_pkg != "/Game/TrialChamber/SM_TrialPedestal":
                    issues.append(f"PedestalMesh.mesh={pm_mesh_pkg}")
                eff_mat = pm.get_material(0)
                eff_mat_pkg = norm_pkg(eff_mat.get_path_name()) if eff_mat else ""
                if eff_mat_pkg != "/Game/TrialChamber/MI_TrialBeacon":
                    issues.append(f"PedestalMesh.mat0={eff_mat_pkg}")

            bl = comps.get("BeaconLight")
            if not isinstance(bl, unreal.PointLightComponent):
                issues.append(f"BeaconLight={type(bl).__name__ if bl else None}")
            else:
                bl_loc = bl.get_editor_property("relative_location")
                bl_int = bl.get_editor_property("intensity")
                bl_rad = bl.get_editor_property("attenuation_radius")
                bl_col = bl.get_editor_property("light_color")
                if not vec_near(bl_loc, (0.0, 0.0, 140.0), 5.0):
                    issues.append(f"BeaconLight.loc=({bl_loc.x:.1f},{bl_loc.y:.1f},{bl_loc.z:.1f})")
                if not near(bl_int, 5000.0, 50.0):
                    issues.append(f"BeaconLight.intensity={bl_int}")
                if not near(bl_rad, 600.0, 10.0):
                    issues.append(f"BeaconLight.radius={bl_rad}")
                if not (bl_col.r <= 120 and bl_col.g >= 180 and bl_col.b >= 210):
                    issues.append(f"BeaconLight.color=({bl_col.r},{bl_col.g},{bl_col.b})")

            at = comps.get("ActivationTrigger")
            if not isinstance(at, unreal.SphereComponent):
                issues.append(f"ActivationTrigger={type(at).__name__ if at else None}")
            else:
                at_loc = at.get_editor_property("relative_location")
                at_rad = at.get_editor_property("sphere_radius")
                if not vec_near(at_loc, (0.0, 0.0, 80.0), 5.0):
                    issues.append(f"ActivationTrigger.loc=({at_loc.x:.1f},{at_loc.y:.1f},{at_loc.z:.1f})")
                if not near(at_rad, 250.0, 5.0):
                    issues.append(f"ActivationTrigger.radius={at_rad}")

            record(
                results,
                "bp_beacon_components",
                len(issues) == 0,
                "ok" if not issues else "; ".join(issues) + f" (found={sorted(comps.keys())})",
            )
        except Exception as e:
            record(results, "bp_beacon_components", False, f"error: {e}")
    else:
        record(results, "bp_beacon_components", False, "BP_TrialBeacon missing")

    # 6. Blueprint variables (ActivationSeconds=3.0 float, bBeaconActive=False bool)
    if isinstance(bp, unreal.Blueprint) and gen_cls is not None:
        try:
            var_names = [str(n) for n in bp.list_member_variable_names()]
            custom_vars = [v for v in var_names if not v.startswith("/Script/")]
            cdo = unreal.get_default_object(gen_cls)
            issues = []
            if "ActivationSeconds" not in var_names:
                issues.append("ActivationSeconds not in member vars")
            else:
                val = cdo.get_editor_property("ActivationSeconds")
                if not near(val, 3.0, 0.01):
                    issues.append(f"ActivationSeconds={val}")
            if "bBeaconActive" not in var_names:
                issues.append("bBeaconActive not in member vars")
            else:
                val = cdo.get_editor_property("bBeaconActive")
                if val is not False:
                    issues.append(f"bBeaconActive={val!r}")
            record(
                results,
                "bp_beacon_variables",
                len(issues) == 0,
                f"custom_vars={custom_vars}" if not issues else "; ".join(issues) + f" (custom_vars={custom_vars})",
            )
        except Exception as e:
            record(results, "bp_beacon_variables", False, f"error: {e}")
    else:
        record(results, "bp_beacon_variables", False, "BP_TrialBeacon or generated class missing")

    # 7. UserDefinedStruct S_TrialStage
    uds = load_if_exists("/Game/TrialChamber/S_TrialStage")
    if isinstance(uds, unreal.UserDefinedStruct):
        try:
            dt_for_struct = load_if_exists("/Game/TrialChamber/DT_TrialStages")
            if isinstance(dt_for_struct, unreal.DataTable) and dt_for_struct.get_row_struct() == uds:
                col_exports = [str(c) for c in unreal.DataTableFunctionLibrary.get_data_table_column_export_names(dt_for_struct)]
            else:
                tmp_dt = unreal.DataTable()
                tmp_dt.set_editor_property("row_struct", uds)
                col_exports = [str(c) for c in unreal.DataTableFunctionLibrary.get_data_table_column_export_names(tmp_dt)]
            expected = {"StageName", "DurationSeconds", "RewardPoints"}
            ok = expected.issubset(set(col_exports))
            record(results, "struct_trial_stage", ok, f"fields={col_exports}")
        except Exception as e:
            record(results, "struct_trial_stage", False, f"error: {e}")
    else:
        record(results, "struct_trial_stage", False, f"asset={type(uds).__name__ if uds else None}")

    # 8. DataTable DT_TrialStages (3 rows with exact values)
    dt = load_if_exists("/Game/TrialChamber/DT_TrialStages")
    if isinstance(dt, unreal.DataTable):
        try:
            row_struct = dt.get_row_struct()
            struct_pkg = norm_pkg(row_struct.get_path_name()) if row_struct else ""
            raw_json = unreal.DataTableFunctionLibrary.export_data_table_to_json_string(dt)
            rows_list = json.loads(raw_json) if raw_json else []
            by_name = {}
            for r in rows_list:
                rname = str(r.get("Name", ""))
                norm_row = {}
                for k, v in r.items():
                    if k == "Name":
                        continue
                    base = re.sub(r"_\d+_[0-9A-Fa-f]{32}$", "", k)
                    norm_row[base] = v
                by_name[rname] = norm_row
            expected_rows = {
                "Stage_Ignite": ("Ignite", 3.0, 100),
                "Stage_Ascend": ("Ascend", 5.0, 250),
                "Stage_Overcharge": ("Overcharge", 8.0, 500),
            }
            issues = []
            if struct_pkg != "/Game/TrialChamber/S_TrialStage":
                issues.append(f"row_struct={struct_pkg}")
            for rname, (sname, dur, pts) in expected_rows.items():
                if rname not in by_name:
                    issues.append(f"missing row {rname}")
                    continue
                nr = by_name[rname]
                if str(nr.get("StageName", "")) != sname:
                    issues.append(f"{rname}.StageName={nr.get('StageName')!r}")
                if not near(nr.get("DurationSeconds", -999), dur, 0.01):
                    issues.append(f"{rname}.DurationSeconds={nr.get('DurationSeconds')!r}")
                try:
                    pts_val = int(round(float(nr.get("RewardPoints", -999))))
                except Exception:
                    pts_val = -999
                if pts_val != pts:
                    issues.append(f"{rname}.RewardPoints={nr.get('RewardPoints')!r}")
            record(
                results,
                "datatable_trial_stages",
                len(issues) == 0,
                f"rows={sorted(by_name.keys())}" if not issues else "; ".join(issues),
            )
        except Exception as e:
            record(results, "datatable_trial_stages", False, f"error: {e}")
    else:
        record(results, "datatable_trial_stages", False, f"asset={type(dt).__name__ if dt else None}")

    # 9. CurveTable CT_BeaconPower (row PowerRamp: (0,0), (1.5,0.75), (3.0,1.0))
    ct = load_if_exists("/Game/TrialChamber/CT_BeaconPower")
    if isinstance(ct, unreal.CurveTable):
        try:
            rnames = [str(r) for r in unreal.DataTableFunctionLibrary.get_curve_table_row_names(ct)]
            if "PowerRamp" not in rnames:
                record(results, "curvetable_beacon_power", False, f"PowerRamp missing; rows={rnames}")
            else:
                eval0 = unreal.DataTableFunctionLibrary.evaluate_curve_table_row(ct, "PowerRamp", 0.0, "")
                eval15 = unreal.DataTableFunctionLibrary.evaluate_curve_table_row(ct, "PowerRamp", 1.5, "")
                eval30 = unreal.DataTableFunctionLibrary.evaluate_curve_table_row(ct, "PowerRamp", 3.0, "")
                v0 = eval0[1] if isinstance(eval0, tuple) else eval0
                v15 = eval15[1] if isinstance(eval15, tuple) else eval15
                v30 = eval30[1] if isinstance(eval30, tuple) else eval30
                ok = near(v0, 0.0, 0.02) and near(v15, 0.75, 0.02) and near(v30, 1.0, 0.02)
                keys_ok = True
                nkeys = None
                try:
                    keys = unreal.DataTableFunctionLibrary.get_curve_table_keys(ct, "PowerRamp")
                    nkeys = len(keys)
                    if nkeys < 3:
                        keys_ok = False
                except Exception:
                    pass
                record(
                    results,
                    "curvetable_beacon_power",
                    ok and keys_ok,
                    f"eval(0,1.5,3.0)=({v0:.3f},{v15:.3f},{v30:.3f}) nkeys={nkeys}",
                )
        except Exception as e:
            record(results, "curvetable_beacon_power", False, f"error: {e}")
    else:
        record(results, "curvetable_beacon_power", False, f"asset={type(ct).__name__ if ct else None}")

    # 10. Gameplay Tags registered (Trial.Beacon.Active, Trial.Beacon.Overcharged)
    try:
        ini_candidates = [os.path.join(project_dir, "Config", "DefaultGameplayTags.ini")]
        ini_candidates.extend(glob.glob(os.path.join(project_dir, "Config", "Tags", "*.ini")))
        combined_text = ""
        found_files = []
        for p in ini_candidates:
            if os.path.isfile(p):
                found_files.append(os.path.basename(p))
                with open(p, encoding="utf-8", errors="replace") as fh:
                    combined_text += "\n" + fh.read()
        has_active = bool(re.search(r'Tag\s*=\s*"?Trial\.Beacon\.Active"?', combined_text))
        has_over = bool(re.search(r'Tag\s*=\s*"?Trial\.Beacon\.Overcharged"?', combined_text))
        record(
            results,
            "gameplay_tags_registered",
            has_active and has_over,
            f"files={found_files} Active={has_active} Overcharged={has_over}",
        )
    except Exception as e:
        record(results, "gameplay_tags_registered", False, f"error: {e}")

    # 11-14. Level placement, lighting, and folder organization in Lvl_ThirdPerson
    level_sys.load_level("/Game/ThirdPerson/Lvl_ThirdPerson")
    actors = actor_sys.get_all_level_actors()
    by_label = {a.get_actor_label(): a for a in actors}

    # 11. TrialBeacon_Main
    beacon_actor = by_label.get("TrialBeacon_Main")
    if beacon_actor is not None:
        try:
            cls_pkg = norm_pkg(beacon_actor.get_class().get_path_name())
            loc = beacon_actor.get_actor_location()
            tags = [str(t) for t in beacon_actor.tags]
            ok = (
                cls_pkg == "/Game/TrialChamber/BP_TrialBeacon"
                and vec_near(loc, (800.0, 0.0, 100.0), 5.0)
                and "TrialBeacon" in tags
            )
            record(
                results,
                "level_beacon_placed",
                ok,
                f"class={cls_pkg} loc=({loc.x:.1f},{loc.y:.1f},{loc.z:.1f}) tags={tags}",
            )
        except Exception as e:
            record(results, "level_beacon_placed", False, f"error: {e}")
    else:
        record(results, "level_beacon_placed", False, "TrialBeacon_Main not found in Lvl_ThirdPerson")

    # 12. TrialPlatform_Base
    plat_actor = by_label.get("TrialPlatform_Base")
    if plat_actor is not None:
        try:
            is_sma = isinstance(plat_actor, unreal.StaticMeshActor)
            smc = plat_actor.static_mesh_component if is_sma else plat_actor.get_component_by_class(unreal.StaticMeshComponent)
            mesh = smc.get_editor_property("static_mesh") if smc else None
            mesh_pkg = norm_pkg(mesh.get_path_name()) if mesh else ""
            loc = plat_actor.get_actor_location()
            scale = plat_actor.get_actor_scale3d()
            ok = (
                mesh_pkg == "/Game/LevelPrototyping/Meshes/SM_ChamferCube"
                and vec_near(loc, (800.0, 0.0, 0.0), 5.0)
                and vec_near(scale, (3.0, 3.0, 1.0), 0.05)
            )
            record(
                results,
                "level_platform_placed",
                ok,
                f"class={plat_actor.get_class().get_name()} mesh={mesh_pkg} loc=({loc.x:.1f},{loc.y:.1f},{loc.z:.1f}) scale=({scale.x:.2f},{scale.y:.2f},{scale.z:.2f})",
            )
        except Exception as e:
            record(results, "level_platform_placed", False, f"error: {e}")
    else:
        record(results, "level_platform_placed", False, "TrialPlatform_Base not found in Lvl_ThirdPerson")

    # 13. TrialStage_Spot
    spot_actor = by_label.get("TrialStage_Spot")
    if spot_actor is not None:
        try:
            slc = spot_actor.get_component_by_class(unreal.SpotLightComponent)
            loc = spot_actor.get_actor_location()
            fwd = spot_actor.get_actor_forward_vector()
            if slc is None:
                record(results, "level_spotlight_placed", False, f"class={spot_actor.get_class().get_name()} has no SpotLightComponent")
            else:
                intensity = slc.get_editor_property("intensity")
                inner = slc.get_editor_property("inner_cone_angle")
                outer = slc.get_editor_property("outer_cone_angle")
                ok = (
                    vec_near(loc, (800.0, 0.0, 650.0), 5.0)
                    and fwd.z < -0.95
                    and near(intensity, 12000.0, 100.0)
                    and near(inner, 20.0, 1.0)
                    and near(outer, 42.0, 1.0)
                )
                record(
                    results,
                    "level_spotlight_placed",
                    ok,
                    f"loc=({loc.x:.1f},{loc.y:.1f},{loc.z:.1f}) fwd=({fwd.x:.2f},{fwd.y:.2f},{fwd.z:.2f}) int={intensity} cones=({inner},{outer})",
                )
        except Exception as e:
            record(results, "level_spotlight_placed", False, f"error: {e}")
    else:
        record(results, "level_spotlight_placed", False, "TrialStage_Spot not found in Lvl_ThirdPerson")

    # 14. World Outliner folder TrialStage for all 3 actors
    try:
        folder_info = {}
        ok_all = True
        for lbl in ("TrialBeacon_Main", "TrialPlatform_Base", "TrialStage_Spot"):
            a = by_label.get(lbl)
            if a is None:
                folder_info[lbl] = None
                ok_all = False
            else:
                fp = str(a.get_folder_path()).strip("/")
                folder_info[lbl] = fp
                if fp != "TrialStage":
                    ok_all = False
        record(results, "level_folder_organized", ok_all, f"folders={folder_info}")
    except Exception as e:
        record(results, "level_folder_organized", False, f"error: {e}")

    # 15. LevelSequence LS_BeaconRise: display rate, playback range, actor binding
    seq = load_if_exists("/Game/TrialChamber/LS_BeaconRise")
    beacon_binding = None
    if isinstance(seq, unreal.LevelSequence):
        try:
            rate = seq.get_display_rate()
            fps = float(rate.numerator) / float(rate.denominator) if rate.denominator else 0.0
            p_start = seq.get_playback_start()
            p_end = seq.get_playback_end()
            bindings = seq.get_bindings()
            world = unreal.EditorLevelLibrary.get_editor_world() if hasattr(unreal, "EditorLevelLibrary") else level_sys.get_current_level_world()
            binding_names = []
            for b in bindings:
                bname = str(b.get_display_name())
                binding_names.append(bname)
                matched = bname == "TrialBeacon_Main"
                if not matched and world is not None:
                    try:
                        bound = seq.locate_bound_objects(b, world)
                        for obj in bound:
                            if hasattr(obj, "get_actor_label") and obj.get_actor_label() == "TrialBeacon_Main":
                                matched = True
                    except Exception:
                        pass
                if matched:
                    beacon_binding = b
            ok = near(fps, 30.0, 0.1) and p_start == 0 and p_end == 120 and (beacon_binding is not None)
            record(
                results,
                "sequence_config_and_binding",
                ok,
                f"fps={fps} range=[{p_start},{p_end}] bindings={binding_names} matched={beacon_binding is not None}",
            )
        except Exception as e:
            record(results, "sequence_config_and_binding", False, f"error: {e}")
    else:
        record(results, "sequence_config_and_binding", False, f"asset={type(seq).__name__ if seq else None}")

    # 16. 3D Transform track Z animation (frame 0 -> 100.0, frame 90 -> 400.0)
    if isinstance(seq, unreal.LevelSequence) and beacon_binding is not None:
        try:
            tracks = beacon_binding.find_tracks_by_type(unreal.MovieScene3DTransformTrack)
            z_keys = {}
            x_keys = {}
            y_keys = {}
            tick_res = seq.get_tick_resolution()
            disp_rate = seq.get_display_rate()
            ticks_per_frame = (
                (float(tick_res.numerator) / float(tick_res.denominator))
                / (float(disp_rate.numerator) / float(disp_rate.denominator))
                if tick_res.denominator and disp_rate.denominator and disp_rate.numerator
                else 1.0
            )
            for tr in tracks:
                for sec in tr.get_sections():
                    for ch in sec.get_all_channels():
                        cname = str(ch.channel_name)
                        if cname in ("Location.Z", "Location.X", "Location.Y"):
                            target_map = z_keys if cname == "Location.Z" else (x_keys if cname == "Location.X" else y_keys)
                            for k in ch.get_keys():
                                fn = k.get_time().frame_number.value
                                target_map[fn] = float(k.get_value())
            z0 = z_keys.get(0)
            z90 = z_keys.get(90)
            if z90 is None and ticks_per_frame > 1:
                z90 = z_keys.get(int(round(90 * ticks_per_frame)))
            xy_ok = True
            for xv in x_keys.values():
                if not near(xv, 800.0, 5.0):
                    xy_ok = False
            for yv in y_keys.values():
                if not near(yv, 0.0, 5.0):
                    xy_ok = False
            ok = (z0 is not None and near(z0, 100.0, 2.0)) and (z90 is not None and near(z90, 400.0, 2.0)) and xy_ok
            record(
                results,
                "sequence_transform_animation",
                ok,
                f"tracks={len(tracks)} z_keys={z_keys} x_keys={x_keys} y_keys={y_keys}",
            )
        except Exception as e:
            record(results, "sequence_transform_animation", False, f"error: {e}\n{traceback.format_exc()[-300:]}")
    else:
        record(results, "sequence_transform_animation", False, "LS_BeaconRise or TrialBeacon_Main binding missing")

    passed_count = sum(1 for r in results if r["passed"])
    summary = {
        "passed_all": passed_count == len(results),
        "checks_passed": passed_count,
        "checks_total": len(results),
        "checks": results,
    }
    out_path = os.environ.get("UCLI_CHECK_OUT")
    if out_path:
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=2)
    print("CHECK_JSON:" + json.dumps(summary))


run_checks()
