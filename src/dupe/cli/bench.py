"""Commands that compare simulations with the real app, repair them and measure them."""

from __future__ import annotations

import functools
import json
import time
from pathlib import Path

import typer

from dupe.cli.root import app, save_report


@functools.cache
def _real_driver():
    from dupe.adapters.medusa import MedusaDriver

    return MedusaDriver()


def _pair_signature(actions, seed_id: str = "s1", replica: Path | None = None):
    """Run actions on the real app and on the replica; return (divergence, real_fx, replica_fx)."""
    from dupe.adapters.medusa import SCOPE
    from dupe.conform.compare import first_divergence
    from dupe.conform.evaluate import load_replica_class
    from dupe.traces.fixture import fixture_from_trace
    from dupe.traces.record import run_sequence

    kw = dict(app="medusa", app_version="2.24.1", seed_id=seed_id, sequence_id="pair", actions=actions)
    real = fixture_from_trace(run_sequence(_real_driver(), system="real", settle_s=1.0, **kw), SCOPE)
    rep = fixture_from_trace(run_sequence(load_replica_class(replica)(), system="replica", **kw), SCOPE)
    return first_divergence(real, rep), real, rep


@app.command(rich_help_panel="Experiments (Medusa)")
def conform(traces: list[Path] = typer.Option([], help="Recorded real traces (JSONL) to replay on the replica."),
            golden_fixtures: bool = typer.Option(True, help="Also compare against tests/golden/medusa fixtures."),
            replica: Path = typer.Option(None, help="Candidate replica file (default: hand-written replica)."),
            report: Path = typer.Option(Path("experiments/reports/conform-latest.md"))) -> None:
    """Replay recorded real behaviour on the replica and report distinct first divergences."""
    from dupe.conform.evaluate import evaluate, load_cases, load_replica_class, markdown_report

    ev = evaluate(load_replica_class(replica), load_cases(traces, golden_fixtures))
    text = markdown_report(f"Conformance report: {replica or 'hand-written replica'} vs real Medusa 2.24.1", ev)
    save_report(report, text)
    typer.echo("\n".join(text.splitlines()[:5]))
    for sig, hits in sorted(ev.signatures.items(), key=lambda kv: -len(kv[1])):
        typer.echo(f"  {len(hits):3d}x  {sig}")
    typer.echo(f"report: {report}")


@app.command(rich_help_panel="Experiments (Medusa)")
def conform_bodies(traces: list[Path] = typer.Argument(..., help="Recorded real traces (JSONL) with full responses."),
                   replica: Path = typer.Option(Path("src/dupe/replica/medusa_replica_v4.py")),
                   report: Path = typer.Option(Path("experiments/reports/bodies.md"))) -> None:
    """Compare full response bodies of a replica with recorded real ones, value by value."""
    from dupe.conform.bodies import score_files
    from dupe.conform.evaluate import load_replica_class

    text = score_files(load_replica_class(replica)(), traces).markdown(f"Response bodies: {replica.stem} vs real Medusa 2.24.1")
    save_report(report, text)
    typer.echo(text + f"report: {report}")


@app.command("shrink", rich_help_panel="Experiments (Medusa)")
def shrink_cmd(trace_file: Path, sequence_id: str,
               replica: Path = typer.Option(None, help="Replica to compare against (default: hand-written).")) -> None:
    """Minimize one diverging recorded sequence (re-runs real app + replica for each attempt)."""
    from dupe.conform.shrink import shrink
    from dupe.traces.record import read_jsonl

    t = next(t for t in read_jsonl(trace_file) if t.sequence_id == sequence_id)
    actions = [s.action for s in t.steps]
    _pair = functools.partial(_pair_signature, replica=replica)
    div, _, _ = _pair(actions)
    if div is None:
        typer.echo("no divergence when re-run (flaky or already fixed)")
        raise typer.Exit(1)
    runs = [0]

    def oracle(acts):
        runs[0] += 1
        d, _, _ = _pair(acts)
        return d.signature if d else None

    minimal = shrink(actions, oracle, div.signature, div.step)
    confirm, _, _ = _pair(minimal)
    typer.echo(f"signature: {div.signature}\nshrunk {len(actions)} -> {len(minimal)} actions in {runs[0]} pair runs; "
               f"replay confirms: {confirm is not None and confirm.signature == div.signature}")
    for a in minimal:
        typer.echo(f"  {a.method} {a.path} {json.dumps(a.body) if a.body else ''}")
    typer.echo(f"divergence detail:\n{confirm.detail if confirm else ''}")


@app.command(rich_help_panel="Experiments (Medusa)")
def repair(train: list[Path] = typer.Option(..., help="Real traces the model may learn from (counterexamples)."),
           holdout: list[Path] = typer.Option([], help="Real traces never shown to the model; scored at the end."),
           iters: int = 4, k: int = typer.Option(3, help="Counterexamples (distinct signatures) per iteration."),
           out: Path = typer.Option(Path("experiments/repair/run")),
           dry_run: bool = typer.Option(False, help="Build counterexamples and the prompt, but call no model."),
           provider: str = typer.Option("claude", help="Repair model provider: claude (ANTHROPIC_API_KEY) or gemini (GEMINI_API_KEY).")) -> None:
    """Conformance-driven repair loop: shrink divergences, let the model fix the rules, accept only improvements."""
    from dupe.conform.evaluate import load_cases
    from dupe.synth.loop import run_repair

    result = run_repair(load_cases(train, True), load_cases(holdout, False), out, iters, k, dry_run,
                        provider=provider, log=typer.echo)
    cost = f"${result['cost_usd']}" if result["cost_usd"] is not None else "see the provider's pricing page"
    typer.echo(f"model usage: {result['usage']}  approx cost: {cost}  -> {out / 'summary.json'}")


@app.command("repair-prepare", rich_help_panel="Experiments (Medusa)")
def repair_prepare(train: list[Path] = typer.Option(...), out: Path = typer.Option(...),
                   base: Path = typer.Option(None, help="Replica to repair (default: hand-written)."),
                   k: int = 3) -> None:
    """External-repairer mode: write a repair prompt from shrunk training counterexamples."""
    from dupe.conform.evaluate import load_cases
    from dupe.synth.loop import prepare_round

    prepare_round(base, load_cases(train, True), out, k, log=typer.echo)


@app.command("repair-check", rich_help_panel="Experiments (Medusa)")
def repair_check(candidate: Path, train: list[Path] = typer.Option(...),
                 base: Path = typer.Option(None, help="Replica the candidate must beat (default: hand-written).")) -> None:
    """External-repairer mode: accept a candidate only if goldens agree and train agreement improves."""
    from dupe.conform.evaluate import load_cases
    from dupe.synth.loop import check_candidate

    ok, reason = check_candidate(base, candidate, load_cases(train, True), log=typer.echo)
    typer.echo(("ACCEPTED" if ok else "REJECTED") + f": {reason}")
    if not ok:
        raise typer.Exit(1)


@app.command("mutation-bench", rich_help_panel="Experiments (Medusa)")
def mutation_bench(budget: int = 200, length: int = 8, seeds: int = 5,
                   policies: list[str] = typer.Option(["random", "coverage"]),
                   report: Path = typer.Option(Path("experiments/reports/mutation-bench.md"))) -> None:
    """Exploration benchmark: how quickly each explorer exposes planted bugs (offline, replica vs mutants)."""
    from dupe.conform.mutants import MUTANTS
    from dupe.conform.mutation_bench import run_seed, summarize

    t0 = time.perf_counter()
    results = [run_seed(p, s, budget, length, MUTANTS) for p in policies for s in range(seeds)]
    text = summarize(results, MUTANTS, budget)
    save_report(report, text)
    typer.echo(text + f"\n({time.perf_counter() - t0:.0f}s) report: {report}")


@app.command("explore-compare", rich_help_panel="Experiments (Medusa)")
def explore_compare(budget: int = 160, length: int = 8, seeds: int = 2,
                    policies: list[str] = typer.Option(["random", "coverage"]),
                    replica: Path = typer.Option(Path("src/dupe/replica/medusa_replica_repaired.py")),
                    out: Path = typer.Option(Path("experiments/traces/explore_compare")),
                    report: Path = typer.Option(Path("experiments/reports/explore-compare-real.md"))) -> None:
    """Explorers on the REAL app: distinct replica-vs-real divergences found per real-app step."""
    from dupe.conform.real_explore import run_compare, summarize

    runs = run_compare(policies, list(range(seeds)), budget, length, replica, out, log=typer.echo)
    text = summarize(runs, replica.name, budget)
    save_report(report, text)
    typer.echo(text + f"report: {report}")


@app.command("mutate-bench", rich_help_panel="Experiments (Medusa)")
def mutate_bench(per_task: int = 12, seed: int = 0,
                 suite: str = typer.Option("core", help="core (26 hand-written), generated (template tasks) or all."),
                 tasks: list[str] = typer.Option([], help="Limit to these task ids (default: all)."),
                 results: Path = typer.Option(Path("experiments/mutate_bench/results.jsonl")),
                 report: Path = typer.Option(Path("experiments/reports/mutate-bench.md"))) -> None:
    """Token-free benchmark: mutate reference solutions, grade each trajectory on real app and simulations."""
    from dupe.conform.mutate import evaluate, summarize

    rows = evaluate(results, per_task, seed, tasks or None, log=typer.echo, suite=suite)
    text = summarize(rows, per_task, seed)
    save_report(report, text)
    typer.echo(text + f"report: {report}")


@app.command(rich_help_panel="Experiments (Medusa)")
def rescore(replica: list[Path] = typer.Option([], help="Simulator file(s) to score; name = file stem."),
            results: Path = typer.Option(Path("experiments/mutate_bench/results.jsonl")),
            per_task: int = 12, seed: int = 0,
            report: Path = typer.Option(Path("experiments/reports/rescore.md"))) -> None:
    """Score simulators against stored real-app verdicts in seconds; paired McNemar test vs the baselines."""
    from dupe.conform import rescore as rs

    rows = rs.load(results, per_task, seed)
    t0 = time.perf_counter()
    scores = rs.rescore(rows, {p.stem: p for p in replica}, log=typer.echo)
    text = rs.report(rows, scores)
    save_report(report, text)
    typer.echo(text + f"({time.perf_counter() - t0:.1f}s, no real-app calls) report: {report}")


@app.command("speed-bench", rich_help_panel="Experiments (Medusa)")
def speed_bench(budget: float = typer.Option(30.0, help="Seconds to spend on the real app (at least one pass over the core tasks)."),
                workers: list[int] = typer.Option([1, 2, 4, 8], help="Dupe process counts for the scaling test."),
                report: Path = typer.Option(Path("experiments/reports/speed.md"))) -> None:
    """Steps per second of the dupe vs the real app on the same correct episodes."""
    from dupe.conform.speed import run

    typer.echo(run(budget, workers, report, log=typer.echo) + f"report: {report}")


@app.command("trust-gap", rich_help_panel="Experiments (Medusa)")
def trust_gap(trajectories: Path = typer.Option(Path("experiments/trust_gap/trajectories.jsonl")),
              episodes: Path = typer.Option(None, help="episodes.tsv with agent labels (4th column) for breakdowns."),
              report: Path = typer.Option(Path("experiments/reports/trust-gap.md"))) -> None:
    """Replay every agent trajectory on the real app and both simulations; compare verdicts."""
    from dupe.conform.trust_gap import load_agent_labels, run, summarize

    rows = run(trajectories, log=typer.echo, agents=load_agent_labels(episodes))
    text = summarize(rows)
    save_report(report, text)
    (report.with_suffix(".jsonl")).write_text("\n".join(json.dumps(r.__dict__) for r in rows) + "\n")
    typer.echo(text + f"report: {report}")
