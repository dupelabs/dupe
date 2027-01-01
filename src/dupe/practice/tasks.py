"""Tasks from recordings, for any app.

Every request in a recording that the real app accepted and that changed its tables becomes a task:

- it starts where that request started: the store, then the recorded requests before it, replayed (the agent does not see them);
- its goal is the change the real app made, said in words ("Add a tag named ..."), never the request that made it;
- it passes when the agent's requests change the app's tables in exactly that way, no more and no less.

So a task needs no one to write it, and its check comes from the real app itself.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from dupe.app import AppSpec, load_app
from dupe.conform.diff import diff
from dupe.contracts import Action, Trace
from dupe.symbols import bind_symbols
from dupe.traces.canonical import Canonicalizer, seed_labels
from dupe.traces.record import read_jsonl

NAMES = ("name", "title", "note", "display", "slug", "abbreviation", "email", "username", "code")  # what a person calls a row
TWIN = re.compile(r"\.\d+>$")  # the tie-break on the role name of a row that has an identical twin
QUIET = re.compile(r"(^|_)(group|user|household|tenant|workspace|owner|created_by|updated_by)_id$")  # context, not content


@dataclass
class Task:
    id: str
    app: str
    seed_id: str
    goal: str
    setup: list[dict[str, Any]]  # the recorded requests before this one, replayed at reset
    expect: list[str]  # the change, one line per row, as `changes()` writes it
    known: dict[str, str]  # symbols the agent may use -> what they name, e.g. {"list1x2": 'shopping list "Weekly"'}
    reference: dict[str, Any]  # the request the real app was sent: a way to solve it, never shown to the agent
    source: str = ""  # recording file and sequence
    naming: int = 1  # 2: things made during the task are named by their role too (see changes); 1: they all read "#"

    def actions(self) -> list[Action]:
        return [Action.model_validate(a) for a in self.setup]


# -- the check ------------------------------------------------------------------------------------------------------------

NAMING = 2  # how tasks made now name things; tasks made earlier keep theirs, so their expected changes still read the same


def changes(app: AppSpec, before: dict[str, list[dict]], after: dict[str, list[dict]], naming: int = NAMING) -> list[str]:
    """The change from one state to another, one sorted line per row. IDs that were there at the start are named by their
    role in that state, so the same change reads the same on the real app and on a copy. IDs made during the change are
    named by their role in the state after it (naming 2): two new lists that hold different items get different names, so
    putting each item in the other list is a different change. Naming 1, of tasks made before, calls every new ID "#"."""
    known = seed_labels(before, app.ids.full)
    names = dict(known)
    if naming >= 2:
        names.update({i: n.replace("<r:", "<new:") for i, n in seed_labels(after, app.ids.full).items() if i not in known})
    c = Canonicalizer(app.ids, premap=names)
    def hide(v: Any) -> Any:
        if isinstance(v, str) and app.ids.full.match(v):  # twins (rows alike in every way) share one name: either one will do
            return TWIN.sub(">", c.mapping.get(v, "#"))
        if isinstance(v, list):
            return [hide(x) for x in v]
        return v
    def hide_api(v: Any, field: str = "") -> Any:
        # API-only reads are made again on every reset: nested copies of other things carry their IDs, and the app stamps
        # its own times. Neither says anything about what a request did, so both are named the same way on every run.
        if API_TIMES.search(field) and isinstance(v, str) and v[:1].isdigit():
            return "<time>"
        if isinstance(v, dict):
            return {k: hide_api(x, k) for k, x in v.items()}
        if isinstance(v, list):
            return [hide_api(x) for x in v]
        return hide(v)

    lines = []
    for ch in diff(before, after, app.tables):
        if ch.table.startswith("api:"):
            fields = {f: [hide_api(x, f) for x in v] for f, v in sorted(ch.fields.items())}
            if ch.kind == "changed":
                fields = {f: v for f, v in fields.items() if v[0] != v[1]}  # only its own time moved: not a change
                if not fields:
                    continue
        else:
            fields = {f: [hide(x) for x in v] for f, v in sorted(ch.fields.items())}
        lines.append(f"{ch.kind} {ch.table} {json.dumps(hide(list(ch.key)), default=str)} {json.dumps(fields, default=str, sort_keys=True)}")
    return sorted(lines)


def verdict(task: Task, got: list[str]) -> tuple[bool, list[str]]:
    """Passed, and if not, what differs: lines the real app made that are missing, and lines that should not be there."""
    want, have = Counter(task.expect), Counter(got)
    if want == have:
        return True, []
    return False, [f"missing: {x}" for x in (want - have).elements()] + [f"extra: {x}" for x in (have - want).elements()]


# -- the goal, in words -----------------------------------------------------------------------------------------------

def _thing(table: str) -> str:
    if table.startswith("api:"):  # API-only: named by its read, /api/households/shopping/items -> item
        table = next((p for p in reversed(table[4:].split("/")) if p and "{" not in p), table).replace("-", "_")
    words = [w for w in table.split("_") if w not in ("multi", "purpose")] or table.split("_")
    words[-1] = words[-1][:-3] + "y" if words[-1].endswith("ies") else words[-1][:-1] if words[-1].endswith("s") and not words[-1].endswith("ss") else words[-1]
    return " ".join(words)


def _rows_by_id(state: dict[str, list[dict]]) -> dict[str, tuple[str, dict]]:
    return {str(r["id"]): (t, r) for t, rows in state.items() for r in rows if r.get("id") is not None}


def _called(table: str, row: dict) -> str:
    for n in NAMES:
        if row.get(n) not in (None, ""):
            return f'{_thing(table)} "{row[n]}"'
    return f"the {_thing(table)}"


def _value(app: AppSpec, v: Any, rows: dict[str, tuple[str, dict]]) -> str:
    if isinstance(v, str) and app.ids.full.match(v):
        return _called(*rows[v]) if v in rows else "the new one"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if v is None or v == "":
        return "empty"
    return json.dumps(v) if isinstance(v, str) else str(v)


# API-only apps: their answers carry what a database setup leaves out of [tables], in camelCase: times the app sets
# itself, IDs that are context, and nested copies of other things. A goal does not ask for them; the check still covers them.
API_TIMES = re.compile(r"^(created|updated|modified|deleted|update|date_?(created|updated|modified))(_?at|_?on)?$", re.I)
API_QUIET = re.compile(API_TIMES.pattern + r"|^(group|user|household|tenant|workspace|owner|createdBy|updatedBy)(Id|_id)$", re.I)


def _said(table: str, field: str, v: Any) -> bool:
    """Whether a goal mentions this field."""
    if table.startswith("api:") and (API_QUIET.search(field) or isinstance(v, dict) or
                                     (isinstance(v, list) and any(isinstance(x, (dict, list)) for x in v))):
        return False
    return True


def _shown(field: str, v: Any) -> bool:
    return field != "id" and not QUIET.search(field) and not field.endswith("_normalized") and v not in (None, "", [], {})


def _key(app: AppSpec, table: str) -> tuple[str, ...]:
    """A table's key; a read of an API-only app has no [tables] entry, and its rows are named by "id"."""
    return app.tables[table].key if table in app.tables else ("id",)


def _side_effect(app: AppSpec, ch: Any) -> bool:
    """Changes the app makes by itself: rows of a table that only links two others (a key of several columns), and rows
    whose only change is their place in a list. They are checked, but the goal does not ask for them."""
    return len(_key(app, ch.table)) > 1 or (ch.kind == "changed" and set(ch.fields) <= {"position"})


def _a(word: str) -> str:
    return ("an " if word[:1] in "aeiou" else "a ") + word


def describe(app: AppSpec, before: dict[str, list[dict]], after: dict[str, list[dict]]) -> str:
    rows, parts = _rows_by_id(before), []
    for ch in diff(before, after, app.tables):
        if _side_effect(app, ch):
            continue
        if ch.kind == "added":
            new = {f: v[1] for f, v in ch.fields.items()}
            said = [f"{f.replace('_id', '').replace('_', ' ')} {_value(app, v, rows)}" for f, v in new.items() if _shown(f, v) and _said(ch.table, f, v)]
            parts.append(f"add {_a(_thing(ch.table))}" + (" with " + ", ".join(said) if said else ""))
        elif ch.kind == "removed":
            old = next((r for r in before.get(ch.table, []) if [r.get(k) for k in _key(app, ch.table)] == list(ch.key)), {})
            parts.append(f"delete {_called(ch.table, old)}")
        else:
            old = next((r for r in before.get(ch.table, []) if [r.get(k) for k in _key(app, ch.table)] == list(ch.key)), {})
            said = [f"{f.replace('_id', '').replace('_', ' ')} to {_value(app, v[1], rows)}" for f, v in ch.fields.items()
                    if f != "id" and not f.endswith("_normalized") and _said(ch.table, f, v[1])]
            if said:
                parts.append(f"change {_called(ch.table, old)}: set " + ", ".join(said))
    text = "; ".join(parts)
    return text[:1].upper() + text[1:] + "." if text else ""


# -- making tasks -----------------------------------------------------------------------------------------------------

def _known(app: AppSpec, bindings: dict[str, str], state: dict[str, list[dict]]) -> dict[str, str]:
    rows = _rows_by_id(state)
    return {s: _called(*rows[v]) for s, v in sorted(bindings.items()) if v in rows}


def _odd(app: AppSpec, before: dict[str, list[dict]], after: dict[str, list[dict]]) -> bool:
    """A change that only a probe would ask for: a row given an empty name."""
    return any(ch.kind != "removed" and ch.fields.get(n, [None, None])[1] == "" for ch in diff(before, after, app.tables) for n in NAMES)


def tasks_from_trace(t: Trace, source: str, seed_bindings: dict[str, str]) -> list[Task]:
    app = load_app(t.app)
    out: list[Task] = []
    bindings = dict(seed_bindings)
    for i, s in enumerate(t.steps):
        if s.response.status < 400 and s.action.method != "GET":
            before, after = s.before.entities, s.after.entities
            expect = changes(app, before, after, NAMING)
            goal = describe(app, before, after)
            if expect and goal and not _odd(app, before, after):
                out.append(Task(
                    id=f"{t.app}-{t.seed_id}-{t.sequence_id}-{i}", app=t.app, seed_id=t.seed_id, goal=goal,
                    setup=[x.action.model_dump(exclude_defaults=True) for x in t.steps[:i]], expect=expect,
                    known=_known(app, bindings, before), reference=s.action.model_dump(exclude_defaults=True), source=source,
                    naming=NAMING))
        if s.response.status < 400:  # what the request named, for the tasks after it
            bind_symbols(bindings, s.action.bind, s.response.body)
    return out


def make_tasks(app_name: str, files: list[Path], per_kind: int = 6) -> list[Task]:
    """Tasks from the recordings in `files`, without repeats: one per distinct change, and at most `per_kind` per kind of
    request (a recording repeats the same kinds of request many times)."""
    app = load_app(app_name)
    found: list[Task] = []
    seen: set[str] = set()
    ids: set[str] = set()
    count: Counter[str] = Counter()
    for f in files:
        for t in read_jsonl(f):
            seed = json.loads((app.seeds_dir / f"{t.seed_id}.json").read_text())["bindings"]
            for task in tasks_from_trace(t, f"{f.name}:{t.sequence_id}", seed):
                kind = task.reference.get("label") or task.reference["method"] + " " + task.reference["path"]
                sig = kind + "\n" + "\n".join(task.expect)
                if sig in seen or task.id in ids or count[kind] >= per_kind:  # the same sequence can be in two files
                    continue
                seen.add(sig)
                ids.add(task.id)
                count[kind] += 1
                found.append(task)
    return found


def save_tasks(path: Path, tasks: list[Task]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(asdict(t)) + "\n" for t in tasks), encoding="utf-8")


def load_tasks(path: Path) -> list[Task]:
    return [Task(**json.loads(line)) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
