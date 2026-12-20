"""The `dupe` command that every group of commands adds to."""

from __future__ import annotations

from pathlib import Path

import typer

from dupe import __version__

app = typer.Typer(help="Compile real software into conformance-verified environments.", no_args_is_help=True)


@app.callback()
def main() -> None:
    """Compile real software into conformance-verified environments."""


@app.command()
def version() -> None:
    """Print the Dupe version."""
    typer.echo(__version__)


def save_report(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
