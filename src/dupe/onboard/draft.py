"""A first app file, written from an OpenAPI description: operations, entities, value lists and creates.

Everything here is a guess from names and types, and the file says so where it guessed. `dupe app-check` then tells
whether the running app agrees, and the recordings tell the rest.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from dupe.onboard.spec import Field, Spec, SpecOp

MAX_FIELDS = 5  # body fields per operation: more makes recordings longer without teaching much more
SKIP_FIELDS = re.compile(r"^(id|uuid|uid|created|updated|created_at|updated_at|update_at|deleted_at|created_by|updated_by|"
                         r"identifier|hash|password.*|token|secret|.*_hash|etag|version|position|index)$", re.I)
WANTED = ("title", "name", "status", "done", "amount", "quantity", "email", "description", "priority", "type", "reason")
VERBS_S = {"creates", "gets", "updates", "deletes", "adds", "removes", "returns", "lists", "sets", "marks", "changes", "moves"}
VALUE_PARAM = re.compile(r"(kind|type|status|slug|name|key|provider|format|lang|locale)$")  # a path part that is a value, not an ID
GENERIC = {"item", "obj", "object", "resource", "entity", "record", "pk", "uuid", "key", "ref"}
ARTICLES = {"a", "an", "the", "of", "for", "to", "by", "its", "all", "one", "new", "existing", "given", "specific"}


def singular(word: str) -> str:
    w = word.lower().replace("-", "_")
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if re.search(r"(ss|sh|ch|x)es$", w):
        return w[:-2]
    if w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


def snake(text: str) -> str:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text)
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def resources(paths: list[str]) -> set[str]:
    """Entity kinds named by the paths: the word before every {parameter}, made singular."""
    found = set()
    for path in paths:
        segs = path.split("/")
        for i, s in enumerate(segs):
            if s.startswith("{") and i and not segs[i - 1].startswith("{"):
                found.add(singular(snake(segs[i - 1])))
    return found


def entity_of(segments: list[str], param: str, known: set[str] = frozenset()) -> str:
    """The entity kind a path parameter stands for: {taskID} -> task, /projects/{id} -> project, {otherTaskID} -> task."""
    own = snake(param)
    own = singular(re.sub(r"_?id$", "", own)) if own != "id" else ""
    if own in GENERIC:  # {item_id} under /labels is a label
        own = ""
    i = segments.index("{%s}" % param)
    before = singular(snake(next((s for s in reversed(segments[:i]) if not s.startswith("{")), "item"))) or "item"
    if own and own in known:
        return own
    if own:
        inner = sorted((k for k in known if own.endswith(k)), key=len, reverse=True)
        if inner and inner[0] != own:  # other_task -> task, projecttask -> task
            return inner[0] if not own.startswith(before) else before
        return own
    return before


def op_name(op: SpecOp) -> str:
    resource = next((singular(snake(s)) for s in reversed(op.path.split("/")) if s and not s.startswith("{")), "")
    if op.summary:
        words = [w for w in snake(op.summary).split("_") if w and w not in ARTICLES]
        if words and words[0] in VERBS_S:  # "Creates a project" -> create_project
            words[0] = words[0][:-1]
        if words and len([w for w in words[1:] if w not in ("one", "many", "single", "multiple")]) == 0 and resource:
            return f"{words[0]}_{resource}{'s' if 'many' in words else ''}"  # "Create One" on /shopping/lists -> create_list
        if words:
            return "_".join(words[:5])
    if op.op_id:
        return snake(op.op_id)
    return snake(f"{op.method} {op.path}")


def values_for(f: Field) -> list[Any]:
    """A few values that make the app answer differently: typical, empty or wrong, and the edges of a range."""
    if f.enum:  # a value meaning "none" or "unknown" goes last: it is rarely what a request is meant to send
        enum = sorted(f.enum, key=lambda v: str(v).lower() in ("unknown", "none", "", "null", "undefined"))
        return [*enum, "nonsense"] if f.type == "string" else enum
    if f.type == "boolean":
        return [True, False]
    if f.type == "integer":
        return [1, 0, -1, 999999]
    if f.type == "number":
        return [1.5, 0, -1]
    fmt, low = f.format.lower(), f.name.lower()
    if "color" in low or "colour" in low:
        return ["1973ff", "not-a-color"]
    if fmt in ("uri", "url") or re.search(r"(url|link|website)$", low):
        return ["https://example.com/page", "not a link"]
    if fmt == "uuid":
        return ["0b6b5f6e-8f0f-4c5e-9a43-2f1d2c3b4a59", "not-a-uuid"]
    if "phone" in low:
        return ["+15555550123", "phone"]
    if fmt == "email" or "email" in low:
        return ["new.person@example.com", "not-an-email"]
    if fmt in ("date-time", "date") or re.search(r"(_at|date|time)$", f.name.lower()):
        return ["2031-05-01T10:00:00Z", "2020-05-01T10:00:00Z", "not-a-date"]
    first = f.example if isinstance(f.example, str) and f.example else f"Example {f.name.replace('_', ' ')}"
    return [first, ""]


@dataclass
class Draft:
    """What the app file will hold, before it is written as TOML."""

    entities: dict[str, list[str]] = field(default_factory=dict)
    values: dict[str, list[Any]] = field(default_factory=dict)
    operations: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # what was left out, and why


def is_value_param(op: SpecOp, p: str) -> bool:
    return p in dict(op.param_enums) or bool(VALUE_PARAM.search(snake(p)))


def entity_ref(name: str, entities: dict[str, list[str]]) -> str:
    """The entity a body field names, such as project_id -> project and other_task_id -> task; "" for none."""
    m = re.fullmatch(r"(\w+?)_?ids?", snake(name))
    if not m:
        return ""
    own = singular(m.group(1))
    if own in entities:
        return own
    inner = sorted((k for k in entities if own.endswith("_" + k)), key=len, reverse=True)
    return inner[0] if inner else ""


def select(spec: Spec, include: list[str] | None = None, exclude: list[str] | None = None) -> list[SpecOp]:
    """Operations whose path contains one of `include` (all when empty) and none of `exclude`."""
    base = _common_base([op.path for op in spec.ops])

    def under(path: str, parts: list[str]) -> bool:  # /projects matches /api/v1/projects/... but not /admin/projects
        rest = path[len(base):] if path.startswith(base) else path
        return any(rest.startswith(p) or path.startswith(p) for p in parts)

    def has(path: str, parts: list[str]) -> bool:
        return any(p in path for p in parts)
    return [op for op in spec.ops if (not include or under(op.path, include)) and not has(op.path, exclude or [])]


def _common_base(paths: list[str]) -> str:
    """The prefix every path shares, such as /api/v1."""
    if not paths:
        return ""
    parts = [p.split("/") for p in paths]
    out = []
    for seg in zip(*parts):
        if len(set(seg)) != 1 or seg[0].startswith("{"):
            break
        out.append(seg[0])
    return "/".join(out)


def draft(ops: list[SpecOp], strip: str = "") -> Draft:
    """`strip` is a prefix the base URL already has (such as /api/v1 when the description includes it twice)."""
    d = Draft()
    names: set[str] = set()
    known = resources([op.path for op in ops])
    posted = {op.path for op in ops if op.method == "POST"}

    def creates(op: SpecOp) -> bool:  # PUT creates only where nothing is POSTed (Vikunja); else PUT replaces (Mealie)
        last = op.path.rstrip("/").split("/")[-1]
        return bool(op.new_id) and not last.startswith("{") and (op.method == "POST" or (op.method == "PUT" and op.path not in posted))
    for op in ops:  # every entity first, so that a body field such as project_id is known to name one
        for p in op.params:
            if not is_value_param(op, p):
                d.entities.setdefault(entity_of(op.path.split("/"), p, known), [])
        if creates(op):
            d.entities.setdefault(singular(snake(op.path.rstrip("/").split("/")[-1])), [])
    for op in ops:
        if op.deprecated:
            d.skipped.append(f"{op.method} {op.path}: deprecated")
            continue
        if not op.json_body:
            d.skipped.append(f"{op.method} {op.path}: the body is a form or a file, not JSON")
            continue
        if op.method == "GET" and not op.path.rstrip("/").endswith("}"):
            d.skipped.append(f"{op.method} {op.path}: a list; reading single items is enough to see the state")
            continue
        segments = op.path.split("/")
        path, seen = op.path, []
        for p in op.params:
            if is_value_param(op, p):  # a fixed list of values, such as a relation kind
                key = snake(p)
                d.values.setdefault(key, [*dict(op.param_enums).get(p, ("GUESS: a real value",)), "nonsense"])
                path = path.replace("{%s}" % p, "{%s}" % key)
                continue
            kind = entity_of(segments, p, known)
            ph = kind if kind not in seen else f"{kind}_2"
            seen.append(kind)
            d.entities.setdefault(kind, [])
            path = path.replace("{%s}" % p, "{%s}" % ph)
        if strip and path.startswith(strip):
            path = path[len(strip):] or "/"
        body: dict[str, Any] = {}
        own = entity_of(segments, op.params[-1], known) if op.params and not is_value_param(op, op.params[-1]) else ""
        required = [f for f in op.fields if f.required and (not SKIP_FIELDS.match(snake(f.name)) or snake(f.name) == "id")]
        rest = sorted((f for f in op.fields if not f.required and not SKIP_FIELDS.match(snake(f.name))),
                      key=lambda f: (-(f.name.lower() in WANTED), op.fields.index(f)))
        chosen = required + rest[:max(0, MAX_FIELDS - len(required))]  # what the app demands, then a few more
        for f in sorted(chosen, key=op.fields.index):
            if snake(f.name) == "id":  # an update that wants the whole object, its own ID included
                if own:
                    body[f.name] = "{%s}" % own
                continue
            ref = entity_ref(f.name, d.entities)
            if ref:
                body[f.name] = "{%s}" % ref
                continue
            key = snake(f.name)
            if key in d.entities or (key in d.values and type(d.values[key][0]) is not type(values_for(f)[0])):
                key = f"{key}_{f.type}"
            if f.enum and str(d.values.get(key, [""])[0]).startswith("GUESS"):  # a path part that this field explains
                del d.values[key]
            d.values.setdefault(key, values_for(f))
            body[f.name] = "{%s}" % key
        name = base = op_name(op)
        n = 2
        while name in names:
            name, n = f"{base}_{n}", n + 1
        names.add(name)
        entry: dict[str, Any] = {"name": name, "method": op.method, "path": path}
        if op.method != "GET" and (body or op.method != "DELETE"):
            entry["body"] = body
        if creates(op):
            kind = singular(snake(op.path.rstrip("/").split("/")[-1]))
            d.entities.setdefault(kind, [])
            entry["creates"] = {"entity": kind, "symbol": f"{kind}_new", "path": op.new_id}
        d.operations.append(entry)
    return d


# --- TOML, written by hand: the standard library only reads it -------------------------------------------------------

def toml_value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{toml_key(k)} = {toml_value(x)}" for k, x in v.items()) + " }" if v else "{}"
    if v is None:
        return '""'
    raise TypeError(f"cannot write {v!r} as TOML")


def toml_key(k: str) -> str:
    return k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else toml_value(k)


def write(name: str, version: str, d: Draft, settings: dict[str, Any], tables: dict[str, dict[str, Any]],
          notes: list[str]) -> str:
    """The app file. `settings` holds the [http], [database], [auth.admin], [ids] and [errors] tables."""
    out = [f"# {name} {version}: written by `dupe init`. Check every line marked GUESS, then run `dupe app-check {name}`."]
    out += [f"# {n}" for n in notes]
    out += [f"name = {toml_value(name)}", f"version = {toml_value(version)}", ""]
    for section in ("http", "database", "auth.admin", "ids", "errors"):
        if section in settings:
            out.append(f"[{section}]")
            out += [f"{toml_key(k)} = {toml_value(v)}" for k, v in settings[section].items()]
            out.append("")
    out.append("[tables]   # GUESS: the tables these operations change; columns that only hold times or secrets are left out")
    out += [f"{toml_key(t)} = {toml_value(v)}" for t, v in tables.items()]
    out += ["", "[entities]"] + [f"{toml_key(k)} = []" for k in d.entities]
    out += ["", "[values]   # GUESS: a typical value, then ones the app should refuse or treat differently"]
    out += [f"{toml_key(k)} = {toml_value(v)}" for k, v in d.values.items()]
    for op in d.operations:
        out += ["", "[[operations]]"] + [f"{toml_key(k)} = {toml_value(v)}" for k, v in op.items()]
    if d.skipped:
        out += ["", "# Left out:"] + [f"#   {s}" for s in d.skipped]
    return "\n".join(out) + "\n"
