"""Which task the film replays, and which trials. Shared by make_film.py and make_writeup.py,
so the film and the text that describes it cannot name different tasks. No dependencies."""

from __future__ import annotations

import statistics


def task_tokens(result: dict, baseline: str, arm: str) -> dict[str, tuple[float, float]]:
    """For each task passed under both setups, the mean tokens it added under the baseline and
    under ``arm`` (means over the passed runs)."""
    cells: dict[tuple[str, str], list[float]] = {}
    for row in result["trials"]:
        if row["ran"] and not row["check_error"] and row["passed"]:
            cells.setdefault((row["task"], row["arm"]), []).append(row["task_context_tokens"])
    return {
        task: (statistics.fmean(cells[(task, baseline)]), statistics.fmean(values))
        for (task, name), values in cells.items()
        if name == arm and (task, baseline) in cells
    }


def pick_task(result: dict, baseline: str, arm: str) -> str:
    """The task whose saving in tokens is closest to the mean saving: a typical one, not the best."""
    savings = {task: base - ours for task, (base, ours) in task_tokens(result, baseline, arm).items()}
    if not savings:
        raise SystemExit(f"no task was passed under both {baseline} and {arm}")
    mean = statistics.fmean(savings.values())
    return min(savings, key=lambda task: (abs(savings[task] - mean), task))


def trial_of(result: dict, task: str, arm: str) -> dict:
    """The first run of a task under a setup."""
    rows = [row for row in result["trials"] if row["task"] == task and row["arm"] == arm and row["ran"]]
    return sorted(rows, key=lambda row: row["rep"])[0]
