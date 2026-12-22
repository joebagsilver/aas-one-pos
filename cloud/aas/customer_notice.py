"""Tells the customer when the shop confirms, moves or cancels their booking.

Messenger customers get it in the chat. Facebook only accepts that within 24 hours of
the customer's last message, so a refusal falls back to SMS (Semaphore). Website
customers get an SMS. If nothing gets through, the POS shows "call the customer" and
the Owner is told on Telegram: a confirmation is never silently lost.
"""
import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request

from . import db, service

log = logging.getLogger("aas.notice")
GRAPH_URL = "https://graph.facebook.com/v24.0/me/messages"
SMS_URL = "https://api.semaphore.co/api/v4/messages"
MAX_TRIES = 4
SHOP = "Aesthetic Auto Spa"
CALL = "0991 478 0344"


class Permanent(Exception):
    """Retrying cannot help (refused by the provider)."""


def channels(booking):
    out = []
    if booking["messenger_psid"] and os.environ.get("META_PAGE_ACCESS_TOKEN"):
        out.append("messenger")
    if os.environ.get("SEMAPHORE_API_KEY"):
        out.append("sms")
    return out


def queue(conn, booking, kind):
    """Called in the same transaction as the status change. Only the latest news is worth sending."""
    if kind not in ("confirmed", "rescheduled", "cancelled"):
        return
    now = service.iso_now()
    conn.execute("UPDATE booking_notices SET status='replaced', updated_at=? WHERE booking_id=? AND status='queued'",
                 (now, booking["id"]))
    usable = channels(booking)
    conn.execute("INSERT INTO booking_notices(booking_id,kind,channel,status,error,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                 (booking["id"], kind, usable[0] if usable else "", "queued" if usable else "failed",
                  None if usable else "No customer message service is set up.", now, now))


def text_for(booking, kind, channel):
    # No customer-typed words: nobody can use the shop's number to text a stranger a link.
    from .notify import when
    at = when(booking).replace(" · ", ", ")
    if channel == "sms":        # one 160-character SMS, so each notice costs one credit
        if kind == "confirmed":
            return f"{SHOP}: Booking {booking['booking_code']} CONFIRMED, {at}. Across NFA Maramag, Wao Rd. Changes? Call {CALL}"
        if kind == "rescheduled":
            return f"{SHOP}: Booking {booking['booking_code']} MOVED to {at}. Across NFA Maramag, Wao Rd. Changes? Call {CALL}"
        return f"{SHOP}: Sorry, booking {booking['booking_code']} on {at} was cancelled. To rebook, call {CALL}"
    if kind == "confirmed":
        return (f"{SHOP}: Your booking {booking['booking_code']} is CONFIRMED for {at}. {booking['service_name']}. "
                f"We are across NFA Maramag, Wao Road. To change it, call {CALL}. Salamat!")
    if kind == "rescheduled":
        return (f"{SHOP}: Your booking {booking['booking_code']} is MOVED to {at}. {booking['service_name']}. "
                f"We are across NFA Maramag, Wao Road. If that time does not suit you, call {CALL}. Salamat!")
    return (f"{SHOP}: Sorry, your booking {booking['booking_code']} for {at} was cancelled. "
            f"To choose another time, call {CALL}.")


def _open(req):
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        if exc.code == 429 or exc.code >= 500:
            raise
        raise Permanent(f"HTTP {exc.code}")


def send(channel, booking, text):
    if channel == "messenger":
        _open(urllib.request.Request(GRAPH_URL, method="POST", data=json.dumps(
            {"recipient": {"id": booking["messenger_psid"]}, "messaging_type": "UPDATE", "message": {"text": text}}).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + os.environ["META_PAGE_ACCESS_TOKEN"]}))
        return
    form = {"apikey": os.environ["SEMAPHORE_API_KEY"], "number": "0" + booking["customer_phone"][3:], "message": text}
    if os.environ.get("SEMAPHORE_SENDER_NAME"):
        form["sendername"] = os.environ["SEMAPHORE_SENDER_NAME"]
    out = _open(urllib.request.Request(SMS_URL, method="POST", data=urllib.parse.urlencode(form).encode()))
    first = out[0] if isinstance(out, list) and out and isinstance(out[0], dict) else {}
    if not first.get("message_id") or str(first.get("status", "")).lower() in ("failed", "refunded"):
        raise Permanent("SMS was not accepted")


def drain_once(conn, sender=None, tell_owner=None):
    sender = sender or send
    sent = 0
    for n in conn.execute("SELECT * FROM booking_notices WHERE status='queued' ORDER BY id LIMIT 50").fetchall():
        booking = conn.execute("SELECT * FROM online_bookings WHERE id=?", (n["booking_id"],)).fetchone()
        status, channel, tries, error = "sent", n["channel"], n["attempts"] + 1, None
        try:
            sender(channel, booking, text_for(booking, n["kind"], channel))
            sent += 1
        except Exception as exc:
            error = f"{channel}: {type(exc).__name__} {exc}"
            for secret in ("META_PAGE_ACCESS_TOKEN", "SEMAPHORE_API_KEY"):
                error = error.replace(os.environ.get(secret) or "\0", "***")
            error = error[:300]
            log.warning("customer notice failed: %s", error)
            status = "queued"
            if isinstance(exc, Permanent) or tries >= MAX_TRIES:
                left = channels(booking)
                left = left[left.index(channel) + 1:] if channel in left else []
                if left:
                    channel, tries = left[0], 0
                else:
                    status = "failed"
        with db.write(conn):
            # A newer decision may have replaced this one while it was being sent.
            conn.execute("UPDATE booking_notices SET status=CASE WHEN status='replaced' AND ?<>'sent' THEN status ELSE ? END, "
                         "channel=?, attempts=?, error=?, updated_at=? WHERE id=?",
                         (status, status, channel, tries, error, service.iso_now(), n["id"]))
        if status == "failed" and tell_owner:
            try:
                tell_owner(booking, n["kind"])
            except Exception as exc:
                log.warning("owner not told: %s", type(exc).__name__)
    return sent
