from test_api import sale as base_sale
from test_password_auth import setup_accounts, login, fields, OWNER, CFO, CASHIER
from aas import db


def sale(**over):
    over.setdefault("model", "Toyota Vios")
    return base_sale(**over)


def test_close_drawer_over_short(env):
    setup_accounts(env); db.set_setting(env.conn, "password_only", "1")
    owner, cfo, cashier = [login(env, u, p) for u, p in
                           (("owner_test", OWNER), ("finance_test", CFO), ("cashier_test", CASHIER))]
    cash, gcash, voided = sale(), sale(payment="GCash", tendered=None, change=None, reference="77"), sale()
    for s in (cash, gcash, voided):
        assert env.call(action="pushEvents", **fields(cashier),
                        events=[{"id": s["id"], "kind": "service", "payload": s}])["results"][0]["status"] == "POSTED"
    assert env.call(action="voidSale", pin=owner["accessKey"], kind="service", saleId=voided["id"], reason="Wrong car")["ok"]

    # Float 1,000 + cash sales 400 - paid out 50 = expected 1,350. Counted 1,000 + 200 + 100 + 20 + 20 = 1,340.
    out = env.call(action="closeDrawer", **fields(cashier), day="2026-12-12", openingFloat=1000, payouts=50,
                   payoutsNote="Ice and water", denominations={"100000": 1, "20000": 1, "10000": 1, "2000": 2}, notes="")
    assert out["ok"], out
    c = out["closing"]
    assert (c["openingFloatCents"], c["cashSalesCents"], c["payoutsCents"], c["expectedCents"], c["countedCents"],
            c["varianceCents"]) == (100000, 40000, 5000, 135000, 134000, -1000)
    assert c["payments"] == {"Cash": 40000, "GCash": 40000} and c["salesCount"] == 2 and c["closedBy"] == "Ana"

    listed = env.call(action="drawerClosings", **fields(cfo), day="2026-12-12")
    assert listed["ok"] and [x["varianceCents"] for x in listed["closings"]] == [-1000]
    assert env.call(action="drawerClosings", ownerPin=owner["accessKey"], day="2026-12-12")["ok"]
    assert not env.call(action="drawerClosings", **fields(cashier), day="2026-12-12")["ok"]

    bad = dict(action="closeDrawer", **fields(cashier), day="2026-12-12", openingFloat=0)
    assert not env.call(**bad, denominations={"100000": 1.5})["ok"]
    assert not env.call(**bad, denominations={"100000": -1})["ok"]
    assert not env.call(**bad, denominations={}, payouts=10)["ok"], "paid-out needs a note"
    assert not env.call(**dict(bad, day="12/12/2026"), denominations={})["ok"]
