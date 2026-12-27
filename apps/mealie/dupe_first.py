import re
from datetime import datetime

from dupe.plain import copy_plain
from dupe.replica.runtime import Rejected, Replica, Reply

SUPERSCRIPT = dict(zip("0123456789", "\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079"))
SUBSCRIPT = dict(zip("0123456789", "\u2080\u2081\u2082\u2083\u2084\u2085\u2086\u2087\u2088\u2089"))
MAX_DENOMINATOR = 32  # GUESS: only halves were observed
MATCH_THRESHOLD = 80  # GUESS: a similarity of 83 matches, one of 71 does not
COLOR_LENGTH = 10

UNEXPECTED = "An unexpected error occurred"
EXISTS = "This item already exists."
INTEGRITY = "Database integrity error"
NO_ROW = "No row was found when one was required"


class Refused(Rejected):
    """A refusal whose whole answer is known."""

    def __init__(self, status, body, keep=False):
        super().__init__(status, "", "", keep)
        self.body = body


# -- refusals ---------------------------------------------------------------
def refuse(status, message, exception=None):
    return Refused(status, {"detail": {"message": message, "error": True, "exception": exception}})


def plain_refusal(status, detail):
    return Refused(status, {"detail": detail})


def not_found():
    return refuse(404, "Not found.")


def crash(keep=False):
    return Refused(500, "Internal Server Error", keep)


# the columns in the order in which the database layer writes them
COLUMNS = {
    "multi_purpose_labels": ["id", "name", "color", "group_id"],
    "tags": ["id", "group_id", "name", "slug"],
    "ingredient_foods": ["id", "group_id", "name", "plural_name", "description", "label_id", "name_normalized",
                         "plural_name_normalized", "on_hand"],
    "ingredient_units": ["id", "group_id", "name", "plural_name", "description", "abbreviation", "plural_abbreviation",
                         "use_abbreviation", "fraction", "standard_quantity", "standard_unit", "name_normalized",
                         "plural_name_normalized", "abbreviation_normalized", "plural_abbreviation_normalized"],
}
UUID_COLUMNS = ("id", "group_id", "label_id")


def placeholder(column, name=None):
    return f"%({name or column})s" + ("::UUID" if column in UUID_COLUMNS else "")


def database_error(kind, text, table, row, old, now, code):
    """The text of a database error: what went wrong, the statement and its values. `old` is None for a new row."""
    if old is None:
        values = {**{c: row[c] for c in COLUMNS[table]}, "created_at": now, "update_at": now}
        sql = f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join(placeholder(c) for c in values)})"
    else:  # only columns with another value are written
        values = {**{c: row[c] for c in COLUMNS[table] if row[c] != old[c]}, "update_at": now}
        sql = (f"UPDATE {table} SET {', '.join(f'{c}={placeholder(c)}' for c in values)} "
               f"WHERE {table}.id = {placeholder('id', table + '_id')}")
        values[table + "_id"] = row["id"]
    return (f"(psycopg2.errors.{kind}) {text}\n\n[SQL: {sql}]\n[parameters: {values!r}]\n"
            f"(Background on this error at: https://sqlalche.me/e/21/{code})")


def uuid_problem(value):
    """What the UUID parser says about a text, or None when it is a UUID."""
    text = value
    if text.startswith("urn:uuid:"):
        text = text[9:]
    elif text.startswith("{") and text.endswith("}"):
        text = text[1:-1]
    if re.fullmatch(r"[0-9a-fA-F]{32}|[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", text):
        return None
    for i, c in enumerate(text):
        if not re.match(r"[0-9a-fA-F-]", c):
            return f"invalid character: found `{c}` at {i}"
    return f"invalid length: found {len(text)}"  # GUESS: only the empty text was observed


def check_uuids(body, names):
    problems = []
    for name in names:
        value = body.get(name)
        said = uuid_problem(value) if isinstance(value, str) else None
        if said:
            problems.append({"type": "uuid_parsing", "loc": ["body", name], "msg": f"Input should be a valid UUID, {said}",
                             "input": value, "ctx": {"error": said}})
    if problems:
        raise plain_refusal(422, problems)


# -- texts --------------------------------------------------------------------
PLAIN_DIGITS = str.maketrans({small: digit for digits in (SUPERSCRIPT, SUBSCRIPT) for digit, small in digits.items()})


def normalize(text):
    # GUESS: letters outside a-z are dropped here; the stores hold none
    return None if text is None else re.sub(r"[^a-z0-9]+", " ", text.translate(PLAIN_DIGITS).lower()).strip()


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def as_fraction(quantity):
    """The nearest fraction with a small denominator: (numerator, denominator)."""
    best = None
    for d in range(1, MAX_DENOMINATOR + 1):
        n = round(quantity * d)
        off = abs(quantity - n / d)
        if best is None or off < best[0] - 1e-12:
            best = (off, n, d)
    return best[1], best[2]


def is_broken(quantity):
    """The app cannot write a negative fraction: it has no small "-" and fails."""
    n, d = as_fraction(quantity)
    return d != 1 and n < 0


def show_quantity(quantity):
    n, d = as_fraction(quantity)
    if d == 1:
        return str(n)
    whole, n = divmod(n, d)
    small = "".join(SUPERSCRIPT[c] for c in str(n)) + "/" + "".join(SUBSCRIPT[c] for c in str(d))
    return f"{whole} {small}" if whole else small


def show_item(quantity, note):
    return " ".join(part for part in (show_quantity(quantity) if quantity else "", note) if part)


def similarity(a, b):
    """100 * 2 * longest common subsequence / total length."""
    if not a and not b:
        return 100.0
    row = [0] * (len(b) + 1)
    for x in a:
        last = 0
        for j, y in enumerate(b, 1):
            last, row[j] = row[j], last + 1 if x == y else max(row[j], row[j - 1])
    return 200.0 * row[-1] / (len(a) + len(b))


class Dupe(Replica):
    app_name = "mealie"
    uses_facts = True

    def routes(self):
        lists, items = "/api/households/shopping/lists", "/api/households/shopping/items"
        labels, tags, foods, units = "/api/groups/labels", "/api/organizers/tags", "/api/foods", "/api/units"
        return [
            ("POST", lists, self.create_list),
            ("GET", lists + "/{id}", self.get_list),
            ("PUT", lists + "/{id}", self.update_list),
            ("DELETE", lists + "/{id}", self.delete_list),
            ("POST", items, self.create_item),
            ("PUT", items, self.update_items),
            ("DELETE", items, self.delete_items),
            ("GET", items + "/{id}", self.get_item),
            ("PUT", items + "/{id}", self.update_item),
            ("DELETE", items + "/{id}", self.delete_item),
            ("POST", labels, self.create_label),
            ("GET", labels + "/{id}", self.get_label),
            ("PUT", labels + "/{id}", self.update_label),
            ("DELETE", labels + "/{id}", self.delete_label),
            ("POST", tags, self.create_tag),
            ("GET", tags + "/{id}", self.get_tag),
            ("PUT", tags + "/{id}", self.update_tag),
            ("DELETE", tags + "/{id}", self.delete_tag),
            ("POST", foods, self.create_food),
            ("GET", foods + "/{id}", self.get_food),
            ("PUT", foods + "/{id}", self.update_food),
            ("DELETE", foods + "/{id}", self.delete_food),
            ("POST", units, self.create_unit),
            ("GET", units + "/{id}", self.get_unit),
            ("PUT", units + "/{id}", self.update_unit),
            ("DELETE", units + "/{id}", self.delete_unit),
        ]

    def error_body(self, e):
        return e.body if isinstance(e, Refused) else super().error_body(e)

    # -- what no watched table shows: times, the order of the rows, the household ----
    def on_reset(self, templates):
        times = {}
        for rows in self.seed["rows"].values():
            for row in rows:
                times[row["id"]] = [row["created_at"] + "Z", row["update_at"] + "Z"]
        order = sorted(times, key=lambda key: times[key][0])
        self.hidden["times"] = times
        self.hidden["order"] = {key: i for i, key in enumerate(order)}
        self.hidden["next"] = len(order)
        owner = self.seed["rows"]["shopping_lists"][0]
        self.hidden["group"], self.hidden["user"] = owner["group_id"], owner["user_id"]
        self.hidden["household"] = next(a["householdId"] for a in self.seed["reads"].values() if "householdId" in a)

    def to_end(self, row):
        self.hidden["order"][row["id"]] = self.hidden["next"]
        self.hidden["next"] += 1

    def add(self, table, row):
        now = self._now()
        self.hidden["times"][row["id"]] = [now, now]
        self.to_end(row)
        self._insert(table, row)
        return row

    def change(self, row, new):
        """Like the database layer: a row is only written, and stamped, when a value differs."""
        if any(row[k] != v for k, v in new.items()):
            row.update(new)
            self.hidden["times"][row["id"]][1] = self._now()
            self.to_end(row)

    def remove(self, table, **match):
        gone = [r["id"] for r in self._all(table, **match)]
        self.state[table] = [r for r in self.state[table] if r["id"] not in gone]

    def stored(self, rows):
        """Rows in the order in which the database holds them: a changed row moves to the end."""
        return sorted(rows, key=lambda r: self.hidden["order"][r["id"]])

    def stamps(self, row):
        created, updated = self.hidden["times"][row["id"]]
        return {"createdAt": created, "updatedAt": updated}

    # -- checks -----------------------------------------------------------------
    def find(self, table, id_):
        row = self._get(table, id=id_)
        if row is None:
            raise not_found()
        return row

    def find_to_delete(self, table, id_):
        row = self._get(table, id=id_)
        if row is None:
            raise refuse(404, UNEXPECTED, NO_ROW)
        return row

    def database_error(self, kind, text, table, row, code="gkpj"):
        now = datetime.fromisoformat(self._now().replace("Z", "+00:00")).replace(tzinfo=None)
        return database_error(kind, text, table, row, self._get(table, id=row["id"]), now, code)

    def check_unique(self, table, columns, row):
        """`row` is the row as it would be stored."""
        for other in self.state[table]:
            if other["id"] != row["id"] and all(other[c] == row[c] for c in columns):
                text = (f'duplicate key value violates unique constraint "{table}_{"_".join(columns)}_key"\n'
                        f'DETAIL:  Key ({", ".join(columns)})=({", ".join(str(row[c]) for c in columns)}) already exists.')
                raise refuse(409, EXISTS, self.database_error("UniqueViolation", text, table, row))

    def check_label(self, table, row):
        label_id = row["label_id"]
        if label_id is not None and self._get("multi_purpose_labels", id=label_id) is None:
            text = (f'insert or update on table "{table}" violates foreign key constraint "{table}_label_id_fkey"\n'
                    f'DETAIL:  Key (label_id)=({label_id}) is not present in table "multi_purpose_labels".')
            raise refuse(409, INTEGRITY, self.database_error("ForeignKeyViolation", text, table, row))

    def check_color(self, row):
        if len(row["color"]) > COLOR_LENGTH:
            text = f"value too long for type character varying({COLOR_LENGTH})"
            raise refuse(400, UNEXPECTED, self.database_error("StringDataRightTruncation", text, "multi_purpose_labels", row, "9h9h"))

    def list_is_broken(self, list_id):
        return any(is_broken(r["quantity"]) for r in self._all("shopping_list_items", shopping_list_id=list_id))

    # -- answers ------------------------------------------------------------------
    def label_out(self, label_id):
        row = self._get("multi_purpose_labels", id=label_id) if label_id else None
        return row and {"name": row["name"], "color": row["color"], "groupId": row["group_id"], "id": row["id"]}

    def item_out(self, row):
        return {
            "quantity": row["quantity"], "unit": None, "food": None, "referencedRecipe": None, "note": row["note"],
            "display": show_item(row["quantity"], row["note"]), "shoppingListId": row["shopping_list_id"],
            "checked": row["checked"], "position": row["position"], "foodId": row["food_id"], "labelId": row["label_id"],
            "unitId": row["unit_id"], "extras": {}, "id": row["id"], "groupId": self.hidden["group"],
            "householdId": self.hidden["household"], "label": self.label_out(row["label_id"]), "recipeReferences": [],
            **self.stamps(row),
        }

    def list_out(self, row):
        items = self.stored(self._all("shopping_list_items", shopping_list_id=row["id"]))
        settings = self.stored(self._all("shopping_lists_multi_purpose_labels", shopping_list_id=row["id"]))
        return {
            "name": row["name"], "extras": {}, **self.stamps(row), "groupId": row["group_id"], "userId": row["user_id"],
            "id": row["id"], "listItems": [self.item_out(r) for r in sorted(items, key=lambda r: r["position"])],
            "householdId": self.hidden["household"], "recipeReferences": [],
            "labelSettings": [{"shoppingListId": row["id"], "labelId": s["label_id"], "position": s["position"], "id": s["id"],
                               "label": self.label_out(s["label_id"])} for s in sorted(settings, key=lambda s: s["position"])],
        }

    def tag_out(self, row):
        return {"id": row["id"], "groupId": row["group_id"], "name": row["name"], "slug": row["slug"], "recipeCount": 0}

    def food_out(self, row):
        return {
            "id": row["id"], "name": row["name"], "pluralName": row["plural_name"], "description": row["description"],
            "extras": {}, "labelId": row["label_id"], "aliases": [], "substitutions": [], "householdsWithIngredientFood": [],
            "label": self.label_out(row["label_id"]), "recipeCount": 0, **self.stamps(row),
        }

    def unit_out(self, row):
        return {
            "id": row["id"], "name": row["name"], "pluralName": row["plural_name"], "description": row["description"],
            "extras": {}, "fraction": row["fraction"], "abbreviation": row["abbreviation"],
            "pluralAbbreviation": row["plural_abbreviation"], "useAbbreviation": row["use_abbreviation"], "aliases": [],
            "standardQuantity": row["standard_quantity"], "standardUnit": row["standard_unit"], **self.stamps(row),
        }

    # -- shopping lists -------------------------------------------------------------
    def create_list(self, body):
        row = self.add("shopping_lists", {"id": self._new_id(), "group_id": self.hidden["group"], "name": body.get("name"),
                                          "user_id": self.hidden["user"]})
        labels = sorted(self.stored(self.state["multi_purpose_labels"]), key=lambda r: r["name"])
        for position, label in enumerate(labels):
            self.add_setting(row["id"], label["id"], position)
        return Reply(201, self.list_out(row))

    def add_setting(self, list_id, label_id, position):
        self.add("shopping_lists_multi_purpose_labels",
                 {"id": self._new_id(), "shopping_list_id": list_id, "label_id": label_id, "position": position})

    def get_list(self, list_id, body):
        row = self.find("shopping_lists", list_id)
        if self.list_is_broken(list_id):
            raise crash()
        return self.list_out(row)

    def update_list(self, list_id, body):
        check_uuids(body, ["groupId", "userId", "id"])
        row = self.find("shopping_lists", list_id)
        if self.list_is_broken(list_id):
            raise crash()  # GUESS
        # the body holds no listItems and no createdAt: the items go and the creation time is emptied
        self.remove("shopping_list_items", shopping_list_id=list_id)
        self.change(row, {"name": body.get("name"), "user_id": body.get("userId", row["user_id"])})
        self.hidden["times"][list_id] = [None, self._now()]
        return self.list_out(row)

    def delete_list(self, list_id, body):
        row = self.find_to_delete("shopping_lists", list_id)
        if self.list_is_broken(list_id):
            raise refuse(400, UNEXPECTED, "'-'")
        answer = self.list_out(row)
        self.remove("shopping_list_items", shopping_list_id=list_id)
        self.remove("shopping_lists_multi_purpose_labels", shopping_list_id=list_id)
        self.remove("shopping_lists", id=list_id)
        return answer

    # -- shopping list items -----------------------------------------------------------
    def read_item(self, body):
        check_uuids(body, ["shoppingListId", "labelId"])
        if self._get("shopping_lists", id=body.get("shoppingListId")) is None:
            raise plain_refusal(404, "Not Found")
        return {"shopping_list_id": body["shoppingListId"], "position": body.get("position", 0),
                "checked": body.get("checked", False), "quantity": float(body.get("quantity", 1)), "note": body.get("note", ""),
                "label_id": body.get("labelId")}

    def merge_target(self, new, own_id=None):
        """An open item of the same list with the same note takes the quantity over."""
        open_items = self.stored(self._all("shopping_list_items", shopping_list_id=new["shopping_list_id"], checked=False))
        if any(is_broken(r["quantity"]) for r in open_items):
            raise crash()
        if new["checked"]:
            return None
        return next((r for r in open_items if r["id"] != own_id and r["note"] == new["note"]
                     and r["food_id"] is None and r["unit_id"] is None), None)

    def write_item(self, row, new):
        """The change is stored before the answer is built, so it stays when the answer cannot be built."""
        self.change(row, new)
        if is_broken(row["quantity"]):
            raise crash(keep=True)
        return self.item_out(row)

    def matching_label(self, display):
        """The label of the food whose name is most like the text of the item."""
        names = {}
        for food in self.stored(self.state["ingredient_foods"]):
            for name in (food["name_normalized"], food["plural_name_normalized"]):
                if name:
                    names[name] = food["label_id"]
        text = normalize(display)
        if text in names:
            return names[text]
        best, label = 0, None
        for name, label_id in names.items():
            score = similarity(text, name)
            if score >= MATCH_THRESHOLD and score > best:
                best, label = score, label_id
        return label

    def items_answer(self, created=(), updated=(), deleted=()):
        for item in [*updated, *deleted]:
            if self.list_is_broken(item["shoppingListId"]):
                raise crash(keep=True)
        return {"createdItems": list(created), "updatedItems": list(updated), "deletedItems": list(deleted)}

    def create_item(self, body):
        new = self.read_item(body)
        target = self.merge_target(new)
        if target:
            return Reply(201, self.items_answer(updated=[self.write_item(target, {"quantity": target["quantity"] + new["quantity"]})]))
        if new["quantity"] < 0:
            return Reply(201, self.items_answer())
        if new["label_id"] is None:
            new["label_id"] = self.matching_label(body.get("display") or show_item(new["quantity"], new["note"]))
        row = self.add("shopping_list_items", {"id": self._new_id(), "is_ingredient": True, "is_food": False, "unit_id": None,
                                               "food_id": None, **new})
        return Reply(201, self.items_answer(created=[self.item_out(row)]))

    def update_item(self, item_id, body):
        new = self.read_item(body)
        target = self.merge_target(new, item_id)
        row = self._get("shopping_list_items", id=item_id)
        updated, deleted = [], []
        if target:
            updated.append(self.write_item(target, {"quantity": target["quantity"] + new["quantity"]}))
        elif new["quantity"] >= 0 and row:
            updated.append(self.write_item(row, new))
        if row and (target or new["quantity"] < 0):
            deleted = self.drop_items([row])
        return self.items_answer(updated=updated, deleted=deleted)

    def drop_items(self, rows):
        if any(is_broken(r["quantity"]) for r in rows):
            raise crash(keep=True)
        gone = [self.item_out(r) for r in rows]
        for item in gone:
            self.remove("shopping_list_items", id=item["id"])
        return gone

    def update_items(self, body):
        # the body is always an object here, never the list the app wants
        raise plain_refusal(422, [{"type": "list_type", "loc": ["body"], "msg": "Input should be a valid list",
                                   "input": copy_plain(body)}])

    def delete_items(self, body):
        return {"message": "", "error": False}

    def get_item(self, item_id, body):
        row = self.find("shopping_list_items", item_id)
        if is_broken(row["quantity"]):
            raise crash()  # GUESS
        return self.item_out(row)

    def delete_item(self, item_id, body):
        self.items_answer(deleted=self.drop_items(self._all("shopping_list_items", id=item_id)))
        return {"message": "", "error": False}

    # -- labels ---------------------------------------------------------------------------
    def create_label(self, body):
        row = {"id": self._new_id(), "name": body.get("name"), "color": body.get("color", ""),
               "group_id": self.hidden["group"]}
        self.check_color(row)
        self.check_unique("multi_purpose_labels", ["name", "group_id"], row)  # GUESS
        self.add("multi_purpose_labels", row)
        for shopping_list in self.stored(self.state["shopping_lists"]):
            settings = self._all("shopping_lists_multi_purpose_labels", shopping_list_id=shopping_list["id"])
            # GUESS: the number of labels, not the highest position + 1, once a label was deleted
            self.add_setting(shopping_list["id"], row["id"], len(settings))
        return self.label_out(row["id"])

    def get_label(self, label_id, body):
        return self.label_out(self.find("multi_purpose_labels", label_id)["id"])

    def update_label(self, label_id, body):
        check_uuids(body, ["groupId", "id"])
        row = self.find("multi_purpose_labels", label_id)
        new = {"name": body.get("name"), "color": body.get("color", row["color"])}
        self.check_color({**row, **new})
        self.check_unique("multi_purpose_labels", ["name", "group_id"], {**row, **new})  # GUESS
        self.change(row, new)
        return self.label_out(label_id)

    def delete_label(self, label_id, body):
        self.find_to_delete("multi_purpose_labels", label_id)
        answer = self.label_out(label_id)
        for table in ("ingredient_foods", "shopping_list_items"):
            for row in self.stored(self._all(table, label_id=label_id)):
                self.change(row, {"label_id": None})
        self.remove("shopping_lists_multi_purpose_labels", label_id=label_id)
        self.remove("multi_purpose_labels", id=label_id)
        return answer

    # -- tags -------------------------------------------------------------------------------
    def create_tag(self, body):
        name = body.get("name")
        if not slugify(name):
            raise refuse(400, UNEXPECTED + ".", "")
        row = {"id": self._new_id(), "group_id": self.hidden["group"], "name": name, "slug": slugify(name)}
        self.check_unique("tags", ["slug", "group_id"], row)
        self.add("tags", row)
        return Reply(201, self.tag_out(row))

    def get_tag(self, tag_id, body):
        row = self._get("tags", id=tag_id)
        if row is None:
            raise plain_refusal(404, "tag not found")
        return {**self.tag_out(row), "recipes": []}

    def update_tag(self, tag_id, body):
        name = body.get("name")
        row = self._get("tags", id=tag_id)
        slug = slugify(name)
        # nothing catches the errors of this route: GUESS for an unknown tag and for a slug that is taken
        if row is None or not slug or any(r["id"] != tag_id and r["slug"] == slug for r in self.state["tags"]):
            raise crash()
        self.change(row, {"name": name, "slug": slug})
        return {**self.tag_out(row), "recipes": []}

    def delete_tag(self, tag_id, body):
        if self._get("tags", id=tag_id) is None:
            raise plain_refusal(400, "Bad Request")
        self.remove("tags", id=tag_id)
        return None

    # -- foods --------------------------------------------------------------------------------
    def food_values(self, body):
        check_uuids(body, ["labelId"])
        name, plural = body.get("name"), body.get("pluralName")
        return {"name": name, "plural_name": plural, "description": body.get("description", ""), "label_id": body.get("labelId"),
                "name_normalized": normalize(name), "plural_name_normalized": normalize(plural)}

    def check_food(self, row):
        self.check_unique("ingredient_foods", ["name", "group_id"], row)
        self.check_label("ingredient_foods", row)

    def create_food(self, body):
        row = {"id": self._new_id(), "group_id": self.hidden["group"], "on_hand": False, **self.food_values(body)}
        self.check_food(row)
        return Reply(201, self.food_out(self.add("ingredient_foods", row)))

    def get_food(self, food_id, body):
        return self.food_out(self.find("ingredient_foods", food_id))

    def update_food(self, food_id, body):
        new = self.food_values(body)
        row = self.find("ingredient_foods", food_id)
        self.check_food({**row, **new})
        self.change(row, new)
        return self.food_out(row)

    def delete_food(self, food_id, body):
        answer = self.food_out(self.find_to_delete("ingredient_foods", food_id))
        self.remove("ingredient_foods", id=food_id)
        return answer

    # -- units ---------------------------------------------------------------------------------
    def unit_values(self, body):
        texts = {"name": body.get("name"), "plural_name": body.get("pluralName"), "abbreviation": body.get("abbreviation", ""),
                 "plural_abbreviation": body.get("pluralAbbreviation", "")}
        return {**texts, **{key + "_normalized": normalize(text) for key, text in texts.items()},
                "description": body.get("description", ""), "fraction": body.get("fraction", True),
                "use_abbreviation": body.get("useAbbreviation", False), "standard_quantity": body.get("standardQuantity"),
                "standard_unit": body.get("standardUnit")}

    def create_unit(self, body):
        row = {"id": self._new_id(), "group_id": self.hidden["group"], **self.unit_values(body)}
        self.check_unique("ingredient_units", ["name", "group_id"], row)
        return Reply(201, self.unit_out(self.add("ingredient_units", row)))

    def get_unit(self, unit_id, body):
        return self.unit_out(self.find("ingredient_units", unit_id))

    def update_unit(self, unit_id, body):
        new = self.unit_values(body)
        row = self.find("ingredient_units", unit_id)
        self.check_unique("ingredient_units", ["name", "group_id"], {**row, **new})
        self.change(row, new)
        return self.unit_out(row)

    def delete_unit(self, unit_id, body):
        answer = self.unit_out(self.find_to_delete("ingredient_units", unit_id))
        self.remove("ingredient_units", id=unit_id)
        return answer
