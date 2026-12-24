"""`dupe build` from start to finish on the made-up shop, and the tool server that coding agents use."""

import io
import json
import os
from contextlib import contextmanager
from pathlib import Path

import pytest
from test_builder import GOOD, MEMORISED, NO_LIMIT, shop  # noqa: F401
from typer.testing import CliRunner

from dupe.adapters.http_app import load_seed_file
from dupe.app import load_app
from dupe.build.loop import BuildError, Loop, check_local, stores_of
from dupe.build.mcp import serve
from dupe.build.run import Build
from dupe.build.sandbox import perform
from dupe.build.tools import TOOLS, Folder
from dupe.cli import app as cli
from dupe.conform.evaluate import load_replica_class
from dupe.explore.smart import Recorder
from dupe.probe.postgres import InUse
from dupe.traces.record import append_jsonl


@pytest.fixture
def run(shop, tmp_path):  # noqa: F811
    """A folder for a new build; the shop gets a third store, for the exam."""
    seeds = load_app("shop").seeds_dir
    for part in (".json", ".state.json", ".facts.json"):
        (seeds / f"s3{part}").write_text((seeds / f"s2{part}").read_text().replace("400", "77"))
    return tmp_path / "build"


def play(store, requests, rng, out):
    """The real app is played by the good dupe."""
    real = out.parent / "real.py"
    real.write_text(GOOD)
    app = load_app("shop")
    Recorder(app, load_seed_file(app, store), store, load_replica_class(real), rng_seed=rng).run(requests, lambda t: append_jsonl(out, t))


def start(run, said=None, **kw):
    return Loop.start(run, "shop", lambda action: perform(run, action), kw.get("learn", []), kw.get("exam", ""), 100, (said if said is not None else []).append)


def write(run, source):
    (run / "workspace" / "dupe.py").write_text(source)


def test_the_whole_way_with_a_refusal_and_an_exam(run):
    said = []
    loop = start(run, said)
    assert (loop.state.learn, loop.state.exam, loop.state.step) == (["s1", "s2"], "s3", "record")
    loop.record(play)
    assert loop.state.step == "write" and "begin with GUIDE.md" in loop.prompt.read_text()
    everything = " ".join(p.read_text() for p in (run / "workspace").rglob("*") if p.is_file())
    assert "s3" not in everything and "run_tests" in everything and "check.sh" not in everything and not (run / "workspace" / "check.sh").exists()

    write(run, "import os\n" + GOOD)
    loop.hand_in()
    assert (loop.state.step, loop.state.attempt) == ("write", 2) and "import of os" in loop.prompt.read_text()

    write(run, GOOD)
    loop = start(run, said)  # a new process goes on where the last one stopped
    loop.hand_in()
    assert loop.state.step == "exam" and "no repair is needed" in said[-1]
    loop.examine()
    results = start(run).state.results
    assert loop.state.step == "done" and len(results) == 2 and results[0] != results[1]
    for r in results:
        assert r["answers_equal"] == r["answers"] > 0 and r["tests_passed"] == r["tests"] > 0 and r["mistakes"] == ""
    assert (run / "dupe.py").read_text() == GOOD
    assert [json.loads(x)["step"] for x in (run / "private" / "log.jsonl").read_text().splitlines()][-2:] == ["exam", "done"]


def test_a_finished_build_gets_a_round_more_with_new_recordings_and_exam(run):
    said = []
    loop = start(run, said)
    with pytest.raises(BuildError, match="not finished"):
        loop.add_round(50)
    loop.record(play)
    write(run, GOOD)
    loop.hand_in()
    loop.examine()
    assert loop.state.step == "done" and len(loop.state.results) == 2

    loop.add_round(50)
    loop = start(run, said)  # as `dupe build` goes on after `dupe build-more`
    assert (loop.state.step, loop.state.round, loop.state.more, loop.state.results) == ("record", 3, 1, [])
    new = {p.stem for p, *_ in loop.to_record()}
    assert new == {"more1_s1", "more1_s2", "hidden_more1_s1", "hidden_more1_s2", "exam_more1_s3"}
    loop.record(play)
    assert loop.state.step == "exam" and "no repair is needed" in said[-1]  # the good dupe gets the new recordings right
    train = json.loads((run / "private" / "build.json").read_text())["train"]
    assert any("more1_s1" in t for t in train) and not any("hidden_more1" in t for t in train)
    loop.examine()
    assert loop.state.step == "done" and len(loop.state.results) == 3


def test_a_round_more_repairs_a_dupe_the_new_recordings_catch(run):
    said = []
    loop = start(run, said)
    loop.record(play)
    write(run, GOOD)
    loop.hand_in()
    loop.examine()
    loop.add_round(50)
    write(run, NO_LIMIT)  # as if the accepted version had a mistake only the new recordings show
    loop = start(run, said)
    loop.record(play)
    assert (loop.state.step, loop.state.round) == ("write", 3) and "new recordings" in loop.prompt.read_text()
    write(run, GOOD)  # no better than the version accepted before, which goes on to the exam if nothing better comes
    loop.hand_in()
    assert loop.state.step == "write" and "no improvement" in said[-1]


def test_kept_back_recordings_start_a_repair_and_a_bad_exam_is_told(run, monkeypatch):
    loop = start(run)
    loop.record(play)
    answers = {"check": {"text": "", "clean": False}}  # as if the recordings kept back showed mistakes
    loop.judge = lambda action: answers.get(action) or perform(run, action)
    monkeypatch.setattr("dupe.build.loop.FINISHED", 0)  # NO_LIMIT is far from finished, which is not the point here
    write(run, NO_LIMIT)
    loop.hand_in()
    assert (loop.state.round, loop.state.attempt, loop.state.step) == (2, 1, "write") and "new recordings" in loop.prompt.read_text()
    assert [Path(p).stem for p in Build(run).config["train"]] == ["known_s1", "known_s2", "later_s1", "later_s2"]
    for attempt in (2, 3):
        loop.hand_in()  # nothing was repaired
        assert loop.state.attempt == attempt and "no improvement" in loop.prompt.read_text()
    loop.hand_in()
    assert loop.state.step == "exam"  # the first version is still a dupe
    loop.examine()
    assert all(r["tests_passed"] < r["tests"] and "refund" in r["mistakes"] for r in loop.state.results)


def test_a_writer_that_stops_far_too_early_is_sent_back_but_keeps_its_version(run):
    loop = start(run)
    loop.record(play)
    write(run, NO_LIMIT)
    loop.hand_in()
    assert (loop.state.round, loop.state.attempt) == (1, 2) and "far from finished" in loop.prompt.read_text() and Build(run).config["accepted"] == 1
    for _ in range(2):  # it stops again without a change: refused, and after the last attempt the kept version takes the exam
        loop.hand_in()
    assert loop.state.round == 2 and Build(run).best.read_text() == NO_LIMIT  # on to the repair round with the kept version


def test_a_writer_that_finishes_when_sent_back_goes_on_as_usual(run):
    said = []
    loop = start(run, said)
    loop.record(play)
    write(run, NO_LIMIT)
    loop.hand_in()
    write(run, GOOD)
    loop.hand_in()
    assert Build(run).config["accepted"] == 2 and Build(run).best.read_text() == GOOD
    assert loop.state.step == "exam" and "no repair is needed" in said[-1]


def test_a_build_that_stopped_right_after_accepting_goes_on(run):
    loop = start(run)
    loop.record(play)
    write(run, GOOD)
    Build(run).submit()  # accepted, but the loop did not get to note it
    loop = start(run)
    loop.hand_in()
    assert loop.state.step == "exam" and Build(run).config["accepted"] == 1


def test_a_writer_that_wrote_nothing_is_never_accepted(run):
    loop = start(run)
    loop.record(play)
    for _ in range(3):
        assert loop.state.step == "write"
        loop.hand_in()
    assert loop.state.step == "failed" and "nothing was written" in loop.prompt.read_text() and Build(run).best is None


def test_a_recording_that_was_stopped_starts_over_and_finished_ones_stay(run):
    loop, asked = start(run), []

    def stops(store, requests, rng, out):
        asked.append(out.stem)
        if len(asked) == 3:
            out.write_text("half a line")
            raise TimeoutError("shop not ready")
        play(store, requests, rng, out)

    with pytest.raises(TimeoutError):
        loop.record(stops)
    assert [w[0].stem for w in start(run).to_record()] == ["hidden_s1", "hidden_s2", "later_s1", "later_s2", "exam1_s3", "exam2_s3"]
    start(run).record(play)
    assert start(run).state.step == "write"


def test_what_a_build_refuses(run, monkeypatch):
    with pytest.raises(BuildError, match="At least three"):
        start(run, learn=["s1"], exam="s2")
    with pytest.raises(BuildError, match="s9 is not ready"):
        start(run, learn=["s1", "s9"])
    with pytest.raises(BuildError, match="cannot be the exam"):
        start(run, learn=["s1", "s2"], exam="s2")
    start(run)
    with pytest.raises(BuildError, match="holds a build of shop"):
        start(run, learn=["s2", "s3"], exam="s1")
    with pytest.raises(BuildError, match="shop.invalid"):
        check_local(load_app("shop"))
    monkeypatch.setenv("DUPE_SHOP_URL", "http://localhost:1")
    monkeypatch.setenv("DUPE_SHOP_PG", "postgresql://u:p@db.company.com/x")
    with pytest.raises(BuildError, match="db.company.com"):
        check_local(load_app("shop"))
    monkeypatch.setenv("DUPE_SHOP_PG", "postgresql://u:p@localhost/x")
    check_local(load_app("shop"))


def test_stores_come_in_order(run):
    seeds = load_app("shop").seeds_dir
    for part in (".json", ".state.json", ".facts.json"):
        (seeds / f"s10{part}").write_text("{}")
    (seeds / "s4.json").write_text("{}")  # has no state yet
    assert stores_of(load_app("shop")) == ["s1", "s2", "s3", "s10"]


def test_the_command_hands_over_to_a_coding_agent_and_back(run, monkeypatch):
    monkeypatch.setattr("dupe.cli.build._record", lambda name, *a: play(*a))
    busy = [True]

    @contextmanager
    def alone(db):
        if busy[0]:
            raise InUse("another recording is still running")
        yield

    monkeypatch.setattr("dupe.probe.postgres.PgDatabase.alone", alone)
    monkeypatch.setenv("DUPE_SHOP_URL", "http://localhost:1")
    monkeypatch.setenv("DUPE_SHOP_PG", "postgresql://u:p@localhost/x")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(Path(__file__).parents[2] / "src")]))

    def build(*more):
        return CliRunner().invoke(cli, ["build", "shop", "--run", str(run), "--requests", "100", "--unsafe-local", *more])

    others = run / "private" / "recordings" / "known_s1.part"  # what the other recording is writing
    others.parent.mkdir(parents=True)
    others.write_text("half")
    blocked = build()
    assert blocked.exit_code == 1 and "still running" in blocked.output and others.read_text() == "half"
    busy[0] = False

    first = build()
    assert first.exit_code == 3 and "your coding agent's turn" in first.output and "build-tools" in first.output
    assert build().exit_code == 3  # asking again judges nothing
    write(run, GOOD)
    done = build("--written")
    assert done.exit_code == 0 and "EXAM 2 of 2 on store s3" in done.output and (run / "dupe.py").is_file()
    assert build().exit_code == 0


# -- the tool server -------------------------------------------------------------------

def talk(run, *messages):
    out = io.StringIO()
    b = Build(run)
    serve(Folder(b.file.parent, b.check), run / "private" / "calls.jsonl", io.StringIO("\n".join(m if isinstance(m, str) else json.dumps(m) for m in messages) + "\n"), out)
    return [json.loads(x) for x in out.getvalue().splitlines()]


def ask(number, method, **params):
    return {"jsonrpc": "2.0", "id": number, "method": method, "params": params}


def test_a_coding_agent_can_write_a_dupe_over_mcp(shop):  # noqa: F811
    got = talk(shop, ask(0, "initialize", protocolVersion="2025-06-18", capabilities={}), {"jsonrpc": "2.0", "method": "notifications/initialized"},
               ask(1, "tools/list"), ask(2, "tools/call", name="read_file", arguments={"path": "GUIDE.md", "lines": 1}),
               ask(3, "tools/call", name="write_dupe", arguments={"content": GOOD}), ask(4, "tools/call", name="run_tests"),
               ask(5, "tools/call", name="read_file", arguments={"path": "../private/build.json"}), ask(6, "tools/call", name="shell", arguments={"command": "ls"}),
               ask(7, "resources/list"), "not json", ask(8, "ping"))
    assert [g["id"] for g in got] == [0, 1, 2, 3, 4, 5, 6, 7, None, 8]
    assert got[0]["result"]["protocolVersion"] == "2025-06-18" and got[0]["result"]["capabilities"] == {"tools": {}}
    assert [t["name"] for t in got[1]["result"]["tools"]] == [t["name"] for t in TOOLS]
    assert "No mistakes left" in got[4]["result"]["content"][0]["text"]
    assert [g["result"]["isError"] for g in got[2:7]] == [False, False, False, True, True]
    assert got[7]["error"]["code"] == -32601 and got[8]["error"]["code"] == -32700 and got[9]["result"] == {}
    assert Build(shop).submit()["accepted"]
    log = [json.loads(x) for x in (shop / "private" / "calls.jsonl").read_text().splitlines()]
    assert [(c["tool"], c["failed"]) for c in log] == [("read_file", False), ("write_dupe", False), ("run_tests", False), ("read_file", True), ("shell", True)]


def test_the_tool_server_survives_a_judge_that_is_gone(shop):  # noqa: F811
    def gone():
        raise RuntimeError("the judge container does not answer")

    out = io.StringIO()
    serve(Folder(shop / "workspace", gone), shop / "private" / "calls.jsonl",
          io.StringIO(json.dumps(ask(1, "tools/call", name="run_tests")) + "\n" + json.dumps(ask(2, "ping")) + "\n"), out)
    first, second = map(json.loads, out.getvalue().splitlines())
    assert "does not answer" in first["error"]["message"] and second["result"] == {}


def test_memorised_stores_fail_the_exam(run):
    loop = start(run)
    loop.record(play)
    write(run, MEMORISED)
    loop.judge = lambda action: {"accepted": True, "reasons": [], "known": {"passed": 1, "tests": 1}, "hidden": {"passed": 1, "tests": 1}} \
        if action == "decide" else perform(run, action)
    loop.state.round = 2
    loop.hand_in()
    loop.examine()
    assert any(r["answers_equal"] < r["answers"] for r in loop.state.results)
