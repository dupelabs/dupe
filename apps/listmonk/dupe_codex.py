import re
from datetime import datetime, timezone

from dupe.plain import copy_plain
from dupe.replica.runtime import Rejected, Replica


def reject(message, status=400):
    raise Rejected(status, "", message)


def success():
    return {"data": True}


def api_time(value):
    if not value:
        return None
    value = value.replace("+00:00", "Z")
    if "." in value and value.endswith("Z"):
        value = value[:-1].rstrip("0").rstrip(".") + "Z"
    return value


def db_time(value):
    return api_time(value).replace("Z", "+00:00") if value else None


def select(row, keys):
    return {key: row.get(key) for key in keys.split()}


class Dupe(Replica):
    app_name = "listmonk"
    uses_facts = True

    def routes(self):
        result = [
            ("PUT", "/api/subscribers/lists", self.change_subscriptions),
            ("PUT", "/api/subscribers/{id}/blocklist", self.blocklist),
            ("PUT", "/api/campaigns/{id}/status", self.set_status),
        ]
        for table, create, update, delete, read in (
            ("lists", self.create_list, self.update_list, self.delete_list, self.get_list),
            ("subscribers", self.create_subscriber, self.update_subscriber,
             self.delete_subscriber, self.get_subscriber),
            ("campaigns", self.create_campaign, self.update_campaign,
             self.delete_campaign, self.get_campaign),
        ):
            path = "/api/" + table
            result.append(("POST", path, create))
            for method, handler in (("GET", read), ("PUT", update), ("DELETE", delete)):
                result.append((method, path + "/{id}", handler))
        return result

    def on_reset(self, templates):
        # Keep unwatched fields separate from rows used by observe().
        for table in ("lists", "subscribers", "campaigns"):
            self.hidden[table] = {
                str(row["id"]): copy_plain(row) for row in self.seed["rows"][table]
            }
        self.hidden["link_order"] = [item["id"] for item in self.state["campaign_lists"]]
        self.hidden["list_order"] = [item["id"] for item in self.state["lists"]]
        self.hidden["memberships"] = {
            self.membership_key(row): copy_plain(row)
            for row in self.seed["rows"]["subscriber_lists"]
        }
        self.hidden["defaults"] = next(
            select(answer["data"], "from_email template_id messenger")
            for path, answer in self.seed["reads"].items()
            if path.startswith("/api/campaigns/")
        )

    def meta(self, table, row):
        return self.hidden[table][str(row["id"])]

    def create(self, table, row):
        now = self._now()
        self.hidden[table][str(row["id"])] = dict(
            uuid=self._new_uuid(), created_at=now, updated_at=now)
        self._insert(table, row)
        return row

    def touch(self, table, row):
        self.meta(table, row)["updated_at"] = self._now()

    def base_data(self, table, row, nested=False):
        meta = self.meta(table, row)
        fmt = db_time if nested else api_time
        return dict(copy_plain(row), uuid=meta["uuid"],
                    created_at=fmt(meta["created_at"]), updated_at=fmt(meta["updated_at"]))

    def require(self, table, key):
        row = self._get(table, id=int(key))
        if row is None:
            if table == "subscribers":
                reject(f"Subscriber ({key}: ) not found")
            reject(table[:-1].capitalize() + " not found")
        return row

    def remove(self, table, **where):
        for row in self._all(table, **where):
            self.state[table].remove(row)

    def target_lists(self, ids):
        # A table scan sees newly written versions at the end, irrespective of request order.
        return [self._get("lists", id=lid) for lid in self.hidden["list_order"] if lid in ids]

    # Lists expose statistics from the initial snapshot throughout a request sequence.
    def list_data(self, row):
        data = self.base_data("lists", row)
        initial = self.seed["reads"].get("/api/lists/" + str(row["id"]), {}).get("data", {})
        data.update(tags=data["tags"] or [], subscription_created_at=None,
                    subscription_updated_at=None, subscriber_count=initial.get("subscriber_count", 0),
                    subscriber_statuses=copy_plain(initial.get("subscriber_statuses", {})))
        return {"data": data}

    def get_list(self, key, body):
        return self.list_data(self.require("lists", key))

    # GUESS blank names include whitespace-only strings, and omitted type defaults to private.
    def list_fields(self, body):
        if not body.get("name", "").strip():
            reject("Invalid name")
        return dict(name=body["name"], type=body.get("type", "private"),
                    optin=body.get("optin", "single"), tags=body.get("tags") or None)

    def create_list(self, body):
        row = self.list_fields(body)
        row.update(id=self._new_id("lists"), status=body.get("status", "active"),
                   description=body.get("description", ""))
        self.hidden["list_order"].append(row["id"])
        return self.list_data(self.create("lists", row))

    def update_list(self, key, body):
        changes = self.list_fields(body)
        row = self.require("lists", key)
        row.update(changes)
        for field in ("description", "status"):
            if field in body:
                row[field] = body[field]
        self.touch("lists", row)
        self.hidden["list_order"].remove(row["id"])
        self.hidden["list_order"].append(row["id"])
        self.update_links(row["id"], list_name=row["name"])
        return self.list_data(row)

    def delete_list(self, key, body):
        lid = int(key)
        if lid in self.hidden["list_order"]:
            self.hidden["list_order"].remove(lid)
        self.remove("lists", id=lid)
        self.remove("subscriber_lists", list_id=lid)
        self.update_links(lid, list_id=None)
        return success()

    # Subscriber list metadata is nested directly in each returned list.
    def membership_key(self, link):
        return str(link["subscriber_id"]) + "/" + str(link["list_id"])

    def membership_data(self, link):
        data = self.base_data("lists", self.require("lists", link["list_id"]), nested=True)
        meta = self.hidden["memberships"][self.membership_key(link)]
        data.update(subscription_status=link["status"],
                    subscription_created_at=db_time(meta["created_at"]),
                    subscription_updated_at=db_time(meta["updated_at"]),
                    subscription_meta=copy_plain(meta["meta"]))
        return data

    def subscriber_data(self, row):
        data = self.base_data("subscribers", row)
        data["attribs"] = data["attribs"] or {}
        links = {link["list_id"]: link
                 for link in self._all("subscriber_lists", subscriber_id=row["id"])}
        data["lists"] = [self.membership_data(links[lid])
                         for lid in self.hidden["list_order"] if lid in links]
        return {"data": data}

    def get_subscriber(self, key, body):
        return self.subscriber_data(self.require("subscribers", key))

    def set_membership(self, uid, lid, status):
        link = self._get("subscriber_lists", subscriber_id=uid, list_id=lid)
        now = self._now()
        if link is None:
            link = dict(subscriber_id=uid, list_id=lid, status=status)
            self._insert("subscriber_lists", link)
            self.hidden["memberships"][self.membership_key(link)] = dict(
                created_at=now, updated_at=now, meta={})
        else:
            link["status"] = status
            self.hidden["memberships"][self.membership_key(link)]["updated_at"] = now

    def replace_memberships(self, row, targets, status):
        uid = row["id"]
        ids = {item["id"] for item in targets}
        for link in self._all("subscriber_lists", subscriber_id=uid):
            if link["list_id"] not in ids:
                self.state["subscriber_lists"].remove(link)
        for item in targets:
            lid = item["id"]
            if status == "unsubscribed" or not self._get("subscriber_lists", subscriber_id=uid, list_id=lid):
                self.set_membership(uid, lid, status)

    def subscriber_fields(self, body):
        # GUESS how email syntax and case are normalized beyond the recorded examples.
        email = body.get("email", "").strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            reject("Invalid email.")
        return dict(email=email, name=body.get("name", ""), status=body.get("status", "enabled"))

    def check_email(self, email, uid=None):
        other = self._get("subscribers", email=email)
        if not other or other["id"] == uid:
            return
        if uid is None:
            reject("E-mail already exists.", 409)
        reject('Error updating Subscriber: pq: duplicate key value violates unique constraint '
               f'"subscribers_email_key". Key (email)=({email}) already exists.', 500)

    def missing_update(self, email, targets, status):
        if targets:
            stamp = db_time(self._now()).replace("T", " ").replace("+00:00", "+00")
            reject('Error updating Subscriber: pq: null value in column "subscriber_id" of '
                   'relation "subscriber_lists" violates not-null constraint. Failing row '
                   f'contains (null, {targets[0]["id"]}, {{}}, {status}, {stamp}, {stamp}).', 500)
        # GUESS the lookup by email can also return an existing subscriber here.
        row = self._get("subscribers", email=email)
        if row is None:
            reject(f"Subscriber (0: {email}) not found")
        return self.subscriber_data(row)

    def save_subscriber(self, key, body):
        fields = self.subscriber_fields(body)
        targets = self.target_lists(body.get("lists") or [])
        status = "unsubscribed" if fields["status"] == "blocklisted" else "unconfirmed"
        if key is None:
            uid = self._new_id("subscribers")
            self.check_email(fields["email"])
            row = self.create("subscribers", dict(fields, id=uid, attribs=body.get("attribs")))
        else:
            row = self._get("subscribers", id=int(key))
            if not row:
                return self.missing_update(fields["email"], targets, status)
            self.check_email(fields["email"], row["id"])
            row.update(fields)
            row["attribs"] = body.get("attribs") or {}
            self.touch("subscribers", row)
        self.replace_memberships(row, targets, status)
        return self.subscriber_data(row)

    def create_subscriber(self, body):
        return self.save_subscriber(None, body)

    def update_subscriber(self, key, body):
        return self.save_subscriber(key, body)

    def blocklist(self, key, body):
        uid = int(key)
        row = self._get("subscribers", id=uid)
        if row:
            row["status"] = "blocklisted"
            self.touch("subscribers", row)
            for link in self._all("subscriber_lists", subscriber_id=uid):
                self.set_membership(uid, link["list_id"], "unsubscribed")
        return success()

    def delete_subscriber(self, key, body):
        self.remove("subscribers", id=int(key))
        self.remove("subscriber_lists", subscriber_id=int(key))
        return success()

    def check_add(self, ids, lists):
        prefix = "Error updating Subscribers: pq: "
        if len(set(ids)) != len(ids) or len(set(lists)) != len(lists):
            reject(prefix + "ON CONFLICT DO UPDATE command cannot affect row a second time", 500)
        # GUESS subscriber constraint wins if both references are missing.
        for field, values in (("subscriber", ids), ("list", lists)):
            if any(not self._get(field + "s", id=value) for value in values):
                reject(prefix + 'insert or update on table "subscriber_lists" violates foreign '
                       f'key constraint "subscriber_lists_{field}_id_fkey"', 500)

    def change_subscriptions(self, body):
        ids = body.get("ids")
        lists = body.get("target_list_ids")
        if not ids:
            reject("No IDs given.")
        if not lists:
            reject("No lists given.")
        action = body["action"]
        if action == "add":
            self.check_add(ids, lists)
            for uid in ids:
                for lid in lists:
                    self.set_membership(uid, lid, body.get("status", "unconfirmed"))
        else:
            for link in list(self.state["subscriber_lists"]):
                uid, lid = link["subscriber_id"], link["list_id"]
                if uid in ids and lid in lists:
                    if action == "remove":
                        self.state["subscriber_lists"].remove(link)
                    elif action == "unsubscribe":
                        self.set_membership(uid, lid, "unsubscribed")
        return success()

    # Campaigns retain each list's name on the join row even after deletion.
    def update_links(self, lid, **changes):
        order = self.hidden["link_order"]
        for link in self._all("campaign_lists", list_id=lid):
            link.update(changes)
            order.remove(link["id"])
            order.append(link["id"])

    def campaign_data(self, row):
        data = self.base_data("campaigns", row)
        meta = self.meta("campaigns", row)
        data.update(select(meta, "from_email body_source altbody messenger archive_slug archive_template_id"))
        data.update(views=0, clicks=0, bounces=0, media=[], tags=data["tags"] or [],
                    send_at=api_time(data["send_at"]), started_at=api_time(data["started_at"]),
                    headers=meta.get("headers") or [], attribs=meta.get("attribs") or {},
                    archive_meta=meta.get("archive_meta") or {})
        data["lists"] = [
            dict(id=link["list_id"], name=link["list_name"])
            for link in sorted(self._all("campaign_lists", campaign_id=row["id"]),
                               key=lambda item: self.hidden["link_order"].index(item["id"]))
        ]
        return {"data": copy_plain(data)}

    def get_campaign(self, key, body):
        return self.campaign_data(self.require("campaigns", key))

    def send_date(self, value):
        if value is None:
            return None
        try:
            when = datetime.fromisoformat(db_time(value)).astimezone(timezone.utc)
        except ValueError:
            # GUESS malformed dates are rejected in the scheduling check.
            reject("Scheduled date should be in the future.")
        if when <= datetime.fromisoformat(db_time(self._now())):
            reject("Scheduled date should be in the future.")
        return when.isoformat()

    def campaign_fields(self, body):
        if not body.get("name", "").strip():
            reject("Invalid length for name.")
        if not body.get("lists"):
            reject("Invalid list IDs.")
        fields = select(body, "name subject type content_type body")
        fields.update(send_at=self.send_date(body.get("send_at")), tags=body.get("tags") or None)
        return fields

    def replace_campaign_lists(self, cid, ids):
        existing = self._all("campaign_lists", campaign_id=cid)
        for link in existing:
            if link["list_id"] is not None and link["list_id"] not in ids:
                self.state["campaign_lists"].remove(link)
        for item in self.target_lists(ids):
            # INSERT consumes a sequence number even on a duplicate link.
            link_id = self._new_id("campaign_lists")
            if not self._get("campaign_lists", campaign_id=cid, list_id=item["id"]):
                self.hidden["link_order"].append(link_id)
                self._insert("campaign_lists", dict(id=link_id,
                             campaign_id=cid, list_id=item["id"], list_name=item["name"]))

    def save_campaign(self, key, body):
        if key is not None:
            row = self.require("campaigns", key)
            if row["status"] in ("running", "finished"):
                reject("Cannot update a running or a finished campaign.")
        fields = self.campaign_fields(body)
        defaults = self.hidden["defaults"]
        if key is None:
            row = self.create("campaigns", dict(fields, id=self._new_id("campaigns"),
                              status="draft", started_at=None, to_send=0, sent=0,
                              template_id=defaults["template_id"], archive=False))
        else:
            row.update(fields)
            self.touch("campaigns", row)
        meta = self.meta("campaigns", row)
        for field in ("from_email", "messenger"):
            meta[field] = body.get(field) or defaults[field]
        self.replace_campaign_lists(row["id"], body["lists"])
        return self.campaign_data(row)

    def create_campaign(self, body):
        return self.save_campaign(None, body)

    def update_campaign(self, key, body):
        return self.save_campaign(key, body)

    def check_transition(self, row, new):
        current = row["status"]
        if new == "draft" and current != "scheduled":
            reject("Only scheduled campaigns can be saved as drafts.")
        # GUESS "active" means running. No running campaign was observed.
        if new in ("paused", "cancelled") and current != "running":
            reject(f"Only active campaigns can be {new}.")
        if new == "scheduled":
            if not row["send_at"]:
                reject("Campaign needs a date to be scheduled.")
            if current not in ("draft", "paused"):
                reject("Only draft or paused campaigns can be scheduled.")

    def set_status(self, key, body):
        row = self.require("campaigns", key)
        self.check_transition(row, body["status"])
        row["status"] = body["status"]
        result = self.campaign_data(row)
        self.touch("campaigns", row)
        return result

    def delete_campaign(self, key, body):
        row = self.require("campaigns", key)
        self.remove("campaign_lists", campaign_id=row["id"])
        self.state["campaigns"].remove(row)
        return success()
