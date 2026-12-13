"""Google Sheets copy (blueprint: Sheets mirror, option A).

Rows wait in sheet_outbox and are sent in the background to a small receiver
added to the existing Apps Script (apps-script-receiver.gs), so a slow Google
call never delays a sale. Off until SHEETS_RECEIVER_URL and SHEETS_SECRET are set.
"""
import json
import logging
import os
import re
import time
import urllib.request
from datetime import datetime, timedelta, timezone

from . import db, service

log = logging.getLogger("aas.mirror")
BACKOFF_MIN = (1, 2, 5, 15, 60)
BATCH = 50
MAX_BATCH_BYTES = 150_000


def enabled() -> bool:
    return bool(os.environ.get("SHEETS_RECEIVER_URL") and os.environ.get("SHEETS_SECRET"))


def safe_cell(value):
    return "'" + value if isinstance(value, str) and re.match(r"^\s*[=+\-@]", value) else value


def row_for(conn, source, key, base_url):
    """(tab, event id, values) exactly as the Apps Script wrote them."""
    if source in service.KINDS:
        r = conn.execute("SELECT * FROM events WHERE client_uuid=?", (key,)).fetchone()
        values = [r["client_uuid"], r["received_at"], r["device_time"], r["receipt_no"], r["ticket_no"], r["payment"],
                  service.amount_value(r), "" if r["menu_version"] is None else r["menu_version"], r["staff"],
                  r["status"], r["payload_digest"], r["payload_json"]]
        return service.LEDGERS[source], key, [safe_cell(v) for v in values]
    if source == "void":
        r = conn.execute("SELECT * FROM voids WHERE id=?", (key,)).fetchone()
        sale = conn.execute("SELECT * FROM events WHERE client_uuid=?", (r["sale_uuid"],)).fetchone()
        values = [r["id"], r["voided_at"], r["voided_at"], r["receipt_no"], r["sale_uuid"], r["payment"],
                  service.amount_value(sale), "" if r["menu_version"] is None else r["menu_version"],
                  "Owner", "VOIDED", r["payload_digest"], r["payload_json"]]
        return service.LEDGERS["void"], key, [safe_cell(v) for v in values]
    if source == "proof":
        r = conn.execute("SELECT p.*, e.receipt_no FROM payment_proofs p JOIN events e ON e.client_uuid=p.sale_uuid "
                         "WHERE p.id=?", (key,)).fetchone()
        return "Payment Proofs", key, [key, r["uploaded_at"], safe_cell(r["receipt_no"]), r["method"],
                                        service.proof_url(base_url, conn, key)]
    if source == "menu":
        r = conn.execute("SELECT * FROM menu_versions WHERE version=?", (int(key),)).fetchone()
        return "Menu", key, [r["version"], r["menu_json"]]
    if source == "menuChange":
        r = conn.execute("SELECT * FROM menu_changes WHERE id=?", (int(key),)).fetchone()
        return "MenuChanges", key, [r["at"], r["version"], r["item"], r["old_value"], r["new_value"]]
    raise ValueError("unknown source " + source)


def post(payload: dict) -> dict:
    req = urllib.request.Request(os.environ["SHEETS_RECEIVER_URL"], data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "text/plain;charset=UTF-8"}, method="POST")
    with urllib.request.urlopen(req, timeout=60) as resp:
        body = json.loads(resp.read())
    if not body.get("ok"):
        raise RuntimeError(body.get("error") or "receiver refused")
    return body


def drain_once(conn, base_url, send=post) -> int:
    now = datetime.now(timezone.utc)
    rows = conn.execute("SELECT * FROM sheet_outbox WHERE sent_at IS NULL ORDER BY id LIMIT ?", (BATCH * 4,)).fetchall()
    due = []
    for r in rows:
        if r["attempts"]:
            wait = BACKOFF_MIN[min(r["attempts"], len(BACKOFF_MIN)) - 1]
            last = db.get_setting(conn, f"mirror_try_{r['id']}")
            if last and datetime.fromisoformat(last) + timedelta(minutes=wait) > now:
                continue
        due.append(r)
        if len(due) >= BATCH:
            break
    if not due:
        return 0
    batch, size = [], 0
    for r in due:
        tab, key, values = row_for(conn, r["source"], r["row_key"], base_url)
        item = {"tab": tab, "key": str(key), "values": values}
        n = len(json.dumps(item))
        if batch and size + n > MAX_BATCH_BYTES:
            break
        batch.append((r, item))
        size += n
    try:
        send({"action": "mirrorRows", "secret": os.environ.get("SHEETS_SECRET", ""),
              "rows": [item for _, item in batch]})
    except Exception as e:  # retry later with back-off
        with db.write(conn):
            for r, _ in batch:
                conn.execute("UPDATE sheet_outbox SET attempts=attempts+1, last_error=? WHERE id=?", (str(e)[:500], r["id"]))
                db.set_setting(conn, f"mirror_try_{r['id']}", now.isoformat())
            db.set_setting(conn, "mirror_last_error", f"{now.isoformat()} {str(e)[:300]}")
        log.warning("sheet mirror failed: %s", e)
        return 0
    with db.write(conn):
        for r, _ in batch:
            conn.execute("UPDATE sheet_outbox SET sent_at=?, last_error=NULL WHERE id=?", (db.now_iso(), r["id"]))
            conn.execute("DELETE FROM settings WHERE key=?", (f"mirror_try_{r['id']}",))
    return len(batch)


def loop(data_dir):
    if not enabled():
        log.info("sheet mirror off (SHEETS_RECEIVER_URL / SHEETS_SECRET not set)")
        return
    conn = db.connect(os.path.join(data_dir, "aas.sqlite3"))
    base_url = os.environ.get("PUBLIC_URL", "")
    while True:
        try:
            while drain_once(conn, base_url):
                pass
        except Exception:
            log.exception("sheet mirror loop")
        time.sleep(60)
