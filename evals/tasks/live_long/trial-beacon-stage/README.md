# Trial Beacon Stage (live long-horizon case study)

A single multi-system Unreal Engine 5.9 task designed to test live MCP client setups (`claude -p`) on realistic, longer-horizon editor work rather than isolated single-tool requests.

The prompt in [task.json](task.json) is written in plain developer language with no tool names, toolset names, or API hints. It asks the agent to build an interactive "Trial Beacon Stage" under `/Game/TrialChamber` and assemble it in `/Game/ThirdPerson/Lvl_ThirdPerson`, spanning **7 distinct Unreal subsystems** and graded by **16 discrete atomic checks** in [check.py](check.py):

1. **Materials (2 checks):** Create `MI_TrialBeacon` parented to `/Game/LevelPrototyping/Materials/M_FlatCol` and override `Base Color`, `Metallic`, and `Roughness`.
2. **Static Mesh authoring (1 check):** Duplicate `/Game/LevelPrototyping/Meshes/SM_Cylinder` to `SM_TrialPedestal`, assign `MI_TrialBeacon` to slot 0, enable Nanite, and set collision complexity to `UseComplexAsSimple`.
3. **Blueprint authoring (3 checks):** Create Actor Blueprint `BP_TrialBeacon` with 3 configured components (`PedestalMesh`, `BeaconLight`, `ActivationTrigger`), 2 typed variables with defaults (`ActivationSeconds=3.0`, `bBeaconActive=false`), and a clean compile.
4. **Data & Curves (3 checks):** Create `UserDefinedStruct` `S_TrialStage`, `DataTable` `DT_TrialStages` (3 rows), and `CurveTable` `CT_BeaconPower` (`PowerRamp` row with 3 keyframes).
5. **Gameplay Tags (1 check):** Register `Trial.Beacon.Active` and `Trial.Beacon.Overcharged` in project config.
6. **Level assembly, lighting & organization (4 checks):** In `/Game/ThirdPerson/Lvl_ThirdPerson`, place `TrialBeacon_Main` (tagged `TrialBeacon`), `TrialPlatform_Base` (`SM_ChamferCube`, scaled `(3, 3, 1)`), and downward-aimed `TrialStage_Spot`, all in World Outliner folder `TrialStage`.
7. **Sequencer & persistence (2 checks):** Create `LevelSequence` `LS_BeaconRise` (30 fps, 0 to 120 frames), bind `TrialBeacon_Main`, animate Z from `100` at frame 0 to `400` at frame 90, and save all assets, tags, and the level to disk.

## Grader controls

Before running any agent, [check.py](check.py) was validated against fresh headless UE `5.9.0-61469031` reloads:

| Control | Description | Score |
|---|---|---:|
| `noop` | Untouched `ucli sandbox --no-plugin` copy | 0 / 16 |
| `reference` | Reference build saved cleanly, editor stopped, graded in a fresh editor process | 16 / 16 |

## Reproducing

Run each setup sequentially against its own clean copy of a `ucli sandbox --no-plugin` project so CPU and disk load do not overlap:

1. Create three identical copies of a clean sandbox (`arm_stock`, `arm_gateway`, `arm_gateway_hook`) using `ucli sandbox --no-plugin --engine <UE_5.9_root> --out <master_sandbox>`.
2. Configure each copy:
   - `arm_stock`: write `.mcp.json` pointing directly to `http://127.0.0.1:<port>/mcp` (`type: "http"`), with no UnrealCLI plugin, no `DefaultGame.ini` instruction, and `UCLI_HOOK=off`.
   - `arm_gateway`: run `ucli setup --project <arm_gateway>/Sandbox.uproject --no-hook --mcp http://127.0.0.1:<port>/mcp` and `ucli index --project <arm_gateway>/Sandbox.uproject`, with `UCLI_HOOK=off`.
   - `arm_gateway_hook`: run `ucli setup --project <arm_gateway_hook>/Sandbox.uproject --mcp http://127.0.0.1:<port>/mcp` and `ucli index --project <arm_gateway_hook>/Sandbox.uproject`, with `UCLI_HOOK_LOG=<temp_log>`.
3. Boot one headless, muted Unreal Engine 5.9 editor for the active arm:

```text
UnrealEditor-Cmd.exe <arm>/Sandbox.uproject -AgentMode -NullRHI -unattended -nop4 -nosplash -NoPause -NoCrashDialog -nosound -ModelContextProtocolPort=<port> -AbsLog=<ue.log> -ini:EditorSettings:[/Script/UnrealEd.CrashReportsPrivacySettings]:bSendUnattendedBugReports=False
```

4. Run Claude Code in `<arm>` with the prompt from `task.json`, pure MCP tools (`--tools ""`), and strict local settings/MCP isolation:

```text
claude -p "<request from task.json>" --model claude-opus-5-5 --effort high --mcp-config .mcp.json --strict-mcp-config --setting-sources project,local --disable-slash-commands --tools "" --permission-mode bypassPermissions --no-session-persistence --output-format stream-json --verbose --include-hook-events
```

5. Shut down the editor cleanly, then grade the saved project in a brand-new headless editor process:

```text
UCLI_CHECK_OUT=<arm_check.json> UnrealEditor-Cmd.exe <arm>/Sandbox.uproject -AgentMode -NullRHI -unattended -nop4 -nosplash -NoPause -NoCrashDialog -nosound -ExecutePythonScript=evals/tasks/live_long/trial-beacon-stage/check.py -AbsLog=<check.log> -ini:EditorSettings:[/Script/UnrealEd.CrashReportsPrivacySettings]:bSendUnattendedBugReports=False
```

Published `N = 1` per-arm results from UE `5.9.0-61469031` and Claude Code `2.1.337` are recorded in [`../../../results/live_long_task_ue59.json`](../../../results/live_long_task_ue59.json).
