"""Owner/CFO period sales: Asia/Manila calendar periods, collected (posted, not voided) money only."""
import uuid
from datetime import date
import pytest
import copy
from datetime import datetime, timedelta
from test_api import sale as base_sale
from test_password_auth import setup_accounts, login, fields, OWNER, CFO, CASHIER
from aas import db, service


def test_period_ranges_manila_monday_weeks_calendar_months():
    today = date(2026, 12, 20)  # Sunday
    r = lambda p, *a: tuple(d.isoformat() for d in service.period_range(p, *a, today=today))
    assert r("today") == ("2026-12-20", "2026-12-20")
    assert r("yesterday") == ("2026-12-19", "2026-12-19")
    assert r("thisWeek") == ("2026-12-14", "2026-12-20")      # Monday to Sunday
    assert r("lastWeek") == ("2026-12-07", "2026-12-13")
    assert r("thisMonth") == ("2026-12-01", "2026-12-31")
    assert r("lastMonth") == ("2026-11-01", "2026-11-30")
    assert r("thisYear") == ("2026-01-01", "2026-12-31")
    assert r("custom", "2026-02-01", "2026-03-15") == ("2026-02-01", "2026-03-15")
    mon = date(2026, 12, 14)
    assert tuple(d.isoformat() for d in service.period_range("thisWeek", today=mon)) == ("2026-12-14", "2026-12-20")
    jan = date(2027, 1, 5)
    assert tuple(d.isoformat() for d in service.period_range("lastMonth", today=jan)) == ("2026-12-01", "2026-12-31")
    for bad in (("custom", "2026-03-01", "2026-02-01"), ("custom", "2026-02-30", "2026-03-01"), ("custom", None, None), ("week",)):
        with pytest.raises(service.AppError):
            service.period_range(*bad, today=today)


def sale(createdAt="2026-12-12T03:00:00.000Z", **over):
    """A valid listed-vehicle sale; washing finishes ten minutes before payment."""
    s = base_sale(createdAt=createdAt, model=over.pop("model", "Toyota Vios"), **over)
    s["work"] = copy.deepcopy(s["work"])
    done = datetime.strptime(createdAt, "%Y-%m-%dT%H:%M:%S.%fZ") - timedelta(minutes=10)
    s["work"]["doneAt"] = done.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return s


def setup(env):
    setup_accounts(env); db.set_setting(env.conn, "password_only", "1")
    return [login(env, u, p) for u, p in (("owner_test", OWNER), ("finance_test", CFO), ("cashier_test", CASHIER))]


def push(env, account, kind, payload):
    return env.call(action="pushEvents", **fields(account),
                    events=[{"id": payload["id"], "kind": kind, "payload": payload}])["results"][0]


def food(day_iso, total=171, method="GCash", **over):
    f = {"id": str(uuid.uuid4()), "receiptNo": "FNB-" + uuid.uuid4().hex[:6], "createdAt": day_iso, "menuVersion": 1,
         "cashier": "Ana", "items": [{"id": "coffee", "name": "Coffee", "price": 85.5, "qty": 2, "amount": 171}],
         "total": total, "payment": method, "tendered": None, "change": None, "reference": "123"}
    f.update(over); return f


def test_sales_summary_reconciles_with_ledger_and_roles(env):
    owner, cfo, cashier = setup(env)
    sat = "2026-12-12T03:00:00.000Z"    # Sat 12 Dec, Manila
    mon = "2026-12-14T03:00:00.000Z"    # Mon 14 Dec
    late = "2026-12-14T16:30:00.000Z"   # Tue 15 Dec 00:30 Manila (UTC still 14th)
    s1 = sale(createdAt=sat); s2 = sale(createdAt=mon, payment="GCash", tendered=None, change=None, reference="9")
    s3 = sale(createdAt=late, payment="Maya", tendered=None, change=None, reference="8")
    s4 = sale(createdAt=mon, payment="Card", tendered=None, change=None, reference="7")
    for s in (s1, s2, s3, s4):
        assert push(env, cashier, "service", s)["status"] == "POSTED"
    linked = food(mon, serviceSaleId=s2["id"], customerName="Juan", plate="ABC123")
    assert push(env, cashier, "food", linked)["status"] == "POSTED"
    review = sale(createdAt=mon, vehicleType="suv")   # Vios is a sedan: held for review, never revenue
    assert push(env, cashier, "service", review)["status"].startswith("REVIEW")
    assert env.call(action="voidSale", pin=owner["accessKey"], kind="service", saleId=s4["id"], reason="Test correction")["ok"]

    def summary(account, **body):
        auth = {"ownerPin": account["accessKey"]} if account is owner else fields(account)
        r = env.call(action="salesSummary", **auth, **body)
        assert r["ok"], r
        return r["summary"]

    week = summary(cfo, period="custom", start="2026-12-14", end="2026-12-20")
    # s2 400 GCash + s3 400 Maya (Tue 00:30 Manila) + linked F&B 171; void s4 excluded; s1 is last week.
    assert week["totalCents"] == 97100 and week["serviceCents"] == 80000 and week["foodCents"] == 17100
    assert week["paidServiceCount"] == 2 and week["foodCount"] == 1 and week["postedCount"] == 3
    assert week["paymentCents"] == {"Cash": 0, "GCash": 57100, "Maya": 40000, "Card": 0}
    assert week["voidCount"] == 1 and week["voidCents"] == 40000 and week["reviewCount"] == 1
    assert week["averageCents"] == round(97100 / 3)
    # Reconciles with the existing per-day ledger view, day by day.
    days = [env.call(action="financeView", day=d, **fields(cfo))["summary"]["totalCents"]
            for d in ("2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18", "2026-12-19", "2026-12-20")]
    assert sum(days) == week["totalCents"]
    tue = summary(owner, period="custom", start="2026-12-15", end="2026-12-15")
    assert tue["totalCents"] == 40000 and tue["paymentCents"]["Maya"] == 40000
    prior = summary(owner, period="custom", start="2026-12-07", end="2026-12-13")
    assert prior["totalCents"] == 40000 and prior["paymentCents"]["Cash"] == 40000
    empty = summary(owner, period="custom", start="2025-01-01", end="2025-01-31")
    assert empty["totalCents"] == 0 and empty["averageCents"] == 0
    # Cashier cannot read Owner/CFO reports; bad periods are refused.
    assert not env.call(action="salesSummary", period="today", **fields(cashier))["ok"]
    assert not env.call(action="salesSummary", period="today")["ok"]
    assert not env.call(action="salesSummary", period="custom", start="2026-12-20", end="2026-12-01", **fields(cfo))["ok"]


def test_unpaid_orders_are_not_revenue(env):
    owner, cfo, cashier = setup(env)
    order = {"id": "ticket-" + uuid.uuid4().hex[:12], "status": "OPEN", "createdAt": "2026-12-14T03:00:00.000Z",
             "ticketNo": "SO-9", "plate": "XYZ1", "customerName": "Ana", "vehicle": "Toyota Vios",
             "services": "Daily Clean", "detailers": ""}
    assert env.call(action="syncLiveOrders", orders=[order], **fields(cashier))["results"][0]["accepted"]
    r = env.call(action="salesSummary", period="custom", start="2026-12-14", end="2026-12-14", **fields(cfo))
    assert r["openOrders"] == 1 and r["summary"]["totalCents"] == 0


def test_client_history_range_client_filter_and_no_hidden_cap(env):
    owner, cfo, cashier = setup(env)
    a = sale(createdAt="2026-12-01T03:00:00.000Z", customerId="client-a", customerName="Alpha", model="Toyota Vios")
    b = sale(createdAt="2026-12-10T03:00:00.000Z", customerId="client-b", customerName="Beta", model="Honda City")
    for s in (a, b):
        assert push(env, cashier, "service", s)["status"] == "POSTED"
    f = food("2026-12-10T03:00:00.000Z", customerId="client-a", customerName="Alpha", serviceSaleId=a["id"])
    assert push(env, cashier, "food", f)["status"] == "POSTED"
    h = lambda **b: env.call(action="clientHistory", **fields(cfo), **b)
    assert {r["id"] for r in h(dayFrom="2026-12-05", dayTo="2026-12-31")["records"]} == {b["id"], f["id"]}
    assert {r["id"] for r in h(customerId="client-a")["records"]} == {a["id"], f["id"]}   # wash + linked F&B
    assert [r["id"] for r in h(query="honda")["records"]] == [b["id"]]                     # brand / model search
    assert h(offset=200000)["records"] == []                                                # old 100000 cap removed
    assert not h(dayFrom="12/01/2026")["ok"]
    assert not env.call(action="clientHistory", **fields(cashier))["ok"]


def test_outstanding_amount_of_open_orders(env):
    owner, cfo, cashier = setup(env)
    base = {"status": "OPEN", "createdAt": "2026-12-14T03:00:00.000Z", "ticketNo": "SO-9", "plate": "XYZ1",
            "customerName": "Ana", "vehicle": "Toyota Vios", "services": "Daily Clean", "detailers": ""}
    new = {**base, "id": "ticket-" + uuid.uuid4().hex[:12], "amountCents": 40000}
    zero = {**base, "id": "ticket-" + uuid.uuid4().hex[:12], "amountCents": 0}
    legacy = {**base, "id": "ticket-" + uuid.uuid4().hex[:12]}          # older cashier version: no amount
    res = env.call(action="syncLiveOrders", orders=[new, zero, legacy], **fields(cashier))["results"]
    assert all(r["accepted"] for r in res)
    r = env.call(action="salesSummary", period="today", ownerPin=owner["accessKey"])
    assert r["openOrders"] == 3 and r["outstandingCents"] == 40000
    assert r["outstandingKnownCount"] == 2 and r["outstandingUnknownCount"] == 1   # missing is never zero
    assert r["summary"]["totalCents"] == 0                                         # unpaid is not revenue
    live = {o["id"]: o for o in env.call(action="liveOrdersView", **fields(cfo))["orders"]}
    assert live[new["id"]]["amountCents"] == 40000 and "amountCents" not in live[legacy["id"]]
    for bad in (-1, 1.5, "400", True, 100_000_001):
        assert not env.call(action="syncLiveOrders", orders=[{**new, "amountCents": bad}], **fields(cashier))["ok"]
    # Paying the order removes it from the outstanding total.
    env.call(action="syncLiveOrders", orders=[{**new, "status": "PAID"}], **fields(cashier))
    r = env.call(action="salesSummary", period="today", ownerPin=owner["accessKey"])
    assert r["openOrders"] == 2 and r["outstandingCents"] == 0 and r["outstandingUnknownCount"] == 1


def test_client_history_dates_pagination_and_details(env):
    owner, cfo, cashier = setup(env)
    ids = []
    for i in range(205):
        s = sale(createdAt="2026-12-%02dT03:%02d:%02d.000Z" % (1 + i % 20, i // 60, i % 60), customerName="Client %d" % i,
                 model="Toyota Vios", receiptNo="SER-%d" % i)
        assert push(env, cashier, "service", s)["status"] == "POSTED"
        ids.append(s["id"])
    h = lambda **b: env.call(action="clientHistory", **fields(owner), **b)
    seen, offset = [], 0
    while offset is not None:
        page = h(offset=offset)
        assert page["totalCount"] == 205
        seen += [r["id"] for r in page["records"]]
        offset = page["nextOffset"]
    assert len(seen) == 205 and set(seen) == set(ids)                         # every record, no duplicates
    ranged = h(dayFrom="2026-12-01", dayTo="2026-12-05")
    assert ranged["totalCount"] == sum(1 for i in range(205) if 1 + i % 20 <= 5)
    assert all("2026-12-01" <= r["date"][:10] <= "2026-12-05" for r in ranged["records"])
    assert not h(dayFrom="2026-12-10", dayTo="2026-12-01")["ok"]             # reversed range refused
    assert not h(dayTo="2026-02-30x")["ok"]
    detail = h(query="SER-7")["records"]
    one = next(r for r in detail if r["receipt"] == "SER-7")
    assert one["customerName"] == "Client 7" and one["method"] == "Cash" and one["amount"] == 400
    assert [i["name"] for i in one["items"]] == ["Daily Clean", "Glass Care"] and one["status"] == "POSTED"
