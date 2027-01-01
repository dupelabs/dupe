"""Where an agent works on a task from recordings: the copy of an app, or the app itself. One request per step.

    env = TaskEnv(task, copy=Path("apps/mealie/dupe.py"))   # or TaskEnv(task) for the real app
    text = env.reset()                                        # the goal, what the agent may name, the requests it may send
    text, done = env.step('{"method": "DELETE", "path": "/api/organizers/tags/{tag1x13}"}')
    ...
    text, done = env.step('{"done": true}')                   # env.passed, env.problems say how it went

The agent sees the same text on the copy and on the real app; it is never told which one it is on.
"""

from __future__ import annotations

import functools
import json
from pathlib import Path
from typing import Any

from dupe.app import AppSpec, load_app
from dupe.contracts import Action
from dupe.practice.tasks import Task, changes, verdict

OBS_CHARS = 2_500  # answers are shortened to this, so that a small model's context lasts a whole task
METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}


def driver_for(app: AppSpec, copy: Path | None, id_seed: int = 0) -> Any:
    """The real app, or a copy whose new IDs come from `id_seed` (another seed, other IDs: attempts differ)."""
    if copy is None:
        from dupe.adapters.http_app import HttpAppDriver
        return HttpAppDriver(app)
    return _copy_class(str(copy))(id_seed=id_seed)


@functools.lru_cache(maxsize=8)
def _copy_class(path: str) -> Any:
    from dupe.conform.evaluate import load_replica_class
    return load_replica_class(Path(path))


def endpoints(app: AppSpec) -> str:
    """The requests of the app file, one per line, with the body each one takes."""
    lines = []
    for op in app.operations.values():
        body = f"  body {json.dumps(op.body)}" if op.body else ""
        lines.append(f"- {op.method} {op.path}{body}")
    return "\n".join(lines)


def given(app: AppSpec) -> str:
    """Placeholders that must name something real which no task lists, such as the group everything belongs to: their value
    comes from the app file (dupe init took it from the database)."""
    lines = [f"- {{{k}}} = {v[0]}" for k, v in app.values.items() if v and isinstance(v[0], str) and app.ids.full.match(v[0])]
    return ("\n\nValues to use:\n" + "\n".join(lines)) if lines else ""


def system_prompt(app: AppSpec) -> str:
    return f"""You operate the API of {app.name}. Complete the task you are given by sending HTTP requests, one per reply.

Reply with exactly one JSON object and nothing else:
  {{"method": "PUT", "path": "/some/path/{{x1}}", "body": {{...}}}}
When the task is complete, or you are sure it cannot be completed, reply {{"done": true}}.

Names in braces, such as {{x1}}, stand for things that already exist; the task lists them. Placeholders in the bodies below,
such as {{name}}, are for you to fill in. To name something you create, add "bind" with where its ID is in the answer, e.g.
"bind": {{"new1": "id"}}, and use {{new1}} afterwards.

Requests:
{endpoints(app)}{given(app)}

Actions are permanent. Read every answer: a refused request tells you why."""


def task_prompt(task: Task) -> str:
    known = "\n".join(f"- {{{s}}}: {what}" for s, what in task.known.items()) or "- nothing"
    return f"Task: {task.goal}\n\nYou can name:\n{known}"


def parse(text: str) -> Action | str:
    """An Action, or why the text is not one."""
    try:
        data = json.loads(text)
    except ValueError:
        return "not JSON"
    if not isinstance(data, dict) or str(data.get("method", "")).upper() not in METHODS or not isinstance(data.get("path"), str):
        return 'expected {"method": ..., "path": ...}'
    body = data.get("body")
    if body is not None and not isinstance(body, dict):
        return "body must be a JSON object"
    return Action(method=data["method"].upper(), path=data["path"], body=body, params=data.get("params") or {},
                  bind={k: str(v) for k, v in (data.get("bind") or {}).items()}, label="agent")


class TaskEnv:
    def __init__(self, task: Task, copy: Path | None = None, max_steps: int = 15, obs_chars: int = OBS_CHARS, id_seed: int = 0) -> None:
        self.task, self.copy, self.max_steps, self.obs_chars = task, copy, max_steps, obs_chars
        self.app = load_app(task.app)
        self.driver = driver_for(self.app, copy, id_seed)
        self.start: dict[str, list[dict]] = {}
        self.actions: list[Action] = []  # what the agent sent, to replay elsewhere
        self.steps = 0  # replies so far, sent or not: a model that never sends a request still runs out
        self.passed: bool | None = None
        self.problems: list[str] = []
        self.crashes: list[str] = []  # the copy failed on a request: a mistake in the copy, which the replay will show

    @property
    def backend(self) -> str:
        return "real" if self.copy is None else f"copy:{self.copy.name}"

    def reset(self) -> str:
        self.driver.reset(self.task.seed_id)
        for a in self.task.actions():  # the recorded requests before this one
            self.driver.call(a)
            self.driver.settle(2.0)
        self.start = self.driver.observe().entities
        self.actions, self.steps, self.passed, self.problems, self.crashes = [], 0, None, [], []
        return task_prompt(self.task)

    def step(self, text: str) -> tuple[str, bool]:
        try:
            done = json.loads(text).get("done") is True
        except (ValueError, AttributeError):
            done = False
        if not done:
            self.steps += 1
            action = parse(text)
            if isinstance(action, str):
                answer = f"Not sent: {action}."
            else:
                self.actions.append(action)
                try:
                    r = self.driver.call(action)
                except Exception as err:  # only a copy raises; the agent hears what a broken server would say
                    self.crashes.append(f"{action.method} {action.path}: {type(err).__name__}: {err}")
                    answer = "HTTP 500\nInternal Server Error"
                else:
                    self.driver.settle(2.0)
                    body = json.dumps(r.body, default=str)
                    answer = f"HTTP {r.status}\n{body[: self.obs_chars]}" + (" ..." if len(body) > self.obs_chars else "")
            if self.steps < self.max_steps:
                return answer, False
        self.passed, self.problems = verdict(self.task, changes(self.app, self.start, self.driver.observe().entities, self.task.naming))
        return ("Passed." if self.passed else "Not passed."), True

