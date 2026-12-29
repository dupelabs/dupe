"""A first app file, written from an OpenAPI description: operations, entities, value lists and creates.

Everything here is a guess from names and types, and the file says so where it guessed. `dupe app-check` then tells
whether the running app agrees, and the recordings tell the rest.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Collection

from dupe.onboard.spec import Field, Spec, SpecOp
from dupe.onboard.toml import toml_key, toml_value

MAX_FIELDS = 8  # body fields per operation: more makes recordings longer without teaching much more
SKIP_FIELDS = re.compile(r"^(id|uuid|uid|created|updated|created_at|updated_at|update_at|deleted_at|created_by|updated_by|"
                         r"identifier|hash|password.*|token|secret|.*_hash|etag|version|position|index)$", re.I)
WANTED = ("title", "name", "status", "done", "amount", "quantity", "email", "description", "priority", "type", "reason", "private",
          "visibility", "state", "body", "content", "color", "due_date")
VERBS_S = {"creates", "gets", "updates", "deletes", "adds", "removes", "returns", "lists", "sets", "marks", "changes", "moves"}
VALUE_PARAM = re.compile(r"(kind|type|status|slug|name|key|provider|format|lang|locale)$")  # a path part that is a value, not an ID
GENERIC = {"item", "obj", "object", "resource", "entity", "record", "pk", "uuid", "key", "ref", "index", "number", "num", "iid"}
NAME_FIELDS = {"name": ("name", "username", "login", "slug", "key"), "number": ("number", "index", "iid")}
OWNER_FIELDS = ("login", "username", "name")
AUTO_OP_ID = re.compile(r"(_|^)(get|post|put|patch|delete)$|_api_|__")  # made up by a framework: read_one_api_groups_labels_post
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
    i = next(j for j, s in enumerate(segments) if "{%s}" % param in s)  # also /commits/{sha}.{diff_type}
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
    """The description's own operationId (repoCreateIssue -> repo_create_issue), unless a framework made it up; else from
    the summary ("Creates a project" -> create_project); else from the method and path."""
    resource = next((singular(snake(s)) for s in reversed(op.path.split("/")) if s and not s.startswith("{")), "")
    if op.op_id and not AUTO_OP_ID.search(snake(op.op_id)):
        return snake(op.op_id)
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
    if f.type == "integer" or (f.type == "number" and re.search(r"(max|min|count|visits|limit|quantity|size|total|page)", snake(f.name))):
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
    if fmt in ("date-time", "date") or re.search(r"(_at|date|time|since|until|expires?|deadline)$", snake(f.name)):
        if re.search(r"(since|from|start|begin)", snake(f.name)):  # a start in the past, so what it opens is open now
            return ["2020-05-01T10:00:00Z", "2031-05-01T10:00:00Z", "not-a-date"]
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


def entity_ref(name: str, entities: Collection[str]) -> str:
    """The entity a body field names, such as project_id -> project and other_task_id -> task; "" for none."""
    m = re.fullmatch(r"(\w+?)_?ids?", snake(name))
    if not m:
        return ""
    own = singular(m.group(1))
    if own in entities:
        return own
    inner = sorted((k for k in entities if own.endswith("_" + k)), key=len, reverse=True)
    return inner[0] if inner else ""


VERSION_PARAM = re.compile(r"(^|_)(api_)?version$")
LEADING = re.compile(r"^(/(api|rest|v\d+(\.\d+)?|v?\{[^}]*\}))+(?=/)")  # /api/v1, /rest/v{version}: not part of what a path is about


def fill_versions(op: SpecOp) -> str:
    """The path with an API version part filled in: /rest/v{version}/tags -> /rest/v3/tags (the newest the description lists)."""
    path = op.path
    for p, values in op.param_enums:
        if VERSION_PARAM.search(snake(p)) and values:
            newest = max(values, key=lambda v: [int(x) for x in re.findall(r"\d+", str(v))] or [0])
            path = path.replace("{%s}" % p, str(newest))
    return path


def select(spec: Spec, include: list[str] | None = None, exclude: list[str] | None = None) -> list[SpecOp]:
    """Operations whose path contains one of `include` (all when empty) and none of `exclude`."""
    base = _common_base([op.path for op in spec.ops])

    def under(path: str, parts: list[str]) -> bool:  # /projects matches /api/v1/projects/... but not /admin/projects
        rest = path[len(base):] if path.startswith(base) else path  # /repos/{owner}/{repo}$ matches only that path
        bare = LEADING.sub("", path)  # /rest/v{version}/short-urls matches --include /short-urls too
        def one(p: str) -> bool:  # the whole path, with only a shared prefix such as /api/v1 before it
            return path.endswith(p) and base.startswith(path[:len(path) - len(p)])
        return any((one(p[:-1]) or bare == p[:-1]) if p.endswith("$") else rest.startswith(p) or path.startswith(p) or bare.startswith(p)
                   for p in parts)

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

    named: dict[str, str] = {}  # kinds that paths name by a name or a number, not an ID: {"repo": "name", "issue": "number"}
    for op in ops:
        for p, how in op.name_params:
            if p in op.params and not is_value_param(op, p):
                named.setdefault(entity_of(op.path.split("/"), p, known), how)

    # a path part named like a field of the create's answer, under that create's path: POST /short-urls answers shortCode,
    # and /short-urls/{shortCode} names one by it
    by_field: dict[str, str] = {}  # collection path -> the answer field its items are named by
    for op in ops:
        base = op.path.rstrip("/")
        if op.method in ("POST", "PUT") and not base.split("/")[-1].startswith("{"):
            for other in ops:
                m = re.match(re.escape(base) + r"/\{([^}]+)\}", other.path)
                if m and m.group(1) in op.answer_fields and m.group(1) != "id":
                    by_field.setdefault(base, m.group(1))

    def new_key(op: SpecOp) -> str:
        """Where the answer to a create has what later paths use: its ID, or its name or number when paths use that."""
        if op.path.rstrip("/") in by_field:
            return by_field[op.path.rstrip("/")]
        kind = singular(snake(op.path.rstrip("/").split("/")[-1]))
        if kind in named:
            found = next((f for f in NAME_FIELDS[named[kind]] if f in op.answer_fields), "")
            if found:
                return found
        return op.new_id

    def creates(op: SpecOp) -> bool:  # PUT creates only where nothing is POSTed (Vikunja); else PUT replaces (Mealie)
        last = op.path.rstrip("/").split("/")[-1]
        return bool(new_key(op)) and not last.startswith("{") and (op.method == "POST" or (op.method == "PUT" and op.path not in posted))
    made = {singular(snake(op.path.rstrip("/").split("/")[-1])) for op in ops if creates(op)}
    owners = {k for k in named if k not in made}  # named by paths, created by nothing: /repos/{owner}/{repo}

    def parents(segs: list[str], upto: int) -> list[str]:
        """The kinds a path goes through before position `upto`, outermost first: /repos/{o}/{r}/issues/{i} -> repo, issue."""
        return [singular(snake(segs[j])) for j in range(min(upto, len(segs) - 1))
                if segs[j] and not segs[j].startswith("{") and segs[j + 1].startswith("{")]
    made_under: dict[str, set[str]] = {}  # kind -> the parents it is created under
    for op in ops:
        if creates(op):
            segs = op.path.rstrip("/").split("/")
            made_under.setdefault(singular(snake(segs[-1])), set()).add((parents(segs, len(segs) - 1) or [""])[-1])
    split = {k: under for k, under in made_under.items() if len(under) > 1}  # labels of an org and labels of a repository

    def qualify(kind: str, segs: list[str], upto: int) -> str:
        """A kind created under several parents is one kind per parent, the nearest one on the path: org_label, repo_label."""
        if kind not in split:
            return kind
        near = next((p for p in reversed(parents(segs, upto)) if p in split[kind] and p != kind), "")
        return f"{near}_{kind}" if near else kind

    def param_kind(segs: list[str], p: str) -> str:
        i = next(j for j, x in enumerate(segs) if "{%s}" % p in x)
        if by_field.get("/".join(segs[:i])) == p:  # /short-urls/{shortCode}: a short URL, named by its code
            return qualify(singular(snake(segs[i - 1])), segs, i - 1)
        return qualify(entity_of(segs, p, known), segs, i)

    def made_kind(op: SpecOp) -> str:
        segs = op.path.rstrip("/").split("/")
        return qualify(singular(snake(segs[-1])), segs, len(segs) - 1)
    for op in ops:  # every entity first, so that a body field such as project_id is known to name one
        for p in op.params:
            if not is_value_param(op, p):
                d.entities.setdefault(param_kind(op.path.split("/"), p), [])
        if creates(op):
            d.entities.setdefault(made_kind(op), [])
    kinds = set(d.entities) | set(split)  # what a body field may name, before it is told which parent's
    for op in ops:
        if op.deprecated:
            d.skipped.append(f"{op.method} {op.path}: deprecated")
            continue
        if not op.json_body:
            d.skipped.append(f"{op.method} {op.path}: the body is a form or a file, not JSON")
            continue
        if op.method in ("PATCH", "DELETE") and not op.path.rstrip("/").endswith("}") and any(
                o.path.startswith(op.path.rstrip("/") + "/{") for o in ops):
            d.skipped.append(f"{op.method} {op.path}: changes many at once; the requests for one item cover it")
            continue
        if op.method == "GET" and not op.path.rstrip("/").endswith("}") and any(  # a list, and one of its items can be read
                o.method == "GET" and o.path.rstrip("/").endswith("}") and
                o.path.rstrip("/").split("/")[-2] == op.path.rstrip("/").split("/")[-1] for o in ops):
            d.skipped.append(f"{op.method} {op.path}: a list; reading single items is enough to see the state")
            continue
        segments = op.path.split("/")
        path, seen = fill_versions(op), []
        for p in op.params:
            if "{%s}" % p not in path:  # an API version, filled in
                continue
            if is_value_param(op, p):  # a fixed list of values, such as a relation kind
                key = snake(p)
                d.values.setdefault(key, [*dict(op.param_enums).get(p, ("GUESS: a real value",)), "nonsense"])
                path = path.replace("{%s}" % p, "{%s}" % key)
                continue
            kind = param_kind(segments, p)
            ph = kind if kind not in seen else f"{kind}_2"
            seen.append(kind)
            d.entities.setdefault(kind, [])
            path = path.replace("{%s}" % p, "{%s}" % ph)
        if strip and path.startswith(strip):
            path = path[len(strip):] or "/"
        body: dict[str, Any] = {}
        own = param_kind(segments, op.params[-1]) if op.params and not is_value_param(op, op.params[-1]) else ""
        required = [f for f in op.fields if f.required and (not SKIP_FIELDS.match(snake(f.name)) or snake(f.name) == "id")]
        rest = sorted((f for f in op.fields if not f.required and not SKIP_FIELDS.match(snake(f.name))),
                      key=lambda f: (-(f.name.lower() in WANTED), op.fields.index(f)))
        chosen = required + rest[:max(0, MAX_FIELDS - len(required))]  # what the app demands, then a few more
        for f in sorted(chosen, key=op.fields.index):
            if snake(f.name) == "id":  # an update that wants the whole object, its own ID included
                if own:
                    body[f.name] = "{%s}" % own
                continue
            ref = entity_ref(f.name, kinds)
            plural = singular(snake(f.name))  # "labels": [1, 2] and "milestone": 3 name rows of those kinds
            if f.type == "object":
                body[f.name] = {}  # required, but nothing is known about what goes in it
                continue
            if snake(f.name) in ("parent", "parent_id") and creates(op) and not f.required:
                continue  # a new one at the top: a made-up number would name whatever row has it
            if f.type == "array":
                if creates(op) and not f.required:
                    continue  # a new issue without labels: adding them is its own request, which then changes something
                if f.items in ("string", "integer", "any") and (ref or plural in kinds):
                    body[f.name] = ["{%s}" % qualify(ref or plural, segments, len(segments))]
                elif f.required:
                    body[f.name] = []  # a required list nothing is known about (a saved view's filter rules): empty
                continue
            if not ref and f.type == "integer" and plural in kinds:
                ref = plural
            ref = qualify(ref, segments, len(segments)) if ref else ref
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
        if op.query:  # required query parameters: ?tags[]=... takes a value list like a body field
            query: dict[str, Any] = {}
            for q in op.query:
                key = snake(q.name.replace("[]", ""))
                ref = entity_ref(q.name, kinds) or (singular(key) if singular(key) in kinds else "")
                if ref:
                    query[q.name] = ["{%s}" % ref] if q.type == "array" else "{%s}" % ref
                    continue
                d.values.setdefault(key, values_for(Field(key, q.items if q.type == "array" and q.items in ("string", "integer") else q.type,
                                                          q.enum, q.format, q.example)))
                query[q.name] = ["{%s}" % key] if q.type == "array" else "{%s}" % key
            entry["query"] = query
        if op.method != "GET" and (body or op.method != "DELETE"):
            entry["body"] = body
        if creates(op):
            kind = made_kind(op)
            d.entities.setdefault(kind, [])
            entry["creates"] = {"entity": kind, "symbol": f"{kind}_new", "path": new_key(op)}
            also = {o: f for o in sorted(owners) if (f := next((f"{o}.{x}" for x in OWNER_FIELDS if f"{o}.{x}" in op.answer_fields), ""))}
            if also:  # the answer also names what it belongs to: a new repository's owner.login fills {owner}
                entry["creates"]["also"] = also
        d.operations.append(entry)
    return d


NOT_A_LIST = {"empty", "stats", "status", "health", "count", "search", "export", "settings", "me", "self", "about", "config"}


def api_reads(d: Draft, ops: list[SpecOp]) -> list[dict[str, str]]:
    """The reads an API-only app is observed through, one per kind: its list (GET /api/foods finds every food, also ones
    Dupe did not make), or else its single-item read (one request per food Dupe knows of)."""
    lists: dict[str, str] = {}
    for op in ops:
        path = fill_versions(op).rstrip("/")
        last = path.split("/")[-1]
        if op.method == "GET" and "{" not in path and last.endswith("s") and last.lower() not in NOT_A_LIST:
            lists.setdefault(singular(snake(last)), path)
    reads: list[dict[str, str]] = []
    for kind in d.entities:
        item = next((o["path"] for o in d.operations if o["method"] == "GET" and o["path"].rstrip("/").endswith("{%s}" % kind)), "")
        if kind in lists:
            reads.append({"kind": kind, "path": lists.pop(kind)})
        elif item:
            reads.append({"kind": kind, "path": item})
    return reads + [{"kind": k, "path": p} for k, p in lists.items() if any(o["path"] == p for o in d.operations)]


def write(name: str, version: str, d: Draft, settings: dict[str, Any], tables: dict[str, dict[str, Any]],
          notes: list[str]) -> str:
    """The app file. `settings` holds the [http], [database], [auth.admin], [ids] and [errors] tables."""
    out = [f"# {name} {version}: written by `dupe init`. Check every line marked GUESS, then run `dupe app-check {name}`."]
    out += [f"# {n}" for n in notes]
    out += [f"name = {toml_value(name)}", f"version = {toml_value(version)}", ""]
    for section in ("http", "database", "observe", "auth.admin", "ids", "errors"):
        if section in settings:
            out.append(f"[{section}]")
            out += [f"{toml_key(k)} = {toml_value(v)}" for k, v in settings[section].items()]
            out.append("")
    if "observe" not in settings:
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
