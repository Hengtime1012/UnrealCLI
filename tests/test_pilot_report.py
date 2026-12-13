"""The end-to-end part of the benchmark page and the README's PILOT block (``ucli.bench.pilot_report``).

The runs here are invented. Each is produced the way a real one is: a run folder (plan,
trials, calls) and agent transcripts are written to disk and scored by
``pilot_score.score_run``, so the dictionaries have exactly the shape of the published files.
"""

from __future__ import annotations

import inspect
import itertools
import json
import os
import random
import re
import shutil
import statistics
import tempfile
import unittest
from typing import Any

from ucli.bench import pilot_report, pilot_score
from ucli.bench.pilot_score import score_run

LETTERS = "abcdefghijkmnpqrstuvwxyz"
# arm: first prompt tokens, context growth, tool calls, model turns, chance the check passes
SHAPES = {
    "stock": (20000, 30000, 11, 12, 0.55),
    "python": (20300, 26000, 8, 10, 0.6),
    "map": (24000, 21000, 9, 9, 0.65),
    "route": (20400, 18000, 7, 8, 0.75),
    "hook": (23000, 15000, 6, 7, 0.8),
    "gateway": (20200, 14000, 6, 7, 0.8),
    "route0": (20400, 22000, 8, 9, 0.7),
}
TASKS = ("set_material_roughness", "spawn_point_lights", "rename_texture_assets", "add_audio_component", "make_niagara_burst", "hide_cube_in_game")


def _calls_for(arm: str, ident: str, count: int, rng: random.Random) -> list[dict[str, Any]]:
    """The lane server's log rows for one trial: discovery first, then engine calls, sometimes a page request."""
    if arm in ("stock", "route0"):
        first = ["list_toolsets", "describe_toolsets", "describe_tools"]
    elif arm == "gateway":
        first = ["route"]
    elif arm == "route":
        first = ["router"]
    else:
        first = ["describe_tools"]
    rows = []
    for index in range(count):
        kind = first[index] if index < len(first) else "engine"
        if kind == "router":
            rows.append({"trial": ident, "tool": "call_tool", "toolset_name": "unrealcli.Router", "tool_name": "route", "result_chars": 900})
        elif kind == "engine":
            rows.append({"trial": ident, "tool": "call_tool", "toolset_name": "InventedToolset", "tool_name": "Do", "result_chars": 400})
        else:
            rows.append({"trial": ident, "tool": kind, "result_chars": 30000 if kind == "list_toolsets" else 2000})
        if kind == "list_toolsets" and rng.random() < 0.5:
            rows.append({"trial": ident, "tool": "more", "delivered_chars": 2000})
    return rows


def write_run(root: str, tasks=TASKS, arms=tuple(SHAPES), reps: int = 1, seed: int = 3, lift: float = 1.0, prefix: int = 0) -> tuple[str, str]:
    """A run folder and agent transcripts like the lane server and the harness write them.
    ``lift`` scales how much context every arm adds while working and ``prefix`` is added to
    every first request, to make a second run differ in every number."""
    run_dir, transcripts = os.path.join(root, "run"), os.path.join(root, "transcripts")
    os.makedirs(run_dir)
    os.makedirs(transcripts)
    rng = random.Random(seed)
    planned, checked, calls = [], [], []
    for index, (task_index, arm, rep) in enumerate(itertools.product(range(len(tasks)), arms, range(1, reps + 1))):
        ident = f"{LETTERS[index % 24]}{LETTERS[(index // 24) % 24]}{LETTERS[(index // 576) % 24]}xyz"
        first, growth, n_calls, n_turns, chance = SHAPES[arm]
        first += prefix
        stretch = (1.0 + 0.15 * task_index + 0.05 * rep) * lift
        growth, n_calls, n_turns = int(growth * stretch), n_calls + task_index % 3, n_turns + task_index % 3
        rows = _calls_for(arm, ident, n_calls, rng)
        calls += rows
        result_chars = sum(int(row.get("result_chars") or 0) for row in rows)
        planned.append({"id": ident, "task": tasks[task_index], "arm": arm, "rep": rep, "prompt_chars": 300, "hook_chars": 2500 if arm == "hook" else 0})
        checked.append(
            {"id": ident, "check": {"passed": rng.random() < chance}, "state": "checked", "done_called": True, "calls": n_calls, "errors": 0,
             "result_chars": result_chars, "delivered_chars": result_chars, "first_call": 100.0, "finished": 100.0 + 9 * n_turns}
        )
        lines = [{"message": {"role": "user", "content": f"Run python C:/pilot/t/{ident}.py to begin."}}]
        previous = 0
        for turn in range(n_turns):
            prompt = first + (growth * turn) // max(1, n_turns - 1)
            usage = {"input_tokens": 3, "cache_creation_input_tokens": prompt - previous - 3, "cache_read_input_tokens": previous, "output_tokens": 120}
            block = {"type": "tool_use", "name": "Bash", "input": {"command": f"python C:/pilot/t/{ident}.py call step{turn}"}}
            lines.append({"message": {"role": "assistant", "id": f"m{turn}", "model": "claude-opus-5-5", "usage": usage, "content": [block]}})
            previous = prompt
        with open(os.path.join(transcripts, f"agent-{ident}.jsonl"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(json.dumps(line) for line in lines) + "\n")
    with open(os.path.join(run_dir, "plan.json"), "w", encoding="utf-8") as handle:
        json.dump({"run": "invented", "effort": "max", "reps": reps, "arms": list(arms), "trials": planned}, handle)
    for name, rows in (("trials.jsonl", checked), ("calls.jsonl", calls)):
        with open(os.path.join(run_dir, name), "w", encoding="utf-8") as handle:
            handle.write("\n".join(json.dumps(row) for row in rows) + "\n")
    return run_dir, transcripts


def synthetic_run(
    tasks=TASKS, arms=tuple(SHAPES), reps: int = 1, seed: int = 3, split: str = "test", lift: float = 1.0, prefix: int = 0, draws: int = 400, bootstrap_seed: int = 1
) -> dict[str, Any]:
    """A scored run, shaped like ``evals/results/pilot_*.json``."""
    root = tempfile.mkdtemp(prefix="ucli_pilot_report_")
    try:
        run_dir, transcripts = write_run(root, tasks, arms, reps, seed, lift, prefix)
        result = score_run(run_dir, transcripts, draws=draws, seed=bootstrap_seed)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    result["split"] = split
    return result


def numbers(text: str) -> list[str]:
    return re.findall(r"\d[\d,]*(?:\.\d+)?", text)


class ArmsTableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.scored = synthetic_run()

    def test_one_row_per_arm_in_the_runs_order_with_its_own_numbers(self) -> None:
        lines = pilot_report.arms_table(self.scored)
        self.assertEqual(len(lines), 2 + len(SHAPES))
        self.assertIn("Tokens the task added", lines[0])
        for line, arm in zip(lines[2:], self.scored["arms_order"]):
            data = self.scored["arms"][arm]
            self.assertIn(pilot_report.label(arm), line)
            self.assertIn(f"| {data['passed']} of {data['trials']} (", line)
            self.assertIn(f"{data['all']['task_context_tokens']['mean']:,.0f}", line)
            self.assertIn(f"${data['all']['cost_usd']['mean']:,.2f}", line)
            listed = sum(1 for row in self.scored["trials"] if row["arm"] == arm and row["calls_by_tool"].get("list_toolsets"))
            self.assertTrue(line.endswith(f"| {listed} of {data['trials']} |"), line)
        self.assertIn("**UnrealCLI gateway**", "\n".join(lines))  # UnrealCLI's own setups stand out
        self.assertNotIn("**Unreal tool search**", "\n".join(lines))

    def test_an_arm_without_scored_trials_is_left_out_and_an_unknown_arm_shows_its_id(self) -> None:
        run = json.loads(json.dumps(self.scored))
        run["arms"]["python"]["trials"] = 0
        run["arms_order"].append("magic")
        run["arms"]["magic"] = json.loads(json.dumps(run["arms"]["map"]))
        text = "\n".join(pilot_report.arms_table(run))
        self.assertNotIn("Python path (instructed)", text)
        self.assertIn("| magic |", text)
        self.assertIn("magic", "\n".join(pilot_report.setups_list(["magic"])))

    def test_changing_a_number_in_the_file_changes_the_table(self) -> None:
        run = json.loads(json.dumps(self.scored))
        before = "\n".join(pilot_report.arms_table(run))
        run["arms"]["hook"]["all"]["task_context_tokens"]["mean"] = 123456.0
        after = "\n".join(pilot_report.arms_table(run))
        self.assertNotEqual(before, after)
        self.assertIn("123,456", after)

    def test_repeats_change_the_unit_from_tasks_to_trials(self) -> None:
        self.assertIn("Tasks passed", pilot_report.arms_table(self.scored)[0])
        twice = synthetic_run(tasks=TASKS[:2], arms=("stock", "hook"), reps=2)
        self.assertIn("Trials passed", pilot_report.arms_table(twice)[0])
        self.assertIn("2 runs of each", pilot_report.run_line(twice))

    def test_an_older_result_reports_the_context_it_has(self) -> None:
        run = json.loads(json.dumps(self.scored))
        for data in run["arms"].values():
            data["all"]["last_prompt_tokens"] = data["all"].pop("task_context_tokens")
        for entry in run["paired_vs_baseline"].values():
            entry["metrics"]["last_prompt_tokens"] = entry["metrics"].pop("task_context_tokens")
        self.assertIn("Context at the last request (tokens)", pilot_report.arms_table(run)[0])
        self.assertIn("Context at the last request (tokens)", pilot_report.paired_table(run)[0])


class PairedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.scored = synthetic_run()

    def test_every_arm_but_the_baseline_is_compared_as_a_share_of_the_baselines_mean(self) -> None:
        lines = pilot_report.paired_table(self.scored)
        self.assertTrue(lines[0].startswith("| Against Unreal tool search | Tasks | Passed |"))
        self.assertEqual(len(lines), 2 + len(SHAPES) - 1)
        self.assertNotIn("| Unreal tool search |", "\n".join(lines))
        entry = self.scored["paired_vs_baseline"]["hook"]["metrics"]["calls"]
        base = entry["baseline_mean"]
        expected = f"{round(100 * entry['mean_difference'] / base):+d}% ({round(100 * entry['interval'][0] / base):+d}% to {round(100 * entry['interval'][1] / base):+d}%)"
        hook = next(line for line in lines if "UnrealCLI prompt hook" in line)
        self.assertIn(expected, hook)
        rate = self.scored["paired_vs_baseline"]["hook"]["pass_rate"]
        self.assertIn(pilot_report.pass_cell(rate), hook)

    def test_cells_never_print_minus_zero(self) -> None:
        self.assertEqual(pilot_report.relative_cell({"baseline_mean": 100.0, "mean_difference": -0.2, "interval": [-0.4, 0.3]}), "0% (0% to 0%)")
        self.assertEqual(pilot_report.pass_cell({"mean_difference": 0.0, "interval": [0.0, 0.0]}), "0 points (0 to 0)")
        self.assertEqual(pilot_report.pass_cell({"mean_difference": 0.25, "interval": [-0.125, 0.5]}), "+25 points (-12 to +50)")

    def test_the_reading_names_only_differences_whose_interval_excludes_zero(self) -> None:
        run = json.loads(json.dumps(self.scored))
        for entry in run["paired_vs_baseline"].values():
            entry["pass_rate"]["interval"] = [-0.1, 0.1]
            for value in entry["metrics"].values():
                value["interval"] = [-1.0, 1.0]
        self.assertIn("Every interval in this table includes zero", pilot_report.paired_reading(run))
        run["paired_vs_baseline"]["hook"]["metrics"]["calls"]["interval"] = [-5.0, -1.0]
        run["paired_vs_baseline"]["python"]["metrics"]["cost_usd"]["interval"] = [0.1, 0.4]
        reading = pilot_report.paired_reading(run)
        self.assertIn("fewer tool calls with UnrealCLI prompt hook", reading)
        self.assertIn("higher cost with Python path (instructed)", reading)
        self.assertNotIn("model turns", reading)

    def test_a_run_with_one_arm_has_no_paired_table(self) -> None:
        alone = synthetic_run(tasks=TASKS[:2], arms=("stock",))
        self.assertEqual(pilot_report.paired_table(alone), [])
        self.assertEqual(pilot_report.paired_reading(alone), "")
        self.assertEqual(len(pilot_report.arms_table(alone)), 3)


class DiscoveryAndTaskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.scored = synthetic_run()

    def test_kinds_of_call_appear_in_discovery_order_with_their_means(self) -> None:
        lines = pilot_report.discovery_table(self.scored)
        header = lines[0]
        order = ["`list_toolsets`", "`describe_toolsets`", "`describe_tools`", "`route`", "Engine tools via `call_tool`", "`more` (next page)"]
        self.assertEqual([header.index(name) for name in order], sorted(header.index(name) for name in order))
        self.assertNotIn("find_tools", header)  # no trial called it
        # The plugin's route (reached through call_tool) and the gateway's are counted under one name.
        self.assertNotIn("UnrealCLI tools via `call_tool`", header)
        for arm in ("route", "gateway"):
            self.assertEqual(self.scored["arms"][arm]["calls_by_tool_mean"]["route"], 1.0, arm)
        self.assertEqual(pilot_report.first_call_sentence(self.scored).count(f"{len(TASKS)} of {len(TASKS)} trials"), 2)
        stock = next(line for line in lines if line.startswith("| Unreal tool search |"))
        mean = self.scored["arms"]["stock"]["calls_by_tool_mean"]["list_toolsets"]
        self.assertIn(f"| {mean:,.1f} |", stock)
        hook = next(line for line in lines if "UnrealCLI prompt hook" in line)
        self.assertTrue(hook.startswith("| **UnrealCLI prompt hook** | 0 | 0 |"), hook)

    def test_tasks_are_named_or_numbered_and_each_trial_shows_its_verdict_and_calls(self) -> None:
        named = "\n".join(pilot_report.tasks_table(self.scored))
        numbered = "\n".join(pilot_report.tasks_table(self.scored, name_tasks=False))
        for task in TASKS:
            self.assertIn(f"`{task}`", named)
            self.assertNotIn(task, numbered)
        self.assertIn(f"| Task {len(TASKS)} |", numbered)
        row = next(row for row in self.scored["trials"] if row["task"] == sorted(TASKS)[0] and row["arm"] == "stock")
        first = next(line for line in named.splitlines() if f"`{sorted(TASKS)[0]}`" in line)
        self.assertIn(f"{'pass' if row['passed'] else 'FAIL'} ({row['calls']})", first.split("|")[2])

    def test_what_was_returned_is_split_by_who_replied(self) -> None:
        means = pilot_report.reading_means(self.scored)
        self.assertEqual(set(means), set(SHAPES))
        rows = [row for row in self.scored["trials"] if row["arm"] == "stock"]
        # Each call log entry holds what the tool returned and, last, what reached the agent
        # (the pages it asked for included): the table splits the second, and shows the first once.
        discovery = sum(entry[4] for row in rows for entry in row["call_log"] if entry[0] in ("list_toolsets", "describe_toolsets", "describe_tools")) / len(rows)
        total = sum(entry[4] for row in rows for entry in row["call_log"]) / len(rows)
        returned = sum(entry[1] for row in rows for entry in row["call_log"]) / len(rows)
        self.assertNotEqual(total, returned)  # the fixture pages some results, and a page asked for adds to what was received
        self.assertAlmostEqual(means["stock"][0], discovery)
        self.assertAlmostEqual(sum(means["stock"][:3]), total)  # nothing received is left out or counted twice
        self.assertAlmostEqual(means["stock"][3], returned)
        self.assertEqual(means["stock"][1], 0.0)
        # The route call's replies arrive through call_tool, the gateway's as tools of their own: both are UnrealCLI's.
        self.assertGreater(means["route"][1], 0.0)
        self.assertGreater(means["gateway"][1], 0.0)
        self.assertEqual(means["hook"][1], 0.0)
        table = pilot_report.reading_table(self.scored)
        stock = next(line for line in table if line.startswith("| Unreal tool search |"))
        self.assertEqual(stock, f"| Unreal tool search | {discovery:,.0f} | 0 | {total - discovery:,.0f} | {100 * discovery / total:.0f}% | {returned:,.0f} |")
        sentence = pilot_report.reading_sentence(self.scored)
        self.assertIn(f"{100 * discovery / total:.0f}% of the characters an agent received from tools", sentence)
        self.assertIn(f"({discovery:,.0f} of {total:,.0f} per trial)", sentence)
        # A result file without call logs gets no table and no sentence.
        older = json.loads(json.dumps(self.scored))
        for row in older["trials"]:
            del row["call_log"]
        self.assertEqual(pilot_report.reading_table(older), [])
        self.assertEqual(pilot_report.reading_sentence(older), "")

    def test_a_failed_trial_says_what_the_check_saw_and_how_much_answer_reached_it(self) -> None:
        run = json.loads(json.dumps(self.scored))
        for row in run["trials"]:
            row.update({"passed": True, "check_detail": "", "answer_chars": 40, "done_called": True})
        self.assertEqual(pilot_report.failure_notes(run), [])  # nothing failed, nothing to explain
        lost, wrong, silent = run["trials"][0], run["trials"][1], run["trials"][2]
        lost.update({"passed": False, "check_detail": "the answer names no mode", "answer_chars": 0})
        wrong.update({"passed": False, "check_detail": "roughness is 0.2 | expected 0.4", "answer_chars": 1234})
        silent.update({"passed": False, "check_detail": "", "answer_chars": 0, "done_called": False})
        notes = pilot_report.failure_notes(run)
        self.assertEqual(len(notes), 3)
        self.assertEqual(notes[0], f"- `{lost['task']}` under {pilot_report.label(lost['arm'])}: the check said \"the answer names no mode\". The answer that reached the check was empty: the agent's answer was lost on the way, or it gave none.")
        self.assertIn("roughness is 0.2 / expected 0.4", notes[1])  # nothing in a note can break a table
        self.assertIn("was 1,234 characters long", notes[1])
        self.assertIn("the check did not pass. The agent never reported that it was done.", notes[2])
        numbered = pilot_report.failure_notes(run, name_tasks=False)
        self.assertTrue(numbered[0].startswith("- Task "), numbered[0])
        self.assertNotIn(lost["task"], numbered[0])
        # A result file from before these fields existed still gets a line, without the answer's size.
        del lost["answer_chars"]
        self.assertEqual(pilot_report.failure_notes(run)[0], f"- `{lost['task']}` under {pilot_report.label(lost['arm'])}: the check said \"the answer names no mode\".")

    def test_a_trial_that_did_not_run_or_whose_check_failed_says_so(self) -> None:
        run = json.loads(json.dumps(self.scored))
        run["trials"][0]["ran"] = False
        run["trials"][1]["check_error"] = True
        text = "\n".join(pilot_report.tasks_table(run))
        self.assertIn("not run", text)
        self.assertIn("check failed", text)


class BeforeAfterTests(unittest.TestCase):
    def test_setups_line_up_and_one_missing_from_a_run_shows_a_dash(self) -> None:
        before = synthetic_run(arms=("stock", "python", "map", "route", "hook"), split="dev")
        after = synthetic_run(arms=("stock", "python", "map", "route", "hook", "gateway"), split="dev", seed=5, lift=0.8)
        lines = pilot_report.before_after_table(before, after)
        self.assertEqual(len(lines), 2 + 6)
        self.assertTrue(lines[0].startswith("| Setup | Passed | Tool calls | Tokens the task added | Change in tokens the task added against Unreal tool search | Cost |"))
        gateway = next(line for line in lines if "UnrealCLI gateway" in line)
        self.assertIn("| - → ", gateway)
        stock = next(line for line in lines if line.startswith("| Unreal tool search |"))
        self.assertIn("baseline → baseline", stock)
        hook = next(line for line in lines if "UnrealCLI prompt hook" in line)
        tokens = (f"{before['arms']['hook']['all']['task_context_tokens']['mean']:,.0f} → {after['arms']['hook']['all']['task_context_tokens']['mean']:,.0f}")
        self.assertIn(tokens, hook)
        change = " → ".join(pilot_report.relative_cell(run["paired_vs_baseline"]["hook"]["metrics"]["task_context_tokens"], interval=False) for run in (before, after))
        self.assertIn(change, hook)
        self.assertNotIn("(", hook)  # point values only: each run's own paired table has the intervals


class MethodTests(unittest.TestCase):
    def runs(self) -> tuple[dict[str, Any], dict[str, Any]]:
        return synthetic_run(), synthetic_run(tasks=TASKS[:3], arms=("stock", "hook"), split="dev")

    def test_counts_and_limits_come_from_the_runs_settings(self) -> None:
        test, dev = self.runs()
        for run in (test, dev):
            run["settings"].update(page_chars=12345, max_calls=66, max_trial_seconds=1200, controls=["noop", "reference", "wrong", "replay"])
        lines = "\n".join(
            pilot_report.method_lines([("held-out tasks", test), ("dev tasks", dev)], controls=("noop",), page_chars=999, project_assets=77, tuned_on_dev=True)
        )
        self.assertIn(f"held-out tasks: {len(TASKS)} tasks × {len(SHAPES)} setups × 1 run = {test['planned']} trials, {test['scored']} scored", lines)
        self.assertIn(f"dev tasks: 3 tasks × 2 setups × 1 run = {dev['planned']} trials", lines)
        self.assertIn("with four controls", lines)  # the run's own, not the stand-in
        self.assertIn("doing nothing must fail the check", lines)
        self.assertIn("longer than 12,345 characters", lines)
        self.assertNotIn("999", lines)
        self.assertIn("A trial is cut off after 66 tool calls or 20 minutes.", lines)
        self.assertIn(f"({test['settings']['bootstrap_draws']:,} draws, seed {test['settings']['bootstrap_seed']})", lines)
        self.assertIn("(77 assets)", lines)
        smallest = min(row["first_prompt_tokens"] for row in test["trials"] + dev["trials"])
        self.assertIn(f"the smallest first request in these runs was {smallest:,} tokens", lines)
        self.assertIn("Claude Opus 5.5", lines)
        self.assertIn("developed on the dev tasks", lines)
        self.assertIn(test["price_source"], lines)
        made = test["provenance"]
        self.assertIn(f"- held-out tasks: ucli {made['ucli_version']}, vocabulary version {made['lexicon_version']} (sha256 `{made['lexicon_sha256_16']}`)", lines)
        # Runs that disagree are each named.
        dev["settings"]["page_chars"] = 30000
        self.assertIn("longer than 12,345 characters (held-out tasks); 30,000 characters (dev tasks) arrives in pages", "\n".join(pilot_report.method_lines([("held-out tasks", test), ("dev tasks", dev)])))

    def test_piped_answers_are_described_by_what_the_file_records(self) -> None:
        test = synthetic_run(tasks=TASKS[:3], arms=("stock", "route"))
        rows = test["trials"]
        self.assertFalse(any(row.get("answer_piped") for row in rows))
        self.assertNotIn("piped", "\n".join(pilot_report.method_lines([("held-out tasks", test)])))
        # Two piped answers, both empty at the check; one of those trials failed. Nothing about why is claimed.
        rows[0].update(answer_piped=True, answer_chars=0, passed=True)
        rows[1].update(answer_piped=True, answer_chars=0, passed=False)
        lines = "\n".join(pilot_report.method_lines([("held-out tasks", test)]))
        self.assertIn(
            f"- In the run on the held-out tasks, the client read the answer given to `done` from its arguments only. 2 of {len(rows)} agents piped the "
            "answer in instead, so their checks received an empty answer; one of those trials failed. The client has read an answer from standard "
            "input as well since then.",
            lines,
        )
        self.assertNotIn("failed for it", lines)
        rows[0]["answer_piped"] = False
        self.assertIn(
            f"1 of {len(rows)} agent piped the answer in instead, so its check received an empty answer; that trial failed.",
            "\n".join(pilot_report.method_lines([("held-out tasks", test)])),
        )
        rows[1]["answer_chars"] = 25
        self.assertIn("and its answer still reached the check; that trial failed.", "\n".join(pilot_report.method_lines([("held-out tasks", test)])))

    def test_the_instruction_that_comes_with_the_router_is_named_as_a_limit(self) -> None:
        test = synthetic_run(tasks=TASKS[:2], arms=("stock", "route", "gateway"))
        text = pilot_report._instruction_limit([test])
        self.assertTrue(
            text.startswith(
                "The route call and gateway setups were also told to try `find_tools` before `list_toolsets`, which steers their agents away from the "
                "listing. No setup isolates that instruction, so the runs cannot say how much of a saving it accounts for. What `ucli setup` installs"
            ),
            text,
        )
        self.assertIn(text, "\n".join(pilot_report.method_lines([("held-out tasks", test)])))
        # The baseline is said to have had no instruction only when the run recorded that its editor sent none.
        test["provenance"]["setups"] = {"stock": {"template": "stock", "instructions_chars": 0}}
        self.assertIn("away from the listing, and Unreal tool search got no instruction. No setup isolates", pilot_report._instruction_limit([test]))
        test["provenance"]["setups"]["stock"]["instructions_chars"] = 120
        self.assertNotIn("got no instruction", pilot_report._instruction_limit([test]))
        route_only = synthetic_run(tasks=TASKS[:2], arms=("stock", "route"))
        self.assertTrue(pilot_report._instruction_limit([route_only]).startswith("The route call setup was also told to try `find_tools`"))
        neither = synthetic_run(tasks=TASKS[:2], arms=("stock", "hook"))
        self.assertTrue(pilot_report._instruction_limit([neither]).startswith("What `ucli setup` installs by default"))

    def test_a_run_without_settings_falls_back_to_the_harness_and_says_nothing_it_does_not_carry(self) -> None:
        test, _dev = self.runs()
        test.pop("settings")
        test.pop("provenance")
        lines = "\n".join(pilot_report.method_lines([("held-out tasks", test)], controls=("noop", "reference", "wrong", "replay"), page_chars=23456))
        self.assertIn("with four controls", lines)
        self.assertIn("longer than 23,456 characters", lines)
        self.assertNotIn("cut off after", lines)
        self.assertNotIn("draws, seed", lines)
        self.assertIn("- held-out tasks: not recorded in the file", lines)
        bare = "\n".join(pilot_report.method_lines([("held-out tasks", test)]))
        self.assertNotIn("controls", bare)
        self.assertNotIn("assets)", bare)
        self.assertIn("A long tool result arrives in pages", bare)
        self.assertNotIn("developed on the dev tasks", bare)
        self.assertEqual(pilot_report.method_lines([]), [])


class HeldOutWordingTests(unittest.TestCase):
    def test_held_out_is_said_only_of_a_run_on_the_test_split(self) -> None:
        test = synthetic_run(tasks=TASKS[:2], arms=("stock", "hook"))
        self.assertTrue(pilot_report.held_out(test))
        self.assertEqual(pilot_report.task_noun(test), "held-out tasks")
        self.assertIn("2 held-out tasks", pilot_report.run_line(test))
        self.assertIn("did 2 held-out editor tasks", pilot_report.readme_block(test))
        test["split"] = "dev"
        self.assertFalse(pilot_report.held_out(test))
        self.assertIn("2 tasks, 2 setups", pilot_report.run_line(test))
        self.assertNotIn("held-out", pilot_report.readme_block(test) + "\n".join(pilot_report.summary_points(test)))
        self.assertFalse(pilot_report.held_out(None))
        self.assertNotIn("held out", pilot_report.strip_legend(test))


class BeforeAndAfterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.scored = synthetic_run(tasks=TASKS[:5], reps=2)

    def test_the_pairing_is_score_runs_own_for_the_arm_it_pairs_first(self) -> None:
        # score_run draws every interval from one generator, arm after arm; the first arm it
        # pairs with the baseline is drawn from the fresh generator, exactly as paired_between draws.
        first = next(arm for arm in self.scored["arms_order"] if arm != self.scored["baseline"])
        self.assertEqual(pilot_report.paired_between(self.scored, self.scored["baseline"], first), self.scored["paired_vs_baseline"][first])

    def test_route0_against_route_is_recomputed_from_the_trials(self) -> None:
        entry = pilot_report.paired_between(self.scored, "route0", "route")
        cells: dict[tuple[str, str], list[float]] = {}
        for row in pilot_report.scored_trials(self.scored):
            cells.setdefault((row["task"], row["arm"]), []).append(float(row["calls"]))
        tasks = sorted(task for task, arm in cells if arm == "route" and (task, "route0") in cells)
        differences = [statistics.fmean(cells[(task, "route")]) - statistics.fmean(cells[(task, "route0")]) for task in tasks]
        calls = entry["metrics"]["calls"]
        self.assertEqual(entry["tasks"], len(tasks))
        self.assertEqual(calls["mean_difference"], round(statistics.fmean(differences), 4))
        self.assertEqual(calls["baseline_mean"], round(statistics.fmean(statistics.fmean(cells[(task, "route0")]) for task in tasks), 4))
        # The interval is pilot_score's bootstrap, seeded as the run was scored and drawn in its order.
        draws, seed = pilot_report.bootstrap_settings(self.scored)
        rng = random.Random(seed)
        low, high = pilot_score._bootstrap(differences, draws, rng)  # calls is the first metric drawn
        self.assertEqual(calls["interval"], [round(low, 4), round(high, 4)])
        self.assertEqual(entry, pilot_report.paired_between(self.scored, "route0", "route"))  # seeded: the same every time
        self.assertIsNone(pilot_report.paired_between(self.scored, "route0", "absent"))

    def test_bootstrap_settings_fall_back_to_score_runs_defaults(self) -> None:
        defaults = inspect.signature(score_run).parameters
        self.assertEqual(pilot_report.bootstrap_settings({}), (defaults["draws"].default, defaults["seed"].default))
        self.assertEqual(pilot_report.bootstrap_settings(self.scored), (self.scored["settings"]["bootstrap_draws"], self.scored["settings"]["bootstrap_seed"]))

    def test_two_rows_old_code_then_its_change_and_only_when_both_ran(self) -> None:
        lines = pilot_report.before_and_after(self.scored)
        rows = [line for line in lines if line.startswith("|")]
        self.assertEqual(len(rows), 4)  # header, rule, before, after
        self.assertTrue(rows[0].startswith("| Same held-out tasks, before and after the fixes | Tasks | Passed | Tool calls | Model turns | Tokens the task added | Cost |"))
        entry = pilot_report.paired_between(self.scored, "route0", "route")
        before = [row for row in pilot_report.scored_trials(self.scored) if row["arm"] == "route0"]
        self.assertTrue(rows[2].startswith(f"| Before: **UnrealCLI route call (before the fixes)**, mean per trial | {entry['tasks']} | {sum(row['passed'] for row in before)} of {len(before)} |"))
        self.assertIn(f"| {entry['metrics']['calls']['baseline_mean']:,.1f} |", rows[2])
        self.assertTrue(rows[3].startswith(f"| After: **UnrealCLI route call**, change against before | {entry['tasks']} | {pilot_report.pass_cell(entry['pass_rate'])} |"))
        self.assertIn(pilot_report.relative_cell(entry["metrics"]["task_context_tokens"]), rows[3])
        self.assertTrue(any(line.startswith(f"After the fixes, on the same {entry['tasks']} tasks:") or line.startswith(f"On the same {entry['tasks']} tasks, no difference") for line in lines))
        without = synthetic_run(tasks=TASKS[:2], arms=("stock", "route", "hook"))
        self.assertEqual(pilot_report.before_and_after(without), [])


class LastRequestTests(unittest.TestCase):
    """The whole last request, the fixed start included: what a change in tokens the task added is not."""

    @staticmethod
    def run_of(sizes: dict[str, list[int]]) -> dict[str, Any]:
        rows = [
            {"task": f"t{index}", "arm": arm, "ran": True, "check_error": False, "last_prompt_tokens": size}
            for arm, values in sizes.items()
            for index, size in enumerate(values)
        ]
        return {"baseline": "stock", "arms_order": list(sizes), "trials": rows}

    def test_the_change_of_the_means_is_said_against_the_baselines_mean(self) -> None:
        # Means: stock 110,000; route 93,500 (-15%); hook 104,500 (-5%); gateway 82,500 (-25%).
        run = self.run_of({"stock": [100000, 120000], "route": [90000, 97000], "hook": [104500, 104500], "gateway": [80000, 85000]})
        self.assertEqual(pilot_report.last_request_means(run), {"stock": 110000.0, "route": 93500.0, "hook": 104500.0, "gateway": 82500.0})
        self.assertEqual(
            pilot_report.last_request_sentence(run, ["route", "hook", "gateway"]),
            "With the fixed start that every setup carries counted in, the agent's last request was 15% smaller on average under UnrealCLI route call, "
            "5% under UnrealCLI prompt hook and 25% under UnrealCLI gateway (change of the mean against 110,000 tokens under Unreal tool search).",
        )
        # A setup whose last request is larger is not called smaller: every change is then signed.
        run = self.run_of({"stock": [100000, 120000], "route": [90000, 97000], "hook": [115500, 115500]})
        self.assertEqual(
            pilot_report.last_request_sentence(run, ["route", "hook"]),
            "With the fixed start that every setup carries counted in, the agent's last request changed by -15% under UnrealCLI route call and "
            "+5% under UnrealCLI prompt hook (change of the mean against 110,000 tokens under Unreal tool search).",
        )

    def test_trials_that_do_not_record_the_last_request_are_not_guessed_at(self) -> None:
        run = self.run_of({"stock": [100000, 120000], "route": [90000, 97000], "gateway": [80000, 85000]})
        run["trials"].append({"task": "t9", "arm": "route", "ran": False, "check_error": False})  # did not run: not scored, not counted
        self.assertEqual(pilot_report.last_request_means(run)["route"], 93500.0)
        run["trials"][-2]["last_prompt_tokens"] = 0  # a gateway trial without the number: that setup is left out
        self.assertNotIn("gateway", pilot_report.last_request_means(run))
        self.assertNotIn("gateway", pilot_report.last_request_sentence(run, ["route", "gateway"]))
        del run["trials"][0]["last_prompt_tokens"]  # nor is the baseline's mean made up
        self.assertEqual(pilot_report.last_request_sentence(run, ["route", "gateway"]), "")
        self.assertEqual(pilot_report.last_request_sentence({"baseline": "stock", "trials": []}, ["route"]), "")


class ReadmeAndSummaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.scored = synthetic_run()

    def test_the_block_is_the_table_and_one_sentence_with_a_link(self) -> None:
        block = pilot_report.readme_block(self.scored)
        lines = block.splitlines()
        self.assertEqual(lines[: 2 + len(SHAPES)], pilot_report.arms_table(self.scored))
        self.assertEqual(len(lines), 2 + len(SHAPES) + 2)
        self.assertIn(f"did {len(TASKS)} held-out editor tasks", lines[-1])
        self.assertIn("(docs/benchmarks.md#end-to-end)", lines[-1])

    def test_without_a_run_the_block_is_one_honest_line(self) -> None:
        self.assertEqual(pilot_report.readme_block(None), "The end-to-end pilot on the test tasks has not been run yet.")
        with_dev = pilot_report.readme_block({}, dev_runs=1)
        self.assertEqual(len(with_dev.splitlines()), 1)
        self.assertIn("The first run, on dev tasks, is in", with_dev)
        self.assertIn("The first runs, on dev tasks, are in", pilot_report.readme_block(None, dev_runs=2))

    def test_summary_points_carry_denominators_and_intervals_from_the_file(self) -> None:
        points = pilot_report.summary_points(self.scored)
        self.assertEqual(len(points), 3)
        stock = self.scored["arms"]["stock"]
        low, high = stock["pass_rate_interval"]
        self.assertIn(f"on {len(TASKS)} held-out tasks", points[0])
        self.assertIn(f"Unreal tool search {stock['passed']} of {stock['trials']} ({100 * low:.0f}% to {100 * high:.0f}%)", points[0])
        # UnrealCLI's current setups, not the old plugin's, and not the other alternatives.
        for name in ("UnrealCLI route call", "UnrealCLI prompt hook", "UnrealCLI gateway"):
            self.assertIn(name, points[1])
        self.assertNotIn("before the fixes", "\n".join(points))
        entry = self.scored["paired_vs_baseline"]["gateway"]["metrics"]["task_context_tokens"]
        self.assertIn(f"UnrealCLI gateway {pilot_report.relative_cell(entry)}", points[1])
        self.assertIn("Cost per trial at list prices", points[2])
        changed = json.loads(json.dumps(self.scored))
        changed["paired_vs_baseline"]["gateway"]["metrics"]["task_context_tokens"]["mean_difference"] = -0.5 * entry["baseline_mean"]
        self.assertIn("UnrealCLI gateway -50%", pilot_report.summary_points(changed)[1])

    def test_the_tokens_point_says_what_its_change_is_not(self) -> None:
        points = pilot_report.summary_points(self.scored)
        self.assertIn("**Tokens the task added (how far the agent's context grew beyond the bare request, counting what a setup adds up front)**", points[1])
        sentence = pilot_report.last_request_sentence(self.scored, ["route", "hook", "gateway"])
        self.assertTrue(sentence.startswith("With the fixed start that every setup carries counted in, the agent's last request was "), sentence)
        self.assertTrue(points[1].endswith(f". {sentence}"), points[1])
        base = statistics.fmean(row["last_prompt_tokens"] for row in self.scored["trials"] if row["arm"] == "stock")
        self.assertIn(f"(change of the mean against {base:,.0f} tokens under Unreal tool search).", sentence)
        self.assertNotIn("With the fixed start", points[2])  # the cost point is left as it is
        older = json.loads(json.dumps(self.scored))
        for row in older["trials"]:
            del row["last_prompt_tokens"]
        self.assertTrue(pilot_report.summary_points(older)[1].endswith("."))
        self.assertNotIn("With the fixed start", pilot_report.summary_points(older)[1])

    def test_without_unrealcli_arms_the_summary_falls_back_to_the_others(self) -> None:
        run = synthetic_run(tasks=TASKS[:3], arms=("stock", "map"))
        points = pilot_report.summary_points(run)
        self.assertIn("Pinned name map", points[1])
        self.assertEqual(pilot_report.summary_points({}), [])


if __name__ == "__main__":
    unittest.main()
