"""State as the app's own API shows it, for apps whose database Dupe cannot read (see docs/API-ONLY.md).

The app file names the reads:

    [observe]
    mode = "api"
    [[observe.reads]]
    kind = "food"
    path = "/api/foods"        # a list; `items` says where the list is in the answer (default: the answer, or its
    items = "items"            # "items" or "data")
    key = "id"                 # what names one item (default "id")
    [[observe.reads]]
    kind = "unit"
    path = "/api/units/{unit}" # no list: every known unit is read one by one

The result has the same shape as the database observation: "table" -> rows. A table is named after its read
("api:/api/foods"), a row is one item of the answer. Everything after observe (diffs, comparisons, tasks, exams) then
works unchanged. What the reads cannot show stays invisible; comparisons must report that as unverified, never as matched.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable

import httpx

from dupe.contracts import Observation
from dupe.symbols import dig

Get = Callable[[str, Any], tuple[int, Any]]  # (path, query) -> (status, answer); None for an answer that is not JSON
PLACEHOLDER = re.compile(r"\{(\w+)\}")


def kind_of_symbol(symbol: str) -> str:
    """The kind a bound symbol stands for: food_new1, food1x3 and food2 are foods."""
    return re.sub(r"(_new)?\d+(x\d+)?$", "", symbol)


def _items(answer: Any, where: str) -> list[Any]:
    if where:
        found = dig(answer, where)
    elif isinstance(answer, list):
        found = answer
    else:
        found = next((answer[k] for k in ("items", "data", "results") if isinstance(answer, dict) and isinstance(answer.get(k), list)),
                     [answer])
    return found if isinstance(found, list) else [found]


def _unordered(v: Any, ignore: tuple[str, ...]) -> Any:
    """Lists of things with IDs (a shopping list's items) sorted by what they say: the order of an answer is not state, as rows in
    a database have none. Differences in order are the answer comparison's business, not the state's."""
    if isinstance(v, dict):
        return {k: _unordered(x, ignore) for k, x in v.items() if k not in ignore}
    if isinstance(v, list):
        items = [_unordered(x, ignore) for x in v]
        if items and all(isinstance(x, dict) and "id" in x for x in items):
            items.sort(key=lambda x: (json.dumps(_without_ids(x), sort_keys=True, default=str), str(x["id"])))
        return items
    return v


def _without_ids(v: Any) -> Any:
    """What an item says apart from IDs. New things get different IDs on the real app and on a copy (random UUIDs), so
    sorting by ID would put the same items in different orders; their content sorts them the same way on both."""
    if isinstance(v, dict):
        return {k: _without_ids(x) for k, x in v.items() if k != "id" and not k.endswith(("Id", "_id"))}
    if isinstance(v, list):
        return [_without_ids(x) for x in v]
    return v


def _row(item: Any, ignore: tuple[str, ...], key: str) -> dict[str, Any]:
    """One item as a row; the diff names rows by "id", so another key (shortCode) is also given as id."""
    if not isinstance(item, dict):
        return {"id": item, "value": item}
    row = _unordered(item, ignore)
    if key in item:  # the key is never ignored, even when it differs between two identical creates: without it the
        row["id"] = item[key]  # diff cannot tell rows apart, and edits to all but one of them disappear
    return row


def http_get(http: httpx.Client, headers: Callable[[], dict[str, str]]) -> Get:
    """Reads from a running app."""
    def get(path: str, params: Any) -> tuple[int, Any]:
        r = http.get(path, params=params, headers=headers())
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, None
    return get


def copy_get(replica: Any) -> Get:
    """Reads from a copy, through the same requests as from the real app, so both are seen the same way."""
    from dupe.contracts import Action

    def get(path: str, params: Any) -> tuple[int, Any]:
        r = replica.call(Action(method="GET", path=path, params=params or {}))
        return r.status, r.body
    return get


def covers(reads: list[dict[str, Any]], fields: dict[str, set[str]], action: dict[str, Any]) -> bool:
    """Would the reads show what this write could change? Yes when a read covers the kind it writes to (its path, or the
    path the request is sent to, without the last {id}) and every field it sends is one that read shows. A write that is
    covered and showed no change changed nothing; one that sends a field no read shows may have changed it unseen."""
    path = action.get("path", "")
    body = action.get("body")
    sent = set().union(*[x.keys() for x in (body if isinstance(body, list) else [body]) if isinstance(x, dict)]) if body else set()
    for read in reads:
        base = PLACEHOLDER.sub("", read["path"]).rstrip("/")
        if (path == base or path.startswith(base + "/")) and sent <= fields.get(read["path"], set()):
            return True
    return False


class ApiObserver:
    def __init__(self, get: Get, reads: list[dict[str, Any]], ignore: tuple[str, ...] = ()):
        self.get, self.reads, self.ignore = get, reads, ignore
        self.fields: dict[str, set[str]] = {}  # read path -> every field its answers have shown (see covers)

    def observe(self, bindings: dict[str, str]) -> Observation:
        entities: dict[str, list[dict[str, Any]]] = {}
        complete = True
        for read in self.reads:
            table = f"api:{read['path']}"
            key = read.get("key", "id")
            names = PLACEHOLDER.findall(read["path"])
            if names:  # every known ID for each placeholder: one item (/foods/{food}), or a list under each parent
                from itertools import islice, product  # (/repos/{owner}/{repo}/labels: every owner and repo known)
                ends_in_item = read["path"].rstrip("/").endswith("}")
                kinds = [(read.get("kind") or n) if ends_in_item and n == names[-1] else n for n in names]
                ids = [sorted({v for s, v in bindings.items() if kind_of_symbol(s) == k}) for k in kinds]
                paths = []
                for combo in islice(product(*ids), 200):  # more than 200 parents would make every step slow
                    p = read["path"]
                    for n, v in zip(names, combo):
                        p = p.replace("{%s}" % n, v, 1)
                    paths.append(p)
            else:
                paths = [read["path"]]
            rows: list[dict[str, Any]] = []
            for path in paths:
                try:
                    status, answer = self.get(path, read.get("params"))
                except httpx.HTTPError:
                    complete = False
                    continue
                if status == 404 and names:
                    continue  # that one is gone: deleted things simply leave the table
                if status >= 400 or answer is None:
                    complete = False
                    continue
                found = [_row(item, self.ignore, key) for item in _items(answer, read.get("items", ""))]
                self.fields.setdefault(read["path"], set()).update(k for row in found for k in row)
                rows += found
            rows.sort(key=lambda row: str(row.get("id", "")))
            entities[table] = rows
        return Observation(entities=entities, complete=complete)
