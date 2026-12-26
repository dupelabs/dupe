"""Commands for the agent tasks."""

from __future__ import annotations

import json
from pathlib import Path

import typer

from dupe.cli.root import app, save_report


@app.command("practice-run", rich_help_panel="Practice: agents on a dupe")
def practice_run(model: str = typer.Option(..., help="The model's name on the server."),
                 url: str = typer.Option(..., help="An OpenAI-compatible server, e.g. http://localhost:8000/v1"),
                 tasks: str = typer.Option("practice", help="practice, test, or task IDs separated by commas."),
                 split: str = typer.Option("within", help="How practice and test tasks are divided: within (each kind) or kinds (whole kinds)."),
                 backend: str = typer.Option("dupe", help="dupe (written by an AI), handwritten, or real."),
                 tries: int = typer.Option(1, help="Episodes per task, each with other IDs."),
                 workers: int = typer.Option(8, help="Episodes at the same time; always 1 on the real app."),
                 temperature: float = 0.7, no_thinking: bool = typer.Option(True, help="Ask Qwen-style models not to think first."),
                 out: Path = typer.Option(..., help="JSONL file; episodes already in it are skipped.")) -> None:
    """Let a model do tasks and write down every episode with its reward."""
    import os
    from concurrent.futures import ThreadPoolExecutor

    from dupe.practice.agent import make_env, openai_chat, run_episode, to_json
    from dupe.practice.split import practice_tasks, test_tasks

    ids = {"practice": lambda: practice_tasks(split), "test": lambda: test_tasks(split)}.get(tasks, lambda: tasks.split(","))()
    done = {(e["task"], e["seed"]) for e in map(json.loads, out.read_text().splitlines())} if out.is_file() else set()
    todo = [(t, seed) for t in ids for seed in range(tries) if (t, seed) not in done]
    chat = openai_chat(url, model, os.environ.get("OPENAI_API_KEY", "none"), temperature,
                       extra={"chat_template_kwargs": {"enable_thinking": False}} if no_thinking else None)
    out.parent.mkdir(parents=True, exist_ok=True)

    def one(job: tuple[str, int]) -> str:
        return to_json(run_episode(make_env(job[0], backend), chat, seed=job[1]))

    wins = n = 0
    with ThreadPoolExecutor(1 if backend == "real" else workers) as pool, out.open("a", encoding="utf-8") as f:
        for line in pool.map(one, todo):
            f.write(line + "\n")
            f.flush()
            n, wins = n + 1, wins + json.loads(line)["reward"]
            typer.echo(f"{n}/{len(todo)} done, {wins:.0f} passed")
    typer.echo(f"{len(todo)} new episodes in {out}; {len(done)} were there already")


@app.command("serve-env", rich_help_panel="Practice: agents on a dupe")
def serve_env(port: int = 8765,
              trajectories: Path = typer.Option(Path("experiments/trust_gap"), help="Where finished episodes are logged.")) -> None:
    """HTTP server for task episodes on the dupe, the hand-written replica or the real app."""
    from dupe.envs.server import serve

    serve(port=port, trajectory_dir=trajectories)


@app.command("tasks-verify", rich_help_panel="Experiments (Medusa)")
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


@app.command("tasks-export", rich_help_panel="Experiments (Medusa)")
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
