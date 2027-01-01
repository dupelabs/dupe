"""Commands for a real app: check it, build its stores, record it."""

from __future__ import annotations

from pathlib import Path

import typer

from dupe.cli.root import app


@app.command("app-check", rich_help_panel="Set up an app")
def app_check(name: str, seed_id: str = typer.Option("", help="Also reset to this seed and read its state.")) -> None:
    """Check an app file, and that the running app matches it: login, readiness, every watched table and column."""
    from dupe.adapters.http_app import HttpAppDriver
    from dupe.app import load_app

    spec = load_app(name)
    typer.echo(f"{spec.name} {spec.version}: {len(spec.tables)} tables, {len(spec.operations)} operations, IDs: {spec.ids.style}")
    d = HttpAppDriver(spec)
    if seed_id:
        d.reset(seed_id)
    else:
        d.wait_ready()
    for actor in spec.auth:
        d._headers(actor)
        typer.echo(f"  login as {actor}: ok")
    from dupe.conform.diff import key_problems
    seen = d.observe().entities
    for table, rows in seen.items():
        typer.echo(f"  table {table}: {len(rows)} rows")
    for table, problem in key_problems(seen, spec.tables).items():  # rows that cannot be told apart hide each other's changes
        fix = ("give its [[observe.reads]] entry a key that names one item, such as key = \"name\""
               if table.startswith("api:") else "give its [tables] entry a key that names one row")
        typer.echo(f"  WARNING {table}: {problem}. Changes to such rows are matched by their place in the list, which breaks "
                   f"when the order changes; {fix}")
    if spec.reset:
        from dupe.adapters.outside import reachable
        reachable(spec.reset)  # the container is there and Docker answers; the command itself runs on resets
        typer.echo(f"  [reset] container {spec.reset['container']}: reachable")
    typer.echo("app file matches the running app")


@app.command("app-base", rich_help_panel="Set up an app")
def app_base(name: str, force: bool = typer.Option(False, help="Replace an existing base.")) -> None:
    """Save the freshly installed app as the base of all its seeds."""
    from dupe.adapters.http_app import HttpAppDriver
    from dupe.adapters.seeding import save_base
    from dupe.app import load_app

    typer.echo(f"saved {save_base(HttpAppDriver(load_app(name)), force)}")  # API-only: it says what it did instead


@app.command("seed-build", rich_help_panel="Set up an app")
def seed_build(name: str, seed_id: str) -> None:
    """Build a seed from its plan file through the app's API, with its state and facts."""
    from dupe.adapters.http_app import HttpAppDriver, save_seed_facts, save_seed_state
    from dupe.adapters.seeding import build_seed
    from dupe.app import load_app

    d = HttpAppDriver(load_app(name))
    seed = build_seed(d, seed_id)
    typer.echo(f"{seed['description']}\n{seed['bindings']}\nsaved {save_seed_state(d, seed_id)}\nsaved {save_seed_facts(d, seed_id)}")


@app.command("seed-facts", rich_help_panel="Set up an app")
def seed_facts(name: str, seed_id: str = "s1") -> None:
    """Save what a dupe may know about a seed besides its state: first answers, full rows and named facts."""
    from dupe.adapters.http_app import HttpAppDriver, save_seed_facts
    from dupe.app import load_app

    typer.echo(f"saved {save_seed_facts(HttpAppDriver(load_app(name)), seed_id)}")


@app.command(rich_help_panel="Set up an app")
def record(name: str, seed_id: str = "s1", budget: int = typer.Option(500, help="Requests to spend on the real app."),
           out: Path = typer.Option(..., help="JSONL file for the recordings; must not exist yet."),
           rng: int = typer.Option(0, help="Seed of the recorder's own choices.")) -> None:
    """Record how the real app behaves, spending requests where most can be learned (see dupe.explore.smart)."""
    from dupe.adapters.http_app import HttpAppDriver, load_seed_file
    from dupe.app import load_app
    from dupe.explore.smart import Recorder
    from dupe.probe.postgres import InUse
    from dupe.traces.record import append_jsonl

    if out.exists():
        raise typer.BadParameter(f"{out} exists already")
    spec = load_app(name)
    rec = Recorder(spec, load_seed_file(spec, seed_id), seed_id, lambda: HttpAppDriver(spec), rng_seed=rng, settle_s=1.0)
    from contextlib import nullcontext
    db = HttpAppDriver(spec).db
    try:
        with db.alone() if db is not None else nullcontext():  # API-only: no database to lock, as in `dupe build`
            st = rec.run(budget, lambda t: append_jsonl(out, t), log=typer.echo)
    except InUse as e:
        typer.echo(f"stopped: {e}", err=True)
        raise typer.Exit(1) from None
    typer.echo(f"{st.requests} requests in {st.sequences} sequences ({st.seconds:.0f}s): {st.situations} situations, "
               f"{st.outcomes} different outcomes -> {out}")
