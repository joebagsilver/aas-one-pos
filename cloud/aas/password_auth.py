"""Password accounts and revocable, expiring sessions; never store plaintext credentials."""
import hashlib
import hmac
import re
import secrets
import time

from . import db

USERNAME_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{2,39}")
SESSION_RE = re.compile(r"ps_[a-f0-9]{64}")
ROLES = {"owner", "cfo", "cashier"}
ITERATIONS = 600_000
GENERIC = "Invalid username or password."
SCHEMA = """
CREATE TABLE IF NOT EXISTS password_accounts (
  id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE, role TEXT NOT NULL
  CHECK(role IN ('owner','cfo','cashier')), name TEXT NOT NULL, staff_id TEXT,
  salt TEXT NOT NULL, password_hash TEXT NOT NULL, created_at TEXT NOT NULL,
  revoked_at TEXT, failures INTEGER NOT NULL DEFAULT 0, locked_until INTEGER NOT NULL DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS one_password_owner ON password_accounts(role) WHERE role='owner';
CREATE TABLE IF NOT EXISTS password_sessions (
  token_hash TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES password_accounts(id),
  device_id TEXT REFERENCES devices(id), expires_at INTEGER NOT NULL, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS password_sessions_account ON password_sessions(account_id);
"""

def init(conn):
    conn.executescript(SCHEMA)

def digest(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), ITERATIONS).hex()

def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()

def validate_password(password):
    if not isinstance(password, str) or not 6 <= len(password) <= 128 or password.isspace() or SESSION_RE.fullmatch(password):
        from .auth import Denied
        raise Denied("Choose a new password of 6–128 characters. Letters, numbers and spaces are allowed.")

def provision(conn, username, role, name, password, *, staff_id=None):
    from .auth import Denied, new_uuid
    if not isinstance(username, str) or not USERNAME_RE.fullmatch(username) or role not in ROLES:
        raise Denied("Invalid username or role.")
    if not isinstance(name, str) or not name.strip() or len(name) > 150:
        raise Denied("Enter a display name.")
    validate_password(password)
    row = conn.execute("SELECT * FROM password_accounts WHERE username=?", (username,)).fetchone()
    if role == "cashier" and not staff_id:
        raise Denied("Choose an active cashier.")
    if role == "owner":
        other = conn.execute("SELECT username FROM password_accounts WHERE role='owner'").fetchone()
        if other and other["username"].lower() != username.lower():
            raise Denied("An Owner account already exists.")
        if not db.get_setting(conn, "approval_key"):
            db.set_setting(conn, "approval_key", secrets.token_hex(32))
    if row and row["role"] != role:
        raise Denied("Existing account roles cannot be changed.")
    salt = secrets.token_hex(16)
    hashed = digest(password, salt)
    if row:
        conn.execute("UPDATE password_accounts SET name=?,staff_id=?,salt=?,password_hash=?,revoked_at=NULL,"
                     "failures=0,locked_until=0 WHERE id=?", (name.strip(), staff_id, salt, hashed, row["id"]))
        conn.execute("DELETE FROM password_sessions WHERE account_id=?", (row["id"],))
    else:
        conn.execute("INSERT INTO password_accounts(id,username,role,name,staff_id,salt,password_hash,created_at)"
                     " VALUES(?,?,?,?,?,?,?,?)", (new_uuid(), username, role, name.strip(), staff_id, salt, hashed, db.now_iso()))
    db.audit(conn, "passwordAccountProvision", "ok", role="owner", target=username)

def verify_password(conn, username, password):
    from .auth import Denied
    if not isinstance(username, str) or not USERNAME_RE.fullmatch(username) or not isinstance(password, str) or len(password)>128:
        raise Denied(GENERIC)
    row = conn.execute("SELECT * FROM password_accounts WHERE username=? AND revoked_at IS NULL", (username,)).fetchone()
    now = int(time.time())
    if row and row["locked_until"] > now:
        raise Denied(GENERIC)
    # Unknown usernames share one persistent rate bucket; no unbounded database growth.
    if not row and int(db.get_setting(conn, "pw_unknown_locked", "0")) > now:
        raise Denied(GENERIC)
    computed = digest(password, row["salt"] if row else "00"*16)
    if not row or not hmac.compare_digest(computed, row["password_hash"]):
        if row:
            failures = row["failures"] + 1
            conn.execute("UPDATE password_accounts SET failures=?,locked_until=? WHERE id=?",
                         (failures % 5, now+900 if failures>=5 else 0, row["id"]))
        else:
            failures = int(db.get_setting(conn, "pw_unknown_attempts", "0"))+1
            db.set_setting(conn, "pw_unknown_attempts", failures%5)
            if failures>=5: db.set_setting(conn, "pw_unknown_locked", now+900)
        db.audit(conn, "passwordSignIn", "denied")
        raise Denied(GENERIC)
    conn.execute("UPDATE password_accounts SET failures=0,locked_until=0 WHERE id=?", (row["id"],))
    return row

def active_cashier(row, latest_menu):
    from .auth import Denied
    staff = next((s for s in latest_menu()["staff"] if s["id"] == row["staff_id"] and s["active"]
                  and s["role"].strip().lower()=="cashier"), None)
    if not staff:
        raise Denied("This cashier is inactive in the staff list.")
    return staff["name"]

def signin(conn, body, latest_menu):
    from .auth import verify_device
    row = verify_password(conn, body.get("username"), body.get("password"))
    device = None
    name = row["name"]
    if row["role"]=="cashier":
        if db.get_setting(conn,"password_only","0")!="1":
            device = verify_device(conn, body)
        name = active_cashier(row, latest_menu)
    now = int(time.time())
    conn.execute("DELETE FROM password_sessions WHERE expires_at<=?", (now,))
    token = "ps_"+secrets.token_hex(32)
    ttl = 30*86400 if row["role"]=="cashier" else 12*3600
    conn.execute("INSERT INTO password_sessions VALUES(?,?,?,?,?)",
                 (token_hash(token), row["id"], device, now+ttl, db.now_iso()))
    db.audit(conn,"passwordSignIn","ok",role=row["role"],name=name,device=device)
    return {"account":{"role":row["role"],"name":name,"username":row["username"]},
            "accountId":row["id"],"accessKey":token,"expiresAt":now+ttl,
            "deviceFree":db.get_setting(conn,"password_only","0")=="1"}

def session(conn, token, roles, *, account_id=None, device_id=None):
    from .auth import Denied
    if not isinstance(token,str) or not SESSION_RE.fullmatch(token):
        raise Denied("Invalid or expired password session.")
    row = conn.execute("SELECT a.*,s.device_id FROM password_sessions s JOIN password_accounts a ON a.id=s.account_id "
                       "WHERE s.token_hash=? AND s.expires_at>? AND a.revoked_at IS NULL",
                       (token_hash(token), int(time.time()))).fetchone()
    if not row or row["role"] not in roles or (account_id is not None and row["id"]!=account_id) or (
            row["role"]=="cashier" and db.get_setting(conn,"password_only","0")!="1" and (not device_id or row["device_id"]!=device_id)):
        raise Denied("Invalid or expired password session.")
    return row

def signout(conn, token):
    if isinstance(token,str) and SESSION_RE.fullmatch(token):
        conn.execute("DELETE FROM password_sessions WHERE token_hash=?", (token_hash(token),))
    return {"signedOut":True}
