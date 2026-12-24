from dupe.plain import copy_plain
from dupe.replica.runtime import Rejected, Replica


def money(n):
    n = round(n, 10)
    return int(n) if n == int(n) else n


def raw(n):
    if n is None:
        return None
    return {"value": str(money(n)), "precision": 20}


def update_numbers(obj, **values):
    for k, v in values.items():
        obj[k] = money(v) if v is not None else None
        if "raw_" + k in obj:
            obj["raw_" + k] = raw(v)


def invalid(message, keep=False, kind="invalid_data"):
    raise Rejected(400, kind, message, keep=keep)


def fully_captured(pc):
    return pc["captured_amount"] is not None and pc["captured_amount"] == pc["amount"]


def refresh_collection(pc):
    pc["status"] = "completed" if fully_captured(pc) else "authorized"


def check_items(items, valid, obj, key):
    missing = [i["id"] for i in items if i["id"] not in valid]
    if missing:
        invalid(f"Items with ids {', '.join(missing)} does not exist in {obj} with id {key}.")


class Dupe(Replica):
    app_name = "medusa"
    uses_facts = True

    def routes(self):
        return [
            ("GET", "/admin/stock-locations", self.locations),
            ("GET", "/admin/orders", self.list_orders),
            ("GET", "/admin/orders/{order}", self.get_order),
            ("GET", "/admin/orders/{order}/preview", self.preview),
            ("GET", "/admin/payments/{payment}", self.get_payment),
            ("GET", "/admin/returns", self.list_returns),
            ("GET", "/admin/returns/{return}", self.get_return),
            ("POST", "/admin/payments/{payment}/capture", self.capture),
            ("POST", "/admin/payments/{payment}/refund", self.refund),
            ("POST", "/admin/orders/{order}/fulfillments", self.fulfill),
            ("POST", "/admin/orders/{order}/cancel", self.cancel),
            ("POST", "/admin/returns", self.create_return),
            ("POST", "/admin/returns/{return}/request-items", self.request_items),
            ("POST", "/admin/returns/{return}/request", self.confirm_request),
            ("POST", "/admin/returns/{return}/receive", self.start_receive),
            ("POST", "/admin/returns/{return}/receive-items", self.receive_items),
            ("POST", "/admin/returns/{return}/dismiss-items", self.dismiss_items),
            ("POST", "/admin/returns/{return}/receive/confirm", self.confirm_receive),
        ]

    def on_reset(self, templates):
        self.hidden = dict(orders={}, returns={}, payments={}, ordering=0)
        for order in self.state["order"]:
            oid = order["id"]
            base = self.original(oid)
            self.hidden["orders"][oid] = dict(
                items={x["item_id"]: copy_plain(x) for x in self._all("order_item", order_id=oid)},
                collections=[pc["id"] for pc in base["payment_collections"]],
                fulfillments=[], transactions=[], credits=[], change=None, actions=[],
                details={}, shipping={}, summary_id=self._new_id("ordsum"),
                updated_at=base["updated_at"])
            for pc in base["payment_collections"]:
                for p in pc["payments"]:
                    self.hidden["payments"][p["id"]] = oid

    def original(self, oid, preview=False):
        path = "/admin/orders/" + oid + ("/preview" if preview else "")
        return self.seed["reads"][path]["order"]

    def data(self, oid):
        return self.hidden["orders"][oid]

    def require(self, table, key, alternate=False):
        row = self._get(table, id=key)
        if row is None:
            name = table.capitalize()
            msg = f"{name} with id: {key} was not found" if alternate else f"{name} id not found: {key}"
            raise Rejected(404, "not_found", msg)
        return row

    def open_order(self, oid):
        row = self.require("order", oid)
        if row["status"] == "canceled":
            invalid(f"Order with id {oid} has been canceled.")
        return row

    def check_free(self, oid, keep=False):
        if self.data(oid)["change"]:
            invalid(f"Order ({oid}) already has an existing active order change", keep)

    def return_context(self, rid, active=True):
        ret = self.require("return", rid)
        oid = ret["order_id"]
        self.open_order(oid)
        change = self.data(oid)["change"]
        if active and (not change or change["return_id"] != rid):
            invalid("An active Order Change is required to proceed")
        return ret, oid

    def stamp(self):
        return dict(created_at=self._now(), updated_at=self._now(), deleted_at=None)

    def admin(self):
        return self.seed["facts"]["admin_user_id"]

    def prices(self, iid):
        return self._get("order_line_item", id=iid)["unit_price"]

    def version_rows(self, oid, items, commit=True):
        # A failed inventory update can leave the next version's rows visible.
        # Rebuild them from the version to which the order actually points.
        data = self.data(oid)
        order = self.require("order", oid)
        for iid, row in items.items():
            row["unit_price"] = self.prices(iid)
            self._get("order_item", item_id=iid, order_id=oid).update(row)
        if not commit:
            return
        order["version"] += 1
        for line in data["credits"]:
            line.update(id=self._new_id("ordcl"), version=order["version"])
        data.update(items=items, updated_at=self._now(), summary_id=self._new_id("ordsum"),
                    details={iid: self._new_id("orditem") for iid in items},
                    shipping={s["id"]: self._new_id("ordspmv") for s in self.original(oid)["shipping_methods"]})

    def get_payment(self, pid, body):
        payment = self._get("payment", id=pid)
        if payment is None:
            return {}
        out = copy_plain(self.seed["reads"]["/admin/payments/" + pid]["payment"])
        out["captured_at"] = payment["captured_at"]
        out["captures"] = [dict(id=c["id"], amount=c["amount"]) for c in self._all("capture", payment_id=pid)]
        out["refunds"] = [dict(id=r["id"], amount=r["amount"], payment_id=pid,
                               refund_reason_id=None, refund_reason=None, note=None)
                          for r in self._all("refund", payment_id=pid)]
        return {"payment": out}

    def transaction(self, oid, payment, amount, refund=False):
        table, prefix = ("refund", "ref") if refund else ("capture", "capt")
        row = dict(id=self._new_id(prefix), payment_id=payment["id"], amount=amount)
        if refund:
            row["status"] = "succeeded"
        self._insert(table, row)
        pc = self.require("payment_collection", payment["payment_collection_id"])
        field = "refunded_amount" if refund else "captured_amount"
        pc[field] = money((pc[field] or 0) + amount)
        signed = -amount if refund else amount
        self.data(oid)["transactions"].append(dict(
            id=self._new_id("ordtrx"), version=self.require("order", oid)["version"],
            currency_code=self.original(oid)["payment_collections"][0]["currency_code"],
            reference=table, reference_id=row["id"], order_id=oid,
            return_id=None, exchange_id=None, exchange=None, claim_id=None, claim=None,
            amount=signed, raw_amount=raw(signed), **{"return": None}, **self.stamp()))

    def capture(self, pid, body):
        if "amount" in body and type(body["amount"]) not in (int, float):
            invalid(f"Invalid request: Expected type: 'number' for field 'amount', got: '{body['amount']}'")
        p = self.require("payment", pid, True)
        if p["canceled_at"]:
            invalid(f"The payment: {pid} has been canceled.")
        pc = self.require("payment_collection", p["payment_collection_id"])
        if not p["captured_at"]:
            amount = body.get("amount", p["amount"])
            captured = sum(c["amount"] for c in self._all("capture", payment_id=pid))
            total = money(captured + amount)
            if total > p["amount"]:
                invalid("You cannot capture more than the authorized amount substracted by what is already captured.")
            self.transaction(self.hidden["payments"][pid], p, amount)
            if total == p["amount"]:
                p["captured_at"] = self._now()
        refresh_collection(pc)
        return self.get_payment(pid, body)

    def credit(self, oid, cid, amount):
        version = self.require("order", oid)["version"]
        self.data(oid)["credits"].append(dict(
            id=self._new_id("ordcl"), version=version, reference="payment_collection",
            reference_id=cid, metadata={"created_in_version": version}, order_id=oid,
            amount=amount, raw_amount=raw(amount), **self.stamp()))

    def credit_lines_view(self, data):
        lines = copy_plain(data["credits"])
        for line in lines:
            amount = line["amount"]
            line.update(subtotal=amount, total=amount, raw_subtotal=raw(amount), raw_total=raw(amount))
        return lines

    def refund(self, pid, body):
        p = self.require("payment", pid)
        pc = self.require("payment_collection", p["payment_collection_id"])
        left = money((pc["captured_amount"] or 0) - (pc["refunded_amount"] or 0))
        amount = body.get("amount", left)
        if amount > left:
            invalid("You are not allowed to refund more than the captured amount")
        oid = self.hidden["payments"][pid]
        self.check_free(oid)
        self.version_rows(oid, copy_plain(self.data(oid)["items"]))
        self.transaction(oid, p, amount, True)
        refresh_collection(pc)
        # GUESS: manual refunds use a credit for the refunded amount.
        self.credit(oid, pc["id"], amount)
        self.hidden["ordering"] += 1
        return self.get_payment(pid, body)

    def level(self, res):
        return self._get("inventory_level", inventory_item_id=res["inventory_item_id"],
                         location_id=res["location_id"])

    def cancel(self, oid, body):
        order = self.open_order(oid)
        data = self.data(oid)
        if data["fulfillments"]:
            invalid("All fulfillments must be canceled before canceling an order", kind="not_allowed")
        for cid in data["collections"]:
            for p in self._all("payment", payment_collection_id=cid):
                if not self._get("capture", payment_id=p["id"]):
                    p["canceled_at"] = self._now()
                elif data["change"]:
                    pc = self.require("payment_collection", cid)
                    left = money(pc["captured_amount"] - pc["refunded_amount"])
                    if left > 0:
                        # The provider refund survives rollback of the order transaction.
                        self.transaction(oid, p, left, True)
                        data["transactions"].pop()
        self.check_free(oid, True)
        for iid in data["items"]:
            for res in self._all("reservation_item", line_item_id=iid):
                self.level(res)["reserved_quantity"] -= res["quantity"]
        self.version_rows(oid, copy_plain(data["items"]))
        order.update(status="canceled", canceled_at=self._now())
        credit_amount = 0
        for cid in data["collections"]:
            pc = self.require("payment_collection", cid)
            if pc["status"] == "canceled":
                continue
            amount = money((pc["captured_amount"] or 0) - (pc["refunded_amount"] or 0))
            if amount:
                self.transaction(oid, self._get("payment", payment_collection_id=cid), amount, True)
                data["transactions"][-1].update(reference_id=self._get("payment", payment_collection_id=cid)["id"],
                                                version=order["version"] - 1)
            credit_amount += amount
            pc["status"] = "canceled"
        self.credit(oid, data["collections"][0], money(credit_amount))
        self.hidden["ordering"] += 1
        return {"order": self.order_view(oid, "post")}

    def fulfill(self, oid, body):
        items = body.get("items", [])
        if not items:
            invalid("Invalid request: Value for field 'items' too small, expected at least: '1'")
        self.open_order(oid)
        data = self.data(oid)
        rows = copy_plain(data["items"])
        check_items(items, rows, "order", oid)
        names = {x["id"]: x for x in self.original(oid)["items"]}
        requests = {i["id"]: i["quantity"] for i in items}
        reservations = {iid: self._get("reservation_item", line_item_id=iid) for iid in requests}
        loc = next((r["location_id"] for r in reservations.values() if r),
                   self.seed["reads"]["/admin/stock-locations"]["stock_locations"][0]["id"])
        f = dict(id=self._new_id("ful"), location_id=loc, shipped_at=None, delivered_at=None,
                 canceled_at=self._now())
        self._insert("fulfillment", f)
        for iid, qty in requests.items():
            res = reservations[iid]
            if not res or rows[iid]["fulfilled_quantity"] >= rows[iid]["quantity"]:
                name = names[iid]
                invalid(f"No stock reservation found for item {iid} - {name['title']} ({name['variant_title']})", True)
            if qty > res["quantity"]:
                invalid(f"Quantity to fulfill exceeds the reserved quantity for the item: {iid}", True)
            rows[iid]["fulfilled_quantity"] += qty
        # GUESS: inventory and order checks can report competing errors.
        # Use the result of the previous inventory check as a tie-breaker.
        retry = self.hidden.pop("stock_failed", False)
        for iid, qty in requests.items():
            res = reservations[iid]
            level = self.level(res)
            # A partial fulfillment updates the reservation, a full one soft-deletes it.
            available = level["stocked_quantity"] - level["reserved_quantity"]
            if qty < res["quantity"] and available < qty and (not data["change"] or retry):
                self.hidden["stock_failed"] = True
                if not data["change"]:
                    self.hidden["ordering"] += len(requests)
                    self.version_rows(oid, rows, False)
                invalid(f"Not enough stock available for item {res['inventory_item_id']} at location {loc}",
                        True, "not_allowed")
        self.check_free(oid, True)
        self.hidden["ordering"] += len(requests)
        for iid, qty in requests.items():
            res = reservations[iid]
            level = self.level(res)
            level["stocked_quantity"] -= qty
            level["reserved_quantity"] -= qty
            if res["quantity"] > qty:
                res["quantity"] -= qty
        f["canceled_at"] = None
        data["fulfillments"].append(dict(id=f["id"], packed_at=self._now(), shipped_at=None,
                                         delivered_at=None, canceled_at=None))
        self.version_rows(oid, rows)
        return {"order": self.order_view(oid, "post")}

    def collections_view(self, oid):
        data = self.data(oid)
        pcs = copy_plain(self.original(oid)["payment_collections"])
        for cid in data["collections"]:
            row = self.require("payment_collection", cid)
            out = next((p for p in pcs if p["id"] == cid), None)
            if out is None:
                out = dict(id=cid, currency_code=pcs[0]["currency_code"], completed_at=None,
                           metadata=None, payments=[], raw_amount=None, raw_authorized_amount=None,
                           raw_captured_amount=None, raw_refunded_amount=None, **self.stamp())
                pcs.append(out)
            if any(out.get(k) != v for k, v in row.items()):
                out["updated_at"] = self._now()
            out["status"] = row["status"]
            update_numbers(out, **{k: v for k, v in row.items() if k.endswith("amount")})
            if fully_captured(row):
                out["completed_at"] = self._now()
            for p in out["payments"]:
                pid = p["id"]
                p.update(self.require("payment", pid))
                if p["captured_at"] or p["canceled_at"]:
                    p["updated_at"] = self._now()
                for table in ("capture", "refund"):
                    details = []
                    for tx in self._all(table, payment_id=pid):
                        obj = dict(tx, created_by=self.admin(), metadata=None,
                                   raw_amount=raw(tx["amount"]), **self.stamp())
                        if table == "refund":
                            obj.update(idempotency_key=None, refund_reason_id=None, refund_reason=None, note=None)
                        details.append(obj)
                    p[table + "s"] = details
        return pcs

    def payment_status(self, pcs):
        # GUESS: derive the public label from the remaining active collection.
        pc = pcs[-1]
        if pc["refunded_amount"]:
            return "refunded" if pc["refunded_amount"] == pc["captured_amount"] else "partially_refunded"
        if pc["status"] == "canceled":
            return "canceled"
        if pc["captured_amount"]:
            return "captured" if fully_captured(pc) else "partially_captured"
        return pc["status"]

    def detail(self, oid, item, row):
        data = self.data(oid)
        d = copy_plain(item["detail"])
        if data["details"]:
            d.update(id=data["details"][item["id"]], version=self.require("order", oid)["version"],
                     created_at=data["updated_at"], updated_at=data["updated_at"])
        update_numbers(d, **{k: v for k, v in row.items() if k == "unit_price" or k.endswith("quantity")})
        return d

    def item_amounts(self, item, row):
        price = item["unit_price"]
        totals = {key + "_total": row[key + "_quantity"] * price
                  for key in ("fulfilled", "return_requested", "return_received", "return_dismissed")}
        totals["write_off_total"] = row["written_off_quantity"] * price
        value = money(item["unit_price"] * row["quantity"] - totals["return_received_total"] - totals["write_off_total"])
        remaining = money(value - totals["return_requested_total"])
        update_numbers(item, **totals, subtotal=value, total=value, original_total=value,
                       original_subtotal=value, refundable_total=remaining,
                       refundable_total_per_unit=price if remaining else 0)

    def totals(self, oid, out, pending=False):
        data = self.data(oid)
        credits = sum(c["amount"] for c in data["credits"])
        totals = {key: money(sum(i[key] for i in out["items"])) for key in
                  ("fulfilled_total", "return_requested_total", "return_received_total", "return_dismissed_total", "write_off_total")}
        update_numbers(out, **{k: v for k, v in totals.items() if k in out})
        original = self.original(oid)
        for key in ("item_total", "item_subtotal", "original_item_total", "original_item_subtotal",
                    "subtotal", "original_subtotal", "original_total", "total"):
            update_numbers(out, **{key: original[key] - totals["return_received_total"] - totals["write_off_total"]})
        update_numbers(out, total=out["total"] - credits, credit_line_total=credits, credit_line_subtotal=credits)
        paid = sum(t["amount"] for t in data["transactions"] if t["amount"] > 0)
        refunded = -sum(t["amount"] for t in data["transactions"] if t["amount"] < 0)
        net = money(paid - refunded)
        due = out["total"] - net
        if not pending:
            due -= totals["return_requested_total"]
        # A preview carries existing credits forward into the pending version.
        version = data["change"]["version"] if pending else out["version"]
        new_credit = sum(c["amount"] for c in data["credits"]
                         if c["metadata"]["created_in_version"] == version)
        update_numbers(out["summary"], paid_total=paid, refunded_total=refunded, transaction_total=net,
                       original_order_total=original["summary"]["original_order_total"] - credits + new_credit,
                       credit_line_total=new_credit, accounting_total=out["total"],
                       current_order_total=out["total"], pending_difference=due)

    def nested_order(self, out, data):
        # The order attached to a pending change uses the database relations
        # before the actions have been applied, with the detail on the outside.
        nested = {k: copy_plain(out[k]) for k in ("id", "version", "email", "transactions")}
        nested["credit_lines"] = copy_plain(data["credits"])
        nested["summary"] = [dict(id=data["summary_id"], totals=copy_plain(out["summary"]))]
        nested["items"] = []
        for item in out["items"]:
            line = {k: v for k, v in item.items() if not k.endswith("_total") and not k.endswith("subtotal")
                    and k not in ("detail", "quantity", "raw_quantity", "line_item_metadata", "total",
                                  "refundable_total_per_unit", "raw_refundable_total_per_unit", "actions")}
            line["metadata"] = item["line_item_metadata"]
            nested["items"].append(dict(item["detail"], item=line))
        nested["shipping_methods"] = []
        for sm in out["shipping_methods"]:
            method = {k: v for k, v in sm.items() if not k.endswith("total") and k not in ("detail", "order_id")}
            nested["shipping_methods"].append(dict(sm["detail"], shipping_method=method,
                                                   **{"return": None, "exchange": None, "claim": None}))
        return nested

    def order_view(self, oid, mode="get"):
        preview = mode in ("preview", "change")
        order = self.require("order", oid, preview)
        data = self.data(oid)
        out = copy_plain(self.original(oid, preview))
        out["version"] = order["version"]
        out["credit_lines"] = self.credit_lines_view(data)
        for i in out["items"]:
            row = data["items"][i["id"]]
            i["detail"] = self.detail(oid, i, row)
            if data["details"]:
                self.item_amounts(i, row)
        for sm in out["shipping_methods"]:
            if data["shipping"]:
                sm["detail"].update(id=data["shipping"][sm["id"]], version=order["version"])
        self.totals(oid, out)
        if not preview:
            out.update(status=order["status"], updated_at=data["updated_at"],
                       payment_collections=self.collections_view(oid))
            if mode == "post":
                for k in ("fulfillments", "payment_status", "fulfillment_status"):
                    out.pop(k, None)
            else:
                out["fulfillments"] = copy_plain(data["fulfillments"])
                out["payment_status"] = self.payment_status(out["payment_collections"])
                if data["fulfillments"]:
                    full = all(i["quantity"] == i["fulfilled_quantity"] for i in data["items"].values())
                    out["fulfillment_status"] = "fulfilled" if full else "partially_fulfilled"
            return out
        out["transactions"] = copy_plain(data["transactions"])
        if data["change"]:
            out["order_change"] = copy_plain(data["change"])
            if mode == "preview":
                out["order_change"]["order"] = self.nested_order(out, data)
                self.apply_preview(oid, out)
        if mode == "change":
            full = next(x for x in self.seed["rows"]["order"] if x["id"] == oid)
            out.update({k: v for k, v in full.items() if k not in ("version", "created_at", "updated_at")})
            out.update(created_at=self.original(oid)["created_at"], updated_at=data["updated_at"],
                       shipping_address={"id": full["shipping_address_id"]},
                       billing_address={"id": full["billing_address_id"]})
            del out["summary"], out["transactions"]
        return out

    def get_order(self, oid, body):
        return {"order": self.order_view(oid)}

    def preview(self, oid, body):
        return {"order": self.order_view(oid, "preview")}

    def list_orders(self, body):
        out = copy_plain(self.seed["reads"]["/admin/orders"])
        for order in out["orders"]:
            view = self.order_view(order["id"])
            order.update({k: view[k] for k in order if k in view})
        return out

    def locations(self, body):
        return copy_plain(self.seed["reads"]["/admin/stock-locations"])

    def return_view(self, rid):
        ret = self.require("return", rid)
        oid = ret["order_id"]
        out = dict(self.hidden["returns"][rid], **ret, items=[])
        by_id = {i["id"]: i for i in self.original(oid)["items"]}
        # GUESS: the response follows order line order, independently of row IDs.
        line_order = {iid: pos for pos, iid in enumerate(by_id)}
        rows = self._all("return_item", return_id=rid)
        for row in sorted(rows, key=lambda r: line_order[r["item_id"]]):
            iid = row["item_id"]
            out["items"].append(dict(row, note=None, metadata={}, reason_id=None, reason=None,
                item={"id": iid}, detail=self.detail(oid, by_id[iid], self.data(oid)["items"][iid]),
                raw_quantity=raw(row["quantity"]), raw_received_quantity=raw(row["received_quantity"]),
                raw_damaged_quantity=raw(row["damaged_quantity"]), **self.stamp()))
        return out

    def get_return(self, rid, body):
        return {"return": self.return_view(rid)}

    def list_returns(self, body):
        out = copy_plain(self.seed["reads"]["/admin/returns"])
        out["returns"] = [self.return_view(rid) for rid in self.hidden["returns"]][:out["limit"]]
        for ret in out["returns"]:
            del ret["items"]
        out["count"] = len(self.state["return"])
        return out

    def start_change(self, oid, rid, change_type):
        self.check_free(oid)
        self.data(oid)["change"] = dict(
            id=self._new_id("ordch"), return_id=rid, claim_id=None, exchange_id=None,
            version=self.require("order", oid)["version"] + 1, change_type=change_type,
            description=None, status="pending", internal_note=None, requested_by=None, requested_at=None,
            carry_over_promotions=None, no_notification=None, order_id=oid, order={"id": oid})
        return {"order": self.order_view(oid, "change"), "return": self.return_view(rid)}

    def create_return(self, body):
        oid = body["order_id"]
        order = self.open_order(oid)
        self.hidden["display_id"] = self.hidden.get("display_id", 0) + 1
        self.check_free(oid, True)
        rid = self._new_id("return")
        self._insert("return", dict(id=rid, order_id=oid, status="open", refund_amount=None,
                                    location_id=body.get("location_id")))
        self.hidden["returns"][rid] = dict(display_id=self.hidden["display_id"], order_version=order["version"],
            metadata=None, no_notification=None, created_by=self.admin(), created_at=self._now(),
            updated_at=self._now(), canceled_at=None, requested_at=None, received_at=None)
        return self.start_change(oid, rid, "return_request")

    def start_receive(self, rid, body):
        ret, oid = self.return_context(rid, False)
        return self.start_change(oid, rid, "return_receive")

    def request_items(self, rid, body):
        return self.add_actions(rid, body["items"], "RETURN_ITEM")

    def receive_items(self, rid, body):
        return self.add_actions(rid, body["items"], "RECEIVE_RETURN_ITEM")

    def dismiss_items(self, rid, body):
        return self.add_actions(rid, body["items"], "RECEIVE_DAMAGED_RETURN_ITEM")

    def add_actions(self, rid, items, action):
        ret, oid = self.return_context(rid)
        data = self.data(oid)
        change = data["change"]
        request = action == "RETURN_ITEM"
        if request:
            check_items(items, data["items"], "order", oid)
        else:
            check_items(items, {i["item_id"] for i in self._all("return_item", return_id=rid)}, "Return", rid)
        # GUESS: the action sequence is allocated before validating quantities.
        self.hidden["ordering"] += len(items)
        staged = []
        rows = self.projected_items(oid)
        for pos, i in enumerate(items):
            iid, qty = i["id"], i["quantity"]
            row = rows[iid]
            if request:
                if qty > row["fulfilled_quantity"] - row["return_requested_quantity"] - row["return_received_quantity"]:
                    invalid(f"Cannot request to return more items than what was fulfilled for item {iid}.", True)
            elif qty > row["return_requested_quantity"]:
                invalid(f"Cannot receive more items than what was requested to be returned for item {iid}.", True)
            # GUESS: receiving and dismissing share the request action format.
            amount = money(qty * self.prices(iid))
            staged.append(dict(
                id=self._new_id("ordchact"), order_id=oid, return_id=rid, claim_id=None, exchange_id=None,
                ordering=self.hidden["ordering"] - len(items) + pos + 1, version=change["version"], reference="return",
                reference_id=rid, action=action, details=dict(quantity=qty, reference_id=iid),
                internal_note=None, applied=False, order_change_id=change["id"],
                raw_amount=raw(amount), amount=amount, **self.stamp()))
        data["actions"].extend(staged)
        return {"order_preview": self.order_view(oid, "preview"), "return": self.return_view(rid)}

    def projected_items(self, oid):
        data = self.data(oid)
        rows = copy_plain(data["items"])
        for a in data["actions"]:
            info = a["details"]
            qty = info["quantity"]
            row = rows[info["reference_id"]]
            if a["action"] == "RETURN_ITEM":
                row["return_requested_quantity"] += qty
            else:
                row["return_requested_quantity"] -= qty
                key = "return_received_quantity" if a["action"] == "RECEIVE_RETURN_ITEM" else "return_dismissed_quantity"
                row[key] += qty
                if key == "return_dismissed_quantity":
                    row["written_off_quantity"] += qty
        return rows

    def apply_preview(self, oid, out):
        data = self.data(oid)
        rows = self.projected_items(oid)
        for item in out["items"]:
            iid = item["id"]
            actions = [a for a in data["actions"] if a["details"]["reference_id"] == iid]
            if actions:
                item["actions"] = copy_plain(actions)
                item["detail"] = self.detail(oid, item, rows[iid])
                self.item_amounts(item, rows[iid])
        self.totals(oid, out, True)

    def reconcile(self, oid):
        data = self.data(oid)
        amount = self.order_view(oid, "preview")["summary"]["pending_difference"]
        for cid in data["collections"]:
            pc = self.require("payment_collection", cid)
            if pc["status"] == "not_paid":
                pc["amount"] = money(max(0, amount))
                return
            if pc["status"] == "authorized":
                pc["status"] = "partially_captured" if pc["captured_amount"] else "canceled"
                for p in self._all("payment", payment_collection_id=cid):
                    p["canceled_at"] = self._now()
                # Replacing an authorization creates a fresh collection for the balance.
                break
        if amount > 0:
            cid = self._new_id("pay_col")
            self._insert("payment_collection", dict(id=cid, status="not_paid", amount=amount,
                         authorized_amount=None, captured_amount=None, refunded_amount=None))
            data["collections"].append(cid)

    def confirm_request(self, rid, body):
        return self.confirm(rid, True)

    def confirm_receive(self, rid, body):
        return self.confirm(rid, False)

    def confirm(self, rid, request):
        ret, oid = self.return_context(rid)
        data = self.data(oid)
        actions = data["actions"]
        if request and not actions:
            invalid("Order return request should have at least 1 item")
        info = self.hidden["returns"][rid]
        if request:
            preview = self.order_view(oid, "preview")
            ret["status"] = "requested"
            info["requested_at"] = self._now()
            # GUESS: return rows are allocated from the newest request action first.
            quantities = {}
            for a in reversed(actions):
                if a["action"] == "RETURN_ITEM":
                    d = a["details"]
                    iid = d["reference_id"]
                    quantities[iid] = quantities.get(iid, 0) + d["quantity"]
            for iid, qty in quantities.items():
                self._insert("return_item", dict(id=self._new_id("retitem"), return_id=rid,
                    item_id=iid, quantity=qty, received_quantity=0, damaged_quantity=0))
        else:
            for a in actions:
                if a["action"] == "RETURN_ITEM":
                    continue
                d = a["details"]
                iid, qty = d["reference_id"], d["quantity"]
                row = self._get("return_item", return_id=rid, item_id=iid)
                if a["action"] == "RECEIVE_RETURN_ITEM":
                    row["received_quantity"] += qty
                    res = self._get("reservation_item", line_item_id=iid)
                    if res:
                        level = self._get("inventory_level", inventory_item_id=res["inventory_item_id"],
                                          location_id=ret["location_id"])
                        if level:
                            level["stocked_quantity"] += qty
                else:
                    # GUESS: dismissed items count as damaged, without restocking.
                    row["damaged_quantity"] += qty
            complete = all(i["quantity"] == i["received_quantity"] + i["damaged_quantity"]
                           for i in self._all("return_item", return_id=rid))
            ret["status"] = "received" if complete else "partially_received"
            if complete:
                info["received_at"] = self._now()
        info["updated_at"] = self._now()
        if actions:
            self.version_rows(oid, self.projected_items(oid))
        data.update(change=None, actions=[])
        self.hidden["stock_failed"] = False
        self.reconcile(oid)
        if not request:
            preview = self.order_view(oid, "preview")
        return {"order_preview": preview, "return": self.return_view(rid)}
