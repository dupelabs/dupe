"""Practice and test tasks.

    within (default)  every kind of task is practised; a third of each kind, with other quantities, damage and fees, is kept for
                      the test, and so are all hand-written tasks (written separately from the generator). A company practises the
                      workflows it runs, so this is the question that matters: does practice on a copy carry over to the real app?
    kinds             whole kinds are kept for the test (round 1). A model that learns only from its own successes cannot learn a
                      kind it never once completed, so this split showed no gain.
"""

from __future__ import annotations

import zlib

from dupe.envs.tasks_medusa import get_task, task_ids

TEST_KINDS = ("generated:two_returns", "generated:return_then_ship", "generated:open_return", "generated:early_refund")
SPLITS = ("within", "kinds")


def kind(task_id: str) -> str:
    task = get_task(task_id)
    return next((t for t in task.targets if t.startswith("generated:")), "core")


def _kept(task_id: str, split: str) -> bool:
    if split not in SPLITS:
        raise ValueError(f"split must be one of {', '.join(SPLITS)}")
    k = kind(task_id)
    if k == "core":
        return True
    if split == "kinds":
        return k in TEST_KINDS
    return zlib.crc32(task_id.encode()) % 3 == 0  # stable across runs and machines


def practice_tasks(split: str = "within") -> list[str]:
    return [t for t in task_ids("all") if not _kept(t, split)]


def test_tasks(split: str = "within") -> list[str]:
    return [t for t in task_ids("all") if _kept(t, split)]
