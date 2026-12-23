"""The tools a writer works with, whether it is called through an API (writer.py) or is a coding agent (mcp.py).

It can list, search and read the workspace, change dupe.py and run the known tests. There is no shell and no web, and paths
outside the workspace are refused, so hidden tests and recordings stay hidden.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable

READ_LIMIT = 24_000  # characters of one tool answer; coding agents cut off longer ones (Codex at 10,000 tokens)


def _tool(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"name": name, "description": description, "parameters": {"type": "object", "properties": properties, "required": required,
                                                                     "additionalProperties": False}}


_PATH = {"type": "string", "description": "Path inside the folder, e.g. observations/create_task.md"}
TOOLS = [
    _tool("list_files", "List every file of the folder with its size in characters.", {}, []),
    _tool("read_file", f"Read a text file, or part of it. At most {READ_LIMIT} characters are returned; the answer says where to go on.",
          {"path": _PATH, "first_line": {"type": "integer", "description": "First line to return, counted from 1"},
           "lines": {"type": "integer", "description": "How many lines"}}, ["path"]),
    _tool("search_files", "Find lines that match a Python regular expression, in one file or in every file under a folder.",
          {"pattern": {"type": "string"}, "path": {**_PATH, "description": "File or folder to search; leave out for everything"},
           "context": {"type": "integer", "description": "Lines to show before and after each match, at most 20"}}, ["pattern"]),
    _tool("write_dupe", "Replace dupe.py completely. Use it for the first version; change parts of it with edit_dupe.",
          {"content": {"type": "string"}}, ["content"]),
    _tool("edit_dupe", "Replace one piece of dupe.py. old_text must occur exactly once.",
          {"old_text": {"type": "string"}, "new_text": {"type": "string"}}, ["old_text", "new_text"]),
    _tool("run_tests", "Check dupe.py and run all known tests. Returns how many pass and the most important mistakes with examples.", {}, []),
]


class ToolError(Exception):
    """Told to the model as a failed tool call."""


def check_input(tool: str, given: Any) -> dict[str, Any]:
    """The providers do not promise that the input fits the tool, so we check."""
    schema = next((t["parameters"] for t in TOOLS if t["name"] == tool), None)
    if schema is None:
        raise ToolError(f"there is no tool {tool}")
    if not isinstance(given, dict):
        raise ToolError("the input must be an object")
    kinds = {"string": str, "integer": int}
    for k in schema["required"]:
        if k not in given:
            raise ToolError(f"{k} is missing")
    for k, v in given.items():
        if k not in schema["properties"]:
            raise ToolError(f"unknown input {k}")
        if not isinstance(v, kinds[schema["properties"][k]["type"]]) or isinstance(v, bool):
            raise ToolError(f"{k} must be of type {schema['properties'][k]['type']}")
    return given


class Folder:
    """The workspace as the model sees it."""

    def __init__(self, root: Path, run_tests: Callable[[], str]) -> None:
        self.root, self.run_tests = root.resolve(), run_tests
        self.dupe = self.root / "dupe.py"
        self.last_test = ""  # the first line of the last test run
        self.changed = False  # dupe.py changed since then

    def _at(self, path: str) -> Path:
        p = (self.root / path).resolve()
        if p != self.root and self.root not in p.parents:
            raise ToolError("only files inside the folder can be opened")
        if not p.exists():
            raise ToolError(f"{path} does not exist")
        return p

    def _files(self, under: Path) -> list[Path]:
        if under.is_file():
            return [under]
        return sorted(p for p in under.rglob("*") if p.is_file() and not p.is_symlink() and "__pycache__" not in p.parts)

    def _name(self, p: Path) -> str:
        return p.relative_to(self.root).as_posix()

    def use(self, tool: str, given: Any) -> str:
        """Every answer but a test run ends with where the tests stood, so that a writer always knows how far it still is."""
        checked = check_input(tool, given)  # also refuses tools that do not exist
        answer = getattr(self, "_do_" + tool)(**checked)
        return answer if tool == "run_tests" else answer + "\n\n" + self.status()

    def status(self) -> str:
        if not self.last_test:
            return "[tests: not run yet in this session]"
        return f"[tests at the last run: {self.last_test}" + ("; dupe.py has changed since]" if self.changed else "]")

    def _do_list_files(self) -> str:
        return "\n".join(f"{p.stat().st_size:>8}  {self._name(p)}" for p in self._files(self.root))

    def _do_read_file(self, path: str, first_line: int = 1, lines: int | None = None) -> str:
        p = self._at(path)
        if not p.is_file():
            raise ToolError(f"{path} is a folder")
        all_lines = p.read_text(encoding="utf-8").splitlines()
        start = max(first_line, 1) - 1
        out, size = [], 0
        for line in all_lines[start: None if lines is None else start + max(lines, 0)]:
            if size + len(line) > READ_LIMIT and out:
                break
            out.append(line[:READ_LIMIT])
            size += len(line) + 1
        end = start + len(out)
        more = f"\n[lines {start + 1} to {end} of {len(all_lines)}]" if start or end < len(all_lines) else ""
        return "\n".join(out) + more

    def _do_search_files(self, pattern: str, path: str = ".", context: int = 0) -> str:
        try:
            rx = re.compile(pattern)
        except re.error as e:
            raise ToolError(f"not a valid pattern: {e}") from None
        around, out, size = min(max(context, 0), 20), [], 0
        for p in self._files(self._at(path)):
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            hits = [i for i, line in enumerate(lines) if rx.search(line)]
            shown: set[int] = set()
            for h in hits:
                for i in range(max(0, h - around), min(len(lines), h + around + 1)):
                    if i in shown:
                        continue
                    shown.add(i)
                    out.append(f"{self._name(p)}:{i + 1}{':' if i == h else '-'} {lines[i][:400]}")
                    size += len(out[-1])
                    if size > READ_LIMIT // 2:
                        return "\n".join(out) + "\n[more matches left out; search for something narrower]"
        return "\n".join(out) or "no match"

    def _do_write_dupe(self, content: str) -> str:
        self.dupe.write_text(content, encoding="utf-8", newline="\n")
        self.changed = True
        return f"written, {len(content.splitlines())} lines"

    def _do_edit_dupe(self, old_text: str, new_text: str) -> str:
        text = self.dupe.read_text(encoding="utf-8")
        n = text.count(old_text) if old_text else 0
        if n != 1:
            raise ToolError(f"old_text occurs {n} times in dupe.py; it must occur exactly once")
        self.dupe.write_text(text.replace(old_text, new_text), encoding="utf-8", newline="\n")
        self.changed = True
        return "changed"

    def _do_run_tests(self) -> str:
        text = self.run_tests()
        first = text.splitlines()[0] if text.strip() else "no result"
        self.last_test, self.changed = first.split(". First mistakes")[0], False
        return text
