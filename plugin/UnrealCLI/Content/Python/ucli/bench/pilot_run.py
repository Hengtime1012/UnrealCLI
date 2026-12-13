"""Preparing a pilot run: the plan, the prompt each agent gets, and the workflow that runs them.

The prompt gives an agent what an MCP client would hold before its first turn: the
server's tool definitions and instructions, exactly as the editor reported them. An arm
adds only what that arm adds in real use (the project instruction, the prompt hook's
context, the pinned name map). Prompts are engine text and stay in the run folder.
"""

from __future__ import annotations

import json
import os
from typing import Any

import subprocess
import sys

from .pilot import ARM_INSTRUCTIONS, PROJECT_NAME, TEMPLATE_OF_ARM, PilotError, Task, client_command, make_plan, template_dir, template_info, write_clients

_HOOK_CODE = """
import json, sys
from ucli.hook import context_for_prompt
p = json.load(sys.stdin)
sys.stdout.reconfigure(encoding='utf-8')
sys.stdout.write(context_for_prompt(p['request'], p['cwd'], session_id='', db_path=p['db']))
"""
_MAP_CODE = """
import json, sys
from ucli.cli import tool_map
from ucli.graph.store import Graph
p = json.load(sys.stdin)
sys.stdout.reconfigure(encoding='utf-8')
graph = Graph(p['db'], readonly=True)
sys.stdout.write(tool_map(graph))
graph.close()
"""


def _other_version(ucli_root: str, code: str, payload: dict[str, Any]) -> str:
    """Run a snippet against another copy of the package (a frozen earlier version)."""
    environment = dict(os.environ, PYTHONPATH=ucli_root, PYTHONDONTWRITEBYTECODE="1")
    done = subprocess.run(
        [sys.executable, "-c", code], input=json.dumps(payload), env=environment, capture_output=True, text=True, encoding="utf-8", timeout=300, check=False
    )
    if done.returncode != 0:
        raise PilotError(f"the package at {ucli_root} failed: {done.stderr.strip()[-600:]}")
    return done.stdout


def tools_block(info: dict[str, Any]) -> str:
    lines = []
    for tool in info.get("tools") or []:
        lines.append(f"- {tool.get('name')}: {str(tool.get('description') or '').strip()}")
        lines.append(f"  input schema: {json.dumps(tool.get('inputSchema') or {}, separators=(',', ':'))}")
    return "\n".join(lines)


def hook_context(request: str, project_dir: str, db_path: str, ucli_root: str = "") -> str:
    """What ``ucli hook`` adds to this prompt in a fresh session (empty when it stays silent).

    ``ucli_root`` is the Python folder of another copy of the package to ask instead of this one.
    """
    if ucli_root:
        return _other_version(ucli_root, _HOOK_CODE, {"request": request, "cwd": project_dir, "db": db_path})
    from ..hook import context_for_prompt

    return context_for_prompt(request, project_dir, session_id="", db_path=db_path)


def name_map(db_path: str, ucli_root: str = "") -> str:
    if ucli_root:
        return _other_version(ucli_root, _MAP_CODE, {"db": db_path})
    from ..cli import tool_map
    from ..graph.store import Graph

    with Graph(db_path, readonly=True) as graph:
        return tool_map(graph)


def build_prompt(command: str, request: str, info: dict[str, Any], hook_text: str = "", map_text: str = "", arm_instructions: str = "") -> str:
    """The whole first message of one trial."""
    parts = [
        "You are operating an Unreal Engine 5.9 editor for a user. A small sample project is open in it.",
        "You reach the editor through one command, run with the Bash tool:\n\n"
        f"    {command} <tool> '<JSON arguments>'\n\n"
        "It is a thin client for the editor's MCP server. The JSON arguments can also be given on standard input "
        "(a heredoc) instead of in quotes. The server offers these tools:\n\n" + tools_block(info),
    ]
    instructions = "\n".join(text for text in (str(info.get("instructions") or "").strip(), arm_instructions.strip()) if text)
    if instructions:
        parts.append("Instructions from the editor's MCP server:\n" + instructions)
    parts.append(
        "A result longer than 28,000 characters comes in pages; the first page ends with the command for the next one. "
        "The first command of a session can take a minute or two while the editor starts."
    )
    parts.append(
        "Rules for this session:\n"
        "- Use only that command. Do not read, search or write files on this computer, do not use any other tool, and do not ask questions.\n"
        f"- When the request is finished, run:  {command} done '<one line: what you did, or the answer if the request is a question>'\n"
        "  Then stop. Call nothing after that."
    )
    if map_text:
        parts.append("Reference pinned by the project: every editor tool by name, grouped by toolset.\n\n" + map_text)
    parts.append("The user's request:\n" + request)
    if hook_text:
        parts.append("Context added automatically by the project's prompt hook:\n" + hook_text)
    return "\n\n".join(parts)


MAX_WORKFLOW_BYTES = 500_000  # the workflow runner refuses a script over 524,288 bytes
SHARED_TOKEN = "@@SHARED_{index}@@"


def write_workflow(path: str, name: str, lanes: list[list[dict[str, str]]], model: str, effort: str, shared: list[str] | None = None) -> None:
    """A workflow script that runs each lane's trials in order, lanes side by side.

    ``shared`` holds large texts that several prompts repeat (the pinned name map): each is
    stored once in the script and put back into the prompts when the script runs.
    """
    shared = [text for text in (shared or []) if text]
    tokens = {SHARED_TOKEN.format(index=index): text for index, text in enumerate(shared)}
    slim = []
    for lane in lanes:
        queue = []
        for trial in lane:
            prompt = trial["prompt"]
            for token, text in tokens.items():
                prompt = prompt.replace(text, token)
            queue.append({"id": trial["id"], "prompt": prompt})
        slim.append(queue)
    lanes = slim
    total = sum(len(lane) for lane in lanes)
    meta = {
        "name": name,
        "description": f"End-to-end pilot: {total} trials, {len(lanes)} editors side by side; each agent does one editor task",
        "phases": [{"title": "Trials", "detail": "one agent per trial; a lane runs its trials in order"}],
    }
    options = {"phase": "Trials", "model": model, "effort": effort}
    script = (
        f"export const meta = {json.dumps(meta, indent=2)}\n\n"
        f"const LANES = {json.dumps(lanes)}\n"
        f"const SHARED = {json.dumps(tokens)}\n"
        "const fill = (text) => Object.entries(SHARED).reduce((out, [token, value]) => out.split(token).join(value), text)\n"
        f"const OPTIONS = {json.dumps(options)}\n\n"
        "phase('Trials')\n"
        "const finished = await parallel(LANES.map((trials, lane) => async () => {\n"
        "  let count = 0\n"
        "  for (const trial of trials) {\n"
        "    const reply = await agent(fill(trial.prompt), { ...OPTIONS, label: `trial:${trial.id}` })\n"
        "    if (reply !== null) count += 1\n"
        "    log(`lane ${lane + 1}: ${count} of ${trials.length} done`)\n"
        "  }\n"
        "  return count\n"
        "}))\n"
        "return { trials: LANES.reduce((sum, lane) => sum + lane.length, 0), finished: finished.reduce((sum, n) => sum + (n || 0), 0) }\n"
    )
    if len(script.encode("utf-8")) > MAX_WORKFLOW_BYTES:
        raise PilotError(f"the workflow script would be {len(script.encode('utf-8')):,} bytes, over the runner's limit; plan fewer trials per run")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(script)


def prepare_run(
    root: str,
    run_name: str,
    tasks: list[Task],
    arms: list[str],
    reps: int,
    lanes: int,
    seed: int,
    graph_db: str,
    port: int,
    model: str = "opus",
    effort: str = "max",
    ucli_root: str = "",
) -> dict[str, Any]:
    """Write everything a run needs into ``<root>/runs/<run_name>`` and return a summary."""
    run_dir = os.path.join(root, "runs", run_name)
    if os.path.exists(os.path.join(run_dir, "plan.json")):
        raise FileExistsError(f"{run_dir} already holds a run; choose another name")
    os.makedirs(run_dir, exist_ok=True)
    plan = make_plan(tasks, arms, reps, lanes, seed)
    write_clients(run_dir, plan, port)
    command = client_command(run_dir)
    by_id = {task.id: task for task in tasks}
    infos = {name: template_info(root, name) for name in sorted(set(TEMPLATE_OF_ARM[arm] for arm in arms))}
    gateway_info: dict[str, Any] = {}
    if "gateway" in arms:
        # What a client of `ucli mcp` holds at start: the gateway's own tools and instructions,
        # then the editor's four tools exactly as the editor describes them.
        from ..gateway import META_TOOLS, Gateway

        gateway = Gateway(None, graph_db)
        own = [{"name": tool["name"], "description": tool.get("description"), "inputSchema": tool.get("inputSchema")} for tool in gateway.tools()]
        editor = [tool for tool in infos["stock"]["tools"] if tool.get("name") in META_TOOLS]
        gateway_info = {"tools": own + editor, "instructions": gateway.instructions()}
    map_text = name_map(graph_db, ucli_root) if "map" in arms else ""
    stock_project = template_dir(root, "stock")
    silent_hooks = []
    queues: list[list[dict[str, str]]] = [[] for _ in range(max(1, lanes))]
    prompts = {}
    for row in plan:
        task = by_id[row["task"]]
        hook_text = ""
        if row["arm"] == "hook":
            hook_text = hook_context(task.request, stock_project, graph_db, ucli_root)
            if not hook_text:
                silent_hooks.append(task.id)
        prompt = build_prompt(
            command.format(id=row["id"]),
            task.request,
            gateway_info if row["arm"] == "gateway" else infos[TEMPLATE_OF_ARM[row["arm"]]],
            hook_text=hook_text,
            map_text=map_text if row["arm"] == "map" else "",
            arm_instructions=ARM_INSTRUCTIONS.get(row["arm"], ""),
        )
        row["prompt_chars"] = len(prompt)
        row["hook_chars"] = len(hook_text)
        prompts[row["id"]] = prompt
        queues[row["lane"]].append({"id": row["id"], "prompt": prompt})
    with open(os.path.join(run_dir, "plan.json"), "w", encoding="utf-8") as handle:
        json.dump({"run": run_name, "arms": arms, "reps": reps, "seed": seed, "model": model, "effort": effort, "port": port, "project": PROJECT_NAME, "ucli_root": ucli_root, "graph_db": graph_db, "trials": plan}, handle, indent=1)
    with open(os.path.join(run_dir, "prompts.json"), "w", encoding="utf-8") as handle:
        json.dump(prompts, handle, indent=1)
    # Texts many prompts repeat are stored once in the workflow script: the pinned map and each
    # tool list. Longest first, so a longer text is not broken up by a shorter one inside it.
    repeated = [map_text] + [tools_block(info) for info in [*infos.values(), gateway_info] if info]
    repeated = sorted({text for text in repeated if len(text) > 400}, key=len, reverse=True)
    with open(os.path.join(run_dir, "shared.json"), "w", encoding="utf-8") as handle:
        json.dump(repeated, handle)
    workflow = os.path.join(run_dir, "workflow.js")
    write_workflow(workflow, f"ucli-pilot-{run_name}", [queue for queue in queues if queue], model, effort, repeated)
    return {"run_dir": run_dir, "trials": len(plan), "workflow": workflow, "hook_silent_for": sorted(set(silent_hooks)), "map_chars": len(map_text)}


def rebuild_workflow(run_dir: str, shared: list[str] | None = None, skip: set[str] | None = None, suffix: str = "") -> dict[str, Any]:
    """Write the workflow script of a prepared run again, optionally leaving trials out.

    ``skip`` holds trial ids that need no agent (already checked in an earlier attempt).
    A lane keeps its order, so the lane server's bookkeeping stays valid.
    """
    with open(os.path.join(run_dir, "plan.json"), encoding="utf-8") as handle:
        plan = json.load(handle)
    with open(os.path.join(run_dir, "prompts.json"), encoding="utf-8") as handle:
        prompts = json.load(handle)
    if shared is None:
        shared_path = os.path.join(run_dir, "shared.json")
        shared = json.load(open(shared_path, encoding="utf-8")) if os.path.isfile(shared_path) else []
    lanes = 1 + max(int(row["lane"]) for row in plan["trials"])
    queues: list[list[dict[str, str]]] = [[] for _ in range(lanes)]
    for row in plan["trials"]:
        if skip and row["id"] in skip:
            continue
        queues[int(row["lane"])].append({"id": row["id"], "prompt": prompts[row["id"]]})
    path = os.path.join(run_dir, f"workflow{suffix}.js")
    write_workflow(path, f"ucli-pilot-{plan['run']}{suffix}", [queue for queue in queues if queue], plan.get("model", "opus"), plan.get("effort", "max"), shared)
    return {"workflow": path, "trials": sum(len(queue) for queue in queues), "bytes": os.path.getsize(path)}
