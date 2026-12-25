import re

from dupe.plain import copy_plain
from dupe.replica.runtime import Rejected, Replica, Reply

MAX_POSITION = 2.0 ** 32
POSITION_STEP = 2.0 ** 16
FAVORITE_TASK, FAVORITE_PROJECT = 1, 2
SUBSCRIBED_TASK = 3
MANUAL = 1
VIEW_KINDS = {0: "list", 1: "gantt", 2: "table", 3: "kanban"}
BUCKET_MODES = {0: "none", 1: "manual", 2: "filter"}
HEX_COLOR = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
NEVER = re.compile(r"^0\d{3}-\d\d-\d\dT")
DELETED = {"message": "Successfully deleted."}


class Refused(Rejected):
    """A refusal that carries more than code and message."""

    def __init__(self, status, code, message, **extra):
        super().__init__(status, code, message)
        self.extra = extra


def number(value):
    """The number in a path part or body field; 0 when there is none."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def plain(value):
    """Go writes 65536.0 as 65536."""
    return int(value) if isinstance(value, float) and value.is_integer() else value


def zulu(stamp):
    return stamp if stamp is None or stamp.endswith("Z") else stamp + "Z"


def walk(value):
    yield value
    if isinstance(value, dict):
        for v in value.values():
            yield from walk(v)
    elif isinstance(value, list):
        for v in value:
            yield from walk(v)


class Dupe(Replica):
    app_name = "vikunjaauto"
    uses_facts = True

    def routes(self):
        p, t, l = "/api/v1/projects", "/api/v1/tasks", "/api/v1/labels"
        return [
            ("PUT", l, self.create_label),
            ("GET", l + "/{label}", self.get_label),
            ("PUT", l + "/{label}", self.update_label),
            ("DELETE", l + "/{label}", self.delete_label),
            ("PUT", p, self.create_project),
            ("GET", p + "/{project}", self.get_project),
            ("POST", p + "/{project}", self.update_project),
            ("DELETE", p + "/{project}", self.delete_project),
            ("PUT", p + "/{project}/tasks", self.create_task),
            ("PUT", p + "/{project}/users", self.add_user),
            ("POST", p + "/{project}/users/{user}", self.change_user),
            ("DELETE", p + "/{project}/users/{user}", self.change_user),
            ("GET", t + "/{task}", self.get_task),
            ("POST", t + "/{task}", self.update_task),
            ("DELETE", t + "/{task}", self.delete_task),
            ("PUT", t + "/{task}/assignees", self.add_assignee),
            ("DELETE", t + "/{task}/assignees/{user}", self.delete_assignee),
            ("PUT", t + "/{task}/comments", self.create_comment),
            ("GET", t + "/{task}/comments/{comment}", self.get_comment),
            ("POST", t + "/{task}/comments/{comment}", self.update_comment),
            ("DELETE", t + "/{task}/comments/{comment}", self.delete_comment),
            ("PUT", t + "/{task}/relations", self.create_relation),
            ("DELETE", t + "/{task}/relations/{kind}/{other}", self.delete_relation),
            ("PUT", t + "/{task}/labels", self.add_label),
            ("DELETE", t + "/{task}/labels/{label}", self.remove_label),
        ]

    def on_reset(self, templates):
        self.users, self.never, self.me = {}, None, None
        for value in walk(self.seed.get("reads", {})):
            if isinstance(value, dict) and "username" in value:
                self.users.setdefault(value["id"], value)
                if self.me is None:
                    self.me = value["id"]
            elif self.never is None and isinstance(value, str) and NEVER.match(value):
                self.never = value
        self.seed_times = {(table, row["id"]): row for table, rows in self.seed.get("rows", {}).items()
                           for row in rows if "id" in row and "created" in row}

    def error_body(self, e):
        body = {} if e.type is None else {"code": e.type}
        body["message"] = e.message
        if isinstance(e, Refused):
            body.update(e.extra)
        return body

    # -- times: no watched table shows them ---------------------------------
    def touch(self, table, id_, new=False):
        times = self.hidden.setdefault("times", {}).setdefault(f"{table}/{id_}", {})
        times["updated"] = self._now()
        if new:
            times["created"] = times["updated"]

    def time(self, table, id_, which):
        times = self.hidden.get("times", {}).get(f"{table}/{id_}", {})
        if which in times:
            return times[which]
        return zulu(self.seed_times.get((table, id_), {}).get(which)) or self._now()

    # -- shapes of answers ---------------------------------------------------
    def user(self, id_, bare=False):
        """`bare`: the user of the login token, whose dates the app has not loaded."""
        known = self.users.get(id_)
        if known is None:
            return None
        user = copy_plain(known)
        if bare:
            user["created"] = user["updated"] = self.never
        return user

    def show_label(self, label, bare=False):
        return {"id": label["id"], "title": label["title"], "description": label["description"],
                "hex_color": label["hex_color"], "created_by": self.user(label["created_by_id"], bare),
                "created": self.time("labels", label["id"], "created"),
                "updated": self.time("labels", label["id"], "updated")}

    def show_view(self, view):
        shown = {k: plain(copy_plain(view[k])) for k in (
            "id", "title", "project_id", "filter", "position", "bucket_configuration", "default_bucket_id",
            "done_bucket_id")}
        shown["view_kind"] = VIEW_KINDS[view["view_kind"]]
        shown["bucket_configuration_mode"] = BUCKET_MODES[view["bucket_configuration_mode"]]
        shown["updated"] = self.time("project_views", view["id"], "updated")
        shown["created"] = self.time("project_views", view["id"], "created")
        return shown

    def show_project(self, project, bare=False):
        id_ = project["id"]
        views = sorted(self._all("project_views", project_id=id_), key=lambda v: (v["position"], v["id"]))
        return {"id": id_, "title": project["title"], "description": project["description"],
                "identifier": project["identifier"], "hex_color": project["hex_color"],
                "parent_project_id": project["parent_project_id"] or 0,
                "owner": self.user(project["owner_id"], bare), "is_archived": project["is_archived"],
                "background_information": None, "background_blur_hash": "",
                "is_favorite": self.is_favorite(id_, FAVORITE_PROJECT), "position": plain(project["position"]),
                "views": [self.show_view(v) for v in views], "max_permission": None, "is_shared": False,
                "created": self.time("projects", id_, "created"), "updated": self.time("projects", id_, "updated")}

    def show_task(self, task):
        """What every task answer has in common; the caller fills in what it loads."""
        return {"id": task["id"], "title": task["title"], "description": task["description"],
                "project_id": task["project_id"], "done": task["done"],
                "done_at": zulu(task["done_at"]) or self.never, "due_date": zulu(task["due_date"]) or self.never,
                "reminders": None, "repeat_after": task["repeat_after"], "repeat_mode": task["repeat_mode"],
                "priority": task["priority"], "start_date": zulu(task["start_date"]) or self.never,
                "end_date": zulu(task["end_date"]) or self.never, "assignees": [], "labels": None,
                "hex_color": task["hex_color"], "percent_done": plain(task["percent_done"]), "identifier": "",
                "index": task["index"], "related_tasks": None, "attachments": None,
                "cover_image_attachment_id": task["cover_image_attachment_id"], "is_favorite": False,
                "created": self.never, "updated": self.time("tasks", task["id"], "updated"), "bucket_id": 0,
                "position": 0, "reactions": None, "created_by": None}

    def identifier(self, task):
        prefix = self._get("projects", id=task["project_id"])["identifier"]
        return f"{prefix}-{task['index']}" if prefix else f"#{task['index']}"

    def show_comment(self, comment):
        id_ = comment["id"]
        return {"id": id_, "comment": comment["comment"], "author": self.user(comment["author_id"]),
                "reactions": None, "created": self.time("task_comments", id_, "created"),
                "updated": self.time("task_comments", id_, "updated")}

    # -- checks shared by the operations -------------------------------------
    def no_project(self):
        return Refused(404, 3001, "This project does not exist.")

    def project_in_trash(self, project):
        """GUESS: can_restore stays true for a project that was archived before; that was never seen."""
        return Refused(404, 3018, "This project is in the trash. Restore it first.", details={
            "id": project["id"], "deleted_at": zulu(project["deleted_at"]),
            "deleted_by": self.user(project["deleted_by_id"]), "can_restore": True, "can_restore_root": False})

    def valid(self, body, required=()):
        """The validator that runs before any permission check; it lists all bad fields."""
        bad = [f"{field}: non zero value required" for field in required if not body.get(field)]
        color = body.get("hex_color")
        if color and not HEX_COLOR.match(color):
            bad.append(f"hex_color: {color} does not validate as hexcolor")
        # The app lists several bad fields in random order (equal requests on equal data got both orders); the required
        # one came first in about 250 of 280 tests, so that order is used always.
        if bad:
            raise Refused(412, 2002, "Invalid Data", invalid_fields=bad)

    def readable_project(self, project_id):
        project = self._get("projects", id=number(project_id))
        if project is None:
            raise self.no_project()
        if project["owner_id"] != self.me:  # GUESS: never seen
            raise Refused(403, 0, "You don't have the permission to see this")
        if project["deleted_at"]:
            raise self.project_in_trash(project)
        return project

    def own_project(self, project_id):
        """For changes: a project in the trash is simply not there."""
        project = self._get("projects", id=number(project_id))
        if project is None or project["deleted_at"]:
            raise self.no_project()
        if project["owner_id"] != self.me:  # GUESS: never seen
            raise Refused(403, 0, "Forbidden")
        return project

    def not_archived(self, project):
        if project["is_archived"]:
            raise Refused(412, 3008, "This project is archived. Editing or creating new tasks is not possible.")

    def existing_task(self, task_id):
        task = self._get("tasks", id=number(task_id))
        if task is None:
            raise Refused(404, 4002, "This task does not exist")
        if task["deleted_at"]:
            project = self._get("projects", id=task["project_id"])
            if project["deleted_at"]:
                raise self.project_in_trash(project)
            raise Refused(404, 4040, "This task is in the trash.", details={
                "id": task["id"], "project_id": task["project_id"], "deleted_at": zulu(task["deleted_at"]),
                "deleted_by": self.user(task["deleted_by_id"]),
                "can_restore": not project["is_archived"]})  # restoring is a change, so an archived project forbids it
        return task

    def readable_task(self, task_id):
        task = self.existing_task(task_id)
        self.readable_project(task["project_id"])
        return task

    def writable_task(self, task_id):
        task = self.existing_task(task_id)
        self.not_archived(self.own_project(task["project_id"]))
        return task

    def assignable_task(self, task_id):
        """For assignees the app checks the project of the task first, and an unknown task has none.
        GUESS: that holds for an archived project too, before a task in the trash."""
        task = self._get("tasks", id=number(task_id))
        if task is None:
            raise self.no_project()
        self.not_archived(self.own_project(task["project_id"]))
        return self.existing_task(task_id)

    def existing_label(self, label_id):
        label = self._get("labels", id=number(label_id))
        if label is None:
            raise Refused(404, 8002, "This label does not exist.")
        return label

    def existing_comment(self, task, comment_id):
        comment = self._get("task_comments", id=number(comment_id), task_id=task["id"])
        if comment is None:
            raise Refused(404, 4015, "This task comment does not exist")
        return comment

    # -- small changes shared by the operations ------------------------------
    def drop(self, table, **match):
        gone = self._all(table, **match)
        self.state[table] = [r for r in self.state[table] if not any(r is g for g in gone)]
        return gone

    def is_favorite(self, id_, kind):
        return self._get("favorites", entity_id=id_, user_id=self.me, kind=kind) is not None

    def set_favorite(self, id_, kind, wanted):
        if wanted and not self.is_favorite(id_, kind):
            self._insert("favorites", {"entity_id": id_, "user_id": self.me, "kind": kind})
        elif not wanted:
            self.drop("favorites", entity_id=id_, user_id=self.me, kind=kind)

    @staticmethod
    def spread(rows, tie):
        """Give the rows new positions, evenly spread, in the order they have."""
        rows = sorted(rows, key=lambda r: (r["position"], r[tie]))
        for i, row in enumerate(rows):
            row["position"] = MAX_POSITION / len(rows) * (i + 1)

    def place_first(self, task, view_id):
        """A new task goes before the first one of the view."""
        others = [r["position"] for r in self._all("task_positions", project_view_id=view_id)]
        position = min(others) / 2 if others else task["index"] * POSITION_STEP
        self._insert("task_positions", {"task_id": task["id"], "project_view_id": view_id, "position": position})

    def put_in_bucket(self, task, view, bucket_id):
        self.drop("task_buckets", task_id=task["id"], project_view_id=view["id"])
        self._insert("task_buckets", {"bucket_id": bucket_id, "task_id": task["id"], "project_view_id": view["id"]})

    def bucket_of(self, view, done):
        return view["done_bucket_id"] if done and view["done_bucket_id"] else view["default_bucket_id"]

    def move_for_done(self, task):
        """The task became done or open again: other bucket, and first in every view with buckets."""
        for view in self._all("project_views", project_id=task["project_id"], bucket_configuration_mode=MANUAL):
            if not view["done_bucket_id"]:
                continue
            now_in = self._get("task_buckets", task_id=task["id"], project_view_id=view["id"])
            if task["done"] or now_in is None or now_in["bucket_id"] == view["done_bucket_id"]:
                self.put_in_bucket(task, view, self.bucket_of(view, task["done"]))
            place = self._get("task_positions", task_id=task["id"], project_view_id=view["id"])
            if place is None:
                self._insert("task_positions", {"task_id": task["id"], "project_view_id": view["id"], "position": 0.0})
            else:
                place["position"] = 0.0
            self.spread(self._all("task_positions", project_view_id=view["id"]), "task_id")

    def add_to_filters(self, task, user_id):
        """Every user has a saved filter (project ID below 0) of the open tasks assigned to them."""
        if task["done"]:
            return
        for view in self._all("project_views", bucket_configuration_mode=MANUAL):
            bucket = self._get("buckets", id=view["default_bucket_id"])
            if view["project_id"] >= 0 or bucket is None or bucket["created_by_id"] != user_id:
                continue
            # GUESS: a task that is still listed there from an earlier assignment stays as it is
            if self._get("task_buckets", task_id=task["id"], project_view_id=view["id"]) is None:
                self.put_in_bucket(task, view, view["default_bucket_id"])
                if self._get("task_positions", task_id=task["id"], project_view_id=view["id"]) is None:
                    self.place_first(task, view["id"])

    # -- labels --------------------------------------------------------------
    def create_label(self, body):
        self.valid(body)
        label = {"id": self._new_id("labels"), "title": body.get("title") or "",
                 "description": body.get("description") or "",
                 "hex_color": (body.get("hex_color") or "").lstrip("#"), "created_by_id": self.me}
        self._insert("labels", label)
        self.touch("labels", label["id"], new=True)
        return Reply(201, self.show_label(label, bare=True))

    def get_label(self, label_id, body):
        label = self._get("labels", id=number(label_id))
        if label is None or not self.can_see_label(label):
            raise Refused(403, 0, "You don't have the permission to see this")
        return self.show_label(label)

    def can_see_label(self, label):
        if label["created_by_id"] == self.me:
            return True
        for link in self._all("label_tasks", label_id=label["id"]):  # GUESS: labels of others on own tasks
            task = self._get("tasks", id=link["task_id"])
            project = task and self._get("projects", id=task["project_id"])
            if project and project["owner_id"] == self.me:
                return True
        return False

    def update_label(self, label_id, body):
        raise Refused(405, None, "Method Not Allowed")

    def delete_label(self, label_id, body):
        label = self.existing_label(label_id)
        if label["created_by_id"] != self.me:  # GUESS: never seen
            raise Refused(403, 0, "Forbidden")
        self.drop("label_tasks", label_id=label["id"])
        self.drop("labels", id=label["id"])
        return dict(DELETED)

    # -- projects ------------------------------------------------------------
    def create_project(self, body):
        self.valid(body, required=("title",))
        id_ = self._new_id("projects")
        project = {"id": id_, "title": body["title"], "description": body.get("description") or "", "identifier": "",
                   "hex_color": (body.get("hex_color") or "").lstrip("#"), "owner_id": self.me,
                   "parent_project_id": None, "is_archived": bool(body.get("is_archived")), "background_file_id": 0,
                   "position": id_ * POSITION_STEP, "deleted_at": None, "deleted_by_id": 0, "last_purged_at": None}
        self._insert("projects", project)
        self._insert("project_ancestors", {"ancestor_id": id_, "project_id": id_, "depth": 0})
        self._insert("project_task_counters", {"project_id": id_, "last_index": 0})
        # The app's own filter for the list of a new project; every project the app made has the same one.
        open_only = next((copy_plain(v["filter"]) for v in self.seed["rows"]["project_views"]
                          if v["project_id"] > 0 and v["view_kind"] == 0), None)
        for i, title in enumerate(("List", "Gantt", "Table", "Kanban")):
            view = {"id": self._new_id("project_views"), "title": title, "project_id": id_, "view_kind": i,
                    "filter": open_only if i == 0 else None, "position": 100.0 * (i + 1),
                    "bucket_configuration_mode": MANUAL if VIEW_KINDS[i] == "kanban" else 0,
                    "bucket_configuration": None, "default_bucket_id": 0, "done_bucket_id": 0}
            self._insert("project_views", view)
            self.touch("project_views", view["id"], new=True)
        buckets = []
        for i, title in enumerate(("To-Do", "Doing", "Done")):
            buckets.append(self._new_id("buckets"))
            self._insert("buckets", {"id": buckets[-1], "title": title, "project_view_id": view["id"], "limit": 0,
                                     "position": 100.0 * (i + 1), "created_by_id": self.me})
        view["default_bucket_id"], view["done_bucket_id"] = buckets[0], buckets[-1]
        self.set_favorite(id_, FAVORITE_PROJECT, bool(body.get("is_favorite")))
        self.touch("projects", id_, new=True)
        return Reply(201, self.show_project(project, bare=True))

    def get_project(self, project_id, body):
        return self.show_project(self.readable_project(project_id))

    def update_project(self, project_id, body):
        self.valid(body, required=("title",))
        project = self.own_project(project_id)
        if body.get("is_archived"):  # an archived project can only be taken out of the archive
            self.not_archived(project)
        project.update(title=body["title"], is_archived=bool(body.get("is_archived")),
                       hex_color=(body.get("hex_color") or "").lstrip("#"))
        if body.get("description"):
            project["description"] = body["description"]
        # The request has no position, so it becomes 0, and that makes the app spread all projects of the user again.
        project["position"] = float(body.get("position") or 0)
        if project["position"] < 0.1:
            rows = [p for p in self._all("projects", owner_id=self.me, parent_project_id=project["parent_project_id"])
                    if not p["deleted_at"]]
            self.spread(rows, "id")
            for row in rows:
                self.touch("projects", row["id"])
        self.set_favorite(project["id"], FAVORITE_PROJECT, bool(body.get("is_favorite")))
        self.touch("projects", project["id"])
        return self.show_project(project)

    def delete_project(self, project_id, body):
        project = self.own_project(project_id)
        project["deleted_at"], project["deleted_by_id"] = self._now(), self.me
        return dict(DELETED)

    def add_user(self, project_id, body):
        self.own_project(project_id)
        raise self.no_user()  # GUESS: no request ever named a user that exists

    def change_user(self, project_id, user, body):
        self.own_project(project_id)
        raise self.no_user()  # the path part is read as a username, so an ID finds nobody

    def no_user(self):
        return Refused(404, 1005, "The user does not exist.")

    # -- tasks ---------------------------------------------------------------
    def create_task(self, project_id, body):
        project = self.own_project(project_id)
        self.not_archived(project)
        if not body.get("title"):
            raise Refused(400, 4001, "You must provide at least a task title.")
        id_ = self._new_id("tasks")  # the task is inserted before its bucket is looked up, so a refusal uses up the ID
        views = self._all("project_views", project_id=project["id"])
        wanted = None
        if body.get("bucket_id"):
            wanted = self._get("buckets", id=body["bucket_id"])
            if wanted is None or wanted["project_view_id"] not in [v["id"] for v in views]:
                raise Refused(404, 10001, "This bucket does not exist.")
        counter = self._get("project_task_counters", project_id=project["id"])
        counter["last_index"] += 1
        task = {"id": id_, "title": body["title"], "description": body.get("description") or "",
                "project_id": project["id"], "done": bool(body.get("done")), "done_at": None, "due_date": None,
                "repeat_after": 0, "repeat_mode": 0, "priority": body.get("priority") or 0, "start_date": None,
                "end_date": None, "hex_color": "", "percent_done": 0.0, "index": counter["last_index"],
                "cover_image_attachment_id": 0, "deleted_at": None, "created_by_id": self.me, "deleted_by_id": 0}
        self._insert("tasks", task)
        for view in views:
            self.place_first(task, view["id"])
            if view["bucket_configuration_mode"] == MANUAL:
                if wanted and wanted["project_view_id"] == view["id"]:
                    self.put_in_bucket(task, view, wanted["id"])  # GUESS: a bucket that fits wins over done
                else:
                    self.put_in_bucket(task, view, self.bucket_of(view, task["done"]))
        subscription = {"id": self._new_id("subscriptions"), "entity_type": SUBSCRIBED_TASK, "entity_id": task["id"],
                        "user_id": self.me, "muted": False}
        self._insert("subscriptions", subscription)
        self.touch("subscriptions", subscription["id"], new=True)
        self.touch("tasks", task["id"], new=True)
        self.touch("projects", project["id"])
        shown = self.show_task(task)
        shown.update(identifier=self.identifier(task), created=self.time("tasks", task["id"], "created"),
                     created_by=self.user(self.me), bucket_id=wanted["id"] if wanted else 0)
        return Reply(201, shown)

    def get_task(self, task_id, body):
        task = self.readable_task(task_id)
        id_ = task["id"]
        shown = self.show_task(task)
        users = [self.user(a["user_id"]) for a in self._all("task_assignees", task_id=id_)]
        labels = [self._get("labels", id=l["label_id"]) for l in self._all("label_tasks", task_id=id_)]
        shown.update(identifier=self.identifier(task), related_tasks={}, assignees=users or None,
                     labels=[self.show_label(l) for l in labels if l] or None,
                     is_favorite=self.is_favorite(id_, FAVORITE_TASK), created=self.time("tasks", id_, "created"),
                     created_by=self.user(task["created_by_id"]))
        row = self._get("subscriptions", entity_type=SUBSCRIBED_TASK, entity_id=id_, user_id=self.me)
        if row:
            shown["subscription"] = {"id": row["id"], "entity": "task", "entity_id": id_,
                                     "created": self.time("subscriptions", row["id"], "created")}
        return shown

    def update_task(self, task_id, body):
        task = self.writable_task(task_id)
        done = bool(body.get("done"))
        changed = done != task["done"]
        if body.get("title"):
            task["title"] = body["title"]
        # All other fields are overwritten, also with nothing; the assignees are not in the request, so they go.
        task.update(description=body.get("description") or "", priority=body.get("priority") or 0, done=done)
        unassigned = self.drop("task_assignees", task_id=task["id"])
        if changed:
            task["done_at"] = self._now() if done else None
            self.move_for_done(task)
        self.touch("tasks", task["id"])
        self.touch("projects", task["project_id"])
        shown = self.show_task(task)
        if unassigned:  # an empty list becomes null once the app really had someone to remove
            shown["assignees"] = None
        if not changed:
            shown["done_at"] = self.never
        return shown

    def delete_task(self, task_id, body):
        task = self.writable_task(task_id)
        task["deleted_at"], task["deleted_by_id"] = self._now(), self.me
        self.drop("task_buckets", task_id=task["id"])
        self.drop("task_positions", task_id=task["id"])
        self.touch("projects", task["project_id"])
        return dict(DELETED)

    # -- assignees, labels, comments and relations of a task -----------------
    def add_assignee(self, task_id, body):
        task = self.assignable_task(task_id)
        user_id = number(body.get("user_id"))
        if user_id not in self.users and self._get("projects", owner_id=user_id) is None:
            raise self.no_user()
        if self._get("projects", id=task["project_id"])["owner_id"] != user_id:
            raise Refused(403, 7003, "This user does not have access to the project.")
        if self._get("task_assignees", task_id=task["id"], user_id=user_id):
            raise Refused(400, 4021, "This user is already assigned to that task.")
        self._insert("task_assignees", {"id": self._new_id("task_assignees"), "task_id": task["id"],
                                        "user_id": user_id})
        self.add_to_filters(task, user_id)
        self.touch("projects", task["project_id"])
        return Reply(201, {"user_id": user_id, "created": self.never})

    def delete_assignee(self, task_id, user_id, body):
        task = self.assignable_task(task_id)
        self.drop("task_assignees", task_id=task["id"], user_id=number(user_id))
        self.touch("projects", task["project_id"])
        return dict(DELETED)

    def add_label(self, task_id, body):
        label = self.existing_label(body.get("label_id"))
        task = self.writable_task(task_id)
        if self._get("label_tasks", task_id=task["id"], label_id=label["id"]):
            raise Refused(400, 8001, "This label already exists on the task.")
        self._insert("label_tasks", {"id": self._new_id("label_tasks"), "task_id": task["id"],
                                     "label_id": label["id"]})
        self.touch("projects", task["project_id"])
        return Reply(201, {"label_id": label["id"], "created": self._now()})

    def remove_label(self, task_id, label_id, body):
        task = self.writable_task(task_id)
        if not self.drop("label_tasks", task_id=task["id"], label_id=number(label_id)):
            raise Refused(403, 0, "Forbidden")
        self.touch("projects", task["project_id"])
        return dict(DELETED)

    def create_comment(self, task_id, body):
        self.valid(body, required=("comment",))
        task = self.writable_task(task_id)
        comment = {"id": self._new_id("task_comments"), "comment": body["comment"], "author_id": self.me,
                   "task_id": task["id"]}
        self._insert("task_comments", comment)
        self.touch("task_comments", comment["id"], new=True)
        return Reply(201, self.show_comment(comment))

    def get_comment(self, task_id, comment_id, body):
        return self.show_comment(self.existing_comment(self.readable_task(task_id), comment_id))

    def own_comment(self, task_id, comment_id):
        comment = self.existing_comment(self.writable_task(task_id), comment_id)
        if comment["author_id"] != self.me:  # GUESS: never seen
            raise Refused(403, 0, "Forbidden")
        return comment

    def update_comment(self, task_id, comment_id, body):
        self.valid(body, required=("comment",))
        comment = self.own_comment(task_id, comment_id)  # GUESS: no request ever had a comment
        comment["comment"] = body["comment"]
        self.touch("task_comments", comment["id"])
        return self.show_comment(comment)

    def delete_comment(self, task_id, comment_id, body):
        comment = self.own_comment(task_id, comment_id)
        self.drop("task_comments", id=comment["id"])
        return dict(DELETED)

    def create_relation(self, task_id, body):
        # The request never names a kind of relation, and that is checked before the task.
        raise Refused(400, 4007, "The task relation is invalid.")

    def delete_relation(self, task_id, kind, other_id, body):
        self.writable_task(task_id)
        raise Refused(404, 4009, "The task relation does not exist.")
