from test_api import sale as base_sale
from test_password_auth import setup_accounts, login, fields, OWNER, CFO, CASHIER
import json
import os
from aas import db


def sale(**over):
    over.setdefault("model", "Toyota Vios")
    return base_sale(**over)


def test_owner_deletes_test_sale_with_password(env):
    setup_accounts(env); db.set_setting(env.conn, "password_only", "1")
    owner, cfo, cashier = [login(env, u, p) for u, p in
                           (("owner_test", OWNER), ("finance_test", CFO), ("cashier_test", CASHIER))]
    keep, test = sale(receiptNo="SER-KEEP"), sale(receiptNo="SER-TEST", customerName="LEOJ BAGTAS TEST 2")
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


def setup(env):
    setup_accounts(env); db.set_setting(env.conn, "password_only", "1")
    return [login(env, u, p) for u, p in (("owner_test", OWNER), ("finance_test", CFO), ("cashier_test", CASHIER))]


def post(env, cashier, kind, payload):
    return env.call(action="pushEvents", **fields(cashier),
                    events=[{"id": payload["id"], "kind": kind, "payload": payload}])["results"][0]


def ledger(env):
    return env.conn.execute("SELECT client_uuid FROM events ORDER BY client_uuid").fetchall()


def test_genuine_sales_cannot_be_deleted(env):
    owner, cfo, cashier = setup(env)
    genuine = [sale(receiptNo="SER-REAL-%d" % i, customerName=name) for i, name in
               enumerate(["Juan Dela Cruz", "Testa Cruz", "Contest Winner", "Attest Corp", "", "Maria TESTING"])]
    for s in genuine:
        assert post(env, cashier, "service", s)["status"] == "POSTED"
    voided = genuine[0]
    assert env.call(action="voidSale", pin=OWNER, kind="service", saleId=voided["id"], reason="Wrong amount")["ok"]
    before = ledger(env)
    report = lambda: env.call(action="salesReport", **fields(cfo), start="2026-12-12", end="2026-12-12")["report"]
    totals = report()["totals"]
    for s in genuine:
        out = env.call(action="deleteTestSale", pin=OWNER, kind="service", saleId=s["id"], reason="Test transaction")
        assert not out["ok"] and "voided instead" in out["error"], s["customerName"]
    assert ledger(env) == before                                   # nothing left the ledger
    assert report()["totals"] == totals                            # totals unchanged
    assert env.conn.execute("SELECT COUNT(*) FROM deleted_sales").fetchone()[0] == 0
    assert env.conn.execute("SELECT COUNT(*) FROM voids").fetchone()[0] == 1   # the genuine void stays
    refused = env.conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='deleteTestSale' "
                               "AND result='refused: not a test sale'").fetchone()[0]
    assert refused == len(genuine)                                 # every attempt is audited


def test_unnamed_food_sale_cannot_be_deleted_and_needs_owner_password(env):
    owner, cfo, cashier = setup(env)
    food = {"id": "f0000000-0000-4000-8000-000000000001", "receiptNo": "FNB-1", "createdAt": "2026-12-12T03:00:00.000Z",
            "menuVersion": 1, "cashier": "Ana", "items": [{"id": "coffee", "name": "Coffee", "price": 85.5, "qty": 2, "amount": 171}],
            "total": 171, "payment": "GCash", "tendered": None, "change": None, "reference": "123"}
    assert post(env, cashier, "food", food)["status"] == "POSTED"
    out = env.call(action="deleteTestSale", pin=OWNER, kind="food", saleId=food["id"], reason="Test transaction")
    assert not out["ok"]
    test = sale(customerName="LEOJ BAGTAS TEST")
    assert post(env, cashier, "service", test)["status"] == "POSTED"
    body = dict(action="deleteTestSale", kind="service", saleId=test["id"], reason="Test transaction")
    assert not env.call(**body, pin=owner["accessKey"])["ok"]     # signed-in session is not enough
    assert not env.call(**body, pin=CFO)["ok"]                    # CFO password is not the Owner's
    assert not env.call(**body, **fields(cashier))["ok"]
    assert env.conn.execute("SELECT COUNT(*) FROM events WHERE client_uuid=?", (test["id"],)).fetchone()[0] == 1


def test_payment_proof_file_is_kept_when_a_test_sale_is_deleted(env, tmp_path):
    owner, cfo, cashier = setup(env)
    test = sale(customerName="E2E TEST CLIENT", payment="GCash", tendered=None, change=None, reference="77")
    assert post(env, cashier, "service", test)["status"] == "POSTED"
    proof = tmp_path / "proof.jpg"; proof.write_bytes(b"jpeg")
    env.conn.execute("INSERT INTO payment_proofs(id,sale_uuid,method,file_path,sha256,mime,bytes,uploaded_at) "
                     "VALUES('proof-1',?,'GCash',?,'x','image/jpeg',4,'2026-12-12T03:00:00Z')", (test["id"], str(proof)))
    env.conn.commit()
    out = env.call(action="deleteTestSale", pin=OWNER, kind="service", saleId=test["id"], reason="Test transaction")
    assert out["ok"] and out["deleted"]
    assert proof.exists()                                         # evidence file is never removed
    kept = env.conn.execute("SELECT proof_json, event_json FROM deleted_sales").fetchone()
    assert json.loads(kept["proof_json"])["file_path"] == str(proof)
    assert json.loads(json.loads(kept["event_json"])["payload_json"])["customerName"] == "E2E TEST CLIENT"
