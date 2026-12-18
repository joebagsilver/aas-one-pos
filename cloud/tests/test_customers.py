from test_api import sale as base_sale
from test_password_auth import setup_accounts, login, fields, OWNER, CFO, CASHIER
from aas import db


def sale(**over):
    over.setdefault("model", "Toyota Vios")
    return base_sale(**over)


def push(env, who, s):
    r = env.call(action="pushEvents", **fields(who), events=[{"id": s["id"], "kind": "service", "payload": s}])
    assert r["results"][0]["status"] == "POSTED", r


def test_shared_customer_list_and_hide(env):
    setup_accounts(env); db.set_setting(env.conn, "password_only", "1")
    owner, cfo, cashier = [login(env, u, p) for u, p in
                           (("owner_test", OWNER), ("finance_test", CFO), ("cashier_test", CASHIER))]
    maria1 = sale(customerName="Maria  Cruz", phone="", plate="NBC 5521")
    maria2 = sale(customerName="maria cruz", phone="0917 123 4567", plate="nbc 5521")
    maria3 = sale(customerName="Maria Cruz", phone="09171234567", plate="ABC 1234", model="Honda City")
    juan, voided = sale(customerName="Juan Dela Cruz", phone=""), sale(customerName="Ghost Test", phone="")
    for s in (maria1, maria2, maria3, juan, voided):
        push(env, cashier, s)
    assert env.call(action="voidSale", pin=owner["accessKey"], kind="service", saleId=voided["id"], reason="Test entry only")["ok"]

    out = env.call(action="customers", **fields(cashier))
    assert out["ok"], out
    by = {c["name"]: c for c in out["customers"]}
    assert set(by) == {"Maria Cruz", "Juan Dela Cruz"}, "voided sale is not a customer"
    m = by["Maria Cruz"]
    assert m["visits"] == 3 and m["phone"] == "09171234567" and m["totalCents"] == 3 * maria1["total"] * 100
    assert [(v["plate"], v["visits"]) for v in m["vehicles"]] == [("NBC 5521", 2), ("ABC 1234", 1)]
    assert len(m["recent"]) == 3 and m.get("merged")

    # Cashier cannot delete; CFO can. Hidden customer disappears; a later visit starts a fresh record.
    assert not env.call(action="hideCustomer", **fields(cashier), key=m["key"], name=m["name"])["ok"]
    assert env.call(action="hideCustomer", **fields(cfo), key=m["key"], merged=m["merged"], name=m["name"])["ok"]
    names = [c["name"] for c in env.call(action="customers", **fields(owner))["customers"]]
    assert names == ["Juan Dela Cruz"]
    push(env, cashier, sale(customerName="Maria Cruz", phone="09171234567"))
    again = {c["name"]: c for c in env.call(action="customers", **fields(cashier))["customers"]}
    assert again["Maria Cruz"]["visits"] == 1

    assert env.call(action="hideCustomer", ownerPin=owner["accessKey"], **fields(owner),
                    key=again["Juan Dela Cruz"]["key"], name="Juan Dela Cruz")["ok"]
    assert not env.call(action="customers")["ok"], "sign-in required"
    assert not env.call(action="hideCustomer", **fields(cfo), key="nobar", name="x")["ok"]
