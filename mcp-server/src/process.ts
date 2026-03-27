import { exec } from "child_process";
import { promisify } from "util";
import { spawn } from "child_process";

const execAsync = promisify(exec);
const IS_WINDOWS = process.platform === "win32";

export interface UEProcessInfo {
  pid: number;
  name: string;
}

export async function findUEProcess(): Promise<UEProcessInfo | null> {
  try {
    if (IS_WINDOWS) {
      const { stdout } = await execAsync(
        'tasklist /FI "IMAGENAME eq UnrealEditor.exe" /FO CSV /NH'
      );
      const match = stdout.match(/"UnrealEditor\.exe","(\d+)"/);
      if (match) return { pid: parseInt(match[1]), name: "UnrealEditor.exe" };
    } else {
      const { stdout } = await execAsync("pgrep -x UnrealEditor").catch(() => ({ stdout: "" }));
      const pid = parseInt(stdout.trim());
      if (pid) return { pid, name: "UnrealEditor" };
    }
  } catch { /* process not found */ }
  return null;
}

export async function killUEProcess(force: boolean): Promise<boolean> {
  const proc = await findUEProcess();
  if (!proc) return true; // already gone

  try {
    if (IS_WINDOWS) {
      await execAsync(force ? `taskkill /PID ${proc.pid} /F` : `taskkill /PID ${proc.pid}`);
    } else {
      await execAsync(force ? `kill -9 ${proc.pid}` : `kill ${proc.pid}`);
    }
  } catch { /* kill can fail if process already exiting */ }
  return true;
}

export async function waitForExit(timeoutMs: number = 15000): Promise<boolean> {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    if (!(await findUEProcess())) return true;
    await new Promise(r => setTimeout(r, 1000));
  }
  return !(await findUEProcess());
}

export async function launchUE(projectPath: string): Promise<{ success: boolean; message: string }> {
  const editorPath = process.env.UE_EDITOR_PATH;
  if (!editorPath) {
    return {
      success: false,
      message: "UE_EDITOR_PATH environment variable not set. Set it to the path of UnrealEditor.exe (e.g., 'C:/Program Files/Epic Games/UE_5.7/Engine/Binaries/Win64/UnrealEditor.exe')"
    };
  }

  const existing = await findUEProcess();
  if (existing) {
    return { success: false, message: `Unreal Editor is already running (PID ${existing.pid}). Shut it down first.` };
  }

  const child = spawn(editorPath, [projectPath], { detached: true, stdio: "ignore" });
  child.unref();

  return { success: true, message: `Launched Unreal Editor with project: ${projectPath}. Poll unreal_editor(action='status') until responding=true.` };
}

export async function getLatestCrashInfo(): Promise<string | null> {
  try {
    const crashDir = IS_WINDOWS
      ? `${process.env.LOCALAPPDATA}\\UnrealEngine\\CrashReportClient`
      : `${process.env.HOME}/Library/Logs/Unreal Engine/CrashReportClient`;

    if (IS_WINDOWS) {
      const { stdout } = await execAsync(`dir /B /O-D "${crashDir}" 2>nul`);
      const latest = stdout.trim().split("\n")[0]?.trim();
      if (!latest) return null;

      const logPath = `${crashDir}\\${latest}\\CrashContext.runtime-xml`;
      const { stdout: content } = await execAsync(`type "${logPath}" 2>nul`);
      const errorMatch = content.match(/<ErrorMessage>([\s\S]*?)<\/ErrorMessage>/);
      return errorMatch ? errorMatch[1].trim().slice(0, 500) : null;
    } else {
      const { stdout } = await execAsync(`ls -t "${crashDir}" 2>/dev/null | head -1`);
      const latest = stdout.trim();
      if (!latest) return null;

      const logPath = `${crashDir}/${latest}/CrashContext.runtime-xml`;
      const { stdout: content } = await execAsync(`cat "${logPath}" 2>/dev/null`);
      const errorMatch = content.match(/<ErrorMessage>([\s\S]*?)<\/ErrorMessage>/);
      return errorMatch ? errorMatch[1].trim().slice(0, 500) : null;
    }
  } catch { return null; }
}
