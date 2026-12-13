import gzip
import json
import os
import shutil
import sqlite3
import subprocess
import threading
import uuid

import pytest
from conftest import MENU, PIN
from test_api import push, sale


def test_concurrent_devices(env):
    second = env.call(action="pairDevice", label="Tablet", pin=PIN)
    dev2 = {"deviceId": second["deviceId"], "token": second["token"]}
    sales = [sale() for _ in range(20)]
    errors = []

    def run(device):
        for s in sales:
            r = env.call(action="pushEvents", **device, **env.cashier,
                         events=[{"kind": "service", "id": s["id"], "payload": s}])
            if not r["ok"] or not r["results"][0]["accepted"]:
                errors.append(r)
    ts = [threading.Thread(target=run, args=(d,)) for d in (env.device, dev2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors
    assert env.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 20


def test_mirror_rows(env):
    from aas import mirror
    s = sale(notes="=HYPERLINK(1)", receiptNo="+SER-9")
    push(env, ("service", s))
    env.call(action="voidSale", **env.device, pin=PIN, kind="service", saleId=s["id"], reason="test void")
    sent = []
    assert mirror.drain_once(env.conn, "https://x", send=lambda p: sent.append(p)) == 3  # menu, sale, void
    rows = {r["tab"]: r for r in sent[0]["rows"]}
    sale_row = rows["Auto Spa Sales"]["values"]
    assert len(sale_row) == 12 and sale_row[0] == s["id"] and sale_row[3] == "'+SER-9" and sale_row[9] == "POSTED"
    assert json.loads(sale_row[11])["notes"] == "=HYPERLINK(1)"  # snapshot JSON starts with { so stays as is
    assert rows["Voids"]["values"][9] == "VOIDED"
    assert mirror.drain_once(env.conn, "https://x", send=lambda p: sent.append(p)) == 0

    def fail(p):
        raise RuntimeError("down")
    push(env, ("service", sale()))
    assert mirror.drain_once(env.conn, "https://x", send=fail) == 0
    row = env.conn.execute("SELECT attempts,last_error FROM sheet_outbox WHERE sent_at IS NULL").fetchone()
    assert row["attempts"] == 1 and row["last_error"] == "down"
    assert mirror.drain_once(env.conn, "https://x", send=lambda p: sent.append(p)) == 0  # waiting 1 min back-off


def test_backup_restore(env, tmp_path):
    from aas import backup
    push(env, ("service", sale()))
    path = backup.run(env.dir, today="2026-12-13")
    restored = tmp_path / "restored.sqlite3"
    with gzip.open(path) as g, open(restored, "wb") as f:
        shutil.copyfileobj(g, f)
    c = sqlite3.connect(restored)
    assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert c.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1
    assert os.path.exists(os.path.join(env.dir, "backups", "sales-2026-12-12.csv"))
    for d in range(1, 31):
        backup.run(env.dir, today=f"2026-11-{d:02d}" if d <= 30 else "2026-12-01")
    kept = [f for f in os.listdir(os.path.join(env.dir, "backups")) if f.endswith(".gz")]
    assert len(kept) <= 14 + 8
    h = env.client.get("/health").json()
    assert h["backup"]["last"] and h["sheetMirror"]["waiting"] >= 1


SHARED = os.path.join(os.path.dirname(__file__), "..", "..", "app", "index.html")


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_same_answers_as_pos_javascript():
    """Run the POS's shared JS block and the Python port on the same inputs."""
    from aas import rules
    html = open(SHARED, encoding="utf-8").read()
    start = html.index("// Shared by the POS and Apps Script.")
    js = html[start:html.index("</script>", start)]
    cases = []
    base = sale()
    for items in [base["items"], base["items"][:1], [base["items"][1]], base["items"] + [base["items"][0]],
                  [dict(base["items"][0], amount=250.001)], [dict(base["items"][0], name="X")]]:
        for vehicle in ("sedan", "suv", "van"):
            cases.append({"vehicle": vehicle, "items": items})
    money_cases = [0, 1, 0.1, 0.105, 12.34, 1000000, 1000000.01, -1, "5", None, True, 1e-7, 85.5]
    script = js + """
const input = JSON.parse(require('fs').readFileSync(0,'utf8'));
const menu = input.menu;
const out = {orders: input.cases.map(c => validOrder(menu, c.vehicle, c.items, 't', null)),
  money: input.money.map(money), stringify: input.payloads.map(p => JSON.stringify(p))};
let bad = JSON.parse(JSON.stringify(menu)); bad.services[0].min = 5;
out.badMenu = (()=>{try{validateMenu(bad);return 'ok'}catch(e){return e.message}})();
out.goodMenu = (()=>{try{validateMenu(menu);return 'ok'}catch(e){return e.message}})();
console.log(JSON.stringify(out));
"""
    payloads = [base, {"a": 1.0, "b": [0.1, 2.50, 1e21], "c": "ñ \"x"}]
    res = subprocess.run(["node", "-e", script], input=json.dumps(
        {"menu": MENU, "cases": cases, "money": money_cases, "payloads": payloads}),
        capture_output=True, text=True, check=True)
    out = json.loads(res.stdout)
    assert out["orders"] == [rules.valid_order(MENU, c["vehicle"], c["items"], "t") for c in cases]
    assert out["money"] == [rules.money(v) for v in money_cases]
    assert out["stringify"][0] == rules.js_stringify(json.loads(json.dumps(payloads[0])))
    bad = json.loads(json.dumps(MENU))
    bad["services"][0]["min"] = 5
    try:
        rules.validate_menu(bad)
        py = "ok"
    except rules.Invalid as e:
        py = str(e)
    assert out["badMenu"] == py and out["goodMenu"] == "ok"
    rules.validate_menu(json.loads(json.dumps(MENU)))
