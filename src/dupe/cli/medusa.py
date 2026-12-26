"""Commands for the Medusa test shop, which has its own driver and golden fixtures."""

from __future__ import annotations

import hashlib
import json
import statistics
import time
from collections import Counter
from pathlib import Path

import typer

from dupe.cli.root import app

GOLDEN_DIR = Path("tests/golden/medusa")
TRACE_DIR = Path("experiments/traces")


@app.command("medusa-base", rich_help_panel="Experiments (Medusa)")
def medusa_base(force: bool = typer.Option(False, help="Overwrite an existing base snapshot.")) -> None:
    """Snapshot the current (freshly booted) Medusa database as the base for all seeds."""
    from dupe.adapters.medusa import BASE_TEMPLATE, MedusaDriver

    d = MedusaDriver()
    if d.db.has_snapshot(BASE_TEMPLATE) and not force:
        raise typer.BadParameter(f"{BASE_TEMPLATE} exists; pass --force to overwrite")
    orders = d.db.query('SELECT count(*) AS n FROM "order"')[0]["n"]
    if orders:
        typer.echo(f"warning: database already has {orders} orders; base should be a fresh boot", err=True)
    d.db.snapshot(BASE_TEMPLATE)
    d.wait_ready()
    typer.echo(f"saved {BASE_TEMPLATE}")


@app.command("medusa-seed", rich_help_panel="Experiments (Medusa)")
def medusa_seed(seed_id: str = "s1") -> None:
    """Build a seed state (orders via real checkout) and save it as a template + bindings file."""
    from dupe.adapters.medusa import MedusaDriver, build_seed

    seed = build_seed(MedusaDriver(), seed_id)
    typer.echo(json.dumps(seed, indent=2))


def _state_hash(d) -> str:
    from dupe.traces.canonical import canonicalize

    blob = json.dumps(canonicalize(d.observe().entities), sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


@app.command("reset-check", rich_help_panel="Experiments (Medusa)")
def reset_check(seed_id: str = "s1", n: int = 10) -> None:
    """Reset N times; every reset must give the same canonical state. Reports reset latency."""
    from dupe.adapters.medusa import MedusaDriver, mutate_once

    d = MedusaDriver()
    hashes, times = [], []
    for i in range(n):
        if i % 2 == 1:
            mutate_once(d)  # dirty the state between resets so a no-op reset cannot pass
        t0 = time.perf_counter()
        d.reset(seed_id)
        times.append(time.perf_counter() - t0)
        hashes.append(_state_hash(d))
    counts = Counter(hashes)
    typer.echo(f"resets: {n}  distinct canonical states: {len(counts)}  {dict(counts)}")
    typer.echo(f"reset seconds: p50={statistics.median(times):.2f} max={max(times):.2f}")
    if len(counts) != 1:
        raise typer.Exit(1)


@app.command(rich_help_panel="Experiments (Medusa)")
def golden(action: str = typer.Argument(..., help="record | check"), name: str = typer.Option("", help="One sequence only.")) -> None:
    """Record golden fixtures from the real app, or check that the app still reproduces them."""
    from dupe.adapters.medusa import SCOPE, MedusaDriver
    from dupe.adapters.medusa_golden import GOLDEN, UNRELATED_SYMBOLS
    from dupe.conform.diff import diff, touching
    from dupe.traces.fixture import compare_fixtures, fixture_from_trace
    from dupe.traces.record import append_jsonl, run_sequence

    d = MedusaDriver()
    failed = False
    for seq_name, actions in GOLDEN.items():
        if name and seq_name != name:
            continue
        trace = run_sequence(d, system="real", app="medusa", app_version="2.24.1", seed_id="s1",
                             sequence_id=seq_name, actions=actions)
        fx = fixture_from_trace(trace, SCOPE)
        unrelated = {d.bindings[s] for s in UNRELATED_SYMBOLS}
        leaks = [c for s in trace.steps for c in touching(diff(s.before.entities, s.after.entities, SCOPE), unrelated)]
        summary = " ".join(f"{st['label']}={st['status']}" for st in fx["steps"])
        typer.echo(f"{seq_name}: {summary}")
        if leaks:
            failed = True
            typer.echo(f"  UNRELATED STATE CHANGED: {leaks}")
        path = GOLDEN_DIR / f"{seq_name}.json"
        if action == "record":
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(fx, indent=2) + "\n")
            append_jsonl(TRACE_DIR / "golden_raw.jsonl", trace)
        elif action == "check":
            problems = compare_fixtures(json.loads(path.read_text()), fx)
            if problems:
                failed = True
                typer.echo("  MISMATCH:\n  " + "\n  ".join(problems))
        else:
            raise typer.BadParameter("action must be record or check")
    if failed:
        raise typer.Exit(1)


@app.command("explore-random", rich_help_panel="Experiments (Medusa)")
def explore_random(n: int = 10, length: int = 8, seed: int = 0) -> None:
    """Run N random-walk sequences on the real app and save raw traces (baseline explorer)."""
    from dupe.adapters.medusa import MedusaDriver
    from dupe.explore.random_walk import generate
    from dupe.traces.record import append_jsonl, run_sequence

    d = MedusaDriver()
    out = TRACE_DIR / f"random_seed{seed}.jsonl"
    outcomes: Counter[str] = Counter()
    t0 = time.perf_counter()
    for i in range(n):
        actions = generate(seed * 100_000 + i, length)
        trace = run_sequence(d, system="real", app="medusa", app_version="2.24.1", seed_id="s1",
                             sequence_id=f"random-{seed}-{i}", actions=actions, settle_s=1.0)
        append_jsonl(out, trace)
        for s in trace.steps:
            outcomes[f"{s.action.label}:{s.response.status}"] += 1
    dt = time.perf_counter() - t0
    typer.echo(f"{n} sequences x {length} steps in {dt:.1f}s ({n * length / dt:.2f} steps/s incl. resets) -> {out}")
    for k, v in sorted(outcomes.items()):
        typer.echo(f"  {k}: {v}")


@app.command("medusa-seed-state", rich_help_panel="Experiments (Medusa)")
def medusa_seed_state(seed_id: str = "s1") -> None:
    """Save the real app's observed state at a seed as the replica's starting state."""
    from dupe.adapters.medusa import MedusaDriver
    from dupe.replica.medusa_replica import seed_state_path

    d = MedusaDriver()
    d.reset(seed_id)
    path = seed_state_path(seed_id)
    path.write_text(json.dumps(d.observe().entities, indent=1) + "\n")
    typer.echo(f"saved {path}")


@app.command(rich_help_panel="Experiments (Medusa)")
def medusa_seed_bodies(seed_id: str = "s1") -> None:
    """Record the real response bodies of the seed state, the templates for the dupe's full responses."""
    from dupe.adapters.medusa import MedusaDriver, record_seed_bodies

    typer.echo(f"saved {record_seed_bodies(MedusaDriver(), seed_id)}")
