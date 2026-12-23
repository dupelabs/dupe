"""DupeBench: how well can a model rebuild an app from recordings alone?

Every model gets the same recordings, the same tools and the same two exams on a store that is not published:

    builds/bench/packs/<app>/       the recordings, made once (known_, hidden_, later_<store>.jsonl and exam1_, exam2_x1.jsonl)
    builds/bench/<name>/<app>/      one model's build, an ordinary `dupe build`

The score of an app is the share of strict tests passed over both exams; a model's score is the mean over all apps. An app that
is not done yet leaves the model without a score, and an app for which no version was accepted counts as 0.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path

from dupe.build.loop import Loop

ROOT = Path("builds") / "bench"
EXAM_STORE = "x1"
PAUSE = 600  # seconds between two tool calls above which the writer was not working


def _stores(pack: Path) -> list[str]:
    return sorted(p.stem.split("_", 1)[1] for p in pack.glob("known_*.jsonl"))


def prepare(name: str, app: str, root: Path = ROOT) -> Path:
    """A build folder with the common recordings in place. One that exists already is left as it is."""
    run, pack = root / name / app, root / "packs" / app
    if (run / "private" / "loop.json").is_file():
        return run
    if not _stores(pack):
        raise FileNotFoundError(f"no recordings in {pack.as_posix()}")
    shutil.copytree(pack, run / "private" / "recordings", dirs_exist_ok=True, ignore=lambda _, names: [n for n in names if not n.endswith(".jsonl")])
    loop = Loop.start(run, app, lambda _: {}, _stores(pack), EXAM_STORE, 750)
    if missing := loop.to_record():
        shutil.rmtree(run)
        raise FileNotFoundError(f"the recordings of {app} are not complete: {missing[0][0].stem} is missing")
    return run


@dataclass
class Entry:
    step: str
    passed: int = 0
    tests: int = 0
    answers_equal: int = 0
    answers: int = 0
    calls: int = 0
    minutes: float = 0.0  # between the tool calls of each task; breaks between tasks, and pauses over 10 minutes (a sleeping laptop), do not count

    @property
    def score(self) -> float | None:
        if self.step == "failed":
            return 0.0
        return self.passed / self.tests if self.step == "done" and self.tests else None


def entry(run: Path) -> Entry:
    private = run / "private"
    state = json.loads((private / "loop.json").read_text(encoding="utf-8"))
    e = Entry(state["step"])
    for r in state["results"]:
        e.passed, e.tests = e.passed + r["tests_passed"], e.tests + r["tests"]
        e.answers_equal, e.answers = e.answers_equal + r["answers_equal"], e.answers + r["answers"]
    log = private / "calls.jsonl"
    at = [json.loads(x)["at"] for x in log.read_text(encoding="utf-8").splitlines()] if log.is_file() else []
    steps = [json.loads(x)["at"] for x in (private / "log.jsonl").read_text(encoding="utf-8").splitlines()] if at else []
    e.calls = len(at)
    for start, end in zip(steps, [*steps[1:], float("inf")]):
        task = [t for t in at if start <= t < end]
        e.minutes += sum(b - a for a, b in zip(task, task[1:]) if b - a <= PAUSE) / 60
    return e


def table(root: Path = ROOT) -> str:
    apps = sorted(p.name for p in (root / "packs").iterdir() if p.is_dir())
    rows = []
    for folder in root.iterdir():
        if folder.name == "packs" or not folder.is_dir():
            continue
        found = {a: entry(folder / a) for a in apps if (folder / a / "private" / "loop.json").is_file()}
        scores = [found[a].score if a in found else None for a in apps]
        total = sum(s for s in scores if s is not None) / len(apps) if all(s is not None for s in scores) else None
        cells = [f"{found[a].passed}/{found[a].tests}" if a in found and found[a].score is not None and found[a].tests
                 else found[a].step if a in found else "-" for a in apps]
        equal, answers = sum(e.answers_equal for e in found.values()), sum(e.answers for e in found.values())
        rows.append((total, f"| {folder.name} | {'-' if total is None else f'{total:.1%}'} | " + " | ".join(cells)
                     + f" | {equal}/{answers} | {sum(e.minutes for e in found.values()):.0f} min |"))
    rows.sort(key=lambda r: (r[0] is None, -(r[0] or 0), r[1]))
    head = ["model", "score", *apps, "full answers equal", "writing time"]
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *(r for _, r in rows)])
