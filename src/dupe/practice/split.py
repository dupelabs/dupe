"""Practice and test tasks. Whole kinds of task are kept for the test, so a model cannot pass it by having seen the same task."""

from __future__ import annotations

from dupe.envs.tasks_medusa import get_task, task_ids

# kinds kept for the test: they need rules the practice tasks also need (returns, refunds, the order of steps), in new combinations
TEST_KINDS = ("generated:two_returns", "generated:return_then_ship", "generated:open_return", "generated:early_refund")


def kind(task_id: str) -> str:
    task = get_task(task_id)
    return next((t for t in task.targets if t.startswith("generated:")), "core")


def practice_tasks() -> list[str]:
    return [t for t in task_ids("generated") if kind(t) not in TEST_KINDS]


def test_tasks() -> list[str]:
    """The kept kinds, and all hand-written tasks (written separately from the generator)."""
    return [t for t in task_ids("all") if kind(t) in (*TEST_KINDS, "core")]
