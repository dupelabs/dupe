"""State an app keeps outside its database (Git repositories, uploads), cleared on every reset.

The app file says where and how:

    [reset]
    container = "dupe-gitea-trial-app-1"           # the app's container, as `docker ps` names it
    run = "rm -rf /data/git/repositories/*"         # a shell command run inside it after each database restore
    restart = true                                  # or also: restart the container (apps that keep database connections open)

The command runs through Docker's own API (the socket that `docker-compose.dev.yml` gives the `dupe` service, never the
judge), so the Dupe container needs no Docker program. Use it only for local test copies.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

SOCKET = os.environ.get("DUPE_DOCKER_SOCKET", "/var/run/docker.sock")


class OutsideStateError(RuntimeError):
    pass


def _client(timeout_s: float) -> httpx.Client:
    if not os.path.exists(SOCKET):
        raise OutsideStateError(f"[reset] needs Docker: {SOCKET} is not here. Run Dupe as the README says "
                                "(docker compose -f docker-compose.dev.yml run --rm dupe ...), which passes Docker's socket in.")
    return httpx.Client(transport=httpx.HTTPTransport(uds=SOCKET), base_url="http://docker", timeout=timeout_s)


def reachable(rule: dict[str, Any]) -> None:
    """The [reset] container exists and Docker answers; nothing is run or restarted."""
    with _client(30) as c:
        if c.get(f"/containers/{rule['container']}/json").status_code == 404:
            raise OutsideStateError(f"[reset] container {rule['container']!r} was not found: `docker ps` shows the names")


def clear(rule: dict[str, Any], timeout_s: float = 60.0) -> None:
    """Run the [reset] command in the app's container and/or restart it; fail loudly if that does not work."""
    if rule.get("run"):
        _run(rule["container"], rule["run"], timeout_s)
    if rule.get("restart"):
        with _client(timeout_s) as c:
            r = c.post(f"/containers/{rule['container']}/restart", params={"t": 5})
            if r.status_code == 404:
                raise OutsideStateError(f"[reset] container {rule['container']!r} was not found: `docker ps` shows the names")
            r.raise_for_status()


def _run(container: str, run: str, timeout_s: float) -> None:
    with _client(timeout_s) as c:
        r = c.post(f"/containers/{container}/exec", json={"Cmd": ["sh", "-c", run], "AttachStdout": True, "AttachStderr": True})
        if r.status_code == 404:
            raise OutsideStateError(f"[reset] container {container!r} was not found: `docker ps` shows the names")
        r.raise_for_status()
        exec_id = r.json()["Id"]
        out = c.post(f"/exec/{exec_id}/start", json={"Detach": False, "Tty": False}).content
        code = c.get(f"/exec/{exec_id}/json").json().get("ExitCode")
    if code != 0:
        text = _plain(out)[-500:]
        raise OutsideStateError(f"[reset] `{run}` in {container} exited with {code}: {text}")


def _plain(stream: bytes) -> str:
    """Docker's multiplexed output (an 8-byte header before each chunk) as text."""
    out, i = [], 0
    while i + 8 <= len(stream):
        size = int.from_bytes(stream[i + 4:i + 8], "big")
        out.append(stream[i + 8:i + 8 + size])
        i += 8 + size
    return b"".join(out).decode("utf-8", "replace") if out else stream.decode("utf-8", "replace")
