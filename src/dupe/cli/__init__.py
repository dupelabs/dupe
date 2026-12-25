"""Dupe command-line interface.

    apps.py     a real app: check it, build its stores, record it
    build.py    build a dupe of an app and examine it
    bench.py    compare simulations with the real app, repair and measure them
    tasks.py    the agent tasks
    medusa.py   the Medusa test shop
"""

from dupe.cli import apps, bench, build, medusa, onboard, tasks  # noqa: F401  (each adds its commands)
from dupe.cli.root import app

__all__ = ["app"]
