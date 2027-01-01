"""Stores and watched tables for a new app, without hand work.

Stores are made through the app's own create operations, in the order their paths need (a project before its tasks).
Kinds that no operation creates, such as users, are taken from rows the base state already has.
Then every operation is sent twice from the same store: the tables that change are the ones to watch, and columns
that differ between the two runs (times, random tokens) are left out, because no copy could predict them.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable

from dupe.adapters.http_app import HttpAppDriver
from dupe.adapters.seeding import base_name
from dupe.app import AppSpec, Operation, kind_of
from dupe.contracts import Action
from dupe.onboard.draft import singular
from dupe.onboard.probe import table_entry

Log = Callable[[str], None]


def creators(app: AppSpec) -> dict[str, Operation]:
    """For each entity kind, the simplest operation that creates one."""
    found: dict[str, Operation] = {}
    for op in app.operations.values():
        if op.creates and op.method != "GET":
            kind = op.creates["entity"]
            cur = found.get(kind)
            if cur is None or (len(_needs(op, app)), len(op.path)) < (len(_needs(cur, app)), len(cur.path)):
                found[kind] = op
    return found


def _needs(op: Operation, app: AppSpec) -> set[str]:
    """Kinds that must exist first. A kind that comes with another one's answer (a repository's owner) needs that one."""
    comes_with = {x: o.creates["entity"] for o in app.operations.values() if o.creates for x in o.creates.get("also", {})}
    own = op.creates["entity"] if op.creates else None
    return {comes_with.get(k, k) for p in op.placeholders if (k := kind_of(p)) in app.entities} - {own}


def _order(make: dict[str, Operation], have: set[str], app: AppSpec, log: Log) -> list[str]:
    order: list[str] = []
    left = dict(make)
    while left:
        ready = [k for k, op in left.items() if _needs(op, app) <= set(order) | have]
        if not ready:
            for k, op in left.items():
                log(f"  {k}: cannot be created, it needs {sorted(_needs(op, app) - set(order) - have)} first")
            break
        for k in sorted(ready):
            order.append(k)
            del left[k]
    return order


def _table_of(kind: str, tables: list[str]) -> str | None:
    """The table that holds one kind: users or user for "user", categories for "category"."""
    return next((t for t in sorted(tables, key=len) if singular(t) == kind or t == f"{kind}_entity"), None)


def _value(vals: list[Any], store: int, n: int, leaf: bool, exact: bool = False) -> Any:
    """A value that the app should accept: the first of the list, made a little different per entity. A yes/no field is
    no, except on entities nothing else goes into: an archived project takes no tasks, a done task is still a task.
    Fields listed in [stores] exact keep their value as written (a branch name, a language)."""
    v = vals[0]
    if isinstance(v, bool):
        return leaf and (store + n) % 2 == 0
    if exact:
        return v
    fixed = "nonsense" in vals or re.fullmatch(r"#?[0-9a-fA-F]{3,8}", str(v)) or re.search(r"@|://|\d{4}-\d\d-\d\d|nonsense", str(v))
    if isinstance(v, str) and v and not fixed:  # never a color, link, date, address or one of a fixed list of values
        return f"{v} {store}.{n}"
    return v


def plan_store(d: HttpAppDriver, store: int, groups: int, existing: dict[str, list[str]], log: Log) -> dict[str, Any]:
    """One store plan, found by trying it on the app: a body the app refuses is retried with fewer fields."""
    app = d.app
    make = creators(app)
    order = _order({k: v for k, v in make.items()}, set(existing), app, log)
    d.restore(base_name(app.name))
    d._auth.clear()
    d.wait_ready()
    bindings = {f"{k}{i + 1}": v for k, ids in existing.items() for i, v in enumerate(ids)}
    d.bindings = dict(bindings)
    steps: list[dict[str, Any]] = []
    out_groups: list[dict[str, Any]] = []
    leaves = {k for k in order if not any(k in _needs(op, app) for op in make.values())}
    exact = set(app.exact_values) | {  # [stores] exact may name a value ("tag") or a body field that uses one ("tags")
        m.group(1) for op in app.operations.values() if isinstance(op.body, dict) for k, v in op.body.items()
        if k in app.exact_values for m in re.finditer(r"\{(\w+)\}", json.dumps(v))}
    n = 0
    for g in range(groups):
        group: dict[str, Any] = {k: f"{k}{(g % len(ids)) + 1}" for k, ids in existing.items() if ids}
        for kind in order:
            op = make[kind]
            made = []
            for _ in range(2 if kind in leaves else 1):
                n += 1
                sym = f"{kind}{store}x{n}"
                choice: dict[str, Any] = {}
                for p in op.placeholders:
                    k = kind_of(p)
                    if k in app.entities:
                        pool = group.get(k)
                        pool = pool if isinstance(pool, list) else [pool] if pool else []
                        if not pool:
                            break
                        choice[p] = pool[1 if p.endswith("_2") and len(pool) > 1 else 0]
                    else:
                        choice[p] = _value(app.values[p], store, n, kind in leaves, p in exact)
                else:
                    body = op.action(choice).body
                    also = {f"{x}{store}x{n}": path for x, path in op.creates.get("also", {}).items()}
                    step, refusal = _try(d, op, choice, body, sym, also)
                    if step:
                        steps.append(step)
                        made.append(sym)
                        for x_sym in also:
                            group[re.sub(r"\d+x\d+$", "", x_sym)] = x_sym
                    else:
                        log(f"  {kind}: {op.method} {op.action(choice).path} was refused every way it was tried; the app said {refusal}")
                    continue
                log(f"  {kind}: no {k} in this group to put it in")
            if made:
                group[kind] = made if len(made) > 1 else made[0]
            elif kind in existing and existing[kind]:
                log(f"  {kind}: the app refused every way of creating one; using one the base state has")
        out_groups.append(group)
    made = [re.sub(r"\d+x\d+$", "", next(iter(s["bind"]))) for s in steps]
    kinds = ", ".join(f"{made.count(k)} {k}" for k in order if made.count(k))
    kinds += "".join(f", {len(ids)} {k} from the base state" for k, ids in existing.items() if k not in made)
    return {"description": f"Made by dupe app-stores: {groups} groups; {kinds}.", "bindings": bindings,
            "steps": steps, "groups": out_groups}


def _try(d: HttpAppDriver, op: Operation, choice: dict[str, Any], body: Any, sym: str,
         also: dict[str, str] | None = None) -> tuple[dict[str, Any] | None, str]:
    """The step that created one, or None and the app's last answer (status and its error text), to show what it refused.
    `also` names more of the answer, such as the new repository's owner."""
    path = op.action(choice).path
    bind = {sym: op.creates["path"], **(also or {})}
    refusal = ""
    for b in bodies_to_try(body):
        a = Action(method=op.method, path=path, body=b, bind=bind, label="store")
        r = d.call(a)
        if 200 <= r.status < 300 and sym in d.bindings:
            return {"method": op.method, "path": path, "body": b, "bind": bind}, ""
        if not refusal:  # the answer to the full body says what is wrong; later tries leave fields out and say less
            _, text = d.app.error_of(r.body)
            refusal = f"{r.status} {str(text if text is not None else r.body)[:300]}, to body {json.dumps(b, default=str)[:300]}"
            if 200 <= r.status < 300:
                refusal += f" (answered, but {op.creates['path']!r} was not in the answer: check creates.path)"
    return None, refusal or "none"


def slug(v: Any) -> Any:
    """Plain strings as names that most apps accept: no spaces or symbols ("Example name 1.2" -> "example-name-1.2")."""
    if isinstance(v, dict):
        return {k: slug(x) for k, x in v.items()}
    if isinstance(v, list):
        return [slug(x) for x in v]
    if isinstance(v, str) and not v.startswith("{") and not re.search(r"@|://|\d{4}-\d\d-\d\d", v):
        return re.sub(r"[^a-z0-9._-]+", "-", v.lower()).strip("-") or v
    return v


def bodies_to_try(body: Any) -> list[Any]:
    """The body; then with names that have no spaces or symbols; then without one field, with one field only, and with the
    IDs only: the first the app accepts wins."""
    if not isinstance(body, dict):
        return [body]
    first, body = body, slug(body)
    ids = {k: v for k, v in body.items() if isinstance(v, str) and v.startswith("{")}
    plain = [k for k in body if k not in ids]
    out = [first, body] + [{k: v for k, v in body.items() if k != drop} for drop in plain]
    out += [{**ids, k: body[k]} for k in plain] + [ids]
    seen, unique = set(), []
    for b in out:
        key = json.dumps(b, sort_keys=True, default=str)
        if key not in seen:
            seen.add(key)
            unique.append(b)
    return unique


def existing_ids(d: HttpAppDriver, all_tables: list[str], log: Log) -> dict[str, list[str]]:
    """IDs of the base state for kinds that no operation creates (users, say)."""
    app = d.app
    out: dict[str, list[str]] = {}
    d.restore(base_name(app.name))
    make = creators(app)
    comes_with = {x for o in app.operations.values() if o.creates for x in o.creates.get("also", {})}
    if d.db is None:  # API-only: the IDs the app's own lists show
        seen = d.observe().entities
        reads = {r.get("kind"): f"api:{r['path']}" for r in app.observe.get("reads", []) if "{" not in r["path"]}
        for kind in app.entities:
            rows = [str(r["id"]) for r in seen.get(reads.get(kind, ""), []) if isinstance(r, dict) and "id" in r][:3]
            if rows:
                out[kind] = rows
            elif kind not in make and kind not in comes_with:
                log(f"  {kind}: no operation creates one and no read lists them; operations with {{{kind}}} will fail")
            if kind not in make and rows:
                log(f"  {kind}: {len(rows)} from the app's list as it is now")
        return out
    for kind in app.entities:
        table = _table_of(kind, all_tables)
        if not table:
            if kind not in make and kind not in comes_with:
                log(f"  {kind}: no operation creates one and no table is called {kind}s; operations with {{{kind}}} will fail")
            continue
        rows = d.db.query(f'SELECT "id" FROM "{table}" ORDER BY "id" LIMIT 3')
        if rows:
            out[kind] = [str(r["id"]) for r in rows]
        if kind not in make:
            log(f"  {kind}: {len(rows)} from table {table} in the base state")
    return out


# --- what to watch --------------------------------------------------------------------------------------------------

def all_rows(d: HttpAppDriver, tables: list[str]) -> dict[str, list[str]]:
    """Every row, with times the app makes itself and IDs of the app's form replaced, as recordings compare them."""
    from dupe.probe.postgres import normalize
    from dupe.traces.canonical import ISO_TS_PATTERN

    def plain(v: Any) -> Any:
        v = normalize(v)
        if isinstance(v, str) and (ISO_TS_PATTERN.match(v) or d.app.ids.full.match(v)):
            return "<made by the app>"
        if d.db is None and isinstance(v, dict):  # API-only: an answer nests other things (the food of an item), whose IDs are new
            return {k: plain(x) for k, x in v.items()}  # after every reset, as the reset makes them again
        if d.db is None and isinstance(v, list):
            return [plain(x) for x in v]
        return v

    out = {}
    seen = d.observe().entities if d.db is None else {}  # API-only: rows as the reads show them
    for t in tables:
        rows = seen.get(t, []) if d.db is None else d.db.query(f'SELECT * FROM "{t}"')
        out[t] = sorted(json.dumps({k: plain(v) for k, v in r.items()}, sort_keys=True, default=str) for r in rows)
    return out


def watch(d: HttpAppDriver, seed_id: str, tables: list[str], log: Log) -> tuple[set[str], dict[str, set[str]], set[str]]:
    """(tables some operation changes, columns per table that differ when the same request is sent twice, answer fields
    that differ when the same request is sent twice: a quoted clock or a random token, which no copy can predict)."""
    from dupe.conform.bodies import IdMap, differences
    from dupe.explore.smart import seed_groups

    app = d.app
    seed = json.loads((app.seeds_dir / f"{seed_id}.json").read_text())
    groups, shared = seed_groups(app, seed)
    g = {**shared, **groups[0]}
    changed: set[str] = set()
    restless: dict[str, set[str]] = {}
    noisy: set[str] = set()
    results: dict[str, tuple[str, int, set[str], Any]] = {}

    def twice(action: Action) -> None:
        bodies = []
        for _ in range(2):
            d.reset(seed_id)
            bodies.append(d.call(action).body)
        noisy.update(p for p, _, _ in differences(*bodies, IdMap(app.ids, app.time_fields)))
    for op in app.operations.values():
        if op.method == "GET":
            continue
        choice: dict[str, Any] = {}
        for p in op.placeholders:
            k = kind_of(p)
            if k in app.entities:
                pool = g.get(k) or []
                if not pool:
                    break
                choice[p] = pool[1 if p.endswith("_2") and len(pool) > 1 else 0]
            else:
                choice[p] = app.values[p][0]
        else:
            wrong = {p: (app.values[p][-1] if p in app.values else v) for p, v in choice.items()}
            twice(op.action(wrong))  # a refused request: its error may quote things no copy can know
            after, answers = [], []
            action = op.action(choice)
            d.reset(seed_id)  # a refused request changes nothing, so the next body is tried without another reset
            for b in bodies_to_try(action.body) if op.method != "DELETE" else [action.body]:
                r = d.call(Action(method=action.method, path=action.path, body=b, actor=action.actor, label="watch"))
                if 200 <= r.status < 300:
                    action = Action(method=action.method, path=action.path, body=b, actor=action.actor, label="watch")
                    break
            for _ in range(2):
                d.reset(seed_id)
                before = all_rows(d, tables)
                r = d.call(action)
                answers.append(r.body)
                d.settle(2.0)
                now = all_rows(d, tables)
                after.append(now)
                diff = {t for t in tables if now[t] != before[t]}
                changed |= diff
            noisy.update(p for p, _, _ in differences(*answers, IdMap(app.ids, app.time_fields)))
            log(f"  {op.name}: {r.status}, changes {', '.join(sorted(diff)) or 'nothing'}")
            results[op.name] = (op.method, r.status, diff, r.body)
            for t in tables:
                if after[0][t] != after[1][t]:
                    a = [json.loads(x) for x in after[0][t]]
                    b = [json.loads(x) for x in after[1][t]]
                    for ra, rb in zip(a, b):
                        restless.setdefault(t, set()).update(c for c in ra if ra.get(c) != rb.get(c))
            continue
        log(f"  {op.name}: skipped, the store has no {k}")
    # tables that every request changes (a token's "last used") say nothing about what a request does
    everywhere = set.intersection(*(diff for _, _, diff, _ in results.values())) if results else set()
    for name, (method, status, diff, answer) in results.items():
        if method == "GET":
            continue
        if status >= 400:
            _, text = app.error_of(answer)
            log(f"  {name}: refused on the store ({status}: {str(text if text is not None else answer)[:200]}); "
                "if it needs something the store does not have (a parent with no children left), leave it out")
        elif not diff - everywhere:
            set_aside = f" (it changed {', '.join(sorted(diff))}, but every request changes that, so it says nothing)" if diff else ""
            log(f"  {name}: answered {status} but changed no table{set_aside}: its body or path is probably wrong"
                + ("; or the read that shows it is missing from [observe] reads" if d.db is None and not diff else ""))
    return changed, restless, noisy


def watched(found: dict[str, dict[str, Any]], changed: set[str], restless: dict[str, set[str]]) -> dict[str, dict[str, Any]]:
    """The tables to watch: those some operation changed, without columns that change by themselves."""
    logs = re.compile(r"audit|logentry|(^|_)activity$|(^|_)revisions?$|(^|_)logs?$", re.I)  # every request writes there
    return {t: table_entry(found[t], restless.get(t, set())) for t in sorted(changed) if not logs.search(t)}


