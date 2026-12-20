"""Run AI-written dupes where they can do no harm.

The `judge` container has no network, no keys and a read-only project. It shares one small folder with the container that
talks to the model: a request file goes in, an answer file comes out. Every request runs in a process of its own with a time
limit, so a dupe that never ends only fails its tests.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any

EXCHANGE = "DUPE_EXCHANGE"
TIME_LIMIT = 600
ACTIONS = ("check", "decide", "exam")


class SandboxError(RuntimeError):
    pass


def perform(run: Path, action: str) -> dict[str, Any]:
    """check: the known tests, for the writer. decide: whether this version is accepted. exam: the accepted version on every recording of the exam store."""
    from dupe.build.run import Build

    b = Build(run)
    if action == "check":
        text, clean = b.known()
        return {"text": text, "clean": clean}
    if action == "decide":
        return b.decide()
    from dupe.build.exam import examine
    from dupe.build.loop import Loop

    assert b.best is not None
    return {"results": [asdict(examine(b.best, e)) for e in Loop(run, lambda _: {}).exams()]}


def run_apart(run: Path, action: str, time_limit: int = TIME_LIMIT) -> dict[str, Any]:
    """`perform` in a process of its own, without this process's keys."""
    keep = {k: v for k, v in os.environ.items() if not any(w in k.upper() for w in ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL"))}
    code = "import json, sys; from pathlib import Path; from dupe.build.sandbox import perform; json.dump(perform(Path(sys.argv[1]), sys.argv[2]), sys.stdout)"
    try:
        p = subprocess.run([sys.executable, "-c", code, str(run), action], capture_output=True, text=True, timeout=time_limit, env=keep)
    except subprocess.TimeoutExpired:
        why = f"the tests did not finish within {time_limit} seconds; probably a loop in dupe.py never ends"
        if action == "exam":
            raise SandboxError(why) from None
        return {"text": why + "\n", "clean": False} if action == "check" else {"accepted": False, "reasons": [why]}
    if p.returncode:
        raise SandboxError(p.stderr.strip()[-2000:] or "the tests could not be run")
    return json.loads(p.stdout)


def _put(path: Path, value: dict[str, Any]) -> None:
    new = path.with_suffix(".new")
    new.write_text(json.dumps(value), encoding="utf-8")
    new.replace(path)


def serve(folder: Path, once: bool = False) -> None:
    """The judge container's loop."""
    folder.mkdir(parents=True, exist_ok=True)
    while True:
        (folder / "alive").touch()
        for f in sorted(folder.glob("*.request")):
            try:
                r = json.loads(f.read_text(encoding="utf-8"))
                if r["action"] not in ACTIONS:
                    raise ValueError(f"unknown action {r['action']}")
                answer = {"ok": run_apart(Path(r["run"]), r["action"])}
            except Exception as e:
                answer = {"error": f"{type(e).__name__}: {e}"}
            f.unlink(missing_ok=True)
            _put(f.with_suffix(".answer"), answer)
        if once:
            return
        time.sleep(0.2)


def ask(run: Path, action: str, unsafe: bool = False) -> dict[str, Any]:
    """Have the judge container do it; `unsafe` runs it on this machine instead."""
    if unsafe:
        return run_apart(run, action)
    folder = Path(os.environ[EXCHANGE]) if os.environ.get(EXCHANGE) else None
    if folder is None:
        raise SandboxError("there is no judge container to run AI-written code in; start this command with "
                           "`docker compose -f docker-compose.dev.yml run --rm dupe ...`")
    request = folder / f"{uuid.uuid4().hex}.request"
    _put(request, {"run": run.as_posix(), "action": action})
    answer, t0 = request.with_suffix(".answer"), time.monotonic()
    while not answer.is_file():
        waited = time.monotonic() - t0
        if waited > 60 and request.is_file() and not ((folder / "alive").is_file() and time.time() - (folder / "alive").stat().st_mtime < TIME_LIMIT + 60):
            request.unlink(missing_ok=True)
            raise SandboxError("the judge container does not answer")
        if waited > 2 * TIME_LIMIT + 120:
            raise SandboxError("the judge container took too long")
        time.sleep(0.2)
    got = json.loads(answer.read_text(encoding="utf-8"))
    answer.unlink(missing_ok=True)
    if "error" in got:
        raise SandboxError(got["error"])
    return got["ok"]
