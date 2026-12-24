"""An agent for practice and tests: a model behind an OpenAI-compatible server (vLLM, llama.cpp, any provider) acts on the
task environment, one request per turn. The model is told the endpoints, never whether it is on a dupe or on the real app.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from dupe.envs.gym_env import DupeEnv

Chat = Callable[[list[dict[str, str]]], str]  # messages -> the model's reply

SYSTEM = """You operate an online store's admin API. Complete the task you are given by sending HTTP requests, one per reply.

Reply with exactly one JSON object and nothing else:
  {"method": "POST", "path": "/admin/payments/{p1}/capture", "body": {}}
When the task is complete, or you are sure it cannot be completed, reply {"done": true}.

Names like {o1}, {li1}, {p1}, {loc1} are filled in for you: an order, its line item, its payment, the stock location (2 is the second
order). To name something you create, add "bind", e.g. {"method": "POST", "path": "/admin/returns", "body": {...}, "bind": {"r1": "return.id"}},
and use {r1} afterwards.

Endpoints:
- GET /admin/orders, /admin/orders/{o1}, /admin/orders/{o1}/preview, /admin/payments/{p1}, /admin/returns, /admin/returns/{r1}
- POST /admin/payments/{p1}/capture  body {}
- POST /admin/payments/{p1}/refund  body {"amount": 10}
- POST /admin/orders/{o1}/fulfillments  body {"items": [{"id": "{li1}", "quantity": 1}]}   (ship)
- POST /admin/orders/{o1}/cancel  body {}
- POST /admin/returns  body {"order_id": "{o1}", "location_id": "{loc1}"}
- POST /admin/returns/{r1}/request-items  body {"items": [{"id": "{li1}", "quantity": 1}]}
- POST /admin/returns/{r1}/request  body {}   (confirm the return request)
- POST /admin/returns/{r1}/receive  body {}   (start receiving)
- POST /admin/returns/{r1}/receive-items, or /dismiss-items for damaged units  body {"items": [{"id": "{li1}", "quantity": 1}]}
- POST /admin/returns/{r1}/receive/confirm  body {}

Actions are permanent. Read every answer: a refused request tells you why."""

OBS_CHARS = 2_500  # answers are shortened to this, so that a small model's context lasts a whole task
COPIES = {  # where an agent can practise; "real" is the app itself
    "dupe": Path("apps/medusa/dupe_codex.py"),  # written by an AI from recordings (Codex, GPT-6.3 Astra)
    "dupe_more": Path("apps/medusa/dupe_codex_more.py"),  # the same, repaired after practice found a gap (capture with an amount)
    "handwritten": Path("src/dupe/replica/medusa_replica.py"),  # our first copy, written by hand: wrong on 14 of 176 tasks
}


def make_env(task: str, backend: str, max_steps: int = 20) -> DupeEnv:
    if backend == "real":
        return DupeEnv(task, backend="real", max_steps=max_steps, obs_chars=OBS_CHARS)
    return DupeEnv(task, backend="replica", replica=COPIES[backend], max_steps=max_steps, obs_chars=OBS_CHARS)


@dataclass
class Episode:
    task: str
    backend: str
    seed: int
    reward: float = 0.0
    steps: int = 0
    finished: bool = False  # the model said it was done (instead of running out of steps)
    bad_replies: int = 0  # replies that were not one JSON action
    seconds: float = 0.0
    messages: list[dict[str, str]] = field(default_factory=list)  # the whole conversation, for practice data


DONE = re.compile(r'"done"\s*:\s*true', re.I)


def action_of(reply: str) -> str | None:
    """The first JSON object in the reply, as text; thinking and code fences around it are ignored. A reply that is not valid
    JSON but plainly says done, such as {"method": "done": true} (a habit of practised models), counts as done: the same rule
    for every model."""
    text = re.sub(r"<think>.*?</think>", "", reply, flags=re.S)
    found = _first_object(text)
    if found is None and DONE.search(text):
        return '{"done": true}'
    return found


def _first_object(text: str) -> str | None:
    start = text.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(text)):
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            if depth == 0:
                try:
                    json.loads(text[start: i + 1])
                    return text[start: i + 1]
                except ValueError:
                    break
        start = text.find("{", start + 1)
    return None


def run_episode(env: DupeEnv, chat: Chat, seed: int = 0) -> Episode:
    t0 = time.time()
    obs, info = env.reset(seed=seed)
    ep = Episode(info["task_id"], info["backend"], seed)
    ep.messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": obs}]
    while True:
        reply = chat(ep.messages)
        ep.messages.append({"role": "assistant", "content": reply})
        action = action_of(reply)
        if action is None:
            ep.bad_replies += 1
            action = '{"invalid": "the reply held no JSON action"}'  # counts as a step, so a model cannot loop forever
        ep.finished = json.loads(action).get("done") is True
        obs, reward, terminated, truncated, _ = env.step(action)
        ep.steps += 1
        if terminated or truncated:
            ep.reward, ep.seconds = reward, round(time.time() - t0, 1)
            return ep
        ep.messages.append({"role": "user", "content": obs})


def openai_chat(base_url: str, model: str, api_key: str = "none", temperature: float = 0.7, max_tokens: int = 1024,
                extra: dict[str, Any] | None = None, timeout: float = 300) -> Chat:
    """A Chat for any OpenAI-compatible server. `extra` goes into the request as it is (e.g. chat_template_kwargs)."""
    import httpx

    client = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout, headers={"Authorization": f"Bearer {api_key}"})

    def chat(messages: list[dict[str, str]]) -> str:
        for wait in (1, 5, 20, 0):
            try:
                r = client.post("/chat/completions", json={"model": model, "messages": messages, "temperature": temperature,
                                                           "max_tokens": max_tokens, **(extra or {})})
                r.raise_for_status()
                return r.json()["choices"][0]["message"]["content"] or ""
            except (httpx.HTTPError, KeyError, ValueError):
                if not wait:
                    raise
                time.sleep(wait)
        raise AssertionError("unreachable")

    return chat


def to_json(ep: Episode) -> str:
    return json.dumps(asdict(ep))
