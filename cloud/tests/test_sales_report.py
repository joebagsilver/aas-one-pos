import uuid
from test_api import sale as base_sale, T
from test_password_auth import setup_accounts, login, fields, OWNER, CFO, CASHIER
from aas import db


def sale(**over):
    over.setdefault("model", "Toyota Vios")
    return base_sale(**over)


def test_sales_report_daily_and_weekly(env):
    setup_accounts(env); db.set_setting(env.conn, "password_only", "1")
    owner, cfo, cashier = [login(env, u, p) for u, p in
                           (("owner_test", OWNER), ("finance_test", CFO), ("cashier_test", CASHIER))]

    def push(kind, payload, account):
        return env.call(action="pushEvents", **fields(account),
                        events=[{"id": payload["id"], "kind": kind, "payload": payload}])["results"][0]

    assert push("service", sale(), owner)["status"] == "POSTED"
    voided = sale(receiptNo="SER-2")
    assert push("service", voided, cashier)["status"] == "POSTED"
    assert push("service", sale(model="Toyota Hilux"), cashier)["status"].startswith("REVIEW")
    monday = sale(receiptNo="SER-3", createdAt="2026-12-07T01:00:00.000Z", payment="GCash", tendered=None,
                  change=None, reference="999")
    monday["work"]["doneAt"] = "2026-12-07T00:50:00.000Z"
    assert push("service", monday, cashier)["status"] == "POSTED"
    food = {"id": str(uuid.uuid4()), "receiptNo": "FNB-1", "createdAt": T, "menuVersion": 1, "cashier": "Ana",
            "items": [{"id": "coffee", "name": "Coffee", "price": 85.5, "qty": 2, "amount": 171}],
            "total": 171, "payment": "Maya", "tendered": None, "change": None, "reference": "123"}
    assert push("food", food, cashier)["status"] == "POSTED"
    assert env.call(action="voidSale", pin=owner["accessKey"], kind="service", saleId=voided["id"],
                    reason="Wrong vehicle")["ok"]

    daily = env.call(action="salesReport", ownerPin=owner["accessKey"], start="2026-12-12", end="2026-12-12")
    assert daily["ok"], daily
    r = daily["report"]
    assert r["totals"] == {"grossCents": 97100, "voidCents": 40000, "netCents": 57100, "count": 2, "voidCount": 1,
                           "reviewCents": 40000, "reviewCount": 1, "serviceCents": 40000, "foodCents": 17100}
    assert {p["method"]: p["cents"] for p in r["payments"]} == {"Cash": 40000, "GCash": 0, "Maya": 17100, "Card": 0}
    assert {c["cashier"]: (c["netCents"], c["voidCents"]) for c in r["cashiers"]} == {
        "owner_test": (40000, 0), "Ana": (17100, 40000)}
    assert [t["status"] for t in r["transactions"]].count("VOID") == 1
    assert next(t for t in r["transactions"] if t["status"] == "VOID")["note"] == "Wrong vehicle"

    svc = {x["name"]: (x["group"], x["count"], x["cents"]) for x in r["services"]}
    assert svc == {"Daily Clean": ("Main wash", 1, 25000), "Glass Care": ("Add-on / other", 1, 15000),
                   "Coffee": ("F&B", 2, 17100)}
    assert r["services"][0]["name"] == "Daily Clean"
    assert r["washers"] == [{"washer": "JAY", "cars": 1}, {"washer": "JR", "cars": 1}]
    paid = next(t for t in r["transactions"] if t["status"] == "PAID" and t["kind"] == "service")
    assert (paid["customer"], paid["plate"], paid["vehicle"], paid["washers"]) == ("Juan", "ABC123", "Toyota Vios", ["JR", "JAY"])
    assert [i["name"] for i in paid["services"]] == ["Daily Clean", "Glass Care"]

    weekly = env.call(action="salesReport", **fields(cfo), start="2026-12-07", end="2026-12-13")["report"]
    assert [d["weekday"] for d in weekly["days"]] == ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
                                                     "Saturday", "Sunday"]
    assert weekly["days"][0]["netCents"] == 40000 and weekly["days"][5]["netCents"] == 57100
    assert weekly["totals"]["netCents"] == 97100 and weekly["totals"]["grossCents"] == 137100
    assert {p["method"]: p["cents"] for p in weekly["payments"]}["GCash"] == 40000

    assert not env.call(action="salesReport", **fields(cashier), start="2026-12-12", end="2026-12-12")["ok"]
    assert not env.call(action="salesReport", **fields(cfo), start="2026-12-13", end="2026-12-07")["ok"]
    assert not env.call(action="salesReport", **fields(cfo), start="2026-11-01", end="2026-12-12")["ok"]
    assert not env.call(action="salesReport", **fields(cfo), start="bad", end="2026-12-12")["ok"]
