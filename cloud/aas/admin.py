"""One-time server commands, run in a Railway shell:  python -m aas.admin <command>

  set-password USERNAME ROLE NAME [STAFF_ID]  Create or reset a password privately (cashier requires active staff ID).
  enable-password-only    Disable legacy PIN and staff keys after all roles have been tested.
  set-pin                 Set the Owner PIN (first time only; later use Change Owner PIN in the POS).
  import-menu FILE.json   Load menu version(s): one menu object or a list, each with version and updatedAt.
  import-sheet DIR        Load CSV exports of the Sheet tabs (Menu, MenuChanges, the 5 ledgers).
  totals [DAY]            Posted, non-voided totals per day and payment method (to compare with the Sheet).
  backup-now              Run the nightly backup now.
"""
import csv
import getpass
import json
import os
import sys

from . import auth, backup, db, service
from .rules import js_round, js_stringify, money, safe_int, validate_menu

DATA_DIR = os.environ.get("AAS_DATA_DIR", "/data")


def open_db():
    c = db.connect(os.path.join(DATA_DIR, "aas.sqlite3"))
    db.init(c)
    return c


def set_pin(conn):
    if db.get_setting(conn, "owner_hash"):
        sys.exit("Owner PIN is already set. Change it in the POS with the current PIN.")
    pin = getpass.getpass("New Owner PIN (8-20 digits): ").strip()
    if pin != getpass.getpass("Again: ").strip():
        sys.exit("PINs differ. Nothing changed.")
    with db.write(conn):
        auth.store_owner_pin(conn, pin)
    print("Owner PIN saved.")


def import_menus(conn, menus):
    added = 0
    if any(not isinstance(m, dict) or not safe_int(m.get("version")) or not isinstance(m.get("updatedAt"), str)
           for m in menus):
        raise SystemExit("Each menu needs version and updatedAt")
    with db.write(conn):
        for m in sorted(menus, key=lambda m: m["version"]):
            validate_menu({**m, "publicView": False})
            if service.version_menu(conn, m["version"]):
                continue
            service.insert_menu(conn, m)
            added += 1
    return added


def import_sheet(conn, folder):
    def read(name):
        path = os.path.join(folder, name + ".csv")
        if not os.path.exists(path):
            return []
        with open(path, newline="", encoding="utf-8") as f:
            return list(csv.reader(f))

    menus = []
    for row in read("Menu")[2:]:
        if row and row[0].strip().isdigit():
            menus.append(json.loads(row[1]))
    print("menu versions added:", import_menus(conn, menus))
    counts = {}
    with db.write(conn):
        for row in read("MenuChanges")[1:]:
            if len(row) >= 5:
                conn.execute("INSERT INTO menu_changes(at,version,item,old_value,new_value) VALUES(?,?,?,?,?)",
                             (row[0], int(row[1]), row[2], row[3], row[4]))
        for kind in service.KINDS:
            n = 0
            for row in read(service.LEDGERS[kind])[1:]:
                if len(row) < 12 or not row[0]:
                    continue
                data = json.loads(row[11])
                if conn.execute("SELECT 1 FROM events WHERE client_uuid=?", (row[0],)).fetchone():
                    continue
                total = data.get("total")
                conn.execute(
                    "INSERT INTO events(client_uuid,kind,received_at,device_time,business_day,device_id,receipt_no,"
                    "ticket_no,payment,amount_cents,quantity,menu_version,staff,status,payload_digest,payload_json) "
                    "VALUES(?,?,?,?,?,NULL,?,?,?,?,?,?,?,?,?,?)",
                    (row[0], kind, row[1], data["createdAt"], service.manila_day(data["createdAt"]), row[3], row[4],
                     row[5], js_round(total * 100) if money(total) else None,
                     data.get("quantity") if money(data.get("quantity")) else None,
                     data.get("menuVersion") if safe_int(data.get("menuVersion")) else None,
                     row[8], row[9], row[10], row[11]))
                if kind == "food" and row[9] == "POSTED":
                    for line in data["items"]:
                        conn.execute("INSERT INTO food_lines VALUES(?,?,?,?,?)",
                                     (row[0], line["id"], int(line["qty"]), js_round(line["amount"] * 100),
                                      data["createdAt"]))
                n += 1
            counts[kind] = n
        n = 0
        for row in read(service.LEDGERS["void"])[1:]:
            if len(row) < 12 or not row[0] or conn.execute("SELECT 1 FROM voids WHERE id=?", (row[0],)).fetchone():
                continue
            data = json.loads(row[11])
            sale = conn.execute("SELECT * FROM events WHERE client_uuid=?", (data["saleId"],)).fetchone()
            conn.execute("INSERT INTO voids(id,kind,sale_uuid,reason,voided_at,receipt_no,amount_cents,payment,"
                         "menu_version,payload_digest,payload_json) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                         (row[0], data["kind"], data["saleId"], data["reason"], row[1], row[3],
                          sale["amount_cents"] if sale else None, row[5], int(row[7]) if row[7].isdigit() else None,
                          row[10], row[11]))
            n += 1
        counts["void"] = n
    print("rows added:", counts)
    print("Payment proofs: copy the image files with the proof step in cloud/README.md.")


def totals(conn, day=None):
    q = ("SELECT business_day, payment, COUNT(*) n, SUM(amount_cents) c FROM events e "
         "WHERE kind IN ('service','food') AND status='POSTED' "
         "AND NOT EXISTS (SELECT 1 FROM voids v WHERE v.sale_uuid=e.client_uuid) "
         + ("AND business_day=? " if day else "") + "GROUP BY business_day, payment ORDER BY business_day, payment")
    for r in conn.execute(q, (day,) if day else ()):
        print(f"{r['business_day']}  {r['payment']:<6} {r['n']:>4} sales  PHP {r['c'] / 100:,.2f}")


def main(argv):
    if not argv:
        sys.exit(__doc__)
    conn = open_db()
    cmd, args = argv[0], argv[1:]
    if cmd == "set-pin":
        set_pin(conn)
    elif cmd == "set-password":
        from . import password_auth
        if len(args) not in (3,4):
            sys.exit("Usage: set-password USERNAME ROLE NAME [STAFF_ID]")
        username, role, name = args[:3]
        staff_id = args[3] if len(args)==4 else None
        if role=="cashier" and not any(s["id"]==staff_id and s["active"] and s["role"].strip().lower()=="cashier"
                                       for s in service.latest_menu(conn)["staff"]):
            sys.exit("Select an active cashier staff ID.")
        pw = getpass.getpass("New password (6–128 characters): ")
        if pw != getpass.getpass("Repeat password: "):
            sys.exit("Passwords differ. Nothing changed.")
        with db.write(conn):
            password_auth.provision(conn, username, role, name, pw, staff_id=staff_id)
        print("Password account saved; previous sessions revoked.")
    elif cmd == "enable-password-only":
        roles = {r["role"] for r in conn.execute("SELECT role FROM password_accounts WHERE revoked_at IS NULL")}
        if roles != {"owner","cfo","cashier"}:
            sys.exit("All three active password roles are required before cutover.")
        with db.write(conn):
            db.set_setting(conn,"password_only","1")
            db.audit(conn,"passwordOnlyCutover","ok",role="owner")
        print("Password-only authentication enabled.")
    elif cmd == "import-menu":
        data = json.load(open(args[0], encoding="utf-8"))
        print("menu versions added:", import_menus(conn, data if isinstance(data, list) else [data]))
    elif cmd == "import-sheet":
        import_sheet(conn, args[0])
    elif cmd == "totals":
        totals(conn, args[0] if args else None)
    elif cmd == "backup-now":
        print(json.dumps(backup.run_and_copy(DATA_DIR), indent=2))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])

