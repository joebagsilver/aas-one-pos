"""Nightly backup at 02:00 Manila (blueprint: Nightly backup).

SQLite online backup -> integrity_check -> gzip, keeping 14 daily and 8 weekly
(Sunday) copies under /data/backups, plus a CSV of the day's posted sales.
Off-site: when BACKUP_RECEIVER_URL/BACKUP_SECRET are set, each backup and sales CSV is copied to the
owner's private Google Drive and verified by downloading it back (aas/offsite.py).
"""
import csv
import gzip
import logging
import os
import shutil
import sqlite3
import time
from datetime import datetime, timedelta

from . import db, offsite, service

log = logging.getLogger("aas.backup")
KEEP_DAILY, KEEP_WEEKLY = 14, 8


def run(data_dir, today=None) -> str:
    """Make tonight's backup; returns the .gz path. Raises if the copy is not sound."""
    today = today or datetime.now(service.MANILA).strftime("%Y-%m-%d")
    folder = os.path.join(data_dir, "backups")
    os.makedirs(folder, exist_ok=True)
    tmp = os.path.join(folder, f"aas-{today}.sqlite3.tmp")
    src = db.connect(os.path.join(data_dir, "aas.sqlite3"))
    dst = sqlite3.connect(tmp)
    try:
        src.backup(dst)
        ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        dst.close()
    if ok != "ok":
        os.remove(tmp)
        raise RuntimeError("integrity_check: " + str(ok))
    final = os.path.join(folder, f"aas-{today}.sqlite3.gz")
    with open(tmp, "rb") as f, gzip.open(final + ".part", "wb") as g:
        shutil.copyfileobj(f, g)
    os.replace(final + ".part", final)
    os.remove(tmp)
    yesterday = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    write_csv(src, yesterday, os.path.join(folder, f"sales-{yesterday}.csv"))
    prune(folder)
    with db.write(src):
        db.set_setting(src, "backup_last", db.now_iso())
        db.set_setting(src, "backup_last_bytes", os.path.getsize(final))
        db.set_setting(src, "backup_last_error", "")
    src.close()
    return final


def run_and_copy(data_dir, today=None, client=None) -> dict:
    """Backup, then off-site copy if configured. Records the outcome for /health."""
    final = run(data_dir, today)
    result = {"backup": final, "offsite": None}
    if not (client or offsite.enabled()):
        return result
    c = db.connect(os.path.join(data_dir, "aas.sqlite3"))
    try:
        done = offsite.push_backup(os.path.dirname(final), final, client)
        detail = ", ".join(f"{d['name']} sha256 {d['sha256'][:12]} verified" for d in done)
        with db.write(c):
            db.set_setting(c, "backup_last_offsite", f"{db.now_iso()} {detail}")
            db.set_setting(c, "backup_offsite_error", "")
        result["offsite"] = done
        return result
    except Exception as e:
        with db.write(c):
            db.set_setting(c, "backup_offsite_error", f"{db.now_iso()} {e}")
        raise
    finally:
        c.close()


def write_csv(conn, day, path):
    rows = conn.execute(
        "SELECT e.business_day, e.kind, e.receipt_no, e.payment, e.amount_cents, e.staff, e.device_time, e.client_uuid "
        "FROM events e WHERE e.kind IN ('service','food') AND e.status='POSTED' AND e.business_day=? "
        "AND NOT EXISTS (SELECT 1 FROM voids v WHERE v.sale_uuid=e.client_uuid) ORDER BY e.device_time", (day,))
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Day", "Kind", "Receipt", "Payment", "Amount PHP", "Staff", "Device time", "Event ID"])
        for r in rows:
            w.writerow([r[0], r[1], r[2], r[3], f"{(r[4] or 0) / 100:.2f}", r[5], r[6], r[7]])


def prune(folder):
    days = sorted(f[4:14] for f in os.listdir(folder) if f.startswith("aas-") and f.endswith(".sqlite3.gz"))
    keep = set(days[-KEEP_DAILY:])
    sundays = [d for d in days if datetime.strptime(d, "%Y-%m-%d").weekday() == 6]
    keep |= set(sundays[-KEEP_WEEKLY:])
    for d in days:
        if d not in keep:
            os.remove(os.path.join(folder, f"aas-{d}.sqlite3.gz"))
            csv_path = os.path.join(folder, f"sales-{d}.csv")
            if os.path.exists(csv_path):
                os.remove(csv_path)


def loop(data_dir):
    while True:
        now = datetime.now(service.MANILA)
        nxt = now.replace(hour=2, minute=0, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        time.sleep((nxt - now).total_seconds())
        try:
            out = run_and_copy(data_dir)
            log.info("backup ok %s offsite %s", out["backup"], bool(out["offsite"]))
        except Exception as e:
            log.exception("backup failed")
            try:
                c = db.connect(os.path.join(data_dir, "aas.sqlite3"))
                with db.write(c):
                    db.set_setting(c, "backup_last_error", f"{db.now_iso()} {e}")
                c.close()
            except Exception:
                pass
