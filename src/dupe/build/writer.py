"""A Claude or Gemini model as the writer, called through its API with the tools of tools.py.

Its code never runs in this process: tests go to the judge (see sandbox.py). The conversation is saved after every turn, so a
stopped run can go on.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from dupe.build.instructions import FIRST, RULES
from dupe.build.models import PRICES, Busy, Result, Turn, make_model
from dupe.build.tools import TOOLS, Folder, ToolError


@dataclass
class Spent:
    """Tokens used and an estimate of what they cost."""
    requests: int = 0
    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0
    dollars: float = 0.0

    def add(self, turn: Turn) -> None:
        p, u = PRICES.get(turn.model) or max(PRICES.values(), key=lambda p: p.output), turn.usage  # unknown: count it as the most expensive
        self.requests += 1
        self.input += u.input
        self.output += u.output
        self.cache_read += u.cache_read
        self.cache_write += u.cache_write
        self.dollars += (u.input * p.input + u.output * p.output + u.cache_read * p.cache_read + u.cache_write * p.cache_write) / 1e6

    def __str__(self) -> str:
        return (f"about ${self.dollars:.2f} at list prices in {self.requests} requests ({self.input + self.cache_write:,} new input tokens, "
                f"{self.cache_read:,} from cache, {self.output:,} output)")


@dataclass
class Outcome:
    reason: str  # finished, budget, turns, busy
    report: str = ""
    spent: Spent = field(default_factory=Spent)


class Writer:
    def __init__(self, folder: Folder, session: Path, max_dollars: float, model: str, client: Any = None, max_turns: int = 120,
                 log: Callable[[str], None] = lambda s: None) -> None:
        self.model = make_model(model, RULES, TOOLS, client, log)
        self.folder, self.session, self.max_dollars, self.max_turns, self.log = folder, session, max_dollars, max_turns, log
        self.history: list[dict[str, Any]] = []
        self.report: str | None = None  # the model's last words, if it was done
        self.spent = Spent()
        self.rounds = 0  # tasks given so far
        if session.is_file():
            saved = json.loads(session.read_text(encoding="utf-8"))
            if saved["model"] != model:
                raise ValueError(f"this run was started with {saved['model']}; go on with that model")
            self.history, self.report, self.rounds, self.spent = saved["history"], saved["report"], saved["rounds"], Spent(**saved["spent"])

    def _save(self) -> None:
        self.session.parent.mkdir(parents=True, exist_ok=True)
        new = self.session.with_suffix(".new")
        new.write_text(json.dumps({"model": self.model.model, "rounds": self.rounds, "spent": asdict(self.spent), "report": self.report,
                                   "history": self.history}), encoding="utf-8")
        new.replace(self.session)

    def _use_tools(self, turn: Turn) -> list[Result]:
        results = []
        for c in turn.calls:
            try:
                if turn.cut:
                    raise ToolError("your reply was cut off at the length limit, so nothing was done; use smaller steps")
                r = Result(c, self.folder.use(c.name, c.input) or "(empty)")
            except ToolError as e:
                r = Result(c, str(e), failed=True)
            about = c.input.get("path", "") if isinstance(c.input, dict) else ""
            self.log(f"  {c.name} {about}".rstrip() + (f": {r.text.splitlines()[0][:150]}" if r.failed or c.name == "run_tests" else ""))
            results.append(r)
        return results

    def run(self, instruction: str | None = None) -> Outcome:
        """Work until the model is done or the limit is reached. `instruction` starts another round of the same conversation."""
        if self.report is not None and not instruction:
            return Outcome("finished", self.report, self.spent)  # nothing was left to do
        if instruction or not self.history:
            self.history += self.model.user(instruction or FIRST)
            self.report = None
            self.rounds += 1
            self._save()
        start, warned = self.spent.dollars, False
        for _ in range(self.max_turns):
            if self.spent.dollars - start >= self.max_dollars:
                return Outcome("budget", "", self.spent)
            try:
                turn = self.model.ask(self.history)
            except Busy as e:
                return Outcome("busy", str(e), self.spent)
            self.spent.add(turn)
            self.history += turn.items
            if turn.calls:
                note = ""
                results = self._use_tools(turn)
                if not warned and self.spent.dollars - start >= 0.8 * self.max_dollars:
                    warned, note = True, ("Most of the budget for this round is used. Leave dupe.py in its best working state now, run the tests once more "
                                          "if you changed it, and then stop with your report.")
                self.history += self.model.results(results, note)
            elif turn.cut:
                self.history += self.model.user("Your reply was cut off. Go on with the next step, in smaller pieces.")
            else:
                self.report = turn.text
                self._save()
                return Outcome("finished", turn.text, self.spent)
            self._save()
        return Outcome("turns", "", self.spent)
