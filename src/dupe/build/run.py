"""One build: check (what the writer sees) and submit (what decides)."""

from __future__ import annotations

import hashlib
import json
import os
import pickle
import time
from pathlib import Path
from typing import Any

from dupe.app import load_app
from dupe.build.feedback import render
from dupe.build.judge import Test, Verdict, gate, judge, load_tests
from dupe.build.lint import lint
from dupe.conform.evaluate import load_replica_class


class Build:
    def __init__(self, run: Path) -> None:
        self.run, self.private = run, run / "private"
        self.file = run / "workspace" / "dupe.py"
        self.config: dict[str, Any] = json.loads((self.private / "build.json").read_text())
        self.app = load_app(self.config["app"])

    def tests(self, which: str) -> list[Test]:
        files = [Path(p) for p in self.config[which]]
        key = hashlib.sha256(repr([(str(f.resolve()), f.stat().st_mtime_ns, f.stat().st_size) for f in files]).encode()).hexdigest()[:16]
        cache = Path("/tmp") / f"dupe-tests-{key}.pickle"  # named after the recordings: other builds have other tests
        if cache.is_file():
            return pickle.loads(cache.read_bytes())
        tests = load_tests(files)
        new = cache.with_suffix(f".{os.getpid()}")
        new.write_bytes(pickle.dumps(tests))
        new.replace(cache)  # another process may be reading it
        return tests

    def problems(self, file: Path | None = None) -> list[str]:
        return lint((file or self.file).read_text(encoding="utf-8"), self.app, self.config["stores"])

    def verdict(self, which: str, file: Path | None = None) -> Verdict:
        return judge(load_replica_class(file or self.file), self.tests(which))

    def known(self, limit: int = 8) -> tuple[str, bool]:
        """The known tests: (the most important mistakes as text, whether there are none)."""
        bad = self.problems()
        if bad:
            return "dupe.py is not allowed to run yet:\n" + "\n".join(f"- {b}" for b in bad[:20]) + "\n", False
        try:
            v = self.verdict("train")
        except Exception as e:  # the file cannot even be loaded
            return f"dupe.py cannot be loaded: {type(e).__name__}: {e}\n", False
        return render(v, limit), not v.mistakes

    def check(self, limit: int = 8) -> str:
        """For the writer: known tests only."""
        return self.known(limit)[0]

    @property
    def best(self) -> Path | None:
        n = self.config["accepted"]
        return self.private / f"accepted_{n}.py" if n else None

    def decide(self) -> dict[str, Any]:
        """Whether the current file may become the next accepted version. Runs it, writes nothing and reveals no hidden test."""
        bad = self.problems()
        if bad:
            return {"accepted": False, "reasons": bad}
        t0 = time.time()
        try:
            new, hidden = self.verdict("train"), self.verdict("check")
        except Exception as e:  # the file cannot even be loaded
            return {"accepted": False, "reasons": [f"dupe.py cannot be loaded: {type(e).__name__}: {e}"]}
        old = self.verdict("train", self.best) if self.best else None
        hidden_old = self.verdict("check", self.best) if self.best else None
        reasons = gate(new, old, hidden, hidden_old, self.verdict("train"))
        return {"accepted": not reasons, "reasons": reasons, "known": new.counts(), "hidden": hidden.counts(),
                "hidden_rate": round(hidden.rate, 4), "known_rate": round(new.rate, 4), "seconds": round(time.time() - t0)}

    def record(self, result: dict[str, Any], source: bytes) -> dict[str, Any]:
        """Keep the decision in the history and, if it was accepted, the file it was about."""
        if result["accepted"]:
            self.config["accepted"] += 1
            (self.private / f"accepted_{self.config['accepted']}.py").write_bytes(source)
            (self.private / "build.json").write_text(json.dumps(self.config, indent=1) + "\n")
        with (self.private / "history.jsonl").open("a") as f:
            f.write(json.dumps(result) + "\n")
        return result

    def decisions(self) -> int:
        """How many hand-ins were judged so far."""
        history = self.private / "history.jsonl"
        return len(history.read_text().splitlines()) if history.is_file() else 0

    def last_decision(self) -> dict[str, Any]:
        return json.loads((self.private / "history.jsonl").read_text().splitlines()[-1])

    def submit(self) -> dict[str, Any]:
        """Decide and record in this process."""
        return self.record(self.decide(), self.file.read_bytes())
