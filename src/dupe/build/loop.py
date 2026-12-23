"""`dupe build`: from a running app to an examined dupe.

    record   the real app, everything at once, so that it is needed only here
    write    a model or a coding agent writes dupe.py from the first recordings
    judge    known and hidden tests decide whether the version is accepted; if not, the writer hears why and tries again
    repair   recordings kept back so far show what is still wrong: write and judge once more
    exam     the accepted dupe answers two recordings of a store that no writer has seen; one alone can miss a wrong rule

Where a build stands is kept in <run>/private/loop.json after every step, so a stopped build goes on where it was.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from dupe.app import AppSpec, load_app
from dupe.build import instructions
from dupe.build.run import Build
from dupe.build.workspace import EMPTY, create

ROUNDS = 2  # the first version, and one repair with recordings that were kept back
ATTEMPTS = 3  # hand-ins per round
FINISHED = 0.95  # share of the known tests below which an accepted version is sent back to be finished (some writers stop far too early)
EXAM_REQUESTS = 400
EXAMS = {"exam1": 4, "exam2": 5}  # recording -> the recorder's random seed
# what is recorded per store: (share of the requests, the recorder's random seed)
KINDS = {"known": (1.0, 1), "hidden": (0.3, 2), "later": (0.5, 3)}
PRIVATE = "x"  # stores with such names are DupeBench's exams: used only when asked for by name
HERE = {"localhost", "127.0.0.1", "::1", "host.docker.internal"}

Judge = Callable[[str], dict[str, Any]]  # see sandbox.ask


class BuildError(RuntimeError):
    """Told to the user as it is."""


@dataclass
class State:
    app: str
    learn: list[str]
    exam: str
    requests: int
    step: str = "record"  # record, write, exam, done, failed
    round: int = 1
    attempt: int = 1
    tasks: list[str] = field(default_factory=list)  # what the writer was told, the last one being its task now
    results: list[dict[str, Any]] = field(default_factory=list)  # one per exam
    kept: int = 0  # the last round in which a version was accepted
    decisions: int = -1  # how many hand-ins had been judged when the writer got its task now; -1: a build from before this was kept


def stores_of(app: AppSpec) -> list[str]:
    """The stores that are ready to use, s2 before s10."""
    found = [p.stem for p in app.seeds_dir.glob("*.json") if "." not in p.stem
             and all((app.seeds_dir / f"{p.stem}.{part}.json").is_file() for part in ("state", "facts"))]
    return sorted(found, key=lambda s: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", s)])


def check_local(app: AppSpec) -> None:
    """Recording replaces the app's database again and again: only ever do that to a test copy."""
    for what in (app.setting("URL", app.http["base_url"]), app.setting("PG", app.database["admin_dsn"])):
        host = urlsplit(what).hostname
        if host not in HERE:
            raise BuildError(f"{app.name} is at {host}, not on this machine. Recording wipes its database again and again. "
                             "If it is a test copy that may be wiped, say so with --wipe-remote.")


class Loop:
    def __init__(self, run: Path, judge: Judge, log: Callable[[str], None] = lambda s: None) -> None:
        self.run, self.private, self.judge, self.log = run, run / "private", judge, log
        self.file = self.private / "loop.json"
        if not self.file.is_file():
            raise BuildError(f"there is no build in {run}")
        self.state = State(**json.loads(self.file.read_text(encoding="utf-8")))
        self.app = load_app(self.state.app)

    @classmethod
    def start(cls, run: Path, app_name: str, judge: Judge, learn: list[str], exam: str, requests: int, log: Callable[[str], None] = lambda s: None) -> Loop:
        """Begin a build, or go on with the one in `run`."""
        file = run / "private" / "loop.json"
        if file.is_file():
            loop = cls(run, judge, log)
            s = loop.state
            if s.app != app_name or (learn and learn != s.learn) or (exam and exam != s.exam):
                raise BuildError(f"{run} holds a build of {s.app} that learns from {', '.join(s.learn)}, with {s.exam} as its exam. "
                                 "Use another folder (--run) for a different build.")
            return loop
        ready = stores_of(load_app(app_name))
        usual = [s for s in ready if not s.startswith(PRIVATE)]
        exam = exam or next((s for s in reversed(usual) if s not in learn), "")
        learn = learn or [s for s in usual if s != exam]
        missing = [s for s in (*learn, exam) if s not in ready]
        if missing and missing != [""]:
            raise BuildError(f"store {missing[0]} is not ready; build it with `dupe seed-build {app_name} {missing[0]}`")
        if len(learn) < 2 or not exam:
            raise BuildError(f"{app_name} has the stores {', '.join(ready) or 'none'}. At least three are needed: two to learn from, and one that "
                             "no writer sees, for the exam.")
        if exam in learn:
            raise BuildError(f"{exam} cannot be the exam and something to learn from")
        file.parent.mkdir(parents=True, exist_ok=True)
        cls._write(file, State(app_name, learn, exam, requests))
        return cls(run, judge, log)

    @staticmethod
    def _write(file: Path, state: State) -> None:
        new = file.with_suffix(".new")
        new.write_text(json.dumps(asdict(state), indent=1) + "\n", encoding="utf-8")
        new.replace(file)

    def _go(self, step: str, **note: Any) -> None:
        """Move to a step, keep where we are, and add a line to the build's log."""
        self.state.step = step
        self._write(self.file, self.state)
        with (self.private / "log.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at": round(time.time()), "step": step, "round": self.state.round, "attempt": self.state.attempt, **note}) + "\n")

    # -- record ------------------------------------------------------------------
    def recording(self, kind: str, store: str) -> Path:
        return self.private / "recordings" / f"{kind}_{store}.jsonl"

    def _recordings(self, *kinds: str) -> list[Path]:
        return [self.recording(k, s) for k in kinds for s in self.state.learn]

    def exams(self) -> list[Path]:
        return [self.recording(e, self.state.exam) for e in EXAMS]

    def to_record(self) -> list[tuple[Path, str, int, int]]:
        """(file, store, requests, random seed) of every recording that is still missing."""
        wanted = [(self.recording(k, s), s, round(self.state.requests * share), rng) for k, (share, rng) in KINDS.items() for s in self.state.learn]
        wanted += [(file, self.state.exam, EXAM_REQUESTS, rng) for file, rng in zip(self.exams(), EXAMS.values())]
        return [w for w in wanted if not w[0].is_file()]

    def record(self, record: Callable[[str, int, int, Path], Any]) -> None:
        """`record(store, requests, random seed, file)` plays requests on the real app."""
        for file, store, requests, rng in self.to_record():
            file.parent.mkdir(parents=True, exist_ok=True)
            part = file.with_suffix(".part")
            part.unlink(missing_ok=True)  # a recording that was stopped in the middle
            self.log(f"recording {requests} requests on store {store} ({file.stem})")
            record(store, requests, rng, part)
            part.replace(file)
        self._prepare()
        self._task(instructions.FIRST)

    # -- write and judge ------------------------------------------------------------
    def _prepare(self) -> None:
        """The writer's folder for this round."""
        known = ("known",) if self.state.round == 1 else ("known", "later")
        create(self.run, self.state.app, self.state.learn, self._recordings(*known), self._recordings("hidden"))

    def _task(self, task: str) -> None:
        self.state.tasks.append(task)
        self.state.decisions = Build(self.run).decisions()
        self.prompt.write_text(instructions.for_agent(task), encoding="utf-8")
        self._go("write")

    @property
    def prompt(self) -> Path:
        return self.run / "prompt.md"

    def hand_in(self, **note: Any) -> None:
        """The writer is done with its task: judge dupe.py and decide what comes next."""
        s, b = self.state, Build(self.run)
        judged = b.decisions() > s.decisions if s.decisions >= 0 else b.config["accepted"] >= s.round
        if not judged:  # else it was, and the build stopped right after
            source = b.file.read_bytes()
            empty = source.decode("utf-8", "replace").split() == EMPTY.format(app=s.app).split()
            b.record({"accepted": False, "reasons": ["nothing was written: dupe.py is still the empty starter file"]} if empty else self.judge("decide"), source)
        verdict = b.last_decision()
        self._go("write", verdict=verdict, **note)
        if not verdict["accepted"]:
            self.log("not accepted: " + "; ".join(verdict["reasons"]))
            if s.attempt < ATTEMPTS:
                s.attempt += 1
                return self._task(instructions.refused(verdict["reasons"]))
            if s.kept == s.round:  # sent back to finish, and did not get further: the kept version goes on
                return self._next_round()
            return self._go("exam" if b.best else "failed")
        s.kept = s.round
        known, hidden = verdict["known"], verdict["hidden"]
        self.log(f"accepted: {known['passed']} of {known['tests']} known tests, {hidden['passed']} of {hidden['tests']} hidden tests")
        if known["passed"] < FINISHED * known["tests"] and s.attempt < ATTEMPTS:
            s.attempt += 1
            return self._task(instructions.unfinished(known["passed"], known["tests"]))
        self._next_round()

    def _next_round(self) -> None:
        s = self.state
        if s.round == ROUNDS:
            return self._go("exam")
        s.round, s.attempt = s.round + 1, 1
        self._prepare()
        if self.judge("check")["clean"]:
            self.log("the recordings kept back show no mistake, so no repair is needed")
            return self._go("exam")
        self._task(instructions.MORE)

    # -- exam ---------------------------------------------------------------------------
    def examine(self) -> None:
        best = Build(self.run).best
        assert best is not None
        self.state.results = self.judge("exam")["results"]
        shutil.copy(best, self.run / "dupe.py")
        self._go("done", results=self.state.results)
