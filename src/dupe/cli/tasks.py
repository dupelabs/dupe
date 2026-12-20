"""Commands for the agent tasks."""

from __future__ import annotations

import json
from pathlib import Path

import typer

from dupe.cli.root import app, save_report


@app.command("tasks-verify")
def tasks_verify(backends: list[str] = typer.Option(["real", "dupe", "handwritten"]),
                 report: Path = typer.Option(Path("experiments/reports/tasks-verify.md"))) -> None:
    """Run every task's reference solution (expect reward 1) and trap shortcuts (expect 0) on each backend."""
    from dupe.envs.gym_env import DupeEnv
    from dupe.envs.server import REPLICAS
    from dupe.envs.tasks_medusa import TASKS

    def play(env, actions) -> float:
        env.reset()
        for a in actions:
            env.step(json.dumps({"method": a.method, "path": a.path, "body": a.body, "bind": a.bind}))
        return env.step('{"done": true}')[1]

    rows, bad = [], 0
    for tid, task in TASKS.items():
        cells = []
        for be in backends:
            env = DupeEnv(tid, backend="real") if be == "real" else DupeEnv(tid, backend="replica", replica=REPLICAS[be])
            sol = play(env, task.solution)
            traps = [play(env, t) for t in task.traps]
            ok = sol == 1.0 and all(t == 0.0 for t in traps)
            bad += be == "real" and not ok
            cells.append(f"{'ok' if ok else 'X'} (sol {sol:.0f}, traps {''.join(f'{t:.0f}' for t in traps)})")
        rows.append(f"| {tid} | " + " | ".join(cells) + " |")
        typer.echo(rows[-1])
    text = ("# Task verification: solution must earn 1, traps 0\n\n| task | " + " | ".join(backends) + " |\n|---|"
            + "---|" * len(backends) + "\n" + "\n".join(rows) + "\n")
    save_report(report, text)
    typer.echo(f"tasks invalid on the real app: {bad}  report: {report}")
    if bad:
        raise typer.Exit(1)


@app.command("tasks-export")
def tasks_export(out: Path = typer.Option(Path("tasks/medusa_s1.json"))) -> None:
    """Export the task suite as JSON (goal, difficulty, targeted rules, reference solution) for external pipelines."""
    from dupe.envs.tasks_medusa import HARD_RULES, TASKS

    def act(a):
        return {"method": a.method, "path": a.path, "body": a.body, **({"bind": a.bind} if a.bind else {})}

    data = {"app": "medusa", "app_version": "2.24.1", "seed": "s1",
            "symbols": ["o1", "o2", "li1", "li2", "p1", "p2", "pc1", "pc2", "loc1"],
            "rules": HARD_RULES,
            "tasks": [{"id": t.task_id, "goal": t.goal, "difficulty": t.difficulty, "targets": list(t.targets),
                       "reference_solution": [act(a) for a in t.solution], "trap_count": len(t.traps)}
                      for t in TASKS.values()]}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=2) + "\n")
    typer.echo(f"{len(TASKS)} tasks -> {out}")


@app.command("serve-env")
def serve_env(port: int = 8765,
              trajectories: Path = typer.Option(Path("experiments/trust_gap"), help="Where finished episodes are logged.")) -> None:
    """HTTP server for task episodes on the dupe, the hand-written replica or the real app."""
    from dupe.envs.server import serve

    serve(port=port, trajectory_dir=trajectories)
