"""DupeBench on the made-up shop: the same recordings for every model, and a table of the results."""

import json

import pytest
from test_builder import GOOD, MEMORISED, shop  # noqa: F401
from test_loop import play

from dupe.app import load_app
from dupe.build.dupebench import EXAM_STORE, entry, prepare, table
from dupe.build.loop import KINDS, Loop, stores_of
from dupe.build.sandbox import perform


@pytest.fixture
def root(shop, tmp_path):  # noqa: F811
    seeds = load_app("shop").seeds_dir
    for part in (".json", ".state.json", ".facts.json"):
        (seeds / f"{EXAM_STORE}{part}").write_text((seeds / f"s2{part}").read_text().replace("400", "77"))
    pack = tmp_path / "bench" / "packs" / "shop"
    pack.mkdir(parents=True)
    for kind, (_, rng) in KINDS.items():
        for store in ("s1", "s2"):
            play(store, 60, rng, pack / f"{kind}_{store}.jsonl")
    for n in (1, 2):
        play(EXAM_STORE, 60, n + 3, pack / f"exam{n}_{EXAM_STORE}.jsonl")
    return tmp_path / "bench"


def build(root, name, source):
    run = prepare(name, "shop", root)
    loop = Loop(run, lambda action: perform(run, action))
    loop.record(lambda *a: pytest.fail("nothing is recorded: every model gets the same recordings"))
    (run / "workspace" / "dupe.py").write_text(source)
    while loop.state.step == "write":
        loop.hand_in()
    if loop.state.step == "exam":
        loop.examine()
    return run


def test_models_are_compared_on_the_same_recordings(root):
    good, bad = build(root, "good", GOOD), build(root, "bad", "import os\n" + GOOD)
    unfinished = prepare("unfinished", "shop", root)
    assert prepare("good", "shop", root) == good and entry(good).score == 1.0  # a finished build is left alone
    assert entry(bad).score == 0.0 and entry(unfinished).score is None
    for f in (root / "packs" / "shop").glob("*.jsonl"):
        assert f.read_bytes() == (good / "private" / "recordings" / f.name).read_bytes()
    seen = " ".join(p.read_text() for p in (good / "workspace").rglob("*") if p.is_file() and p.suffix != ".pyc")
    assert EXAM_STORE not in seen and json.loads((good / "private" / "loop.json").read_text())["learn"] == ["s1", "s2"]
    lines = table(root).splitlines()
    assert [x.split(" | ")[0] for x in lines[2:]] == ["| good", "| bad", "| unfinished"] and "100.0%" in lines[2] and "failed" in lines[3]


def test_an_incomplete_pack_is_refused_and_private_stores_stay_out_of_ordinary_builds(root, tmp_path):
    (root / "packs" / "shop" / f"exam2_{EXAM_STORE}.jsonl").unlink()
    with pytest.raises(FileNotFoundError, match="exam2_x1"):
        prepare("late", "shop", root)
    assert not (root / "late" / "shop").exists()
    seeds = load_app("shop").seeds_dir
    for part in (".json", ".state.json", ".facts.json"):
        (seeds / f"s3{part}").write_text((seeds / f"s2{part}").read_text())
    assert stores_of(load_app("shop"))[-1] == EXAM_STORE
    usual = Loop.start(tmp_path / "usual", "shop", lambda _: {}, [], "", 60).state
    assert (usual.learn, usual.exam) == (["s1", "s2"], "s3")
