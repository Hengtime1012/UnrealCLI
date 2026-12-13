"""Long sessions of the end-to-end pilot, tested without an engine.

What is checked here is the plan (sessions dealt to lanes), the prompt, that the lane server
serves a session as its trials in order, and the scoring that cuts one transcript at each
request's done. How a real agent behaves in a long session is not covered by unit tests.
"""

from __future__ import annotations

import json
import os
import unittest
from typing import Any
from unittest import mock

from tests.test_pilot import PilotCase, StandInServer, assistant, write_task
from ucli.bench import pilot, pilot_long, pilot_score

INFO = {"tools": [{"name": "list_toolsets", "description": "List.", "inputSchema": {"type": "object"}}], "instructions": "Be careful."}


def tasks_in(folder: str, names: list[str]) -> list[pilot.Task]:
    for name in names:
        write_task(folder, name)
    return pilot.load_tasks(folder)


def write_session_transcript(folder: str, name: str, first: str, turns: list[tuple[int, int, str]]) -> None:
    """One agent's transcript: per turn the tokens written to the cache, read from it, and the command run."""
    os.makedirs(folder, exist_ok=True)
    rows: list[dict[str, Any]] = [{"type": "user", "message": {"role": "user", "content": f"Each request has its own command: python C:/x/t/{first}.py <tool>"}}]
    for index, (written, cached, command) in enumerate(turns):
        usage = {"input_tokens": 0, "cache_creation_input_tokens": written, "cache_read_input_tokens": cached, "output_tokens": 10}
        row = assistant(f"m{index}", usage, "Bash" if command else "", command)
        rows.extend([row, row])  # a message is logged once per content block
    with open(os.path.join(folder, f"agent-{name}.jsonl"), "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")


def synthetic_long_run(root: str, split: str = "test") -> dict[str, Any]:
    """A scored long-session run on stand-in editors: two groups of three tasks under two setups.

    The stock agent reads the listing once per session and describes two tools per request; the
    hook agent starts 300 tokens heavier (its packs), never reads the listing and describes one
    tool per request. One hook request is answered wrongly."""
    tasks_dir = os.path.join(root, "long_tasks")
    os.makedirs(tasks_dir)
    tasks = tasks_in(tasks_dir, [f"{family}-{index}" for family in ("mat", "level", "anim") for index in (1, 2)])
    plan = pilot_long.make_session_plan(tasks, ["stock", "hook"], 3, lanes=4, seed=2)
    run_dir = os.path.join(root, "runs", "long")
    os.makedirs(run_dir)
    for session in plan["sessions"]:
        hook = session["arm"] == "hook"
        session.update(prompt_chars=13000 if hook else 4000, hook_chars=9000 if hook else 0, hook_silent=1 if hook else 0)
    with open(os.path.join(run_dir, "plan.json"), "w", encoding="utf-8") as handle:
        json.dump({"run": "long", "kind": "sessions", "arms": ["stock", "hook"], "reps": 1, "size": 3, "effort": "max", **plan}, handle)
    server = StandInServer(root, run_dir, tasks, plan["trials"], "engine", 9000, "client {id}", replies={"list_toolsets": "x" * 3000, "describe_tools": "y" * 500})
    transcripts = os.path.join(root, "long_transcripts")
    for session in plan["sessions"]:
        stock = session["arm"] == "stock"
        size, cached = (1000 if stock else 1300), 0
        turns: list[tuple[int, int, str]] = []
        for part, ident in enumerate(session["trials"], 1):
            for tool in (["list_toolsets"] if stock and part == 1 else []) + ["describe_tools"] * (2 if stock else 1):
                server.call(ident, tool, {})
                turns.append((size - cached, cached, f"python C:/x/t/{ident}.py {tool}"))
                cached, size = size, size + (800 if tool == "list_toolsets" else 150 if stock else 140)
            server.done(ident, "41" if not stock and part == 3 and session["group"] == 1 else "42")
            turns.append((size - cached, cached, f"python C:/x/t/{ident}.py done 'ok'"))
            cached, size = size, size + 20
        turns.append((size - cached, cached, ""))
        write_session_transcript(transcripts, session["id"], session["trials"][0], turns)
    result = pilot_long.score_sessions(run_dir, transcripts, draws=200)
    result["split"] = split
    return result


class SessionPlan(PilotCase):
    def test_tasks_are_dealt_family_by_family_and_the_seed_fixes_the_deal(self) -> None:
        names = [f"{family}-{index}" for family in ("mat", "level", "anim") for index in range(4)]
        tasks = tasks_in(self.tasks_dir, names)
        groups = pilot_long.split_sessions(tasks, 6, seed=3)
        self.assertEqual([len(group) for group in groups], [6, 6])
        for group in groups:
            families = [task.id.split("-")[0] for task in group]
            self.assertEqual({family: families.count(family) for family in set(families)}, {"mat": 2, "level": 2, "anim": 2})
        self.assertEqual(sorted(task.id for group in groups for task in group), sorted(names))
        again = pilot_long.split_sessions(tasks, 6, seed=3)
        self.assertEqual([[task.id for task in group] for group in groups], [[task.id for task in group] for group in again])

    def test_an_uneven_count_gives_sessions_as_even_as_it_allows(self) -> None:
        tasks = tasks_in(self.tasks_dir, [f"t-{index}" for index in range(7)])
        self.assertEqual(sorted(len(group) for group in pilot_long.split_sessions(tasks, 3)), [2, 2, 3])
        with self.assertRaises(pilot.PilotError):
            pilot_long.split_sessions(tasks, 1)  # one task per session is the ordinary pilot

    def test_a_group_has_one_order_under_every_arm_and_a_lane_holds_whole_sessions(self) -> None:
        tasks = tasks_in(self.tasks_dir, [f"k{index}-x" for index in range(6)])
        plan = pilot_long.make_session_plan(tasks, ["stock", "gateway"], 3, lanes=2, seed=5)
        self.assertEqual((len(plan["sessions"]), len(plan["trials"])), (4, 12))
        by_group: dict[int, dict[str, list[str]]] = {}
        for session in plan["sessions"]:
            by_group.setdefault(session["group"], {})[session["arm"]] = session["tasks"]
        self.assertEqual(len(by_group), 2)
        for orders in by_group.values():
            self.assertEqual(orders["stock"], orders["gateway"])
        idents = [row["id"] for row in plan["trials"]] + [session["id"] for session in plan["sessions"]]
        self.assertEqual(len(set(idents)), len(idents))
        for lane in (0, 1):
            queue = [row for row in plan["trials"] if row["lane"] == lane]
            order: list[str] = []
            for row in queue:
                if not order or order[-1] != row["session"]:
                    self.assertNotIn(row["session"], order)  # a session is not split by another one
                    order.append(row["session"])
            for session_id in order:
                self.assertEqual([row["part"] for row in queue if row["session"] == session_id], [1, 2, 3])
        with self.assertRaises(pilot.PilotError):
            pilot_long.make_session_plan(tasks, ["nonsense"], 3, lanes=1)


class SessionPrompt(unittest.TestCase):
    COMMANDS = ["python C:/x/t/aaaaaa.py", "python C:/x/t/bbbbbb.py"]

    def test_every_request_has_its_command_and_the_first_one_names_the_session(self) -> None:
        prompt = pilot_long.build_session_prompt(self.COMMANDS, ["first thing", "second thing"], INFO)
        found = pilot_score.TRIAL_IN_PROMPT.search(prompt)
        self.assertEqual(found.group(1) if found else "", "aaaaaa")
        self.assertIn("Request 1 of 2 (command: python C:/x/t/aaaaaa.py)\nfirst thing", prompt)
        self.assertIn("Request 2 of 2 (command: python C:/x/t/bbbbbb.py)\nsecond thing", prompt)
        self.assertIn("- list_toolsets: List.", prompt)
        self.assertIn("Instructions from the editor's MCP server:\nBe careful.", prompt)
        self.assertNotIn("hook", prompt.lower())  # nothing about the arm in a stock prompt

    def test_a_hook_pack_follows_its_own_request(self) -> None:
        prompt = pilot_long.build_session_prompt(self.COMMANDS, ["first thing", "second thing"], INFO, hook_texts=["PACK ONE", ""])
        self.assertLess(prompt.index("first thing"), prompt.index("PACK ONE"))
        self.assertLess(prompt.index("PACK ONE"), prompt.index("second thing"))
        self.assertEqual(prompt.count("prompt hook for this request"), 1)  # the hook stayed silent for the second request

    def test_one_request_is_not_a_session(self) -> None:
        with self.assertRaises(pilot.PilotError):
            pilot_long.build_session_prompt(self.COMMANDS[:1], ["only"], INFO)


class Prepared(PilotCase):
    def test_the_hook_is_asked_in_order_under_one_session_and_its_state_is_removed(self) -> None:
        from ucli import hook

        asked: list[tuple[str, str, str | None]] = []

        def fake(prompt: str, cwd: str, session_id: str = "", db_path: str | None = None) -> str:
            asked.append((prompt, session_id, db_path))
            with open(hook._state_path(session_id), "w", encoding="utf-8") as handle:
                handle.write("{}")
            return f"pack for {prompt}"

        with mock.patch.object(hook, "context_for_prompt", fake), mock.patch.object(hook, "_state_dir", return_value=self.root):
            texts = pilot_long.session_hook_contexts(["a", "b"], "project", "graph.db", "run-xyz")
            state = hook._state_path("pilot-run-xyz")
        self.assertEqual(texts, ["pack for a", "pack for b"])
        self.assertEqual(asked, [("a", "pilot-run-xyz", "graph.db"), ("b", "pilot-run-xyz", "graph.db")])
        self.assertFalse(os.path.exists(state))

    def test_a_prepared_run_is_one_the_lane_server_can_serve(self) -> None:
        tasks = tasks_in(self.tasks_dir, ["a-1", "a-2", "b-1", "b-2"])
        os.makedirs(os.path.join(self.root, "templates"))
        with open(os.path.join(self.root, "templates", "stock.client.json"), "w", encoding="utf-8") as handle:
            json.dump(INFO, handle)
        with mock.patch.object(pilot_long, "session_hook_contexts", return_value=["PACK", ""]):
            summary = pilot_long.prepare_sessions(self.root, "long", tasks, ["stock", "hook"], 2, lanes=2, seed=7, graph_db="graph.db", port=8290)
        self.assertEqual((summary["sessions"], summary["trials"], summary["sizes"], summary["hook_silent"]), (4, 8, [2], 2))
        run_dir = summary["run_dir"]
        with open(os.path.join(run_dir, "plan.json"), encoding="utf-8") as handle:
            plan = json.load(handle)
        with open(os.path.join(run_dir, "prompts.json"), encoding="utf-8") as handle:
            prompts = json.load(handle)
        self.assertEqual(sorted(prompts), sorted(session["id"] for session in plan["sessions"]))
        for session in plan["sessions"]:
            for ident in session["trials"]:
                self.assertIn(f"/t/{ident}.py", prompts[session["id"]])
                self.assertTrue(os.path.isfile(os.path.join(run_dir, "t", f"{ident}.py")))
            self.assertEqual("PACK" in prompts[session["id"]], session["arm"] == "hook")
            self.assertEqual(session["hook_chars"], 4 if session["arm"] == "hook" else 0)
        with open(os.path.join(run_dir, "workflow.js"), encoding="utf-8") as handle:
            script = handle.read()
        self.assertIn("label: `session:${session.id}`", script)
        server = StandInServer(self.root, run_dir, tasks, plan["trials"], "engine", 9000, "client {id}")
        self.assertEqual(sum(len(lane.queue) for lane in server.lanes), 8)
        with self.assertRaises(FileExistsError):
            pilot_long.prepare_sessions(self.root, "long", tasks, ["stock"], 2, lanes=1, seed=7, graph_db="graph.db", port=8290)


class SessionOnTheLaneServer(PilotCase):
    def test_a_session_is_served_as_its_trials_in_order(self) -> None:
        tasks = tasks_in(self.tasks_dir, ["a-1", "a-2", "b-1"])
        plan = pilot_long.make_session_plan(tasks, ["stock"], 3, lanes=1, seed=1)
        server = self.server(plan["trials"], {"list_toolsets": "x" * 50})
        trials = plan["sessions"][0]["trials"]
        for ident in trials:
            self.assertEqual(server.call(ident, "list_toolsets", {}), ("x" * 50, False))
            server.done(ident, "42")
        self.assertEqual(server.provisioned, trials)
        self.assertEqual([ident for ident, _answer in server.checked], trials)
        # A request's command stops working once a later request's command has been used.
        self.assertEqual(server.call(trials[0], "list_toolsets", {}), ("This session has ended.", True))

    def test_only_the_last_done_of_a_session_says_to_stop(self) -> None:
        class StandInSessions(pilot_long.SessionLaneServer, StandInServer):
            pass

        tasks = tasks_in(self.tasks_dir, ["a-1", "a-2", "b-1"])
        plan = pilot_long.make_session_plan(tasks, ["stock"], 3, lanes=1, seed=1)
        run_dir = os.path.join(self.root, "runs", "s")
        os.makedirs(run_dir)
        server = StandInSessions(self.root, run_dir, tasks, plan["trials"], "engine", 9000, "client {id}")
        server.set_sessions(plan["sessions"])
        replies = [server.done(ident, "42")[0] for ident in plan["sessions"][0]["trials"]]
        self.assertEqual(replies[:2], [pilot_long.DONE_MORE, pilot_long.DONE_MORE])
        self.assertIn("stop here", replies[2])
        self.assertNotIn("stop", pilot_long.DONE_MORE.lower())
        self.assertEqual([ident for ident, _answer in server.checked], plan["sessions"][0]["trials"])


class Cutting(unittest.TestCase):
    @staticmethod
    def turns(commands: list[str]) -> list[dict[str, Any]]:
        return [{"prompt": 0, "output": 0, "cost": 0.0, "tools": [("Bash", command)] if command else []} for command in commands]

    def test_a_request_ends_at_its_done_and_the_last_one_takes_what_follows(self) -> None:
        turns = self.turns([
            "python C:/x/t/aaaaaa.py list_toolsets",
            "python C:/x/t/aaaaaa.py done 'ok'",
            "python C:\\x\\t\\bbbbbb.py call_tool '{}'",
            "python C:/x/t/bbbbbb.py done <<'EOF'\nfine\nEOF",
            "",
        ])
        self.assertEqual(pilot_long.cut_session(turns, ["aaaaaa", "bbbbbb"]), [1, 4])

    def test_without_a_done_a_request_ends_at_its_last_command_and_an_untouched_one_has_no_turns(self) -> None:
        turns = self.turns([
            "python C:/x/t/aaaaaa.py list_toolsets",
            "python C:/x/t/aaaaaa.py describe_tools '{}'",  # never said done
            "python C:/x/t/cccccc.py list_toolsets",  # skipped the second request
            "python C:/x/t/cccccc.py done 'ok'",
        ])
        self.assertEqual(pilot_long.cut_session(turns, ["aaaaaa", "bbbbbb", "cccccc"]), [1, 1, 3])


class SessionScoring(PilotCase):
    def transcript(self, name: str, first: str, turns: list[tuple[int, int, str]]) -> None:
        write_session_transcript(os.path.join(self.root, "transcripts"), name, first, turns)

    def run_two_sessions(self, finish_hook: bool = True) -> tuple[str, dict[str, list[str]]]:
        tasks = tasks_in(self.tasks_dir, ["a-1", "a-2"])
        plan = pilot_long.make_session_plan(tasks, ["stock", "hook"], 2, lanes=2, seed=1)
        run_dir = os.path.join(self.root, "runs", "long")
        os.makedirs(run_dir)
        with open(os.path.join(run_dir, "plan.json"), "w", encoding="utf-8") as handle:
            json.dump({"run": "long", "kind": "sessions", "arms": ["stock", "hook"], "reps": 1, "size": 2, "effort": "max", **plan}, handle)
        server = StandInServer(self.root, run_dir, tasks, plan["trials"], "engine", 9000, "client {id}", replies={"list_toolsets": "x" * 1000})
        ids = {session["arm"]: session["trials"] for session in plan["sessions"]}
        for ident in ids["stock"]:
            for _ in range(3):
                server.call(ident, "list_toolsets", {})
            server.done(ident, "42")
        server.call(ids["hook"][0], "list_toolsets", {})
        server.done(ids["hook"][0], "42")
        if finish_hook:
            server.done(ids["hook"][1], "41")  # the second request is done wrongly
        s1, s2 = ids["stock"]
        self.transcript("stock", s1, [
            (1000, 0, f"python C:/x/t/{s1}.py list_toolsets"),
            (400, 1000, f"python C:/x/t/{s1}.py done 'ok'"),
            (100, 1400, f"python C:/x/t/{s2}.py list_toolsets"),
            (400, 1500, f"python C:/x/t/{s2}.py done 'ok'"),
            (100, 1900, ""),
        ])
        h1, h2 = ids["hook"]
        hook_turns = [
            (1100, 0, f"python C:/x/t/{h1}.py list_toolsets"),
            (100, 1100, f"python C:/x/t/{h1}.py done 'ok'"),
            (50, 1200, f"python C:/x/t/{h2}.py done 'ok'" if finish_hook else ""),
        ]
        if finish_hook:
            hook_turns.append((50, 1250, ""))
        self.transcript("hook", h1, hook_turns)
        return run_dir, ids

    def test_a_session_is_cut_at_each_done_and_setups_are_compared_by_length(self) -> None:
        run_dir, ids = self.run_two_sessions()
        result = pilot_long.score_sessions(run_dir, os.path.join(self.root, "transcripts"), draws=200)
        self.assertEqual((result["planned_sessions"], result["scored_sessions"], result["planned_parts"], result["scored_parts"]), (2, 2, 4, 4))
        parts = {row["id"]: row for row in result["parts"]}
        # The smallest first request of the group is 1,000 tokens: the hook's 100 extra up front count against it.
        self.assertEqual([parts[ident]["context_after_tokens"] for ident in ids["stock"]], [500, 1000])
        self.assertEqual([parts[ident]["context_added_tokens"] for ident in ids["stock"]], [500, 500])
        self.assertEqual([parts[ident]["context_after_tokens"] for ident in ids["hook"]], [250, 300])
        self.assertEqual([parts[ident]["context_added_tokens"] for ident in ids["hook"]], [250, 50])
        self.assertEqual([parts[ident]["turns"] for ident in ids["stock"]], [2, 3])
        self.assertEqual([parts[ident]["calls"] for ident in ids["stock"]], [3, 3])
        sessions = {row["arm"]: row for row in result["sessions"]}
        self.assertEqual((sessions["stock"]["session_context_tokens"], sessions["hook"]["session_context_tokens"]), (1000, 300))
        self.assertEqual((sessions["stock"]["passed_parts"], sessions["hook"]["passed_parts"]), (2, 1))
        self.assertEqual((sessions["stock"]["turns"], sessions["stock"]["off_script"], sessions["stock"]["context_drops"]), (5, 0, 0))
        # A session's cost is the sum of its requests' costs, priced like a single trial.
        for arm in ("stock", "hook"):
            own = [row for row in result["parts"] if row["arm"] == arm]
            self.assertAlmostEqual(sum(row["cost_usd"] for row in own), sessions[arm]["cost_usd"], places=5)
            self.assertAlmostEqual(own[-1]["cumulative_cost_usd"], sessions[arm]["cost_usd"], places=5)
        price = pilot_score.PRICES["claude-opus-5-5"]
        expected = (2000 * price.input_per_mtok * price.cache_write_multiplier + 5800 * price.input_per_mtok * price.cache_read_multiplier + 50 * price.output_per_mtok) / 1_000_000
        self.assertAlmostEqual(sessions["stock"]["cost_usd"], expected, places=6)
        paired = result["paired_vs_baseline"]["hook"]
        self.assertEqual((paired["sessions"], paired["parts"]), (1, 2))
        self.assertEqual(paired["session_metrics"]["session_context_tokens"]["relative"], -0.7)
        self.assertEqual(paired["part_metrics"]["context_added_tokens"]["parts_lower"], 2)
        self.assertEqual([(row["tasks"], row["context_relative"]) for row in paired["by_length"]], [(1, -0.5), (2, -0.7)])
        self.assertEqual(paired["pass_rate"]["mean_difference"], -0.5)
        self.assertEqual(result["arms"]["hook"]["by_part"][1]["passed"], 0)
        text = pilot_long.render_text(result)
        self.assertIn("hook vs stock over 1 sessions, 2 requests", text)
        self.assertNotIn("answer", {key for row in result["parts"] for key in row if key != "answer_chars"})

    def test_a_request_the_agent_never_reached_counts_as_not_passed(self) -> None:
        run_dir, ids = self.run_two_sessions(finish_hook=False)
        result = pilot_long.score_sessions(run_dir, os.path.join(self.root, "transcripts"), draws=50)
        parts = {row["id"]: row for row in result["parts"]}
        missed = parts[ids["hook"][1]]
        self.assertEqual((missed["ran"], missed["passed"], missed["check_error"], missed["done_called"], missed["turns"]), (True, False, False, False, 1))
        self.assertEqual(result["scored_sessions"], 2)
        self.assertEqual(result["arms"]["hook"]["passed"], 1)

    def test_a_single_task_run_is_refused(self) -> None:
        run_dir = os.path.join(self.root, "runs", "single")
        os.makedirs(run_dir)
        with open(os.path.join(run_dir, "plan.json"), "w", encoding="utf-8") as handle:
            json.dump({"run": "single", "arms": ["stock"], "reps": 1, "trials": []}, handle)
        with self.assertRaises(pilot.PilotError):
            pilot_long.score_sessions(run_dir, self.root)


if __name__ == "__main__":
    unittest.main()
