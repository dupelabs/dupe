"""dupe init: a first app file from an OpenAPI description (no running app needed for these)."""

from pathlib import Path

from dupe.app import parse_app
from dupe.onboard.draft import draft, entity_of, op_name, select, singular, values_for, write
from dupe.onboard.probe import error_fields, pick_tables
from dupe.onboard.spec import Field, Spec, SpecOp, parse
from dupe.onboard.stores import bodies_to_try

TASK = {"type": "object", "required": ["title"], "properties": {
    "id": {"type": "integer", "readOnly": True}, "title": {"type": "string"}, "done": {"type": "boolean"},
    "priority": {"type": "integer"}, "project_id": {"type": "integer"}, "hex_color": {"type": "string"},
    "status": {"type": "string", "enum": ["open", "closed"]}, "created": {"type": "string", "format": "date-time"},
    "labels": {"type": "array", "items": {"type": "string"}}}}
DOC = {
    "openapi": "3.0.0", "info": {"title": "Tasks", "version": "1.2"}, "servers": [{"url": "https://x.test/api/v1"}],
    "components": {"schemas": {"Task": TASK, "Wrapped": {"type": "object", "properties": {"data": {"$ref": "#/components/schemas/Task"}}}}},
    "paths": {
        "/projects/{id}/tasks": {"put": {"summary": "Creates a task", "parameters": [{"name": "id", "in": "path"}],
                                         "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Task"}}}},
                                         "responses": {"201": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Wrapped"}}}}}},
                                 "get": {"summary": "List tasks", "parameters": [{"name": "id", "in": "path"}], "responses": {}}},
        "/tasks/{taskID}": {"get": {"summary": "Get a task", "parameters": [{"name": "taskID", "in": "path"}], "responses": {}},
                            "post": {"operationId": "updateTask", "parameters": [{"name": "taskID", "in": "path"}],
                                     "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Task"}}}},
                                     "responses": {"200": {}}}},
        "/tasks/{taskID}/relations/{relationKind}/{otherTaskID}": {"delete": {"summary": "Remove a relation", "responses": {}, "parameters": [
            {"name": "taskID", "in": "path"}, {"name": "relationKind", "in": "path"}, {"name": "otherTaskID", "in": "path"}]}},
        "/tasks/{taskID}/attachments": {"put": {"summary": "Upload", "parameters": [{"name": "taskID", "in": "path"}],
                                                "requestBody": {"content": {"multipart/form-data": {}}}, "responses": {}}},
        "/admin/projects/{id}": {"delete": {"summary": "Admin delete", "parameters": [{"name": "id", "in": "path"}], "responses": {}}},
    },
}


def test_words_and_entities():
    assert [singular(w) for w in ("tasks", "categories", "boxes", "status", "news")] == ["task", "category", "box", "status", "new"]
    segs = "/api/v1/tasks/{taskID}/relations/{relationKind}/{otherTaskID}".split("/")
    assert entity_of(segs, "taskID", {"task", "project"}) == "task"
    assert entity_of(segs, "otherTaskID", {"task", "project"}) == "task"
    assert entity_of("/projects/{id}".split("/"), "id") == "project"
    assert entity_of("/groups/labels/{item_id}".split("/"), "item_id") == "label"  # a generic name says nothing
    assert entity_of("/shopping/items/{item_id}".split("/"), "item_id") == "item"
    assert op_name(SpecOp("PUT", "/x", summary="Creates a new task")) == "create_task"
    assert op_name(SpecOp("POST", "/api/shopping/lists", summary="Create One")) == "create_list"
    assert op_name(SpecOp("PUT", "/api/shopping/items", summary="Update Many")) == "update_items"


def test_an_optional_field_is_its_type_not_null():
    doc = {"openapi": "3.1.0", "paths": {"/foods": {"post": {"summary": "Create a food", "requestBody": {"content": {"application/json": {
        "schema": {"type": "object", "properties": {"name": {"type": "string"}, "labelId": {"anyOf": [{"type": "null"}, {"type": "string", "format": "uuid"}]}}}}}},
        "responses": {"201": {"content": {"application/json": {"schema": {"type": "object", "properties": {"id": {"type": "string"}}}}}}}}}}}
    (op,) = parse(doc).ops
    assert [(f.name, f.type, f.format) for f in op.fields] == [("name", "string", ""), ("labelId", "string", "uuid")]


def test_values_follow_the_field():
    assert values_for(Field("status", "string", ("open", "closed"))) == ["open", "closed", "nonsense"]
    assert values_for(Field("hex_color", "string"))[0] == "1973ff"
    assert "not-an-email" in values_for(Field("email", "string"))
    assert values_for(Field("due_date", "string", format="date-time"))[0].startswith("2031")


def test_a_description_becomes_an_app_file():
    s = parse(DOC)
    assert s.title == "Tasks" and all(op.path.startswith("/api/v1/") for op in s.ops)
    create = next(op for op in s.ops if op.method == "PUT" and op.path.endswith("/tasks"))
    assert create.new_id == "data.id" and "id" not in [f.name for f in create.fields]  # read-only ID left out
    ops = select(s, ["/tasks", "/projects"], [])
    assert not any("/admin/" in op.path for op in ops)  # /projects is matched from the start of the path only
    d = draft(ops)
    by = {o["name"]: o for o in d.operations}
    assert by["create_task"]["path"] == "/api/v1/projects/{project}/tasks"
    assert by["create_task"]["creates"] == {"entity": "task", "symbol": "task_new", "path": "data.id"}
    assert by["create_task"]["body"]["project_id"] == "{project}"  # a field that names another entity
    assert "created" not in by["create_task"]["body"] and "labels" not in by["create_task"]["body"]
    assert by["remove_relation"]["path"] == "/api/v1/tasks/{task}/relations/{relation_kind}/{task_2}"
    assert "relation_kind" in d.values and "relation_kind" not in d.entities
    assert "update_task" in by and "get_task" in by and "list_tasks" not in by
    assert any("form or a file" in x for x in d.skipped)
    text = write("tasks", "1.2", d, {"http": {"base_url": "http://x", "ready": {"path": "/api/v1/tasks"}},
                                     "database": {"admin_dsn": "postgresql://x/postgres", "name": "tasks"},
                                     "auth.admin": {"token": "t", "header": "Authorization", "value": "Bearer {token}"}},
                 {"tasks": {"columns": ["id", "title", "done"]}}, ["a note"])
    spec = parse_app(text, Path("apps/tasks"))  # the rest of Dupe can read what init writes
    assert spec.operations["create_task"].creates["path"] == "data.id"
    assert spec.operations["create_task"].action({"title": "x", "priority": 1, "done": True, "project": "p1",
                                                  "hex_color": "1973ff", "status": "open"}).body["project_id"] == "{p1}"


def test_tables_errors_and_retries():
    tables = {"tasks": {"columns": ["id", "title", "created_at", "password_hash"], "key": ["id"]},
              "label_tasks": {"columns": ["task_id", "label_id"], "key": ["task_id", "label_id"]},
              "schema_migrations": {"columns": ["version"], "key": ["version"]}, "audit_log": {"columns": ["id"], "key": ["id"]}}
    picked = pick_tables(tables, ["task", "label"])
    assert picked == {"label_tasks": {"columns": ["task_id", "label_id"], "key": ["task_id", "label_id"]},
                      "tasks": {"columns": ["id", "title"]}}
    assert error_fields({"code": 404, "message": "not found"}) == {"type": "code", "message": "message"}
    assert error_fields({"error": {"type": "invalid", "detail": "bad"}}) == {"type": "error.type", "message": "error.detail"}
    tries = bodies_to_try({"title": "a", "bucket_id": 1, "project_id": "{p1}"})
    assert tries[0] == {"title": "a", "bucket_id": 1, "project_id": "{p1}"}
    assert {"project_id": "{p1}", "title": "a"} in tries and tries[-1] == {"project_id": "{p1}"}


def test_names_the_app_refuses_are_tried_again_without_spaces_and_exact_fields_stay_as_written():
    from dupe.onboard.stores import _value
    tries = bodies_to_try({"name": "Example name 1.2", "email": "a@b.co", "owner": "{u1}"})
    assert tries[0]["name"] == "Example name 1.2" and tries[1] == {"name": "example-name-1.2", "email": "a@b.co", "owner": "{u1}"}
    assert _value(["Example name"], 2, 3, False) == "Example name 2.3"
    assert _value(["main"], 2, 3, False, exact=True) == "main"


def test_an_enum_behind_allof_stays_an_enum_and_fills_a_path_part():
    doc = {"swagger": "2.0", "basePath": "/api", "definitions": {
        "Kind": {"type": "string", "enum": ["unknown", "subtask", "related"]},
        "Relation": {"type": "object", "properties": {"other_task_id": {"type": "integer"},
                                                       "relation_kind": {"description": "The kind", "allOf": [{"$ref": "#/definitions/Kind"}]}}}},
        "paths": {"/tasks/{taskID}/relations/{relationKind}/{otherTaskID}": {"delete": {"summary": "Remove a relation", "parameters": [
                      {"name": "taskID", "in": "path"}, {"name": "relationKind", "in": "path"}, {"name": "otherTaskID", "in": "path"}]}},
                  "/tasks/{taskID}/relations": {"put": {"summary": "Create a relation", "parameters": [
                      {"name": "taskID", "in": "path"}, {"name": "r", "in": "body", "schema": {"$ref": "#/definitions/Relation"}}]}}}}
    d = draft(parse(doc).ops)
    assert d.values["relation_kind"] == ["subtask", "related", "unknown", "nonsense"]  # "unknown" last, whichever op came first
    create = next(o for o in d.operations if o["name"] == "create_relation")
    assert create["body"] == {"other_task_id": "{task}", "relation_kind": "{relation_kind}"}


def test_ignored_answer_fields_are_skipped_and_written():
    from dupe.conform.bodies import IdMap, differences
    from dupe.onboard.toml import set_ignored
    real = {"detail": {"message": "exists", "exception": "UniqueViolation at 13:23:09.003017"}}
    mine = {"detail": {"message": "exists", "exception": "UniqueViolation at 13:23:10.120000"}}
    assert differences(real, mine, IdMap())
    assert differences(real, mine, IdMap(ignore=("detail.exception",))) == []
    text = 'name = "x"\n\n[tables]\nt = { columns = ["id"] }\n'
    once = set_ignored(text, {"detail.exception"})
    assert '[responses]\nignore = ["detail.exception"]' in once and once.index("[responses]") < once.index("[tables]")
    assert set_ignored(once, {"token"}).count("ignore = ") == 1 and '"token"' in set_ignored(once, {"token"})


def test_rows_added_together_are_numbered_by_what_they_hold():
    from dupe.contracts import Action, Observation, Response, Step, Trace
    from dupe.probe.postgres import TableScope
    from dupe.traces.canonical import IdFormat
    from dupe.traces.fixture import fixture_from_trace
    uuid = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    ids = IdFormat(uuid, "uuid")
    scope = {"links": TableScope(("id", "list_id"), ("id",))}

    def trace(a: str, b: str) -> Trace:  # the same two rows, with their new IDs the other way round
        after = [{"id": a, "list_id": "L1"}, {"id": b, "list_id": "L2"}]
        step = Step(index=0, elapsed_ms=1, action=Action(method="POST", path="/labels", label="x"), response=Response(status=200, body={}),
                    before=Observation(entities={"links": []}), after=Observation(entities={"links": after}))
        return Trace(system="real", app="t", app_version="1", seed_id="s1", sequence_id="q", steps=[step])

    one = fixture_from_trace(trace("00000000-0000-4000-8000-00000000000a", "ffffffff-0000-4000-8000-00000000000b"), scope, ids)
    two = fixture_from_trace(trace("ffffffff-0000-4000-8000-00000000000a", "00000000-0000-4000-8000-00000000000b"), scope, ids)
    assert one["steps"][0]["changes"] == two["steps"][0]["changes"]


def test_paths_that_name_things_bind_names_owners_and_numbers_from_the_answers():
    """Gitea's shape: /repos/{owner}/{repo}/issues/{index}, where owner and repo are names and index counts issues in a repo."""
    s = {"type": "string"}
    doc = {"swagger": "2.0", "basePath": "/api/v1", "definitions": {
        "User": {"type": "object", "properties": {"id": {"type": "integer"}, "login": s}},
        "Org": {"type": "object", "properties": {"id": {"type": "integer"}, "name": s, "username": s}},
        "Repo": {"type": "object", "properties": {"id": {"type": "integer"}, "name": s, "owner": {"$ref": "#/definitions/User"}}},
        "Issue": {"type": "object", "properties": {"id": {"type": "integer"}, "number": {"type": "integer"}, "title": s}}},
        "paths": {
            "/orgs": {"post": {"operationId": "orgCreate", "summary": "Create an organization", "parameters": [
                {"name": "body", "in": "body", "schema": {"type": "object", "required": ["username"], "properties": {"username": s}}}],
                "responses": {"201": {"schema": {"$ref": "#/definitions/Org"}}}}},
            "/orgs/{org}": {"get": {"operationId": "orgGet", "parameters": [{"name": "org", "in": "path", "type": "string"}],
                                    "responses": {"200": {"schema": {"$ref": "#/definitions/Org"}}}}},
            "/user/repos": {"post": {"operationId": "createCurrentUserRepo", "parameters": [
                {"name": "body", "in": "body", "schema": {"type": "object", "required": ["name"],
                                                          "properties": {"name": s, "private": {"type": "boolean"}}}}],
                "responses": {"201": {"schema": {"$ref": "#/definitions/Repo"}}}}},
            "/repos/{owner}/{repo}/issues": {"post": {"operationId": "issueCreateIssue", "parameters": [
                {"name": "owner", "in": "path", "type": "string"}, {"name": "repo", "in": "path", "type": "string"},
                {"name": "body", "in": "body", "schema": {"type": "object", "required": ["title"], "properties": {"title": s}}}],
                "responses": {"201": {"schema": {"$ref": "#/definitions/Issue"}}}}},
            "/repos/{owner}/{repo}/issues/{index}": {"get": {"operationId": "issueGetIssue", "parameters": [
                {"name": "owner", "in": "path", "type": "string"}, {"name": "repo", "in": "path", "type": "string"},
                {"name": "index", "in": "path", "type": "integer", "format": "int64"}],
                "responses": {"200": {"schema": {"$ref": "#/definitions/Issue"}}}}}}}
    ops = {o["name"]: o for o in draft(parse(doc).ops).operations}
    assert set(ops) == {"org_create", "org_get", "create_current_user_repo", "issue_create_issue", "issue_get_issue"}
    assert ops["org_create"]["creates"]["path"] == "name"
    assert ops["create_current_user_repo"]["creates"] == {"entity": "repo", "symbol": "repo_new", "path": "name",
                                                          "also": {"owner": "owner.login"}}
    assert ops["create_current_user_repo"]["body"] == {"name": "{name}", "private": "{private}"}
    assert ops["issue_create_issue"]["creates"]["path"] == "number"
    assert ops["issue_get_issue"]["path"] == "/api/v1/repos/{owner}/{repo}/issues/{issue}"


def test_a_path_segment_with_two_parameters_secrets_and_lists_of_references():
    from dupe.adapters.outside import _plain
    from dupe.onboard.probe import NOISE
    assert entity_of("/repos/{owner}/{repo}/git/commits/{sha}.{diffType}".split("/"), "sha") == "sha"  # no crash
    assert all(NOISE.match(c) for c in ("passwd", "rands", "salt", "created_unix", "api_key"))
    assert not any(NOISE.match(c) for c in ("name", "deadline_unix", "lower_name"))
    issue = SpecOp("POST", "/repos/{owner}/{repo}/issues", params=("owner", "repo"), new_id="id", fields=(
        Field("title", "string", required=True), Field("labels", "array", items="integer"), Field("milestone", "integer"),
        Field("assignees", "array", items="string")))
    labels = SpecOp("POST", "/labels", new_id="id", fields=(Field("name", "string", required=True),))
    milestones = SpecOp("POST", "/milestones", new_id="id", fields=(Field("title", "string", required=True),))
    gitea = SpecOp("POST", "/repos/{owner}/{repo}/issues/{index}/labels", params=("owner", "repo", "index"), fields=(Field("labels", "array", items="any"),))
    assert next(o for o in draft([labels, gitea]).operations if o["path"].endswith("/labels") and "{" in o["path"])["body"] == {"labels": ["{label}"]}
    body = next(o for o in draft([labels, milestones, issue]).operations if o["path"].endswith("/issues"))["body"]
    assert body == {"title": "{title}", "milestone": "{milestone}"}  # labels are added by their own request
    assert _plain(b"\x01\x00\x00\x00\x00\x00\x00\x02ok") == "ok"


def test_formats_stay_exact_secrets_leave_seed_files_and_include_can_match_one_path():
    from dupe.onboard.probe import scrub
    from dupe.onboard.spec import Spec
    from dupe.onboard.stores import _value
    assert _value(["1973ff", "not-a-color"], 1, 3, False) == "1973ff"
    assert _value(["https://example.com/page", "not a link"], 1, 3, False) == "https://example.com/page"
    assert _value(["open", "closed", "nonsense"], 1, 3, False) == "open"
    assert scrub({"user": [{"id": 1, "name": "a", "passwd": "x", "salt": "y", "rands": "z"}], "token_hash": "h"}) == \
        {"user": [{"id": 1, "name": "a"}]}
    spec = Spec("t", "1", [SpecOp("GET", "/api/v1/repos/{owner}/{repo}"), SpecOp("GET", "/api/v1/repos/{owner}/{repo}/issues")])
    assert [o.path for o in select(spec, ["/repos/{owner}/{repo}$"])] == ["/api/v1/repos/{owner}/{repo}"]


def test_a_kind_created_under_two_parents_becomes_one_kind_per_parent():
    """Gitea: labels of an organization and labels of a repository; an issue's labels are its repository's."""
    name = (Field("name", "string", required=True),)
    ops = [SpecOp("POST", "/orgs", new_id="id", fields=(Field("username", "string", required=True),)),
           SpecOp("POST", "/user/repos", new_id="id", fields=name),
           SpecOp("POST", "/orgs/{org}/labels", params=("org",), new_id="id", fields=name),
           SpecOp("POST", "/repos/{owner}/{repo}/labels", params=("owner", "repo"), new_id="id", fields=name),
           SpecOp("DELETE", "/repos/{owner}/{repo}/labels/{id}", params=("owner", "repo", "id")),
           SpecOp("POST", "/repos/{owner}/{repo}/issues/{index}/labels", params=("owner", "repo", "index"),
                  fields=(Field("labels", "array", items="any"),)),
           SpecOp("POST", "/repos/{owner}/{repo}/issues", params=("owner", "repo"), new_id="id",
                  fields=(Field("title", "string", required=True), Field("labels", "array", items="integer", required=True)))]
    d = draft(ops)
    by = {(o["method"], o["path"]): o for o in d.operations}
    assert by[("POST", "/orgs/{org}/labels")]["creates"]["entity"] == "org_label"
    assert by[("POST", "/repos/{owner}/{repo}/labels")]["creates"]["entity"] == "repo_label"
    assert ("DELETE", "/repos/{owner}/{repo}/labels/{repo_label}") in by
    assert by[("POST", "/repos/{owner}/{repo}/issues/{issue}/labels")]["body"] == {"labels": ["{repo_label}"]}
    assert by[("POST", "/repos/{owner}/{repo}/issues")]["body"]["labels"] == ["{repo_label}"]
    assert "label" not in d.entities


def test_django_tables_required_lists_and_parents():
    from dupe.onboard.probe import pick_tables
    t = {"columns": ["id", "name"], "key": ["id"]}
    tables = {n: t for n in ("documents_document", "documents_tag", "documents_documenttype", "documents_document_tags",
                             "documents_workflowtrigger_filter_has_tags", "documents_note", "auditlog_logentry",
                             "documents_savedview", "auth_user", "auth_group", "auth_permission")}
    picked = set(pick_tables(tables, ["tag", "document_type", "saved_view", "document"]))
    assert {"documents_tag", "documents_documenttype", "documents_savedview", "documents_document_tags"} <= picked
    assert not picked & {"documents_workflowtrigger_filter_has_tags", "auditlog_logentry", "auth_group"}
    view = SpecOp("POST", "/api/saved_views/", new_id="id", fields=(
        Field("name", "string", required=True), Field("filter_rules", "array", required=True, items="object")))
    tag = SpecOp("POST", "/api/tags/", new_id="id", fields=(Field("name", "string", required=True), Field("parent", "integer")))
    ops = {o["path"]: o for o in draft([view, tag]).operations}
    assert ops["/api/saved_views/"]["body"] == {"name": "{name}", "filter_rules": []}
    assert ops["/api/tags/"]["body"] == {"name": "{name}"}


def test_versioned_paths_and_things_named_by_a_code_in_their_create_answer():
    """Shlink's shape: /rest/v{version}/short-urls, created with an answer that has shortCode, read by /{shortCode}."""
    v = (("version", ("1", "2", "3")),)
    create = SpecOp("POST", "/rest/v{version}/short-urls", params=("version",), param_enums=v, new_id="",
                    fields=(Field("longUrl", "string", required=True), Field("validSince", "string")),
                    answer_fields=("shortCode", "shortUrl", "longUrl"))
    read = SpecOp("GET", "/rest/v{version}/short-urls/{shortCode}", params=("version", "shortCode"), param_enums=v)
    tags = SpecOp("GET", "/rest/v{version}/tags", params=("version",), param_enums=v)
    health = SpecOp("GET", "/rest/health")
    spec = Spec("t", "1", [create, read, tags, health, SpecOp("GET", "/{shortCode}", params=("shortCode",))])
    assert {o.path for o in select(spec, ["/short-urls"])} == {create.path, read.path}
    ops = {o["path"]: o for o in draft([create, read, tags]).operations}
    assert ops["/rest/v3/short-urls"]["creates"] == {"entity": "short_url", "symbol": "short_url_new", "path": "shortCode"}
    assert "/rest/v3/short-urls/{short_url}" in ops and "/rest/v3/tags" in ops   # a list with no single-item read is kept
    assert values_for(Field("validSince", "string"))[0].startswith("2020")  # a start in the past


def test_required_query_parameters_counts_and_dates_that_open_now():
    from dupe.app import Operation
    q = SpecOp("DELETE", "/rest/v3/tags", query=(Field("tags[]", "array", required=True, items="string"),))
    entry = draft([q]).operations[0]
    assert entry["query"] == {"tags[]": ["{tags}"]}
    op = Operation("delete_tags", "DELETE", "/rest/v3/tags", query={"tags[]": ["{tags}"]})
    assert op.placeholders == ["tags"] and op.action({"tags": "a"}).params == {"tags[]": ["a"]}
    assert values_for(Field("maxVisits", "number"))[0] == 1
    assert values_for(Field("validSince", "string"))[0] < values_for(Field("validUntil", "string"))[0]


def test_nested_login_tokens_one_or_many_bodies_bare_server_urls_and_bulk_requests():
    from dupe.cli.onboard import _find_token
    assert _find_token({"data": {"access_token": "t", "expires": 900}}) == ("data.access_token", "t")
    assert _find_token({"data": {"user": 1}}) is None
    item = {"type": "object", "properties": {"id": {"type": "integer"}, "name": {"type": "string"}}, "required": ["name"]}
    one_or_many = {"oneOf": [{"type": "array", "items": item}, item]}
    doc = {"openapi": "3.0.0", "servers": [{"url": "127.0.0.1:8500"}], "paths": {
        "/items/authors": {
            "post": {"requestBody": {"content": {"application/json": {"schema": one_or_many}}},
                     "responses": {"200": {"content": {"application/json": {"schema": {
                         "type": "object", "properties": {"data": one_or_many}}}}}}},
            "patch": {"requestBody": {"content": {"application/json": {"schema": one_or_many}}}, "responses": {"200": {}}}},
        "/items/authors/{id}": {"get": {"parameters": [{"name": "id", "in": "path", "schema": {"type": "integer"}}],
                                        "responses": {"200": {}}}}}}
    s = parse(doc)
    assert {op.path for op in s.ops} == {"/items/authors", "/items/authors/{id}"}  # the bare server URL is not a prefix
    d = draft(s.ops)
    create = next(o for o in d.operations if o["method"] == "POST")
    assert create["body"] == {"name": "{name}"} and create["creates"]["path"] == "data.id"
    assert not any(o["method"] == "PATCH" for o in d.operations)  # a bulk update is left out
