# PLANTED COPY for experiments/mealie-fidelity: apps/mealie/dupe.py with exactly three mistakes added on purpose, each
# marked "PLANTED". (1) PUT on foods and units keeps fields that are not sent (real Mealie resets them). (2) PUT on a label
# is accepted without groupId (real Mealie answers 422). (3) Open shopping items never merge (real Mealie merges an open
# item into another open item of the same list with the same note). Do not use this copy for anything else.
import re
from datetime import datetime, timedelta

from dupe.plain import copy_plain
from dupe.replica.runtime import Rejected, Replica, Reply

SUPERSCRIPT = dict(zip("0123456789", "\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079"))
SUBSCRIPT = dict(zip("0123456789", "\u2080\u2081\u2082\u2083\u2084\u2085\u2086\u2087\u2088\u2089"))
MAX_DENOMINATOR = 32  # GUESS: only halves were observed
MATCH_THRESHOLD = 80  # GUESS: a similarity of 83 matches, one of 71 does not
COLOR_LENGTH = 10
PER_PAGE = 50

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
    if old is None:  # GUESS: the app reads the clock twice; 3 to 5 microseconds lay between the two times
        values = {**{c: row[c] for c in COLUMNS[table]}, "created_at": now, "update_at": now + timedelta(microseconds=4)}
        sql = f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join(placeholder(c) for c in values)})"
    else:  # only columns with another value are written
        values = {**{c: row[c] for c in COLUMNS[table] if row[c] != old[c]}, "update_at": now}
        sql = (f"UPDATE {table} SET {', '.join(f'{c}={placeholder(c)}' for c in values)} "
               f"WHERE {table}.id = {placeholder('id', table + '_id')}")
        values[table + "_id"] = row["id"]
    return (f"(psycopg2.errors.{kind}) {text}\n\n[SQL: {sql}]\n[parameters: {values!r}]\n"
            f"(Background on this error at: https://sqlalche.me/e/21/{code})")


# -- reading a request: every problem of the path and the body is reported at once, before any other check ------
class Invalid(Exception):
    def __init__(self, type_, message, ctx=None):
        super().__init__(message)
        self.type, self.message, self.ctx = type_, message, ctx


GROUPS = (8, 4, 4, 4, 12)


def uuid_problem(text):
    """What the UUID parser says about a text that is no UUID."""
    for i, c in enumerate(text):
        if not re.match(r"[0-9a-fA-F-]", c):
            return f"invalid character: found `{c}` at {i}"
    groups = text.split("-")
    if len(groups) == 1:
        return f"invalid length: found {len(text)}"
    if len(groups) != len(GROUPS):
        return f"invalid group count: found {len(groups)}"  # GUESS
    i = next(i for i, group in enumerate(groups) if len(group) != GROUPS[i])
    return f"invalid group length in group {i}: found {len(groups[i])}"  # GUESS


def as_uuid(value):
    if not isinstance(value, str):
        raise Invalid("uuid_type", "UUID input should be a string, bytes or UUID object")  # GUESS
    text = value
    if text.startswith("urn:uuid:"):
        text = text[9:]
    elif text.startswith("{") and text.endswith("}"):
        text = text[1:-1]
    if not re.fullmatch(r"[0-9a-fA-F]{32}|[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", text):
        said = uuid_problem(text)
        raise Invalid("uuid_parsing", f"Input should be a valid UUID, {said}", {"error": said})
    digits = text.replace("-", "").lower()
    if digits[12] != "4" or digits[16] not in "89ab":
        raise Invalid("uuid_version", "UUID version 4 expected", {"expected_version": 4})
    return "-".join((digits[:8], digits[8:12], digits[12:16], digits[16:20], digits[20:]))


def as_text(value):
    if not isinstance(value, str):
        raise Invalid("string_type", "Input should be a valid string")
    return value


BOOLEANS = {**dict.fromkeys(("1", "on", "t", "true", "y", "yes"), True),
            **dict.fromkeys(("0", "off", "f", "false", "n", "no"), False)}


def as_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str) and value.lower() in BOOLEANS:
        return BOOLEANS[value.lower()]
    if isinstance(value, (int, str)):  # GUESS
        raise Invalid("bool_parsing", "Input should be a valid boolean, unable to interpret input")
    raise Invalid("bool_type", "Input should be a valid boolean")


def as_number(value):
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:  # GUESS
            raise Invalid("float_parsing", "Input should be a valid number, unable to parse string as a number") from None
    if not isinstance(value, (int, float)):
        raise Invalid("float_type", "Input should be a valid number")  # GUESS
    return float(value)


def as_whole(value):  # GUESS: no position was ever sent
    if isinstance(value, str):
        if not re.fullmatch(r"\s*[+-]?\d+(\.0*)?\s*", value):
            raise Invalid("int_parsing", "Input should be a valid integer, unable to parse string as an integer")
        return int(float(value))
    if not isinstance(value, (int, float)):
        raise Invalid("int_type", "Input should be a valid integer")
    if value != int(value):
        raise Invalid("int_from_float", "Input should be a valid integer, got a number with a fractional part")
    return int(value)


def anything(value):
    return value


# Per kind of body: field -> (reader, may it be null, default). The fields stand in the order of the answers.
# A field that is left out gets its default, also in an update. GUESS: which fields may be null, where not observed.
REQUIRED = object()
NAME = {"name": (as_text, False, REQUIRED)}
OWNED = {"groupId": (as_uuid, False, REQUIRED)}
NEW_LIST = {"name": (as_text, True, None)}
CHANGED_LIST = {**NEW_LIST, "createdAt": (as_text, True, None), **OWNED, "userId": (as_uuid, False, REQUIRED),
                "id": (as_uuid, False, REQUIRED), "listItems": (anything, False, ())}
ITEM = {"quantity": (as_number, False, 1.0), "note": (as_text, True, ""), "display": (as_text, False, ""),
        "shoppingListId": (as_uuid, False, REQUIRED), "checked": (as_bool, False, False), "position": (as_whole, False, 0),
        "foodId": (as_uuid, True, None), "labelId": (as_uuid, True, None), "unitId": (as_uuid, True, None)}
NEW_LABEL = {**NAME, "color": (as_text, False, None)}  # None: left out, see default_color
CHANGED_LABEL = {**NEW_LABEL, **OWNED, "id": (as_uuid, False, REQUIRED)}
DESCRIBED = {**NAME, "pluralName": (as_text, True, None), "description": (as_text, False, "")}
FOOD = {**DESCRIBED, "labelId": (as_uuid, True, None)}
UNIT = {**DESCRIBED, "fraction": (as_bool, False, True), "abbreviation": (as_text, False, ""),
        "pluralAbbreviation": (as_text, True, ""), "useAbbreviation": (as_bool, False, False),
        "standardQuantity": (as_number, True, None), "standardUnit": (as_text, True, None)}
KEEP = object()  # PLANTED (1) and (2): a field that was not sent keeps its stored value
FOOD_KEPT = {k: (reader, nullable, default if default is REQUIRED else KEEP) for k, (reader, nullable, default) in FOOD.items()}
UNIT_KEPT = {k: (reader, nullable, default if default is REQUIRED else KEEP) for k, (reader, nullable, default) in UNIT.items()}
LABEL_KEPT = {**CHANGED_LABEL, "groupId": (as_uuid, False, KEEP)}


def kept(body, stored):
    """PLANTED: fields marked KEEP take the stored value (stored is the item as the API shows it)."""
    return {k: (stored[k] if v is KEEP else v) for k, v in body.items()}


def read_value(reader, value, loc, problems):
    try:
        return reader(value)
    except Invalid as e:
        problems.append({"type": e.type, "loc": loc, "msg": e.message, "input": copy_plain(value),
                         **({"ctx": e.ctx} if e.ctx else {})})


def read_body(fields, body, problems):
    values = {}
    for name, (reader, nullable, default) in fields.items():
        if name in body:
            value = body[name]
            values[name] = None if value is None and nullable else read_value(reader, value, ["body", name], problems)
        elif default is REQUIRED:
            problems.append({"type": "missing", "loc": ["body", name], "msg": "Field required", "input": copy_plain(body)})
        else:
            values[name] = default
    return values


def checked(handler, fields=None):
    """The handler gets a valid path ID and a body that holds every field."""
    def run(*parts):
        *path, body = parts
        problems = []
        path = [read_value(as_uuid, value, ["path", "item_id"], problems) for value in path]
        if fields:
            body = read_body(fields, body, problems)
        if problems:
            raise plain_refusal(422, problems)
        return handler(*path, body)
    return run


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
            ("GET", lists, self.list_lists),
            ("POST", lists, checked(self.create_list, NEW_LIST)),
            ("GET", lists + "/{id}", checked(self.get_list)),
            ("PUT", lists + "/{id}", checked(self.update_list, CHANGED_LIST)),
            ("DELETE", lists + "/{id}", checked(self.delete_list)),
            ("GET", items, self.list_items),
            ("POST", items, checked(self.create_item, ITEM)),
            ("PUT", items, self.update_items),
            ("DELETE", items, self.delete_items),
            ("GET", items + "/{id}", checked(self.get_item)),
            ("PUT", items + "/{id}", checked(self.update_item, ITEM)),
            ("DELETE", items + "/{id}", checked(self.delete_item)),
            ("GET", labels, self.list_labels),
            ("POST", labels, checked(self.create_label, NEW_LABEL)),
            ("GET", labels + "/{id}", checked(self.get_label)),
            ("PUT", labels + "/{id}", checked(self.update_label, LABEL_KEPT)),  # PLANTED (2)
            ("DELETE", labels + "/{id}", checked(self.delete_label)),
            ("GET", tags, self.list_tags),
            ("POST", tags, checked(self.create_tag, NAME)),
            ("GET", tags + "/{id}", checked(self.get_tag)),
            ("PUT", tags + "/{id}", checked(self.update_tag, NAME)),
            ("DELETE", tags + "/{id}", checked(self.delete_tag)),
            ("GET", foods, self.list_foods),
            ("POST", foods, checked(self.create_food, FOOD)),
            ("GET", foods + "/{id}", checked(self.get_food)),
            ("PUT", foods + "/{id}", checked(self.update_food, FOOD_KEPT)),  # PLANTED (1)
            ("DELETE", foods + "/{id}", checked(self.delete_food)),
            ("GET", units, self.list_units),
            ("POST", units, checked(self.create_unit, UNIT)),
            ("GET", units + "/{id}", checked(self.get_unit)),
            ("PUT", units + "/{id}", checked(self.update_unit, UNIT_KEPT)),  # PLANTED (1)
            ("DELETE", units + "/{id}", checked(self.delete_unit)),
        ]

    # -- pages: the newest row first ------------------------------------------------
    def page(self, table, show):
        rows = sorted(self.state[table], key=self.age, reverse=True)
        pages = -(-len(rows) // PER_PAGE)
        # GUESS: a second page was never seen, nor its address in "next"
        return {"page": 1, "per_page": PER_PAGE, "total": len(rows), "total_pages": pages,
                "items": [show(row) for row in rows[:PER_PAGE]], "next": None, "previous": None}

    def age(self, row):
        # GUESS: a list without a creation time (see update_list) comes first, as the database sorts nulls
        return self.hidden["times"][row["id"]][0] is None, self.hidden["born"][row["id"]]

    def list_lists(self, body):
        return self.page("shopping_lists", self.list_head)

    def list_labels(self, body):
        return self.page("multi_purpose_labels", lambda row: self.label_out(row["id"]))

    # GUESS: the next four were never seen; they follow the two above and the answers for a single row
    def list_items(self, body):
        if any(is_broken(r["quantity"]) for r in self.state["shopping_list_items"]):
            raise crash()
        return self.page("shopping_list_items", self.item_out)

    def list_tags(self, body):
        return self.page("tags", self.tag_out)

    def list_foods(self, body):
        return self.page("ingredient_foods", self.food_out)

    def list_units(self, body):
        return self.page("ingredient_units", self.unit_out)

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
        self.hidden["born"] = dict(self.hidden["order"])  # like "order", but a change does not move a row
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
        self.hidden["born"][row["id"]] = self.hidden["next"]
        self.to_end(row)
        self._insert(table, row)
        self.touch_list(row)
        return row

    def touch_list(self, row):
        """A new, changed or removed item stamps its list; a label setting does not."""
        if "quantity" in row and row["shopping_list_id"] in self.hidden["times"]:
            self.hidden["times"][row["shopping_list_id"]][1] = self._now()

    def change(self, row, new):
        """Like the database layer: a row is only written, and stamped, when a value differs."""
        if any(row[k] != v for k, v in new.items()):
            row.update(new)
            self.hidden["times"][row["id"]][1] = self._now()
            self.to_end(row)
            self.touch_list(row)  # GUESS: an item that moves stamps only the list it moves to

    def remove(self, table, **match):
        gone = self._all(table, **match)
        ids = [r["id"] for r in gone]
        self.state[table] = [r for r in self.state[table] if r["id"] not in ids]
        for row in gone:
            self.touch_list(row)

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
        # the text holds the moment of the request in microseconds, so it can never equal a recorded one literally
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
        return {**self.list_head(row), "listItems": [self.item_out(r) for r in sorted(items, key=lambda r: r["position"])]}

    def list_head(self, row):
        """A list without its items."""
        settings = self.stored(self._all("shopping_lists_multi_purpose_labels", shopping_list_id=row["id"]))
        return {
            "name": row["name"], "extras": {}, **self.stamps(row), "groupId": row["group_id"], "userId": row["user_id"],
            "id": row["id"], "householdId": self.hidden["household"], "recipeReferences": [],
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
        # the IDs are random, so no rule can tell in which order the new rows sort: the recordings contradict each other
        self.add("shopping_lists_multi_purpose_labels",
                 {"id": self._new_id(), "shopping_list_id": list_id, "label_id": label_id, "position": position})

    def get_list(self, list_id, body):
        row = self.find("shopping_lists", list_id)
        if self.list_is_broken(list_id):
            raise crash()
        return self.list_out(row)

    def update_list(self, list_id, body):
        row = self.find("shopping_lists", list_id)
        if self.list_is_broken(list_id):
            raise crash()  # GUESS
        # a body without listItems and createdAt removes the items and empties the creation time
        # GUESS: items that the body does hold stay as they are, and so does a creation time
        kept = [item.get("id") for item in body["listItems"] or () if isinstance(item, dict)]
        for item in self._all("shopping_list_items", shopping_list_id=list_id):
            if item["id"] not in kept:
                self.remove("shopping_list_items", id=item["id"])
        self.change(row, {"name": body["name"], "user_id": body["userId"]})
        self.hidden["times"][list_id] = [body["createdAt"], self._now()]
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
        if self._get("shopping_lists", id=body["shoppingListId"]) is None:
            raise plain_refusal(404, "Not Found")
        return {"shopping_list_id": body["shoppingListId"], "position": body["position"], "checked": body["checked"],
                "quantity": body["quantity"], "note": body["note"], "label_id": body["labelId"]}

    def merge_target(self, new, own_id=None):
        """An open item of the same list with the same note takes the quantity over."""
        return None  # PLANTED (3): never merge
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
    def default_color(self):
        """GUESS: a label made without a color has the app's own one, the only kind in the stores written as #rrggbb."""
        colors = [r["color"] for r in self.seed["rows"]["multi_purpose_labels"]]
        return next((c for c in colors if re.fullmatch(r"#[0-9a-fA-F]{6}", c)), "")

    def label_values(self, body):
        return {"name": body["name"], "color": self.default_color() if body["color"] is None else body["color"]}

    def create_label(self, body):
        row = {"id": self._new_id(), **self.label_values(body),
               "group_id": self.hidden["group"]}
        self.check_color(row)
        self.check_unique("multi_purpose_labels", ["name", "group_id"], row)  # GUESS
        self.add("multi_purpose_labels", row)
        # GUESS: the number of labels, not the highest position + 1, once a label was deleted
        for shopping_list in self.stored(self.state["shopping_lists"]):
            settings = self._all("shopping_lists_multi_purpose_labels", shopping_list_id=shopping_list["id"])
            self.add_setting(shopping_list["id"], row["id"], len(settings))
        return self.label_out(row["id"])

    def get_label(self, label_id, body):
        return self.label_out(self.find("multi_purpose_labels", label_id)["id"])

    def update_label(self, label_id, body):
        row = self.find("multi_purpose_labels", label_id)
        body = {**body, "groupId": row["group_id"] if body.get("groupId") is KEEP else body["groupId"]}  # PLANTED (2)
        new = self.label_values(body)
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
        name, plural = body["name"], body["pluralName"]
        return {"name": name, "plural_name": plural, "description": body["description"], "label_id": body["labelId"],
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
        row = self.find("ingredient_foods", food_id)
        body = kept(body, self.food_out(row))  # PLANTED (1)
        new = self.food_values(body)
        self.check_food({**row, **new})
        self.change(row, new)
        return self.food_out(row)

    def delete_food(self, food_id, body):
        answer = self.food_out(self.find_to_delete("ingredient_foods", food_id))
        self.remove("ingredient_foods", id=food_id)
        return answer

    # -- units ---------------------------------------------------------------------------------
    def unit_values(self, body):
        texts = {"name": body["name"], "plural_name": body["pluralName"], "abbreviation": body["abbreviation"],
                 "plural_abbreviation": body["pluralAbbreviation"]}
        return {**texts, **{key + "_normalized": normalize(text) for key, text in texts.items()},
                "description": body["description"], "fraction": body["fraction"], "use_abbreviation": body["useAbbreviation"],
                "standard_quantity": body["standardQuantity"], "standard_unit": body["standardUnit"]}

    def create_unit(self, body):
        row = {"id": self._new_id(), "group_id": self.hidden["group"], **self.unit_values(body)}
        self.check_unique("ingredient_units", ["name", "group_id"], row)
        return Reply(201, self.unit_out(self.add("ingredient_units", row)))

    def get_unit(self, unit_id, body):
        return self.unit_out(self.find("ingredient_units", unit_id))

    def update_unit(self, unit_id, body):
        row = self.find("ingredient_units", unit_id)
        body = kept(body, self.unit_out(row))  # PLANTED (1)
        new = self.unit_values(body)
        self.check_unique("ingredient_units", ["name", "group_id"], {**row, **new})
        self.change(row, new)
        return self.unit_out(row)

    def delete_unit(self, unit_id, body):
        answer = self.unit_out(self.find_to_delete("ingredient_units", unit_id))
        self.remove("ingredient_units", id=unit_id)
        return answer
