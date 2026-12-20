from test_api import sale as base_sale
from test_password_auth import setup_accounts, login, fields, OWNER, CFO, CASHIER
from aas import db


def sale(**over):
    over.setdefault("model", "Toyota Vios")
    return base_sale(**over)


def test_owner_deletes_test_sale_with_password(env):
    setup_accounts(env); db.set_setting(env.conn, "password_only", "1")
    owner, cfo, cashier = [login(env, u, p) for u, p in
                           (("owner_test", OWNER), ("finance_test", CFO), ("cashier_test", CASHIER))]
    keep, test = sale(receiptNo="SER-KEEP"), sale(receiptNo="SER-TEST")
    for s in (keep, test):
        assert env.call(action="pushEvents", **fields(cashier),
                        events=[{"id": s["id"], "kind": "service", "payload": s}])["results"][0]["status"] == "POSTED"
    assert env.call(action="voidSale", pin=owner["accessKey"], kind="service", saleId=test["id"], reason="Test sale")["ok"]

    body = dict(action="deleteTestSale", kind="service", saleId=test["id"], reason="Test transaction")
    assert not env.call(**body, pin=owner["accessKey"])["ok"], "a session token is not enough"
    assert not env.call(**body, pin=CFO)["ok"], "CFO cannot delete"
    assert not env.call(**dict(body, reason="x"), pin=OWNER)["ok"]
    out = env.call(**body, pin=OWNER)
    assert out["ok"] and out["deleted"] and out["receipt"] == "SER-TEST"

    r = env.call(action="salesReport", **fields(cfo), start="2026-12-12", end="2026-12-12")["report"]
    assert [t["receipt"] for t in r["transactions"]] == ["SER-KEEP"]
    assert r["totals"]["voidCount"] == 0 and r["totals"]["netCents"] == 40000
    kept = env.conn.execute("SELECT kind,receipt_no,reason,deleted_by,void_json FROM deleted_sales").fetchall()
    assert [(k["receipt_no"], k["reason"], k["void_json"] is not None) for k in kept] == [("SER-TEST", "Test transaction", True)]
    assert env.conn.execute("SELECT COUNT(*) FROM sheet_outbox WHERE sent_at IS NULL AND row_key=?", (test["id"],)).fetchone()[0] == 0
    assert env.conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='deleteTestSale' AND result='ok'").fetchone()[0] >= 1
    again = env.call(**body, pin=OWNER)
    assert again["ok"] and again["deleted"] is False and again["onServer"] is False
