"""Tasks from recordings: made from Mealie's published exam recording, solved on its published copy."""

import json
from pathlib import Path

import pytest

from dupe.practice.env import TaskEnv, parse, system_prompt
from dupe.practice.runs import reference_chat, run_task
from dupe.practice.tasks import Task, make_tasks, verdict

EXAM = Path("apps/mealie/exam.jsonl.gz")
COPY = Path("apps/mealie/dupe.py")


@pytest.fixture(scope="module")
def tasks() -> list[Task]:
    return make_tasks("mealie", [EXAM], per_kind=2)


def test_tasks_come_from_accepted_requests_that_changed_the_app(tasks):
    assert len(tasks) >= 10
    for t in tasks:
        assert t.goal and t.expect, t.id
        assert t.reference["method"] != "GET"
        assert "{" not in t.goal  # the goal names things in words, not by symbol


def test_goals_say_what_changed_not_which_request(tasks):
    goals = " ".join(t.goal for t in tasks)
    assert "/api/" not in goals and "POST" not in goals
    assert any(t.goal.startswith(("Add ", "Delete ", "Change ")) for t in tasks)


def test_every_task_is_solved_by_the_request_the_real_app_was_sent(tasks):
    for t in tasks:
        assert run_task(t, reference_chat(t), COPY).passed, t.id


def test_doing_nothing_does_not_pass(tasks):
    t = tasks[0]
    run = run_task(t, lambda messages: '{"done": true}', COPY)
    assert not run.passed and run.problems and all(p.startswith("missing: ") for p in run.problems)


def test_an_extra_change_does_not_pass(tasks):
    t = tasks[0]
    ok, problems = verdict(t, t.expect + ["added tags [\"#\"] {}"])
    assert not ok and problems == ['extra: added tags ["#"] {}']


def test_the_agent_is_told_the_requests_and_the_values_it_cannot_guess():
    from dupe.app import load_app
    text = system_prompt(load_app("mealie"))
    assert "/api/organizers/tags" in text and "{group_id} = " in text


def test_a_reply_that_is_not_a_request_is_not_sent(tasks):
    assert isinstance(parse('{"method": "FETCH", "path": "/x"}'), str)
    assert parse('{"method": "delete", "path": "/api/x/{a1}"}').method == "DELETE"
    env = TaskEnv(tasks[0], COPY, max_steps=2)
    env.reset()
    text, done = env.step("hello")
    assert text.startswith("Not sent") and not done
    text, done = env.step(json.dumps({"method": "GET", "path": "/api/foods"}))
    assert done and env.passed is False  # out of steps


def test_changing_either_of_two_identical_rows_is_the_same_change():
    from dupe.app import load_app
    from dupe.practice.tasks import changes
    app = load_app("mealie")
    g, a, b = "ad221f38-150f-431c-985a-72604c0e9229", "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
    row = lambda i, name: {"id": i, "group_id": g, "name": name, "slug": "x"}  # noqa: E731
    before = {"tags": [row(a, "x"), row(b, "x")]}
    first = changes(app, before, {"tags": [row(a, "y"), row(b, "x")]})
    second = changes(app, before, {"tags": [row(a, "x"), row(b, "y")]})
    assert first == second and len(first) == 1
