import base64
import json
import uuid

from conftest import MENU, PIN

T = "2026-12-12T03:00:00.000Z"  # Sat 11:00 Manila


def sale(**over):
    tid = str(uuid.uuid4())
    s = {"id": str(uuid.uuid4()), "menuVersion": 1, "ticketId": tid, "ticketNo": "SO-1", "cashier": "Ana",
         "receiptNo": "SER-1", "createdAt": T, "customerName": "Juan", "plate": "ABC123", "vehicleType": "sedan",
         "items": [{"id": "daily", "kind": "Main Wash", "name": "Daily Clean", "amount": 250},
                   {"id": "glass", "kind": "Add-on", "name": "Glass Care", "amount": 150}],
         "total": 400, "payment": "Cash", "tendered": 500, "change": 100, "reference": "", "notes": "",
         "work": {"staff": [{"id": "jr", "name": "JR"}, {"id": "jay", "name": "JAY"}],
                  "lines": [{"id": "daily", "shares": [{"id": "jr", "bps": 5000}, {"id": "jay", "bps": 5000}]},
                            {"id": "glass", "shares": [{"id": "jr", "bps": 10000}]}],
                  "rates": {"daily": 40, "glass": 0}, "doneAt": "2026-12-12T02:50:00.000Z"}}
    s.update(over)
    return s


def push(e, *events, auth=None):
    return e.call(action="pushEvents", **e.device, **(auth or e.cashier),
                  events=[{"kind": k, "id": p["id"], "payload": p} for k, p in events])


def test_menu_get(env):
    r = env.client.get("/exec?action=menu", headers={"Origin": "app://pos"})
    body = r.json()
    assert body["ok"] and body["menu"]["publicView"] and body["menu"]["staff"] == []
    assert "cost" not in body["menu"]["food"][0]
    assert r.headers["access-control-allow-origin"] == "app://pos"
    r = env.client.get("/exec?action=menu", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers


def test_sign_in(env):
    r = env.call(action="staffSignIn", **env.device, **env.cashier)
    assert r == {"ok": True, "account": {"role": "cashier", "name": "Ana"}}
    assert not env.call(action="staffSignIn", **env.cashier)["ok"]  # cashier needs the paired device
    assert env.call(action="ownerMenu", pin=PIN)["menu"]["food"][0]["cost"] == 30


def test_sale_posts_once(env):
    s = sale()
    for _ in range(3):
        r = push(env, ("service", s))
        assert r["results"] == [{"accepted": True, "status": "POSTED"}]
    assert env.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1
    changed = dict(s, notes="changed")
    r = push(env, ("service", changed))
    assert r["results"][0] == {"accepted": False, "error": "Record ID is already in use with different data"}


def test_review_reasons(env):
    cases = [
        (sale(total=350, change=150), "Receipt total differs"),
        (sale(tendered=300, change=-100), "Payment details do not balance"),
        (sale(change=50), "Payment details do not balance"),
        (sale(items=[{"id": "daily", "kind": "Main Wash", "name": "Daily Clean", "amount": 200}], total=200,
              tendered=200, change=0, work={**sale()["work"], "lines": sale()["work"]["lines"][:1]}), "Price outside"),
        (sale(items=[{"id": "daily", "kind": "Main Wash", "name": "Daily Clean", "amount": 250},
                     {"id": "tire", "kind": "Add-on", "name": "Tire Black", "amount": 50}], total=300, change=200),
         "Item or price"),  # already included in the package
        (sale(menuVersion=9), "Menu version unavailable"),
    ]
    for s, reason in cases:
        st = push(env, ("service", s))["results"][0]["status"]
        assert st.startswith("REVIEW: ") and reason in st, (reason, st)


def test_price_approval(env):
    tid = "ticket-" + "x" * 10
    line = {"id": "wax", "kind": "Add-on", "name": "Hand Wax", "amount": 900}
    s = sale(ticketId=tid, items=[sale()["items"][0], line], total=1150, tendered=1150, change=0)
    del s["work"]
    assert "approval missing" in push(env, ("service", s))["results"][0]["status"]
    appr = env.call(action="approvePrice", pin=PIN, version=1, ticketId=tid, vehicle="sedan",
                    line={"id": "wax", "amount": 900})["approval"]
    s2 = dict(s, id=str(uuid.uuid4()), items=[s["items"][0], dict(line, approval=appr)])
    assert push(env, ("service", s2))["results"][0]["status"] == "POSTED"
    s3 = dict(s2, id=str(uuid.uuid4()), items=[s["items"][0], dict(line, amount=950, approval=appr)],
              total=1200, tendered=1200)
    assert push(env, ("service", s3))["results"][0]["status"].startswith("REVIEW")


def test_washer_split(env):
    s = sale()
    s["work"]["lines"][0]["shares"] = [{"id": "jr", "bps": 7000}, {"id": "jay", "bps": 3000}]
    assert "needs Owner approval" in push(env, ("service", s))["results"][0]["status"]
    proof = env.call(action="approveWasherSplit", **env.device, pin=PIN, ticketId=s["ticketId"],
                     shares=s["work"]["lines"][0]["shares"])["proof"]
    s2 = json.loads(json.dumps(s))
    s2["id"] = str(uuid.uuid4())
    s2["work"]["splitProof"] = proof
    assert push(env, ("service", s2))["results"][0]["status"] == "POSTED"
    bad = json.loads(json.dumps(sale()))
    bad["work"]["rates"]["daily"] = 50
    assert "incentive rate" in push(env, ("service", bad))["results"][0]["status"]


def test_food_stock_void_finance(env):
    f = {"id": str(uuid.uuid4()), "receiptNo": "FNB-1", "createdAt": T, "menuVersion": 1, "cashier": "Ana",
         "items": [{"id": "coffee", "name": "Coffee", "price": 85.5, "qty": 2, "amount": 171}],
         "total": 171, "payment": "GCash", "tendered": None, "change": None, "reference": "123"}
    assert push(env, ("food", f))["results"][0]["status"] == "POSTED"
    # stock counted when the menu was imported? not set -> plain stock; set by editing the menu
    menu = env.call(action="ownerMenu", pin=PIN)["menu"]
    menu["food"][0]["stockReset"] = True
    r = env.call(action="menuEdit", pin=PIN, version=1, menu=menu)
    assert r["ok"] and r["menu"]["version"] == 2
    f2 = dict(f, id=str(uuid.uuid4()), menuVersion=2, createdAt="2099-01-01T00:00:00.000Z")
    assert push(env, ("food", f2))["results"][0]["status"] == "POSTED"
    ops = env.call(action="opsMenu", **env.device, **env.cashier)["ops"]
    assert {x["id"]: x["stock"] for x in ops["food"]}["coffee"] == 48
    day = env.call(action="financeView", ownerPin=PIN, day="2026-12-12")["sales"]
    assert day == [{"kind": "food", "receipt": "FNB-1", "method": "GCash", "amount": 171, "staff": "Ana", "proof": ""}]
    # proof upload, then void
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 100).decode()
    assert env.call(action="attachPaymentProof", **env.device, **env.cashier, kind="food", saleId=f["id"],
                    image=png) == {"ok": True, "attached": True}
    assert env.call(action="attachPaymentProof", **env.device, **env.cashier, kind="food", saleId=f["id"],
                    image=png)["alreadyAttached"]
    link = env.call(action="financeView", ownerPin=PIN, day="2026-12-12")["sales"][0]["proof"]
    path = link.split("://", 1)[1].split("/", 1)[1]
    assert env.client.get("/" + path).content.startswith(b"\x89PNG")
    assert env.client.get("/" + path[:-3] + "AAA").status_code == 404
    bad = base64.b64encode(b"GIF89a" + b"0" * 10).decode()
    f3 = dict(f, id=str(uuid.uuid4()))
    push(env, ("food", f3))
    assert "JPG, PNG or WebP" in env.call(action="attachPaymentProof", **env.device, **env.cashier, kind="food",
                                          saleId=f3["id"], image=bad)["error"]
    v1 = env.call(action="voidSale", **env.device, pin=PIN, kind="food", saleId=f["id"], reason="wrong item")
    v2 = env.call(action="voidSale", **env.device, pin=PIN, kind="food", saleId=f["id"], reason="again please")
    assert v1["voidedAt"] == v2["voidedAt"]
    assert len(env.call(action="financeView", ownerPin=PIN, day="2026-12-12")["sales"]) == 1  # only f3


def test_pin_lockout(env):
    for i in range(4):
        assert env.call(action="ownerMenu", pin="99999999")["error"] == "Incorrect Owner PIN."
    assert env.call(action="ownerMenu", pin="99999999")["error"] == "Owner PIN locked for 15 minutes."
    assert "temporarily locked" in env.call(action="ownerMenu", pin=PIN)["error"]


def test_incentives_and_yield(env):
    chem = {"id": str(uuid.uuid4()), "createdAt": "2026-12-12T01:00:00.000Z", "menuVersion": 1,
            "chemicalId": "foam", "chemicalName": "Foam Shampoo", "unit": "L", "quantity": 2,
            "operation": "Warehouse release", "staffId": "jr", "staffName": "JR", "notes": ""}
    wc = {"id": str(uuid.uuid4()), "menuVersion": 1, "createdAt": "2026-12-12T02:50:00.000Z", "ticketNo": "SO-1",
          "washId": "daily", "cashier": "Ana"}
    s = sale()
    r = push(env, ("chemical", chem), ("washCompletion", wc), ("service", s))
    assert [x["status"] for x in r["results"]] == ["POSTED"] * 3
    rel = env.call(action="shampooYield", **env.device, **env.cashier)["releases"]
    assert rel[0]["units"] == 2  # the completion + the sale's own doneAt (different ticket ids)
    rep = env.call(action="weeklyIncentives", pin=PIN, saturday="2026-12-12")
    assert rep["start"] == "2026-12-07"
    by = {(d["washer"], d["service"]): d["cents"] for d in rep["details"]}
    assert by[("JR", "Daily Clean")] == 5000  # 250 * 40% * 50%
    assert by[("JAY", "Daily Clean")] == 6250  # personal 50% rate on the main wash
    assert by[("JR", "Glass Care")] == 0
    assert "Saturday" in env.call(action="weeklyIncentives", pin=PIN, saturday="2026-12-11")["error"]


def test_accounts_and_cfo(env):
    cred = env.call(action="issueAccess", pin=PIN, role="cfo", name="Maria")["credential"]
    a, k = cred.split(".")
    assert env.call(action="staffSignIn", accountId=a, accessKey=k)["account"] == {"role": "cfo", "name": "Maria"}
    assert env.call(action="financeView", accountId=a, accessKey=k, day="2026-12-12")["ok"]
    assert not env.call(action="financeView", **env.cashier, day="2026-12-12")["ok"]
    ids = [x["id"] for x in env.call(action="accountList", pin=PIN)["accounts"]]
    assert a in ids
    env.call(action="revokeAccess", pin=PIN, accountId=a)
    assert "revoked" in env.call(action="staffSignIn", accountId=a, accessKey=k)["error"]


def test_menu_rules(env):
    menu = env.call(action="ownerMenu", pin=PIN)["menu"]
    menu["services"] = menu["services"][1:]
    assert "cannot be deleted" in env.call(action="menuEdit", pin=PIN, version=1, menu=menu)["error"]
    assert "changed while" in env.call(action="menuEdit", pin=PIN, version=5, menu=menu)["error"]
    assert env.call(action="changeOwnerPin", pin=PIN, newPin="87654321")["changed"]
    assert env.call(action="ownerMenu", pin="87654321")["ok"]


def test_compat_hashes():
    """Formats match Code.gs, so Apps Script values stay valid."""
    from aas import auth
    # Utilities.base64EncodeWebSafe(SHA-256("abc"))
    assert auth.digest_text("abc") == "ungWv48Bz-pBQUDeXa4iI7ADYaOWF3qctBD_YfIAFa0="


def test_hilux_cannot_post_as_sedan(env):
    result = push(env, ("service", sale(model="Toyota Hilux")))
    assert result["results"][0]["status"].startswith("REVIEW: Vehicle model")


def test_owner_vehicle_catalog_publishes_and_guards_checkout(env):
    menu = env.call(action="ownerMenu", pin=PIN)["menu"]
    menu["vehicleModels"] = {"Toyota Hilux Conquest": "sedan-typo"}
    assert "vehicle model classifications" in env.call(
        action="menuEdit", pin=PIN, version=1, menu=menu)["error"]
    menu["vehicleModels"] = {"Toyota Vios E": "sedan"}
    assert env.call(action="menuEdit", pin=PIN, version=1, menu=menu)["ok"]
    public = env.client.get("/exec?action=menu").json()["menu"]
    assert public["vehicleModels"] == {"Toyota Vios E": "sedan"}
    known = sale(menuVersion=2, model="Toyota Vios E")
    unknown = sale(menuVersion=2, model="Unlisted vehicle")
    results = push(env, ("service", known), ("service", unknown))["results"]
    assert results[0]["status"] == "POSTED"
    assert results[1]["status"].startswith("REVIEW: Vehicle model")


def test_sales_report_period_and_permissions(env):
    before = sale(createdAt="2026-12-12T15:59:59Z", receiptNo="BEFORE")
    posted = sale(createdAt="2026-12-12T16:00:00Z", receiptNo="MIDNIGHT")
    voided = sale(createdAt="2026-12-13T04:00:00Z", receiptNo="VOID")
    flagged = sale(createdAt="2026-12-13T05:00:00Z", receiptNo="REVIEW", total=399)
    second = env.call(action="pairDevice", label="Second device", pin=PIN)
    assert push(env, ("service", before), ("service", posted), ("service", flagged))["ok"]
    assert env.call(action="pushEvents", deviceId=second["deviceId"], token=second["token"],
                    **env.cashier, events=[{"kind": "service", "id": voided["id"], "payload": voided}])["ok"]
    assert env.call(action="voidSale", **env.device, pin=PIN, kind="service",
                    saleId=voided["id"], reason="Test correction")["ok"]
    period = {"action": "salesReport", "start": "2026-12-13", "end": "2026-12-14"}
    assert not env.call(**period, **env.cashier)["ok"]
    cfo = env.call(action="issueAccess", pin=PIN, role="cfo", name="Finance")["credential"]
    account_id, access_key = cfo.split(".")
    owner = env.call(**period, ownerPin=PIN)
    assert owner == env.call(**period, accountId=account_id, accessKey=access_key)
    rows = {row["receipt"]: row for row in owner["sales"]}
    assert set(rows) == {"MIDNIGHT", "VOID", "REVIEW"}
    assert rows["MIDNIGHT"]["status"] == "POSTED" and rows["MIDNIGHT"]["amount"] == 400
    assert rows["VOID"]["status"] == "VOIDED"
    assert rows["REVIEW"]["status"].startswith("REVIEW:")
    assert not env.call(action="salesReport", ownerPin=PIN, start="2026-02-30", end="2026-12-14")["ok"]
    assert not env.call(action="salesReport", ownerPin=PIN, start="2026-01-01", end="2026-12-14")["ok"]
