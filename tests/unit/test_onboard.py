"""dupe init: a first app file from an OpenAPI description (no running app needed for these)."""

from pathlib import Path

from dupe.app import parse_app
from dupe.onboard.draft import draft, entity_of, op_name, select, singular, values_for, write
from dupe.onboard.probe import error_fields, pick_tables
from dupe.onboard.spec import Field, SpecOp, parse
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
    from dupe.onboard.stores import set_ignored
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
