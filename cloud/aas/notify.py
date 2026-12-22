"""Instant phone alerts for new online bookings: Telegram, plus optional ntfy.

The booking is saved first and the alert is sent right after from a background
thread, so a Telegram outage never loses or delays a booking; unsent alerts are
retried for a day. Each channel is off until its variables are set.
"""
import html
import json
import logging
import os
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone

from . import bookings, customer_notice, db

log = logging.getLogger("aas.notify")
wake = threading.Event()
RETRY_SECONDS = 30


def telegram_on():
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"))


def ntfy_on():
    return bool(os.environ.get("NTFY_TOPIC"))


def _post(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read() or b"{}")


def telegram(method, body):
    return _post(f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/{method}", body)


def send_channel(channel, body):
    return telegram("sendMessage", body) if channel == "telegram" else _post("https://ntfy.sh/", body)


def when(b):
    at = datetime.fromisoformat(f"{b['scheduled_date']}T{b['scheduled_time']}")
    return f"{at:%a, %b} {at.day}, {at.year} · {at.hour % 12 or 12}:{at:%M} {'AM' if at.hour < 12 else 'PM'}"


def price(b):
    if b["estimated_price"] is None:
        return "needs a quote"
    return ("from " if b["price_kind"] == "from" else "") + f"₱{b['estimated_price']:,.2f}".removesuffix(".00")


def message(b):
    e = html.escape
    title = "🚗 NEW BOOKING [WEBSITE]" if b["source"] == "website" else "💬 NEW BOOKING [FB MESSENGER]"
    car = bookings.VEHICLE_LABELS.get(b["vehicle_type"], b["vehicle_type"].title())
    car = " · ".join(e(x) for x in (car, b["vehicle_model"], b["plate_number"]) if x)
    lines = [f"<b>{title}</b>", f"<b>{b['booking_code']}</b>", "", f"👤 {e(b['customer_name'])}", f"📞 {b['customer_phone']}",
             f"🚘 {car}", f"🧽 {e(b['service_name'])} — <b>{price(b)}</b>", f"🗓 <b>{when(b)}</b>"]
    if b["notes"]:
        lines.append(f"📝 {e(b['notes'])}")
    return "\n".join(lines)


def day_buttons(i):
    today = bookings.manila_now().date()
    days = [today + timedelta(days=n) for n in range(8)]
    out = [{"text": f"{d:%a %b} {d.day}", "callback_data": f"bk:day:{i}:{d:%Y%m%d}"} for d in days if open_slots(d.isoformat())]
    return [out[n:n + 2] for n in range(0, len(out), 2)]


def open_slots(day):
    now = bookings.manila_now().strftime("%Y-%m-%dT%H:%M")
    return [s for s in bookings.SLOTS if f"{day}T{s}" > now]


def buttons(b, step="", day=""):
    """No typing: Reschedule shows the days, then the times."""
    i, back = b["id"], [{"text": "↩ Back", "callback_data": f"bk:keep:{b['id']}"}]
    if b["status"] not in ("pending", "confirmed"):
        rows = []
    elif step == "move":
        rows = day_buttons(i) + [back]
    elif step == "day":
        times = [{"text": f"{int(s[:2]) % 12 or 12} {'AM' if s < '12' else 'PM'}",
                  "callback_data": f"bk:at:{i}:{day.replace('-', '')}{s[:2]}"} for s in open_slots(day)]
        rows = [times[n:n + 3] for n in range(0, len(times), 3)] + [back]
    elif step == "ask":
        rows = [[{"text": "❌ Yes, cancel it", "callback_data": f"bk:cancel:{i}"}, {"text": "↩ Keep it", "callback_data": f"bk:keep:{i}"}]]
    else:
        confirm = [{"text": "✅ Confirm Slot", "callback_data": f"bk:confirm:{i}"}] if b["status"] == "pending" else []
        rows = [confirm + [{"text": "🗓 Reschedule", "callback_data": f"bk:move:{i}"}], [{"text": "❌ Cancel", "callback_data": f"bk:ask:{i}"}]]
    return {"inline_keyboard": rows}


def drain_once(conn, send=send_channel):
    """Send every unsent alert of the last day. Returns how many messages went out."""
    since = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    channels = [(name, column) for name, column, on in
                (("telegram", "notified_at", telegram_on()), ("ntfy", "ntfy_at", ntfy_on())) if on]
    sent = 0
    for name, column in channels:
        rows = conn.execute(f"SELECT * FROM online_bookings WHERE {column} IS NULL AND created_at>=? "
                            "AND status IN ('pending','confirmed') ORDER BY id LIMIT 50", (since,)).fetchall()
        for row in rows:
            b = bookings.view(row)
            if name == "telegram":
                body = {"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": message(b), "parse_mode": "HTML",
                        "link_preview_options": {"is_disabled": True}, "reply_markup": buttons(b)}
            else:       # anyone who knows the topic can read ntfy, so no customer details
                body = {"topic": os.environ["NTFY_TOPIC"], "title": "New booking " + b["booking_code"],
                        "message": when(b), "priority": 5, "tags": ["car"]}
            try:
                send(name, body)
            except Exception as exc:
                # The URL holds the bot token: never store or log it.
                error = f"{name}: {type(exc).__name__} {exc}".replace(os.environ.get("TELEGRAM_BOT_TOKEN") or "\0", "***")[:300]
                log.warning("booking alert failed: %s", error)
                with db.write(conn):
                    conn.execute("UPDATE online_bookings SET notify_attempts=notify_attempts+1, notify_error=? WHERE id=?",
                                 (error, b["id"]))
                continue
            with db.write(conn):
                conn.execute(f"UPDATE online_bookings SET {column}=?, notify_error=NULL WHERE id=?", (db.now_iso(), b["id"]))
            sent += 1
    return sent


def tell_owner(booking, kind):
    if telegram_on():
        telegram("sendMessage", {"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text":
                 f"⚠️ {booking['booking_code']} was {kind}, but the customer could not be messaged.\n"
                 f"Please call or text {booking['customer_name']}: {booking['customer_phone']}"})


def loop(data_dir):
    if not (telegram_on() or ntfy_on() or os.environ.get("META_PAGE_ACCESS_TOKEN") or os.environ.get("SEMAPHORE_API_KEY")):
        log.info("booking alerts off (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set)")
        return
    conn = db.connect(os.path.join(data_dir, "aas.sqlite3"))
    while True:
        wake.clear()
        try:
            drain_once(conn)
            customer_notice.drain_once(conn, tell_owner=tell_owner)
        except Exception:
            log.exception("booking alert loop")
            time.sleep(1)
        wake.wait(RETRY_SECONDS)
