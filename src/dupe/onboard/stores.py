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
from dupe.onboard.draft import singular, toml_key, toml_value
from dupe.onboard.probe import NOISE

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
    return {kind_of(p) for p in op.placeholders if kind_of(p) in app.entities}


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
    for name in (kind + "s", kind, kind + "es", kind[:-1] + "ies" if kind.endswith("y") else "", f"{kind}_entity"):
        if name and name in tables:
            return name
    return None


def _value(vals: list[Any], store: int, n: int, leaf: bool) -> Any:
    """A value that the app should accept: the first of the list, made a little different per entity. A yes/no field is
    no, except on entities nothing else goes into: an archived project takes no tasks, a done task is still a task."""
    v = vals[0]
    if isinstance(v, bool):
        return leaf and (store + n) % 2 == 0
    if isinstance(v, str) and v and not re.search(r"@|\d{4}-\d\d-\d\d|nonsense", v):
        return f"{v} {store}.{n}"
    return v


def plan_store(d: HttpAppDriver, store: int, groups: int, existing: dict[str, list[str]], log: Log) -> dict[str, Any]:
    """One store plan, found by trying it on the app: a body the app refuses is retried with fewer fields."""
    app = d.app
    make = creators(app)
    order = _order({k: v for k, v in make.items()}, set(existing), app, log)
    d.db.restore(base_name(app.name))
    d._auth.clear()
    d.wait_ready()
    bindings = {f"{k}{i + 1}": v for k, ids in existing.items() for i, v in enumerate(ids)}
    d.bindings = dict(bindings)
    steps: list[dict[str, Any]] = []
    out_groups: list[dict[str, Any]] = []
    leaves = {k for k in order if not any(k in _needs(op, app) for op in make.values())}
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
                        choice[p] = _value(app.values[p], store, n, kind in leaves)
                else:
                    body = op.action(choice).body
                    step = _try(d, op, choice, body, sym)
                    if step:
                        steps.append(step)
                        made.append(sym)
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


def _try(d: HttpAppDriver, op: Operation, choice: dict[str, Any], body: Any, sym: str) -> dict[str, Any] | None:
    path = op.action(choice).path
    for b in bodies_to_try(body):
        a = Action(method=op.method, path=path, body=b, bind={sym: op.creates["path"]}, label="store")
        r = d.call(a)
        if 200 <= r.status < 300 and sym in d.bindings:
            return {"method": op.method, "path": path, "body": b, "bind": {sym: op.creates["path"]}}
    return None


def bodies_to_try(body: Any) -> list[Any]:
    """The body, then without one field, then with one field only, then with the IDs only: the first the app accepts wins."""
    if not isinstance(body, dict):
        return [body]
    ids = {k: v for k, v in body.items() if isinstance(v, str) and v.startswith("{")}
    plain = [k for k in body if k not in ids]
    out = [body] + [{k: v for k, v in body.items() if k != drop} for drop in plain]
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
    d.db.restore(base_name(app.name))
    make = creators(app)
    for kind in app.entities:
        table = _table_of(kind, all_tables)
        if not table:
            if kind not in make:
                log(f"  {kind}: no operation creates one and no table is called {kind}s; operations with {{{kind}}} will fail")
            continue
        rows = d.db.query(f'SELECT "id" FROM "{table}" ORDER BY "id" LIMIT 3')
        if rows:
            out[kind] = [str(r["id"]) for r in rows]
        if kind not in make:
            log(f"  {kind}: {len(rows)} from table {table} in the base state")
    return out


def plan_toml(plan: dict[str, Any]) -> str:
    out = [f"description = {toml_value(plan['description'])}", f"bindings = {toml_value(plan['bindings'])}"]
    for s in plan["steps"]:
        out += ["", "[[steps]]"] + [f"{toml_key(k)} = {toml_value(v)}" for k, v in s.items() if v is not None]
    for g in plan["groups"]:
        out += ["", "[[groups]]"] + [f"{toml_key(k)} = {toml_value(v)}" for k, v in g.items()]
    return "\n".join(out) + "\n"


# --- what to watch --------------------------------------------------------------------------------------------------

def all_rows(d: HttpAppDriver, tables: list[str]) -> dict[str, list[str]]:
    """Every row, with times the app makes itself and IDs of the app's form replaced, as recordings compare them."""
    from dupe.probe.postgres import normalize
    from dupe.traces.canonical import ISO_TS_PATTERN

    def plain(v: Any) -> Any:
        v = normalize(v)
        if isinstance(v, str) and (ISO_TS_PATTERN.match(v) or d.app.ids.full.match(v)):
            return "<made by the app>"
        return v

    out = {}
    for t in tables:
        rows = d.db.query(f'SELECT * FROM "{t}"')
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
            for t in tables:
                if after[0][t] != after[1][t]:
                    a = [json.loads(x) for x in after[0][t]]
                    b = [json.loads(x) for x in after[1][t]]
                    for ra, rb in zip(a, b):
                        restless.setdefault(t, set()).update(c for c in ra if ra.get(c) != rb.get(c))
            continue
        log(f"  {op.name}: skipped, the store has no {k}")
    return changed, restless, noisy


def set_ignored(text: str, fields: set[str]) -> str:
    """Write [responses] ignore into an app file, keeping what the file already lists."""
    import tomllib

    old = tomllib.loads(text).get("responses", {})
    keep = sorted(set(old.get("ignore", [])) | fields)
    if not keep:
        return text
    line = f"ignore = {toml_value(keep)}   # answer fields that differ between two identical requests (found by dupe app-stores)"
    if "[responses]" in text:
        start = text.index("[responses]")
        end = text.find("\n[", start + 1)
        block = text[start:end if end >= 0 else len(text)]
        lines = [x for x in block.split("\n") if not x.startswith("ignore")]
        lines.insert(1, line)
        return text[:start] + "\n".join(lines) + (text[end:] if end >= 0 else "")
    at = text.index("[tables]")
    return text[:at] + f"[responses]\n{line}\n\n" + text[at:]


def rewrite_tables(text: str, tables: dict[str, dict[str, Any]]) -> str:
    start = text.index("[tables]")
    end = text.index("\n[", start + 1)
    head = "[tables]   # the tables these operations change (found by `dupe app-stores`); times and secrets left out\n"
    return text[:start] + head + "\n".join(f"{toml_key(t)} = {toml_value(v)}" for t, v in tables.items()) + "\n" + text[end:]


def watched(found: dict[str, dict[str, Any]], changed: set[str], restless: dict[str, set[str]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for t in sorted(changed):
        info = found[t]
        cols = [c for c in info["columns"] if not NOISE.match(c) and c not in restless.get(t, set())]
        key = [k for k in info["key"] if k in cols]
        if not key:
            key = ["id"] if "id" in cols else [c for c in cols if c.endswith("_id")] or cols[:1]
        out[t] = {"columns": cols, **({"key": key} if key != ["id"] else {})}
    return out


__all__ = ["creators", "plan_store", "existing_ids", "plan_toml", "watch", "watched", "rewrite_tables", "singular"]
