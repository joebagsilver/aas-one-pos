"""HTTP routes for online bookings (/api/v1). Rules live in bookings.py, alerts in notify.py."""
import hmac
import json
import logging
import os
import re

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from . import bookings, db, notify, password_auth
from .auth import Denied
from .bookings import Refused
from .service import AppError

log = logging.getLogger("aas.bookings")
MAX_BODY = 20_000
STAFF = ("owner", "cfo", "cashier")


def reply(status, body):
    return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})


def secret_ok(request, header, variable):
    expected = os.environ.get(variable, "")
    if len(expected) < 32:
        raise Refused(503, "Online booking is not configured on the server.")
    if not hmac.compare_digest(request.headers.get(header, "").encode(), expected.encode()):
        raise Refused(401, "Not allowed.")


def staff(conn, request, roles=STAFF):
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer":
        raise Refused(401, "Sign in to the POS.")
    try:
        row = password_auth.session(conn, token, roles)
    except Denied as exc:
        raise Refused(401, str(exc))
    return {"role": row["role"], "name": row["name"]}


async def read_json(request):
    raw = await request.body()
    if len(raw) > MAX_BODY:
        raise Refused(413, "Request is too large.")
    try:
        body = json.loads(raw)
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise Refused(422, "Invalid request.")
    return body


async def run(work, *args):
    """Run blocking work off the event loop and turn refusals into JSON replies."""
    try:
        return await run_in_threadpool(work, *args)
    except Refused as exc:
        return reply(exc.status, {"ok": False, "error": str(exc), **exc.extra})
    except AppError as exc:
        return reply(503, {"ok": False, "error": str(exc)})
    except Exception:       # never leak internals
        log.exception("booking request failed")
        return reply(500, {"ok": False, "error": "Server error. Try again."})


def router(get_conn):
    api = APIRouter(prefix="/api/v1")

    async def with_body(request, check, work):
        """Check who is calling before reading what they sent."""
        try:
            check()
            body = await read_json(request)
        except Refused as exc:
            return reply(exc.status, {"ok": False, "error": str(exc)})
        return await run(work, body)

    website = lambda request: secret_ok(request, "x-webhook-secret", "BOOKING_WEBHOOK_SECRET")

    @api.post("/online-bookings")
    async def create(request: Request):
        def work(body):
            with db.write(get_conn()) as tx:
                booking, duplicate = bookings.create(tx, body)
            if not duplicate:
                notify.wake.set()       # the alert thread sends it now
            public = {k: booking[k] for k in ("booking_code", "status", "customer_name", "customer_phone", "vehicle_type",
                                              "vehicle_model", "plate_number", "service_name", "estimated_price", "price_kind",
                                              "scheduled_date", "scheduled_time")}
            return reply(200 if duplicate else 201, {"ok": True, "duplicate": duplicate, "booking": public})
        return await with_body(request, lambda: website(request), work)

    @api.get("/online-bookings")
    async def listing(request: Request, day_from: str = "", day_to: str = "", status: str = ""):
        def work():
            conn = get_conn()
            staff(conn, request)
            return reply(200, {"ok": True, **bookings.listing(conn, day_from, day_to, status)})
        return await run(work)

    @api.patch("/online-bookings/{booking_id}")
    async def update(request: Request, booking_id: int):
        def work(body):
            with db.write(get_conn()) as tx:
                actor = staff(tx, request)
                if "scheduled_date" in body or "scheduled_time" in body:
                    booking = bookings.reschedule(tx, booking_id, body.get("scheduled_date"), body.get("scheduled_time"), actor)
                else:
                    booking = bookings.set_status(tx, booking_id, body.get("status"), body.get("ticket_id"), actor)
            notify.wake.set()           # tells the customer now
            return reply(200, {"ok": True, "booking": booking})
        return await with_body(request, lambda: staff(get_conn(), request), work)

    @api.put("/booking-settings")
    async def save_settings(request: Request):
        def work(body):
            with db.write(get_conn()) as tx:
                saved = bookings.save_settings(tx, body, staff(tx, request, ("owner", "cfo")))
            return reply(200, {"ok": True, "settings": saved})
        return await with_body(request, lambda: staff(get_conn(), request, ("owner", "cfo")), work)

    @api.get("/booking-slots")
    async def slots(request: Request, date: str = ""):
        def work():
            website(request)
            day = bookings.bookable_day(date)
            rows, conf, _ = bookings.day_slots(get_conn(), day)
            return reply(200, {"ok": True, "date": day, "accepting": conf["accepting"], "slots": rows})
        return await run(work)

    @api.get("/messenger-threads/{psid}")
    async def read_thread(request: Request, psid: str):
        def work():
            website(request)
            return reply(200, {"ok": True, "thread": bookings.thread_view(get_conn(), psid)})
        return await run(work)

    @api.put("/messenger-threads/{psid}")
    async def write_thread(request: Request, psid: str):
        def work(body):
            with db.write(get_conn()) as tx:
                return reply(200, {"ok": True, **bookings.save_thread(tx, psid, body)})
        return await with_body(request, lambda: website(request), work)

    @api.post("/telegram/webhook")
    async def telegram_tap(request: Request):
        def work(update):
            tap = update.get("callback_query")
            sent = tap.get("message") if isinstance(tap, dict) else None
            chat = sent.get("chat") if isinstance(sent, dict) else None
            chat_id = str(chat.get("id")) if isinstance(chat, dict) else ""
            m = re.fullmatch(r"bk:(confirm|ask|cancel|keep|move|day|at):([0-9]{1,12})(?::([0-9]{8}|[0-9]{10}))?", str(tap.get("data") or "")) if chat_id else None
            if not m or chat_id != os.environ.get("TELEGRAM_CHAT_ID"):
                return reply(200, {"ok": True})        # not ours: acknowledge so Telegram stops resending
            action, booking_id, picked = m.group(1), int(m.group(2)), m.group(3) or ""
            if len(picked) != {"day": 8, "at": 10}.get(action, 0):
                return reply(200, {"ok": True})
            day = f"{picked[:4]}-{picked[4:6]}-{picked[6:8]}"
            note, conn = "", get_conn()
            try:
                if action in ("confirm", "cancel", "at"):
                    actor = {"role": "owner", "name": "Telegram"}
                    with db.write(conn) as tx:
                        if action == "at":
                            booking = bookings.reschedule(tx, booking_id, day, picked[8:] + ":00", actor)
                        else:
                            booking = bookings.set_status(tx, booking_id, "confirmed" if action == "confirm" else "cancelled",
                                                          None, actor)
                    notify.wake.set()
                    note = {"confirm": "Slot confirmed.", "cancel": "Booking cancelled.", "at": "Booking moved."}[action]
                    told = booking.get("notice")
                    note += (" Telling the customer now." if told and told["status"] in ("queued", "sent")
                             else " Please call or text the customer.")
                else:
                    booking = bookings.view(bookings.find(conn, booking_id))
            except Refused as exc:
                note = str(exc)
                row = conn.execute("SELECT * FROM online_bookings WHERE id=?", (booking_id,)).fetchone()
                booking = bookings.view(row) if row else None
            try:
                notify.telegram("answerCallbackQuery", {"callback_query_id": tap.get("id"), "text": note})
                if booking:
                    label = {"confirmed": "✅ CONFIRMED", "cancelled": "❌ CANCELLED", "in_bay": "🧽 IN BAY",
                             "completed": "🏁 COMPLETED"}.get(booking["status"], "")
                    notify.telegram("editMessageText", {
                        "chat_id": chat_id, "message_id": sent.get("message_id"), "parse_mode": "HTML",
                        "text": notify.message(booking) + (f"\n\n<b>{label}</b>" if label else ""),
                        "reply_markup": notify.buttons(booking, action, day)})
            except Exception as exc:       # the status is saved; only the chat message is stale
                log.warning("telegram reply failed: %s", type(exc).__name__)
            return reply(200, {"ok": True})
        return await with_body(request, lambda: secret_ok(request, "x-telegram-bot-api-secret-token", "TELEGRAM_WEBHOOK_SECRET"), work)

    return api
