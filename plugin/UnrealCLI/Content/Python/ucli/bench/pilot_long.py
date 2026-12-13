"""Long sessions for the end-to-end pilot: several tasks, one after another, in one agent session.

``ucli bench pilot`` gives every task a fresh agent. That is the best case for anything that
saves discovery, because the engine's toolset listing is read again in every session. This
module measures the other case: one agent gets several requests and does them in order, so by
request k it already holds what the earlier requests made it look up.

Nothing about a task changes. A session is a row of ordinary trials in one lane of the lane
server (``ucli.bench.pilot``): each request has its own client command, its own fresh editor
and its own validated check, and the server runs a lane's trials in order as before. What is
new is the plan (sessions of tasks instead of single trials), the prompt (several requests),
and the scoring, which reads one transcript per session and cuts it where each request's
``done`` was run.

The prompt hook's setup gets, with each request, the context the hook would add for that
request in a session where the earlier requests came first: the hook's own session memory
(``ucli.hook``) decides what it repeats. The packs are computed before the session and placed
with their requests, so the hook does not run live and every pack is in the context from the
first turn.

Result files hold identifiers and counts only, like the single-task ones.
"""

from __future__ import annotations

import json
import math
import os
import random
import re
import secrets
import statistics
from typing import Any

from ..cost import PRICES
from .pilot import ARM_INSTRUCTIONS, ARMS, PROJECT_NAME, TEMPLATE_OF_ARM, LaneServer, PilotError, Task, client_command, template_dir, template_info, write_clients
from .pilot_run import MAX_WORKFLOW_BYTES, name_map, tools_block
from .pilot_score import DONE_PIPED, USAGE_FIELDS, _bootstrap, _lines, _summary, read_transcript, score_run, wilson

ID_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
COMMAND_OF = re.compile(r"/t/([a-z2-9]{6})\.py")
DONE_OF = re.compile(r"/t/([a-z2-9]{6})\.py[\"']?\s+done\b")
CONTEXT_DROP = 20_000  # a request this much smaller than the one before it: the harness dropped or summarized context
SESSION_METRICS = ("calls", "turns", "session_context_tokens", "prompt_tokens_processed", "output_tokens", "cost_usd", "result_chars", "delivered_chars", "seconds")
PART_METRICS = ("calls", "turns", "context_added_tokens", "cost_usd", "result_chars", "delivered_chars")


# -- the plan ----------------------------------------------------------------------------


def split_sessions(tasks: list[Task], size: int, seed: int = 7) -> list[list[Task]]:
    """Deal the tasks into sessions of about ``size``, each in the order its agent gets them.

    Tasks are dealt family by family (a task id up to its first hyphen), so every session
    gets a spread of task kinds instead of one session drawing all of one kind. The seed
    fixes the deal and the order inside each session.
    """
    if size < 2:
        raise PilotError("a session holds at least two tasks; one task per session is the ordinary pilot")
    if len(tasks) < 2:
        raise PilotError("a session needs at least two tasks")
    rng = random.Random(seed)
    count = max(1, math.ceil(len(tasks) / size))
    families: dict[str, list[Task]] = {}
    for task in sorted(tasks, key=lambda item: item.id):
        families.setdefault(task.id.split("-", 1)[0], []).append(task)
    sessions: list[list[Task]] = [[] for _ in range(count)]
    dealt = 0
    for family in sorted(families):
        members = families[family]
        rng.shuffle(members)
        for task in members:
            sessions[dealt % count].append(task)
            dealt += 1
    for session in sessions:
        rng.shuffle(session)
    return sessions


def make_session_plan(tasks: list[Task], arms: list[str], size: int, lanes: int, seed: int = 7) -> dict[str, list[dict[str, Any]]]:
    """Every group of tasks once under every arm, as sessions dealt to lanes.

    Returns ``{"sessions": [...], "trials": [...]}``. The trials are what the lane server
    reads: a session's trials are consecutive in its lane, so the server runs them in order.
    A group has the same tasks in the same order under every arm.
    """
    for arm in arms:
        if arm not in ARMS:
            raise PilotError(f"unknown arm {arm!r}; known: {', '.join(ARMS)}")
    groups = split_sessions(tasks, size, seed)
    rng = random.Random(seed + 1)
    sessions: list[dict[str, Any]] = [
        {"group": index + 1, "arm": arm, "tasks": [task.id for task in group]} for index, group in enumerate(groups) for arm in arms
    ]
    rng.shuffle(sessions)
    used: set[str] = set()

    def fresh() -> str:
        # Not from the seeded generator: an id is also the key the lane server accepts calls
        # under, so it must not be computable from the public task list.
        while True:
            name = "".join(secrets.choice(ID_ALPHABET) for _ in range(6))
            if name not in used:
                used.add(name)
                return name

    trials: list[dict[str, Any]] = []
    for index, session in enumerate(sessions):
        session["id"] = fresh()
        session["lane"] = index % max(1, lanes)
        session["trials"] = []
        for part, task_id in enumerate(session["tasks"], 1):
            ident = fresh()
            session["trials"].append(ident)
            trials.append({
                "id": ident, "task": task_id, "arm": session["arm"], "rep": 1, "lane": session["lane"],
                "session": session["id"], "group": session["group"], "part": part, "parts": len(session["tasks"]),
            })
    return {"sessions": sessions, "trials": trials}


# -- the lane server ---------------------------------------------------------------------

DONE_MORE = "Recorded. This request is closed: go on to the next request with its own command."


class SessionLaneServer(LaneServer):
    """The lane server for a long-session run. It serves a session as its trials in order,
    exactly as the single-task server does; only its reply to ``done`` differs, because a
    request that is not the last of its session must not tell the agent to stop."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.session_trials: dict[str, list[str]] = {}

    def set_sessions(self, sessions: list[dict[str, Any]]) -> None:
        self.session_trials = {trial: list(session["trials"]) for session in sessions for trial in session["trials"]}

    def done(self, trial_id: str, answer: str) -> tuple[str, bool]:
        text, is_error = super().done(trial_id, answer)
        trials = self.session_trials.get(trial_id) or []
        if not is_error and text.startswith("Recorded.") and trials and trial_id != trials[-1]:
            return DONE_MORE, False
        return text, is_error


# -- the prompt --------------------------------------------------------------------------


def _remove_quietly(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def session_hook_contexts(requests: list[str], project_dir: str, db_path: str, key: str) -> list[str]:
    """What the prompt hook adds to each request of one session, in order.

    The first is what a fresh session gets. For each later one the hook's own session memory
    decides what is repeated: it stays silent when a pack holds nothing new, and it stops
    adding text once a session has had its fill. The state it keeps for this is removed again.
    """
    from ..hook import _state_path, context_for_prompt

    session_id = f"pilot-{key}"
    path = _state_path(session_id)
    _remove_quietly(path)
    try:
        return [context_for_prompt(request, project_dir, session_id=session_id, db_path=db_path) for request in requests]
    finally:
        _remove_quietly(path)


def build_session_prompt(
    commands: list[str], requests: list[str], info: dict[str, Any], hook_texts: list[str] | None = None, map_text: str = "", arm_instructions: str = ""
) -> str:
    """The whole first message of one session: what ``pilot_run.build_prompt`` gives a single
    task, for several requests that each have their own command."""
    if len(commands) != len(requests) or len(requests) < 2:
        raise PilotError("a session prompt needs one command per request and at least two requests")
    count = len(requests)
    parts = [
        "You are operating an Unreal Engine 5.9 editor for a user. A small sample project is open in it.",
        f"The user has {count} requests for this session. Do them one after another, in the order given.",
        "You reach the editor through a command, run with the Bash tool. Each request has its own command, given with the request below; "
        "the commands differ only in the name of the script:\n\n"
        f"    {commands[0]} <tool> '<JSON arguments>'\n\n"
        "It is a thin client for the editor's MCP server. The JSON arguments can also be given on standard input "
        "(a heredoc) instead of in quotes. The server offers these tools:\n\n" + tools_block(info),
    ]
    instructions = "\n".join(text for text in (str(info.get("instructions") or "").strip(), arm_instructions.strip()) if text)
    if instructions:
        parts.append("Instructions from the editor's MCP server:\n" + instructions)
    parts.append(
        "A result longer than 28,000 characters comes in pages; the first page ends with the command for the next one. "
        "The first command of each request can take a minute or two while its editor starts."
    )
    parts.append(
        "Each request runs against its own fresh copy of the same project in the same editor build: a change made for one request "
        "is not there for the next one, and everything else is the same."
    )
    parts.append(
        "Rules for this session:\n"
        "- Use only those commands. Do not read, search or write files on this computer, do not use any other tool, and do not ask questions.\n"
        "- When a request is finished, run its command with:  done '<one line: what you did, or the answer if the request is a question>'\n"
        "  Then go on to the next request with the next command. A request's command stops working after its done, and once a later "
        "request's command has been used.\n"
        "- After the done of the last request, stop. Call nothing after that."
    )
    if map_text:
        parts.append("Reference pinned by the project: every editor tool by name, grouped by toolset.\n\n" + map_text)
    blocks = []
    for index, (command, request) in enumerate(zip(commands, requests), 1):
        block = f"Request {index} of {count} (command: {command})\n{request}"
        hook_text = hook_texts[index - 1] if hook_texts and index <= len(hook_texts) else ""
        if hook_text:
            block += "\n\nContext added automatically by the project's prompt hook for this request:\n" + hook_text
        blocks.append(block)
    parts.append("The user's requests:\n\n" + "\n\n".join(blocks))
    return "\n\n".join(parts)


def write_session_workflow(path: str, name: str, lanes: list[list[dict[str, str]]], model: str, effort: str) -> None:
    """A workflow script that runs each lane's sessions in order, lanes side by side."""
    total = sum(len(lane) for lane in lanes)
    meta = {
        "name": name,
        "description": f"End-to-end pilot, long sessions: {total} agent sessions, {len(lanes)} editors side by side; each agent does several editor tasks in order",
        "phases": [{"title": "Sessions", "detail": "one agent per session; a lane runs its sessions in order"}],
    }
    options = {"phase": "Sessions", "model": model, "effort": effort}
    script = (
        f"export const meta = {json.dumps(meta, indent=2)}\n\n"
        f"const LANES = {json.dumps(lanes)}\n"
        f"const OPTIONS = {json.dumps(options)}\n\n"
        "phase('Sessions')\n"
        "const finished = await parallel(LANES.map((sessions, lane) => async () => {\n"
        "  let count = 0\n"
        "  for (const session of sessions) {\n"
        "    const reply = await agent(session.prompt, { ...OPTIONS, label: `session:${session.id}` })\n"
        "    if (reply !== null) count += 1\n"
        "    log(`lane ${lane + 1}: ${count} of ${sessions.length} done`)\n"
        "  }\n"
        "  return count\n"
        "}))\n"
        "return { sessions: LANES.reduce((sum, lane) => sum + lane.length, 0), finished: finished.reduce((sum, n) => sum + (n || 0), 0) }\n"
    )
    if len(script.encode("utf-8")) > MAX_WORKFLOW_BYTES:
        raise PilotError(f"the workflow script would be {len(script.encode('utf-8')):,} bytes, over the runner's limit; plan fewer sessions per run")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(script)


def prepare_sessions(
    root: str, run_name: str, tasks: list[Task], arms: list[str], size: int, lanes: int, seed: int, graph_db: str, port: int, model: str = "opus", effort: str = "max"
) -> dict[str, Any]:
    """Write everything a long-session run needs into ``<root>/runs/<run_name>`` and return a summary.

    The folder is one the lane server can serve as it is (``ucli bench pilot serve``): its
    plan lists ordinary trials. ``prompts.json`` holds one prompt per session.
    """
    run_dir = os.path.join(root, "runs", run_name)
    if os.path.exists(os.path.join(run_dir, "plan.json")):
        raise FileExistsError(f"{run_dir} already holds a run; choose another name")
    os.makedirs(run_dir, exist_ok=True)
    plan = make_session_plan(tasks, arms, size, lanes, seed)
    write_clients(run_dir, plan["trials"], port)
    command = client_command(run_dir)
    by_id = {task.id: task for task in tasks}
    rows = {row["id"]: row for row in plan["trials"]}
    infos = {name: template_info(root, name) for name in sorted({TEMPLATE_OF_ARM[arm] for arm in arms})}
    gateway_info: dict[str, Any] = {}
    if "gateway" in arms:
        # What a client of `ucli mcp` holds at start, as in the single-task pilot.
        from ..gateway import META_TOOLS, Gateway

        gateway = Gateway(None, graph_db)
        own = [{"name": tool["name"], "description": tool.get("description"), "inputSchema": tool.get("inputSchema")} for tool in gateway.tools()]
        editor = [tool for tool in infos["stock"]["tools"] if tool.get("name") in META_TOOLS]
        gateway_info = {"tools": own + editor, "instructions": gateway.instructions()}
    map_text = name_map(graph_db) if "map" in arms else ""
    stock_project = template_dir(root, "stock")
    prompts: dict[str, str] = {}
    silent = 0
    queues: list[list[dict[str, str]]] = [[] for _ in range(max(1, lanes))]
    for session in plan["sessions"]:
        arm = session["arm"]
        requests = [by_id[task_id].request for task_id in session["tasks"]]
        commands = [command.format(id=ident) for ident in session["trials"]]
        hook_texts = session_hook_contexts(requests, stock_project, graph_db, f"{run_name}-{session['id']}") if arm == "hook" else []
        prompt = build_session_prompt(
            commands, requests, gateway_info if arm == "gateway" else infos[TEMPLATE_OF_ARM[arm]],
            hook_texts=hook_texts, map_text=map_text if arm == "map" else "", arm_instructions=ARM_INSTRUCTIONS.get(arm, ""),
        )
        session["prompt_chars"] = len(prompt)
        session["hook_chars"] = sum(len(text) for text in hook_texts)
        session["hook_silent"] = sum(1 for text in hook_texts if not text)
        silent += session["hook_silent"]
        for ident, text in zip(session["trials"], hook_texts):
            rows[ident]["hook_chars"] = len(text)
        prompts[session["id"]] = prompt
        queues[session["lane"]].append({"id": session["id"], "prompt": prompt})
    with open(os.path.join(run_dir, "plan.json"), "w", encoding="utf-8") as handle:
        json.dump(
            {
                "run": run_name, "kind": "sessions", "arms": arms, "reps": 1, "size": size, "seed": seed, "model": model, "effort": effort,
                "port": port, "project": PROJECT_NAME, "graph_db": graph_db, "sessions": plan["sessions"], "trials": plan["trials"],
            },
            handle, indent=1,
        )
    with open(os.path.join(run_dir, "prompts.json"), "w", encoding="utf-8") as handle:
        json.dump(prompts, handle, indent=1)
    workflow = os.path.join(run_dir, "workflow.js")
    write_session_workflow(workflow, f"ucli-pilot-{run_name}", [queue for queue in queues if queue], model, effort)
    return {
        "run_dir": run_dir, "sessions": len(plan["sessions"]), "trials": len(plan["trials"]), "workflow": workflow,
        "sizes": sorted({len(session["tasks"]) for session in plan["sessions"]}), "hook_silent": silent,
    }


# -- scoring -----------------------------------------------------------------------------


def read_session_turns(path: str) -> dict[str, Any]:
    """Every request one agent sent, in order: its size, what it cost and the commands it ran.

    The same reading as ``pilot_score.read_transcript`` (a message is counted once, however
    many content blocks it was logged with), kept turn by turn instead of summed.
    """
    order: list[str] = []
    usage: dict[str, dict[str, int]] = {}
    tools: dict[str, list[tuple[str, str]]] = {}
    seen: set[str] = set()
    model = ""
    for row in _lines(path):
        message = row.get("message")
        if not isinstance(message, dict) or row.get("type", message.get("role")) != message.get("role"):
            continue
        if message.get("role") != "assistant":
            continue
        model = str(message.get("model") or model)
        ident = str(message.get("id") or row.get("uuid") or "")
        if not ident:
            continue
        if ident not in usage:
            usage[ident] = dict.fromkeys(USAGE_FIELDS, 0)
            tools[ident] = []
            order.append(ident)
        reported = message.get("usage") or {}
        for name in USAGE_FIELDS:
            value = reported.get(name)
            if isinstance(value, int):
                usage[ident][name] = max(usage[ident][name], value)
        content = message.get("content")
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            name, command = str(block.get("name") or ""), str((block.get("input") or {}).get("command") or "")
            key = str(block.get("id") or f"{ident}|{name}|{command}")  # a block logged twice is one tool use
            if key in seen:
                continue
            seen.add(key)
            tools[ident].append((name, command))
    price = PRICES.get(model) or PRICES["claude-opus-5-5"]
    turns = []
    for ident in order:
        used = usage[ident]
        turns.append({
            "prompt": used["input_tokens"] + used["cache_creation_input_tokens"] + used["cache_read_input_tokens"],
            "output": used["output_tokens"],
            # Priced as pilot_score prices a trial: every cache write as a five-minute entry.
            "cost": price.input_cost(used["input_tokens"])
            + price.input_cost(used["cache_creation_input_tokens"]) * price.cache_write_multiplier
            + price.input_cost(used["cache_read_input_tokens"]) * price.cache_read_multiplier
            + price.output_cost(used["output_tokens"]),
            "tools": tools[ident],
        })
    return {"model": model, "turns": turns}


def cut_session(turns: list[dict[str, Any]], trial_ids: list[str]) -> list[int]:
    """The index of the last turn of each request: the turn that ran its ``done``, or failing
    that the last turn that used its command. The last request also gets whatever follows.
    A request the agent never touched ends where the one before it ended (no turns of its own)."""
    wanted = set(trial_ids)
    done_at: dict[str, int] = {}
    last_use: dict[str, int] = {}
    for index, turn in enumerate(turns):
        for name, command in turn["tools"]:
            if name != "Bash":
                continue
            text = command.replace("\\", "/")
            for ident in COMMAND_OF.findall(text):
                if ident in wanted:
                    last_use[ident] = index
            for ident in DONE_OF.findall(text):
                if ident in wanted:
                    done_at.setdefault(ident, index)
    ends: list[int] = []
    previous = -1
    for ident in trial_ids:
        end = done_at.get(ident, last_use.get(ident, previous))
        end = max(end, previous)
        ends.append(end)
        previous = end
    if ends and turns:
        ends[-1] = len(turns) - 1
    return ends


def _session_transcripts(folders: list[str], first_trials: dict[str, str]) -> dict[str, tuple[str, dict[str, Any]]]:
    """Each session's transcript: the one whose prompt names the session's first command (the last such file wins)."""
    found: dict[str, tuple[str, dict[str, Any]]] = {}
    for folder in folders:
        for base, _dirs, names in os.walk(folder):
            for name in sorted(names):
                if name.endswith(".jsonl") and name.startswith("agent-"):
                    path = os.path.join(base, name)
                    parsed = read_transcript(path)
                    if parsed and parsed["trial"] in first_trials:
                        found[first_trials[parsed["trial"]]] = (path, parsed)
    return found


def _relative(base: float, other: float) -> float:
    return round((other - base) / base, 4) if base else 0.0


def score_sessions(run_dir: str, transcripts: str | list[str], baseline: str = "stock", draws: int = 5000, seed: int = 7) -> dict[str, Any]:
    """Join a long-session run's logs and transcripts: per session, per request and by session length."""
    with open(os.path.join(run_dir, "plan.json"), encoding="utf-8") as handle:
        plan = json.load(handle)
    if not plan.get("sessions"):
        raise PilotError(f"{run_dir} is not a long-session run (its plan has no sessions); score it with `ucli bench pilot score`")
    folders = [transcripts] if isinstance(transcripts, str) else list(transcripts)
    # The lane server's side of every request (calls, sizes, the check's verdict), read exactly
    # as for a single-task run. Its token columns are not used: a session has one transcript.
    single = score_run(run_dir, folders, baseline, draws=10, seed=seed)
    server = {row["id"]: row for row in single["trials"]}
    checked = {row["id"] for row in _lines(os.path.join(run_dir, "trials.jsonl"))}
    found = _session_transcripts(folders, {session["trials"][0]: session["id"] for session in plan["sessions"]})

    read: dict[str, dict[str, Any]] = {}
    floor: dict[int, int] = {}
    for session in plan["sessions"]:
        if session["id"] not in found:
            continue
        path, parsed = found[session["id"]]
        series = read_session_turns(path)
        if not series["turns"]:
            continue
        read[session["id"]] = {"parsed": parsed, "turns": series["turns"]}
        first = series["turns"][0]["prompt"]
        floor[session["group"]] = min(floor.get(session["group"], first), first)

    sessions: list[dict[str, Any]] = []
    parts: list[dict[str, Any]] = []
    for session in plan["sessions"]:
        ident, arm, group, trial_ids = session["id"], session["arm"], session["group"], list(session["trials"])
        data = read.get(ident)
        # A session counts once its agent ran and its first request has a verdict. A request the
        # agent never reached has no verdict: it counts as not passed, not as a check error.
        ran = data is not None and trial_ids[0] in checked
        turns = data["turns"] if data else []
        prompts = [turn["prompt"] for turn in turns]
        ends = cut_session(turns, trial_ids) if turns else [-1] * len(trial_ids)
        base = floor.get(group, 0)
        before_tokens, before_end, spent = base, -1, 0.0
        session_parts = []
        for index, trial in enumerate(trial_ids):
            row = server.get(trial) or {}
            end = ends[index]
            last = index == len(trial_ids) - 1
            after = (prompts[-1] if last or end + 1 >= len(prompts) else prompts[end + 1]) if prompts else 0
            cost = sum(turn["cost"] for turn in turns[before_end + 1 : end + 1])
            spent += cost
            part = {
                "session": ident, "arm": arm, "group": group, "part": index + 1, "id": trial, "task": row.get("task") or session["tasks"][index],
                "ran": ran, "passed": bool(row.get("passed")), "check_error": bool(row.get("check_error")), "done_called": bool(row.get("done_called")),
                "answer_chars": int(row.get("answer_chars") or 0), "check_detail": str(row.get("check_detail") or ""),
                "calls": int(row.get("calls") or 0), "errors": int(row.get("errors") or 0),
                "result_chars": int(row.get("result_chars") or 0), "delivered_chars": int(row.get("delivered_chars") or 0),
                "budget_cuts": int(row.get("budget_cuts") or 0), "budget_cut_chars": int(row.get("budget_cut_chars") or 0),
                "seconds": float(row.get("seconds") or 0.0), "hook_chars": int(row.get("hook_chars") or 0),
                "calls_by_tool": row.get("calls_by_tool") or {}, "call_log": row.get("call_log") or [],
                "turns": max(0, end - before_end),
                "context_after_tokens": max(0, after - base) if ran else 0,
                "context_added_tokens": max(0, after - before_tokens) if ran else 0,
                "cost_usd": round(cost, 6), "cumulative_cost_usd": round(spent, 6),
            }
            before_tokens, before_end = after, end
            session_parts.append(part)
        parsed = data["parsed"] if data else {}
        commands = [command.replace("\\", "/") for turn in turns for name, command in turn["tools"] if name == "Bash"]
        others = [name for turn in turns for name, _command in turn["tools"] if name not in ("Bash", "Skill")]
        wanted = set(trial_ids)
        strays = [command for command in commands if not wanted.intersection(COMMAND_OF.findall(command))]
        sessions.append({
            "id": ident, "arm": arm, "group": group, "lane": session["lane"], "parts": len(trial_ids), "tasks": list(session["tasks"]),
            "prompt_chars": int(session.get("prompt_chars") or 0), "hook_chars": int(session.get("hook_chars") or 0), "hook_silent": int(session.get("hook_silent") or 0),
            "ran": ran,
            "passed_parts": sum(1 for part in session_parts if part["passed"]),
            "check_errors": sum(1 for part in session_parts if part["check_error"]),
            "done_called": sum(1 for part in session_parts if part["done_called"]),
            "calls": sum(part["calls"] for part in session_parts), "errors": sum(part["errors"] for part in session_parts),
            "result_chars": sum(part["result_chars"] for part in session_parts), "delivered_chars": sum(part["delivered_chars"] for part in session_parts),
            "seconds": round(sum(part["seconds"] for part in session_parts), 1),
            "turns": len(turns),
            "first_prompt_tokens": prompts[0] if prompts else 0, "last_prompt_tokens": prompts[-1] if prompts else 0,
            "peak_prompt_tokens": max(prompts) if prompts else 0,
            "context_drops": sum(1 for a, b in zip(prompts, prompts[1:]) if b < a - CONTEXT_DROP),
            "session_context_tokens": max(0, prompts[-1] - base) if prompts and ran else 0,
            "prompt_tokens_processed": sum(prompts), "output_tokens": sum(turn["output"] for turn in turns),
            "cost_usd": round(sum(turn["cost"] for turn in turns), 6), "cost_as_billed_usd": float(parsed.get("cost_as_billed_usd") or 0.0),
            "model": str(parsed.get("model") or ""), "prefix_digest": str(parsed.get("prefix_digest") or ""),
            "skill_loads": int(parsed.get("skill_loads") or 0),
            "off_script": len(others) + len(strays),
            "answers_piped": sum(1 for command in commands if DONE_PIPED.search(command.strip())),
        })
        parts.extend(session_parts)

    valid_sessions = [row for row in sessions if row["ran"]]
    valid_parts = [row for row in parts if row["ran"] and not row["check_error"]]
    longest = max((row["parts"] for row in sessions), default=0)
    arms: dict[str, Any] = {}
    for arm in plan["arms"]:
        own_sessions = [row for row in valid_sessions if row["arm"] == arm]
        own_parts = [row for row in valid_parts if row["arm"] == arm]
        passed = sum(1 for row in own_parts if row["passed"])
        low, high = wilson(passed, len(own_parts))
        by_part = []
        for number in range(1, longest + 1):
            here = [row for row in own_parts if row["part"] == number]
            if here:
                by_part.append({
                    "part": number, "n": len(here), "passed": sum(1 for row in here if row["passed"]),
                    "context_added_tokens": round(statistics.fmean(row["context_added_tokens"] for row in here), 1),
                    "context_after_tokens": round(statistics.fmean(row["context_after_tokens"] for row in here), 1),
                    "cost_usd": round(statistics.fmean(row["cost_usd"] for row in here), 6),
                    "cumulative_cost_usd": round(statistics.fmean(row["cumulative_cost_usd"] for row in here), 6),
                    "calls": round(statistics.fmean(row["calls"] for row in here), 3),
                    "delivered_chars": round(statistics.fmean(row["delivered_chars"] for row in here), 1),
                })
        arms[arm] = {
            "sessions": len(own_sessions), "parts": len(own_parts), "passed": passed,
            "pass_rate": round(passed / len(own_parts), 4) if own_parts else 0.0, "pass_rate_interval": [round(low, 4), round(high, 4)],
            "off_script_sessions": sum(1 for row in own_sessions if row["off_script"]),
            "context_drops": sum(row["context_drops"] for row in own_sessions),
            "per_session": {metric: _summary([float(row[metric]) for row in own_sessions]) for metric in SESSION_METRICS + ("last_prompt_tokens", "peak_prompt_tokens")},
            "per_part": {metric: _summary([float(row[metric]) for row in own_parts]) for metric in PART_METRICS},
            "by_part": by_part,
            "calls_by_tool_mean": {
                name: round(sum(row["calls_by_tool"].get(name, 0) for row in own_parts) / len(own_parts), 3)
                for name in sorted({name for row in own_parts for name in row["calls_by_tool"]})
            } if own_parts else {},
        }

    rng = random.Random(seed)
    session_cell = {(row["group"], row["arm"]): row for row in valid_sessions}
    part_cell = {(row["group"], row["part"], row["arm"]): row for row in valid_parts}
    paired: dict[str, Any] = {}
    for arm in plan["arms"]:
        if arm == baseline:
            continue
        groups = sorted(group for (group, name) in session_cell if name == arm and (group, baseline) in session_cell)
        entry: dict[str, Any] = {"sessions": len(groups), "session_metrics": {}, "part_metrics": {}, "by_length": []}
        for metric in SESSION_METRICS:
            base_values = [float(session_cell[(group, baseline)][metric]) for group in groups]
            arm_values = [float(session_cell[(group, arm)][metric]) for group in groups]
            differences = [b - a for a, b in zip(base_values, arm_values)]
            base_mean = statistics.fmean(base_values) if base_values else 0.0
            arm_mean = statistics.fmean(arm_values) if arm_values else 0.0
            entry["session_metrics"][metric] = {
                "baseline_mean": round(base_mean, 4), "arm_mean": round(arm_mean, 4), "mean_difference": round(arm_mean - base_mean, 4),
                "relative": _relative(base_mean, arm_mean),
                "sessions_lower": sum(1 for d in differences if d < 0), "sessions_higher": sum(1 for d in differences if d > 0),
            }
        keys = sorted((group, part) for (group, part, name) in part_cell if name == arm and (group, part, baseline) in part_cell)
        entry["parts"] = len(keys)
        for metric in PART_METRICS:
            base_values = [float(part_cell[(group, part, baseline)][metric]) for group, part in keys]
            arm_values = [float(part_cell[(group, part, arm)][metric]) for group, part in keys]
            differences = [b - a for a, b in zip(base_values, arm_values)]
            low, high = _bootstrap(differences, draws, rng)
            base_mean = statistics.fmean(base_values) if base_values else 0.0
            arm_mean = statistics.fmean(arm_values) if arm_values else 0.0
            entry["part_metrics"][metric] = {
                "baseline_mean": round(base_mean, 4), "arm_mean": round(arm_mean, 4), "mean_difference": round(arm_mean - base_mean, 4),
                # Requests are resampled as if independent; the requests of one session share a context.
                "interval": [round(low, 4), round(high, 4)], "relative": _relative(base_mean, arm_mean),
                "parts_lower": sum(1 for d in differences if d < 0), "parts_higher": sum(1 for d in differences if d > 0),
            }
        pass_base = [float(part_cell[(group, part, baseline)]["passed"]) for group, part in keys]
        pass_arm = [float(part_cell[(group, part, arm)]["passed"]) for group, part in keys]
        entry["pass_rate"] = {
            "baseline_mean": round(statistics.fmean(pass_base), 4) if pass_base else 0.0,
            "arm_mean": round(statistics.fmean(pass_arm), 4) if pass_arm else 0.0,
            "mean_difference": round(statistics.fmean(pass_arm) - statistics.fmean(pass_base), 4) if pass_base else 0.0,
        }
        # After k requests: what the session has added to the context so far and what it has cost
        # so far, over the groups in which both setups have a request k.
        for number in range(1, longest + 1):
            both = [group for group in groups if (group, number, baseline) in part_cell and (group, number, arm) in part_cell]
            if not both:
                continue
            base_context = statistics.fmean(part_cell[(group, number, baseline)]["context_after_tokens"] for group in both)
            arm_context = statistics.fmean(part_cell[(group, number, arm)]["context_after_tokens"] for group in both)
            base_cost = statistics.fmean(part_cell[(group, number, baseline)]["cumulative_cost_usd"] for group in both)
            arm_cost = statistics.fmean(part_cell[(group, number, arm)]["cumulative_cost_usd"] for group in both)
            base_added = statistics.fmean(part_cell[(group, number, baseline)]["context_added_tokens"] for group in both)
            arm_added = statistics.fmean(part_cell[(group, number, arm)]["context_added_tokens"] for group in both)
            entry["by_length"].append({
                "tasks": number, "sessions": len(both),
                "baseline_context_tokens": round(base_context, 1), "arm_context_tokens": round(arm_context, 1), "context_relative": _relative(base_context, arm_context),
                "baseline_cost_usd": round(base_cost, 6), "arm_cost_usd": round(arm_cost, 6), "cost_relative": _relative(base_cost, arm_cost),
                "baseline_added_tokens": round(base_added, 1), "arm_added_tokens": round(arm_added, 1),
            })
        paired[arm] = entry

    from .evalset import file_hash

    record = dict(single["provenance"])
    record["pilot_long_sha256_16"] = file_hash(os.path.abspath(__file__))
    settings = dict(single["settings"])
    settings.update(context_drop_tokens=CONTEXT_DROP, session_size=plan.get("size"), bootstrap_draws=draws)
    prefixes: dict[str, int] = {}
    for row in valid_sessions:
        if row["prefix_digest"]:
            prefixes[row["prefix_digest"]] = prefixes.get(row["prefix_digest"], 0) + 1
    settings["prefix_versions"] = prefixes
    return {
        "run": plan.get("run"), "kind": "sessions",
        "model": sorted({row["model"] for row in sessions if row["model"]}), "effort": plan.get("effort"),
        "arms_order": plan["arms"], "baseline": baseline, "price_source": single["price_source"], "provenance": record, "settings": settings,
        "planned_sessions": len(sessions), "scored_sessions": len(valid_sessions), "planned_parts": len(parts), "scored_parts": len(valid_parts),
        "check_errors": sum(1 for row in parts if row["ran"] and row["check_error"]),
        "arms": arms, "paired_vs_baseline": paired, "sessions": sessions, "parts": parts,
    }


def render_text(result: dict[str, Any]) -> str:
    """A terminal summary of a scored long-session run."""
    lines = [
        f"run {result['run']}: {result['scored_sessions']} of {result['planned_sessions']} sessions scored, "
        f"{result['scored_parts']} of {result['planned_parts']} requests ({result['check_errors']} check errors); model {', '.join(result['model']) or '?'}",
        f"{'arm':8} {'sessions':>8} {'passed':>9} {'calls':>7} {'turns':>7} {'context added':>14} {'last request':>13} {'cost $':>8} {'drops':>6}",
    ]
    for arm in result["arms_order"]:
        data = result["arms"][arm]
        each = data["per_session"]
        lines.append(
            f"{arm:8} {data['sessions']:>8} {data['passed']:>4}/{data['parts']:<4} {each['calls']['mean']:>7.1f} {each['turns']['mean']:>7.1f} "
            f"{each['session_context_tokens']['mean']:>14,.0f} {each['last_prompt_tokens']['mean']:>13,.0f} {each['cost_usd']['mean']:>8.2f} {data['context_drops']:>6}"
        )
    for arm, entry in result["paired_vs_baseline"].items():
        lines.append(f"{arm} vs {result['baseline']} over {entry['sessions']} sessions, {entry['parts']} requests:")
        for metric in ("session_context_tokens", "cost_usd", "calls", "turns"):
            value = entry["session_metrics"][metric]
            lines.append(
                f"  per session {metric:24} {value['baseline_mean']:>12,.2f} -> {value['arm_mean']:>12,.2f}  {value['relative']:+.0%}  "
                f"lower in {value['sessions_lower']}, higher in {value['sessions_higher']}"
            )
        added = entry["part_metrics"]["context_added_tokens"]
        lines.append(
            f"  per request context added      {added['baseline_mean']:>12,.0f} -> {added['arm_mean']:>12,.0f}  {added['relative']:+.0%}  "
            f"lower on {added['parts_lower']}, higher on {added['parts_higher']}"
        )
        lines.append("  after k requests: context added so far (change), cost so far (change)")
        for row in entry["by_length"]:
            lines.append(
                f"    {row['tasks']:>2}: {row['baseline_context_tokens']:>9,.0f} -> {row['arm_context_tokens']:>9,.0f} ({row['context_relative']:+.0%})   "
                f"${row['baseline_cost_usd']:.2f} -> ${row['arm_cost_usd']:.2f} ({row['cost_relative']:+.0%})"
            )
    return "\n".join(lines)
