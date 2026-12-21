"""Release safety checks (2026-12-21): duplicate payments, several cashier devices, late (offline) sync."""
import uuid
from test_sales_periods import sale, food, setup, push
from test_password_auth import login, fields, CASHIER, OWNER


def summary(env, cfo, start, end):
    r = env.call(action="salesSummary", period="custom", start=start, end=end, **fields(cfo))
    assert r["ok"], r
    return r["summary"]


def report(env, cfo, start, end):
    return env.call(action="salesReport", start=start, end=end, **fields(cfo))["report"]["totals"]


def test_same_payment_resent_is_counted_once(env):
    owner, cfo, cashier = setup(env)
    s = sale(createdAt="2026-12-15T03:00:00.000Z")
    for _ in range(3):   # retries after a dropped connection
        assert push(env, cashier, "service", s)["status"] == "POSTED"
    assert env.conn.execute("SELECT COUNT(*) FROM events WHERE client_uuid=?", (s["id"],)).fetchone()[0] == 1
    assert summary(env, cfo, "2026-12-15", "2026-12-15")["totalCents"] == 40000
    changed = dict(s, total=1, items=s["items"][:1])
    out = env.call(action="pushEvents", **fields(cashier), events=[{"id": s["id"], "kind": "service", "payload": changed}])
    assert not out["results"][0]["accepted"]        # an ID cannot be reused with different data


def test_second_payment_for_same_order_is_held_not_counted(env):
    owner, cfo, cashier = setup(env)
    first = sale(createdAt="2026-12-15T03:00:00.000Z", receiptNo="SER-A")
    second = sale(createdAt="2026-12-15T03:05:00.000Z", receiptNo="SER-B", ticketId=first["ticketId"])
    assert push(env, cashier, "service", first)["status"] == "POSTED"
    held = push(env, cashier, "service", second)["status"]
    assert held.startswith("REVIEW") and "Duplicate payment" in held and "SER-A" in held
    day = summary(env, cfo, "2026-12-15", "2026-12-15")
    assert day["totalCents"] == 40000 and day["paidServiceCount"] == 1 and day["reviewCount"] == 1
    assert report(env, cfo, "2026-12-15", "2026-12-15")["netCents"] == 40000
    # After the first payment is voided the order may be paid again (corrected receipt).
    assert env.call(action="voidSale", pin=OWNER, kind="service", saleId=first["id"], reason="Wrong amount")["ok"]
    third = sale(createdAt="2026-12-15T03:10:00.000Z", receiptNo="SER-C", ticketId=first["ticketId"])
    assert push(env, cashier, "service", third)["status"] == "POSTED"
    day = summary(env, cfo, "2026-12-15", "2026-12-15")
    assert day["totalCents"] == 40000 and day["voidCount"] == 1 and day["voidCents"] == 40000


def test_several_devices_and_late_offline_sync_count_on_the_paid_day(env):
    owner, cfo, cashier = setup(env)
    device2 = login(env, "cashier_test", CASHIER)             # a second cashier device signed in
    assert device2["accessKey"] != cashier["accessKey"]
    mon, tue = "2026-12-14T02:00:00.000Z", "2026-12-15T15:30:00.000Z"   # Tue 15 Dec 23:30 Manila
    late_night = "2026-12-15T16:30:00.000Z"                              # Wed 16 Dec 00:30 Manila
    a = [sale(createdAt=mon), sale(createdAt=tue, payment="GCash", tendered=None, change=None, reference="1")]
    b = [sale(createdAt=late_night, payment="Card", tendered=None, change=None, reference="2"),
         food(mon, customerName="Juan", serviceSaleId=a[0]["id"])]
    # Device 2 was offline all week: its sales arrive days later, in one batch, out of order.
    for s in a:
        assert push(env, cashier, "service", s)["status"] == "POSTED"
    batch = [{"id": x["id"], "kind": k, "payload": x} for k, x in (("food", b[1]), ("service", b[0]))]
    out = env.call(action="pushEvents", **fields(device2), events=batch)["results"]
    assert [r["status"] for r in out] == ["POSTED", "POSTED"]
    out = env.call(action="pushEvents", **fields(device2), events=batch)["results"]   # resent after recovery
    assert [r["status"] for r in out] == ["POSTED", "POSTED"]
    assert env.conn.execute("SELECT COUNT(*) FROM events WHERE kind IN ('service','food')").fetchone()[0] == 4
    days = {d: summary(env, cfo, d, d) for d in ("2026-12-14", "2026-12-15", "2026-12-16")}
    assert days["2026-12-14"]["totalCents"] == 40000 + 17100 and days["2026-12-14"]["foodCents"] == 17100
    assert days["2026-12-15"]["totalCents"] == 40000 and days["2026-12-15"]["paymentCents"]["GCash"] == 40000
    assert days["2026-12-16"]["totalCents"] == 40000 and days["2026-12-16"]["paymentCents"]["Card"] == 40000
    week = summary(env, cfo, "2026-12-14", "2026-12-20")
    assert week["totalCents"] == sum(d["totalCents"] for d in days.values()) == 137100
    assert week["paidServiceCount"] == 3 and week["foodCount"] == 1
    assert report(env, cfo, "2026-12-14", "2026-12-20")["netCents"] == week["totalCents"]   # print = dashboard
    for d, s in days.items():
        fin = env.call(action="financeView", day=d, **fields(cfo))["summary"]["totalCents"]
        assert fin == s["totalCents"], d
