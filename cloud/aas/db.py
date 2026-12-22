"""SQLite storage: one file on the Railway volume (blueprint: Database schema)."""
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

DATA_DIR = os.environ.get("AAS_DATA_DIR", "/data")
DB_PATH = os.path.join(DATA_DIR, "aas.sqlite3")

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS menu_versions (
  version INTEGER PRIMARY KEY, menu_json TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS menu_changes (
  id INTEGER PRIMARY KEY, at TEXT NOT NULL, version INTEGER NOT NULL REFERENCES menu_versions(version),
  item TEXT NOT NULL, old_value TEXT, new_value TEXT);
CREATE TABLE IF NOT EXISTS devices (
  id TEXT PRIMARY KEY, label TEXT NOT NULL, token_hash TEXT NOT NULL,
  created_at TEXT NOT NULL, revoked_at TEXT);
CREATE TABLE IF NOT EXISTS accounts (
  id TEXT PRIMARY KEY, role TEXT NOT NULL CHECK (role IN ('cashier','cfo')),
  staff_id TEXT, name TEXT NOT NULL, key_hash TEXT NOT NULL,
  created_at TEXT NOT NULL, revoked_at TEXT);
CREATE TABLE IF NOT EXISTS events (
  client_uuid    TEXT PRIMARY KEY,
  kind           TEXT NOT NULL CHECK (kind IN ('service','food','chemical','washCompletion')),
  received_at    TEXT NOT NULL,
  device_time    TEXT NOT NULL,
  business_day   TEXT NOT NULL,
  device_id      TEXT REFERENCES devices(id),
  receipt_no     TEXT, ticket_no TEXT, payment TEXT,
  amount_cents   INTEGER,                 -- total in centavos (service, food)
  quantity       REAL,
  menu_version   INTEGER,
  staff          TEXT,
  status         TEXT NOT NULL,
  payload_digest TEXT NOT NULL,
  payload_json   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_kind_day ON events(kind, business_day);
CREATE INDEX IF NOT EXISTS events_status ON events(status);
CREATE TABLE IF NOT EXISTS food_lines (
  client_uuid TEXT NOT NULL REFERENCES events(client_uuid),
  item_id TEXT NOT NULL, qty INTEGER NOT NULL CHECK (qty BETWEEN 1 AND 100),
  amount_cents INTEGER NOT NULL, device_time TEXT NOT NULL,
  PRIMARY KEY (client_uuid, item_id));
CREATE TABLE IF NOT EXISTS voids (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('service','food')),
  sale_uuid TEXT NOT NULL UNIQUE REFERENCES events(client_uuid),
  reason TEXT NOT NULL, voided_at TEXT NOT NULL, receipt_no TEXT, amount_cents INTEGER,
  payment TEXT, menu_version INTEGER, payload_digest TEXT NOT NULL, payload_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS payment_proofs (
  id TEXT PRIMARY KEY,
  sale_uuid TEXT NOT NULL UNIQUE REFERENCES events(client_uuid),
  method TEXT NOT NULL CHECK (method IN ('GCash','Maya','Card')),
  file_path TEXT NOT NULL,
  sha256 TEXT NOT NULL, mime TEXT NOT NULL, bytes INTEGER NOT NULL, uploaded_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY, at TEXT NOT NULL, action TEXT NOT NULL,
  actor_role TEXT, actor_name TEXT, device_id TEXT, target TEXT, result TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS audit_at ON audit_log(at);
CREATE TABLE IF NOT EXISTS live_service_orders (
  ticket_id TEXT PRIMARY KEY, account_id TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('OPEN','PAID','CANCELLED')),
  created_at TEXT NOT NULL, last_seen_at TEXT NOT NULL,
  payload_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS live_orders_status ON live_service_orders(status);
CREATE TABLE IF NOT EXISTS deleted_sales (
  id INTEGER PRIMARY KEY, sale_uuid TEXT NOT NULL, kind TEXT NOT NULL, deleted_at TEXT NOT NULL,
  deleted_by TEXT NOT NULL, reason TEXT NOT NULL, receipt_no TEXT, business_day TEXT, payment TEXT,
  amount_cents INTEGER, event_json TEXT NOT NULL, void_json TEXT, proof_json TEXT);
CREATE TABLE IF NOT EXISTS drawer_closings (
  id INTEGER PRIMARY KEY, business_day TEXT NOT NULL, closed_at TEXT NOT NULL,
  closed_by TEXT NOT NULL, closed_role TEXT NOT NULL, device_id TEXT,
  opening_float_cents INTEGER NOT NULL, denominations_json TEXT NOT NULL, counted_cents INTEGER NOT NULL,
  payouts_cents INTEGER NOT NULL DEFAULT 0, payouts_note TEXT NOT NULL DEFAULT '',
  cash_sales_cents INTEGER NOT NULL, expected_cents INTEGER NOT NULL, variance_cents INTEGER NOT NULL,
  payments_json TEXT NOT NULL, sales_count INTEGER NOT NULL, notes TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS drawer_closings_day ON drawer_closings(business_day);
CREATE TABLE IF NOT EXISTS customer_hidden (
  key TEXT PRIMARY KEY, name TEXT NOT NULL, hidden_at TEXT NOT NULL, hidden_by TEXT NOT NULL,
  hidden_upto INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sheet_outbox (
  id INTEGER PRIMARY KEY, source TEXT NOT NULL, row_key TEXT NOT NULL,
  enqueued_at TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
  last_error TEXT, sent_at TEXT, UNIQUE (source, row_key));
CREATE TABLE IF NOT EXISTS online_bookings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  booking_code TEXT UNIQUE,
  source TEXT NOT NULL CHECK (source IN ('website','messenger')),
  customer_name TEXT NOT NULL, customer_phone TEXT NOT NULL, messenger_psid TEXT,
  vehicle_type TEXT NOT NULL, vehicle_class TEXT NOT NULL, vehicle_model TEXT NOT NULL DEFAULT '',
  plate_number TEXT NOT NULL DEFAULT '',
  service_id TEXT NOT NULL, service_name TEXT NOT NULL, addons_json TEXT NOT NULL DEFAULT '[]',
  estimated_price REAL, price_kind TEXT NOT NULL CHECK (price_kind IN ('fixed','from','quote')),
  scheduled_date TEXT NOT NULL, scheduled_time TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','confirmed','in_bay','completed','cancelled')),
  ticket_id TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  notified_at TEXT, ntfy_at TEXT, notify_attempts INTEGER NOT NULL DEFAULT 0, notify_error TEXT);
CREATE INDEX IF NOT EXISTS online_bookings_slot ON online_bookings(scheduled_date, scheduled_time);
CREATE INDEX IF NOT EXISTS online_bookings_phone ON online_bookings(customer_phone);
CREATE TABLE IF NOT EXISTS booking_notices (
  id INTEGER PRIMARY KEY, booking_id INTEGER NOT NULL REFERENCES online_bookings(id),
  kind TEXT NOT NULL CHECK (kind IN ('confirmed','rescheduled','cancelled')), channel TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('queued','sent','failed','replaced')),
  attempts INTEGER NOT NULL DEFAULT 0, error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS booking_notices_booking ON booking_notices(booking_id);
CREATE INDEX IF NOT EXISTS booking_notices_status ON booking_notices(status);
CREATE TABLE IF NOT EXISTS messenger_threads (
  psid TEXT PRIMARY KEY, messages_json TEXT NOT NULL DEFAULT '[]', mids_json TEXT NOT NULL DEFAULT '[]',
  handoff_until TEXT, updated_at TEXT NOT NULL);
"""

_write_lock = threading.Lock()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def connect(path: str | None = None) -> sqlite3.Connection:
    path = path or DB_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path, timeout=5, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def init(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    from . import password_auth
    password_auth.init(conn)


@contextmanager
def write(conn: sqlite3.Connection):
    """One writer at a time (replaces the Apps Script 10 s script lock)."""
    with _write_lock:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise


def get_setting(conn, key, default=None):
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn, key, value):
    conn.execute(
        "INSERT INTO settings(key,value,updated_at) VALUES(?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
        (key, str(value), now_iso()),
    )


def audit(conn, action, result, *, role=None, name=None, device=None, target=None):
    conn.execute(
        "INSERT INTO audit_log(at,action,actor_role,actor_name,device_id,target,result) VALUES(?,?,?,?,?,?,?)",
        (now_iso(), action, role, name, device, target, result),
    )


def outbox(conn, source, row_key):
    conn.execute(
        "INSERT OR IGNORE INTO sheet_outbox(source,row_key,enqueued_at) VALUES(?,?,?)",
        (source, row_key, now_iso()),
    )

