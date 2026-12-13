"""The end-to-end pilot harness, tested without an engine.

The lane server is run with stand-in editors, so what is checked here is its own logic:
the plan, lane order, paging, budgets, the done step and scoring. How a real editor
behaves is not covered by unit tests.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from typing import Any

from ucli.bench import pilot, pilot_run, pilot_score


def write_task(folder: str, ident: str, **extra: Any) -> None:
    os.makedirs(os.path.join(folder, ident))
    spec = {"id": ident, "category": "demo", "request": f"do {ident}", "reference": {"answer": "42"}, "wrong": {"answer": "41"}}
    spec.update(extra)
    with open(os.path.join(folder, ident, "task.json"), "w", encoding="utf-8") as handle:
        json.dump(spec, handle)
    with open(os.path.join(folder, ident, "check.py"), "w", encoding="utf-8") as handle:
        handle.write("def check(answer):\n    return answer == '42', answer\n")


class FakeClient:
    """Answers tool calls the way the lane server reads them."""

    def __init__(self, replies: dict[str, Any]) -> None:
        self.replies = replies
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, arguments))
        reply = self.replies.get(name, "ok")
        if isinstance(reply, Exception):
            raise reply
        return {"content": [{"type": "text", "text": reply}], "isError": name == "describe_tools" and "bad" in json.dumps(arguments)}

    def close(self) -> None:
        pass


class StandInServer(pilot.LaneServer):
    """A lane server whose editors are stand-ins: provisioning and checks are instant."""

    def __init__(self, *args: Any, replies: dict[str, Any] | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.replies = replies or {}
        self.provisioned: list[str] = []
        self.checked: list[tuple[str, str]] = []

    def _provision(self, lane: pilot.Lane, trial: pilot.Trial) -> None:
        self.provisioned.append(trial.id)
        lane.client = FakeClient(self.replies)  # type: ignore[assignment]
        trial.state = "ready"

    def _stop_editor(self, lane: pilot.Lane) -> None:
        lane.client = None

    def _client(self, lane: pilot.Lane) -> Any:
        return lane.client

    def _finalize(self, lane: pilot.Lane, trial: pilot.Trial) -> None:
        if trial.state not in ("ready", "active"):
            return
        self.checked.append((trial.id, trial.answer))
        trial.check = {"passed": trial.answer == "42", "detail": trial.answer}
        trial.state = "checked"
        self._record(trial)


class PilotCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = tempfile.mkdtemp(prefix="ucli_pilot_test_")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.tasks_dir = os.path.join(self.root, "tasks")
        os.makedirs(self.tasks_dir)

    def server(self, plan: list[dict[str, Any]], replies: dict[str, Any] | None = None) -> StandInServer:
        run_dir = os.path.join(self.root, "runs", "r")
        os.makedirs(run_dir, exist_ok=True)
        with open(os.path.join(run_dir, "plan.json"), "w", encoding="utf-8") as handle:
            json.dump({"run": "r", "arms": sorted({row["arm"] for row in plan}), "reps": 1, "trials": plan}, handle)
        tasks = pilot.load_tasks(self.tasks_dir)
        return StandInServer(self.root, run_dir, tasks, plan, "engine", 9000, "client {id}", replies=replies)


class TaskFiles(PilotCase):
    def test_a_task_loads_with_its_scripts(self) -> None:
        write_task(self.tasks_dir, "alpha")
        with open(os.path.join(self.tasks_dir, "alpha", "reference.py"), "w", encoding="utf-8") as handle:
            handle.write("x = 1\n")
        task = pilot.load_tasks(self.tasks_dir)[0]
        self.assertEqual(task.id, "alpha")
        self.assertEqual(task.reference["python"], "x = 1\n")
        self.assertEqual(task.solution("noop"), {})
        self.assertEqual(task.solution("replay"), task.reference)

    def test_the_id_must_be_the_folder_name(self) -> None:
        write_task(self.tasks_dir, "alpha", id="beta")
        with self.assertRaises(pilot.PilotError):
            pilot.load_tasks(self.tasks_dir)

    def test_a_solution_that_does_nothing_is_refused(self) -> None:
        write_task(self.tasks_dir, "alpha", wrong={})
        with self.assertRaises(pilot.PilotError):
            pilot.load_tasks(self.tasks_dir)

    def test_a_check_without_a_check_function_is_refused(self) -> None:
        write_task(self.tasks_dir, "alpha")
        with open(os.path.join(self.tasks_dir, "alpha", "check.py"), "w", encoding="utf-8") as handle:
            handle.write("passed = True\n")
        with self.assertRaises(pilot.PilotError):
            pilot.load_tasks(self.tasks_dir)

    def test_asking_for_a_missing_task_fails(self) -> None:
        write_task(self.tasks_dir, "alpha")
        with self.assertRaises(pilot.PilotError):
            pilot.load_tasks(self.tasks_dir, ["nope"])


class Plan(PilotCase):
    def test_every_cell_once_ids_unique_and_lanes_balanced(self) -> None:
        for name in ("a", "b", "c"):
            write_task(self.tasks_dir, name)
        tasks = pilot.load_tasks(self.tasks_dir)
        plan = pilot.make_plan(tasks, ["stock", "route"], reps=2, lanes=4, seed=3)
        self.assertEqual(len(plan), 12)
        self.assertEqual(len({row["id"] for row in plan}), 12)
        self.assertEqual({(row["task"], row["arm"], row["rep"]) for row in plan}, {(t, a, r) for t in "abc" for a in ("stock", "route") for r in (1, 2)})
        self.assertEqual(sorted(sum(1 for row in plan if row["lane"] == lane) for lane in range(4)), [3, 3, 3, 3])
        # The seed fixes the order and the lanes. The ids are session keys for the lane server,
        # so they are not drawn from the seed: nobody can compute them from the task list.
        again = pilot.make_plan(tasks, ["stock", "route"], reps=2, lanes=4, seed=3)
        cell = lambda row: (row["task"], row["arm"], row["rep"], row["lane"])  # noqa: E731
        self.assertEqual([cell(row) for row in plan], [cell(row) for row in again])
        self.assertNotEqual([row["id"] for row in plan], [row["id"] for row in again])
        for row in plan:
            self.assertRegex(row["id"], r"^[a-z2-9]{6}$")
            self.assertNotIn(row["arm"], row["id"])  # an id must not give the arm away

    def test_an_unknown_arm_is_refused(self) -> None:
        write_task(self.tasks_dir, "a")
        with self.assertRaises(pilot.PilotError):
            pilot.make_plan(pilot.load_tasks(self.tasks_dir), ["magic"], 1, 1)


class Lanes(PilotCase):
    def plan(self) -> list[dict[str, Any]]:
        write_task(self.tasks_dir, "a")
        return [
            {"id": "aaaaaa", "task": "a", "arm": "stock", "rep": 1, "lane": 0},
            {"id": "bbbbbb", "task": "a", "arm": "route", "rep": 1, "lane": 0},
        ]

    def test_calls_are_forwarded_logged_and_done_runs_the_check(self) -> None:
        server = self.server(self.plan(), {"list_toolsets": "one\ntwo"})
        text, is_error = server.call("aaaaaa", "list_toolsets", {})
        self.assertEqual((text, is_error), ("one\ntwo", False))
        text, is_error = server.done("aaaaaa", "42")
        self.assertFalse(is_error)
        self.assertNotIn("pass", text.lower())  # the agent is not told the verdict
        self.assertEqual(server.trials["aaaaaa"].check["passed"], True)
        self.assertEqual(server.call("aaaaaa", "list_toolsets", {}), ("This session has ended.", True))
        with open(os.path.join(server.run_dir, "calls.jsonl"), encoding="utf-8") as handle:
            rows = [json.loads(line) for line in handle]
        self.assertEqual([(row["trial"], row["tool"], row["result_chars"]) for row in rows], [("aaaaaa", "list_toolsets", 7)])

    def test_a_later_trial_closes_the_one_before_it(self) -> None:
        server = self.server(self.plan())
        server.call("aaaaaa", "list_toolsets", {})
        server.call("bbbbbb", "list_toolsets", {})  # the first agent returned without saying done
        self.assertEqual(server.checked, [("aaaaaa", "")])
        self.assertFalse(server.trials["aaaaaa"].done_called)
        self.assertEqual(server.provisioned, ["aaaaaa", "bbbbbb"])
        self.assertEqual(server.call("aaaaaa", "list_toolsets", {}), ("This session has ended.", True))

    def test_unknown_sessions_tools_and_arguments_are_refused(self) -> None:
        server = self.server(self.plan())
        self.assertTrue(server.call("zzzzzz", "list_toolsets", {})[1])
        self.assertTrue(server.call("aaaaaa", "delete_everything", {})[1])
        self.assertTrue(server.call("aaaaaa", "call_tool", ["not", "an", "object"])[1])
        self.assertEqual(server.trials["aaaaaa"].calls, 0)

    def test_a_long_result_comes_in_pages_and_the_log_keeps_its_full_size(self) -> None:
        line = "x" * 99 + "\n"
        big = line * 700  # 70,000 characters
        server = self.server(self.plan(), {"list_toolsets": big})
        first, _ = server.call("aaaaaa", "list_toolsets", {})
        self.assertLessEqual(len(first), pilot.PAGE_CHARS + 200)
        self.assertIn("page 1 of 3", first)
        self.assertIn("client aaaaaa more", first)
        second, _ = server.more("aaaaaa")
        third, _ = server.more("aaaaaa")
        self.assertIn("end of the result", third)
        self.assertEqual(server.more("aaaaaa"), ("There is no further page.", True))
        body = "".join(page.rsplit("\n[page", 1)[0] for page in (first, second, third))
        self.assertEqual(body, big)
        trial = server.trials["aaaaaa"]
        self.assertEqual((trial.calls, trial.result_chars), (1, len(big)))
        self.assertGreater(trial.delivered_chars, len(big))

    def test_the_call_budget_ends_a_runaway_trial(self) -> None:
        server = self.server(self.plan())
        for _ in range(pilot.MAX_CALLS):
            self.assertFalse(server.call("aaaaaa", "list_toolsets", {})[1])
        text, is_error = server.call("aaaaaa", "list_toolsets", {})
        self.assertTrue(is_error)
        self.assertIn("budget", text)

    def test_a_failing_tool_is_reported_and_counted(self) -> None:
        server = self.server(self.plan(), {"describe_tools": "no such tool"})
        text, is_error = server.call("aaaaaa", "describe_tools", {"tool_names": ["bad"]})
        self.assertEqual((text, is_error), ("no such tool", True))
        self.assertEqual(server.trials["aaaaaa"].errors, 1)


class Prompts(unittest.TestCase):
    INFO = {"instructions": "Route first.", "tools": [{"name": "list_toolsets", "description": "Lists.", "inputSchema": {"type": "object"}}]}

    def test_the_prompt_holds_what_a_client_would_hold_and_nothing_about_the_arm(self) -> None:
        prompt = pilot_run.build_prompt("client x", "Make it red.", self.INFO)
        self.assertIn("- list_toolsets: Lists.", prompt)
        self.assertIn("Instructions from the editor's MCP server:\nRoute first.", prompt)
        self.assertTrue(prompt.rstrip().endswith("The user's request:\nMake it red."))
        self.assertIn("client x done", prompt)

    def test_hook_text_follows_the_request_and_a_map_precedes_it(self) -> None:
        prompt = pilot_run.build_prompt("client x", "Make it red.", {"tools": []}, hook_text="PACK", map_text="MAP")
        self.assertLess(prompt.index("MAP"), prompt.index("Make it red."))
        self.assertLess(prompt.index("Make it red."), prompt.index("PACK"))
        self.assertNotIn("Instructions from the editor's MCP server", prompt)

    def test_the_workflow_script_runs_a_lane_in_order(self) -> None:
        folder = tempfile.mkdtemp(prefix="ucli_wf_")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        path = os.path.join(folder, "workflow.js")
        pilot_run.write_workflow(path, "demo", [[{"id": "a", "prompt": "p \"quoted\" </script>"}], [{"id": "b", "prompt": "q"}]], "opus", "max")
        with open(path, encoding="utf-8") as handle:
            script = handle.read()
        self.assertTrue(script.startswith("export const meta = {"))
        self.assertIn('"name": "demo"', script)
        self.assertIn("for (const trial of trials)", script)
        self.assertIn(json.dumps([[{"id": "a", "prompt": "p \"quoted\" </script>"}], [{"id": "b", "prompt": "q"}]]), script)


class ServedOverHttp(PilotCase):
    """The lane server forwards tool calls to editors, so only the pilot's own client may reach it."""

    def test_requests_a_web_page_could_send_are_refused(self) -> None:
        import http.client
        import socket
        import threading

        write_task(self.tasks_dir, "a")
        server = self.server([{"id": "aaaaaa", "task": "a", "arm": "stock", "rep": 1, "lane": 0}], {"list_toolsets": "x"})
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        thread = threading.Thread(target=pilot.serve, args=(server, port), daemon=True)
        thread.start()

        def ask(method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None) -> tuple[int, bytes]:
            for _ in range(100):
                try:
                    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                    connection.request(method, path, body=body, headers=headers or {})
                    reply = connection.getresponse()
                    return reply.status, reply.read()
                except ConnectionRefusedError:
                    threading.Event().wait(0.05)
                finally:
                    connection.close()
            raise AssertionError("the lane server did not start")

        call = json.dumps({"session": "aaaaaa", "tool": "list_toolsets", "arguments": {}}).encode("utf-8")
        own = {"Content-Type": "application/json"}
        try:
            status, body = ask("GET", "/")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["trials"], 1)
            # A page in a browser: it carries an Origin, or cannot send JSON without a preflight, or names another host.
            self.assertEqual(ask("POST", "/v1/call", call, {**own, "Origin": "https://example.com"})[0], 403)
            self.assertEqual(ask("GET", "/", None, {"Origin": "https://example.com"})[0], 403)
            self.assertEqual(ask("POST", "/v1/call", call, {"Content-Type": "text/plain"})[0], 415)
            self.assertEqual(ask("POST", "/v1/call", call, {**own, "Host": "attacker.example:%d" % port})[0], 403)
            self.assertEqual(ask("POST", "/v1/stop", b"{}", {"Content-Type": "text/plain"})[0], 415)
            self.assertEqual(server.trials["aaaaaa"].calls, 0)  # none of those reached an editor
            status, body = ask("POST", "/v1/call", call, own)
            self.assertEqual((status, json.loads(body)["is_error"]), (200, False))
            self.assertEqual(server.trials["aaaaaa"].calls, 1)
        finally:
            ask("POST", "/v1/stop", b"{}", own)
            thread.join(timeout=20)
        self.assertFalse(thread.is_alive())


def assistant(message_id: str, usage: dict[str, int], tool: str = "", command: str = "") -> dict[str, Any]:
    content: list[dict[str, Any]] = [{"type": "text", "text": "ok"}]
    if tool:
        content.append({"type": "tool_use", "name": tool, "input": {"command": command} if command else {}})
    return {"type": "assistant", "message": {"role": "assistant", "id": message_id, "model": "claude-opus-5-5", "usage": usage, "content": content}}


class Scoring(PilotCase):
    def transcript(self, name: str, trial: str, turns: list[tuple[int, int, int, int]], extra: list[dict[str, Any]] | None = None) -> None:
        folder = os.path.join(self.root, "transcripts")
        os.makedirs(folder, exist_ok=True)
        rows: list[dict[str, Any]] = [{"type": "user", "message": {"role": "user", "content": f"run python C:/x/t/{trial}.py list_toolsets"}}]
        for index, (fresh, written, read, out) in enumerate(turns):
            usage = {"input_tokens": fresh, "cache_creation_input_tokens": written, "cache_read_input_tokens": read, "output_tokens": out}
            row = assistant(f"m{index}", usage, "Bash", f"python C:/x/t/{trial}.py list_toolsets")
            rows.append(row)
            rows.append(row)  # a message is logged once per content block
        rows.extend(extra or [])
        with open(os.path.join(folder, f"agent-{name}.jsonl"), "w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row) + "\n")

    def test_usage_is_counted_once_per_message_and_priced(self) -> None:
        self.transcript("one", "abcdef", [(10, 1000, 0, 100), (10, 500, 1000, 50)])
        parsed = pilot_score.read_transcripts(os.path.join(self.root, "transcripts"))["abcdef"]
        self.assertEqual(parsed["turns"], 2)
        self.assertEqual(parsed["first_prompt_tokens"], 1010)
        self.assertEqual(parsed["last_prompt_tokens"], 1510)
        self.assertEqual(parsed["context_growth_tokens"], 500)
        self.assertEqual(parsed["output_tokens"], 150)
        price = pilot_score.PRICES["claude-opus-5-5"]
        expected = (20 * price.input_per_mtok + 1500 * price.input_per_mtok * price.cache_write_multiplier + 1000 * price.input_per_mtok * price.cache_read_multiplier + 150 * price.output_per_mtok) / 1_000_000
        self.assertAlmostEqual(parsed["cost_usd"], expected, places=6)
        self.assertEqual(parsed["off_script"], [])

    def test_a_message_repeated_inside_a_later_request_is_not_a_turn(self) -> None:
        # The harness also logs "api-request-blob" rows: an earlier assistant message, re-sent
        # inside a later request, with no id and no usage. Counting them inflated turns.
        blob = {"type": "api-request-blob", "hash": "h", "message": {"role": "assistant", "content": [{"type": "tool_use", "name": "Bash", "input": {"command": "python C:/x/t/abcdef.py list_toolsets"}}]}}
        echo = {"type": "api-request-blob", "hash": "g", "message": {"role": "user", "content": "run python C:/x/t/zzzzzz.py list_toolsets"}}
        self.transcript("one", "abcdef", [(10, 1000, 0, 100), (10, 500, 1000, 50)], [blob, blob, echo])
        parsed = pilot_score.read_transcripts(os.path.join(self.root, "transcripts"))["abcdef"]
        self.assertEqual(parsed["turns"], 2)
        self.assertEqual(parsed["last_prompt_tokens"], 1510)  # a blob is never taken for the last request
        self.assertEqual(parsed["agent_tool_uses"], {"Bash": 4})  # two messages, each logged twice by this fixture: the blobs add none
        self.assertEqual(parsed["off_script"], [])

    def test_a_piped_answer_a_skill_load_and_the_standing_instructions_are_recorded(self) -> None:
        heredoc = assistant("p", {}, "Bash", "python C:/x/t/abcdef.py done <<'EOF'\nGlobal Tracing\nEOF")
        argument = assistant("q", {}, "Bash", 'python C:/x/t/abcdef.py done "Global Tracing"')
        instructions = {"type": "attachment", "attachment": {"type": "instructions", "files": [{"path": "CLAUDE.md", "content": "be brief"}]}}
        self.transcript("one", "abcdef", [(1, 1, 1, 1)], [instructions, assistant("s", {}, "Skill"), heredoc, argument])
        parsed = pilot_score.read_transcripts(os.path.join(self.root, "transcripts"))["abcdef"]
        self.assertEqual((parsed["done_piped"], parsed["skill_loads"]), (1, 1))
        self.assertRegex(parsed["prefix_digest"], r"^[0-9a-f]{16}$")
        self.assertEqual(parsed["off_script"], [])
        other = {"type": "attachment", "attachment": {"type": "instructions", "files": [{"path": "CLAUDE.md", "content": "be thorough"}]}}
        self.transcript("two", "ghijkm", [(1, 1, 1, 1)], [other])
        again = pilot_score.read_transcripts(os.path.join(self.root, "transcripts"))["ghijkm"]
        self.assertNotEqual(again["prefix_digest"], parsed["prefix_digest"])

    def test_every_call_records_what_was_returned_and_what_reached_the_agent(self) -> None:
        # Built by hand, as the lane server writes it: a paged result with one further page
        # asked for, a plugin call, a result the gateway cut to its budget, and a gateway cursor.
        run_dir = os.path.join(self.root, "runs", "r")
        os.makedirs(os.path.join(run_dir, "payloads"))
        plan = [{"id": "aaaaaa", "task": "a", "arm": "stock", "rep": 1}, {"id": "bbbbbb", "task": "a", "arm": "route", "rep": 1}, {"id": "cccccc", "task": "a", "arm": "gateway", "rep": 1}]
        with open(os.path.join(run_dir, "plan.json"), "w", encoding="utf-8") as handle:
            json.dump({"run": "r", "arms": ["stock", "route", "gateway"], "reps": 1, "trials": plan}, handle)
        calls = [
            {"trial": "aaaaaa", "n": 1, "t": 10.0, "tool": "list_toolsets", "result_chars": 35000, "delivered_chars": 28000, "is_error": False},
            {"trial": "aaaaaa", "n": 1, "t": 11.0, "tool": "more", "delivered_chars": 7100},
            {"trial": "aaaaaa", "n": 2, "t": 12.0, "tool": "call_tool", "toolset_name": "Invented.Tools", "tool_name": "Do", "result_chars": 90, "delivered_chars": 90, "is_error": False},
            {"trial": "bbbbbb", "n": 1, "t": 20.0, "tool": "call_tool", "toolset_name": "unrealcli.Router", "tool_name": "route", "result_chars": 2000, "delivered_chars": 2000, "is_error": False},
            {"trial": "bbbbbb", "n": 2, "t": 21.0, "tool": "call_tool", "toolset_name": "unrealcli.Router", "tool_name": "find_tools", "result_chars": 900, "delivered_chars": 900, "is_error": False},
            {"trial": "cccccc", "n": 1, "t": 30.0, "tool": "route", "result_chars": 3000, "delivered_chars": 3000, "is_error": False},
            {"trial": "cccccc", "n": 2, "t": 31.0, "tool": "call_tool", "toolset_name": "Invented.Tools", "tool_name": "Big", "result_chars": 20122, "delivered_chars": 20122, "is_error": False},
            {"trial": "cccccc", "n": 3, "t": 32.0, "tool": "more", "result_chars": 5000, "delivered_chars": 5000, "is_error": False},
        ]
        with open(os.path.join(run_dir, "calls.jsonl"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(json.dumps(row) for row in calls) + "\n")
        checked = [
            {"id": "aaaaaa", "check": {"passed": True}, "done_called": True, "answer": "ok", "calls": 2, "errors": 0, "result_chars": 35090, "delivered_chars": 35190, "first_call": 10.0, "finished": 15.0},
            {"id": "bbbbbb", "check": {"passed": True}, "done_called": True, "answer": "ok", "calls": 2, "errors": 0, "result_chars": 2900, "delivered_chars": 2900, "first_call": 20.0, "finished": 25.0},
            {"id": "cccccc", "check": {"passed": True}, "done_called": True, "answer": "ok", "calls": 3, "errors": 0, "result_chars": 28122, "delivered_chars": 28122, "first_call": 30.0, "finished": 35.0},
        ]
        with open(os.path.join(run_dir, "trials.jsonl"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(json.dumps(row) for row in checked) + "\n")
        cut = "x" * 20000 + '\n[unrealcli: cut at 20,000 of 47,379 characters; 27,379 remain. Call more with cursor "k.20000" for the next part.]'
        with open(os.path.join(run_dir, "payloads", "cccccc.jsonl"), "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"n": 1, "tool": "route", "arguments": {}, "is_error": False, "result": "short"}) + "\n")
            handle.write(json.dumps({"n": 2, "tool": "call_tool", "arguments": {}, "is_error": False, "result": cut}) + "\n")
            handle.write(json.dumps({"n": 3, "tool": "more", "arguments": {"cursor": "k.20000"}, "is_error": False, "result": "y" * 5000}) + "\n")
        for name, ident in (("a", "aaaaaa"), ("b", "bbbbbb"), ("c", "cccccc")):
            self.transcript(name, ident, [(0, 1000, 0, 10), (0, 500, 1000, 10)])
        result = pilot_score.score_run(run_dir, os.path.join(self.root, "transcripts"), draws=50)
        by_id = {row["id"]: row for row in result["trials"]}
        # The page asked for is added to the paged call; the page request is not a call of its own.
        self.assertEqual(by_id["aaaaaa"]["call_log"], [["list_toolsets", 35000, False, 0.0, 35100], ["Invented.Tools.Do", 90, False, 2.0, 90]])
        self.assertEqual(by_id["aaaaaa"]["calls_by_tool"], {"list_toolsets": 1, "more": 1, "call_tool": 1})
        self.assertEqual((by_id["aaaaaa"]["result_chars"], by_id["aaaaaa"]["delivered_chars"]), (35090, 35190))
        # The plugin's tools are counted by name, like the gateway's.
        self.assertEqual(by_id["bbbbbb"]["calls_by_tool"], {"route": 1, "find_tools": 1})
        self.assertEqual(by_id["cccccc"]["calls_by_tool"], {"route": 1, "call_tool": 1, "more:cursor": 1})
        # The cut result counts in full as returned, the cursor's part is not counted twice, and
        # what reached the agent is what the lane server delivered.
        self.assertEqual(by_id["cccccc"]["call_log"], [["route", 3000, False, 0.0, 3000], ["Invented.Tools.Big", 47379, False, 1.0, 20122], ["more", 0, False, 2.0, 5000]])
        self.assertEqual((by_id["cccccc"]["result_chars"], by_id["cccccc"]["delivered_chars"]), (3000 + 47379, 28122))
        self.assertEqual((by_id["cccccc"]["budget_cuts"], by_id["cccccc"]["budget_cut_chars"]), (1, 27379))
        self.assertEqual((by_id["aaaaaa"]["budget_cuts"], by_id["aaaaaa"]["budget_cut_chars"]), (0, 0))
        for row in result["trials"]:
            self.assertEqual(sum(entry[1] for entry in row["call_log"]), row["result_chars"], row["id"])
            self.assertEqual(sum(entry[4] for entry in row["call_log"]), row["delivered_chars"], row["id"])
        # The later measure has its own summary and paired entry, and adding it moves no earlier interval.
        self.assertEqual(result["arms"]["gateway"]["all"]["delivered_chars"]["mean"], 28122.0)
        self.assertEqual(result["paired_vs_baseline"]["gateway"]["metrics"]["delivered_chars"]["mean_difference"], 28122 - 35190)
        self.assertEqual(result["settings"]["gateway_max_result_chars"], 20000)

    def test_other_tools_are_flagged_but_a_skill_load_is_not(self) -> None:
        extra = [assistant("s", {}, "Skill"), assistant("r", {}, "Read"), assistant("b", {}, "Bash", "cat secrets.txt")]
        self.transcript("two", "abcdef", [(1, 1, 1, 1)], extra)
        parsed = pilot_score.read_transcripts(os.path.join(self.root, "transcripts"))["abcdef"]
        self.assertEqual(parsed["off_script"], ["Read", "Bash: cat secrets.txt"])

    def test_a_run_is_joined_and_arms_are_compared_task_by_task(self) -> None:
        for name in ("a", "b"):
            write_task(self.tasks_dir, name)
        plan = [
            {"id": "aaaaaa", "task": "a", "arm": "stock", "rep": 1, "lane": 0},
            {"id": "bbbbbb", "task": "a", "arm": "route", "rep": 1, "lane": 0},
            {"id": "cccccc", "task": "b", "arm": "stock", "rep": 1, "lane": 1},
            {"id": "dddddd", "task": "b", "arm": "route", "rep": 1, "lane": 1},
        ]
        server = self.server(plan, {"list_toolsets": "x" * 1000})
        for ident, calls, answer in (("aaaaaa", 4, "42"), ("bbbbbb", 1, "42"), ("cccccc", 6, "41"), ("dddddd", 2, "42")):
            for _ in range(calls):
                server.call(ident, "list_toolsets", {})
            server.done(ident, answer)
        self.transcript("a", "aaaaaa", [(0, 1000, 0, 10), (0, 900, 1000, 10)])
        self.transcript("b", "bbbbbb", [(0, 1100, 0, 10), (0, 200, 1100, 10)])
        self.transcript("c", "cccccc", [(0, 1000, 0, 10), (0, 1500, 1000, 10)])
        self.transcript("d", "dddddd", [(0, 1000, 0, 10), (0, 300, 1000, 10)])
        result = pilot_score.score_run(server.run_dir, os.path.join(self.root, "transcripts"), draws=200)
        self.assertEqual((result["planned"], result["scored"]), (4, 4))
        self.assertEqual(result["arms"]["stock"]["passed"], 1)
        self.assertEqual(result["arms"]["route"]["passed"], 2)
        by_id = {row["id"]: row for row in result["trials"]}
        # Task a: the smallest first request is 1,000 tokens, so the route arm's 100 extra up front count against it.
        self.assertEqual(by_id["aaaaaa"]["task_context_tokens"], 900)
        self.assertEqual(by_id["bbbbbb"]["task_context_tokens"], 300)
        paired = result["paired_vs_baseline"]["route"]
        self.assertEqual(paired["tasks"], 2)
        self.assertEqual(paired["metrics"]["calls"]["mean_difference"], -3.5)
        self.assertEqual(paired["metrics"]["calls"]["tasks_lower"], 2)
        self.assertEqual(paired["pass_rate"]["mean_difference"], 0.5)
        self.assertIn("route vs stock over 2 tasks", pilot_score.render_text(result))
        # A trial that passed says nothing more; one that failed keeps what the check said and
        # how long the answer was, never the answer itself.
        self.assertEqual((by_id["aaaaaa"]["answer_chars"], by_id["aaaaaa"]["check_detail"]), (2, ""))
        self.assertEqual(by_id["cccccc"]["answer_chars"], 2)
        self.assertTrue(by_id["cccccc"]["check_detail"])
        self.assertNotIn("answer", {key for key in by_id["cccccc"] if key != "answer_chars"})

    def test_the_client_takes_an_answer_from_standard_input_too(self) -> None:
        # Tool arguments may come on standard input, so an agent may send its answer the same
        # way; an answer must not be lost for it.
        import io
        import sys
        from unittest import mock

        namespace: dict = {}
        exec(compile(pilot.CLIENT_SOURCE.format(port=1), "client", "exec"), namespace)  # the client's own source, as write_clients formats it
        sent = []

        class Reply(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        class Opener:
            def open(self, request, timeout=0):
                sent.append(json.loads(request.data.decode("utf-8")))
                return Reply(json.dumps({"text": "ok"}).encode("utf-8"))

        class Piped(io.StringIO):
            def isatty(self):
                return False

        with mock.patch.object(namespace["urllib"].request, "build_opener", lambda *_: Opener()), mock.patch.object(sys, "stdout", io.StringIO()):
            with mock.patch.object(sys, "argv", ["client", "done"]), mock.patch.object(sys, "stdin", Piped("Global Tracing\n")):
                self.assertEqual(namespace["main"]("s1"), 0)
            with mock.patch.object(sys, "argv", ["client", "done", "Detail", "Tracing"]), mock.patch.object(sys, "stdin", Piped("ignored")):
                self.assertEqual(namespace["main"]("s1"), 0)
        self.assertEqual([message["answer"] for message in sent], ["Global Tracing", "Detail Tracing"])

    def test_a_trial_without_a_transcript_is_not_scored(self) -> None:
        write_task(self.tasks_dir, "a")
        plan = [{"id": "aaaaaa", "task": "a", "arm": "stock", "rep": 1, "lane": 0}]
        server = self.server(plan)
        server.call("aaaaaa", "list_toolsets", {})
        server.done("aaaaaa", "42")
        result = pilot_score.score_run(server.run_dir, os.path.join(self.root, "nothing-here"), draws=50)
        self.assertEqual((result["scored"], result["not_run"]), (0, 1))

    def test_wilson_interval_is_sane(self) -> None:
        low, high = pilot_score.wilson(8, 10)
        self.assertTrue(0.44 < low < 0.5 and 0.94 < high < 0.98)
        self.assertEqual(pilot_score.wilson(0, 0), (0.0, 0.0))


if __name__ == "__main__":
    unittest.main()
