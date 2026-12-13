"""Markdown for a scored long-session run: the "Long sessions" part of the benchmark page.

A scored long-session run is the dictionary ``ucli.bench.pilot_long.score_sessions`` returns
(``ucli bench pilot score-sessions --out``): ``arms[arm]`` with per-session and per-request
means, ``paired_vs_baseline[arm]`` with the change per session, per request and by session
length, and ``sessions`` and ``parts`` with each session's and each request's own numbers.
Every number printed here is read from that dictionary, and a sentence says "lower" or
"higher" from the sign of the number it prints.
"""

from __future__ import annotations

import statistics
from typing import Any

from .pilot_report import DISCOVERY_TOOLS, OWN_TOOLS, _int, _one, _pct, _signed, _usd, changed_since, held_out, join_names, label, model_name, shown

LENGTHS = (1, 2, 3, 4, 6, 8, 10, 12, 16, 20, 24)  # session lengths a by-length table shows, when the run has them
WORDS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve")


def has_sessions(result: dict[str, Any] | None) -> bool:
    return bool(result) and (result or {}).get("kind") == "sessions" and bool(present_arms(result or {}))


def present_arms(result: dict[str, Any]) -> list[str]:
    """The run's setups in its own order, leaving out any without a scored session."""
    data = result.get("arms") or {}
    return [arm for arm in result.get("arms_order") or data if (data.get(arm) or {}).get("sessions")]


def compared_arms(result: dict[str, Any]) -> list[str]:
    paired = result.get("paired_vs_baseline") or {}
    return [arm for arm in present_arms(result) if (paired.get(arm) or {}).get("sessions")]


def scored_parts(result: dict[str, Any]) -> list[dict[str, Any]]:
    return [row for row in result.get("parts") or [] if row.get("ran") and not row.get("check_error")]


def longest(result: dict[str, Any]) -> int:
    return max((int(row.get("parts") or 0) for row in result.get("sessions") or []), default=0)


def sessions_per_setup(result: dict[str, Any]) -> int:
    return max((int((result["arms"][arm] or {}).get("sessions") or 0) for arm in present_arms(result)), default=0)


def _number(count: int) -> str:
    return WORDS[count] if 0 <= count < len(WORDS) else str(count)


def _tasks_word(result: dict[str, Any]) -> str:
    return "held-out tasks" if held_out(result) else "tasks"


def _sizes(result: dict[str, Any]) -> str:
    sizes = sorted({int(row.get("parts") or 0) for row in result.get("sessions") or []})
    return " or ".join(str(size) for size in sizes)


def _change(relative: float) -> str:
    return _signed(100 * relative, 0, "%")


def _per_session(result: dict[str, Any], arm: str, metric: str) -> float:
    return float((((result["arms"][arm].get("per_session") or {}).get(metric)) or {}).get("mean") or 0.0)


def _passed_cell(data: dict[str, Any]) -> str:
    low, high = (data.get("pass_rate_interval") or [0.0, 0.0])[:2]
    return f"{data.get('passed', 0)} of {data.get('parts', 0)} ({_pct(low)} to {_pct(high)})"


# -- the run in one sentence ---------------------------------------------------------------------


def run_line(result: dict[str, Any]) -> str:
    arms = present_arms(result)
    each = sessions_per_setup(result)
    trouble = []
    missing = int(result.get("planned_sessions") or 0) - int(result.get("scored_sessions") or 0)
    if missing:
        trouble.append(f"{missing} session{'' if missing == 1 else 's'} did not run")
    if result.get("check_errors"):
        trouble.append(f"{result['check_errors']} requests were set aside because the editor or the check failed")
    off = sum(int((result["arms"][arm] or {}).get("off_script_sessions") or 0) for arm in arms)
    if off:
        trouble.append(f"in {off} session{'' if off == 1 else 's'} the agent also used a tool other than the editor client")
    return (
        f"{_number(each).capitalize()} session{'' if each == 1 else 's'} of {_sizes(result)} {_tasks_word(result)} under each of {len(arms)} setups, one run of each: "
        f"{result.get('planned_sessions', 0)} sessions and {result.get('planned_parts', 0)} requests, {result.get('scored_parts', 0)} scored"
        + (f" ({'; '.join(trouble)})" if trouble else "")
        + f". Model: {model_name(result)}"
        + (f", {result['effort']} effort" if result.get("effort") else "")
        + "."
    )


# -- tables --------------------------------------------------------------------------------------


def sessions_table(result: dict[str, Any]) -> list[str]:
    """Per setup: requests passed with the interval, then means per session."""
    lines = [
        "| Setup | Requests passed (95% interval) | Tool calls | Model turns | Tokens the session added | Context at the last request (tokens) | Characters of tool results received | Cost at list prices |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for arm in present_arms(result):
        data = result["arms"][arm]
        lines.append(
            f"| {shown(arm)} | {_passed_cell(data)} | {_one(_per_session(result, arm, 'calls'))} | {_one(_per_session(result, arm, 'turns'))} | "
            f"{_int(_per_session(result, arm, 'session_context_tokens'))} | {_int(_per_session(result, arm, 'last_prompt_tokens'))} | "
            f"{_int(_per_session(result, arm, 'delivered_chars'))} | {_usd(_per_session(result, arm, 'cost_usd'))} |"
        )
    return lines


def _by_length_rows(result: dict[str, Any]) -> dict[int, dict[str, dict[str, Any]]]:
    """``{tasks done: {setup: by_length entry}}`` for the lengths every compared setup has."""
    paired = result.get("paired_vs_baseline") or {}
    rows: dict[int, dict[str, dict[str, Any]]] = {}
    for arm in compared_arms(result):
        for entry in paired[arm].get("by_length") or []:
            rows.setdefault(int(entry["tasks"]), {})[arm] = entry
    arms = compared_arms(result)
    return {tasks: row for tasks, row in rows.items() if all(arm in row for arm in arms)}


def shown_lengths(result: dict[str, Any]) -> list[int]:
    rows = _by_length_rows(result)
    if not rows:
        return []
    last = max(rows)
    return [tasks for tasks in sorted(rows) if tasks in LENGTHS or tasks == last]


def by_length_table(result: dict[str, Any], what: str) -> list[str]:
    """After k requests: what the session has added to the context so far (``what`` "context"),
    or what it has cost so far ("cost"): the baseline's mean, then each setup's mean with its change."""
    arms = compared_arms(result)
    rows = _by_length_rows(result)
    baseline = str(result.get("baseline") or "")
    if not arms or not rows:
        return []
    unit = "tokens added so far" if what == "context" else "cost so far"
    lines = [f"| Tasks done | {label(baseline)}: {unit} | " + " | ".join(shown(arm) for arm in arms) + " |", "|---:|---:|" + "---:|" * len(arms)]
    for tasks in shown_lengths(result):
        row = rows[tasks]
        first = row[arms[0]]
        if what == "context":
            cells = [f"{_int(row[arm]['arm_context_tokens'])} ({_change(row[arm]['context_relative'])})" for arm in arms]
            lines.append(f"| {tasks} | {_int(first['baseline_context_tokens'])} | " + " | ".join(cells) + " |")
        else:
            cells = [f"{_usd(row[arm]['arm_cost_usd'])} ({_change(row[arm]['cost_relative'])})" for arm in arms]
            lines.append(f"| {tasks} | {_usd(first['baseline_cost_usd'])} | " + " | ".join(cells) + " |")
    return lines


def place_groups(count: int) -> list[tuple[str, range]]:
    """The places in a session a table groups: the first request, then the rest in two halves."""
    if count < 1:
        return []
    groups = [("First request", range(1, 2))]
    half = (count + 1) // 2
    if half >= 2:
        groups.append((f"Requests 2 to {half}" if half > 2 else "Request 2", range(2, half + 1)))
    if count > max(half, 1):
        groups.append((f"Requests {half + 1} to {count}" if count > half + 1 else f"Request {count}", range(max(half, 1) + 1, count + 1)))
    return groups


def per_request_table(result: dict[str, Any]) -> list[str]:
    """What one request added to the context, by its place in the session, with its tool calls."""
    arms = present_arms(result)
    parts = scored_parts(result)
    lines = ["| Place in the session | " + " | ".join(shown(arm) for arm in arms) + " |", "|---|" + "---:|" * len(arms)]
    for name, places in place_groups(longest(result)):
        cells = []
        for arm in arms:
            rows = [row for row in parts if row["arm"] == arm and row["part"] in places]
            if rows:
                cells.append(f"{_int(statistics.fmean(row['context_added_tokens'] for row in rows))} ({_one(statistics.fmean(row['calls'] for row in rows))} calls)")
            else:
                cells.append("none")
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    return lines


def _reply_chars(row: dict[str, Any]) -> tuple[int, int, int]:
    """Characters one request received from the engine's discovery tools, from UnrealCLI's own tools, and its ``list_toolsets`` calls."""
    discovery = own = listings = 0
    for entry in row.get("call_log") or []:
        target, received = str(entry[0]), int(entry[4])
        if target in DISCOVERY_TOOLS:
            discovery += received
            listings += int(target == "list_toolsets")
        elif target in OWN_TOOLS or target.startswith("unrealcli."):
            own += received
    return discovery, own, listings


def discovery_table(result: dict[str, Any]) -> list[str]:
    """Where the looking-up happens: per setup, how often a session read the engine's listing,
    and the characters of discovery replies and of UnrealCLI's own replies a request received,
    for the first request and for each later one."""
    parts = scored_parts(result)
    lines = [
        "| Setup | `list_toolsets` calls per session | Engine discovery replies: first request | each later request | UnrealCLI's replies: first request | each later request |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for arm in present_arms(result):
        rows = [row for row in parts if row["arm"] == arm]
        sessions = max(1, int(result["arms"][arm].get("sessions") or 0))
        first = [_reply_chars(row) for row in rows if row["part"] == 1]
        later = [_reply_chars(row) for row in rows if row["part"] > 1]
        listings = sum(reply[2] for reply in first + later) / sessions

        def mean(replies: list[tuple[int, int, int]], index: int) -> str:
            return _int(statistics.fmean(reply[index] for reply in replies)) if replies else "none"

        lines.append(f"| {shown(arm)} | {_one(listings)} | {mean(first, 0)} | {mean(later, 0)} | {mean(first, 1)} | {mean(later, 1)} |")
    return lines


def failure_notes(result: dict[str, Any]) -> list[str]:
    """Each request that did not pass: where it was, and what the check said."""
    notes = []
    for row in result.get("parts") or []:
        if not row.get("ran") or row.get("passed"):
            continue
        if row.get("check_error"):
            why = "the editor or the check failed, so it was set aside"
        elif not row.get("done_called") and not row.get("turns"):
            why = "the agent never reached it"
        elif not row.get("done_called"):
            why = "the agent did not say it was done; the check ran on what it left and failed" + (f": {row['check_detail']}" if row.get("check_detail") else "")
        else:
            why = f"the check failed: {row.get('check_detail') or 'no detail recorded'}"
        notes.append(f"- {label(row['arm'])}, session group {row['group']}, request {row['part']} (`{row['task']}`): {why}.")
    return notes


# -- sentences -----------------------------------------------------------------------------------


def _session_change(result: dict[str, Any], arm: str, metric: str) -> dict[str, Any]:
    return ((result["paired_vs_baseline"][arm].get("session_metrics") or {}).get(metric)) or {}


def _direction(entry: dict[str, Any], sessions: int) -> str:
    lower, higher = int(entry.get("sessions_lower") or 0), int(entry.get("sessions_higher") or 0)
    if lower == sessions:
        return f"lower in {'both' if sessions == 2 else f'all {sessions}'} sessions" if sessions > 1 else "lower in the one session"
    if higher == sessions:
        return f"higher in {'both' if sessions == 2 else f'all {sessions}'} sessions" if sessions > 1 else "higher in the one session"
    return f"lower in {lower} of {sessions} sessions"


def _amount(relative: float, fewer: str = "fewer") -> str:
    """A relative change in words: "15% fewer", "8% more", or "as many" when it rounds to nothing."""
    percent = round(100 * relative)
    if percent == 0:
        return "the same" if fewer == "less" else "as many"
    return f"{abs(percent)}% {fewer if percent < 0 else 'more'}"


def paired_sentence(result: dict[str, Any]) -> str:
    """The change per session against the baseline, setup by setup: context, cost, calls."""
    baseline = label(str(result.get("baseline") or ""))
    parts = []
    for arm in compared_arms(result):
        sessions = int(result["paired_vs_baseline"][arm].get("sessions") or 0)
        context, cost, calls = (_session_change(result, arm, metric) for metric in ("session_context_tokens", "cost_usd", "calls"))
        parts.append(
            f"under {label(arm)} a session added {_amount(context.get('relative', 0.0))} tokens ({_direction(context, sessions)}), "
            f"cost {_amount(cost.get('relative', 0.0), 'less')} ({_direction(cost, sessions)}) and made {_amount(calls.get('relative', 0.0))} tool calls"
        )
    if not parts:
        return ""
    each = sessions_per_setup(result)
    return (
        f"Against {baseline} on the same tasks in the same order: {'; '.join(parts)}. These are changes of the mean over "
        f"{_number(each)} session{'' if each == 1 else 's'} per setup, too few for an interval."
    )


def per_request_sentence(result: dict[str, Any]) -> str:
    """The same comparison request by request, with the bootstrap interval the scorer drew."""
    baseline = label(str(result.get("baseline") or ""))
    parts = []
    for arm in compared_arms(result):
        entry = (result["paired_vs_baseline"][arm].get("part_metrics") or {}).get("context_added_tokens") or {}
        count = int(result["paired_vs_baseline"][arm].get("parts") or 0)
        low, high = (entry.get("interval") or [0.0, 0.0])[:2]
        parts.append(
            f"{label(arm)} {_signed(entry.get('mean_difference', 0.0))} tokens per request ({_change(entry.get('relative', 0.0))}; 95% interval "
            f"{_signed(low)} to {_signed(high)}; lower on {entry.get('parts_lower', 0)} of {count} requests)"
        )
    if not parts:
        return ""
    return (
        f"Request by request, paired with the same request at the same place under {baseline}: {'; '.join(parts)}. The interval resamples requests "
        "as if they were independent, and the requests of one session share a context, so it is narrower than the truth."
    )


def first_and_last(result: dict[str, Any]) -> list[tuple[str, float, float, int]]:
    """Per compared setup: the change in tokens added so far after the first request and after the last one."""
    rows = _by_length_rows(result)
    if not rows:
        return []
    first, last = min(rows), max(rows)
    return [(arm, float(rows[first][arm]["context_relative"]), float(rows[last][arm]["context_relative"]), last) for arm in compared_arms(result)]


def summary_point(result: dict[str, Any]) -> str:
    """One bullet for the page summary and the README headline."""
    if not has_sessions(result) or not compared_arms(result):
        return ""
    baseline = label(str(result.get("baseline") or ""))
    each = sessions_per_setup(result)
    ends = first_and_last(result)
    context = "; ".join(
        f"{label(arm)} {_change(_session_change(result, arm, 'session_context_tokens').get('relative', 0.0))}" for arm in compared_arms(result)
    )
    cost = "; ".join(f"{label(arm)} {_change(_session_change(result, arm, 'cost_usd').get('relative', 0.0))}" for arm in compared_arms(result))
    text = (
        f"**In one session of {_sizes(result)} {_tasks_word(result)}** (one agent doing them in order; {_number(each)} session{'' if each == 1 else 's'} per setup, "
        f"so no interval), change against {baseline}: tokens the session added: {context}; cost of the session: {cost}."
    )
    if ends:
        after = "; ".join(f"{label(arm)} {_change(first)}" for arm, first, _last, _count in ends)
        text += f" After the first task alone, the tokens added had changed by {after}."
    return text


def readme_lines(result: dict[str, Any] | None, page: str = "docs/benchmarks.md") -> list[str]:
    """What the README's PILOT block says about long sessions: one sentence and the by-length table."""
    if not has_sessions(result):
        return []
    result = result or {}
    each = sessions_per_setup(result)
    lines = [
        f"Long sessions: one agent did {_sizes(result)} of the same {_tasks_word(result)} in order in one session ({_number(each)} "
        f"session{'' if each == 1 else 's'} per setup). Tokens the session had added after k tasks, with the change against {label(str(result.get('baseline') or ''))}:",
        "",
    ]
    lines += by_length_table(result, "context")
    lines += ["", f"What a session cost, the per-request view and the limits are in [{page.rsplit('/', 1)[-1]}]({page}#long-sessions)."]
    return lines


def method_note(result: dict[str, Any] | None) -> str:
    """What the method's "one task per session" limit says once long sessions have been measured."""
    if not has_sessions(result):
        return ""
    result = result or {}
    each = sessions_per_setup(result)
    return (
        f"Sessions of {_sizes(result)} tasks were measured separately, with {_number(each)} session{'' if each == 1 else 's'} per setup: "
        "see [Long sessions](#long-sessions)."
    )


def smallest_first_request(result: dict[str, Any]) -> int:
    """The smallest first request (prompt tokens) any scored session sent: the harness's prefix plus the barest prompt."""
    return min((int(row.get("first_prompt_tokens") or 0) for row in result.get("sessions") or [] if row.get("ran") and row.get("first_prompt_tokens")), default=0)


def _single_prefix(single: dict[str, Any]) -> int:
    firsts = [int(row.get("first_prompt_tokens") or 0) for row in single.get("trials") or [] if row.get("ran") and not row.get("check_error")]
    return min((value for value in firsts if value > 0), default=0)


def _code_between(single: dict[str, Any], result: dict[str, Any]) -> str:
    """What the two result files say about the code: which of the files both record a digest for differ."""
    before, after = single.get("provenance") or {}, result.get("provenance") or {}
    harness = sorted(name for name, digest in (before.get("pilot_sha256_16") or {}).items() if (after.get("pilot_sha256_16") or {}).get(name) not in (None, digest))
    rules = sorted(name for name, digest in (before.get("rules_sha256_16") or {}).items() if (after.get("rules_sha256_16") or {}).get(name) not in (None, digest))
    if not harness and not rules:
        return "Every file whose digest both result files record is the same in both."
    changed = join_names([f"`{name}`" for name in harness + rules])
    text = f"Of the files whose digests both result files record, {changed} changed between the two runs"
    same_words = before.get("lexicon_sha256_16") and before.get("lexicon_sha256_16") == after.get("lexicon_sha256_16")
    if not rules and before.get("rules_sha256_16") and after.get("rules_sha256_16") and same_words:
        text += "; the router's rules and the vocabulary did not"
    return text + "."


def limits(result: dict[str, Any], single: dict[str, Any] | None = None) -> list[str]:
    each = sessions_per_setup(result)
    arms = present_arms(result)
    lines = [
        f"- **{_number(each).capitalize()} session{'' if each == 1 else 's'} per setup, one run of each.** A change per session is a change of two means and has no interval.",
        "- **A session here is one first message.** All of a session's requests are in the agent's first message. Each request then runs through its own "
        "client command against its own fresh copy of the project, so a change made for one request is not there for the next. A real session keeps "
        "one editor, and its requests arrive one at a time.",
    ]
    if "hook" in arms:
        silent = sum(int(row.get("hook_silent") or 0) for row in result.get("sessions") or [] if row.get("arm") == "hook")
        hook_chars = [int(row.get("hook_chars") or 0) for row in result.get("sessions") or [] if row.get("arm") == "hook" and row.get("ran")]
        size = f" (a mean of {_int(statistics.fmean(hook_chars))} characters per session)" if hook_chars else ""
        quiet = f" It stayed silent for {silent} request{'' if silent == 1 else 's'}." if silent else ""
        lines.append(
            "- **The prompt hook did not run live.** Its packs were computed before the session, one per request and in order, with the hook's own session "
            f"memory deciding what a later pack repeats{size}, and placed with their requests. Every pack is therefore in the context from the first turn, "
            f"which a live hook would add one prompt at a time.{quiet}"
        )
    if single and (single.get("provenance") or {}).get("pilot_sha256_16") and (result.get("provenance") or {}).get("pilot_sha256_16"):
        lines.append("- **The same tasks, a second time.** These are the tasks of the single-task run above, scored there first. " + _code_between(single, result))
        prefix = smallest_first_request(result), _single_prefix(single)
        if all(prefix) and prefix[0] != prefix[1]:
            lines.append(
                f"- **Request sizes do not compare across the two runs.** The smallest first request was {prefix[0]:,} tokens in this run and {prefix[1]:,} in the "
                "single-task run: the harness's own prefix and the session's standing instructions had changed in between. Tokens added are measured from "
                "each run's own smallest first request, so they do compare."
            )
    drops = sum(int((result["arms"][arm] or {}).get("context_drops") or 0) for arm in arms)
    peak = max((int(row.get("peak_prompt_tokens") or 0) for row in result.get("sessions") or []), default=0)
    if drops:
        lines.append(f"- In {drops} place{'' if drops == 1 else 's'} a request was much smaller than the one before it: the harness dropped or summarized context there.")
    elif peak:
        lines.append(f"- No session reached the point where the harness drops or summarizes context: the largest request was {peak:,} tokens.")
    lines.append("- Everything under the single-task run's known limits applies here too: one model, one small project, a command-line client, tasks written by language-model agents.")
    return lines


def provenance_line(result: dict[str, Any]) -> str:
    made = result.get("provenance") or {}
    if not made.get("ucli_version"):
        return "not recorded in the file"
    text = f"ucli {made['ucli_version']}"
    if made.get("lexicon_version") is not None:
        text += f", vocabulary version {made['lexicon_version']}"
    text += f" (sha256 `{made['lexicon_sha256_16']}`)" if made.get("lexicon_sha256_16") else ""
    if made.get("pilot_long_sha256_16"):
        text += f", `bench/pilot_long.py` sha256 `{made['pilot_long_sha256_16']}`"
    changed = changed_since(result)
    if changed:
        text += f". Changed since the run: {join_names([f'`{name}`' for name in changed])}"
    return text


# -- the section ---------------------------------------------------------------------------------


def section(result: dict[str, Any] | None, single: dict[str, Any] | None = None, figure: list[str] | None = None, source: str = "") -> list[str]:
    """The "Long sessions" part of the page; empty when no long-session run has been scored."""
    if not has_sessions(result):
        return []
    result = result or {}
    baseline = label(str(result.get("baseline") or ""))
    count = longest(result)
    lines = [
        "### Long sessions",
        "",
        "Every trial above is one task in a fresh session, which is the best case for anything that saves discovery: the engine's listing is read "
        "again in every session. Here one agent gets several requests and does them in order, so by a later request it already holds what the "
        "earlier ones made it look up." + (f" The result file is `{source}`." if source else ""),
        "",
        run_line(result),
        "",
    ]
    lines += sessions_table(result) + [""]
    paired = paired_sentence(result)
    if paired:
        lines += [paired, ""]
    context = by_length_table(result, "context")
    if context:
        lines += [
            f"**By session length.** What a session had added to the context after its first k tasks (mean over the sessions), and each setup's change against {baseline}:",
            "",
        ]
        lines += context + [""]
        lines += figure or []
        lines += ["What it had cost by then, at list prices:", ""] + by_length_table(result, "cost") + [""]
    lines += [
        f"**Request by request.** Tokens one request added to the context, by its place in the session, with its tool calls (mean over the requests at that place"
        + (f"; a session has {count} requests" if count else "")
        + "). What a setup adds up front counts in the first request:",
        "",
    ]
    lines += per_request_table(result) + [""]
    per_request = per_request_sentence(result)
    if per_request:
        lines += [per_request, ""]
    lines += [
        "**Where the looking-up went.** Characters a request received from the engine's discovery tools (`list_toolsets`, `describe_toolsets`, "
        "`describe_tools`) and from UnrealCLI's own tools:",
        "",
    ]
    lines += discovery_table(result) + [""]
    failures = failure_notes(result)
    if failures:
        lines += ["Requests that did not pass:", ""] + failures + [""]
    lines += ["**Limits of this run**", ""] + limits(result, single) + ["", f"Provenance: {provenance_line(result)}.", ""]
    return lines
