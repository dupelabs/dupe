"""The AI writer with a scripted model: what it may do, what it costs, and that its work is judged elsewhere."""

import json
import os
import threading
import time
from types import SimpleNamespace as NS

import pytest
from test_builder import GOOD, NO_LIMIT, shop  # noqa: F401

from dupe.build.models import Busy, Turn, Usage, patiently
from dupe.build.run import Build
from dupe.build.sandbox import EXCHANGE, SandboxError, ask, run_apart, serve
from dupe.build.tools import Folder, ToolError
from dupe.build.workspace import create
from dupe.build.writer import Spent, Writer


class Model:
    """Answers with the scripted turns and keeps what it was sent."""

    def __init__(self, *turns, output=1000):
        self.turns, self.sent, self.output = list(turns), [], output
        self.beta = NS(messages=self)

    def stream(self, **request):
        self.sent.append(json.loads(json.dumps(request)))
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        content = [{"type": "text", "text": turn}] if isinstance(turn, str) else [
            {"type": "tool_use", "id": f"t{len(self.sent)}_{i}", "name": n, "input": given} for i, (n, given) in enumerate(turn)]
        message = NS(model=request["model"], stop_reason="end_turn" if isinstance(turn, str) else "tool_use", stop_details=None,
                     usage=NS(input_tokens=10, output_tokens=self.output, cache_read_input_tokens=100, cache_creation_input_tokens=50),
                     to_dict=lambda: {"content": content})
        return _Stream(message)


class _Stream:
    def __init__(self, message):
        self.message = message

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.message


def last_results(model):
    return [b for b in model.sent[-1]["messages"][-1]["content"] if b["type"] == "tool_result"]


@pytest.fixture
def run(shop):  # noqa: F811
    return shop


def writer(run, model, dollars=10.0):
    b = Build(run)
    return Writer(Folder(b.file.parent, b.check), b.private / "writer.json", dollars, "claude-opus-5-5", client=model)


def test_it_writes_tests_repairs_and_is_accepted(run):
    model = Model([("read_file", {"path": "GUIDE.md"}), ("list_files", {})], [("write_dupe", {"content": NO_LIMIT})], [("run_tests", {})],
                  [("edit_dupe", {"old_text": 'if o["status"] == "new"', "new_text": 'if body["amount"] > o["total"] - o["refunded"] or o["status"] == "new"'}),
                   ("run_tests", {})], "All done.")
    done = writer(run, model).run()
    assert (done.reason, done.report) == ("finished", "All done.")
    assert "No mistakes left" in last_results(model)[1]["content"]
    assert Build(run).submit()["accepted"]
    sent = model.sent[1]["messages"]
    assert model.sent[0]["messages"] == sent[:1] and [m["role"] for m in sent] == ["user", "assistant", "user"]  # only ever appended to


@pytest.mark.parametrize("path", ["../private/build.json", "..", "/etc/passwd", "stores/../../private", "observations/../../../x"])
def test_it_cannot_look_outside_its_folder(run, path):
    folder = Folder(run / "workspace", lambda: "")
    for tool, given in (("read_file", {"path": path}), ("search_files", {"pattern": ".", "path": path})):
        with pytest.raises(ToolError, match="inside the folder"):
            folder.use(tool, given)


def test_links_out_of_the_folder_are_not_followed(run):
    (run / "workspace" / "way_out").symlink_to(run / "private")
    folder = Folder(run / "workspace", lambda: "")
    with pytest.raises(ToolError, match="inside the folder"):
        folder.use("read_file", {"path": "way_out/build.json"})
    assert "build.json" not in folder.use("list_files", {}) and folder.use("search_files", {"pattern": '"accepted"'}).startswith("no match\n")


def test_wrong_tool_calls_are_told_to_the_model(run):
    model = Model([("read_file", {}), ("read_file", {"path": 3}), ("shell", {"command": "ls"}), ("edit_dupe", {"old_text": "nowhere", "new_text": ""}),
                   ("search_files", {"pattern": "("})], "ok")
    writer(run, model).run()
    r = last_results(model)
    assert all(x["is_error"] for x in r)
    assert [w in x["content"] for w, x in zip(("path is missing", "must be of type", "no tool shell", "occurs 0 times", "not a valid pattern"), r)] == [True] * 5


def test_long_files_come_in_parts(run):
    (run / "workspace" / "long.md").write_text("\n".join("x" * 99 for _ in range(1000)))
    folder = Folder(run / "workspace", lambda: "")
    first = folder.use("read_file", {"path": "long.md"})
    assert len(first) < 25_000 and "[lines 1 to 240 of 1000]" in first
    assert folder.use("read_file", {"path": "long.md", "first_line": 1000, "lines": 5}).startswith("x" * 99)


def test_it_stops_at_the_cost_limit_after_a_warning(run):
    model = Model(*[[("list_files", {})]] * 20, output=50_000)  # about a dollar a turn
    done = writer(run, model, dollars=5.0).run()
    assert done.reason == "budget" and len(model.sent) == 5
    told = [b["text"] for m in model.sent[-1]["messages"] if m["role"] == "user" and isinstance(m["content"], list) for b in m["content"] if b["type"] == "text"]
    assert len(told) == 1 and "budget" in told[0]


def test_costs():
    s = Spent()
    s.add(Turn([], [], "", False, Usage(1_000_000, 100_000, 1_000_000, 1_000_000), "claude-opus-5-5"))
    assert s.dollars == pytest.approx(4 + 2 + 0.2 + 5)


def test_a_stopped_run_goes_on_and_a_new_round_keeps_the_conversation(run):
    with pytest.raises(ConnectionError):
        writer(run, Model([("write_dupe", {"content": GOOD})], ConnectionError())).run()
    model = Model("Done.")
    assert writer(run, model).run().report == "Done." and len(model.sent[0]["messages"]) == 3
    assert writer(run, Model()).run().report == "Done."  # nothing left to do: no request
    again = Model("Repaired.")
    assert writer(run, again).run("There are new recordings.").report == "Repaired."
    assert again.sent[0]["messages"][-1]["content"] == "There are new recordings."


def test_the_judge_container_answers_through_the_shared_folder(run, tmp_path, monkeypatch):
    (run / "workspace" / "dupe.py").write_text(GOOD)
    monkeypatch.setenv(EXCHANGE, str(tmp_path / "exchange"))
    (tmp_path / "exchange").mkdir()
    stop = threading.Event()

    def judge():
        while not stop.is_set():
            serve(tmp_path / "exchange", once=True)
            time.sleep(0.05)

    t = threading.Thread(target=judge)
    t.start()
    try:
        assert "No mistakes left" in ask(run, "check")["text"]
        assert ask(run, "decide")["accepted"] and Build(run).config["accepted"] == 0  # the judge only decides
        with pytest.raises(SandboxError, match="unknown action"):
            ask(run, "delete")
    finally:
        stop.set()
        t.join()


def test_nothing_the_ai_wrote_runs_here_without_a_judge(run, monkeypatch):
    monkeypatch.delenv(EXCHANGE, raising=False)
    with pytest.raises(SandboxError, match="no judge container"):
        ask(run, "check")


def test_a_dupe_that_never_ends_only_fails_its_tests(run):
    (run / "workspace" / "dupe.py").write_text(GOOD.replace('        o = self.order(i)\n        if o["status"] != "new"', '        while True:\n            pass\n        if o["status"] != "new"'))
    assert "never ends" in run_apart(run, "check", time_limit=4)["text"]


def test_keys_do_not_reach_the_tests(run, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    seen = {}
    monkeypatch.setattr("dupe.build.sandbox.subprocess.run", lambda *a, env, **k: seen.update(env) or NS(returncode=0, stdout="{}"))
    run_apart(run, "check")
    assert "PATH" in seen and "ANTHROPIC_API_KEY" not in seen and "ANTHROPIC_API_KEY" in os.environ


def test_two_builds_with_the_same_folder_name_keep_their_own_tests(run, tmp_path):
    check = [str(p) for p in Build(run).config["check"]]
    from pathlib import Path

    other = tmp_path / "other" / run.name
    create(other, "shop", ["s1"], [Path(p) for p in check], [Path(p) for p in check], "true")
    assert {t.trace.seed_id for t in Build(run).tests("train")} == {"s1"} and {t.trace.seed_id for t in Build(other).tests("train")} == {"s2"}


class Step(dict):
    type = property(lambda self: self["type"])

    def model_dump(self, **_):
        return dict(self)


class GeminiModel:
    def __init__(self, *turns):
        self.turns, self.sent = list(turns), []
        self.interactions = self

    def create(self, timeout, **request):
        self.sent.append(json.loads(json.dumps(request)))
        turn = self.turns.pop(0)
        steps = [Step(type="thought", signature="c2ln")] + ([Step(type="model_output", content=[{"type": "text", "text": turn}])] if isinstance(turn, str) else [
            Step(type="function_call", id=f"f{len(self.sent)}_{i}", name=n, arguments=given) for i, (n, given) in enumerate(turn)])
        return NS(status="completed" if isinstance(turn, str) else "requires_action", steps=steps, errors=None,
                  usage=NS(total_input_tokens=1000, total_cached_tokens=600, total_output_tokens=10, total_thought_tokens=90))


def test_gemini_goes_through_the_same_loop(run):
    b, model = Build(run), GeminiModel([("write_dupe", {"content": GOOD}), ("shell", {})], [("run_tests", {})], "Done.")
    done = Writer(Folder(b.file.parent, b.check), b.private / "writer.json", 5, "gemini-4-carbon", client=model).run()
    assert done.report == "Done." and Build(run).submit()["accepted"]
    last = model.sent[-1]
    assert [s["type"] for s in last["input"]] == ["user_input", "thought", "function_call", "function_call", "function_result", "function_result",
                                                  "thought", "function_call", "function_result"]
    assert last["input"][5]["is_error"] and last["input"][4]["call_id"] == "f1_0" and last["store"] is False
    assert "No mistakes left" in last["input"][-1]["result"][0]["text"]
    assert (done.spent.input, done.spent.cache_read, done.spent.output) == (1200, 1800, 300)
    with pytest.raises(ValueError, match="started with gemini"):
        writer(run, Model())


class Refusal(Exception):
    def __init__(self, status, after=None):
        super().__init__("no room")
        self.status_code, self.response = status, NS(headers={"retry-after": after} if after else {})


def test_short_limits_are_waited_out_and_daily_ones_end_the_run(run):
    waits, said = [], []
    answers = [Refusal(503, "90"), Refusal(429, "45"), "fine"]

    def call():
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    assert patiently(call, said.append, waits.append) == "fine" and waits == [90, 300] and "overloaded" in said[0]
    answers[:] = [Refusal(429, "72000")]
    with pytest.raises(Busy):
        patiently(call, said.append, waits.append)
    answers[:] = [Refusal(400)]
    with pytest.raises(Refusal):
        patiently(call, said.append, waits.append)
    b, model = Build(run), GeminiModel([("write_dupe", {"content": GOOD})])
    model.turns.append("unused")
    first = model.create

    def create(**r):
        if model.sent:
            raise Refusal(429, "72000")
        return first(**r)

    model.create = create
    w = Writer(Folder(b.file.parent, b.check), b.private / "writer.json", 5, "gemini-4-hydrogen", client=model)
    assert w.run().reason == "busy"
    again = GeminiModel("Done.")
    assert Writer(Folder(b.file.parent, b.check), b.private / "writer.json", 5, "gemini-4-hydrogen", client=again).run().report == "Done."
    assert len(again.sent[0]["input"]) == 4


def test_every_answer_says_where_the_tests_stood(tmp_path):
    (tmp_path / "dupe.py").write_text("x = 1\n")
    (tmp_path / "GUIDE.md").write_text("guide\n")
    folder = Folder(tmp_path, lambda: "3 of 10 tests pass (30.0%). First mistakes by kind: crash 0\nmore")
    assert folder.use("read_file", {"path": "GUIDE.md"}).endswith("[tests: not run yet in this session]")
    assert folder.use("run_tests", {}).startswith("3 of 10") and "[tests" not in folder.use("run_tests", {})
    assert folder.use("list_files", {}).endswith("[tests at the last run: 3 of 10 tests pass (30.0%)]")
    folder.use("edit_dupe", {"old_text": "x = 1", "new_text": "x = 2"})
    assert folder.use("read_file", {"path": "GUIDE.md"}).endswith("3 of 10 tests pass (30.0%); dupe.py has changed since]")
