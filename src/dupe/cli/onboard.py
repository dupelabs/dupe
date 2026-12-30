"""`dupe init`: a first app file for a new app, from its API description, its database and the running app."""

from __future__ import annotations

import json
import re

import typer

from dupe.cli.root import app


def _login(url: str, path: str, body: str, token_path: str, form: bool = False) -> tuple[str, str]:
    """(the token, where it is in the answer): the given path, or the first field that looks like a token."""
    import httpx

    from dupe.symbols import dig

    sent = json.loads(body)
    r = httpx.post(url.rstrip("/") + path, **({"data": sent} if form else {"json": sent}), timeout=30)
    if r.status_code >= 400:
        raise typer.BadParameter(f"login at {path} answered {r.status_code}: {r.text[:200]}")
    answer = r.json()
    try:
        return str(dig(answer, token_path)), token_path
    except (KeyError, IndexError, TypeError, ValueError):
        found = _find_token(answer)
        if found:
            typer.echo(f"  the login's token is at {found[0]}; using that (--token-path {found[0]})")
            return found[1], found[0]
        keys = list(answer) if isinstance(answer, dict) else type(answer).__name__
        raise typer.BadParameter(f"the login answered without {token_path!r}; its keys are {keys}. "
                                 "Give --token-path as a dotted path, such as data.access_token") from None


def _find_token(v: object, path: str = "") -> tuple[str, str] | None:
    """The first field that looks like a login token, at most two levels in: token, access_token, jwt, accessToken."""
    if isinstance(v, dict) and path.count(".") < 2:
        for k, x in v.items():
            here = f"{path}.{k}" if path else str(k)
            if isinstance(x, str) and re.fullmatch(r"(access_?)?token|jwt|bearer|auth_?token", str(k), re.I):
                return here, x
        for k, x in v.items():
            found = _find_token(x, f"{path}.{k}" if path else str(k))
            if found:
                return found
    return None


@app.command("init", rich_help_panel="Set up an app")
def init(name: str,
         spec: str = typer.Option(..., help="The app's OpenAPI 3 or Swagger 2.0 description: a file or a URL (JSON or YAML)."),
         url: str = typer.Option(..., help="Where the running app answers, as seen from where Dupe runs."),
         dsn: str = typer.Option("", help="Postgres DSN to the maintenance database (postgres), with rights to create databases."),
         db: str = typer.Option("", help="The app's database name."),
         no_database: bool = typer.Option(False, "--no-database", help="An app whose database Dupe cannot read: observe it through its own GET requests. Resets delete only what Dupe made, so the app is never wiped."),
         include: list[str] = typer.Option([], help="Keep only paths that start with this (after the common prefix, such as /api/v1); end it with $ for that one path only; repeatable."),
         exclude: list[str] = typer.Option([], help="Leave out paths that contain this; repeatable."),
         header: str = typer.Option("Authorization", help="The header that carries the login."),
         value: str = typer.Option("Bearer {token}", help="The header's value; {token} is replaced."),
         token: str = typer.Option("", help="A fixed token for a local test instance (written into app.toml; see --token-env)."),
         token_env: str = typer.Option("", help="Or: the environment variable that holds the token (app.toml keeps only its name). DUPE_APP_TOKEN in ./.env reaches the container by itself; for another name add -e NAME to docker compose run."),
         login_path: str = typer.Option("", help="Or: a path that answers a login with a token, such as /api/v1/login."),
         login_body: str = typer.Option("", help="The login's JSON body."),
         login_form: bool = typer.Option(False, help="Send the login body as a form (OAuth2 password logins), not as JSON."),
         token_path: str = typer.Option("token", help="Where the token is in the login's answer."),
         force: bool = typer.Option(False, help="Replace an existing app file.")) -> None:
    """Write apps/<name>/app.toml from the app's API description, database and answers. Check the GUESS lines after."""
    import httpx

    from dupe.app import apps_dir, parse_app
    from dupe.onboard import draft as D
    from dupe.onboard import probe as P
    from dupe.onboard.spec import load, parse

    target = apps_dir() / name / "app.toml"
    if target.exists() and not force:
        raise typer.BadParameter(f"{target} exists; add --force to replace it")
    login_headers: dict[str, str] = {}  # some apps describe more to a logged-in user (Directus: your own collections)
    if login_path:
        got, token_path = _login(url, login_path, login_body or "{}", token_path, login_form)
        login_headers = {header: value.replace("{token}", got)}
    elif token:
        login_headers = {header: value.replace("{token}", token)}
    s = parse(load(spec, login_headers or None))
    ops = D.select(s, include, exclude)
    if not ops:
        raise typer.BadParameter("no operation is left after --include and --exclude")
    d = D.draft(ops)
    notes: list[str] = [f"From {len(ops)} of the {len(s.ops)} operations in the description ({s.title or 'untitled'} {s.version})."]

    settings: dict[str, dict] = {"http": {"base_url": url}}
    lists = sorted((p for op in ops if op.method == "GET" and "{" not in (p := D.fill_versions(op))), key=len)  # a plain list
    settings["http"]["ready"] = {"path": lists[0] if lists else "/"}
    auth: dict[str, str] = {}
    if login_path:
        sent = json.loads(login_body or "{}")
        settings["auth.admin"] = {"request": {"method": "POST", "path": login_path, ("form" if login_form else "body"): sent},
                                  "token": token_path, "header": header, "value": value, "after_reset": True}
        auth = login_headers  # logged in once, above
    elif token_env:
        import os
        if not os.environ.get(token_env):
            raise typer.BadParameter(f"the environment variable {token_env} is empty inside the Dupe container. Put DUPE_APP_TOKEN=<token> in "
                                     f"./.env and use --token-env DUPE_APP_TOKEN, or add -e {token_env} to the docker compose run command")
        settings["auth.admin"] = {"token_env": token_env, "header": header, "value": value}
        auth = {header: value.replace("{token}", os.environ[token_env])}
    elif token:
        settings["auth.admin"] = {"token": token, "header": header, "value": value}
        auth = {header: value.replace("{token}", token)}
        notes.append("The token is written in app.toml: keep the file private, or use --token-env instead.")
    else:
        notes.append("No login given: every request is sent without one. Add [auth.admin] if the app needs it.")

    tables: dict[str, dict] = {}
    if no_database:
        settings["observe"] = {"mode": "api", "reads": D.api_reads(d, ops)}
        notes.append(f"API-only: observed through {len(settings['observe']['reads'])} reads, no database. Writes no read shows are "
                     "reported as unverified, never as matched.")
        from dupe.adapters.api_observe import _items
        samples: list[str] = []
        for read in settings["observe"]["reads"]:  # the form of IDs, from the lists the app answers
            if "{" not in read["path"]:
                try:
                    r = httpx.get(url.rstrip("/") + read["path"], headers=auth, timeout=30)
                    samples += [str(i["id"]) for i in _items(r.json(), "") if isinstance(i, dict) and "id" in i][:5]
                except (httpx.HTTPError, ValueError):
                    continue
        ids = P.style_of_ids(samples)
        if ids.pop("# GUESS", None):
            notes.append("GUESS [ids]: the app's lists were empty, so the form of IDs could not be seen.")
        settings["ids"] = ids
    elif dsn and db:
        settings["database"] = {"admin_dsn": dsn, "name": db}
        found = P.db_tables(dsn, db)
        tables = P.pick_tables(found, list(d.entities))
        ids = P.id_style(dsn, db, {t: found[t] for t in tables})
        if ids.pop("# GUESS", None):
            notes.append("GUESS [ids]: the tables were empty, so the form of IDs could not be seen.")
        settings["ids"] = ids
        real = P.real_values(dsn, db, found, d.values)
        d.values.update(real)
        if real:
            notes.append(f"Real values from the database for {', '.join(real)}: they must name something that exists.")
        notes.append(f"{len(tables)} of the {len(found)} tables in the database are watched.")
    else:
        notes.append("No database given: add [database] and [tables] before recording.")

    item = next((op for op in d.operations if op["method"] == "GET" and "{" in op["path"]), None)
    if item:
        made_up = "999999" if settings.get("ids", {}).get("style", "serial") == "serial" else "7d4c3f0e-1b2a-4c5d-8e9f-0a1b2c3d4e5f"  # a valid version-4 UUID
        path = item["path"]
        while "{" in path:
            path = path[:path.index("{")] + made_up + path[path.index("}") + 1:]
        try:
            r = httpx.get(url.rstrip("/") + path, headers=auth, timeout=30)
            settings["errors"] = P.error_fields(r.json())
            notes.append(f"Errors: from the answer to GET {path} ({r.status_code}).")
        except (httpx.HTTPError, ValueError) as e:
            notes.append(f"GUESS [errors]: GET {path} gave no JSON answer ({e.__class__.__name__}).")

    text = D.write(name, s.version or "unknown", d, settings, tables, notes)
    target.parent.mkdir(parents=True, exist_ok=True)
    parse_app(text, target.parent)  # refuse to write a file the rest of Dupe could not read
    target.write_text(text, encoding="utf-8")
    typer.echo(f"wrote {target.as_posix()}: {len(d.operations)} operations, {len(d.entities)} entities, {len(tables)} tables")
    for n in notes:
        typer.echo(f"  {n}")
    if d.skipped:
        typer.echo(f"  {len(d.skipped)} operations left out (listed at the end of the file)")
    typer.echo(f"next: dupe app-check {name}")



@app.command("app-stores", rich_help_panel="Set up an app")
def app_stores(name: str, stores: int = typer.Option(4, help="How many stores; the last one is the exam's."),
               watch_store: str = typer.Option("s1", help="The store every operation is tried on, to find what to watch."),
               watch_only: bool = typer.Option(False, help="Keep the stores; only find again what to watch and what to ignore.")) -> None:
    """Make stores for a new app through its own API, and find which tables to watch. Needs `dupe app-base` first."""
    from dupe.adapters.http_app import HttpAppDriver, save_seed_facts, save_seed_state
    from dupe.adapters.seeding import base_name, build_seed
    from dupe.app import load_app
    from dupe.onboard import probe as P
    from dupe.onboard import stores as S
    from dupe.onboard import toml as T

    spec = load_app(name)
    d = HttpAppDriver(spec)
    problems: list[str] = []

    def say(line: str) -> None:  # every line is shown; the ones that mean "the stores lack something" are summed up at the end
        typer.echo(line)
        if re.search(r"skipped, the store has no|cannot be created|refused every way|no \w+ in this group|refused on the store|changed no table", line):
            problems.append(line.strip())
    if d.db is not None and not d.db.has_snapshot(base_name(name)):
        raise typer.BadParameter(f"run `dupe app-base {name}` on the freshly installed app first")
    # API-only: the "tables" are the app's own reads
    found = P.db_tables(spec.setting("PG", spec.database["admin_dsn"]), spec.database["name"]) if d.db is not None else \
        {t: {} for t in d.observe().entities}
    typer.echo("looking for kinds that no operation creates...")
    existing = S.existing_ids(d, list(found), say)
    spec.seeds_dir.mkdir(parents=True, exist_ok=True)
    for k in range(1, stores + 1) if not watch_only else ():
        typer.echo(f"making store s{k} of {stores} through the app's API...")
        plan = S.plan_store(d, k, 2 + k % 2, existing, say)
        if not plan["steps"]:
            raise typer.BadParameter("no entity could be created: check the create operations and their bodies")
        (spec.seeds_dir / f"s{k}.plan.toml").write_text(T.plan_toml(plan), encoding="utf-8")
        try:
            build_seed(d, f"s{k}")
        except RuntimeError as e:
            raise typer.BadParameter(
                f"s{k}: the plan worked once but not when replayed from the base state: {e}\n"
                "Usually the app keeps something outside its database (files on disk, a cache, a search index), so restoring "
                "the database does not undo it. Such state has to be cleared on every reset; see 'State outside the database' "
                "in the README.") from None
        typer.echo(f"s{k}: {plan['description']}")
    typer.echo(f"trying every operation twice on {watch_store}:")
    changed, restless, noisy = S.watch(d, watch_store, list(found), say)
    tables = S.watched(found, changed, restless) if d.db is not None else {t: {} for t in sorted(changed)}
    path = spec.root / "app.toml"
    text = path.read_text(encoding="utf-8")
    if d.db is not None:  # API-only apps have no [tables]: what they watch is their reads
        text = T.rewrite_tables(text, tables)
    path.write_text(T.set_ignored(text, noisy), encoding="utf-8")
    if noisy:
        typer.echo(f"answer fields left out of comparisons, because they differ between two identical requests: {', '.join(sorted(noisy))}")
    from dupe.app import reload_app
    spec = reload_app(name)
    d = HttpAppDriver(spec)
    for k in sorted(int(m.group(1)) for p in spec.seeds_dir.glob("s*.json") if (m := re.fullmatch(r"s(\d+)\.json", p.name))):
        d.reset(f"s{k}")
        save_seed_state(d, f"s{k}")
        save_seed_facts(d, f"s{k}")
    dropped = {t: sorted(c) for t, c in restless.items() if t in tables and c}
    typer.echo(f"watching {len(tables)} tables: {', '.join(tables)}" + (f"; left out because they change by themselves: {dropped}" if dropped else ""))
    problems = list(dict.fromkeys(problems))
    if problems:
        typer.echo(f"\nNOT READY: {len(problems)} problems, so a build would learn nothing about these requests:")
        for p in problems[:30]:
            typer.echo(f"  - {p}")
        typer.echo("Fix the values or operations in app.toml (or leave such operations out), then run app-stores again.")
        raise typer.Exit(1)
    typer.echo(f"READY: every operation was tried on the stores and did something. next: bash scripts/build_with_agent.sh claude {name}"
               f"  (or: dupe build {name} --model ..., which uses your API key)")
