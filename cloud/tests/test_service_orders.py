"""Owner/CFO Service Orders list: every order from all devices, read-only, ledger first."""
import uuid
from datetime import datetime, timedelta, timezone
from test_sales_periods import sale, setup, push
from test_password_auth import fields, OWNER
from aas import service


def order(created, status="OPEN", **over):
    o = {"id": "ticket-" + uuid.uuid4().hex[:12], "status": status, "createdAt": created, "ticketNo": "SO-" + uuid.uuid4().hex[:4],
         "plate": "ABC 123", "customerName": "Ana Cruz", "vehicle": "Toyota Innova", "services": "Wash + Wax",
         "detailers": "Mark + Jun", "amountCents": 55000}
    o.update(over)
    return o


def view(env, account, **body):
    r = env.call(action="serviceOrdersView", **fields(account), **body)
    assert r["ok"], r
    return r


def test_service_orders_list_every_status_without_double_counting(env):
    owner, cfo, cashier = setup(env)
    paid = sale(createdAt="2026-12-15T03:00:00.000Z", customerName="Paid Client", plate="PAI 1")
    voided = sale(createdAt="2026-12-15T04:00:00.000Z", customerName="Void Client", plate="VOI 2")
    for s in (paid, voided):
        assert push(env, cashier, "service", s)["status"] == "POSTED"
    assert env.call(action="voidSale", pin=OWNER, kind="service", saleId=voided["id"], reason="Wrong vehicle")["ok"]
    review = sale(createdAt="2026-12-15T05:00:00.000Z", receiptNo="SER-DUP", ticketId=paid["ticketId"])
    assert push(env, cashier, "service", review)["status"].startswith("REVIEW")
    ongoing = order("2026-12-15T06:00:00.000Z", customerName="Waiting Client", plate="ONG 3")
    cancelled = order("2026-12-15T02:00:00.000Z", status="CANCELLED", customerName="Gone Client")
    # The paid order's own live snapshot is still OPEN on the server (terminal update delayed): listed once, as paid.
    stale_paid = order("2026-12-15T02:30:00.000Z", id=paid["ticketId"])
    res = env.call(action="syncLiveOrders", orders=[ongoing, cancelled, stale_paid], **fields(cashier))["results"]
    assert all(r["accepted"] for r in res)

    everything = view(env, cfo, dayFrom="2026-12-15", dayTo="2026-12-15")
    by_id = {o["id"]: o for o in everything["orders"]}
    assert everything["totalCount"] == len(by_id) == 5
    assert by_id[paid["id"]]["status"] == "PAID" and by_id[voided["id"]]["status"] == "VOIDED"
    assert by_id[review["id"]]["status"] == "REVIEW"
    assert by_id[ongoing["id"]]["status"] == "ONGOING" and by_id[ongoing["id"]]["amount"] == 550
    assert by_id[ongoing["id"]]["staff"] == "Mark + Jun" and by_id[ongoing["id"]]["lastSeenAt"]
    assert by_id[cancelled["id"]]["status"] == "CANCELLED"
    assert stale_paid["id"] not in by_id
    p = by_id[paid["id"]]
    assert p["customerName"] == "Paid Client" and p["plate"] == "PAI 1" and p["receipt"] and p["method"]
    assert p["services"] and p["staff"] and p["amount"] == paid["total"]
    assert everything["counts"] == {"ongoing": 1, "paid": 1, "cancelled": 1, "voided": 1, "review": 1}
    dates = [o["date"] for o in everything["orders"]]
    assert dates == sorted(dates, reverse=True)                     # newest first
    for status, expected in (("ongoing", ongoing["id"]), ("paid", paid["id"]), ("cancelled", cancelled["id"]),
                             ("voided", voided["id"]), ("review", review["id"])):
        assert [o["id"] for o in view(env, owner, status=status)["orders"]] == [expected]


def test_service_orders_search_dates_pages_and_roles(env):
    owner, cfo, cashier = setup(env)
    sales = [sale(createdAt="2026-12-%02dT03:%02d:00.000Z" % (1 + i % 20, i % 60), customerName="Client %d" % i,
                  plate="PLT %03d" % i) for i in range(130)]
    for s in sales:
        assert push(env, cashier, "service", s)["status"] == "POSTED"
    env.call(action="syncLiveOrders", orders=[order("2026-12-10T03:30:00.000Z", plate="LIVE 9")], **fields(cashier))
    first = view(env, cfo)
    assert first["totalCount"] == 131 and len(first["orders"]) == 100 and first["nextOffset"] == 100
    second = view(env, cfo, offset=100)
    assert len(second["orders"]) == 31 and second["nextOffset"] is None
    assert len({o["id"] for o in first["orders"] + second["orders"]}) == 131      # no repeats, nothing skipped
    assert [o["plate"] for o in view(env, cfo, query="plt 007")["orders"]] == ["PLT 007"]
    assert [o["plate"] for o in view(env, cfo, query="live 9")["orders"]] == ["LIVE 9"]
    one_day = view(env, cfo, dayFrom="2026-12-10", dayTo="2026-12-10")
    assert one_day["totalCount"] == len([s for s in sales if s["createdAt"].startswith("2026-12-10")]) + 1
    assert not env.call(action="serviceOrdersView", dayFrom="2026-12-20", dayTo="2026-12-01", **fields(cfo))["ok"]
    assert not env.call(action="serviceOrdersView", status="deleted", **fields(cfo))["ok"]
    assert not env.call(action="serviceOrdersView")["ok"]


def test_service_orders_view_changes_nothing(env):
    owner, cfo, cashier = setup(env)
    assert push(env, cashier, "service", sale(createdAt="2026-12-15T03:00:00.000Z"))["status"] == "POSTED"
    env.call(action="syncLiveOrders", orders=[order("2026-12-15T04:00:00.000Z")], **fields(cashier))
    tables = [r[0] for r in env.conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT IN ('audit','sessions','password_sessions')")]
    snap = lambda: {t: env.conn.execute("SELECT * FROM " + t).fetchall() for t in tables}
    env.conn.commit(); before = snap()
    view(env, owner); view(env, cfo, status="paid", query="a")
    assert snap() == before


def test_cashier_sees_only_todays_clients(env):
    owner, cfo, cashier = setup(env)
    now = datetime.now(timezone.utc)
    iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    today = sale(createdAt=iso(now - timedelta(minutes=5)), customerName="Today Client")
    old = sale(createdAt=iso(now - timedelta(days=3)), customerName="Old Client")
    for s in (today, old):
        assert push(env, cashier, "service", s)["status"] == "POSTED"
    env.call(action="syncLiveOrders", orders=[order(iso(now - timedelta(minutes=2)), customerName="Waiting Today"),
                                              order(iso(now - timedelta(days=2)), customerName="Old Waiting")], **fields(cashier))
    names = lambda r: sorted(o["customerName"] for o in r["orders"])
    mine = view(env, cashier)
    assert names(mine) == ["Today Client", "Waiting Today"] and mine["dayFrom"] == mine["dayTo"] == service.manila_day(service.iso_now())
    # Asking for other dates changes nothing for a cashier.
    for body in ({"dayFrom": "2020-01-01", "dayTo": "2030-12-31"}, {"dayFrom": "", "dayTo": ""}, {"query": "old"}):
        assert "Old Client" not in names(view(env, cashier, **body)) and "Old Waiting" not in names(view(env, cashier, **body))
    assert sum(view(env, cashier)["counts"].values()) == 2
    assert {"Old Client", "Old Waiting"} <= set(names(view(env, owner, dayFrom="", dayTo="")))   # Owner/CFO: all dates
