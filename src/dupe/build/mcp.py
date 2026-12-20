"""The writer's tools for coding agents such as Codex, as an MCP server on standard input and output.

Only the few messages that a server with tools needs: one JSON object per line, answered in order.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, TextIO

from dupe import __version__
from dupe.build.instructions import TOOLS_ONLY
from dupe.build.tools import TOOLS, Folder, ToolError

PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")  # they do not differ in what we use
NO_METHOD, BAD_MESSAGE = -32601, -32700


def _call(folder: Folder, params: dict[str, Any], log: Path) -> dict[str, Any]:
    name, given = params.get("name", ""), params.get("arguments") or {}
    try:
        text, failed = folder.use(name, given) or "(empty)", False
    except ToolError as e:
        text, failed = str(e), True
    about = given.get("path") or given.get("pattern") or "" if isinstance(given, dict) else ""
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": round(time.time()), "tool": name, "about": str(about)[:200], "failed": failed,
                            "answer": text.splitlines()[0][:200] if failed or name == "run_tests" else f"{len(text)} characters"}) + "\n")
    return {"content": [{"type": "text", "text": text}], "isError": failed}


def _answer(folder: Folder, method: str, params: dict[str, Any], log: Path) -> dict[str, Any] | None:
    if method == "initialize":
        asked = params.get("protocolVersion")
        return {"protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0], "capabilities": {"tools": {}},
                "serverInfo": {"name": "dupe", "version": __version__}, "instructions": TOOLS_ONLY}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [{"name": t["name"], "description": t["description"], "inputSchema": t["parameters"]} for t in TOOLS]}
    if method == "tools/call":
        return _call(folder, params, log)
    return None


def serve(folder: Folder, log: Path, lines: TextIO, out: TextIO) -> None:
    """Answer until the agent closes the connection. Every tool call is noted in `log`."""
    for line in lines:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
            number, method = message.get("id"), message.get("method")
        except (ValueError, AttributeError):
            number, reply = None, {"error": {"code": BAD_MESSAGE, "message": "not a JSON-RPC message"}}
        else:
            if number is None or method is None:
                continue  # a notification or an answer: nothing to say
            try:
                result = _answer(folder, method, message.get("params") or {}, log)
                reply = {"result": result} if result is not None else {"error": {"code": NO_METHOD, "message": f"unknown method {method}"}}
            except Exception as e:  # e.g. the judge is gone: the agent should hear of it, and the server should live on
                reply = {"error": {"code": -32603, "message": f"{type(e).__name__}: {e}"}}
        out.write(json.dumps({"jsonrpc": "2.0", "id": number, **reply}) + "\n")
        out.flush()
