"""The `dupe` command that every group of commands adds to."""

from __future__ import annotations

from pathlib import Path

import typer

from dupe import __version__

app = typer.Typer(help="Copy real software from recordings, measure how faithful the copy is, and let agents practise on it.",
                  no_args_is_help=True, rich_markup_mode="rich")


@app.callback()
def main() -> None:
    """Copy real software from recordings, measure how faithful the copy is, and let agents practise on it.

    A new app: init, app-check, app-base, app-stores, then build. See the README, "Your own app"."""


@app.command()
def version() -> None:
    """Print the Dupe version."""
    typer.echo(__version__)


def save_report(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
