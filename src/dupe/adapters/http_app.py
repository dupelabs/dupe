"""Driver for any HTTP app with a Postgres database, configured by its app file."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

import httpx

from dupe.app import AppSpec
from dupe.contracts import Action, Observation, Response
from dupe.probe.postgres import PgDatabase
from dupe.symbols import bind_symbols, dig, substitute
from dupe.traces.canonical import canonicalize


def load_seed_file(app: AppSpec, seed_id: str) -> dict[str, Any]:
    return json.loads((app.seeds_dir / f"{seed_id}.json").read_text())


class AppUnreachable(TimeoutError):
    """The app does not answer, or not in time."""


class HttpAppDriver:
    def __init__(self, app: AppSpec, timeout_s: float = 30.0) -> None:
        self.app = app
        self.bindings: dict[str, str] = {}
        # an API-only app ([observe] mode = "api") has no database Dupe can read or restore
        self.db = PgDatabase(app.setting("PG", app.database["admin_dsn"]), app.database["name"], app.tables) if app.database else None
        self.http = httpx.Client(base_url=app.setting("URL", app.http["base_url"]), timeout=timeout_s)
        self._auth: dict[str, dict[str, str]] = {}
        # API-only: what Dupe made in the app, so that a reset can take exactly that away again (and nothing else)
        self.ledger = app.root / ".created.json"
        self.created: list[list[str]] = json.loads(self.ledger.read_text()) if self.db is None and self.ledger.exists() else []

    # -- auth ------------------------------------------------------------
    def _headers(self, actor: str) -> dict[str, str]:
        rule = self.app.auth.get(actor)
        if rule is None:
            return {}
        if actor not in self._auth:
            if "sql" in rule:
                token = self.db.query(rule["sql"])[0][rule["token"]]
            elif "request" in rule:
                req = rule["request"]
                r = self.http.request(req["method"], req["path"], json=req.get("body"), data=req.get("form"))  # form: OAuth2 password logins
                r.raise_for_status()
                token = dig(r.json(), rule["token"])
            elif "token_env" in rule:  # a fixed token kept out of the app file
                if not os.environ.get(rule["token_env"]):
                    raise RuntimeError(f"auth.{actor}: the environment variable {rule['token_env']} is empty. Put {rule['token_env']}=<token> in ./.env "
                                       "(DUPE_APP_TOKEN is passed into the dupe container), or add -e NAME to the docker compose run")
                token = os.environ[rule["token_env"]]
            else:
                token = rule["token"]  # a fixed token
            self._auth[actor] = {rule["header"]: rule["value"].replace("{token}", str(token))}
        return self._auth[actor]

    # -- AppDriver ---------------------------------------------------------
    def restore(self, template: str) -> None:
        """The database back to a saved state, and what the app keeps outside it cleared ([reset] in the app file).
        An API-only app has no saved state to go back to: everything Dupe made in it is deleted instead (see take_back)."""
        if self.db is None:
            self.take_back()
            return
        self.db.restore(template)
        if self.app.reset:
            from dupe.adapters.outside import clear
            clear(self.app.reset)

    def reset(self, seed_id: str) -> None:
        if self.db is None:  # API-only: take back what Dupe made, then make the seed again with the requests of its plan
            self.take_back()
            self.bindings = {}
            self.play_plan(seed_id)
            self.wait_ready()
            return
        seed = load_seed_file(self.app, seed_id)
        self.restore(seed["template"])
        self.bindings = dict(seed["bindings"])
        for actor, rule in self.app.auth.items():
            if rule.get("after_reset"):  # the login is kept in the database that was just replaced
                self._auth.pop(actor, None)
        self.wait_ready()

    def wait_ready(self, timeout_s: float = 60.0) -> None:
        """After a DB swap the app reconnects lazily; wait until a read succeeds."""
        ready = self.app.http["ready"]
        deadline = time.monotonic() + timeout_s
        last = ""
        while time.monotonic() < deadline:
            try:
                actor = ready.get("actor", "admin")
                r = self.http.get(ready["path"], params=ready.get("params"), headers=self._headers(actor))
                if r.status_code == 401 and self.app.auth.get(actor, {}).get("after_reset"):
                    self._auth.pop(actor, None)
                if r.status_code == 200:
                    return
                last = f"HTTP {r.status_code}"
            except httpx.HTTPError as e:
                last = repr(e)
            time.sleep(0.25)
        raise AppUnreachable(f"{self.app.name} not ready after reset: GET {ready['path']} answered {last}; check [http] ready in the app file")

    def call(self, action: Action) -> Response:
        try:
            path = substitute(action.path, self.bindings)
            params = substitute(action.params, self.bindings)
            body = substitute(action.body, self.bindings, self.app.ids.numbers_in_body) if action.body is not None else None
        except KeyError as e:
            # An earlier step that should have created this entity failed; nothing is sent to the app.
            return Response(status=0, body={"message": str(e)}, error_type="dupe_unbound_symbol")
        try:
            r = self.http.request(action.method, path, params=params, json=body, headers=self._headers(action.actor))
        except httpx.TimeoutException:
            raise AppUnreachable(f"{action.method} {path} got no answer from {self.app.name} in time. If this happens right after a "
                                 "reset, the app may still hold its old database connections: add restart = true to [reset] "
                                 "in the app file (see 'State outside the database' in the README).") from None
        try:
            payload = r.json()
        except ValueError:
            payload = r.text
        error_type = self.app.error_of(payload)[0] if r.status_code >= 400 else None
        if r.status_code < 400:
            bind_symbols(self.bindings, action.bind, payload)
            if self.db is None and action.method == "POST":
                self._remember(path, payload)
        return Response(status=r.status_code, body=payload, error_type=error_type)

    # -- API-only reset ------------------------------------------------------
    def _remember(self, path: str, payload: Any) -> None:
        """A POST that made something: its ID goes in the ledger (written at once, so a crash leaks nothing)."""
        for op in self.app.operations.values():
            if op.method == "POST" and op.creates and re.fullmatch(re.sub(r"\\\{\w+\\\}", "[^/]+", re.escape(op.path)), path):
                try:
                    new_id = str(dig(payload, op.creates.get("path", "id")))
                except (KeyError, IndexError, TypeError, ValueError):
                    return  # nothing new (Mealie merges an equal shopping item into the one already there)
                self.created.append([op.creates["entity"], new_id])
                self.ledger.write_text(json.dumps(self.created))
                return

    def take_back(self) -> None:
        """Deletes everything Dupe made, newest first, through the app's own DELETE operations. Nothing else in the app
        is touched: an API-only app may be someone's real account. Something that cannot be deleted stops the reset,
        since every later comparison would start from the wrong state."""
        deletes = {op.path.rsplit("/", 1)[0]: op for op in self.app.operations.values()
                   if op.method == "DELETE" and re.search(r"/\{\w+\}$", op.path)}
        by_kind: dict[str, Any] = {}
        for op in self.app.operations.values():
            if op.method == "POST" and op.creates and op.path in deletes:
                by_kind[op.creates["entity"]] = deletes[op.path]
        todo, left = list(reversed(self.created)), []
        while todo:  # something still in use by another thing is refused; it goes once that thing has gone, in a later pass
            left = []
            for kind, new_id in todo:
                op = by_kind.get(kind)
                if op is None:
                    left.append([kind, new_id])
                    continue
                path = re.sub(r"\{\w+\}$", lambda _: new_id, op.path)
                try:
                    r = self.http.request("DELETE", path, headers=self._headers(op.actor))
                except httpx.TransportError:  # the app dropped the connection (after a request that crashed it): try again next pass
                    left.append([kind, new_id])
                    continue
                if r.status_code >= 400 and r.status_code != 404:  # 404: gone already (deleted by a run, or with its parent)
                    # some apps refuse to delete what is gone with another code (Mealie: 400 for a tag); a GET of it tells
                    try:
                        gone = self.http.request("GET", path, headers=self._headers(op.actor)).status_code == 404
                    except httpx.TransportError:
                        gone = False
                    if not gone:
                        left.append([kind, new_id])
            if len(left) == len(todo):
                break
            todo = left
        self.created = left[::-1]
        self.ledger.write_text(json.dumps(self.created))
        if left:
            from dupe.app import AppFileError
            raise AppFileError(f"{self.app.name}: {len(left)} things Dupe made could not be deleted ({', '.join(k for k, _ in left[:5])}); "
                               "the app file needs a DELETE operation for each kind a POST creates (path ending in /{id}). "
                               f"They are listed in {self.ledger}")

    def play_plan(self, seed_id: str) -> None:
        """The seed made again, by the requests `dupe app-stores` found for it (seeds/<id>.plan.toml)."""
        import tomllib
        plan = tomllib.loads((self.app.seeds_dir / f"{seed_id}.plan.toml").read_text())
        self.bindings = {k: str(v) for k, v in plan.get("bindings", {}).items()}  # what the app had before Dupe came
        for step in plan.get("steps", []):
            action = Action(method=step["method"], path=step["path"], params=step.get("params", {}), body=step.get("body"),
                            actor=step.get("actor", "admin"), bind=step.get("bind", {}), label="seed")
            r = self.call(action)
            if not 200 <= r.status < 300:
                raise RuntimeError(f"seed {seed_id}: {action.method} {action.path} was refused ({r.status}): {str(r.body)[:300]}")

    def observe(self) -> Observation:
        if self.app.observe.get("mode") == "api":  # state as the app's API shows it, not its database
            from dupe.adapters.api_observe import ApiObserver, http_get
            reads = self.app.observe.get("reads", [])
            return ApiObserver(http_get(self.http, lambda: self._headers("admin")), reads, self.app.ignore_fields).observe(self.bindings)
        return Observation(entities=self.db.observe())

    def settle(self, timeout_s: float = 2.0, interval_s: float = 0.15) -> None:
        """Wait until two consecutive observations are identical (async effects done) or time out."""
        deadline = time.monotonic() + timeout_s
        look = (lambda: self.observe().entities) if self.db is None else self.db.observe  # API-only: settle on what the reads show
        prev = canonicalize(look(), self.app.ids)
        while time.monotonic() < deadline:
            time.sleep(interval_s)
            cur = canonicalize(look(), self.app.ids)
            if cur == prev:
                return
            prev = cur


def save_seed_state(driver: HttpAppDriver, seed_id: str) -> Path:
    """The real seed state, the starting state of every replica."""
    driver.reset(seed_id)
    path = driver.app.seeds_dir / f"{seed_id}.state.json"
    from dupe.onboard.probe import scrub
    path.write_text(json.dumps({t: scrub(rows) for t, rows in driver.observe().entities.items()}, indent=1, default=str) + "\n")
    return path


def ask_fact(driver: Any, rule: dict[str, str], rows: dict[str, list[dict[str, Any]]]) -> Any:
    """The answer to a GET, or the part of it at `value`. With `each` (a watched table) the path is asked once per row of that
    table, `{id}` being its ID: ID -> answer, without the rows for which the app refuses."""
    def ask(path: str) -> tuple[bool, Any]:
        r = driver.call(Action(method="GET", path=path, label="fact"))
        ok = 200 <= r.status < 300
        return ok, (dig(r.body, rule["value"]) if ok and rule.get("value") else r.body)

    if "each" not in rule:
        ok, answer = ask(rule["path"])
        if not ok:
            raise RuntimeError(f"fact {rule['path']} was refused: {answer}")
        return answer
    answers = {str(row["id"]): ask(rule["path"].replace("{id}", str(row["id"]))) for row in rows[rule["each"]]}
    return {k: answer for k, (ok, answer) in answers.items() if ok}


def save_seed_facts(driver: HttpAppDriver, seed_id: str) -> Path:
    """What a dupe may know about a seed besides its state, collected the same way for every app:
    reads = the answer to every GET operation on the untouched seed, rows = all columns of the watched rows,
    facts = the values named in the app file."""
    from itertools import product

    app = driver.app
    driver.reset(seed_id)
    seed = load_seed_file(app, seed_id)
    groups = seed.get("groups", [])
    symbols = {k: list(dict.fromkeys([*(x for g in groups for v in [g.get(k, [])] for x in ([v] if isinstance(v, str) else v)),
                                      *(x for x in app.entities[k] if x in driver.bindings)])) for k in app.entities}
    reads: dict[str, Any] = {}
    for op in app.operations.values():
        if op.method != "GET":
            continue
        for combo in product(*[symbols.get(p, []) for p in op.placeholders]):
            action = op.action(dict(zip(op.placeholders, combo)))
            r = driver.call(action)
            if r.status < 400:
                reads[substitute(action.path, driver.bindings)] = r.body
    rows = driver.db.full_rows() if driver.db is not None else driver.observe().entities  # API-only: rows as the reads show them
    facts = {name: ask_fact(driver, rule, rows) for name, rule in app.facts.items()}
    path = app.seeds_dir / f"{seed_id}.facts.json"
    from dupe.onboard.probe import scrub
    kept = {"reads": {p: scrub(b) for p, b in reads.items()}, "rows": {t: scrub(r) for t, r in rows.items()}, "facts": scrub(facts)}
    path.write_text(json.dumps({**kept, **({"last_numbers": driver.db.last_numbers()} if app.ids.style == "serial" and driver.db is not None else {})},
                               indent=1, default=str) + "\n")  # default=str: an IP address or any other Postgres type
    return path
