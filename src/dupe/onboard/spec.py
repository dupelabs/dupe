"""Read an OpenAPI description (2.0 or 3.x, JSON or YAML) into the operations an app file needs.

Only what the app file can use is kept: the method, the path with entity placeholders, a few body fields with their types,
and whether the request creates an entity and where its new ID is in the answer.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

METHODS = ("get", "post", "put", "patch", "delete")


class SpecError(ValueError):
    """The description cannot be read; the message says why."""


@dataclass(frozen=True)
class Field:
    """A field of a request body: its name, JSON type and what the description says about its values."""

    name: str
    type: str  # string, integer, number, boolean
    enum: tuple[Any, ...] = ()
    format: str = ""
    example: Any = None
    required: bool = False
    items: str = ""  # for an array: the type of its items (only arrays of plain values are kept)


@dataclass(frozen=True)
class SpecOp:
    method: str  # upper case
    path: str  # with the base path, placeholders as written in the description
    op_id: str = ""
    summary: str = ""
    tags: tuple[str, ...] = ()
    params: tuple[str, ...] = ()  # path parameters, in order
    param_enums: tuple[tuple[str, tuple[Any, ...]], ...] = ()  # path parameters with a fixed list of values: values, not IDs
    fields: tuple[Field, ...] = ()  # scalar body fields
    json_body: bool = True  # False when the body is a form or a file
    new_id: str = ""  # dotted path of the new ID in a successful answer, when the answer is an object with an ID
    deprecated: bool = False
    name_params: tuple[tuple[str, str], ...] = ()  # path parameters that are a name ("name") or a number inside a parent ("number"), not an ID
    answer_fields: tuple[str, ...] = ()  # scalar fields of a successful answer, and of objects one level in ("owner.login")
    query: tuple[Field, ...] = ()  # required query parameters, such as Shlink's tags[] on DELETE /tags


@dataclass
class Spec:
    title: str
    version: str
    ops: list[SpecOp] = field(default_factory=list)


def load(source: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
    """A description from a file or a URL; `headers` carry the login, for apps that describe more to a logged-in user."""
    if re.match(r"https?://", source):
        import httpx

        text = httpx.get(source, headers=headers, timeout=30, follow_redirects=True).raise_for_status().text
    else:
        text = Path(source).read_text(encoding="utf-8")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        try:
            import yaml
        except ImportError:  # pragma: no cover
            raise SpecError(f"{source} is not JSON, and YAML needs the pyyaml package") from None
        doc = yaml.safe_load(text)
        if not isinstance(doc, dict):
            raise SpecError(f"{source} is neither an OpenAPI JSON nor YAML document") from None
        return doc


class _Refs:
    """Follows $ref inside one document, and merges allOf, without looping on schemas that refer to themselves."""

    def __init__(self, doc: dict[str, Any]) -> None:
        self.doc = doc

    def get(self, ref: str) -> dict[str, Any]:
        if not ref.startswith("#/"):
            raise SpecError(f"only references inside the document are supported, not {ref}")
        node: Any = self.doc
        for part in ref[2:].split("/"):
            node = node[part.replace("~1", "/").replace("~0", "~")]
        return node

    def schema(self, s: Any, seen: frozenset[str] = frozenset()) -> dict[str, Any]:
        if not isinstance(s, dict):
            return {}
        if "$ref" in s:
            ref = s["$ref"]
            if ref in seen:
                return {}
            return self.schema(self.get(ref), seen | {ref})
        if "allOf" in s:
            parts = [self.schema(part, seen) for part in s["allOf"]]
            if len(parts) == 1 and not s.get("properties"):  # a wrapper that only adds a description: an enum stays an enum
                return {**parts[0], **{k: v for k, v in s.items() if k not in ("allOf", "type")}}
            merged: dict[str, Any] = {"type": "object", "properties": {}, "required": []}
            for p in parts:
                merged["properties"].update(p.get("properties", {}))
                merged["required"] += p.get("required", [])
            return merged
        for key in ("oneOf", "anyOf"):
            if key in s and s[key]:  # the first option that is not "null": [{"type": "string"}, {"type": "null"}] is a string
                options = [o for o in s[key] if not (isinstance(o, dict) and o.get("type") == "null")] or s[key]
                # one item or a list of them (Directus): the object is what a single create sends and answers
                options.sort(key=lambda o: 0 if isinstance(o, dict) and (self.schema(o, seen).get("type") == "object"
                                                                          or "properties" in self.schema(o, seen)) else 1)
                return {**self.schema(options[0], seen), **{k: v for k, v in s.items() if k not in (key, "type")}}
        return s


def _type(s: dict[str, Any]) -> str:
    t = s.get("type", "")
    if isinstance(t, list):  # 3.1: ["string", "null"]
        t = next((x for x in t if x != "null"), "")
    if not t and "enum" in s:
        t = "string"
    return t


def _fields(schema: dict[str, Any], refs: _Refs) -> tuple[Field, ...]:
    required = set(schema.get("required", []))
    out = []
    for name, raw in schema.get("properties", {}).items():
        s = refs.schema(raw)
        t = _type(s)
        items = (_type(refs.schema(s.get("items", {}))) or "any") if t == "array" else ""  # items: {} is a list of anything
        needed = name in required and t in ("array", "object")  # a required list of rules or settings: sent empty
        if s.get("readOnly") or (t not in ("string", "integer", "number", "boolean") and items not in ("string", "integer", "any") and not needed):
            continue
        out.append(Field(name, t, tuple(s.get("enum", ())), s.get("format", ""), s.get("example"), name in required, items))
    return tuple(out)


def _new_id(schema: dict[str, Any], refs: _Refs, prefix: str = "", depth: int = 0) -> str:
    """Where an object's ID is: "id", or inside a wrapper such as "data.id"."""
    props = schema.get("properties", {})
    if "id" in props:
        return prefix + "id"
    if depth < 2:
        for name, raw in props.items():  # {"createdItems": [{"id": ...}]}: the first one created
            inner = refs.schema(raw)
            if _type(inner) == "array" and re.search(r"created|items|results", name, re.I):
                found = _new_id(refs.schema(inner.get("items", {})), refs, f"{prefix}{name}.0.", depth + 1)
                if found:
                    return found
        for wrap in ("data", "result", "item"):
            if wrap in props:
                found = _new_id(refs.schema(props[wrap]), refs, f"{prefix}{wrap}.", depth + 1)
                if found:
                    return found
        if len(props) == 1:  # a single key named after the entity, as in {"order": {...}}
            (name, inner), = props.items()
            return _new_id(refs.schema(inner), refs, f"{prefix}{name}.", depth + 1)
    return ""


def _answer_fields(schema: dict[str, Any], refs: _Refs) -> tuple[str, ...]:
    out = []
    for name, raw in schema.get("properties", {}).items():
        s = refs.schema(raw)
        if _type(s) in ("string", "integer", "number"):
            out.append(name)
        elif _type(s) == "object" or s.get("properties"):
            out += [f"{name}.{k}" for k, v in s.get("properties", {}).items() if _type(refs.schema(v)) in ("string", "integer")]
    return tuple(out)


def _query(params: list[dict[str, Any]], refs: _Refs) -> tuple[Field, ...]:
    out = []
    for p in params:
        if p.get("in") == "query" and p.get("required"):
            s = refs.schema(p.get("schema", {})) if "schema" in p else p
            t = _type(s) or "string"
            items = (_type(refs.schema(s.get("items", {}))) or "any") if t == "array" else ""
            out.append(Field(p["name"], t, tuple(s.get("enum", ())), s.get("format", ""), s.get("example"), True, items))
    return tuple(out)


NUMBER_PARAM = re.compile(r"(index|number|num|iid)$", re.I)


def _name_param(p: dict[str, Any], refs: _Refs) -> str:
    """"name" for a path parameter that holds a name (/repos/{owner}/{repo}), "number" for a number counted inside its
    parent (an issue's {index}); "" for an ID or a fixed value. Only what the description says: its type and format."""
    s = refs.schema(p.get("schema", {})) if "schema" in p else p
    t, fmt = _type(s), str(s.get("format", "")).lower()
    if s.get("enum") or "uuid" in fmt:
        return ""
    if t == "integer" and NUMBER_PARAM.search(p["name"]):
        return "number"
    if t == "string" and not re.search(r"id$", p["name"], re.I):
        return "name"
    return ""


def parse(doc: dict[str, Any]) -> Spec:
    if "paths" not in doc:
        raise SpecError("this is not an OpenAPI description: it has no paths")
    refs = _Refs(doc)
    v3 = "openapi" in doc
    if v3:
        servers = doc.get("servers") or [{}]
        base = re.sub(r"^(?:[^/]*://)?[^/]*", "", servers[0].get("url", "")).rstrip("/")  # also {scheme}://{host} and 127.0.0.1:8500
    else:
        base = (doc.get("basePath") or "").rstrip("/")
    info = doc.get("info", {})
    spec = Spec(str(info.get("title", "")), str(info.get("version", "")))
    for path, item in doc["paths"].items():
        shared = item.get("parameters", [])
        for method in METHODS:
            op = item.get(method)
            if not isinstance(op, dict):
                continue
            params = [refs.schema(p) if "$ref" in p else p for p in (*shared, *op.get("parameters", []))]
            path_params = tuple(p["name"] for p in params if p.get("in") == "path")
            enums = tuple((p["name"], tuple(p.get("enum") or refs.schema(p.get("schema", {})).get("enum", ())))
                          for p in params if p.get("in") == "path")
            enums = tuple(e for e in enums if e[1])
            names = tuple((p["name"], k) for p in params if p.get("in") == "path" and (k := _name_param(p, refs)))
            body: dict[str, Any] = {}
            json_body = True
            if v3 and "requestBody" in op:
                content = refs.schema(op["requestBody"]).get("content", {})
                kind = next((k for k in content if "json" in k), None)
                json_body = kind is not None or not content
                if kind:
                    body = refs.schema(content[kind].get("schema", {}))
            else:
                for p in params:
                    if p.get("in") == "body":
                        body = refs.schema(p.get("schema", {}))
                    elif p.get("in") == "formData":
                        json_body = False
            answer: dict[str, Any] = {}
            for code, resp in sorted(op.get("responses", {}).items()):
                if str(code).startswith("2"):
                    resp = refs.schema(resp)
                    if v3:
                        content = resp.get("content", {})
                        kind = next((k for k in content if "json" in k), None)
                        answer = refs.schema(content[kind].get("schema", {})) if kind else {}
                    else:
                        answer = refs.schema(resp.get("schema", {}))
                    break
            spec.ops.append(SpecOp(
                method.upper(), base + path, op.get("operationId", ""), op.get("summary", ""), tuple(op.get("tags", ())),
                path_params, enums, _fields(body, refs), json_body, _new_id(answer, refs), bool(op.get("deprecated")),
                names, _answer_fields(answer, refs), _query(params, refs)))
    return spec
