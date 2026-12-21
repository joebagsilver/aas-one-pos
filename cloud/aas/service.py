"""The POS actions. Each function is a port of the same-named part of backend/Code.gs."""
import base64
import hashlib
import hmac
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import auth, db
from .auth import Denied
from .rules import (Invalid, check_food, check_payment, check_work, js_round, js_stringify, menu_id,
                    menu_text, money, parse_ms, safe_int, valid_order, validate_menu)

KINDS = ("service", "food", "chemical", "washCompletion")
LEDGERS = {"washCompletion": "Wash Completions", "service": "Auto Spa Sales", "food": "F&B Sales",
           "chemical": "Chemical Mixing & Releases", "void": "Voids"}
ID_RE = re.compile(r"[a-zA-Z0-9_-]{10,100}")
TICKET_RE = re.compile(r"[a-zA-Z0-9_-]{10,80}")
DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
PROOF_LIMIT = 10 * 1024 * 1024
MANILA = timezone(timedelta(hours=8))  # no daylight saving


class AppError(Exception):
    """Shown to the cashier as {ok:false, error}."""


def manila_day(iso: str) -> str:
    ms = parse_ms(iso)
    return datetime.fromtimestamp(ms / 1000, MANILA).strftime("%Y-%m-%d") if ms is not None else ""


def iso_now() -> str:
    return db.now_iso()


# ---------------- Menu ----------------

_menus: dict[int, dict] = {}


def version_menu(conn, version):
    if not safe_int(version) or version < 1:
        return None
    version = int(version)
    if version not in _menus:
        row = conn.execute("SELECT menu_json FROM menu_versions WHERE version=?", (version,)).fetchone()
        if not row:
            return None
        _menus[version] = json.loads(row["menu_json"])
    return _menus[version]


def latest_version(conn) -> int:
    row = conn.execute("SELECT MAX(version) v FROM menu_versions").fetchone()
    return row["v"] or 0


def latest_menu(conn):
    menu = version_menu(conn, latest_version(conn))
    if not menu:
        raise AppError("The menu is not set up on the server yet.")
    return menu


def public_menu(menu):
    active = {r["id"] for r in menu["services"] if r["active"]}
    services = []
    for r in menu["services"]:
        if not r["active"]:
            continue
        row = {k: r[k] for k in ("id", "name", "category", "prices", "starts", "min", "max", "sort", "desc",
                                 "group", "regularPrice", "incentiveRate", "usesShampoo") if k in r}
        row["active"] = True
        row["includes"] = [i for i in r["includes"] if i in active]
        services.append(row)
    return {"version": menu["version"], "updatedAt": menu["updatedAt"], "vehicleClasses": menu["vehicleClasses"],
            "services": services, "vehicleModels": menu.get("vehicleModels", {}),
            "food": [{"id": f["id"], "name": f["name"], "price": f["price"], "active": f["active"]}
                     for f in menu["food"] if f["active"]],
            "chemicals": [], "staff": [], "publicView": True}


def insert_menu(conn, menu):
    conn.execute("INSERT INTO menu_versions(version,menu_json,created_at) VALUES(?,?,?)",
                 (menu["version"], js_stringify(menu), menu["updatedAt"]))
    db.outbox(conn, "menu", str(menu["version"]))


def save_menu(conn, proposed, version):
    old = latest_menu(conn)
    if old["version"] != version:
        raise AppError("The menu changed while you were editing. Reopen it and reapply your changes.")
    if not isinstance(proposed, dict):
        raise AppError("Invalid menu: vehicle classes")
    try:
        data = validate_menu({**proposed, "publicView": False})
    except Invalid as e:
        raise AppError(str(e))
    if any(not any(n["id"] == r["id"] for n in data["services"]) for r in old["services"]):
        raise AppError("Services cannot be deleted. Set active to false.")
    previous = {r["id"]: r for r in old["food"]}
    counted_at = iso_now()
    food = []
    for row in data["food"]:
        prev = previous.get(row["id"])
        fields = {k: v for k, v in row.items() if k not in ("stockReset", "stockCountedAt")}
        fields["stockCountedAt"] = (counted_at if row.get("stockReset") is True or not prev
                                    or prev.get("stock") != row.get("stock") else prev.get("stockCountedAt"))
        if fields["stockCountedAt"] is None:
            del fields["stockCountedAt"]
        food.append(fields)
    nxt = {"vehicleClasses": data["vehicleClasses"], "services": data["services"], "food": food,
           "chemicals": data["chemicals"], "staff": data["staff"], "version": version + 1,
           "updatedAt": iso_now()}
    if "vehicleModels" in data or "vehicleModels" in old:
        nxt["vehicleModels"] = data.get("vehicleModels", old.get("vehicleModels", {}))
    if len(js_stringify(nxt)) > 45000:  # one Google Sheet cell in the mirror
        raise AppError("Menu exceeds the single-version storage limit.")
    log = []
    for key in ("vehicleClasses", "vehicleModels", "services", "food", "chemicals", "staff"):
        index = (lambda v: v) if key in ("vehicleClasses", "vehicleModels") else (lambda v: {r["id"]: r for r in v})
        before, after = index(old.get(key, {})), index(nxt.get(key, {}))
        for i in dict.fromkeys([*before.keys(), *after.keys()]):
            b, a = js_stringify(before.get(i)), js_stringify(after.get(i))
            if b != a:
                log.append((nxt["updatedAt"], nxt["version"], key + "/" + i, b, a))
    if not log:
        return old
    insert_menu(conn, nxt)
    for row in log:
        cur = conn.execute("INSERT INTO menu_changes(at,version,item,old_value,new_value) VALUES(?,?,?,?,?)", row)
        db.outbox(conn, "menuChange", str(cur.lastrowid))
    return nxt


# ---------------- Ledger events ----------------

def ledger_row(conn, kind, event_id):
    return conn.execute("SELECT * FROM events WHERE client_uuid=? AND kind=?", (event_id, kind)).fetchone()


def vehicle_model_key(model):
    if not isinstance(model, str):
        return None
    return "".join(ch for ch in model.lower() if ch in "abcdefghijklmnopqrstuvwxyz0123456789")


VEHICLE_CLASSES = {vehicle_model_key(name): kind for name, kind in
                   json.loads(Path(__file__).with_name("vehicle_catalog.json").read_text()).items()}
# Former or alternate market names that are the same vehicle as a catalog entry (not shown in the dropdown).
VEHICLE_ALIASES = {vehicle_model_key("Ora Good Cat"): vehicle_model_key("Ora 03")}

def check_receipt(conn, receipt):
    menu = version_menu(conn, receipt.get("menuVersion"))
    if not menu:
        return {"ok": False, "reason": "Menu version unavailable"}
    key = vehicle_model_key(receipt.get("model"))
    key = VEHICLE_ALIASES.get(key, key) if key not in VEHICLE_CLASSES else key
    overrides = {vehicle_model_key(name): kind for name, kind in menu.get("vehicleModels", {}).items()}
    expected = overrides.get(key, VEHICLE_CLASSES.get(key))
    supplied = receipt.get("vehicleType")
    if (expected is not None and supplied != expected) or (expected is None and ("vehicleModels" in menu or db.get_setting(conn, "password_only", "0") == "1")):
        return {"ok": False, "reason": "Vehicle model is unlisted or does not match the pricing class"}
    result = valid_order(menu, expected or supplied, receipt.get("items"), receipt.get("ticketId"),
                         lambda v, tid, veh, line: auth.equal_text(line.get("approval"),
                                                                   auth.approval(conn, v, tid, veh, line)))
    total = receipt.get("total")
    if result["ok"] and (not money(total) or abs(total - result["total"]) > 0.000001):
        return {"ok": False, "reason": "Receipt total differs from validated items"}
    return result


def record_event(conn, event, actor, device_id):
    if (not isinstance(event, dict) or event.get("kind") not in KINDS or not isinstance(event.get("id"), str)
            or not ID_RE.fullmatch(event["id"]) or not isinstance(event.get("payload"), dict)
            or parse_ms(event["payload"].get("createdAt")) is None):
        return {"accepted": False, "error": "Invalid event"}
    kind, data = event["kind"], event["payload"]
    if data.get("id") != event["id"]:
        return {"accepted": False, "error": "Event ID differs from record ID"}
    raw = js_stringify(data)
    if len(raw) > 40000:
        return {"accepted": False, "error": "Record too large"}
    digest = auth.digest_text(raw)
    prior = conn.execute("SELECT kind,status,payload_digest,payload_json FROM events WHERE client_uuid=?",
                         (event["id"],)).fetchone()
    if prior:
        same = prior["kind"] == kind and (prior["payload_digest"] == digest
                                          or json.loads(prior["payload_json"]) == data)
        return ({"accepted": True, "status": prior["status"]} if same else
                {"accepted": False, "error": "Record ID is already in use with different data"})
    menu = version_menu(conn, data.get("menuVersion"))
    reason = "" if menu else "Menu version unavailable"
    if not reason and kind == "service":
        check = check_receipt(conn, data)
        reason = (check_payment(data) or ("" if check["ok"] else check["reason"])
                  or check_work(menu, data, lambda tid, shares, proof: auth.equal_text(
                      proof, auth.washer_split_proof(conn, tid, shares))))
        if not reason and isinstance(data.get("ticketId"), str) and data["ticketId"]:
            # One service order is paid once. A second, different payment record for the same order (double tap,
            # two devices) is kept but held for review so it is never counted twice; after a void it may be re-rung.
            paid = conn.execute(
                "SELECT e.receipt_no FROM events e WHERE e.kind='service' AND e.status='POSTED' "
                "AND json_extract(e.payload_json,'$.ticketId')=? "
                "AND NOT EXISTS (SELECT 1 FROM voids v WHERE v.sale_uuid=e.client_uuid) LIMIT 1",
                (data["ticketId"],)).fetchone()
            if paid:
                reason = "Duplicate payment: this service order is already paid (" + (paid["receipt_no"] or "receipt") + ")"
    elif not reason and kind == "washCompletion":
        wash = next((r for r in menu["services"] if r["id"] == data.get("washId")), None)
        if not wash or wash["category"] != "wash" or not wash["active"] or not menu_text(data.get("ticketNo")):
            reason = "Invalid completed wash"
    elif not reason and kind == "food":
        reason = check_payment(data) or check_food(menu, data)
    elif not reason:
        chem = next((r for r in menu["chemicals"] if r["id"] == data.get("chemicalId") and r["active"]), None)
        staff = next((r for r in menu["staff"] if r["id"] == data.get("staffId") and r["active"]), None)
        q = data.get("quantity")
        if (not chem or data.get("chemicalName") != chem["name"] or data.get("unit") != chem["unit"] or not staff
                or data.get("staffName") != staff["name"]
                or data.get("operation") not in ("Stock In", "Mix", "Warehouse release") or not money(q) or q == 0):
            reason = "Invalid chemical movement"
    status = "REVIEW: " + reason if reason else "POSTED"
    total = data.get("total")
    conn.execute(
        "INSERT INTO events(client_uuid,kind,received_at,device_time,business_day,device_id,receipt_no,ticket_no,"
        "payment,amount_cents,quantity,menu_version,staff,status,payload_digest,payload_json) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (event["id"], kind, iso_now(), data["createdAt"], manila_day(data["createdAt"]), device_id,
         str(data.get("receiptNo") or data.get("chemicalName") or ""),
         str(data.get("ticketNo") or data.get("operation") or ""),
         str(data.get("payment") or ""),
         js_round(total * 100) if money(total) else None,
         data.get("quantity") if money(data.get("quantity")) else None,
         data["menuVersion"] if safe_int(data.get("menuVersion")) else None,
         str((actor or {}).get("name") or data.get("cashier") or data.get("staffName") or ""),
         status, digest, raw))
    if kind == "food" and status == "POSTED":
        for line in data["items"]:
            conn.execute("INSERT INTO food_lines(client_uuid,item_id,qty,amount_cents,device_time) VALUES(?,?,?,?,?)",
                         (event["id"], line["id"], int(line["qty"]), js_round(line["amount"] * 100),
                          data["createdAt"]))
    db.outbox(conn, kind, event["id"])
    db.audit(conn, "saleSync", status, role=actor["role"], name=actor["name"], device=device_id, target=event["id"])
    return {"accepted": True, "status": status}


def voided(conn, kind, sale_id) -> bool:
    return conn.execute("SELECT 1 FROM voids WHERE id=?", ("void-" + kind + "-" + sale_id,)).fetchone() is not None


def record_void(conn, body):
    sale_id, kind, reason = body.get("saleId"), body.get("kind"), body.get("reason")
    if (kind not in ("service", "food") or not isinstance(sale_id, str) or not ID_RE.fullmatch(sale_id)
            or not menu_text(reason) or len(reason.strip()) < 5):
        raise AppError("Select a sale and enter a reason of at least five characters.")
    original = ledger_row(conn, kind, sale_id)
    if not original:
        raise AppError("Wait for the sale to sync before voiding it.")
    vid = "void-" + kind + "-" + sale_id
    existing = conn.execute("SELECT voided_at FROM voids WHERE id=?", (vid,)).fetchone()
    if existing:
        return {"voidedAt": existing["voided_at"]}
    now = iso_now()
    amount = amount_value(original)
    raw = js_stringify({"saleId": sale_id, "kind": kind, "reason": reason.strip(),
                        "originalReceipt": original["receipt_no"], "amount": amount})
    conn.execute("INSERT INTO voids(id,kind,sale_uuid,reason,voided_at,receipt_no,amount_cents,payment,menu_version,"
                 "payload_digest,payload_json) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                 (vid, kind, sale_id, reason.strip(), now, original["receipt_no"], original["amount_cents"],
                  original["payment"], original["menu_version"], auth.digest_text(raw), raw))
    db.outbox(conn, "void", vid)
    return {"voidedAt": now}


def amount_value(row):
    """The ledger's 'Amount PHP' cell: total ?? quantity ?? ''."""
    data = json.loads(row["payload_json"])
    v = data.get("total")
    if v is None:
        v = data.get("quantity")
    return "" if v is None else v


# ---------------- Ops, reports ----------------

def food_balances(conn, menu):
    balances = {r["id"]: {"id": r["id"], "stock": r["stock"], "lowStock": r["lowStock"],
                          **({"stockCountedAt": r["stockCountedAt"]} if "stockCountedAt" in r else {})}
                for r in menu["food"] if r["active"]}
    counted = [b for b in balances.values() if b.get("stockCountedAt")]
    if not counted:
        return list(balances.values())
    since = {b["id"]: parse_ms(b["stockCountedAt"]) for b in counted}
    marks = ",".join("?" * len(since))
    rows = conn.execute(
        f"SELECT l.item_id, l.qty, l.device_time FROM food_lines l JOIN events e ON e.client_uuid=l.client_uuid "
        f"WHERE l.item_id IN ({marks}) AND e.status='POSTED' "
        f"AND NOT EXISTS (SELECT 1 FROM voids v WHERE v.id='void-food-'||e.client_uuid)", list(since)).fetchall()
    for r in rows:
        t = parse_ms(r["device_time"])
        if since[r["item_id"]] is not None and t is not None and t >= since[r["item_id"]]:
            balances[r["item_id"]]["stock"] -= r["qty"]
    return list(balances.values())


def ops_menu(conn):
    menu = latest_menu(conn)
    keys = ("id", "name", "containerSize", "unit", "dilution", "carsPerGallon", "variancePercent")
    return {"version": menu["version"],
            "staff": [{"id": s["id"], "name": s["name"], "role": s["role"]} for s in menu["staff"] if s["active"]],
            "chemicals": [{k: c.get(k) for k in keys} for c in menu["chemicals"] if c["active"]],
            "food": food_balances(conn, menu)}


def weekly_incentives(conn, saturday):
    try:
        end = datetime.strptime(saturday, "%Y-%m-%d") if isinstance(saturday, str) and DAY_RE.fullmatch(saturday) else None
    except ValueError:
        end = None
    if not end or end.weekday() != 5:
        raise AppError("Choose a Saturday report date.")
    start = (end - timedelta(days=5)).strftime("%Y-%m-%d")
    latest = latest_menu(conn)

    def personal_rate(sale, staff_id):
        menu = version_menu(conn, sale.get("menuVersion")) or latest
        person = next((r for r in menu.get("staff") or [] if r["id"] == staff_id), None)
        return person["incentiveRate"] if person and money(person.get("incentiveRate")) else None

    details = []
    rows = conn.execute(
        "SELECT payload_json FROM events e WHERE kind='service' AND status='POSTED' AND business_day BETWEEN ? AND ? "
        "AND NOT EXISTS (SELECT 1 FROM voids v WHERE v.id='void-service-'||e.client_uuid) ORDER BY rowid",
        (start, saturday)).fetchall()
    for r in rows:
        sale = json.loads(r["payload_json"])
        if not sale.get("work"):
            continue
        date = manila_day(sale["createdAt"])
        for index, item in enumerate(sale["items"]):
            service_rate = sale["work"]["rates"][item["id"]]
            base = js_round(item["amount"] * 100)
            for share in sale["work"]["lines"][index]["shares"]:
                worker = next(p for p in sale["work"]["staff"] if p["id"] == share["id"])
                own = personal_rate(sale, share["id"]) if index == 0 else None
                rate = service_rate if own is None else own
                cents = js_round(base * js_round(rate * 100) * share["bps"] / 100000000)
                details.append({"washerId": worker["id"], "washer": worker["name"], "date": date,
                                "ticket": sale.get("ticketNo"), "plate": sale.get("plate"), "service": item["name"],
                                "kind": item["kind"], "base": item["amount"], "rate": rate,
                                "share": share["bps"] / 100, "cents": cents})
    return {"start": start, "saturday": saturday, "details": details}


REPORT_MAX_DAYS = 31


def report_day(value, label):
    try:
        if isinstance(value, str) and DAY_RE.fullmatch(value):
            return datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        pass
    raise AppError("Choose a valid " + label + " date.")


def sales_report(conn, start, end):
    """Daily / weekly sales report for printing. Amounts in centavos.

    Gross = every posted Auto Spa and F&B sale in the range (including ones voided later).
    Voided = posted sales that were voided. Net = Gross - Voided.
    Sales held for review (price or data checks failed) are listed apart and are not in the totals."""
    first, last = report_day(start, "start"), report_day(end, "end")
    if last < first:
        raise AppError("The end date is before the start date.")
    if (last - first).days >= REPORT_MAX_DAYS:
        raise AppError("Choose a range of up to " + str(REPORT_MAX_DAYS) + " days.")
    rows = conn.execute(
        "SELECT e.*, v.voided_at, v.reason void_reason FROM events e "
        "LEFT JOIN voids v ON v.id='void-'||e.kind||'-'||e.client_uuid "
        "WHERE e.kind IN ('service','food') AND e.business_day BETWEEN ? AND ? "
        "AND (e.status='POSTED' OR e.status LIKE 'REVIEW:%') ORDER BY e.device_time, e.rowid",
        (start, end)).fetchall()
    days = {}
    d = first
    while d <= last:
        key = d.strftime("%Y-%m-%d")
        days[key] = {"day": key, "weekday": d.strftime("%A"), "grossCents": 0, "voidCents": 0,
                     "netCents": 0, "count": 0, "voidCount": 0}
        d += timedelta(days=1)
    total = {"grossCents": 0, "voidCents": 0, "netCents": 0, "count": 0, "voidCount": 0,
             "reviewCents": 0, "reviewCount": 0, "serviceCents": 0, "foodCents": 0}
    payments, cashiers, transactions, services, washer_cars = {}, {}, [], {}, {}
    for r in rows:
        cents = r["amount_cents"] or 0
        method = r["payment"] or "Other"
        who = r["staff"] or "Unknown"
        state = "REVIEW" if r["status"] != "POSTED" else ("VOID" if r["voided_at"] else "PAID")
        try:
            sale = json.loads(r["payload_json"])
        except ValueError:
            sale = {}
        items = [i for i in sale.get("items") or [] if isinstance(i, dict)]
        washers = [p.get("name") for p in ((sale.get("work") or {}).get("staff") or []) if isinstance(p, dict) and p.get("name")]
        transactions.append({"id": r["client_uuid"], "day": r["business_day"], "time": r["device_time"], "kind": r["kind"],
                             "receipt": r["receipt_no"], "ticket": str(sale.get("ticketNo") or ""),
                             "cashier": who, "method": method, "reference": str(sale.get("reference") or ""),
                             "customer": str(sale.get("customerName") or ""), "plate": str(sale.get("plate") or ""),
                             "vehicle": str(sale.get("model") or ""), "washers": washers,
                             "services": [{"name": str(i.get("name") or ""), "kind": str(i.get("kind") or ""),
                                           "qty": i.get("qty") if isinstance(i.get("qty"), int) else 1,
                                           "amountCents": js_round(i["amount"] * 100) if money(i.get("amount")) else 0}
                                          for i in items],
                             "amountCents": cents, "status": state,
                             "note": (r["void_reason"] if state == "VOID" else r["status"][8:] if state == "REVIEW" else "")})
        if state == "PAID":
            for i in transactions[-1]["services"]:
                key = (r["kind"], i["name"])
                row = services.setdefault(key, {"name": i["name"], "group": "F&B" if r["kind"] == "food" else (
                    "Main wash" if i["kind"].lower() in ("main wash", "wash") else "Add-on / other"),
                    "count": 0, "cents": 0})
                row["count"] += i["qty"]
                row["cents"] += i["amountCents"]
            for w in washers:
                row = washer_cars.setdefault(w, {"washer": w, "cars": 0})
                row["cars"] += 1
        if state == "REVIEW":
            total["reviewCents"] += cents
            total["reviewCount"] += 1
            continue
        day = days[r["business_day"]]
        c = cashiers.setdefault(who, {"cashier": who, "grossCents": 0, "voidCents": 0, "netCents": 0,
                                      "count": 0, "voidCount": 0})
        for bucket in (day, c, total):
            bucket["grossCents"] += cents
            if state == "VOID":
                bucket["voidCents"] += cents
                bucket["voidCount"] += 1
            else:
                bucket["netCents"] += cents
                bucket["count"] += 1
        if state == "PAID":
            payments[method] = payments.get(method, 0) + cents
            total["serviceCents" if r["kind"] == "service" else "foodCents"] += cents
    order = ["Cash", "GCash", "Maya", "Card"]
    return {"start": start, "end": end, "totals": total, "days": list(days.values()),
            "payments": [{"method": m, "cents": payments.get(m, 0)} for m in order]
            + [{"method": m, "cents": v} for m, v in sorted(payments.items()) if m not in order],
            "cashiers": sorted(cashiers.values(), key=lambda x: -x["grossCents"]),
            "services": sorted(services.values(), key=lambda x: (["Main wash", "Add-on / other", "F&B"].index(x["group"]),
                                                                 -x["count"], x["name"])),
            "washers": sorted(washer_cars.values(), key=lambda x: (-x["cars"], x["washer"])),
            "transactions": transactions}


# A sale counts as a test only when the client name stored on the server carries the word TEST
# (e.g. "LEOJ BAGTAS TEST 2"). Genuine sales can never be deleted: they are voided instead.
TEST_SALE_RE = re.compile(r"(?<![A-Za-z0-9])TEST(?![A-Za-z0-9])", re.IGNORECASE)


def is_test_sale(payload):
    return isinstance(payload, dict) and bool(TEST_SALE_RE.search(str(payload.get("customerName") or "")))


def delete_test_sale(conn, body, actor):
    """Owner only (Owner password re-entered): remove a verified test sale from the ledger so it no longer
    counts anywhere. A full copy (sale, void, payment proof record) is kept in deleted_sales and the audit
    log; the payment proof file itself is kept on disk."""
    sale_id, kind, reason = body.get("saleId"), body.get("kind"), body.get("reason")
    if (kind not in ("service", "food") or not isinstance(sale_id, str) or not ID_RE.fullmatch(sale_id)
            or not menu_text(reason) or len(reason.strip()) < 5):
        raise AppError("Select a sale and enter a reason of at least five characters.")
    row = conn.execute("SELECT * FROM events WHERE client_uuid=? AND kind=?", (sale_id, kind)).fetchone()
    if not row:
        return {"deleted": False, "onServer": False}
    try:
        payload = json.loads(row["payload_json"])
    except ValueError:
        payload = None
    if not is_test_sale(payload):
        db.audit(conn, "deleteTestSale", "refused: not a test sale", role="owner", name=actor, target=sale_id)
        raise AppError("Only test sales can be deleted (the client name must contain the word TEST). "
                       "A genuine sale must be voided instead.")
    void = conn.execute("SELECT * FROM voids WHERE sale_uuid=?", (sale_id,)).fetchone()
    proof = conn.execute("SELECT * FROM payment_proofs WHERE sale_uuid=?", (sale_id,)).fetchone()
    now = iso_now()
    conn.execute("INSERT INTO deleted_sales(sale_uuid,kind,deleted_at,deleted_by,reason,receipt_no,business_day,payment,"
                 "amount_cents,event_json,void_json,proof_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                 (sale_id, kind, now, actor, reason.strip(), row["receipt_no"], row["business_day"], row["payment"],
                  row["amount_cents"], json.dumps(dict(row)), json.dumps(dict(void)) if void else None,
                  json.dumps(dict(proof)) if proof else None))
    keys = [sale_id] + ([void["id"]] if void else []) + ([proof["id"]] if proof else [])
    conn.execute("DELETE FROM sheet_outbox WHERE sent_at IS NULL AND row_key IN (%s)" % ",".join("?" * len(keys)), keys)
    conn.execute("DELETE FROM food_lines WHERE client_uuid=?", (sale_id,))
    conn.execute("DELETE FROM voids WHERE sale_uuid=?", (sale_id,))
    conn.execute("DELETE FROM payment_proofs WHERE sale_uuid=?", (sale_id,))
    conn.execute("DELETE FROM events WHERE client_uuid=?", (sale_id,))
    # The payment proof file stays on disk; deleted_sales.proof_json still points to it.
    return {"deleted": True, "onServer": True, "receipt": row["receipt_no"]}


# Bills and coins counted at closing, in centavos.
DENOMINATIONS = (100000, 50000, 20000, 10000, 5000, 2000, 1000, 500, 100, 25)


def cents_field(value, label, limit=100000000):
    if value in (None, ""):
        return 0
    if not money(value) or value < 0 or value * 100 > limit:
        raise AppError("Enter a valid amount for " + label + ".")
    return js_round(value * 100)


def drawer_day_cash(conn, day):
    rows = conn.execute(
        "SELECT payment, amount_cents FROM events e WHERE e.kind IN ('service','food') AND e.status='POSTED' "
        "AND e.business_day=? AND NOT EXISTS (SELECT 1 FROM voids v WHERE v.id='void-'||e.kind||'-'||e.client_uuid)",
        (day,)).fetchall()
    payments = {}
    for r in rows:
        payments[r["payment"] or "Other"] = payments.get(r["payment"] or "Other", 0) + (r["amount_cents"] or 0)
    return payments, len(rows)


def closing_view(row):
    return {"id": row["id"], "day": row["business_day"], "closedAt": row["closed_at"], "closedBy": row["closed_by"],
            "role": row["closed_role"], "openingFloatCents": row["opening_float_cents"],
            "denominations": json.loads(row["denominations_json"]), "countedCents": row["counted_cents"],
            "payoutsCents": row["payouts_cents"], "payoutsNote": row["payouts_note"],
            "cashSalesCents": row["cash_sales_cents"], "expectedCents": row["expected_cents"],
            "varianceCents": row["variance_cents"], "payments": json.loads(row["payments_json"]),
            "salesCount": row["sales_count"], "notes": row["notes"]}


def close_drawer(conn, body, actor, device):
    """End-of-day drawer closing. Expected cash in drawer = opening float + cash sales (central ledger, voids
    excluded) - cash paid out. Variance = counted - expected (negative = short)."""
    day = body.get("day")
    if not isinstance(day, str) or not DAY_RE.fullmatch(day):
        raise AppError("Choose the business day to close.")
    counts = body.get("denominations")
    if not isinstance(counts, dict):
        raise AppError("Enter the bill and coin count.")
    clean, counted = {}, 0
    for d in DENOMINATIONS:
        n = counts.get(str(d), 0)
        if n in (None, ""):
            n = 0
        if isinstance(n, bool) or not isinstance(n, int) or n < 0 or n > 100000:
            raise AppError("Bill and coin counts must be whole numbers.")
        if n:
            clean[str(d)] = n
            counted += d * n
    opening = cents_field(body.get("openingFloat"), "opening float")
    payouts = cents_field(body.get("payouts"), "cash paid out")
    note, notes = body.get("payoutsNote") or "", body.get("notes") or ""
    if not isinstance(note, str) or not isinstance(notes, str) or len(note) > 200 or len(notes) > 500:
        raise AppError("Notes are too long.")
    if payouts and len(note.strip()) < 3:
        raise AppError("Say what the cash paid out was for.")
    payments, count = drawer_day_cash(conn, day)
    cash_sales = payments.get("Cash", 0)
    expected = opening + cash_sales - payouts
    variance = counted - expected
    cur = conn.execute(
        "INSERT INTO drawer_closings(business_day,closed_at,closed_by,closed_role,device_id,opening_float_cents,"
        "denominations_json,counted_cents,payouts_cents,payouts_note,cash_sales_cents,expected_cents,variance_cents,"
        "payments_json,sales_count,notes) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (day, iso_now(), actor["name"], actor["role"], device, opening, json.dumps(clean), counted, payouts,
         note.strip(), cash_sales, expected, variance, json.dumps(payments), count, notes.strip()))
    db.audit(conn, "closeDrawer", "ok", role=actor["role"], name=actor["name"], device=device,
             target=day + " variance " + str(variance))
    return {"closing": closing_view(conn.execute("SELECT * FROM drawer_closings WHERE id=?", (cur.lastrowid,)).fetchone())}


def drawer_closings(conn, day):
    if not isinstance(day, str) or not DAY_RE.fullmatch(day):
        raise AppError("Choose a day.")
    rows = conn.execute("SELECT * FROM drawer_closings WHERE business_day=? ORDER BY id", (day,)).fetchall()
    return {"closings": [closing_view(r) for r in rows]}


def proof_url(base_url, conn, proof_id):
    key = db.get_setting(conn, "approval_key") or ""
    sig = base64.urlsafe_b64encode(hmac.new(key.encode(), ("proof:" + proof_id).encode(),
                                            hashlib.sha256).digest()).decode().rstrip("=")
    return f"{base_url.rstrip('/')}/proofs/{proof_id}?sig={sig}"


def finance_view(conn, day, base_url):
    if not isinstance(day, str) or not DAY_RE.fullmatch(day):
        raise AppError("Choose a sales date.")
    rows = conn.execute(
        "SELECT e.*, p.id proof_id FROM events e LEFT JOIN payment_proofs p ON p.sale_uuid=e.client_uuid "
        "WHERE e.kind IN ('service','food') AND e.status='POSTED' AND e.business_day=? "
        "AND NOT EXISTS (SELECT 1 FROM voids v WHERE v.id='void-'||e.kind||'-'||e.client_uuid) "
        "ORDER BY CASE e.kind WHEN 'service' THEN 0 ELSE 1 END, e.rowid", (day,)).fetchall()
    sales = []
    for r in rows:
        payload = json.loads(r["payload_json"])
        sales.append({"kind":r["kind"],"receipt":r["receipt_no"],"method":r["payment"],
                      "amount":amount_value(r),"staff":r["staff"],
                      "customerName":str(payload.get("customerName") or "")[:120],
                      "plate":str(payload.get("plate") or "")[:40],
                      "ticketNo":r["ticket_no"] or "",
                      "proof":proof_url(base_url,conn,r["proof_id"]) if r["proof_id"] else ""})
    service_cents = sum(r["amount_cents"] or 0 for r in rows if r["kind"] == "service")
    food_cents = sum(r["amount_cents"] or 0 for r in rows if r["kind"] == "food")
    payment_cents = {}
    for r in rows:
        payment_cents[r["payment"]] = payment_cents.get(r["payment"], 0) + (r["amount_cents"] or 0)
    review = conn.execute("SELECT COUNT(*) FROM events e WHERE e.kind IN ('service','food') "
                          "AND e.business_day=? AND e.status LIKE 'REVIEW:%' "
                          "AND NOT EXISTS (SELECT 1 FROM voids v WHERE v.id='void-'||e.kind||'-'||e.client_uuid)", (day,)).fetchone()[0]
    voided = conn.execute("SELECT COUNT(*) FROM voids v JOIN events e ON e.client_uuid=v.sale_uuid "
                          "WHERE e.business_day=? AND v.kind IN ('service','food')", (day,)).fetchone()[0]
    return {"sales": sales, "summary": {"day":day, "totalCents":service_cents+food_cents,
            "serviceCents":service_cents, "foodCents":food_cents,
            "paidServiceCount":sum(r["kind"]=="service" for r in rows),
            "postedCount":len(rows), "paymentCents":payment_cents, "reviewCount":review, "voidCount":voided}}


PERIODS = ("today", "yesterday", "thisWeek", "lastWeek", "thisMonth", "lastMonth", "thisYear", "custom")


def period_range(period, start=None, end=None, today=None):
    """Asia/Manila calendar periods. Weeks run Monday to Sunday; months and years are calendar ones."""
    today = today or datetime.now(MANILA).date()
    if period == "today":
        return today, today
    if period == "yesterday":
        d = today - timedelta(days=1)
        return d, d
    if period in ("thisWeek", "lastWeek"):
        monday = today - timedelta(days=today.weekday()) - timedelta(days=7 if period == "lastWeek" else 0)
        return monday, monday + timedelta(days=6)
    if period == "thisMonth":
        first = today.replace(day=1)
        return first, (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    if period == "lastMonth":
        last = today.replace(day=1) - timedelta(days=1)
        return last.replace(day=1), last
    if period == "thisYear":
        return today.replace(month=1, day=1), today.replace(month=12, day=31)
    if period == "custom":
        try:
            a = datetime.strptime(start, "%Y-%m-%d").date() if isinstance(start, str) and DAY_RE.fullmatch(start) else None
            b = datetime.strptime(end, "%Y-%m-%d").date() if isinstance(end, str) and DAY_RE.fullmatch(end) else None
        except ValueError:
            a = b = None
        if not a or not b or a > b:
            raise AppError("Choose a valid date range.")
        if (b - a).days > 3700:
            raise AppError("Choose a range of up to ten years.")
        return a, b
    raise AppError("Choose a sales period.")


def sales_summary(conn, body):
    """Collected (posted, not voided) sales for a period, aggregated in SQL from the central ledger."""
    a, b = period_range(body.get("period"), body.get("start"), body.get("end"))
    start, end = a.isoformat(), b.isoformat()
    not_void = "NOT EXISTS (SELECT 1 FROM voids v WHERE v.id='void-'||e.kind||'-'||e.client_uuid)"
    rows = conn.execute(
        "SELECT e.kind, e.payment, COUNT(*) n, COALESCE(SUM(e.amount_cents),0) cents FROM events e "
        "WHERE e.kind IN ('service','food') AND e.business_day BETWEEN ? AND ? AND e.status='POSTED' AND "
        + not_void + " GROUP BY e.kind, e.payment", (start, end)).fetchall()
    service_cents = sum(r["cents"] for r in rows if r["kind"] == "service")
    food_cents = sum(r["cents"] for r in rows if r["kind"] == "food")
    service_count = sum(r["n"] for r in rows if r["kind"] == "service")
    food_count = sum(r["n"] for r in rows if r["kind"] == "food")
    payment_cents = {m: 0 for m in ("Cash", "GCash", "Maya", "Card")}
    for r in rows:
        payment_cents[r["payment"]] = payment_cents.get(r["payment"], 0) + r["cents"]
    review = conn.execute(
        "SELECT COUNT(*) FROM events e WHERE e.kind IN ('service','food') AND e.business_day BETWEEN ? AND ? "
        "AND e.status LIKE 'REVIEW:%' AND " + not_void, (start, end)).fetchone()[0]
    void = conn.execute(
        "SELECT COUNT(*) n, COALESCE(SUM(v.amount_cents),0) cents FROM voids v JOIN events e ON e.client_uuid=v.sale_uuid "
        "WHERE e.business_day BETWEEN ? AND ? AND v.kind IN ('service','food')", (start, end)).fetchone()
    total, posted = service_cents + food_cents, service_count + food_count
    return {"summary": {"period": body.get("period"), "start": start, "end": end,
                        "totalCents": total, "serviceCents": service_cents, "foodCents": food_cents,
                        "paidServiceCount": service_count, "foodCount": food_count, "postedCount": posted,
                        "averageCents": round(total / posted) if posted else 0,
                        "paymentCents": payment_cents, "reviewCount": review,
                        "voidCount": void["n"], "voidCents": void["cents"]},
            **open_order_totals(live_orders_view(conn)["orders"]), "serverTime": iso_now()}


def open_order_totals(orders):
    # Orders synced by older cashier versions carry no amount: count them, never treat them as zero.
    known = [o["amountCents"] for o in orders if isinstance(o.get("amountCents"), int)]
    return {"openOrders": len(orders), "outstandingCents": sum(known),
            "outstandingKnownCount": len(known), "outstandingUnknownCount": len(orders) - len(known)}


def shampoo_yield(conn):
    rows = conn.execute("SELECT payload_json FROM events WHERE kind='chemical' AND status='POSTED'").fetchall()
    releases = [json.loads(r["payload_json"]) for r in rows]
    releases = [r for r in releases if r.get("chemicalId") == "foam" and r.get("operation") == "Warehouse release"]
    releases.sort(key=lambda r: parse_ms(r["createdAt"]))
    releases = [{"at": r["createdAt"], "name": r.get("chemicalName"), "staff": r.get("staffName"),
                 "quantity": r.get("quantity"), "unit": r.get("unit"), "units": 0} for r in releases[-10:]]
    if not releases:
        return releases
    earliest = min(parse_ms(r["at"]) for r in releases)
    completions = {}
    for r in conn.execute("SELECT payload_json FROM events WHERE kind='washCompletion' AND status='POSTED'"):
        row = json.loads(r["payload_json"])
        completions[row["id"]] = row
    for r in conn.execute("SELECT payload_json FROM events WHERE kind='service' AND status='POSTED'"):
        sale = json.loads(r["payload_json"])
        work = sale.get("work") or {}
        if work.get("doneAt") and sale.get("ticketId") and sale["ticketId"] not in completions:
            completions[sale["ticketId"]] = {"createdAt": work["doneAt"], "menuVersion": sale.get("menuVersion"),
                                             "washId": (sale.get("items") or [{}])[0].get("id")}
    releases.reverse()
    for row in completions.values():
        t = parse_ms(row.get("createdAt"))
        if t is None or t < earliest:
            continue
        release = next((e for e in releases if parse_ms(e["at"]) <= t), None)
        if not release:
            continue
        menu = version_menu(conn, row.get("menuVersion"))
        wash = next((s for s in (menu or {}).get("services", []) if s["id"] == row.get("washId")), None)
        if wash and wash["category"] == "wash" and wash.get("usesShampoo") is not False:
            release["units"] += 1
    return releases


# ---------------- Payment proofs ----------------

def proof_image_type(data: bytes):
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg", "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png", "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    raise AppError("Choose a JPG, PNG or WebP image.")


def attach_payment_proof(conn, body, data_dir):
    kind, sale_id, image = body.get("kind"), body.get("saleId"), body.get("image")
    if kind not in ("service", "food") or not isinstance(sale_id, str) or not ID_RE.fullmatch(sale_id):
        raise AppError("Invalid receipt.")
    sale = ledger_row(conn, kind, sale_id)
    if not sale:
        raise AppError("Wait for the payment to sync, then retry the upload.")
    if sale["status"] != "POSTED" or sale["payment"] not in ("GCash", "Maya", "Card") or voided(conn, kind, sale_id):
        raise AppError("Select an active, posted digital payment.")
    key = kind + "-" + sale_id
    if conn.execute("SELECT 1 FROM payment_proofs WHERE id=?", (key,)).fetchone():
        return {"attached": True, "alreadyAttached": True}
    if not isinstance(image, str) or len(image) > 4 * -(-PROOF_LIMIT // 3):
        raise AppError("Maximum image size is 10 MB.")
    try:
        data = base64.b64decode(image, validate=False)
    except ValueError:
        raise AppError("Choose a JPG, PNG or WebP image.")
    if not data or len(data) > PROOF_LIMIT:
        raise AppError("Maximum image size is 10 MB.")
    mime, ext = proof_image_type(data)
    folder = os.path.join(data_dir, "proofs")
    os.makedirs(folder, exist_ok=True)
    name = f"{key}-{auth.digest_text(image)}.{ext}"
    path = os.path.join(folder, name)
    if not os.path.exists(path):
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    conn.execute("INSERT INTO payment_proofs(id,sale_uuid,method,file_path,sha256,mime,bytes,uploaded_at) "
                 "VALUES(?,?,?,?,?,?,?,?)",
                 (key, sale_id, sale["payment"], path, hashlib.sha256(data).hexdigest(), mime, len(data), iso_now()))
    db.outbox(conn, "proof", key)
    return {"attached": True}


# Live service-order monitoring is separate from the financial ledger.
def sync_live_orders(conn, body, actor):
    orders = body.get("orders")
    if not isinstance(orders, list) or not 1 <= len(orders) <= 30:
        raise AppError("Invalid live order batch.")
    results = []
    for order in orders:
        if not isinstance(order, dict):
            raise AppError("Invalid order.")
        tid, status, created = order.get("id"), order.get("status"), order.get("createdAt")
        if (not isinstance(tid,str) or not TICKET_RE.fullmatch(tid)
                or status not in ("OPEN","PAID","CANCELLED") or parse_ms(created) is None):
            raise AppError("Invalid live order identity or status.")
        clean = {"id":tid,"status":status,"createdAt":created}
        for key, cap in (("ticketNo",100),("plate",40),("customerName",120),("vehicle",120),("services",300),("detailers",250)):
            value = order.get(key,"")
            if not isinstance(value,str) or len(value)>cap:
                raise AppError("Invalid live order field.")
            clean[key] = value
        # Unpaid amount of the order (optional: cashier versions before 2026-12-20 do not send it).
        amount = order.get("amountCents")
        if amount is not None:
            if not isinstance(amount,int) or isinstance(amount,bool) or not 0 <= amount <= 100_000_000:
                raise AppError("Invalid live order amount.")
            clean["amountCents"] = amount
        prior = conn.execute("SELECT account_id,status,created_at FROM live_service_orders WHERE ticket_id=?", (tid,)).fetchone()
        if prior and (prior["account_id"] != actor["id"] and actor["role"] not in ("owner","cfo")
                      or prior["created_at"] != created):
            results.append({"id":tid,"accepted":False}); continue
        # Never reopen a terminal order from a stale offline browser.
        if prior and prior["status"] != "OPEN":
            results.append({"id":tid,"accepted":True}); continue
        conn.execute("INSERT INTO live_service_orders(ticket_id,account_id,status,created_at,last_seen_at,payload_json) "
                     "VALUES(?,?,?,?,?,?) ON CONFLICT(ticket_id) DO UPDATE SET "
                     "status=excluded.status,last_seen_at=excluded.last_seen_at,payload_json=excluded.payload_json",
                     (tid,actor["id"],status,created,iso_now(),js_stringify(clean)))
        results.append({"id":tid,"accepted":True})
    return {"results":results}


def client_history(conn, body):
    query = body.get("query", "").strip() if isinstance(body.get("query",""),str) else ""
    if len(query)>120:
        raise AppError("Search is too long.")
    day = body.get("day")
    if day and (not isinstance(day,str) or not DAY_RE.fullmatch(day)):
        raise AppError("Choose a valid date.")
    day_from, day_to = body.get("dayFrom"), body.get("dayTo")
    for value in (day_from, day_to):
        if value and (not isinstance(value,str) or not DAY_RE.fullmatch(value)):
            raise AppError("Choose a valid date.")
    if day_from and day_to and day_from > day_to:
        raise AppError("The start date must be on or before the end date.")
    customer_id = body.get("customerId") or ""
    if not isinstance(customer_id,str) or len(customer_id)>100:
        raise AppError("Invalid client.")
    offset=body.get("offset",0)
    if not isinstance(offset,int) or isinstance(offset,bool) or not 0<=offset<=10**9:
        raise AppError("Invalid page.")
    where=["e.kind IN ('service','food')"]
    params=[]
    if day:
        where.append("e.business_day=?");params.append(day)
    if day_from:
        where.append("e.business_day>=?");params.append(day_from)
    if day_to:
        where.append("e.business_day<=?");params.append(day_to)
    if customer_id:
        where.append("json_extract(e.payload_json,'$.customerId')=?");params.append(customer_id)
    if query:
        where.append("instr(lower(coalesce(json_extract(e.payload_json,'$.customerName'),'')||' '||coalesce(json_extract(e.payload_json,'$.plate'),'')||' '||coalesce(json_extract(e.payload_json,'$.model'),'')||' '||coalesce(e.receipt_no,'')||' '||coalesce(e.ticket_no,'')),lower(?))>0")
        params.append(query)
    rows=conn.execute("SELECT e.*,v.voided_at,v.reason void_reason FROM events e LEFT JOIN voids v ON v.sale_uuid=e.client_uuid WHERE "
                      +" AND ".join(where)+" ORDER BY e.device_time DESC,e.client_uuid DESC LIMIT 101 OFFSET ?",
                      (*params,offset)).fetchall()
    result=[]
    for r in rows[:100]:
        p=json.loads(r["payload_json"])
        items=[{"name":str(i.get("name") or "")[:150],"amount":i.get("amount"),"qty":i.get("qty",1)}
               for i in (p.get("items") or []) if isinstance(i,dict)][:100]
        result.append({"id":r["client_uuid"],"kind":r["kind"],"receipt":r["receipt_no"],"ticketNo":r["ticket_no"],
                       "customerId":str(p.get("customerId") or "")[:100],"customerName":str(p.get("customerName") or "")[:120],
                       "vehicleId":str(p.get("vehicleId") or "")[:100],"model":str(p.get("model") or "")[:120],
                       "plate":str(p.get("plate") or "")[:40],"date":r["device_time"],"status":"VOIDED" if r["voided_at"] else r["status"],
                       "voidReason":r["void_reason"] or "","method":r["payment"],"amount":amount_value(r),"staff":r["staff"],"items":items})
    total=conn.execute("SELECT COUNT(*) FROM events e WHERE "+" AND ".join(where),params).fetchone()[0]
    return {"records":result,"nextOffset":offset+100 if len(rows)>100 else None,"totalCount":total}


def live_orders_view(conn):
    rows = conn.execute("SELECT * FROM live_service_orders WHERE status='OPEN' ORDER BY created_at").fetchall()
    orders = []
    for row in rows:
        order = json.loads(row["payload_json"])
        # A synced payment closes monitoring even if the terminal snapshot was delayed.
        sale = conn.execute("SELECT 1 FROM events WHERE kind='service' AND status='POSTED' AND json_extract(payload_json,'$.ticketId')=? LIMIT 1",
                            (order["id"],)).fetchone()
        if not sale:
            orders.append({**order,"lastSeenAt":row["last_seen_at"]})
    return {"orders":orders,"serverTime":iso_now()}


# Owner/CFO "Service Orders": one read-only list of every service order from all devices.
# Paid, voided and held-for-review orders come from the ledger (authoritative); ongoing and cancelled
# orders come from the live order snapshots, skipping any order whose payment has reached the ledger.
ORDER_FILTERS = ("all", "ongoing", "paid", "cancelled", "voided", "review")


def service_orders_view(conn, body, role="owner"):
    status = body.get("status") or "all"
    if status not in ORDER_FILTERS:
        raise AppError("Invalid order status filter.")
    query = body.get("query", "")
    if not isinstance(query, str) or len(query.strip()) > 120:
        raise AppError("Search is too long.")
    query = query.strip().lower()
    day_from, day_to = body.get("dayFrom") or "", body.get("dayTo") or ""
    for value in (day_from, day_to):
        if value and (not isinstance(value, str) or not DAY_RE.fullmatch(value)):
            raise AppError("Choose a valid date.")
    if day_from and day_to and day_from > day_to:
        raise AppError("The start date must be on or before the end date.")
    if role == "cashier":
        # Cashiers see today's clients only (Asia/Manila), whatever dates were asked for.
        day_from = day_to = manila_day(iso_now())
    offset = body.get("offset", 0)
    if not isinstance(offset, int) or isinstance(offset, bool) or not 0 <= offset <= 10**9:
        raise AppError("Invalid page.")

    def in_range(day):
        return (not day_from or day >= day_from) and (not day_to or day <= day_to)

    counts = dict.fromkeys(ORDER_FILTERS[1:], 0)
    live = []
    for row in conn.execute("SELECT ticket_id,status,created_at,last_seen_at,payload_json FROM live_service_orders "
                            "WHERE status IN ('OPEN','CANCELLED')"):
        order = json.loads(row["payload_json"])
        if conn.execute("SELECT 1 FROM events WHERE kind='service' AND json_extract(payload_json,'$.ticketId')=? LIMIT 1",
                        (row["ticket_id"],)).fetchone():
            continue  # paid: the ledger row is listed instead
        day = manila_day(row["created_at"])
        text = " ".join(str(order.get(k) or "") for k in ("customerName", "plate", "vehicle", "ticketNo")).lower()
        if not in_range(day) or (query and query not in text):
            continue
        label = "ongoing" if row["status"] == "OPEN" else "cancelled"
        counts[label] += 1
        if status in ("all", label):
            cents = order.get("amountCents")
            live.append({"id": row["ticket_id"], "orderNo": order.get("ticketNo") or "", "receipt": "",
                         "date": row["created_at"], "day": day, "status": label.upper(),
                         "customerName": order.get("customerName") or "", "vehicle": order.get("vehicle") or "",
                         "plate": order.get("plate") or "", "services": order.get("services") or "",
                         "staff": order.get("detailers") or "",
                         "amount": cents / 100 if isinstance(cents, int) else None, "method": "",
                         "lastSeenAt": row["last_seen_at"] if row["status"] == "OPEN" else None})

    where, params = ["e.kind='service'"], []
    if day_from:
        where.append("e.business_day>=?"); params.append(day_from)
    if day_to:
        where.append("e.business_day<=?"); params.append(day_to)
    if query:
        where.append("instr(lower(coalesce(json_extract(e.payload_json,'$.customerName'),'')||' '||"
                     "coalesce(json_extract(e.payload_json,'$.plate'),'')||' '||coalesce(json_extract(e.payload_json,'$.model'),'')||' '||"
                     "coalesce(e.receipt_no,'')||' '||coalesce(e.ticket_no,'')),?)>0")
        params.append(query)
    state = "CASE WHEN v.voided_at IS NOT NULL THEN 'voided' WHEN e.status='POSTED' THEN 'paid' ELSE 'review' END"
    base = " FROM events e LEFT JOIN voids v ON v.sale_uuid=e.client_uuid WHERE " + " AND ".join(where)
    for label, n in conn.execute("SELECT " + state + " st, COUNT(*) n" + base + " GROUP BY st", params):
        counts[label] = n
    ledger, ledger_total = [], 0
    if status in ("all", "paid", "voided", "review"):
        sql = base + ("" if status == "all" else " AND " + state + "=?")
        args = params + ([] if status == "all" else [status])
        ledger_total = conn.execute("SELECT COUNT(*)" + sql, args).fetchone()[0]
        for r in conn.execute("SELECT e.*, " + state + " st" + sql + " ORDER BY e.device_time DESC, e.client_uuid DESC LIMIT ?",
                              (*args, offset + 101)):
            p = json.loads(r["payload_json"])
            work = p.get("work") if isinstance(p.get("work"), dict) else {}
            staff = [str(s.get("name")) for s in (work.get("staff") or []) if isinstance(s, dict) and s.get("name")]
            items = [str(i.get("name") or "") for i in (p.get("items") or []) if isinstance(i, dict)]
            amount = amount_value(r)
            ledger.append({"id": r["client_uuid"], "orderNo": r["ticket_no"] or str(p.get("ticketNo") or ""),
                           "receipt": r["receipt_no"] or "", "date": r["device_time"], "day": r["business_day"],
                           "status": r["st"].upper(), "customerName": str(p.get("customerName") or "")[:120],
                           "vehicle": str(p.get("model") or "")[:120], "plate": str(p.get("plate") or "")[:40],
                           "services": " + ".join(items)[:300], "staff": " + ".join(staff)[:250],
                           "amount": amount if amount != "" else None, "method": r["payment"] or "", "lastSeenAt": None})
    rows = sorted(live + ledger, key=lambda o: (o["date"] or "", o["id"]), reverse=True)
    total = len(live) + ledger_total
    page = rows[offset:offset + 100]
    return {"orders": page, "totalCount": total, "counts": counts, "dayFrom": day_from, "dayTo": day_to,
            "nextOffset": offset + 100 if offset + 100 < total else None, "serverTime": iso_now()}


# ---------------- Shared customer list ----------------
# Customers were stored only on the device that rang the sale. Every synced paid service sale carries the
# customer's name, phone, plate and vehicle, so the server rebuilds one shared list for all devices.
# A customer is identified by normalised name + mobile digits. Hiding (Owner/CFO "Delete") removes the
# customer and every visit already on the server; a later visit starts a fresh record.

CUSTOMER_LIMIT = 5000


def customer_key(name, phone):
    n = " ".join(str(name or "").lower().split())
    digits = re.sub(r"\D", "", str(phone or ""))[-10:]
    return n + "|" + digits


def customer_list(conn):
    hidden = {r["key"]: r["hidden_upto"] for r in conn.execute("SELECT key, hidden_upto FROM customer_hidden")}
    rows = conn.execute(
        "SELECT e.rowid AS seq, e.client_uuid, e.business_day, e.device_time, e.received_at, e.receipt_no, e.amount_cents, e.payload_json "
        "FROM events e LEFT JOIN voids v ON v.id='void-'||e.kind||'-'||e.client_uuid "
        "WHERE e.kind='service' AND e.status='POSTED' AND v.voided_at IS NULL ORDER BY e.device_time, e.rowid").fetchall()
    people = {}
    for r in rows:
        try:
            sale = json.loads(r["payload_json"])
        except ValueError:
            continue
        name = " ".join(str(sale.get("customerName") or "").split())
        if not name:
            continue
        phone = str(sale.get("phone") or "").strip()
        key = customer_key(name, phone)
        cut = hidden.get(key)
        if cut and r["seq"] <= cut:
            continue
        c = people.setdefault(key, {"key": key, "name": name, "phone": phone, "visits": 0, "totalCents": 0,
                                    "firstDay": r["business_day"], "lastDay": r["business_day"],
                                    "vehicles": {}, "recent": []})
        c["name"] = name
        if phone:
            c["phone"] = phone
        c["visits"] += 1
        c["totalCents"] += r["amount_cents"] or 0
        c["lastDay"] = r["business_day"]
        plate = " ".join(str(sale.get("plate") or "").upper().split())
        model = str(sale.get("model") or "")
        if plate:
            v = c["vehicles"].setdefault(re.sub(r"[^A-Z0-9]", "", plate), {"plate": plate, "model": model, "visits": 0})
            v["visits"] += 1
            if model:
                v["model"] = model
        items = [i for i in sale.get("items") or [] if isinstance(i, dict)]
        c["recent"].append({"id": r["client_uuid"], "day": r["business_day"], "time": r["device_time"],
                            "receipt": r["receipt_no"], "plate": plate, "model": model,
                            "services": ", ".join(str(i.get("name") or "") for i in items),
                            "amountCents": r["amount_cents"] or 0})
    # A name seen both with and without a mobile number, with only one number, is one person.
    by_name = {}
    for key in people:
        by_name.setdefault(key.split("|")[0], []).append(key)
    for keys in by_name.values():
        bare = [k for k in keys if k.endswith("|")]
        with_phone = [k for k in keys if not k.endswith("|")]
        if len(bare) == 1 and len(with_phone) == 1:
            a, b = people.pop(bare[0]), people[with_phone[0]]
            b["visits"] += a["visits"]
            b["totalCents"] += a["totalCents"]
            b["firstDay"] = min(a["firstDay"], b["firstDay"])
            b["lastDay"] = max(a["lastDay"], b["lastDay"])
            for k, v in a["vehicles"].items():
                w = b["vehicles"].setdefault(k, {"plate": v["plate"], "model": v["model"], "visits": 0})
                w["visits"] += v["visits"]
            b["recent"] = sorted(a["recent"] + b["recent"], key=lambda x: x["time"])
            b["merged"] = [bare[0]]
    out = []
    for c in people.values():
        c["vehicles"] = sorted(c["vehicles"].values(), key=lambda v: -v["visits"])
        c["recent"] = list(reversed(c["recent"][-10:]))
        out.append(c)
    out.sort(key=lambda c: c["lastDay"], reverse=True)
    return out[:CUSTOMER_LIMIT]


def hide_customer(conn, body, actor):
    if actor.get("role") not in ("owner", "cfo"):
        raise Denied("Only the Owner or CFO can delete a customer.")
    key = body.get("key")
    if not isinstance(key, str) or "|" not in key or not 2 <= len(key) <= 200:
        raise AppError("Choose a customer.")
    keys = [key] + [k for k in (body.get("merged") or []) if isinstance(k, str) and "|" in k and len(k) <= 200][:3]
    name = str(body.get("name") or key.split("|")[0])[:120]
    at = db.now_iso()
    upto = conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM events").fetchone()[0]
    for k in keys:
        conn.execute("INSERT INTO customer_hidden(key,name,hidden_at,hidden_by,hidden_upto) VALUES(?,?,?,?,?) "
                     "ON CONFLICT(key) DO UPDATE SET name=excluded.name, hidden_at=excluded.hidden_at, "
                     "hidden_by=excluded.hidden_by, hidden_upto=excluded.hidden_upto",
                     (k, name, at, actor.get("name") or actor["role"], upto))
    db.audit(conn, "hideCustomer", "ok", role=actor["role"], name=actor.get("name"), target=name)
    return {"hidden": keys}


# ---------------- Dispatcher (doPost) ----------------

OWNER_ACTIONS = ("ownerMenu", "menuEdit", "approvePrice", "pairDevice", "voidSale", "weeklyIncentives",
                 "approveWasherSplit", "issueAccess", "accountList", "revokeAccess", "changeOwnerPin",
                 "passwordAccountList", "passwordProvision", "passwordRevoke", "deleteTestSale")


def handle(conn, body, *, data_dir, base_url):
    if not isinstance(body, dict):
        raise AppError("Unknown action.")
    action = body.get("action")
    latest = lambda: latest_menu(conn)  # noqa: E731

    if action in ("syncLiveOrders", "liveOrdersView", "clientHistory", "serviceOrdersView"):
        from . import password_auth
        if db.get_setting(conn,"password_only","0") != "1":
            raise Denied("Live order monitoring requires standalone password access.")
        roles = ("owner","cfo") if action in ("liveOrdersView","clientHistory") else ("owner","cfo","cashier")
        actor = password_auth.session(conn, body.get("accessKey"), roles)
        if action == "serviceOrdersView":
            return service_orders_view(conn, body, actor["role"])
        return client_history(conn,body) if action == "clientHistory" else (live_orders_view(conn) if action == "liveOrdersView" else sync_live_orders(conn, body, actor))
    if action == "passwordSignIn":
        from . import password_auth
        return password_auth.signin(conn, body, latest)
    if action == "passwordSignOut":
        from . import password_auth
        return password_auth.signout(conn, body.get("accessKey"))
    if action == "staffSignIn":
        account = auth.staff_access(conn, body, ("cashier", "cfo"), latest)
        if account["role"] == "cashier" and db.get_setting(conn,"password_only","0")!="1":
            auth.verify_device(conn, body)
        db.audit(conn, action, "ok", role=account["role"], name=account["name"], device=body.get("deviceId"))
        return {"account": account}
    if action in ("financeView", "financeIncentives", "salesSummary", "salesReport"):
        if body.get("ownerPin"):
            auth.verify_pin(conn, body["ownerPin"])
        else:
            auth.staff_access(conn, body, ("cfo",), latest)
        if action == "salesSummary":
            return sales_summary(conn, body)
        if action == "salesReport":
            return {"report": sales_report(conn, body.get("start"), body.get("end"))}
        return (finance_view(conn, body.get("day"), base_url) if action == "financeView"
                else weekly_incentives(conn, body.get("saturday")))
    if action == "closeDrawer":
        actor, device = auth.cashier_access(conn, body, latest)
        return close_drawer(conn, body, actor, device)
    if action == "drawerClosings":
        if body.get("ownerPin"):
            auth.verify_pin(conn, body["ownerPin"])
        else:
            auth.staff_access(conn, body, ("cfo",), latest)
        return drawer_closings(conn, body.get("day"))
    if action == "customers":
        auth.cashier_access(conn, body, latest)
        return {"customers": customer_list(conn)}
    if action == "hideCustomer":
        actor, _device = auth.cashier_access(conn, body, latest)
        return hide_customer(conn, body, actor)
    if action == "shampooYield":
        auth.cashier_access(conn, body, latest)
        return {"releases": shampoo_yield(conn)}
    if action == "opsMenu":
        auth.cashier_access(conn, body, latest)
        return {"ops": ops_menu(conn)}
    if action == "attachPaymentProof":
        actor, device = auth.cashier_access(conn, body, latest)
        result = attach_payment_proof(conn, body, data_dir)
        db.audit(conn, action, "ok", role=actor["role"], name=actor["name"], device=device,
                 target=f"{body.get('kind')}-{body.get('saleId')}")
        return result
    if action == "pushEvents":
        actor, device = auth.cashier_access(conn, body, latest)
        events = body.get("events")
        if not isinstance(events, list) or not events or len(events) > 20:
            raise AppError("Invalid event batch.")
        results = [record_event(conn, e, actor, device) for e in events]
        for e, r in zip(events, results):
            if not r["accepted"]:
                db.audit(conn, "syncRejected", r["error"], role=actor["role"], name=actor["name"], device=device,
                         target=str((e or {}).get("id") if isinstance(e, dict) else None)[:100])
        return {"results": results}
    if action not in OWNER_ACTIONS:
        raise AppError("Unknown action.")

    actor = {"role":"owner","name":"Owner"}
    try:
        from . import password_auth
        standalone = db.get_setting(conn,"password_only","0")=="1"
        operational = action in ("ownerMenu","menuEdit","approvePrice","voidSale","weeklyIncentives","approveWasherSplit")
        pin = body.get("pin")
        if standalone and operational and isinstance(pin,str) and password_auth.SESSION_RE.fullmatch(pin):
            row = password_auth.session(conn,pin,("owner","cfo"))
            actor = {"role":row["role"],"name":row["name"]}
        else:
            auth.verify_pin(conn, pin, allow_session=False)
    except Denied as e:
        db.audit(conn, action, "denied: " + str(e), role="owner")
        raise
    db.audit(conn, action, "ok", role=actor["role"], name=actor["name"], device=None if standalone else body.get("deviceId"),
             target=str(body.get("accountId") or body.get("saleId") or body.get("ticketId") or "")[:100] or None)
    if action == "passwordAccountList":
        rows = conn.execute("SELECT username,name,role,staff_id,revoked_at FROM password_accounts ORDER BY role,username").fetchall()
        return {"passwordAccounts":[dict(r) for r in rows], "staff":latest_menu(conn)["staff"]}
    if action == "passwordProvision":
        from . import password_auth
        role, staff_id = body.get("role"), body.get("staffId")
        if role=="cashier" and not any(s["id"]==staff_id and s["active"] and s["role"].strip().lower()=="cashier"
                                        for s in latest_menu(conn)["staff"]):
            raise AppError("Select an active cashier staff member.")
        password_auth.provision(conn, body.get("username"), role, body.get("name"), body.get("password"), staff_id=staff_id)
        return {"saved":True}
    if action == "passwordRevoke":
        username = body.get("username")
        row = conn.execute("SELECT id,role FROM password_accounts WHERE username=?", (username,)).fetchone()
        if not row or row["role"]=="owner":
            raise AppError("Cannot revoke the Owner account.")
        conn.execute("UPDATE password_accounts SET revoked_at=? WHERE id=?", (iso_now(),row["id"]))
        conn.execute("DELETE FROM password_sessions WHERE account_id=?", (row["id"],))
        return {"revoked":True}
    if action == "changeOwnerPin":
        if conn.execute("SELECT 1 FROM password_accounts WHERE role='owner' AND revoked_at IS NULL").fetchone():
            raise AppError("Use secure password administration; legacy PIN changes are disabled when password accounts are active.")
        new = body.get("newPin")
        if not isinstance(new, str) or not auth.PIN_RE.fullmatch(new):
            raise AppError("The new Owner PIN must be 8–20 digits.")
        if new == body.get("pin"):
            raise AppError("Choose a PIN different from the current one.")
        auth.store_owner_pin(conn, new)
        return {"changed": True}
    if action == "issueAccess":
        return auth.issue_access(conn, body, latest_menu(conn))
    if action == "accountList":
        rows = conn.execute("SELECT id,name,role FROM accounts WHERE revoked_at IS NULL ORDER BY created_at").fetchall()
        return {"accounts": [dict(r) for r in rows], "staff": latest_menu(conn)["staff"]}
    if action == "revokeAccess":
        if not isinstance(body.get("accountId"), str) or not auth.UUID_RE.fullmatch(body["accountId"]):
            raise AppError("Invalid account.")
        conn.execute("UPDATE accounts SET revoked_at=? WHERE id=? AND revoked_at IS NULL",
                     (iso_now(), body["accountId"]))
        return {"revoked": True}
    if action == "pairDevice":
        return {**auth.pair_device(conn, body.get("label")), "ops": ops_menu(conn),
                "menu": public_menu(latest_menu(conn))}
    if action == "deleteTestSale":
        if actor["role"] != "owner":
            raise AppError("Only the Owner can delete a test sale.")
        return delete_test_sale(conn, body, actor["name"])
    if action == "voidSale":
        if not standalone: auth.verify_device(conn, body)
        return record_void(conn, body)
    if action == "approveWasherSplit":
        if not standalone: auth.verify_device(conn, body)
        shares, tid = body.get("shares"), body.get("ticketId")
        if (not isinstance(tid, str) or not ID_RE.fullmatch(tid) or not isinstance(shares, list) or not shares
                or len(shares) > 50
                or any(not isinstance(s, dict) or not menu_id(s.get("id")) or not safe_int(s.get("bps"))
                       or s["bps"] < 1 for s in shares)
                or sum(s["bps"] for s in shares) != 10000):
            raise AppError("Invalid washer split.")
        return {"proof": auth.washer_split_proof(conn, tid, shares)}
    if action == "weeklyIncentives":
        return weekly_incentives(conn, body.get("saturday"))
    if action == "ownerMenu":
        return {"menu": latest_menu(conn)}
    if action == "menuEdit":
        return {"menu": public_menu(save_menu(conn, body.get("menu"), body.get("version")))}
    # approvePrice
    menu = latest_menu(conn)
    line = body.get("line") if isinstance(body.get("line"), dict) else {}
    row = next((s for s in menu["services"] if s["id"] == line.get("id")), None)
    tid = body.get("ticketId")
    if (menu["version"] != body.get("version") or not row or not row["active"] or not row["starts"]
            or row["max"] is None or not isinstance(body.get("vehicle"), str)
            or not money(row["prices"].get(body["vehicle"])) or not money(line.get("amount"))
            or line["amount"] <= row["max"] or not isinstance(tid, str) or not TICKET_RE.fullmatch(tid)):
        raise AppError("The current menu does not allow this approval.")
    return {"approval": auth.approval(conn, menu["version"], tid, body["vehicle"], line)}

