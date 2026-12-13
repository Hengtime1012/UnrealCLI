"""Checks on the repository itself rather than on the package.

They hold the promises NOTICE and CONTRIBUTING.md make: no engine output is tracked or
about to be added, the license names its holder, text files keep LF line endings, and
each published result can still be tied to the code that produced it. The checks that
need git skip themselves when git or the repository is missing (a source archive).

Held-out data is never opened here: the routing splits ``test.jsonl`` and
``fresh.jsonl``, and the pilot's ``evals/tasks/test`` folder, are left out of every scan.
"""

from __future__ import annotations

import fnmatch
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from ucli.bench import evalset
from ucli.signature import REF_DESCRIPTION

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE = os.path.join(REPO, "plugin", "UnrealCLI", "Content", "Python", "ucli")
RESULTS = os.path.join(REPO, "evals", "results")
ROUTING = os.path.join(REPO, "evals", "routing")

HELD_OUT_SPLITS = frozenset({"test.jsonl", "fresh.jsonl"})
HELD_OUT_PATHS = ("evals/routing/test.jsonl", "evals/routing/fresh.jsonl", "evals/tasks/test/")
STRICT_RESULTS = "UCLI_STRICT_RESULTS"

# File names that only ever hold what an engine install produced: graphs, catalog
# snapshots, Unreal assets, and the pilot's template client files.
ENGINE_OUTPUT_NAMES = (
    "*.db",
    "*.db-journal",
    "*.db-wal",
    "*.db-shm",
    "*.sqlite",
    "*.sqlite3",
    "snapshot*.json",
    "snapshot*.json.tmp",
    "*.uasset",
    "*.umap",
    "*.client.json",
)
# Folders whose whole content is engine output.
ENGINE_OUTPUT_FOLDERS = frozenset({".ucli", "cards", "ucli_pilot"})
# Pilot run files that carry the engine's tool definitions (prompts and the workflow script).
PILOT_RUN_FILES = frozenset({"prompts.json", "workflow.js"})
# The only files that may contain the engine's object-reference description (NOTICE says
# why): the code that recognizes it, and the invented catalog that imitates its shape.
MARKER_ALLOWED = frozenset(
    {
        "NOTICE",
        "plugin/UnrealCLI/Content/Python/ucli/signature.py",
        "plugin/UnrealCLI/Content/Python/ucli/data/demo_snapshot.json",
        "tests/fixtures.py",
    }
)
PLACEHOLDER_HOLDER = re.compile(r"[<>\[\]{}]|^(name|author|owner|holder|copyright holders?|your name|todo)$", re.IGNORECASE)


def git(*args: str, ok_codes: tuple[int, ...] = (0,)) -> subprocess.CompletedProcess[str] | None:
    """Run git in this checkout; None when git or the repository is not there."""
    if shutil.which("git") is None or not os.path.exists(os.path.join(REPO, ".git")):
        return None
    try:
        done = subprocess.run(["git", "-C", REPO, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    return done if done.returncode in ok_codes else None


def listed(*args: str) -> list[str] | None:
    done = git("ls-files", "-z", *args)
    return None if done is None else [path for path in done.stdout.split("\0") if path]


def is_held_out(path: str) -> bool:
    return any(path == prefix or (prefix.endswith("/") and path.startswith(prefix)) for prefix in HELD_OUT_PATHS)


def looks_like_engine_output(path: str) -> bool:
    parts = path.split("/")
    name = parts[-1].lower()
    if any(fnmatch.fnmatchcase(name, pattern) for pattern in ENGINE_OUTPUT_NAMES):
        return True
    if any(part in ENGINE_OUTPUT_FOLDERS for part in parts[:-1]):
        return True
    in_a_run = any(part == "runs" for part in parts[:-2])
    return in_a_run and (name in PILOT_RUN_FILES or "payloads" in parts[:-1])


def read_text(path: str) -> str | None:
    """A file's text, or None for a binary file or one that is gone."""
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError:
        return None
    if b"\0" in data[:8192]:
        return None
    return data.decode("utf-8", errors="replace")


class PatternTests(unittest.TestCase):
    """The path rules the repository checks rely on (no git needed)."""

    def test_patterns_recognize_engine_output_and_nothing_else(self):
        for path in (
            "graph.db",
            ".ucli/graph.db",
            "Saved/UnrealCLI/graph.db-wal",
            "snapshot_ue59.json",
            "out/snapshot.json.tmp",
            "cards/AssetToolset.md",
            "Content/Maps/Lvl_ThirdPerson.umap",
            "ucli_pilot/runs/r1/plan.json",
            "pilot/templates/stock.client.json",
            "pilot/runs/r1/prompts.json",
            "pilot/runs/r1/payloads/t001.json",
        ):
            self.assertTrue(looks_like_engine_output(path), path)
        for path in (
            "evals/results/routing_dev.json",
            "evals/routing/dev.jsonl",
            "plugin/UnrealCLI/Content/Python/ucli/data/demo_snapshot.json",
            "tests/fixtures.py",
            "docs/benchmarks.md",
            "runs.md",
            "evals/tasks/dev/light-key/task.json",
        ):
            self.assertFalse(looks_like_engine_output(path), path)

    def test_the_held_out_filter_matches_only_held_out_paths(self):
        self.assertTrue(is_held_out("evals/routing/test.jsonl"))
        self.assertTrue(is_held_out("evals/routing/fresh.jsonl"))
        self.assertTrue(is_held_out("evals/tasks/test/some-task/check.py"))
        self.assertFalse(is_held_out("evals/routing/dev.jsonl"))
        self.assertFalse(is_held_out("evals/tasks/dev/light-key/check.py"))


class EngineOutputTests(unittest.TestCase):
    """No file that holds Epic's licensed text may be committed."""

    def setUp(self) -> None:
        self.tracked = listed()  # the index: committed files and anything staged
        self.untracked = listed("--others", "--exclude-standard")  # what `git add -A` would add
        if self.tracked is None or self.untracked is None:
            self.skipTest("needs git and a checkout")

    def test_no_engine_output_is_tracked_or_staged(self):
        found = [path for path in self.tracked if looks_like_engine_output(path)]
        self.assertEqual(found, [], "engine output is tracked or staged; remove it from the index (git rm --cached) and keep it ignored")

    def test_no_engine_output_waits_to_be_added(self):
        found = [path for path in self.untracked if looks_like_engine_output(path)]
        self.assertEqual(found, [], "engine output is not ignored, so `git add -A` would add it; extend .gitignore")

    def test_ignore_rules_still_cover_engine_output(self):
        must_ignore = [
            ".ucli/graph.db",
            "graph.db",
            "Saved/UnrealCLI/graph.db-wal",
            "snapshot_ue59.json",
            "Saved/UnrealCLI/snapshot.json.tmp",
            "cards/AssetToolset.md",
            "evals/cache/x.json",
            "Content/Maps/Lvl_ThirdPerson.umap",
            "ucli_pilot/runs/r1/plan.json",
            "templates/stock.client.json",
            "pilot/runs/r1/prompts.json",
            ".env",
            "ucli.log",
            ".claude/settings.local.json",
        ]
        must_keep = [
            "evals/results/routing_dev.json",
            "evals/routing/dev.jsonl",
            "evals/legacy/coverage_ue59.json",
            "plugin/UnrealCLI/Content/Python/ucli/data/lexicon.json",
            ".claude/settings.json",
            ".env.example",
        ]
        done = git("check-ignore", "--no-index", "--", *must_ignore, *must_keep, ok_codes=(0, 1))
        if done is None:
            self.skipTest("needs git")
        ignored = set(done.stdout.splitlines())
        self.assertEqual([path for path in must_ignore if path not in ignored], [], "these are no longer ignored")
        self.assertEqual([path for path in must_keep if path in ignored], [], "these must stay committable")

    def test_only_the_files_notice_names_carry_the_engine_reference_marker(self):
        # Every object reference in an engine schema carries this sentence, so a pasted
        # schema or snapshot shows up here even under an innocent file name.
        found = []
        for path in sorted(set(self.tracked) | set(self.untracked)):
            if path in MARKER_ALLOWED or is_held_out(path):
                continue
            text = read_text(os.path.join(REPO, *path.split("/")))
            if text is not None and REF_DESCRIPTION in text:
                found.append(path)
        self.assertEqual(found, [], "these hold the engine's reference description, a sign of pasted engine text; if one is a deliberate marker, add it to NOTICE and to MARKER_ALLOWED")


class LicenseTests(unittest.TestCase):
    def test_license_names_a_copyright_holder(self):
        with open(os.path.join(REPO, "LICENSE"), encoding="utf-8") as handle:
            text = handle.read()
        match = re.search(r"^Copyright \(c\) (\d{4}(?:\s*[-,]\s*\d{4})*) +(\S.*?)\s*$", text, re.MULTILINE)
        self.assertIsNotNone(match, "LICENSE has no 'Copyright (c) <year> <holder>' line")
        assert match is not None
        holder = match.group(2)
        self.assertIsNone(PLACEHOLDER_HOLDER.search(holder), f"the copyright holder looks like a placeholder: {holder!r}")
        with open(os.path.join(REPO, "NOTICE"), encoding="utf-8") as handle:
            self.assertIn(holder, handle.read(), "NOTICE should name the same copyright holder as LICENSE")


class LineEndingTests(unittest.TestCase):
    def test_gitattributes_makes_text_files_lf(self):
        with open(os.path.join(REPO, ".gitattributes"), encoding="utf-8") as handle:
            rules = [line.split() for line in handle if line.strip() and not line.lstrip().startswith("#")]
        self.assertIn(["*", "text=auto", "eol=lf"], rules)
        done = git("check-attr", "text", "eol", "--", "plugin/UnrealCLI/Content/Python/ucli/decision.py", "evals/routing/dev.jsonl")
        if done is None:
            return
        self.assertEqual(done.stdout.count(": text: auto"), 2, done.stdout)
        self.assertEqual(done.stdout.count(": eol: lf"), 2, done.stdout)

    def test_no_text_file_is_stored_with_crlf(self):
        done = git("ls-files", "--eol")
        if done is None:
            self.skipTest("needs git and a checkout")
        bad = [line.split("\t", 1)[-1] for line in done.stdout.splitlines() if line.startswith(("i/crlf", "i/mixed"))]
        self.assertEqual(bad, [], "stored with CRLF; renormalize with `git add --renormalize .`")

    def test_file_hash_reads_crlf_as_lf(self):
        lf = b'{"text": "make the sparks last longer"}\n{"text": "hide the cube"}\n'
        with tempfile.TemporaryDirectory() as folder:
            paths = {}
            for name, data in (("lf", lf), ("crlf", lf.replace(b"\n", b"\r\n")), ("lone_cr", lf.replace(b"\n", b"\r"))):
                paths[name] = os.path.join(folder, name)
                with open(paths[name], "wb") as handle:
                    handle.write(data)
            self.assertEqual(evalset.file_hash(paths["crlf"]), evalset.file_hash(paths["lf"]))
            # A file that already uses LF hashes as it always did, so published hashes stay valid.
            self.assertEqual(evalset.file_hash(paths["lf"]), hashlib.sha256(lf).hexdigest()[:16])
            # Only CRLF pairs are read as LF; a lone CR is content.
            self.assertNotEqual(evalset.file_hash(paths["lone_cr"]), evalset.file_hash(paths["lf"]))


class ResultProvenanceTests(unittest.TestCase):
    """Each result in evals/results names the code that produced it; that code must not drift."""

    def results(self) -> list[tuple[str, dict]]:
        found = []
        for path in sorted(glob.glob(os.path.join(RESULTS, "*.json"))):
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
            meta = data.get("meta") if isinstance(data, dict) else None
            if isinstance(meta, dict):
                found.append((os.path.basename(path), meta))
        return found

    def test_every_scored_result_records_what_produced_it(self):
        scored = [(name, meta) for name, meta in self.results() if "eval_file" in meta]
        if not scored:
            self.skipTest("no scored result files in evals/results")
        hex16 = re.compile(r"^[0-9a-f]{16}$")
        for name, meta in scored:
            produced = meta.get("produced_by")
            self.assertIsInstance(produced, dict, f"{name} does not record what produced it")
            self.assertRegex(str(meta.get("eval_hash")), hex16, name)
            self.assertRegex(str(produced.get("lexicon_sha256_16")), hex16, name)
            for group in ("rules_sha256_16", "measurement_sha256_16"):
                digests = produced.get(group)
                self.assertTrue(isinstance(digests, dict) and digests, f"{name}: no {group}")
                for file_name, digest in digests.items():
                    self.assertRegex(str(digest), hex16, f"{name}: {group}[{file_name}]")

    def test_recorded_hashes_match_the_code(self):
        drift: dict[str, dict] = {}

        def compare(label: str, path: str, recorded: str, result: str) -> None:
            current = evalset.file_hash(path) if os.path.isfile(path) else "missing"
            if current != recorded:
                entry = drift.setdefault(label, {"now": current, "recorded": set(), "in": []})
                entry["recorded"].add(recorded)
                entry["in"].append(result)

        checked = 0
        for name, meta in self.results():
            produced = meta.get("produced_by")
            if not isinstance(produced, dict):
                continue
            checked += 1
            for group in ("rules_sha256_16", "measurement_sha256_16"):
                for file_name, recorded in (produced.get(group) or {}).items():
                    compare(f"ucli/{file_name}", os.path.join(PACKAGE, *file_name.split("/")), recorded, name)
            if produced.get("lexicon_sha256_16"):
                compare("ucli/data/lexicon.json", os.path.join(PACKAGE, "data", "lexicon.json"), produced["lexicon_sha256_16"], name)
            eval_file = str(meta.get("eval_file") or "")
            if eval_file and eval_file not in HELD_OUT_SPLITS and meta.get("eval_hash"):
                compare(f"evals/routing/{eval_file}", os.path.join(ROUTING, eval_file), meta["eval_hash"], name)
        if not checked:
            self.skipTest("no result in evals/results records what produced it")
        if not drift:
            return
        lines = [f"{len(drift)} file(s) changed after the results that recorded them were made:"]
        for label, entry in sorted(drift.items()):
            results = sorted(set(entry["in"]))
            lines.append(f"  {label}: recorded {', '.join(sorted(entry['recorded']))}, now {entry['now']}; in {len(results)} result file(s): {', '.join(results)}")
        lines.append("Regenerate evals/results and then docs/benchmarks.md (CONTRIBUTING.md says how) before quoting their numbers.")
        message = "\n".join(lines)
        if os.environ.get(STRICT_RESULTS, "").strip().lower() in ("1", "true", "yes", "on"):
            self.fail(message)
        self.skipTest(message + f"\nSet {STRICT_RESULTS}=1 to make this a failure.")


if __name__ == "__main__":
    unittest.main()
