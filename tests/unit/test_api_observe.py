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
