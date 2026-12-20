"""GUIDE.md: what the writer has to make, how it is judged, and what is watched in this application."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from dupe.app import AppSpec
from dupe.build.lint import IMPORTS

GUIDE = """# Write a dupe of {app}

A dupe is a small in-memory copy of a real application. Agents practise on it, so it must answer exactly like the real one.
You write the business rules in `dupe.py`. You cannot reach the real application; what is known about it is in this folder.

## The file to write
`dupe.py` holds exactly one subclass of `Replica` (see `runtime.py`, read it first) and any helpers it needs.

```python
from dupe.replica.runtime import Rejected, Replica, Reply

class Dupe(Replica):
    app_name = "{app}"
    uses_facts = True

    def routes(self):
        return [("POST", "/path/{{id}}/action", self.action)]   # handler gets the path parts, then the request body (a dict)
```

- `self.state[table]` is a list of rows: exactly the watched tables and columns listed below. Change these rows as the real app does.
- A handler returns the full answer (a dict) for status 200, `Reply(status, body)` for another success status, or raises
  `Rejected(status, type, message)`. A rejected request is undone completely. `keep=True` keeps what was changed before it.
- `self.hidden` is a dict for what the rules must remember but no watched table shows. It is undone and reset with the state.
- `self.seed` (read only, do not change it) holds facts about the untouched store: `self.seed["reads"]` maps each GET path to its first
  answer, `self.seed["rows"]` has the watched rows with all their columns, `self.seed["facts"]` has named values{facts}.
- {id_help} `self._now()` is the current time; `self._get`, `self._all` and `self._insert` find and add rows.
  Copy with `from dupe.plain import copy_plain`. `on_reset(templates)` runs after every reset.

## How it is judged
Recordings of the real app are replayed as short tests. In each test every request must match in all of these:
status, error type and text, changes to the watched rows, and **every value of the full answer**. {id_rule} Times the
app makes itself (now) only have to be times of today; any other date must be equal. A refused request answers `{error_shape}`; `error_body` already builds that. Whatever the real app does is right, even when it
looks like a bug. Hidden tests, partly from situations you have not seen, decide whether a version is accepted.

## Reading the observations
Answers are long and mostly repeat themselves, so each example lists only what differs from an answer you already have: `~` changed,
`+` added, `-` missing. "The first GET ..." is in `self.seed["reads"]`, so you can build answers from it the same way. {twins}
IDs are shown as symbols or numbered in order of appearance (`ordch_#1`), times the app made itself as <time> (other dates are shown, and must be equal). The complete answers are in answers/; open one only when the short form is not enough.

## Rules
- Find the rule behind the examples; never handle a single example. Prices, quantities and the number of orders or products
  differ between stores, and hidden tests use other combinations.
- No value of a store may be in the code (names, IDs, emails, addresses). Read them from the state or `self.seed`; `self.bindings` is not
  allowed either. The same goes for dates the app uses for "never": take them from an answer.
- Allowed imports: {imports}. No files, no network, no `getattr`, no `print`.
- If you must guess, choose the simplest rule that fits all examples, and mark it with a comment `GUESS`.

## How to work
{run_tests} (about {seconds} seconds). It checks the file, runs all known tests and prints the most important mistakes
with examples. Fix causes, not single tests, and run it again. Start with statuses and errors, then state, then full answers.
Use only the files in this folder.

## Operations
{operations}

## Watched tables
{tables}

## Stores
{stores}
"""


def _error_shape(app: AppSpec) -> dict[str, Any]:
    shape: dict[str, Any] = {}
    for path, word in ((app.error_type, "type"), (app.error_message, "message")):
        at, keys = shape, path.split(".") if path else []
        for k in keys[:-1]:
            at = at.setdefault(k, {})
        if keys:
            at[keys[-1]] = word
    return shape


def _ids(app: AppSpec) -> tuple[str, str]:
    """(how to make a new ID, when IDs count as equal)."""
    if app.ids.style == "serial":
        return ("`self._new_id(table)` gives the next number of that table, going on where the real database stood (a refused request still uses it "
                "up); `self._new_uuid()` makes a UUID.", "IDs are plain numbers and must be equal.")
    return ("`self._new_id(prefix)` makes an ID such as `prefix_01J...`.",
            "IDs count as equal when they stand for the same thing and have the same prefix.")


def _facts(app: AppSpec) -> str:
    def one(name: str, rule: dict[str, str]) -> str:
        each = f"for each row of {rule['each']} (key: its ID as text) " if "each" in rule else ""
        return f"`{name}` = {each}the answer to GET {rule['path']}" + (f" at {rule['value']}" if rule.get("value") else "")

    return f" ({'; '.join(one(n, r) for n, r in app.facts.items())})" if app.facts else ""


def _tables(app: AppSpec) -> str:
    return "\n".join(f"- `{t}`: {', '.join(ts.columns)} (row key: {', '.join(ts.key)})"
                     + (f"; only the newest version per {', '.join(ts.latest_version_of)} is visible" if ts.latest_version_of else "")
                     for t, ts in app.tables.items())


def _stores(app: AppSpec, stores: list[str]) -> str:
    out = []
    for s in stores:
        seed = json.loads((app.seeds_dir / f"{s}.json").read_text())
        out.append(f"- **{s}**: {seed.get('description', '')} Files: stores/{s}.state.json, stores/{s}.facts.json.\n  Symbols used in "
                   "the examples: " + ", ".join(f"{{{k}}} = {v}" for k, v in seed["bindings"].items()))
    return "\n".join(out)


def write_guide(file: Path, app: AppSpec, stores: list[str], twins: set[str], tests: int, script: bool) -> None:
    """`twins`: fields that only repeat their neighbour. `script`: the writer has a shell and tests with check.sh."""
    id_help, id_rule = _ids(app)
    operations = "\n".join(f"- `{o.method} {o.path}`" + (f" body `{json.dumps(o.body)}`" if o.body else "") + f" ({o.name})"
                           for o in app.operations.values())
    repeated = ("Fields starting with " + ", ".join(f"`{t}`" for t in sorted(twins)) + " that only repeat their neighbour are left out of the "
                "lists (look at one complete answer for their form).") if twins else ""
    file.write_text(GUIDE.format(
        app=app.name, facts=_facts(app), id_help=id_help, id_rule=id_rule, error_shape=json.dumps(_error_shape(app)), twins=repeated,
        imports=", ".join(sorted(IMPORTS - {"__future__"})), run_tests="Run `bash check.sh`" if script else "Use the tool `run_tests`",
        seconds=max(10, tests // 150), operations=operations, tables=_tables(app), stores=_stores(app, stores)), encoding="utf-8")
