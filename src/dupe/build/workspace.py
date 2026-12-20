"""The folder a writer works in. It holds everything the writer may know and nothing else:

    GUIDE.md           what to write and how it is judged
    observations/      per operation: every different outcome seen on the real app, with its shortest example
    answers/           full answers of the real app, one file per example
    stores/            the starting state and known facts of each store
    runtime.py         the base class the dupe builds on
    dupe.py            the file to write
    check.sh           runs the tests and prints the most important mistakes (only for writers with a shell)

The run folder around it also has private/ (recordings, hidden tests, history), which the writer is not told about.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from dupe.app import load_app
from dupe.build.brief import Briefer
from dupe.build.guide import write_guide
from dupe.build.judge import Test, load_tests
from dupe.symbols import dig
from dupe.traces.canonical import seed_labels


def names(test: Test) -> dict[str, str]:
    """Labels of the canonical form -> the symbol used in requests, e.g. "<r:95421d38>" -> "{o1}"."""
    app = load_app(test.trace.app)
    start = test.trace.start or test.trace.steps[0].before
    labels = seed_labels(start.entities, app.ids.full)
    bindings = json.loads((app.seeds_dir / f"{test.trace.seed_id}.json").read_text())["bindings"]
    return {labels[v]: "{" + k + "}" for k, v in reversed(bindings.items()) if v in labels}


def readable(text: str, test: Test) -> str:
    table = names(test)
    return re.sub(r"<r:[0-9a-f]+(?:\.\d+)?>", lambda m: table.get(m.group(0), m.group(0)), text)


GENERATED_TIME = re.compile(r'"202[5-9]-\d{2}-\d{2}[T ][0-9:.]+(?:Z|[+-]\d{2}:?\d{2})?"')


def shorten(text: str, test: Test) -> str:
    """IDs as their symbol or as prefix_#1, prefix_#2 in order of appearance, and times as <time>: long, and only their identity matters."""
    app = load_app(test.trace.app)
    bindings = json.loads((app.seeds_dir / f"{test.trace.seed_id}.json").read_text())["bindings"]
    known = {v: "{" + k + "}" for k, v in reversed(bindings.items())}
    for s in test.trace.steps:  # what the sequence created
        for symbol, path in s.action.bind.items():
            try:
                known.setdefault(str(dig(s.response.body, path)), "{" + symbol + "}")
            except (KeyError, IndexError, TypeError, ValueError):
                continue
    counts: dict[str, int] = {}

    def name(m: re.Match[str]) -> str:
        v = m.group(0)
        if v not in known:
            prefix = v.rsplit("_", 1)[0] if "_" in v else "id"
            counts[prefix] = counts.get(prefix, 0) + 1
            known[v] = f"{prefix}_#{counts[prefix]}"
        return known[v]

    # only times the app made itself; a chosen date or the year 0001 is information
    return GENERATED_TIME.sub("<time>", app.ids.embedded.sub(name, text))


def _change_text(c: dict[str, Any]) -> str:
    fields = ", ".join(f"{k}: {json.dumps(a)} -> {json.dumps(b)}" if c["kind"] == "changed" else f"{k}: {json.dumps(b if c['kind'] == 'added' else a)}"
                       for k, (a, b) in c["fields"].items())
    return f"{c['kind']} {c['table']} {json.dumps(c['key'])}: {fields}"


def _outcome(test: Test) -> tuple:
    s, fx = test.trace.steps[-1], test.fixture["steps"][-1]
    if s.response.status >= 400:
        return s.response.status, re.sub(r"<[^>]*>", "#", str(fx["error_message"])), bool(fx["changes"])
    shape = tuple(sorted({(c["table"], c["kind"], tuple(sorted(c["fields"])) if c["kind"] == "changed" else ()) for c in fx["changes"]}))
    return s.response.status, "", shape


ENOUGH = 20_000  # characters per request kind before the remaining outcomes are told without their answers


def write_observations(tests: list[Test], folder: Path, per_outcome: int = 2) -> set[str]:
    """Returns the prefixes of fields that only repeat another field (left out of the short answers)."""
    from dupe.build.feedback import request_line, result_line

    obs, answers = folder / "observations", folder / "answers"
    for d in (obs, answers):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
    by_op: dict[str, dict[tuple, list[Test]]] = {}
    briefers: dict[str, Briefer] = {}
    for t in tests:
        if t.trace.seed_id not in briefers:
            app = load_app(t.trace.app)
            briefers[t.trace.seed_id] = Briefer(json.loads((app.seeds_dir / f"{t.trace.seed_id}.facts.json").read_text())["reads"])
    for t in tests:
        if t.trace.steps[-1].response.status == 0:
            continue
        by_op.setdefault(t.trace.steps[-1].action.label, {}).setdefault(_outcome(t), []).append(t)
    for op, outcomes in sorted(by_op.items()):
        lines = [f"# {op}: {len(outcomes)} different outcomes", ""]
        size = 0
        for n, (key, ts) in enumerate(sorted(outcomes.items(), key=lambda kv: (kv[0][0], -len(kv[1]))), 1):
            lines += [f"## {n}. status {key[0]} {key[1]}".rstrip() + f" (seen {len(ts)} times)"]
            ts = sorted(ts, key=lambda t: len(t.trace.steps))
            picked = [ts[0], *[t for t in ts if t.trace.seed_id != ts[0].trace.seed_id][: per_outcome - 1]]
            if size > ENOUGH:  # many outcomes of one request: the rarer ones in short form
                picked = picked[:1]
            for k, t in enumerate(picked, 1):
                steps = t.trace.steps
                text = [f"Example, store {t.trace.seed_id}:"]
                text += [f"{i + 1}. {request_line(s)} -> {result_line(s, t, i)}" for i, s in enumerate(steps)]
                changes = t.fixture["steps"][-1]["changes"]
                text += ["Row changes of the last request:", *(f"  {_change_text(c)}" for c in changes)] if changes else []
                if steps[-1].response.status >= 400:
                    text.append(f"Full answer: {json.dumps(steps[-1].response.body)}")
                else:
                    name = f"{op}_{n}{'ab'[k - 1]}.json"
                    (answers / name).write_text(json.dumps(steps[-1].response.body, indent=1) + "\n", encoding="utf-8")
                    if size > ENOUGH or (k > 1 and n > 2):  # the second store only for the two most common outcomes
                        text.append(f"Complete answer: answers/{name}")
                    else:
                        short = shorten(briefers[t.trace.seed_id].answer(steps[-1].response.body, name), t)
                        text.append(f"Answer (complete in answers/{name}):\n" + "\n".join(f"  {x}" for x in short.splitlines()))
                lines += [readable("\n".join(text), t), ""]
                size += len(lines[-2])
        (obs / f"{op}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return set().union(*(b.twins for b in briefers.values())) if briefers else set()


EMPTY = '''from dupe.replica.runtime import Rejected, Replica, Reply


class Dupe(Replica):
    app_name = "{app}"
    uses_facts = True

    def routes(self):
        return []
'''


def create(run: Path, app_name: str, stores: list[str], train: list[Path], check: list[Path], check_command: str = "") -> None:
    """Write the folder, or write it anew with other recordings; dupe.py and the accepted versions stay.
    `check_command` runs the tests, for a writer with a shell."""
    app = load_app(app_name)
    private, work = run / "private", run / "workspace"
    for folder in (private, work / "stores"):
        folder.mkdir(parents=True, exist_ok=True)
    config = private / "build.json"
    accepted = json.loads(config.read_text())["accepted"] if config.is_file() else 0
    config.write_text(json.dumps({"app": app_name, "stores": stores, "train": [str(p) for p in train],
                                  "check": [str(p) for p in check], "accepted": accepted}, indent=1) + "\n")
    twins = write_observations(load_tests(train, beginnings=True), work)
    write_guide(work / "GUIDE.md", app, stores, twins, len(load_tests(train)), bool(check_command))
    shutil.copy(Path(__file__).resolve().parents[1] / "replica" / "runtime.py", work / "runtime.py")
    for s in stores:
        for part in ("state", "facts"):
            shutil.copy(app.seeds_dir / f"{s}.{part}.json", work / "stores" / f"{s}.{part}.json")
    if not (work / "dupe.py").exists():
        (work / "dupe.py").write_text(EMPTY.format(app=app_name))
    if check_command:
        (work / "check.sh").write_text(f"#!/bin/bash\n# Checks dupe.py against the known recordings.\n{check_command}\n", newline="\n")
