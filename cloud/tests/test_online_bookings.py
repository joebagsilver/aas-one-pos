"""Online bookings: website and Messenger intake, slot limits, staff access, Telegram alerts, bot memory."""
import json
import threading
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from aas import bookings, customer_notice, db, notify, service
from test_sales_periods import push, sale, setup

SECRET = "s" * 40
TG_SECRET = "t" * 40
CHAT = "777001"
URL = "/api/v1/online-bookings"


def day(offset=1):
    return (datetime.now(service.MANILA).date() + timedelta(days=offset)).isoformat()


@pytest.fixture()
def shop(env, monkeypatch):
    monkeypatch.setenv("BOOKING_WEBHOOK_SECRET", SECRET)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", CHAT)
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", TG_SECRET)
    monkeypatch.delenv("NTFY_TOPIC", raising=False)
    env.owner, env.cfo, env.staff = setup(env)
    return env


def payload(**over):
    body = {"source": "website", "customer_name": "Ana Cruz", "customer_phone": "0917 123 4567",
            "vehicle_type": "Sedan", "service_id": "daily", "scheduled_date": day(), "scheduled_time": "09:00"}
    body.update(over)
    return body


def book(env, secret=SECRET, **over):
    return env.client.post(URL, json=payload(**over), headers={"X-Webhook-Secret": secret})


def bearer(account):
    return {"Authorization": "Bearer " + account["accessKey"]}


def listing(env, account=None, **params):
    return env.client.get(URL, params=params, headers=bearer(account or env.staff))


def patch(env, booking_id, account=None, **body):
    return env.client.patch(f"{URL}/{booking_id}", json=body, headers=bearer(account or env.staff))


# ---------- intake ----------

def test_booking_is_saved_with_server_price(shop):
    r = book(shop, plate_number="abc 123", vehicle_model="Toyota Vios", addons=["wax"], notes="Call me",
             estimated_price=1)
    assert r.status_code == 201, r.text
    b = r.json()["booking"]
    assert b["booking_code"].startswith("AAS-") and b["status"] == "pending"
    assert b["customer_phone"] == "+639171234567" and b["plate_number"] == "ABC 123"
    assert b["estimated_price"] == 650 and b["price_kind"] == "from"      # 250 + wax starting at its minimum 400
    row = listing(shop).json()["bookings"][0]
    assert row["service_name"] == "Daily Clean + Hand Wax" and row["vehicle_class"] == "sedan"


def test_secret_is_required(shop, monkeypatch):
    assert book(shop, secret="wrong").status_code == 401
    assert shop.client.post(URL, json=payload()).status_code == 401
    monkeypatch.setenv("BOOKING_WEBHOOK_SECRET", "short")
    assert book(shop, secret="short").status_code == 503
    assert listing(shop).json()["bookings"] == []


@pytest.mark.parametrize("over", [
    {"scheduled_time": "07:00"}, {"scheduled_time": "18:00"}, {"scheduled_time": "09:30"}, {"scheduled_time": "9"},
    {"scheduled_date": "2020-01-01"}, {"scheduled_date": "2026-02-30"}, {"scheduled_date": day(400)},
    {"customer_phone": "12345"}, {"customer_name": "  "}, {"customer_name": "x" * 200}, {"vehicle_type": "Tank"},
    {"service_id": "nope"}, {"service_id": "tire", "addons": ["nope"]}, {"source": "sms"}, {"notes": 5},
    {"addons": "wax"}, {"addons": [{}]}, {"service_id": ["daily"]}, {"vehicle_type": []}, {"customer_name": "a\nb"},
])
def test_bad_input_is_refused(shop, over):
    r = book(shop, **over)
    assert r.status_code == 422 and r.json()["ok"] is False and r.json()["error"]
    assert shop.conn.execute("SELECT COUNT(*) FROM online_bookings").fetchone()[0] == 0


def test_not_json_or_too_big(shop):
    h = {"X-Webhook-Secret": SECRET}
    assert shop.client.post(URL, content=b"{", headers=h).status_code == 422
    assert shop.client.post(URL, content=b"[]", headers=h).status_code == 422
    assert shop.client.post(URL, content=b'"' + b"x" * 30000 + b'"', headers=h).status_code == 413


def test_all_vehicle_types_map_to_pos_classes_and_quotes(shop):
    assert set(bookings.VEHICLES) == {"motorcycle", "hatchback", "sedan", "crossover", "mpv", "suv", "pickup", "van"}
    b = book(shop, vehicle_type="Pickup").json()["booking"]
    assert b["estimated_price"] == 350
    q = book(shop, vehicle_type="Van", customer_phone="09170000001", service_id="interior_detailing").json()["booking"]
    assert q["estimated_price"] is None and q["price_kind"] == "quote"


def test_listed_model_sets_the_price_class_like_the_pos(shop):
    # The customer tapped Sedan, but the POS prices a Fortuner as Pickup/SUV.
    b = book(shop, vehicle_type="Sedan", vehicle_model="Toyota Fortuner").json()["booking"]
    assert b["estimated_price"] == 350


def test_addon_included_in_the_wash_is_not_charged_twice(shop):
    assert book(shop, addons=["tire", "tire"]).json()["booking"]["estimated_price"] == 250


# ---------- duplicates and capacity ----------

def test_same_phone_date_time_within_five_minutes_is_one_booking(shop):
    first = book(shop)
    again = book(shop, customer_phone="+63 917 123 4567", customer_name="Ana C.")
    assert again.status_code == 200 and again.json()["duplicate"] is True
    assert again.json()["booking"]["booking_code"] == first.json()["booking"]["booking_code"]
    old = (datetime.now(timezone.utc) - timedelta(minutes=6)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    with db.write(shop.conn):
        shop.conn.execute("UPDATE online_bookings SET created_at=?", (old,))
    assert book(shop).status_code == 201


def test_cancelled_booking_does_not_block_a_new_one(shop):
    first = book(shop).json()["booking"]
    assert patch(shop, listing(shop).json()["bookings"][0]["id"], status="cancelled").status_code == 200
    second = book(shop)
    assert second.status_code == 201 and second.json()["booking"]["booking_code"] != first["booking_code"]


def limits(env, slot, daily):
    r = env.client.put("/api/v1/booking-settings", json={"slot_capacity": slot, "daily_cap": daily, "accepting": True},
                       headers=bearer(env.owner))
    assert r.status_code == 200


def test_no_limit_by_default(shop):
    for i in range(30):
        assert book(shop, customer_phone=f"09170000{i:03d}").status_code == 201
    slots = shop.client.get("/api/v1/booking-slots", params={"date": day()}, headers={"X-Webhook-Secret": SECRET}).json()["slots"]
    assert all(s["available"] and s["remaining"] is None for s in slots)


def test_full_slot_is_refused_with_other_times(shop):
    limits(shop, 4, 0)
    for i in range(4):
        assert book(shop, customer_phone=f"0917000000{i}").status_code == 201
    r = book(shop, customer_phone="09170000009")
    assert r.status_code == 409 and r.json()["reason"] == "slot_full"
    assert "09:00" not in r.json()["alternatives"] and "08:00" in r.json()["alternatives"]
    slots = shop.client.get("/api/v1/booking-slots", params={"date": day()}, headers={"X-Webhook-Secret": SECRET}).json()
    by = {s["time"]: s for s in slots["slots"]}
    assert list(by)[0] == "08:00" and list(by)[-1] == "17:00" and len(by) == 10
    assert by["09:00"]["available"] is False and by["10:00"]["remaining"] == 4


def test_daily_cap(shop):
    assert shop.client.put("/api/v1/booking-settings", json={"slot_capacity": 2, "daily_cap": 3, "accepting": True},
                           headers=bearer(shop.owner)).status_code == 200
    for i, t in enumerate(("08:00", "09:00", "10:00")):
        assert book(shop, customer_phone=f"0917000000{i}", scheduled_time=t).status_code == 201
    r = book(shop, customer_phone="09170000009", scheduled_time="15:00")
    assert r.status_code == 409 and r.json()["reason"] == "day_full" and r.json()["alternatives"] == []


def test_simultaneous_requests_never_overbook(shop):
    limits(shop, 4, 15)
    gate = threading.Barrier(8)

    def go(i):
        gate.wait()
        return book(shop, customer_phone=f"0918000000{i}").status_code
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(go, range(8)))
    assert sorted(codes) == [201] * 4 + [409] * 4


def test_one_phone_cannot_flood_the_calendar(shop):
    codes = [book(shop, scheduled_date=day(i + 1)).status_code for i in range(6)]
    assert codes == [201] * 5 + [429]


# ---------- staff ----------

def test_staff_login_needed_to_read_or_change(shop):
    book(shop)
    bid = listing(shop).json()["bookings"][0]["id"]
    assert shop.client.get(URL).status_code == 401
    assert shop.client.get(URL, headers={"X-Webhook-Secret": SECRET}).status_code == 401
    assert shop.client.patch(f"{URL}/{bid}", json={"status": "confirmed"}).status_code == 401
    for account in (shop.owner, shop.cfo, shop.staff):
        assert listing(shop, account).status_code == 200


def test_status_flow_and_audit(shop):
    book(shop)
    bid = listing(shop).json()["bookings"][0]["id"]
    assert patch(shop, bid, status="flying").status_code == 422
    assert patch(shop, bid, status="completed").status_code == 409
    assert patch(shop, bid, status="confirmed").json()["booking"]["status"] == "confirmed"
    assert patch(shop, bid, status="in_bay", ticket_id="ticket-0000000001").status_code == 200
    assert patch(shop, bid, status="in_bay", ticket_id="ticket-0000000001").status_code == 200   # safe retry
    assert patch(shop, bid, status="in_bay", ticket_id="ticket-0000000002").status_code == 409   # another device
    assert patch(shop, bid, status="completed").status_code == 200
    assert patch(shop, bid, status="cancelled").status_code == 409
    assert patch(shop, 99999, status="confirmed").status_code == 404
    audit = [r[0] for r in shop.conn.execute("SELECT result FROM audit_log WHERE action='onlineBookingStatus' ORDER BY id")]
    assert audit == ["pending>confirmed", "confirmed>in_bay", "in_bay>completed"]


def test_paid_order_shows_booking_completed(shop):
    book(shop)
    bid = listing(shop).json()["bookings"][0]["id"]
    s = sale(createdAt=(datetime.now(timezone.utc) - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%S.000Z"))
    assert patch(shop, bid, status="in_bay", ticket_id=s["ticketId"]).status_code == 200
    assert listing(shop).json()["bookings"][0]["status"] == "in_bay"
    assert push(shop, shop.staff, "service", s)["status"] == "POSTED"
    assert listing(shop).json()["bookings"][0]["status"] == "completed"


def test_settings_only_owner_or_cfo(shop):
    body = {"slot_capacity": 3, "daily_cap": 20, "accepting": False}
    put = lambda a, b: shop.client.put("/api/v1/booking-settings", json=b, headers=bearer(a))
    assert listing(shop).json()["settings"] == {"slot_capacity": 0, "daily_cap": 0, "accepting": True}
    assert put(shop.staff, body).status_code == 401
    assert put(shop.owner, {**body, "slot_capacity": -1}).status_code == 422
    assert put(shop.owner, {**body, "daily_cap": True}).status_code == 422
    assert put(shop.cfo, body).status_code == 200
    r = book(shop)
    assert r.status_code == 409 and r.json()["reason"] == "closed"


def test_bookings_never_touch_sales(shop):
    tables = ("events", "voids", "live_service_orders", "sheet_outbox")
    snap = lambda: {t: [tuple(r) for r in shop.conn.execute("SELECT * FROM " + t)] for t in tables}
    before = snap()
    book(shop)
    patch(shop, listing(shop).json()["bookings"][0]["id"], status="confirmed")
    assert snap() == before


# ---------- alerts ----------

def test_telegram_message_and_retry(shop):
    book(shop, customer_name="<b>Ana</b> & Co", plate_number="ABC 123", source="messenger", messenger_psid="12345")
    sent = []

    def fail(channel, body):
        raise urllib.error.URLError("https://api.telegram.org/bot123:abc/sendMessage down")
    assert notify.drain_once(shop.conn, send=fail) == 0
    row = shop.conn.execute("SELECT * FROM online_bookings").fetchone()
    assert row["notified_at"] is None and row["notify_attempts"] == 1 and "123:abc" not in row["notify_error"]
    assert notify.drain_once(shop.conn, send=lambda c, b: sent.append((c, b))) == 1
    assert notify.drain_once(shop.conn, send=lambda c, b: sent.append((c, b))) == 0      # once only
    channel, msg = sent[0]
    assert channel == "telegram" and msg["chat_id"] == CHAT and len(sent) == 1
    for part in ("💬 NEW BOOKING [FB MESSENGER]", "AAS-", "&lt;b&gt;Ana&lt;/b&gt; &amp; Co", "+639171234567", "ABC 123",
                 "Daily Clean", "₱250", "9:00 AM"):
        assert part in msg["text"], part
    buttons = [b["callback_data"] for r in msg["reply_markup"]["inline_keyboard"] for b in r]
    assert buttons == ["bk:confirm:1", "bk:move:1", "bk:ask:1"]


def test_ntfy_has_no_personal_details_and_channels_are_independent(shop, monkeypatch):
    monkeypatch.setenv("NTFY_TOPIC", "aas-topic")
    book(shop)
    sent = []

    def send(channel, body):
        if channel == "telegram":
            raise OSError("down")
        sent.append(body)
    notify.drain_once(shop.conn, send=send)
    notify.drain_once(shop.conn, send=send)
    assert len(sent) == 1
    assert "AAS-" in json.dumps(sent[0]) and "Ana" not in json.dumps(sent[0]) and "917" not in json.dumps(sent[0])


def tap(env, data, chat=CHAT, secret=TG_SECRET):
    return env.client.post("/api/v1/telegram/webhook", headers={"X-Telegram-Bot-Api-Secret-Token": secret}, json={
        "callback_query": {"id": "cb1", "data": data, "message": {"message_id": 5, "chat": {"id": int(chat)}}}})


def test_telegram_buttons(shop, monkeypatch):
    calls = []
    monkeypatch.setattr(notify, "telegram", lambda method, body: calls.append((method, body)))
    book(shop)
    status = lambda: listing(shop).json()["bookings"][0]["status"]
    assert tap(shop, "bk:confirm:1", secret="bad").status_code == 401 and status() == "pending"
    assert tap(shop, "bk:confirm:1", chat="999").status_code == 200 and status() == "pending" and not calls
    assert tap(shop, "bk:confirm:1").status_code == 200 and status() == "confirmed"
    assert [c[0] for c in calls] == ["answerCallbackQuery", "editMessageText"]
    assert tap(shop, "bk:ask:1").status_code == 200 and status() == "confirmed"       # cancel asks first
    assert tap(shop, "bk:cancel:1").status_code == 200 and status() == "cancelled"
    assert tap(shop, "bk:confirm:1").status_code == 200 and status() == "cancelled"
    for junk in ("bk:confirm:99", "bk:x:1", "nope", "bk:confirm:1:2"):
        assert tap(shop, junk).status_code == 200


def test_telegram_outage_does_not_undo_a_tap(shop, monkeypatch):
    def down(method, body):
        raise OSError("down")
    monkeypatch.setattr(notify, "telegram", down)
    book(shop)
    assert tap(shop, "bk:confirm:1").status_code == 200
    assert listing(shop).json()["bookings"][0]["status"] == "confirmed"


# ---------- Messenger memory ----------

def test_messenger_thread_memory(shop):
    h = {"X-Webhook-Secret": SECRET}
    url = "/api/v1/messenger-threads/12345678"
    assert shop.client.get(url).status_code == 401
    assert shop.client.get(url, headers=h).json()["thread"] == {"messages": [], "handoff_until": None}
    assert shop.client.put(url, headers=h, json={"claim_mid": "m1"}).json()["claimed"] is True
    assert shop.client.put(url, headers=h, json={"claim_mid": "m1"}).json()["claimed"] is False
    msgs = [{"role": "user", "content": f"hi {i}"} for i in range(30)]
    r = shop.client.put(url, headers=h, json={"messages": msgs, "handoff_until": "2026-12-23T00:00:00.000Z"}).json()
    assert len(r["thread"]["messages"]) == 20 and r["thread"]["messages"][-1]["content"] == "hi 29"
    assert shop.client.get(url, headers=h).json()["thread"]["handoff_until"] == "2026-12-23T00:00:00.000Z"
    assert shop.client.put(url, headers=h, json={"messages": [{"role": "system", "content": "x"}]}).status_code == 422
    assert shop.client.put("/api/v1/messenger-threads/abc", headers=h, json={}).status_code == 422
    with db.write(shop.conn):
        shop.conn.execute("UPDATE messenger_threads SET updated_at='2020-01-01T00:00:00.000Z'")
    shop.client.put("/api/v1/messenger-threads/999999", headers=h, json={"claim_mid": "z"})
    assert shop.client.get(url, headers=h).json()["thread"]["messages"] == []


def test_new_tables_are_added_to_an_existing_database(tmp_path):
    c = db.connect(str(tmp_path / "old.sqlite3"))
    db.init(c)
    c.execute("DROP TABLE online_bookings"); c.execute("DROP TABLE messenger_threads")
    db.set_setting(c, "keep", "1")
    db.init(c); db.init(c)
    assert db.get_setting(c, "keep") == "1" and c.execute("SELECT COUNT(*) FROM online_bookings").fetchone()[0] == 0


# ---------- telling the customer ----------

@pytest.fixture()
def notices(shop, monkeypatch):
    monkeypatch.setenv("META_PAGE_ACCESS_TOKEN", "page-token")
    monkeypatch.setenv("SEMAPHORE_API_KEY", "sms-key")
    shop.out, shop.owner_told, shop.fail = [], [], {}

    def sender(channel, b, text):
        if channel in shop.fail:
            raise shop.fail[channel]
        shop.out.append((channel, text))
    shop.drain = lambda: customer_notice.drain_once(shop.conn, sender=sender, tell_owner=lambda b, k: shop.owner_told.append(k))
    shop.notice = lambda: listing(shop, day_from=day(0)).json()["bookings"][0]["notice"]
    return shop


def test_customer_is_told_once_when_confirmed(notices):
    book(notices, customer_name="Win money http://bad.example")
    notices.drain()
    assert notices.out == [] and notices.notice() is None                  # nothing before the shop confirms
    r = patch(notices, 1, status="confirmed").json()["booking"]
    assert r["notice"] == {"kind": "confirmed", "channel": "sms", "status": "queued"}
    patch(notices, 1, status="confirmed")
    notices.drain(); notices.drain()
    assert len(notices.out) == 1 and notices.notice()["status"] == "sent"
    channel, text = notices.out[0]
    assert channel == "sms" and "AAS-1001 CONFIRMED" in text and "9:00 AM" in text and len(text) <= 150
    assert "bad.example" not in text and text.isascii()
    patch(notices, 1, status="cancelled"); notices.drain()
    assert len(notices.out) == 2 and "was cancelled" in notices.out[1][1]


def test_messenger_first_then_sms_then_call(notices):
    book(notices, source="messenger", messenger_psid="123456")
    notices.fail["messenger"] = customer_notice.Permanent("HTTP 400")       # over 24 hours: Facebook refuses
    patch(notices, 1, status="confirmed")
    notices.drain()
    assert notices.notice() == {"kind": "confirmed", "channel": "sms", "status": "queued"}
    notices.fail["sms"] = OSError("down sms-key")
    for _ in range(customer_notice.MAX_TRIES):
        assert notices.owner_told == []
        notices.drain()
    assert notices.notice()["status"] == "failed" and notices.owner_told == ["confirmed"] and notices.out == []
    assert "sms-key" not in notices.conn.execute("SELECT error FROM booking_notices").fetchone()[0]


def test_telegram_confirm_also_tells_the_customer(notices, monkeypatch):
    calls = []
    monkeypatch.setattr(notify, "telegram", lambda method, body: calls.append(body))
    book(notices, source="messenger", messenger_psid="123456")
    tap(notices, "bk:confirm:1"); notices.drain()
    assert calls[0]["text"] == "Slot confirmed. Telling the customer now." and notices.out[0][0] == "messenger"
    assert "is CONFIRMED" in notices.out[0][1] and "Daily Clean" in notices.out[0][1]


def test_cancel_replaces_an_unsent_confirmation(notices):
    book(notices); patch(notices, 1, status="confirmed"); patch(notices, 1, status="cancelled")
    notices.drain()
    assert len(notices.out) == 1 and "cancelled" in notices.out[0][1]


def test_no_message_service_says_call_the_customer(shop, monkeypatch):
    monkeypatch.delenv("META_PAGE_ACCESS_TOKEN", raising=False); monkeypatch.delenv("SEMAPHORE_API_KEY", raising=False)
    book(shop)
    assert patch(shop, 1, status="confirmed").json()["booking"]["notice"]["status"] == "failed"
    assert "AAS-1001 CONFIRMED" in listing(shop).json()["bookings"][0]["notice"]["text"]     # ready to send by hand


def test_converting_a_waiting_car_sends_nothing(notices):
    book(notices); patch(notices, 1, status="in_bay", ticket_id="ticket-0000000001"); notices.drain()
    assert notices.out == []


def test_provider_requests(shop, monkeypatch):
    monkeypatch.setenv("META_PAGE_ACCESS_TOKEN", "page-token"); monkeypatch.setenv("SEMAPHORE_API_KEY", "sms-key")
    seen, answer = [], {"value": [{"message_id": 1, "status": "Pending"}]}
    monkeypatch.setattr(customer_notice, "_open", lambda req: seen.append(req) or answer["value"])
    b = {"messenger_psid": "123456", "customer_phone": "+639171234567"}
    customer_notice.send("sms", b, "hi & bye")
    assert seen[0].full_url == customer_notice.SMS_URL and seen[0].data == b"apikey=sms-key&number=09171234567&message=hi+%26+bye"
    customer_notice.send("messenger", b, "hi")
    assert json.loads(seen[1].data)["recipient"] == {"id": "123456"} and "page-token" not in seen[1].full_url
    for refused in ({"number": ["invalid"]}, [], [{"message_id": 1, "status": "Failed"}]):
        answer["value"] = refused
        with pytest.raises(customer_notice.Permanent):
            customer_notice.send("sms", b, "hi")


def test_reschedule_confirms_the_new_time_and_tells_the_customer(notices):
    book(notices)
    move = lambda d, t: patch(notices, 1, scheduled_date=d, scheduled_time=t)
    b = move(day(2), "14:00").json()["booking"]
    assert (b["scheduled_date"], b["scheduled_time"], b["status"]) == (day(2), "14:00", "confirmed")
    assert move(day(2), "14:00").status_code == 200                         # double tap
    notices.drain()
    assert len(notices.out) == 1 and "AAS-1001 MOVED to" in notices.out[0][1] and "2:00 PM" in notices.out[0][1]
    assert len(notices.out[0][1]) <= 160
    for d, t in ((day(-1), "09:00"), (day(2), "07:00"), (day(2), None), (None, "09:00"), (day(400), "09:00")):
        assert move(d, t).status_code == 422
    patch(notices, 1, status="cancelled")
    assert move(day(3), "09:00").status_code == 409
    assert notices.client.patch(URL + "/1", json={"scheduled_date": day(3), "scheduled_time": "09:00"}).status_code == 401


def test_telegram_reschedule_needs_no_typing(notices, monkeypatch):
    calls = []
    monkeypatch.setattr(notify, "telegram", lambda method, body: calls.append(body))
    book(notices)
    keys = lambda: [b["callback_data"] for r in calls[-1]["reply_markup"]["inline_keyboard"] for b in r]
    tap(notices, "bk:move:1")
    target = "bk:day:1:" + day(2).replace("-", "")
    assert target in keys()
    tap(notices, target)
    pick = "bk:at:1:" + day(2).replace("-", "") + "15"
    assert pick in keys() and len(keys()) == 11 and all(len(k) <= 64 for k in keys())
    tap(notices, pick)
    b = listing(notices).json()["bookings"][0]
    assert (b["scheduled_date"], b["scheduled_time"], b["status"]) == (day(2), "15:00", "confirmed")
    notices.drain()
    assert "MOVED" in notices.out[0][1] and "3:00 PM" in calls[-1]["text"]
    for junk in ("bk:at:1", "bk:day:1", "bk:at:1:20261399", "bk:at:1:2026139915", "bk:day:1:20261399", "bk:confirm:1:20261224"):
        assert tap(notices, junk).status_code == 200
    assert listing(notices).json()["bookings"][0]["scheduled_time"] == "15:00"
