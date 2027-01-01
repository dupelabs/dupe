"""Agents on tasks from recordings, and the check of their runs on the real app.

`run_task` lets an agent work on one task, on a copy or on the real app. `replay` plays the requests of a run made on the
copy on the real app instead, and says whether the copy told the agent the truth: the same answers, the same changes,
the same verdict. Where they disagree, the real app's recording is kept, so that the copy can be repaired from it.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from dupe.app import load_app
from dupe.conform.compare import first_divergence
from dupe.conform.evaluate import app_fixture
from dupe.contracts import Action, Trace
from dupe.practice.env import TaskEnv, driver_for, system_prompt
from dupe.practice.tasks import Task, changes, verdict
from dupe.traces.record import run_sequence

Chat = Callable[[list[dict[str, str]]], str]  # messages -> the model's reply


@dataclass
class Run:
    task: str
    backend: str
    attempt: int = 0  # several attempts at one task differ in the IDs the copy makes and in what the model samples
    passed: bool = False
    steps: int = 0
    seconds: float = 0.0
    actions: list[dict[str, Any]] = field(default_factory=list)  # the requests the agent sent, to replay elsewhere
    problems: list[str] = field(default_factory=list)
    crashes: list[str] = field(default_factory=list)  # requests the copy failed on (a copy, unlike the app, can crash)
    messages: list[dict[str, str]] = field(default_factory=list)  # the whole conversation, for practice data


def run_task(task: Task, chat: Chat, copy: Path | None, max_steps: int = 15, attempt: int = 0) -> Run:
    t0 = time.time()
    env = TaskEnv(task, copy, max_steps, id_seed=attempt)
    run = Run(task.id, env.backend, attempt)
    run.messages = [{"role": "system", "content": system_prompt(env.app)}, {"role": "user", "content": env.reset()}]
    while True:
        reply = chat(run.messages)
        run.messages.append({"role": "assistant", "content": reply})
        text, done = env.step(first_json(reply) or reply)
        if done:
            run.passed, run.problems, run.steps, run.crashes = bool(env.passed), env.problems, env.steps, env.crashes
            run.actions = [a.model_dump(exclude_defaults=True) for a in env.actions]
            run.seconds = round(time.time() - t0, 1)
            return run
        run.messages.append({"role": "user", "content": text})


def first_json(reply: str) -> str | None:
    """The first JSON object in a reply; thinking and code fences around it are left out."""
    from dupe.practice.agent import action_of
    return action_of(reply)


def reference_chat(task: Task) -> Chat:
    """An 'agent' that sends the request the real app was sent, then says it is done: the check of the tasks themselves."""
    ref = {k: v for k, v in task.reference.items() if k not in ("label", "actor")}
    replies = iter([json.dumps(ref), '{"done": true}'])
    return lambda messages: next(replies)


# -- the check on the real app --------------------------------------------------------------------------------------------

@dataclass
class Replay:
    task: str
    passed_on_copy: bool
    passed_on_real: bool
    disagreement: str = ""  # the first request where copy and real app differ: what each did
    step: int | None = None  # its place among the agent's requests


def replay(task: Task, run: Run, copy: Path) -> tuple[Replay, Trace]:
    """Play the run's requests on the real app and on the copy, from the task's start, and compare. Returns the verdict and
    the real app's recording (the task's setup, then the agent's requests)."""
    app = load_app(task.app)
    actions = task.actions() + [Action.model_validate(a) for a in run.actions]
    n = len(task.setup)
    real = run_sequence(driver_for(app, None), system="real", app=app.name, app_version=app.version, seed_id=task.seed_id,
                        sequence_id=f"practice-{task.id}", actions=actions)
    mine = run_sequence(driver_for(app, copy), system="replica", app=app.name, app_version=app.version, seed_id=task.seed_id,
                        sequence_id=f"practice-{task.id}", actions=actions)

    def passed(t: Trace) -> bool:
        start = t.steps[n].before.entities if len(t.steps) > n else (t.steps[-1].after.entities if t.steps else {})
        end = t.steps[-1].after.entities if t.steps else {}
        return verdict(task, changes(app, start, end, task.naming))[0]

    out = Replay(task.id, passed(mine), passed(real))
    div = first_divergence(app_fixture(real), app_fixture(mine))
    if div is not None:
        out.step = div.step - n if div.step >= n else None
        out.disagreement = f"{div.kind} at {actions[div.step].method} {actions[div.step].path}: {div.signature}"
    return out, real


# -- files ----------------------------------------------------------------------------------------------------------------

def append(path: Path, item: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(asdict(item)) + "\n")


def read_runs(path: Path) -> list[Run]:
    return [Run(**json.loads(line)) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] if path.is_file() else []
