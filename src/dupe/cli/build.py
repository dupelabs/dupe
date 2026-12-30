"""Commands that build a dupe of an app and examine it."""

from __future__ import annotations

import json
import os
import sys
from contextlib import nullcontext
from pathlib import Path
from typing import TYPE_CHECKING

import typer

from dupe.cli.root import app

if TYPE_CHECKING:
    from dupe.build.loop import Loop

FAILED, BUSY, WRITERS_TURN = 1, 2, 3  # exit codes of `dupe build`
UNSAFE = typer.Option(False, help="Run AI-written code on this machine instead of in the judge container.")


def _api_writer(loop: Loop, model: str, max_cost: float, unsafe_local: bool) -> str:
    """Let a model do the task through its API. Returns why it stopped."""
    from dupe.build.run import Build
    from dupe.build.sandbox import ask
    from dupe.build.tools import Folder
    from dupe.build.writer import Writer

    b, tasks = Build(loop.run), loop.state.tasks
    folder = Folder(b.file.parent, lambda: ask(loop.run, "check", unsafe_local)["text"])
    writer = Writer(folder, b.private / "writer.json", max_cost, model, log=typer.echo)
    done = writer.run(tasks[-1] if writer.rounds < len(tasks) else None)
    typer.echo({"finished": "the writer is done", "budget": "stopped at the cost limit", "turns": "stopped after too many turns",
                "busy": "stopped: the AI provider has no room now; run the same command again later to go on"}[done.reason]
               + f"; so far {done.spent}" + (f"\n\n{done.report}\n" if done.report else ""))
    return done.reason


def _record(app_name: str, store: str, requests: int, rng: int, out: Path) -> None:
    from dupe.adapters.http_app import HttpAppDriver, load_seed_file
    from dupe.app import load_app
    from dupe.explore.smart import Recorder
    from dupe.traces.record import append_jsonl

    spec = load_app(app_name)
    rec = Recorder(spec, load_seed_file(spec, store), store, lambda: HttpAppDriver(spec), rng_seed=rng, settle_s=1.0)
    rec.run(requests, lambda t: append_jsonl(out, t), log=lambda line: typer.echo(f"  {line}"))


@app.command("build", rich_help_panel="Build and examine a dupe")
def build(name: str, run: Path = typer.Option(None, help="Folder for this build; default: builds/<app>."),
          learn: list[str] = typer.Option([], help="Stores to learn from; default: all but the last."),
          exam_store: str = typer.Option("", "--exam", help="Store for the exam, which no writer sees; default: the last one."),
          requests: int = typer.Option(750, help="Requests to record on each store to learn from. More are recorded for the tests."),
          model: str = typer.Option("", help="Write through an API: claude-... (ANTHROPIC_API_KEY) or gemini-... (GEMINI_API_KEY). "
                                             "Default: your own coding agent writes, e.g. with scripts/build_with_agent.sh."),
          max_cost: float = typer.Option(10.0, help="With --model: stop each round at about this many dollars."),
          written: bool = typer.Option(False, help="Your coding agent is done with its task: judge its work."),
          wipe_remote: bool = typer.Option(False, help="Record an app that is not on this machine. Its database is wiped again and again."),
          unsafe_local: bool = UNSAFE) -> None:
    """Build a dupe of an app: record it, have an AI write it, test, repair, and examine it on an unseen store.

    Run it again to go on where it stopped. Exit codes: 0 done, 1 failed, 2 AI provider busy, 3 your coding agent's turn."""
    from dupe.adapters.http_app import HttpAppDriver
    from dupe.app import AppFileError
    from dupe.build.exam import Result
    from dupe.build.loop import BuildError, Loop, check_local
    from dupe.build.sandbox import SandboxError, ask
    from dupe.probe.postgres import InUse

    other_folder = f" --run {run.as_posix()}" if run else ""
    run = run or Path("builds") / name
    try:
        loop = Loop.start(run, name, lambda action: ask(run, action, unsafe_local), learn, exam_store, requests, typer.echo)
        s = loop.state
        typer.echo(f"{name}: learns from {', '.join(s.learn)}; the exam is {s.exam}; folder {run.as_posix()}")
        if s.step == "record":
            if loop.to_record() and not wipe_remote:
                check_local(loop.app)
            db = HttpAppDriver(loop.app).db
            with db.alone() if loop.to_record() and db is not None else nullcontext():  # API-only: no database to lock
                loop.record(lambda *a: _record(name, *a))
        while s.step == "write":
            if model:
                if _api_writer(loop, model, max_cost, unsafe_local) == "busy":
                    raise typer.Exit(BUSY)  # unfinished work is not judged
            elif not written:
                typer.echo(f"round {s.round}, attempt {s.attempt}: your coding agent's turn. Its task is in {loop.prompt.as_posix()}.\n"
                           f"With Codex or Claude Code:  bash scripts/build_with_agent.sh codex|claude {name}{other_folder}\n"
                           "Other agents: give them the task and this MCP server, then run this command again with --written:\n"
                           f"  docker compose -f docker-compose.dev.yml run --rm -T dupe build-tools {run.as_posix()}")
                raise typer.Exit(WRITERS_TURN)
            written = False  # it stands for one task
            loop.hand_in(writer=model or "agent")
        if s.step == "exam":
            loop.examine()
    except (AppFileError, BuildError, InUse, SandboxError, TimeoutError) as e:
        typer.echo(f"stopped: {e}", err=True)
        raise typer.Exit(FAILED) from None
    if s.step == "failed":
        typer.echo(f"no version was accepted; see {(run / 'private' / 'history.jsonl').as_posix()}")
        raise typer.Exit(FAILED)
    for n, result in enumerate(s.results, 1):
        r = Result(**result)
        typer.echo(f"\nEXAM {n} of {len(s.results)} on store {s.exam}, which the writer never saw\n{r}" + (f"\n\n{r.mistakes}" if r.mistakes else ""))
    typer.echo(f"\nyour dupe: {(run / 'dupe.py').as_posix()}")


@app.command("build-more", rich_help_panel="Build and examine a dupe")
def build_more(name: str, run: Path = typer.Option(None, help="Folder of the finished build; default: builds/<app>."),
               requests: int = typer.Option(300, help="Requests to record on each store to learn from, with the app file as it is now.")) -> None:
    """Give a finished build one more round: record anew (after the app file grew, say), repair, and examine again.
    Then go on with `dupe build` as usual."""
    from dupe.build.loop import BuildError, Loop

    run = run or Path("builds") / name
    try:
        loop = Loop(run, lambda action: {}, typer.echo)
        if loop.state.app != name:
            raise BuildError(f"{run} holds a build of {loop.state.app}, not {name}")
        loop.add_round(requests)
    except BuildError as e:
        typer.echo(f"stopped: {e}", err=True)
        raise typer.Exit(FAILED) from None
    typer.echo(f"round {loop.state.round} added to {run.as_posix()}; now run: dupe build {name}" + (f" --run {run.as_posix()}" if run != Path("builds") / name else ""))


@app.command("build-tools", rich_help_panel="Build and examine a dupe")
def build_tools(run: Path, unsafe_local: bool = UNSAFE) -> None:
    """Serve the writer's tools to a coding agent (an MCP server on standard input and output)."""
    from dupe.build.mcp import serve
    from dupe.build.sandbox import ask
    from dupe.build.tools import Folder

    serve(Folder(run / "workspace", lambda: ask(run, "check", unsafe_local)["text"]), run / "private" / "calls.jsonl", sys.stdin, sys.stdout)


@app.command("build-init", rich_help_panel="Build and examine a dupe")
def build_init(name: str, run: Path = typer.Option(..., help="Folder for this build."), store: list[str] = typer.Option(["s1"]),
               train: list[Path] = typer.Option(..., help="Recordings the writer learns from."),
               check: list[Path] = typer.Option(..., help="Recordings kept hidden; they decide what is accepted.")) -> None:
    """Prepare a build: the writer's workspace, and the hidden tests beside it."""
    from dupe.build.workspace import create

    up = "/".join([".."] * (len(run.parts) + 1))
    extra = f"-e DUPE_APPS_DIR={os.environ['DUPE_APPS_DIR']} " if os.environ.get("DUPE_APPS_DIR") else ""
    create(run, name, store, train, check, f'cd "$(dirname "$0")/{up}" && docker compose -f docker-compose.dev.yml run --rm -T {extra}sealed '
                                           f"python -m dupe.cli build-check {run.as_posix()} 2>&1 | grep -v '^ Container'")
    typer.echo(f"ready: {run / 'workspace'}")


@app.command("build-add", rich_help_panel="Build and examine a dupe")
def build_add(run: Path, train: list[Path] = typer.Option(..., help="New recordings to learn from.")) -> None:
    """Give the writer more recordings. Their tests show where the accepted dupe is still wrong."""
    from dupe.build.run import Build
    from dupe.build.workspace import create

    b, w = Build(run), run / "workspace"
    script = (w / "check.sh").read_text().splitlines()[-1]
    create(run, b.config["app"], b.config["stores"], [Path(p) for p in b.config["train"]] + list(train),
           [Path(p) for p in b.config["check"]], script)
    typer.echo(Build(run).check(3))


@app.command("build-check", rich_help_panel="Build and examine a dupe")
def build_check(run: Path, limit: int = 8) -> None:
    """Test the current dupe.py against the known recordings and show the most important mistakes."""
    from dupe.build.run import Build

    typer.echo(Build(run).check(limit))


@app.command("build-submit", rich_help_panel="Build and examine a dupe")
def build_submit(run: Path) -> None:
    """Decide whether the current dupe.py becomes the next accepted version (known and hidden tests)."""
    from dupe.build.run import Build

    typer.echo(json.dumps(Build(run).submit(), indent=1))


@app.command("dupebench-prepare", rich_help_panel="Build and examine a dupe")
def dupebench_prepare(name: str, app_name: str) -> None:
    """Set up one app of DupeBench for a model: the common recordings and the private exams."""
    from dupe.build.dupebench import prepare
    from dupe.build.loop import BuildError

    try:
        typer.echo(f"ready: {prepare(name, app_name).as_posix()}")
    except (BuildError, FileNotFoundError) as e:
        typer.echo(f"stopped: {e}", err=True)
        raise typer.Exit(FAILED) from None


@app.command("dupebench-table", rich_help_panel="Build and examine a dupe")
def dupebench_table() -> None:
    """Compare all models that took DupeBench on this machine."""
    from dupe.build.dupebench import table

    typer.echo(table())


@app.command("judge-serve", hidden=True)
def judge_serve() -> None:
    """Run AI-written dupes for other containers (started by docker compose)."""
    from dupe.build.sandbox import EXCHANGE, serve

    serve(Path(os.environ[EXCHANGE]))


@app.command("exam", rich_help_panel="Build and examine a dupe")
def exam(name: str, dupe: Path = typer.Option(None, help="Another dupe to examine; default: the AI-built one of this app.")) -> None:
    """Score a dupe on recordings of a store its writer never saw. Needs no real app."""
    from dupe.app import apps_dir
    from dupe.build.exam import examine

    folder = apps_dir() / name
    for recordings in sorted(folder.glob("exam*.jsonl.gz")):
        r = examine(dupe or folder / "dupe.py", recordings)
        typer.echo(f"{recordings.name}\n{r}" + (f"\n\n{r.mistakes}" if r.mistakes else ""))
