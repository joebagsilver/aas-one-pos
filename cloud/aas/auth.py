"""Owner PIN, paired devices, staff keys and HMAC approvals.

Hash and signature formats match backend/Code.gs exactly (pinDigest, digestText,
approval, washerSplitProof), so Script Properties could be carried over if the
owner chooses; the default plan is still to set a new PIN and re-pair.
"""
import base64
import hashlib
import hmac
import json
import re
import time
import uuid

from . import db
from .rules import js_stringify, menu_text

PIN_RE = re.compile(r"\d{8,20}")
UUID_RE = re.compile(r"[a-f0-9-]{36}")
KEY_RE = re.compile(r"[a-f0-9-]{72}")


class Denied(Exception):
    pass


def equal_text(a, b) -> bool:
    return isinstance(a, str) and isinstance(b, str) and hmac.compare_digest(a.encode(), b.encode())


def digest_text(text: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest()).decode()


def pin_digest(salt: str, pin: str) -> str:
    digest = salt + ":" + pin
    for _ in range(2048):
        digest = base64.b64encode(hashlib.sha256(digest.encode()).digest()).decode()
    return digest


def new_uuid() -> str:
    return str(uuid.uuid4())


# ---------- Owner PIN ----------

def store_owner_pin(conn, pin) -> None:
    if not isinstance(pin, str) or not PIN_RE.fullmatch(pin):
        raise Denied("Enter an 8–20 digit PIN first.")
    salt = new_uuid() + new_uuid()
    db.set_setting(conn, "owner_salt", salt)
    db.set_setting(conn, "owner_hash", pin_digest(salt, pin))
    if not db.get_setting(conn, "approval_key"):
        db.set_setting(conn, "approval_key", new_uuid() + new_uuid())
    db.set_setting(conn, "pin_failures", "0")
    db.set_setting(conn, "pin_locked_until", "0")


def verify_pin(conn, pin, *, allow_session=True) -> None:
    # New owner sessions are bearer credentials for ordinary requests; sensitive actions
    # still require the owner to re-enter a password (or legacy PIN).
    from . import password_auth
    if isinstance(pin, str) and password_auth.SESSION_RE.fullmatch(pin):
        if not allow_session:
            raise Denied("Re-enter your Owner password to continue.")
        password_auth.session(conn, pin, ("owner",))
        return
    owner = conn.execute("SELECT username FROM password_accounts WHERE role='owner' AND revoked_at IS NULL").fetchone()
    if owner and isinstance(pin,str) and (db.get_setting(conn,"password_only","0")=="1" or not PIN_RE.fullmatch(pin)):
        password_auth.verify_password(conn, owner["username"], pin)
        return
    if db.get_setting(conn,"password_only","0")=="1":
        raise Denied("Sign in with your Owner password.")
    # Legacy PINs remain valid until password-only cutover is explicitly enabled.
    now = int(time.time() * 1000)
    if int(db.get_setting(conn, "pin_locked_until", "0") or 0) > now:
        raise Denied("Owner PIN temporarily locked. Try again later.")
    expected = db.get_setting(conn, "owner_hash")
    if not expected:
        raise Denied("Owner PIN setup is required.")
    if isinstance(pin, str) and PIN_RE.fullmatch(pin) and equal_text(
            pin_digest(db.get_setting(conn, "owner_salt"), pin), expected):
        db.set_setting(conn, "pin_failures", "0")
        return
    failures = int(db.get_setting(conn, "pin_failures", "0") or 0) + 1
    db.set_setting(conn, "pin_failures", str(failures % 5))
    if failures >= 5:
        db.set_setting(conn, "pin_locked_until", str(now + 15 * 60 * 1000))
    raise Denied("Owner PIN locked for 15 minutes." if failures >= 5 else "Incorrect Owner PIN.")


# ---------- Devices ----------

def pair_device(conn, label):
    if not menu_text(label):
        raise Denied("Enter a device name.")
    device_id, token = new_uuid(), new_uuid() + new_uuid()
    conn.execute("INSERT INTO devices(id,label,token_hash,created_at) VALUES(?,?,?,?)",
                 (device_id, label, digest_text(token), db.now_iso()))
    return {"deviceId": device_id, "token": token}


def verify_device(conn, body) -> str:
    device_id, token = body.get("deviceId"), body.get("token")
    row = None
    if isinstance(device_id, str) and UUID_RE.fullmatch(device_id):
        row = conn.execute("SELECT token_hash FROM devices WHERE id=? AND revoked_at IS NULL",
                           (device_id,)).fetchone()
    if not row or not isinstance(token, str) or len(token) != 72 or not equal_text(row["token_hash"], digest_text(token)):
        raise Denied("Cashier device is not paired.")
    return device_id


# ---------- Staff keys ----------

def staff_access(conn, body, roles, latest_menu):
    account_id, key = body.get("accountId"), body.get("accessKey")
    from . import password_auth
    if isinstance(key,str) and password_auth.SESSION_RE.fullmatch(key):
        if not isinstance(account_id, str) or not UUID_RE.fullmatch(account_id):
            raise Denied("Invalid or expired password session.")
        device = verify_device(conn, body) if body.get("deviceId") and db.get_setting(conn,"password_only","0")!="1" else None
        row = password_auth.session(conn,key,roles,account_id=account_id,device_id=device)
        name = password_auth.active_cashier(row,latest_menu) if row["role"]=="cashier" else row["name"]
        return {"role":row["role"],"name":name}
    if db.get_setting(conn,"password_only","0")=="1":
        raise Denied("Sign in with your username and password.")
    if not (isinstance(account_id, str) and UUID_RE.fullmatch(account_id)
            and isinstance(key, str) and KEY_RE.fullmatch(key)):
        raise Denied("Sign in with your staff access key.")
    row = conn.execute("SELECT * FROM accounts WHERE id=? AND revoked_at IS NULL", (account_id,)).fetchone()
    if not row or row["role"] not in roles or not equal_text(row["key_hash"], digest_text(key)):
        raise Denied("Invalid or revoked access key.")
    if row["role"] == "cashier":
        staff = next((s for s in latest_menu()["staff"] if s["id"] == row["staff_id"] and s["active"]
                      and s["role"].strip().lower() == "cashier"), None)
        if not staff:
            raise Denied("This cashier is inactive in the staff list.")
        return {"role": "cashier", "name": staff["name"]}
    return {"role": row["role"], "name": row["name"]}


def cashier_access(conn, body, latest_menu):
    if db.get_setting(conn,"password_only","0")=="1":
        # The account session, not a registered browser, authorizes all POS transactions.
        key = body.get("accessKey")
        if key:
            return staff_access(conn, body, ("owner","cfo","cashier"), latest_menu), None
        from . import password_auth
        token = body.get("ownerPin")
        row = password_auth.session(conn, token, ("owner",))
        return {"role":row["role"],"name":row["name"]}, None
    device = verify_device(conn, body)
    if body.get("ownerPin"):
        verify_pin(conn, body["ownerPin"])
        return {"role": "owner", "name": "Owner"}, device
    from . import password_auth
    key = body.get("accessKey")
    roles = ("cashier",) if isinstance(key,str) and password_auth.SESSION_RE.fullmatch(key) else ("cashier", "cfo")
    return staff_access(conn, body, roles, latest_menu), device


def issue_access(conn, body, latest):
    role, staff_id, name = body.get("role"), body.get("staffId"), body.get("name")
    cashier = None
    if role == "cashier":
        cashier = next((s for s in latest["staff"] if s["id"] == staff_id and s["active"]
                        and s["role"].strip().lower() == "cashier"), None)
    if not cashier and not (role == "cfo" and menu_text(name)):
        raise Denied("Choose an active cashier or enter the CFO name.")
    account_id, key = new_uuid(), new_uuid() + new_uuid()
    conn.execute("INSERT INTO accounts(id,role,staff_id,name,key_hash,created_at) VALUES(?,?,?,?,?,?)",
                 (account_id, role, cashier["id"] if cashier else "",
                  cashier["name"] if cashier else name.strip(), digest_text(key), db.now_iso()))
    return {"credential": account_id + "." + key}


# ---------- HMAC approvals ----------

def _sign(conn, data: str) -> str:
    key = db.get_setting(conn, "approval_key")
    if not key:
        raise Denied("Owner PIN setup is required.")
    return base64.urlsafe_b64encode(hmac.new(key.encode(), data.encode(), hashlib.sha256).digest()).decode()


def approval(conn, version, ticket_id, vehicle, line) -> str:
    return _sign(conn, js_stringify([version, ticket_id, vehicle, line.get("id"), round_half_up(line["amount"] * 100)]))


def vehicle_class_approval(conn, version, ticket_id, model, vehicle_type) -> str:
    """Owner/CFO approval for one order's vehicle type override, bound to the
    menu version, the order, the canonical model and the approved class."""
    key = "".join(ch for ch in model.lower() if ch in "abcdefghijklmnopqrstuvwxyz0123456789") if isinstance(model, str) else None
    return _sign(conn, js_stringify(["vehicle-class", version, ticket_id, key, vehicle_type]))


def washer_split_proof(conn, ticket_id, shares) -> str:
    return _sign(conn, js_stringify(["washer-split", ticket_id, [[s.get("id"), s.get("bps")] for s in shares]]))


def round_half_up(x) -> int:
    """JavaScript Math.round."""
    import math
    return int(math.floor(x + 0.5))

