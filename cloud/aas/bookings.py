"""Online bookings from the website and the Facebook Messenger assistant.

Bookings are requests, not sales: they live in their own table and never touch the
ledger. The cashier turns one into a Service Order in the POS, which then follows
the normal billing flow. Prices are always worked out here from the live POS menu.
"""
import json
import re
from datetime import date, datetime, timedelta

from . import customer_notice, db, service
from .rules import is_num

VEHICLES = {"motorcycle": "motorcycle", "hatchback": "sedan", "sedan": "sedan", "crossover": "mpv", "mpv": "mpv",
            "suv": "suv", "pickup": "suv", "van": "van"}
VEHICLE_LABELS = {"mpv": "MPV", "suv": "SUV"}
# Offered online but not on the POS menu: always "request an exact quote".
QUOTE_SERVICES = {
    "interior_detailing": "Interior Deep Cleaning & Auto Detailing",
    "exterior_detailing": "Exterior Auto Detailing & Paint Decontamination",
    "acid_rain": "Windshield Acid Rain & Water Spot Removal",
    "bac_to_zero": "BAC-TO-ZERO Antibacterial Treatment",
}
STATUSES = ("pending", "confirmed", "in_bay", "completed", "cancelled")
MOVES = {"pending": ("confirmed", "in_bay", "cancelled"), "confirmed": ("in_bay", "cancelled"),
         "in_bay": ("completed", "cancelled"), "completed": (), "cancelled": ()}
SLOTS = tuple(f"{h:02d}:00" for h in range(8, 18))      # open 8 AM - 6 PM, last start 5 PM
MAX_DAYS_AHEAD = 60
DUPLICATE_MINUTES = 5
MAX_OPEN_PER_PHONE = 5
DEFAULTS = {"slot_capacity": 0, "daily_cap": 0, "accepting": True}     # 0 = no limit (Owner, 2026-12-22)
THREAD_MESSAGES, THREAD_MIDS, THREAD_DAYS = 20, 50, 30


class Refused(Exception):
    def __init__(self, status, message, **extra):
        super().__init__(message)
        self.status, self.extra = status, extra


def bad(message):
    return Refused(422, message)


def text(body, key, label, cap, required=False):
    value = body.get(key)
    if value is None:
        value = ""
    if not isinstance(value, str) or len(value) > cap or any(ord(ch) < 32 and not (key == "notes" and ch in "\r\n\t") for ch in value):
        raise bad(f"Check the {label}.")
    value = value.strip() if key == "notes" else " ".join(value.split())
    if required and not value:
        raise bad(f"Enter the {label}.")
    return value


def phone_number(value):
    digits = re.sub(r"[\s().-]", "", value) if isinstance(value, str) else ""
    m = re.fullmatch(r"(?:\+?63|0)?(9[0-9]{9})", digits)
    if not m:
        raise bad("Enter a valid Philippine mobile number, e.g. 0917 123 4567.")
    return "+63" + m.group(1)


def manila_now():
    return datetime.now(service.MANILA)


def parse_day(value):
    try:
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError
        return date.fromisoformat(value)
    except ValueError:
        raise bad("Choose a valid date.")


def bookable_day(value):
    day, today = parse_day(value), manila_now().date()
    if not today <= day <= today + timedelta(days=MAX_DAYS_AHEAD):
        raise bad(f"Choose a date from today up to {MAX_DAYS_AHEAD} days ahead.")
    return day.isoformat()


# ---------- settings ----------

def settings(conn):
    try:
        saved = json.loads(db.get_setting(conn, "booking_settings", "{}"))
    except ValueError:
        saved = {}
    return {k: saved.get(k, v) for k, v in DEFAULTS.items()}


def save_settings(conn, body, actor):
    out = {}
    for key, low, high in (("slot_capacity", 0, 20), ("daily_cap", 0, 200)):
        value = body.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
            raise bad(f"Enter a whole number from {low} to {high}.")
        out[key] = value
    if not isinstance(body.get("accepting"), bool):
        raise bad("Choose whether online booking is on.")
    out["accepting"] = body["accepting"]
    db.set_setting(conn, "booking_settings", json.dumps(out))
    db.audit(conn, "onlineBookingSettings", json.dumps(out), role=actor["role"], name=actor["name"])
    return out


# ---------- slots ----------

def day_slots(conn, day):
    """Every start time of the day with the places left (None = no limit). Past times are never available."""
    conf = settings(conn)
    taken = {r["scheduled_time"]: r["n"] for r in conn.execute(
        "SELECT scheduled_time, COUNT(*) n FROM online_bookings WHERE scheduled_date=? AND status<>'cancelled' "
        "GROUP BY scheduled_time", (day,))}
    left_today = max(0, conf["daily_cap"] - sum(taken.values())) if conf["daily_cap"] else None
    now = manila_now()
    out = []
    for slot in SLOTS:
        future = datetime.fromisoformat(f"{day}T{slot}:00").replace(tzinfo=service.MANILA) > now
        if not future or not conf["accepting"]:
            left = 0
        else:
            limits = [left_today] if left_today is not None else []
            if conf["slot_capacity"]:
                limits.append(max(0, conf["slot_capacity"] - taken.get(slot, 0)))
            left = min(limits) if limits else None
        out.append({"time": slot, "remaining": left, "available": left != 0})
    return out, conf, left_today


# ---------- price ----------

def vehicle_class(menu, vehicle_type, model):
    """A listed model decides the pricing class, exactly as at the counter."""
    key = service.vehicle_model_key(model) if model else None
    if key:
        key = service.VEHICLE_ALIASES.get(key, key)
        overrides = {service.vehicle_model_key(n): c for n, c in menu.get("vehicleModels", {}).items()}
        listed = overrides.get(key, service.VEHICLE_CLASSES.get(key))
        if listed:
            return listed
    return VEHICLES[vehicle_type]


def quote(menu, klass, service_id, addon_ids):
    """(service name, add-on ids kept, estimated total or None, fixed/from/quote)."""
    rows = {r["id"]: r for r in menu["services"] if r["active"]}
    main = rows.get(service_id)
    if not main and service_id not in QUOTE_SERVICES:
        raise bad("Choose a service from the list.")
    included = set(main["includes"]) if main else set()
    names, kept = [main["name"] if main else QUOTE_SERVICES[service_id]], []
    total, kind = 0, "fixed"
    lines = [main]
    for addon in dict.fromkeys(addon_ids):
        row = rows.get(addon)
        if not row or row["category"] != "addon":
            raise bad("Choose add-ons from the list.")
        if addon in included or addon == service_id:
            continue
        lines.append(row)
        kept.append(addon)
        names.append(row["name"])
    for row in lines:
        base = row["prices"].get(klass) if row else None
        if not is_num(base):
            return " + ".join(names), kept, None, "quote"
        if row["starts"]:
            kind = "from"
            base = row["min"] if row["min"] is not None else base     # same starting amount as the POS
        total += round(base * 100)
    return " + ".join(names), kept, total / 100, kind


# ---------- create ----------

def view(row):
    out = {k: row[k] for k in ("id", "booking_code", "source", "customer_name", "customer_phone", "vehicle_type",
                               "vehicle_class", "vehicle_model", "plate_number", "service_id", "service_name",
                               "estimated_price", "price_kind", "scheduled_date", "scheduled_time", "notes", "status",
                               "ticket_id", "created_at", "updated_at", "notified_at")}
    out["addons"] = json.loads(row["addons_json"])
    return out


def create(conn, body):
    """Runs inside one write transaction, so two customers can never take the same last place."""
    if not isinstance(body, dict):
        raise bad("Invalid request.")
    source = body.get("source")
    if source not in ("website", "messenger"):
        raise bad("Invalid booking source.")
    name = text(body, "customer_name", "name", 100, required=True)
    phone = phone_number(body.get("customer_phone"))
    vehicle = text(body, "vehicle_type", "vehicle type", 20, required=True).lower()
    if vehicle not in VEHICLES:
        raise bad("Choose a vehicle type from the list.")
    model = text(body, "vehicle_model", "vehicle model", 80)
    plate = text(body, "plate_number", "plate number", 20).upper()
    notes = text(body, "notes", "notes", 500)
    psid = text(body, "messenger_psid", "Messenger ID", 40) or None
    service_id = text(body, "service_id", "service", 48, required=True)
    addons = body.get("addons") or []
    if not isinstance(addons, list) or len(addons) > 20 or not all(isinstance(a, str) for a in addons):
        raise bad("Choose add-ons from the list.")
    day = bookable_day(body.get("scheduled_date"))
    slot = body.get("scheduled_time")
    if slot not in SLOTS:
        raise bad("Choose a start time from 8:00 AM to 5:00 PM.")
    menu = service.latest_menu(conn)
    klass = vehicle_class(menu, vehicle, model)
    service_name, kept, price, kind = quote(menu, klass, service_id, addons)

    since = (datetime.now().astimezone() - timedelta(minutes=DUPLICATE_MINUTES)).astimezone(service.timezone.utc)
    since = since.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    same = conn.execute("SELECT * FROM online_bookings WHERE customer_phone=? AND scheduled_date=? AND scheduled_time=? "
                        "AND status<>'cancelled' AND created_at>=? ORDER BY id DESC LIMIT 1",
                        (phone, day, slot, since)).fetchone()
    if same:
        return view(same), True

    slots, conf, left_today = day_slots(conn, day)
    alternatives = [s["time"] for s in slots if s["available"]]
    if not conf["accepting"]:
        raise Refused(409, "Online booking is closed right now. Please call or message us.", reason="closed", alternatives=[])
    if left_today == 0:
        raise Refused(409, "That day is fully booked. Please choose another date.", reason="day_full", alternatives=[])
    if slot not in alternatives:
        passed = datetime.fromisoformat(f"{day}T{slot}:00").replace(tzinfo=service.MANILA) <= manila_now()
        raise Refused(409, "That time has already passed." if passed else "That time is fully booked.",
                      reason="past" if passed else "slot_full", alternatives=alternatives)
    still_open = conn.execute("SELECT COUNT(*) FROM online_bookings WHERE customer_phone=? AND scheduled_date>=? "
                              "AND status IN ('pending','confirmed')",
                              (phone, manila_now().date().isoformat())).fetchone()[0]
    if still_open >= MAX_OPEN_PER_PHONE:
        raise Refused(429, "This number already has several bookings. Please call or message us.", reason="too_many")

    now = service.iso_now()
    cur = conn.execute(
        "INSERT INTO online_bookings(source,customer_name,customer_phone,messenger_psid,vehicle_type,vehicle_class,"
        "vehicle_model,plate_number,service_id,service_name,addons_json,estimated_price,price_kind,scheduled_date,"
        "scheduled_time,notes,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (source, name, phone, psid, vehicle, klass, model, plate, service_id, service_name, json.dumps(kept), price,
         kind, day, slot, notes, now, now))
    conn.execute("UPDATE online_bookings SET booking_code=? WHERE id=?", (f"AAS-{1000 + cur.lastrowid}", cur.lastrowid))
    return view(find(conn, cur.lastrowid)), False


# ---------- staff ----------

def find(conn, booking_id):
    row = conn.execute("SELECT * FROM online_bookings WHERE id=?", (booking_id,)).fetchone()
    if not row:
        raise Refused(404, "Booking not found.")
    return row


def set_status(conn, booking_id, status, ticket_id, actor):
    if status not in STATUSES:
        raise bad("Invalid booking status.")
    if ticket_id is not None and (status != "in_bay" or not isinstance(ticket_id, str)
                                  or not service.TICKET_RE.fullmatch(ticket_id)):
        raise bad("Invalid service order.")
    row = find(conn, booking_id)
    if row["status"] == status:
        if ticket_id and row["ticket_id"] and ticket_id != row["ticket_id"]:
            raise Refused(409, "Another device already made a Service Order for this booking.", reason="converted")
        if not ticket_id or ticket_id == row["ticket_id"]:
            return view(row)
    elif status not in MOVES[row["status"]]:
        raise Refused(409, f"This booking is already {row['status'].replace('_', ' ')}.", reason="status")
    conn.execute("UPDATE online_bookings SET status=?, ticket_id=COALESCE(?,ticket_id), updated_at=? WHERE id=?",
                 (status, ticket_id, service.iso_now(), booking_id))
    db.audit(conn, "onlineBookingStatus", f"{row['status']}>{status}", role=actor["role"], name=actor["name"],
             target=row["booking_code"])
    if row["status"] != status:
        customer_notice.queue(conn, row, status)
    return {**view(find(conn, booking_id)), "notice": notice(conn, booking_id)}


def reschedule(conn, booking_id, day, slot, actor):
    """The shop picks a new time, so the booking is confirmed at that time and the customer is told."""
    row = find(conn, booking_id)
    if row["status"] not in ("pending", "confirmed"):
        raise Refused(409, f"This booking is already {row['status'].replace('_', ' ')}.", reason="status")
    day = bookable_day(day)
    if slot not in SLOTS:
        raise bad("Choose a start time from 8:00 AM to 5:00 PM.")
    if datetime.fromisoformat(f"{day}T{slot}:00").replace(tzinfo=service.MANILA) <= manila_now():
        raise bad("That time has already passed.")
    if (day, slot) != (row["scheduled_date"], row["scheduled_time"]):      # a double tap sends nothing twice
        conn.execute("UPDATE online_bookings SET scheduled_date=?, scheduled_time=?, status='confirmed', updated_at=? WHERE id=?",
                     (day, slot, service.iso_now(), booking_id))
        db.audit(conn, "onlineBookingMoved", f"{row['scheduled_date']} {row['scheduled_time']}>{day} {slot}",
                 role=actor["role"], name=actor["name"], target=row["booking_code"])
        customer_notice.queue(conn, find(conn, booking_id), "rescheduled")
    elif row["status"] == "pending":
        return set_status(conn, booking_id, "confirmed", None, actor)
    return {**view(find(conn, booking_id)), "notice": notice(conn, booking_id)}


def notice(conn, booking_id):
    """Was the customer told about the latest confirmation or cancellation?"""
    row = conn.execute("SELECT kind,channel,status FROM booking_notices WHERE booking_id=? ORDER BY id DESC LIMIT 1",
                       (booking_id,)).fetchone()
    if not row:
        return None
    out = dict(row)
    if out["status"] == "failed":       # ready-made message for the "Send text" button
        out["text"] = customer_notice.text_for(find(conn, booking_id), out["kind"], "sms")
    return out


def listing(conn, day_from=None, day_to=None, status=None):
    """Default: today onwards, plus older requests nobody has answered yet."""
    if status and status not in STATUSES:
        raise bad("Invalid booking status.")
    where, params = [], []
    if day_from or day_to:
        for value, op in ((day_from, ">="), (day_to, "<=")):
            if value:
                where.append(f"b.scheduled_date{op}?")
                params.append(parse_day(value).isoformat())
    else:
        where.append("(b.scheduled_date>=? OR b.status IN ('pending','in_bay'))")
        params.append(manila_now().date().isoformat())
    if status:
        where.append("b.status=?")
        params.append(status)
    rows = conn.execute(
        "SELECT b.*, b.status='in_bay' AND b.ticket_id IS NOT NULL AND EXISTS (SELECT 1 FROM events e "
        "WHERE e.kind='service' AND e.status='POSTED' AND json_extract(e.payload_json,'$.ticketId')=b.ticket_id) AS paid "
        "FROM online_bookings b WHERE " + " AND ".join(where) +
        " ORDER BY b.scheduled_date, b.scheduled_time, b.id LIMIT 500", params).fetchall()
    out = []
    for row in rows:
        item = view(row)
        if row["paid"]:
            item["status"] = "completed"       # its Service Order has been paid
        item["notice"] = notice(conn, row["id"])
        out.append(item)
    pending = conn.execute("SELECT COUNT(*) n, MAX(id) latest FROM online_bookings WHERE status='pending'").fetchone()
    return {"bookings": out, "pending": pending["n"], "latest_pending_id": pending["latest"] or 0,
            "settings": settings(conn), "server_time": service.iso_now()}


# ---------- Messenger assistant memory ----------

def _thread(conn, psid):
    if not re.fullmatch(r"[0-9]{5,40}", psid):
        raise bad("Invalid Messenger ID.")
    return conn.execute("SELECT * FROM messenger_threads WHERE psid=?", (psid,)).fetchone()


def thread_view(conn, psid):
    row = _thread(conn, psid)
    return {"messages": json.loads(row["messages_json"]) if row else [], "handoff_until": row["handoff_until"] if row else None}


def save_thread(conn, psid, body):
    """claim_mid returns claimed=False when Facebook delivers the same message again."""
    row = _thread(conn, psid)
    if not isinstance(body, dict):
        raise bad("Invalid request.")
    messages = json.loads(row["messages_json"]) if row else []
    mids = json.loads(row["mids_json"]) if row else []
    handoff = row["handoff_until"] if row else None
    out = {}
    mid = body.get("claim_mid")
    if mid is not None:
        if not isinstance(mid, str) or not 0 < len(mid) <= 300:
            raise bad("Invalid message ID.")
        out["claimed"] = mid not in mids
        mids = [m for m in mids if m != mid] + [mid]
    if "messages" in body:
        messages = body["messages"]
        if not isinstance(messages, list) or not all(
                isinstance(m, dict) and m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)
                and len(m["content"]) <= 2000 for m in messages):
            raise bad("Invalid conversation.")
        messages = [{"role": m["role"], "content": m["content"]} for m in messages[-THREAD_MESSAGES:]]
    if "handoff_until" in body:
        handoff = body["handoff_until"]
        if handoff is not None and (not isinstance(handoff, str) or service.parse_ms(handoff) is None):
            raise bad("Invalid handoff time.")
    old = (datetime.now(service.timezone.utc) - timedelta(days=THREAD_DAYS)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    conn.execute("DELETE FROM messenger_threads WHERE updated_at<?", (old,))
    conn.execute("INSERT INTO messenger_threads(psid,messages_json,mids_json,handoff_until,updated_at) VALUES(?,?,?,?,?) "
                 "ON CONFLICT(psid) DO UPDATE SET messages_json=excluded.messages_json, mids_json=excluded.mids_json, "
                 "handoff_until=excluded.handoff_until, updated_at=excluded.updated_at",
                 (psid, json.dumps(messages), json.dumps(mids[-THREAD_MIDS:]), handoff, service.iso_now()))
    out["thread"] = {"messages": messages, "handoff_until": handoff}
    return out
