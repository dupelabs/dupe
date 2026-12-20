from datetime import datetime, timedelta

from dupe.plain import copy_plain
from dupe.replica.runtime import Rejected, Replica, Reply


def reject(status, code, message, **extra):
    error = Rejected(status, code, message)
    error.extra = extra
    raise error


def required(body, key):
    if not body.get(key):
        reject(412, 2002, "Invalid Data", invalid_fields=[key + ": non zero value required"])
    return body[key]


def missing_project():
    reject(404, 3001, "This project does not exist.")


def writable(project):
    if project["is_archived"]:
        reject(412, 3008, "This project is archived. Editing or creating new tasks is not possible.")


def deleted():
    return {"message": "Successfully deleted."}


def board(project):
    return next(v for v in project["views"] if v["view_kind"] == "kanban")


class Dupe(Replica):
    app_name = "vikunja"
    uses_facts = True

    def routes(self):
        projects = "/api/v1/projects"
        project = projects + "/{project}"
        task = "/api/v1/tasks/{task}"
        return [
            ("PUT", projects, self.create_project),
            ("POST", project, self.archive_project),
            ("GET", project, self.get_project),
            ("DELETE", project, self.delete_project),
            ("PUT", project + "/tasks", self.create_task),
            ("POST", task, self.update_task),
            ("GET", task, self.get_task),
            ("DELETE", task, self.delete_task),
            ("PUT", task + "/labels", self.add_label),
            ("DELETE", task + "/labels/{label}", self.remove_label),
            ("PUT", task + "/assignees", self.assign_user),
            ("DELETE", task + "/assignees/{user}", self.unassign_user),
            ("PUT", task + "/relations", self.relate_tasks),
            ("DELETE", task + "/relations/{kind}/{other}", self.unrelate_tasks),
            ("PUT", task + "/comments", self.comment_task),
        ]

    def on_reset(self, templates):
        reads = self.seed["reads"]
        self.original_tasks = {v["id"]: v for k, v in reads.items() if "/tasks/" in k}
        self.original_projects = {v["id"]: v for k, v in reads.items() if "/projects/" in k}
        self.template = next(iter(self.original_projects.values()))
        self.me = self.template["owner"]
        self.never = min(t["start_date"] for t in self.original_tasks.values())
        facts = self.seed["facts"]
        self.labels = {v["id"]: v for v in facts["labels"]}
        self.shares = facts["shared_with"]
        self.users = {self.me["id"]: self.me}
        for people in self.shares.values():
            for person in people:
                self.users[person["id"]] = {k: v for k, v in person.items() if k != "permission"}
        self.owners = {p["id"]: p["owner_id"] for p in self.seed["rows"]["projects"]}
        view = board(self.template)
        self.bucket_count = view["done_bucket_id"] - view["default_bucket_id"] + 1
        self.hidden.update(projects={}, tasks={}, roots={}, indices={})
        # GUESS: each distinct assignee also subscribes, including users whose
        # subscriptions are absent from the current user's GET responses.
        subscribers = [(t["id"], t["created_by_id"]) for t in self.seed["rows"]["tasks"]]
        for a in self.state["task_assignees"]:
            pair = (a["task_id"], a["user_id"])
            if pair not in subscribers:
                subscribers.append(pair)
        latest = max((t.get("subscription", {}).get("id", 0) for t in self.original_tasks.values()), default=0)
        self.hidden.update(subscribers=subscribers, last_subscription=max(latest, len(subscribers)))

    def error_body(self, e):
        return {"code": e.type, "message": e.message, **e.extra}

    def _remove(self, table, **match):
        rows = self._all(table, **match)
        for row in rows:
            self.state[table].remove(row)
        return bool(rows)

    def _add(self, table, **values):
        row = dict(id=self._new_id(table), **values)
        self._insert(table, row)
        return row

    def _trash(self, row, project=False):
        info = dict(id=row["id"], deleted_at=row["deleted_at"], deleted_by=self.me, can_restore=True)
        if project:
            root = self.hidden["roots"].get(row["id"], row["id"])
            info["can_restore_root"] = root != row["id"]
            if root != row["id"]:
                info.update(can_restore=False, trashed_root_id=root)
            reject(404, 3018, "This project is in the trash. Restore it first.", details=info)
        info["project_id"] = row["project_id"]
        info["can_restore"] = not self._project(row["project_id"])["is_archived"]
        reject(404, 4040, "This task is in the trash.", details=info)

    def _project(self, pid, write=False, read=False):
        p = self._get("projects", id=int(pid))
        if not p or (p["deleted_at"] and not read):
            missing_project()
        if p["deleted_at"]:
            self._trash(p, project=True)
        if write:
            writable(p)
        return p

    def _task(self, tid, read=False, assignment=False, destination=None):
        t = self._get("tasks", id=int(tid))
        if not t:
            if assignment:
                missing_project()
            reject(404, 4002, "This task does not exist")
        if t["deleted_at"]:
            self._project(t["project_id"], read=not assignment)
            self._trash(t)
        if destination:
            self._project(destination, write=True)
        self._project(t["project_id"], write=not read, read=read)
        return t

    def _tree(self, p):
        yield p
        for child in self._all("projects", parent_project_id=p["id"]):
            if not child["deleted_at"]:
                yield from self._tree(child)

    def _project_data(self, pid):
        return self.hidden["projects"].get(pid) or self.original_projects[pid]

    def _project_answer(self, p, created=False):
        result = copy_plain(self._project_data(p["id"]))
        result.update(title=p["title"], is_archived=p["is_archived"],
                      parent_project_id=p["parent_project_id"] or 0)
        if created:
            result["owner"].update(created=self.never, updated=self.never)
        return result

    def get_project(self, pid, body):
        return self._project_answer(self._project(pid, read=True))

    def create_project(self, body):
        title = required(body, "title")
        parent = int(body.get("parent_project_id") or 0) or None
        if parent:
            self._project(parent, write=True)
        p = self._add("projects", title=title, parent_project_id=parent,
                      is_archived=False, deleted_at=None)
        pid, now = p["id"], self._now()
        # Each new project gets a copy of the default views and a fresh set of buckets.
        data = copy_plain(self.template)
        previous = [*self.original_projects.values(), *self.hidden["projects"].values()]
        view_id = max(v["id"] for proj in previous for v in proj["views"])
        bucket_id = max(board(proj)["done_bucket_id"] for proj in previous)
        data.update(id=pid, title=title, position=pid * 65536, created=now, updated=now,
                    parent_project_id=parent or 0, is_archived=False)
        for i, view in enumerate(data["views"], 1):
            view.update(id=view_id+i, project_id=pid, created=now, updated=now)
        board(data).update(default_bucket_id=bucket_id+1, done_bucket_id=bucket_id+self.bucket_count)
        self.hidden["projects"][pid] = data
        return Reply(201, self._project_answer(p, created=True))

    def archive_project(self, pid, body):
        title = required(body, "title")
        p = self._project(pid)
        archived = body.get("is_archived", False)
        parent = p["parent_project_id"]
        if archived:
            writable(p)
        elif parent and self._project(parent)["is_archived"]:
            reject(412, 3016, "The parent project is archived. Un-archive the parent project first.")
        p["title"] = title
        now = self._now()
        if archived != p["is_archived"]:
            for child in self._tree(p):
                child["is_archived"] = archived
        # With position omitted the updated project sorts first among its siblings.
        siblings = [r for r in self._all("projects", parent_project_id=parent)
                    if not r["deleted_at"] and self.owners.get(r["id"], self.me["id"]) == self.me["id"]]
        def order(r):
            if r is p:
                return 0
            if r["id"] not in self.original_projects and r["id"] not in self.hidden["projects"]:
                return next(x["position"] for x in self.seed["rows"]["projects"] if x["id"] == r["id"])
            return self._project_data(r["id"])["position"]
        for rank, sibling in enumerate(sorted(siblings, key=order), 1):
            sid = sibling["id"]
            if sid in self.original_projects or sid in self.hidden["projects"]:
                data = copy_plain(self._project_data(sid))
                position = rank * (2**32 / len(siblings))
                data["position"] = int(position) if position.is_integer() else position
                if sibling is p:
                    data["updated"] = now
                self.hidden["projects"][sid] = data
        return self._project_answer(p)

    def delete_project(self, pid, body):
        p = self._project(pid)
        now = self._now()
        for child in self._tree(p):
            child["deleted_at"] = now
            self.hidden["roots"][child["id"]] = p["id"]
        return deleted()

    def _next_index(self, pid):
        indices = self.hidden["indices"]
        if pid not in indices:
            indices[pid] = max((t["index"] for t in self.seed["rows"]["tasks"]
                                if t["project_id"] == pid), default=0)
        indices[pid] += 1
        return indices[pid]

    def _put_bucket(self, tid, view_id, bucket_id):
        row = self._get("task_buckets", task_id=tid, project_view_id=view_id)
        if row:
            row["bucket_id"] = bucket_id
        else:
            self._insert("task_buckets", dict(task_id=tid, project_view_id=view_id, bucket_id=bucket_id))

    def _project_bucket(self, task):
        view = board(self._project_data(task["project_id"]))
        self._put_bucket(task["id"], view["id"],
                         view["done_bucket_id" if task["done"] else "default_bucket_id"])

    def _date(self, value):
        if not value:
            return self.never
        return value if value.endswith("Z") or "+" in value else value + "Z"

    def _task_data(self, tid):
        return self.hidden["tasks"].get(tid) or self.original_tasks[tid]

    def _task_answer(self, t, mode):
        tid = t["id"]
        data = self._task_data(tid)
        result = {k: v for k, v in t.items() if k != "deleted_at"}
        if int(t["percent_done"]) == t["percent_done"]:
            result["percent_done"] = int(t["percent_done"])
        result.update(description="", done_at=self._date(t["done_at"]), due_date=self._date(t["due_date"]),
                      reminders=None, repeat_mode=0, start_date=self.never, end_date=self.never,
                      assignees=[], labels=None, hex_color="", identifier="", related_tasks=None,
                      attachments=None, cover_image_attachment_id=0, is_favorite=False,
                      created=self.never if mode == "update" else data["created"],
                      updated=data["updated"], bucket_id=0, position=0, reactions=None, created_by=None)
        if mode in ("read", "create"):
            result.update(identifier="#" + str(t["index"]), created_by=self.me)
        if mode in ("read", "related"):
            result["assignees"] = None
            for key in ("description", "start_date", "end_date", "hex_color", "repeat_mode",
                        "cover_image_attachment_id"):
                if key in data:
                    result[key] = data[key]
        if mode == "read":
            result["assignees"] = [self.users[uid] for uid in sorted(
                a["user_id"] for a in self._all("task_assignees", task_id=tid))] or None
            result["labels"] = [self.labels[a["label_id"]] for a in
                                self._all("label_tasks", task_id=tid)] or None
            if "subscription" in data:
                result["subscription"] = data["subscription"]
            related = {}
            for link in self._all("task_relations", task_id=tid):
                other = self._get("tasks", id=link["other_task_id"])
                if other and not other["deleted_at"]:
                    related.setdefault(link["relation_kind"], []).append(self._task_answer(other, "related"))
            result["related_tasks"] = related
        return copy_plain(result)

    def get_task(self, tid, body):
        return self._task_answer(self._task(tid, read=True), "read")

    def _subscribe(self, tid, uid):
        if (tid, uid) not in self.hidden["subscribers"]:
            self.hidden["subscribers"].append((tid, uid))
            self.hidden["last_subscription"] += 1
        return self.hidden["last_subscription"]

    def create_task(self, pid, body):
        pid = self._project(pid, write=True)["id"]
        if not body.get("title"):
            reject(400, 4001, "You must provide at least a task title.")
        task = self._add("tasks", project_id=pid, title=body["title"], priority=body.get("priority", 0),
                         done=False, done_at=None, due_date=None, repeat_after=0, percent_done=0.0,
                         index=self._next_index(pid), deleted_at=None)
        self._project_bucket(task)
        now, tid = self._now(), task["id"]
        sub = self._subscribe(tid, self.me["id"])
        self.hidden["tasks"][tid] = dict(created=now, updated=now,
            subscription=dict(id=sub, entity="task", entity_id=tid, created=now))
        return Reply(201, self._task_answer(task, "create"))

    def update_task(self, tid, body):
        task = self._task(tid, destination=body.get("project_id"))
        tid, now = task["id"], self._now()
        pid = int(body.get("project_id") or task["project_id"])
        moved = pid != task["project_id"]
        if moved:
            task.update(project_id=pid, index=self._next_index(pid))
            self._remove("task_buckets", task_id=tid)
        cleared = self._remove("task_assignees", task_id=tid)
        done = body.get("done", False)
        done_at = None
        due = None
        if done and not task["done"]:
            done_at = now
            if task["repeat_after"] and task["due_date"]:
                due = (datetime.fromisoformat(task["due_date"]) +
                       timedelta(seconds=task["repeat_after"])).isoformat()
                done = False
        changed = done != task["done"]
        # An unchanged done flag leaves the stored timestamp alone, even on a repeat.
        if changed or done_at:
            task["done_at"] = done_at
        task.update(title=body.get("title") or task["title"], priority=body.get("priority", 0),
                    percent_done=body.get("percent_done", 0), done=done, due_date=due, repeat_after=0)
        if moved or changed:
            self._project_bucket(task)
        self.hidden["tasks"][tid] = dict(self._task_data(tid), updated=now)
        result = self._task_answer(dict(task, done_at=done_at), "update")
        if cleared:
            result["assignees"] = None
        return result

    def delete_task(self, tid, body):
        task = self._task(tid)
        task["deleted_at"] = self._now()
        self._remove("task_buckets", task_id=task["id"])
        return deleted()

    def add_label(self, tid, body):
        label = int(body["label_id"])
        if label not in self.labels:
            reject(404, 8002, "This label does not exist.")
        tid = self._task(tid)["id"]
        if self._get("label_tasks", task_id=tid, label_id=label):
            reject(400, 8001, "This label already exists on the task.")
        self._add("label_tasks", task_id=tid, label_id=label)
        return Reply(201, dict(label_id=label, created=self._now()))

    def remove_label(self, tid, label, body):
        tid = self._task(tid)["id"]
        if not self._remove("label_tasks", task_id=tid, label_id=int(label)):
            reject(403, 0, "Forbidden")
        return deleted()

    def _access(self, uid, pid):
        if uid not in self.users:
            reject(404, 1005, "The user does not exist.")
        while pid:
            if self.owners.get(pid, self.me["id"]) == uid:
                return
            if any(user["id"] == uid for user in self.shares.get(str(pid), [])):
                return
            pid = self._project(pid)["parent_project_id"]
        reject(403, 7003, "This user does not have access to the project.")

    def assign_user(self, tid, body):
        task = self._task(tid, assignment=True)
        uid, tid = int(body["user_id"]), task["id"]
        self._access(uid, task["project_id"])
        if self._get("task_assignees", task_id=tid, user_id=uid):
            reject(400, 4021, "This user is already assigned to that task.")
        self._add("task_assignees", task_id=tid, user_id=uid)
        self._subscribe(tid, uid)
        if not task["done"]:
            # GUESS: each owner starts with an inbox followed by an assigned-tasks board.
            owners = list(dict.fromkeys(self.owners.values()))
            slot = (owners.index(uid) + 1) * 2
            self._put_bucket(tid, slot * len(self.template["views"]), (slot-1) * self.bucket_count + 1)
        return Reply(201, dict(user_id=uid, created=self.never))

    def unassign_user(self, tid, user, body):
        tid = self._task(tid, assignment=True)["id"]
        self._remove("task_assignees", task_id=tid, user_id=int(user))
        return deleted()

    def comment_task(self, tid, body):
        comment = required(body, "comment")
        tid = self._task(tid)["id"]
        row = self._add("task_comments", task_id=tid, author_id=self.me["id"], comment=comment)
        now = self._now()
        return Reply(201, dict(id=row["id"], comment=comment, author=self.me,
                               reactions=None, created=now, updated=now))

    inverse = {"subtask": "parenttask", "parenttask": "subtask", "related": "related",
               "blocking": "blocked", "blocked": "blocking"}

    def _pair(self, tid, other, kind):
        a = self._task(tid)["id"]
        b = self._task(other, read=True)["id"]
        return (dict(task_id=a, other_task_id=b, relation_kind=kind),
                dict(task_id=b, other_task_id=a, relation_kind=self.inverse.get(kind)))

    def _cycle(self, task_id, other_task_id, relation_kind):
        if relation_kind not in ("subtask", "parenttask"):
            return False
        pending = [other_task_id]
        seen = set()
        while pending:
            node = pending.pop()
            if node == task_id:
                return True
            if node not in seen:
                seen.add(node)
                pending.extend(r["other_task_id"] for r in self._all(
                    "task_relations", task_id=node, relation_kind=relation_kind))
        return False

    def relate_tasks(self, tid, body):
        kind = body["relation_kind"]
        if kind not in self.inverse:
            reject(400, 4007, "The task relation is invalid.")
        link, reverse = self._pair(tid, body["other_task_id"], kind)
        if link["task_id"] == link["other_task_id"]:
            reject(400, 4010, "You cannot relate a task with itself")
        if self._get("task_relations", **link):
            reject(409, 4008, "The task relation already exists.")
        if self._cycle(**link):
            reject(409, 4023, "This task relation would create a cycle.")
        self._add("task_relations", **link)
        self._add("task_relations", **reverse)
        return Reply(201, dict(link, created_by=self.me, created=self._now()))

    def unrelate_tasks(self, tid, kind, other, body):
        link, reverse = self._pair(tid, other, kind)
        if not self._remove("task_relations", **link):
            reject(404, 4009, "The task relation does not exist.")
        self._remove("task_relations", **reverse)
        return deleted()
