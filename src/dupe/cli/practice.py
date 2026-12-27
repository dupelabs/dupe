"""Practice on your own app: tasks from its recordings, an agent on its copy, and the check of the runs on the real app."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

import typer

from dupe.cli.root import app

PANEL = "Practice: agents on a dupe"


def _folder(name: str) -> Path:
    return Path("builds") / name


def _tasks_file(name: str, part: str) -> Path:
    """The tasks made here by `dupe tasks`, else the published ones (apps/<app>/practice/), so a fresh clone can practise."""
    made = _folder(name) / "practice" / f"tasks-{part}.jsonl"
    return made if made.is_file() else Path("apps") / name / "practice" / f"tasks-{part}.jsonl"


@app.command("tasks", rich_help_panel=PANEL)
def tasks(name: str, per_kind: int = typer.Option(6, help="At most this many tasks for each kind of request.")) -> None:
    """Make practice tasks from an app's recordings: every accepted request that changed the app becomes a goal, checked
    against the change the real app made. Practice tasks come from the stores the copy learned from, test tasks from the
    exam store."""
    from dupe.practice.tasks import make_tasks, save_tasks

    rec = _folder(name) / "private" / "recordings"
    if not rec.is_dir():
        typer.echo(f"no recordings in {rec}: build a copy first (dupe build {name})", err=True)
        raise typer.Exit(1)
    learn = sorted(f for f in rec.glob("*.jsonl") if not f.name.startswith(("exam", "practice")))
    exam = sorted(rec.glob("exam*.jsonl"))
    for part, files in (("practice", learn), ("test", exam)):
        found = make_tasks(name, files, per_kind)
        save_tasks(_tasks_file(name, part), found)
        kinds = Counter(t.reference.get("label", "?") for t in found)
        typer.echo(f"{len(found)} {part} tasks of {len(kinds)} kinds in {_tasks_file(name, part).as_posix()}")


@app.command("practice", rich_help_panel=PANEL)
def practice(name: str,
             model: str = typer.Option("", help="The model's name on an OpenAI-compatible server; empty: the reference solutions (a check of the tasks)."),
             url: str = typer.Option("", help="The server, e.g. http://localhost:8000/v1"),
             part: str = typer.Option("practice", help="practice or test"),
             real: bool = typer.Option(False, help="Work on the real app instead of the copy."),
             copy: Path = typer.Option(None, help="The copy to work on; default apps/<app>/dupe.py."),
             limit: int = typer.Option(0, help="Only the first this many tasks."),
             only: str = typer.Option("", help="Only these task IDs, separated by commas."),
             tries: int = typer.Option(1, help="Attempts per task; each attempt gets other IDs on the copy."),
             workers: int = typer.Option(1, help="Attempts at the same time, on a copy (the real app always takes one at a time)."),
             max_steps: int = typer.Option(15, help="Replies an agent gets per task."),
             temperature: float = 0.7,
             no_thinking: bool = typer.Option(True, help="Ask Qwen-style models not to think first."),
             out: Path = typer.Option(None, help="Runs, one per line; default builds/<app>/practice/runs-<part>-<where>.jsonl. Tasks already in it are skipped.")) -> None:
    """Let an agent do the tasks on the copy (or the real app), keep every run, and report what passed."""
    import os

    from dupe.practice.agent import openai_chat
    from dupe.practice.runs import append, read_runs, reference_chat, run_task
    from dupe.practice.tasks import load_tasks

    copy = None if real else (copy or Path("apps") / name / "dupe.py")
    where = "real" if real else "copy"
    out = out or _folder(name) / "practice" / f"runs-{part}-{where}{'' if model else '-reference'}.jsonl"
    from concurrent.futures import ThreadPoolExecutor

    tasks = load_tasks(_tasks_file(name, part))
    chosen = [t for t in tasks if not only or t.id in only.split(",")][: limit or None]
    done = {(r.task, r.attempt) for r in read_runs(out)}
    todo = [(t, a) for t in chosen for a in range(tries) if (t.id, a) not in done]
    model_chat = openai_chat(url, model, os.environ.get("OPENAI_API_KEY", "none"), temperature,
                             extra={"chat_template_kwargs": {"enable_thinking": False}} if no_thinking else None) if model else None

    def one(job):
        task, attempt = job
        return run_task(task, model_chat or reference_chat(task), copy, max_steps, attempt)

    with ThreadPoolExecutor(1 if real else max(workers, 1)) as pool:
        for run in pool.map(one, todo):
            append(out, run)
            typer.echo(f"{'pass' if run.passed else 'fail'}  {run.task} #{run.attempt}  {run.steps} steps" + (f"  (the copy crashed: {run.crashes[0]})" if run.crashes else ""))
    report(read_runs(out), tasks, out)


def report(runs, tasks, out: Path) -> None:
    kind = {t.id: t.reference.get("label", "?") for t in tasks}
    by = defaultdict(lambda: [0, 0])
    for r in runs:
        by[kind.get(r.task, "?")][0] += r.passed
        by[kind.get(r.task, "?")][1] += 1
    passed = sum(p for p, _ in by.values())
    crashed = sum(1 for r in runs if r.crashes)
    typer.echo(f"\n{passed} of {len(runs)} passed ({out.as_posix()})" + (f"; the copy crashed in {crashed} runs" if crashed else ""))
    for k, (p, n) in sorted(by.items()):
        typer.echo(f"  {k:<22} {p}/{n}")


@app.command("practice-replay", rich_help_panel=PANEL)
def practice_replay(name: str, runs: Path = typer.Option(None, help="Runs made on the copy; default builds/<app>/practice/runs-practice-copy.jsonl."),
                    part: str = typer.Option("practice", help="practice or test: which tasks the runs were made on."),
                    copy: Path = typer.Option(None, help="The copy the runs were made on; default apps/<app>/dupe.py."),
                    limit: int = typer.Option(0, help="Only this many runs.")) -> None:
    """Play runs made on the copy on the real app, and show where the copy told the agent something the real app would not.
    The real app's recordings of those runs are kept with the build's recordings, so `dupe build-more` repairs from them."""
    from dupe.practice.runs import append, read_runs, replay
    from dupe.practice.tasks import load_tasks
    from dupe.traces.record import append_jsonl

    copy = copy or Path("apps") / name / "dupe.py"
    runs = runs or _folder(name) / "practice" / f"runs-{part}-copy.jsonl"
    tasks = {t.id: t for t in load_tasks(_tasks_file(name, part))}
    out = runs.with_name(runs.stem + "-replayed.jsonl")
    seen = {json.loads(line)["task"] for line in out.read_text().splitlines()} if out.is_file() else set()
    rec = _folder(name) / "private" / "recordings"
    n = 1 + sum(1 for _ in rec.glob("practice*_*.jsonl"))
    agree = differ = 0
    for run in read_runs(runs)[: limit or None]:
        if run.task in seen or run.task not in tasks:
            continue
        result, trace = replay(tasks[run.task], run, copy)
        append(out, result)
        if result.disagreement:
            differ += 1
            append_jsonl(rec / f"practice{n}_{trace.seed_id}.jsonl", trace)
            typer.echo(f"differs  {run.task}: copy {'pass' if result.passed_on_copy else 'fail'}, real {'pass' if result.passed_on_real else 'fail'}; {result.disagreement}")
        else:
            agree += 1
    typer.echo(f"\n{agree} runs the same on the real app, {differ} different ({out.as_posix()})")
    if differ:
        typer.echo(f"the real app's recordings of those runs are in {rec.as_posix()}/practice{n}_*.jsonl; repair the copy from them: dupe build-more {name} --requests 0")
