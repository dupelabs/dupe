"""Writing TOML: the app file, store plans and the parts of an app file that onboarding rewrites.
The standard library only reads TOML, and the values Dupe writes are simple, so this is written by hand."""

from __future__ import annotations

import re
import tomllib
from typing import Any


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


def plan_toml(plan: dict[str, Any]) -> str:
    out = [f"description = {toml_value(plan['description'])}", f"bindings = {toml_value(plan['bindings'])}"]
    for s in plan["steps"]:
        out += ["", "[[steps]]"] + [f"{toml_key(k)} = {toml_value(v)}" for k, v in s.items() if v is not None]
    for g in plan["groups"]:
        out += ["", "[[groups]]"] + [f"{toml_key(k)} = {toml_value(v)}" for k, v in g.items()]
    return "\n".join(out) + "\n"


def set_ignored(text: str, fields: set[str]) -> str:
    """Write [responses] ignore into an app file, keeping what the file already lists."""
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
    # before [tables]; an API-only app file has none, so before [entities], or at the end
    at = next((i for i in (text.find("\n[tables]"), text.find("\n[entities]")) if i >= 0), len(text) - 1) + 1
    return text[:at] + f"[responses]\n{line}\n\n" + text[at:]


def rewrite_tables(text: str, tables: dict[str, dict[str, Any]]) -> str:
    start = text.index("[tables]")
    end = text.index("\n[", start + 1)
    head = "[tables]   # the tables these operations change (found by `dupe app-stores`); times and secrets left out\n"
    text = re.sub(r"^# \d+ of the (\d+) tables in the database are watched\.$",
                  lambda m: f"# {len(tables)} of the {m.group(1)} tables in the database are watched (after dupe app-stores).", text, flags=re.M)
    start, end = text.index("[tables]"), text.index("\n[", text.index("[tables]") + 1)
    return text[:start] + head + "\n".join(f"{toml_key(t)} = {toml_value(v)}" for t, v in tables.items()) + "\n" + text[end:]
