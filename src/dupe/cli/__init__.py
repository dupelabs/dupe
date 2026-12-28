"""Dupe command-line interface. `dupe --help` shows the commands in this order:

    onboard.py  a new app: write its app file (init), make its stores and find what to watch (app-stores)
    apps.py     a real app: check it, save its base, build its stores, record it
    build.py    build a dupe of an app, examine it, DupeBench
    tasks.py    agents practising on a dupe (practice-run, serve-env), and the Medusa task suite
    bench.py    experiments: compare simulations with the real app, repair and measure them (Medusa)
    medusa.py   experiments: the Medusa test shop
"""

from dupe.cli import onboard, apps, build, practice, tasks, bench, medusa  # noqa: F401, I001  (each adds its commands; this order is the order in --help)
from dupe.cli.root import app

__all__ = ["app", "main"]


def main() -> None:
    """The `dupe` command: Dupe's own errors (an app that does not answer, a [reset] that fails, a broken app file) end
    with one plain line instead of a traceback. Anything else is a bug and keeps its traceback."""
    import sys

    from dupe.adapters.http_app import AppUnreachable
    from dupe.adapters.outside import OutsideStateError
    from dupe.app import AppFileError
    try:
        app()
    except (AppUnreachable, OutsideStateError, AppFileError) as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
