"""The models that can write a dupe, behind one small interface: send a history, get back text and tool calls.

A history is a list of plain items in the provider's own form. It is only ever appended to: both providers cache the part that
did not change, and both need the model's own steps back exactly as they were.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

MAX_TOKENS = 64_000


@dataclass
class Price:
    """Dollars per million tokens."""
    input: float
    output: float
    cache_read: float
    cache_write: float


PRICES = {  # list prices: Claude as of November 2026, Gemini read on 20 December 2026 (its cache writes cost 1.25x from 12 January 2027)
    "claude-opus-5-5": Price(4.0, 20.0, 0.2, 5.0), "claude-sonnet-5-5": Price(2.0, 10.0, 0.1, 2.5), "claude-fable-5-2": Price(8.0, 40.0, 0.2, 10.0),
    "claude-opus-4-8": Price(5.0, 25.0, 0.5, 6.25),  # may take over when a request is declined
    "gemini-4-carbon": Price(4.0, 20.0, 0.2, 5.0), "gemini-4-hydrogen": Price(1.5, 7.5, 0.075, 1.875)}


@dataclass
class Call:
    id: str
    name: str
    input: Any


@dataclass
class Result:
    call: Call
    text: str
    failed: bool = False


@dataclass
class Usage:
    input: int = 0  # neither read from nor written to the cache
    output: int = 0  # with thinking
    cache_read: int = 0
    cache_write: int = 0


@dataclass
class Turn:
    items: list[dict[str, Any]]  # to append to the history
    calls: list[Call]
    text: str
    cut: bool  # stopped at the length limit
    usage: Usage = field(default_factory=Usage)
    model: str = ""


class Declined(RuntimeError):
    pass


class Busy(RuntimeError):
    """The provider has no room for us now. The run can go on later."""


WAITS = (60, 300, 600)  # seconds; few, because refused calls count too (Gemini 4 Hydrogen: 20 a day on the free tier)
LONGEST_WAIT = 600  # a limit that lasts longer, such as a daily one, ends the run


def patiently(call: Callable[[], Any], log: Callable[[str], None], sleep: Callable[[float], None] = time.sleep) -> Any:
    """Repeat a call that failed because of overload or a limit per minute. SDKs obey waits of many hours without a word; we do not."""
    for wait in (*WAITS, None):
        try:
            return call()
        except Exception as e:
            status = getattr(e, "status_code", None)
            if status not in (429, 500, 502, 503, 504, 529):
                raise
            try:
                asked = float(e.response.headers.get("retry-after") or 0)  # type: ignore[attr-defined]
            except (AttributeError, ValueError):
                asked = 0.0
            why = "limit reached" if status == 429 else "overloaded"
            if wait is None or asked > LONGEST_WAIT:
                raise Busy(f"{why} ({status}): {str(e)[:300]}") from e
            log(f"  {why} ({status}); trying again in {max(wait, asked):.0f}s")
            sleep(max(wait, asked))
    raise AssertionError


class Claude:
    def __init__(self, model: str, system: str, tools: list[dict[str, Any]], client: Any = None) -> None:
        if client is None:
            import anthropic

            client = anthropic.Anthropic()
        self.client, self.model = client, model
        self.system = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
        self.tools = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"], "eager_input_streaming": True} for t in tools]

    def user(self, text: str) -> list[dict[str, Any]]:
        return [{"role": "user", "content": text}]

    def results(self, results: list[Result], note: str = "") -> list[dict[str, Any]]:
        content: list[dict[str, Any]] = [{"type": "tool_result", "tool_use_id": r.call.id, "content": r.text, **({"is_error": True} if r.failed else {})}
                                         for r in results]
        return [{"role": "user", "content": content + ([{"type": "text", "text": note}] if note else [])}]

    def ask(self, history: list[dict[str, Any]]) -> Turn:
        for attempt in range(3):
            try:
                with self.client.beta.messages.stream(
                    model=self.model, max_tokens=MAX_TOKENS, tools=self.tools, system=self.system, cache_control={"type": "ephemeral"},
                    thinking={"type": "adaptive"}, output_config={"effort": "high"}, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                    messages=history,
                ) as stream:
                    m = stream.get_final_message()
                break
            except ValueError:  # a tool input that is not JSON at all; there is no call to answer, so ask again
                if attempt == 2:
                    raise
        if m.stop_reason == "refusal":
            raise Declined(f"the model declined to go on: {m.stop_details}")
        content, u = m.to_dict()["content"], m.usage
        return Turn([{"role": "assistant", "content": content}], [Call(b["id"], b["name"], b["input"]) for b in content if b["type"] == "tool_use"],
                    "\n".join(b["text"] for b in content if b["type"] == "text").strip(), m.stop_reason == "max_tokens",
                    Usage(u.input_tokens, u.output_tokens, u.cache_read_input_tokens or 0, u.cache_creation_input_tokens or 0), m.model)


class Gemini:
    def __init__(self, model: str, system: str, tools: list[dict[str, Any]], client: Any = None, log: Callable[[str], None] = lambda s: None) -> None:
        if client is None:
            from google import genai
            from google.genai import types

            client = genai.Client(http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1)))  # see patiently
        self.client, self.model, self.system, self.log = client, model, system, log
        self.tools = [{"type": "function", "name": t["name"], "description": t["description"], "parameters": t["parameters"]} for t in tools]

    def user(self, text: str) -> list[dict[str, Any]]:
        return [{"type": "user_input", "content": [{"type": "text", "text": text}]}]

    def results(self, results: list[Result], note: str = "") -> list[dict[str, Any]]:
        out = [{"type": "function_result", "call_id": r.call.id, "name": r.call.name, "result": [{"type": "text", "text": r.text}],
                **({"is_error": True} if r.failed else {})} for r in results]
        return out + (self.user(note) if note else [])

    def ask(self, history: list[dict[str, Any]]) -> Turn:
        # store=False: the conversation is not kept on the server, so every request carries it
        i = patiently(lambda: self.client.interactions.create(
            model=self.model, system_instruction=self.system, tools=self.tools, input=history, store=False,
            generation_config={"thinking_level": "high", "max_output_tokens": MAX_TOKENS}, timeout=900), self.log)
        steps = [s.model_dump(mode="json", exclude_none=True) for s in i.steps or [] if s.type != "user_input"]
        if str(i.status) not in ("completed", "requires_action", "incomplete", "requires_continuation") or not steps:
            raise Declined(f"the model gave no answer (status {i.status}, errors {i.errors})")
        u = i.usage
        cached, thought = (u.total_cached_tokens or 0, u.total_thought_tokens or 0) if u else (0, 0)
        usage = Usage((u.total_input_tokens or 0) - cached, (u.total_output_tokens or 0) + thought, cached) if u else Usage()
        return Turn(steps, [Call(s["id"], s["name"], s["arguments"]) for s in steps if s["type"] == "function_call"],
                    "\n".join(c.get("text", "") for s in steps if s["type"] == "model_output" for c in s.get("content", [])).strip(),
                    str(i.status) in ("incomplete", "requires_continuation"), usage, self.model)


def make_model(name: str, system: str, tools: list[dict[str, Any]], client: Any = None, log: Callable[[str], None] = lambda s: None) -> Claude | Gemini:
    if name not in PRICES:
        raise ValueError(f"no price known for {name}, so its cost cannot be limited; use one of {', '.join(PRICES)}")
    return Gemini(name, system, tools, client, log) if name.startswith("gemini") else Claude(name, system, tools, client)
