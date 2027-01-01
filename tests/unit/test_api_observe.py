"""API-only observation: state read through the app's own GET requests (docs/API-ONLY.md)."""

import httpx

from dupe.adapters.api_observe import ApiObserver, http_get, kind_of_symbol
from dupe.conform.compare import verdict
from dupe.conform.diff import diff


def app(state):
    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/foods":
            return httpx.Response(200, json={"page": 1, "items": list(state["foods"].values())})
        if path.startswith("/api/short-urls/"):
            code = path.rsplit("/", 1)[1]
            return httpx.Response(200, json=state["links"][code]) if code in state["links"] else httpx.Response(404, json={})
        return httpx.Response(404, json={})
    return httpx.Client(base_url="http://app", transport=httpx.MockTransport(handle))


READS = [{"kind": "food", "path": "/api/foods"},
         {"kind": "short_url", "path": "/api/short-urls/{short_url}", "key": "shortCode"}]


def test_lists_and_known_items_become_rows_and_changes_show_in_the_usual_diff():
    state = {"foods": {"a": {"id": "a", "name": "salt", "updatedAt": "t1"}},
             "links": {"x1": {"shortCode": "x1", "longUrl": "https://a"}}}
    obs = ApiObserver(http_get(app(state), dict), READS, ignore=("updatedAt",))
    bindings = {"short_url_new1": "x1", "food1x1": "a"}
    before = obs.observe(bindings)
    assert before.complete and before.entities["api:/api/foods"] == [{"id": "a", "name": "salt"}]
    assert before.entities["api:/api/short-urls/{short_url}"] == [{"shortCode": "x1", "longUrl": "https://a", "id": "x1"}]
    state["foods"]["a"]["name"] = "pepper"
    del state["links"]["x1"]  # deleted: its read answers 404, so it leaves the table
    changes = diff(before.entities, obs.observe(bindings).entities, {})
    assert [(c.table, c.kind) for c in changes] == [("api:/api/foods", "changed"), ("api:/api/short-urls/{short_url}", "removed")]
    assert changes[0].fields == {"name": ("salt", "pepper")}


def test_symbols_name_their_kind_and_a_failing_read_marks_the_observation_incomplete():
    assert [kind_of_symbol(s) for s in ("food_new1", "food1x3", "food2", "short_url_new2")] == ["food", "food", "food", "short_url"]
    broken = httpx.Client(base_url="http://app", transport=httpx.MockTransport(lambda r: httpx.Response(500, json={})))
    assert not ApiObserver(http_get(broken, dict), READS[:1]).observe({}).complete


def test_the_order_of_nested_items_is_not_state():
    a = {"lists": {"l": {"id": "l", "listItems": [{"id": "2", "n": 1}, {"id": "1", "n": 2}]}}}
    b = {"lists": {"l": {"id": "l", "listItems": [{"id": "1", "n": 2}, {"id": "2", "n": 1}]}}}

    def client(state):
        return httpx.Client(base_url="http://app", transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json=state["lists"]["l"])))
    reads = [{"kind": "list", "path": "/lists/{list}"}]
    seen = [ApiObserver(http_get(client(s), dict), reads).observe({"list1": "l"}).entities for s in (a, b)]
    assert seen[0] == seen[1]
    # new items get different random IDs on the real app and on a copy: content, not ID, decides the order on both
    real = {"lists": {"l": {"id": "l", "labels": [{"id": "f3", "name": "b"}, {"id": "a9", "name": "a"}]}}}
    copy = {"lists": {"l": {"id": "l", "labels": [{"id": "07", "name": "b"}, {"id": "c1", "name": "a"}]}}}
    names = [[x["name"] for x in ApiObserver(http_get(client(s), dict), reads).observe({"list1": "l"}).entities["api:/lists/{list}"][0]["labels"]]
             for s in (real, copy)]
    assert names == [["a", "b"], ["a", "b"]]


def step(method, status, changes):
    return {"label": "x", "action": {"method": method}, "status": status, "error_type": None, "error_message": None,
            "changes": changes}


def test_three_verdicts_a_write_nobody_can_see_is_unverified_only_without_a_database():
    seen = [{"table": "api:/api/foods", "kind": "changed", "key": ["a"], "fields": {"name": ["salt", "pepper"]}}]
    real = {"steps": [step("PUT", 200, seen), step("POST", 201, [])]}
    same = {"steps": [step("PUT", 200, seen), step("POST", 201, [])]}
    other = {"steps": [step("PUT", 200, []), step("POST", 201, [])]}
    assert verdict(real, same)[0] == "matched"                       # with a database, no change is a fact
    assert verdict(real, same, api_only=True)[:3:2] == ("unverified", [1])
    assert verdict(real, other, api_only=True)[0] == "differed"


def test_an_api_only_app_file_has_reads_and_no_tables():
    from pathlib import Path

    from dupe.app import parse_app
    from dupe.onboard.draft import api_reads, draft, write
    from dupe.onboard.spec import Field, SpecOp
    ops = [SpecOp("POST", "/api/foods", new_id="id", fields=(Field("name", "string", required=True),)),
           SpecOp("GET", "/api/foods/{id}", params=("id",)), SpecOp("GET", "/api/tags"), SpecOp("GET", "/api/foods/empty"),
           SpecOp("POST", "/api/units", new_id="id", fields=(Field("name", "string", required=True),)),
           SpecOp("GET", "/api/units/{id}", params=("id",)), SpecOp("GET", "/api/units")]
    d = draft(ops)
    reads = api_reads(d, ops)
    assert reads == [{"kind": "food", "path": "/api/foods/{food}"},   # no list: one read per known food
                     {"kind": "unit", "path": "/api/units"},          # a list finds every unit
                     {"kind": "tag", "path": "/api/tags"}]            # /api/foods/empty is not a list
    text = write("shop", "1", d, {"http": {"base_url": "http://app", "ready": {"path": "/api/tags"}},
                                  "observe": {"mode": "api", "reads": reads},
                                  "auth.admin": {"token": "t", "header": "Authorization", "value": "Bearer {token}"}}, {}, [])
    assert "[tables]" not in text
    app = parse_app(text, Path("apps/shop"))
    assert app.observe["mode"] == "api" and not app.database and not app.tables


def test_an_api_only_reset_deletes_only_what_dupe_made_and_makes_the_seed_again(tmp_path):
    import json

    from dupe.adapters.http_app import HttpAppDriver
    from dupe.app import parse_app
    from dupe.contracts import Action
    (tmp_path / "seeds").mkdir()
    (tmp_path / "seeds" / "s1.plan.toml").write_text(
        '[[steps]]\nmethod = "POST"\npath = "/api/foods"\nbody = { name = "salt" }\nbind = { food1 = "id" }\n')
    app = parse_app("""name = "shop"
version = "1"
[http]
base_url = "http://app"
ready = { path = "/api/foods" }
[observe]
mode = "api"
reads = [{ kind = "food", path = "/api/foods" }]
[entities]
food = []
[[operations]]
name = "create_food"
method = "POST"
path = "/api/foods"
body = { name = "x" }
actor = "anonymous"
creates = { entity = "food", symbol = "food_new", path = "id" }
[[operations]]
name = "delete_food"
method = "DELETE"
path = "/api/foods/{food}"
actor = "anonymous"
""", tmp_path)
    foods = {"old": {"id": "old", "name": "not ours"}}   # was in the account before Dupe came

    def handle(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            new = {"id": f"f{len(foods)}", **json.loads(req.content)}
            foods[new["id"]] = new
            return httpx.Response(201, json=new)
        if req.method == "DELETE":
            return httpx.Response(200, json=foods.pop(req.url.path.rsplit("/", 1)[1])) if req.url.path.rsplit("/", 1)[1] in foods \
                else httpx.Response(404, json={})
        return httpx.Response(200, json=list(foods.values()))

    d = HttpAppDriver(app)
    d.http = httpx.Client(base_url="http://app", transport=httpx.MockTransport(handle))
    d.reset("s1")
    assert d.bindings == {"food1": "f1"} and set(foods) == {"old", "f1"}
    d.call(Action(method="POST", path="/api/foods", body={"name": "pepper"}))          # a run makes one more
    d.call(Action(method="DELETE", path="/api/foods/f1"))                               # and deletes the seed's
    assert json.loads((tmp_path / ".created.json").read_text()) == [["food", "f1"], ["food", "f2"]]
    d.reset("s1")
    assert [f["name"] for f in foods.values()] == ["not ours", "salt"]                  # only Dupe's own were deleted
    assert HttpAppDriver(app).created == [["food", d.bindings["food1"]]]               # the ledger outlives the driver


def test_items_that_differ_only_by_id_are_ordered_by_their_names_once_named():
    from dupe.traces.fixture import _by_name
    real = [{"id": "<id:7>", "note": "", "checked": True}, {"id": "<id:5>", "note": "", "checked": True}]
    copy = [{"id": "<id:5>", "note": "", "checked": True}, {"id": "<id:7>", "note": "", "checked": True}]
    assert _by_name({"items": real}) == _by_name({"items": copy})
    assert _by_name([1, {"a": [3, 2]}]) == [1, {"a": [3, 2]}]     # lists of plain values keep their order


def test_a_write_that_changed_nothing_is_checked_only_if_the_reads_show_every_field_it_sends():
    from dupe.adapters.api_observe import covers
    reads = [{"kind": "item", "path": "/items/{item}"}, {"kind": "food", "path": "/foods"}]
    fields = {"/items/{item}": {"id", "note", "checked"}, "/foods": {"id", "name"}}
    assert covers(reads, fields, {"path": "/items/x1", "body": {"note": "a", "checked": True}})
    assert covers(reads, fields, {"path": "/items", "body": [{"note": "a"}]})               # a bulk body
    assert covers(reads, fields, {"path": "/foods/f1", "body": {}})                          # a delete
    assert not covers(reads, fields, {"path": "/items/x1", "body": {"note": "a", "secret": 1}})  # a field nobody reads
    assert not covers(reads, fields, {"path": "/units/u1", "body": {"name": "g"}})         # a kind nobody reads
    real = {"steps": [{"label": "x", "action": {"method": "PUT", "path": "/items/x1", "body": {"note": "a"}}, "status": 200,
                       "error_type": None, "error_message": None, "changes": []}]}
    assert verdict(real, real, api_only=True)[0] == "unverified"
    assert verdict(real, real, api_only=True, covered=lambda a: covers(reads, fields, a))[0] == "matched"


def test_a_reset_with_nothing_to_delete_works_and_a_thing_still_in_use_goes_in_a_later_pass(tmp_path):
    import json

    from dupe.adapters.http_app import HttpAppDriver
    from dupe.app import parse_app
    app = parse_app("""name = "shop"
version = "1"
[http]
base_url = "http://app"
ready = { path = "/api/units" }
[observe]
mode = "api"
reads = [{ kind = "unit", path = "/api/units" }]
[entities]
unit = []
food = []
[[operations]]
name = "create_unit"
method = "POST"
path = "/api/units"
actor = "anonymous"
creates = { entity = "unit", symbol = "unit_new", path = "id" }
[[operations]]
name = "delete_unit"
method = "DELETE"
path = "/api/units/{unit}"
actor = "anonymous"
[[operations]]
name = "create_food"
method = "POST"
path = "/api/foods"
actor = "anonymous"
creates = { entity = "food", symbol = "food_new", path = "id" }
[[operations]]
name = "delete_food"
method = "DELETE"
path = "/api/foods/{food}"
actor = "anonymous"
""", tmp_path)
    alive = {"u1", "f1"}

    def handle(req: httpx.Request) -> httpx.Response:
        gone = req.url.path.rsplit("/", 1)[1]
        if gone == "u1" and "f1" in alive:
            return httpx.Response(409, json={"message": "unit in use by a food"})
        alive.discard(gone)
        return httpx.Response(200, json={})

    d = HttpAppDriver(app)
    d.http = httpx.Client(base_url="http://app", transport=httpx.MockTransport(handle))
    d.take_back()                                                     # nothing recorded yet
    d.created = [["food", "f1"], ["unit", "u1"]]                      # the unit was made last, so it is deleted first
    d.take_back()
    assert not alive and d.created == [] and json.loads((tmp_path / ".created.json").read_text()) == []


def test_a_copy_of_an_api_only_app_is_seen_through_its_own_get_requests(tmp_path, monkeypatch):
    import json

    from dupe.app import parse_app
    from dupe.replica import runtime
    app = parse_app("""name = "shop"
version = "1"
[http]
base_url = "http://app"
ready = { path = "/api/foods" }
[observe]
mode = "api"
reads = [{ kind = "food", path = "/api/foods" }]
[entities]
food = []
""", tmp_path)
    monkeypatch.setattr(runtime, "load_app", lambda name: app)
    (tmp_path / "seeds").mkdir()
    (tmp_path / "seeds" / "s1.state.json").write_text(json.dumps({"api:/api/foods": [{"id": 1, "name": "salt"}]}))
    (tmp_path / "seeds" / "s1.json").write_text(json.dumps({"bindings": {"food1": "1"}}))

    class Copy(runtime.Replica):
        app_name = "shop"

        def routes(self):
            return [("GET", "/api/foods", self.foods)]

        def foods(self, body):
            return {"items": [{**f, "name": f["name"].upper()} for f in self.state["api:/api/foods"]]}  # what its API says

    c = Copy()
    c.reset("s1")
    assert c.observe().entities == {"api:/api/foods": [{"id": 1, "name": "SALT"}]}   # its answers, not its internal state


def test_an_edit_is_seen_even_when_the_id_is_on_the_ignore_list_and_rows_share_no_key():
    # John6666's Gitea case: "id" was ignored (it differs between two identical creates), so no row had a key,
    # every row fell into one slot, and edits to all but the last row disappeared
    labels = [{"id": i, "name": n, "color": "#000000"} for i, n in ((1, "Alpha"), (2, "Beta"), (3, "Gamma"))]

    def seen(rows):
        return ApiObserver(http_get(httpx.Client(base_url="http://app", transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json=rows))), dict), [{"kind": "label", "path": "/labels"}], ignore=("id",)).observe({}).entities

    for edited in (0, 2):  # the first row, then the last
        after = [dict(r) for r in labels]
        after[edited]["color"] = "#ff0000"
        changes = diff(seen(labels), seen(after), {})
        assert [(c.kind, c.fields) for c in changes] == [("changed", {"color": ("#000000", "#ff0000")})]
    # rows that really have no key are still told apart, by their place, and never merged
    bare = [{"name": "Alpha"}, {"name": "Beta"}]
    assert len(diff({"t": bare}, {"t": [{"name": "Alpha!"}, {"name": "Beta"}]}, {})) == 1


def test_rows_that_cannot_be_told_apart_are_reported():
    from dupe.conform.diff import key_problems
    assert key_problems({"api:/labels": [{"name": "a"}, {"name": "b"}], "api:/tags": [{"id": 1}, {"id": 1}, {"id": 2}],
                         "api:/ok": [{"id": 1}, {"id": 2}]}) == {"api:/labels": "2 of 2 rows have no id", "api:/tags": "1 rows share one"}


def test_a_list_under_a_parent_is_read_for_every_known_parent():
    asked = []

    def handle(req):
        asked.append(req.url.path)
        return httpx.Response(200, json=[{"id": req.url.path.count("/"), "repo": req.url.path.split("/")[3]}])
    reads = [{"kind": "label", "path": "/repos/{owner}/{repo}/labels"}]
    ApiObserver(http_get(httpx.Client(base_url="http://app", transport=httpx.MockTransport(handle)), dict), reads).observe(
        {"owner1": "ann", "repo1": "one", "repo2": "two"})
    assert sorted(asked) == ["/repos/ann/one/labels", "/repos/ann/two/labels"]


def test_tasks_can_be_made_from_recordings_of_an_api_only_app(tmp_path):
    from dupe.app import parse_app
    from dupe.practice.tasks import describe
    app = parse_app("""name = "shop"
version = "1"
[http]
base_url = "http://app"
ready = { path = "/api/foods" }
[observe]
mode = "api"
reads = [{ kind = "food", path = "/api/foods" }]
[entities]
food = []
""", tmp_path)
    before = {"api:/api/foods": [{"id": 1, "name": "salt"}]}
    after = {"api:/api/foods": [{"id": 1, "name": "salt"}, {"id": 2, "name": "pepper"}]}
    assert describe(app, before, after) == 'Add a food with name "pepper".'


def test_rows_of_an_api_only_app_keep_their_names_when_nested_ids_and_times_are_new():
    import re

    from dupe.traces.canonical import seed_labels
    uuid = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
    g, t1, t2 = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222", "33333333-3333-4333-8333-333333333333"

    def state(nested_id, when):  # after a reset, a food's nested label is made again: new ID, new time
        return {"api:/tags": [{"id": t1, "groupId": g, "name": "a"}, {"id": t2, "groupId": g, "name": "b"}],
                "api:/foods": [{"id": "44444444-4444-4444-8444-444444444444", "groupId": g,
                                "label": {"id": nested_id, "createdAt": when}}]}
    one = seed_labels(state("55555555-5555-4555-8555-555555555555", "2026-12-30T10:00:00Z"), uuid)
    two = seed_labels(state("66666666-6666-4666-8666-666666666666", "2026-12-31T11:00:00Z"), uuid)
    assert one[t1] == two[t1] and one[t2] == two[t2] and one[g] == two[g]


def test_swapping_which_new_list_gets_which_item_fails_the_check(tmp_path):
    # John6666: every ID made during a task was written "#", so putting A in the second new list and B in the first read
    # exactly like the right answer
    from dupe.app import parse_app
    from dupe.practice.tasks import changes
    app = parse_app("""name = "shop"
version = "1"
[http]
base_url = "http://app"
ready = { path = "/lists" }
[ids]
style = "uuid"
pattern = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
[observe]
mode = "api"
reads = [{ kind = "list", path = "/lists" }, { kind = "item", path = "/items" }]
[entities]
list = []
item = []
""", tmp_path)
    u = lambda n: f"{n:08d}-0000-4000-8000-000000000000"  # noqa: E731
    before = {"api:/lists": [], "api:/items": [{"id": u(1), "note": "A", "list": None}, {"id": u(2), "note": "B", "list": None}]}

    def after(a_in, b_in):  # two new lists, "Weekly" and "Party"
        lists = [{"id": u(10), "name": "Weekly"}, {"id": u(11), "name": "Party"}]
        by = {"Weekly": u(10), "Party": u(11)}
        return {"api:/lists": lists, "api:/items": [{"id": u(1), "note": "A", "list": by[a_in]}, {"id": u(2), "note": "B", "list": by[b_in]}]}
    right, swapped = changes(app, before, after("Weekly", "Party")), changes(app, before, after("Party", "Weekly"))
    assert right != swapped
