"""What the running app and its database say about themselves: tables, the form of IDs, and the shape of an error."""

from __future__ import annotations

import re
from typing import Any

from dupe.onboard.draft import singular

NOISE = re.compile(r"^(created|updated|modified|created_at|updated_at|update_at|modified_at|last_login.*|.*password.*|.*_hash|hash|"
                   r".*token.*|.*secret.*|salt|.*_salt|passwd|pwd|rands|private_key|.*api_key|otp_.*|totp.*|"
                   r"(created|updated|deleted|last_login)_unix|search_vector|tsv|.*_tsv)$", re.I)
SECRET = re.compile(r"^(.*password.*|passwd|pwd|.*salt|rands|.*token.*|.*secret.*|.*_hash|hash|private_key|.*api_key|otp_.*|totp.*)$", re.I)


def scrub(v):  # type: ignore[no-untyped-def]
    """The same data without fields that hold secrets (password hashes, salts, tokens): seed files go to the AI provider."""
    if isinstance(v, dict):
        return {k: scrub(x) for k, x in v.items() if not (isinstance(k, str) and SECRET.match(k))}
    if isinstance(v, list):
        return [scrub(x) for x in v]
    return v


IDENTIFYING = re.compile(r"^(username|user_name|login|handle|email|slug|code|sku)$")  # values that must name a real thing
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
ULID = r"[a-z]+(?:[a-z_]*[a-z])?_[0-9A-HJKMNP-TV-Z]{26}"


def db_tables(admin_dsn: str, db: str) -> dict[str, dict[str, Any]]:
    """Every table of the public schema: {"columns": [...], "types": {...}, "key": [...]}."""
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(psycopg.conninfo.make_conninfo(admin_dsn, dbname=db), row_factory=dict_row) as c:
        cols = c.execute("""SELECT c.table_name, c.column_name, c.data_type FROM information_schema.columns c
                            JOIN information_schema.tables t USING (table_schema, table_name)
                            WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE'
                            ORDER BY c.table_name, c.ordinal_position""").fetchall()
        keys = c.execute("""SELECT k.table_name, k.column_name FROM information_schema.table_constraints t
                            JOIN information_schema.key_column_usage k USING (constraint_schema, constraint_name, table_name)
                            WHERE t.table_schema = 'public' AND t.constraint_type = 'PRIMARY KEY'
                            ORDER BY k.table_name, k.ordinal_position""").fetchall()
        unique = c.execute("""SELECT t.relname AS table_name, a.attname AS column_name FROM pg_index i
                              JOIN pg_class t ON t.oid = i.indrelid JOIN pg_namespace n ON n.oid = t.relnamespace
                              JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = i.indkey[0]
                              WHERE i.indisunique AND i.indnatts = 1 AND n.nspname = 'public'""").fetchall()
    out: dict[str, dict[str, Any]] = {}
    for r in cols:
        t = out.setdefault(r["table_name"], {"columns": [], "types": {}, "key": []})
        t["columns"].append(r["column_name"])
        t["types"][r["column_name"]] = r["data_type"]
    for r in keys:
        if r["table_name"] in out:
            out[r["table_name"]]["key"].append(r["column_name"])
    for t in out.values():
        t["unique"] = []
    for r in unique:
        if r["table_name"] in out:
            out[r["table_name"]]["unique"].append(r["column_name"])
    return out


def real_values(admin_dsn: str, db: str, tables: dict[str, dict[str, Any]], values: dict[str, list[Any]]) -> dict[str, list[Any]]:
    """Values that must name something that exists, such as a username, get real ones from the database first:
    a value list whose name is a unique column of some table. Returns only the lists it changed."""
    import psycopg

    changed: dict[str, list[Any]] = {}
    with psycopg.connect(psycopg.conninfo.make_conninfo(admin_dsn, dbname=db)) as c:
        for key, vals in values.items():
            if not vals or not isinstance(vals[0], (str, int)) or isinstance(vals[0], bool):
                continue
            ref = re.fullmatch(r"(\w+)_id", key)
            if ref:  # user_id names a row of users
                for name in (ref.group(1) + "s", ref.group(1), ref.group(1) + "es"):
                    if name in tables and "id" in tables[name]["columns"]:
                        rows = c.execute(f'SELECT "id" FROM "{name}" ORDER BY 1 LIMIT 2').fetchall()
                        if rows:
                            real = [r[0] if isinstance(vals[0], int) else str(r[0]) for r in rows]
                            changed[key] = real + [v for v in vals if v not in real]
                        break
                continue
            if not IDENTIFYING.search(key):
                continue
            for name, t in sorted(tables.items()):
                if key in t.get("unique", ()) and key not in t["key"]:
                    rows = c.execute(f'SELECT DISTINCT "{key}" FROM "{name}" WHERE "{key}" IS NOT NULL '
                                     f'AND "{key}"::text <> \'\' ORDER BY 1 LIMIT 2').fetchall()
                    real = [str(r[0]) for r in rows]
                    if real:
                        changed[key] = real + [v for v in vals if v not in real]
                    break
    return changed


def pick_tables(tables: dict[str, dict[str, Any]], entities: list[str]) -> dict[str, dict[str, Any]]:
    """The tables named after an entity (tasks, task), and the tables between two of them (label_tasks, task_assignees).
    A first guess: `dupe app-stores` replaces it by the tables that really change."""
    def words(name: str) -> list[str]:
        return [singular(w) for w in re.split(r"[_\W]+", name.lower()) if w]

    def squash(name: str) -> str:  # documents_documenttype and document_type meet as "documenttype"
        return singular(re.sub(r"[_\W]+", "", name.lower()))

    kinds = set(entities)
    squashed = {k.replace("_", "") for k in kinds}
    firsts = [n.lower().split("_")[0] for n in tables if "_" in n]
    apps = {p for p in set(firsts) if firsts.count(p) >= 3 and singular(p) not in kinds}  # Django's documents_..., auth_...
    picked: dict[str, dict[str, Any]] = {}
    for name, t in sorted(tables.items()):
        low = name.lower()
        if "migration" in low or re.search(r"audit|logentry|(^|_)logs?$|celery|session", low):
            continue
        head, _, rest = low.partition("_")
        rest = rest if head in apps and rest else low
        ws = words(rest)
        own = squash(rest) in squashed or squash(low) in squashed  # the table of one kind
        between = len(ws) <= 3 and bool(set(ws) & kinds)  # tasks, label_tasks, document_tags
        if ws and (own or between):
            picked[name] = table_entry(t)
    return picked


def table_entry(t: dict[str, Any], leave_out: set[str] = frozenset()) -> dict[str, Any]:
    """A table as the app file writes it: its columns without times, secrets and `leave_out`, and its key when that is not
    "id". Without a primary key: "id", else every column that names another row (a table between two others)."""
    cols = [c for c in t["columns"] if not NOISE.match(c) and c not in leave_out]
    key = [k for k in t["key"] if k in cols] or (["id"] if "id" in cols else [c for c in cols if c.endswith("_id")] or cols[:1])
    return {"columns": cols, **({"key": key} if key != ["id"] else {})}


def id_style(admin_dsn: str, db: str, tables: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The [ids] table: plain numbers, UUIDs, or prefixed IDs such as order_01H..."""
    import psycopg

    types = [t["types"].get("id", "") for t in tables.values() if "id" in t["types"]]
    if types and sum(x in ("integer", "bigint", "smallint") for x in types) >= len(types) / 2:
        return {"style": "serial", "numbers_in_body": True}
    if types and sum(x == "uuid" for x in types) >= len(types) / 2:
        return {"style": "uuid", "pattern": UUID}
    samples: list[str] = []
    with psycopg.connect(psycopg.conninfo.make_conninfo(admin_dsn, dbname=db)) as c:
        for name, t in list(tables.items())[:12]:
            if "id" in t["types"]:
                samples += [str(r[0]) for r in c.execute(f'SELECT "id" FROM "{name}" LIMIT 5').fetchall()]
    return style_of_ids(samples, have_tables=bool(types))


def style_of_ids(samples: list[str], have_tables: bool = False) -> dict[str, Any]:
    """The [ids] table from IDs seen in rows or in the app's own answers (an app without a database)."""
    if samples and all(re.fullmatch(UUID, s) for s in samples):
        return {"style": "uuid", "pattern": UUID}
    if samples and all(re.fullmatch(ULID, s) for s in samples):
        return {"style": "ulid", "pattern": ULID}
    if samples and all(s.isdigit() for s in samples):
        return {"style": "serial", "numbers_in_body": True}
    if not have_tables and not samples:  # nothing to look at: plain numbers are the most common
        return {"style": "serial", "numbers_in_body": True, "# GUESS": "no rows to look at; check the form of this app's IDs"}
    return {"style": "uuid", "pattern": UUID, "# GUESS": "no rows to look at; check the form of this app's IDs"}


def error_fields(body: Any) -> dict[str, str]:
    """Where a failed answer keeps its category and its text: {"type": dotted path or "", "message": dotted path}."""
    def find(obj: Any, names: tuple[str, ...], kind: type, prefix: str = "") -> str:
        if isinstance(obj, dict):
            for n in names:
                if isinstance(obj.get(n), kind) and not isinstance(obj.get(n), bool):
                    return prefix + n
            for wrap in ("error", "errors", "data", "detail"):
                inner = obj.get(wrap)
                if isinstance(inner, list) and inner:
                    inner = inner[0]
                    found = find(inner, names, kind, f"{prefix}{wrap}.0.")
                else:
                    found = find(inner, names, kind, f"{prefix}{wrap}.")
                if found:
                    return found
        return ""

    message = find(body, ("message", "detail", "error_description", "msg", "title", "error"), str)
    kind = find(body, ("type", "code", "error_type", "error_code", "status", "error"), (str, int))
    return {"type": kind if kind != message else "", "message": message or "message"}
