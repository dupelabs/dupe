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

__all__ = ["app"]
