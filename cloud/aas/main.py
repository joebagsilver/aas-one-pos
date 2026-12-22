"""AAS ONE POS server for Railway. Same request names and shapes as the Apps Script /exec URL."""
import hmac
import json
import logging
import os
import threading
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response, RedirectResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from . import auth, backup, booking_api, db, mirror, notify, offsite, service, fresh, menu_update
from .service import AppError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
log = logging.getLogger("aas")
DATA_DIR = os.environ.get("AAS_DATA_DIR", "/data")
ORIGINS = {o.strip() for o in os.environ.get(
    "CORS_ORIGINS", "app://pos,https://joebagsilver.github.io").split(",") if o.strip()}
MAX_BODY = 4 * -(-service.PROOF_LIMIT // 3) + 1024
MAX_SMALL = 200000
WEB_DIR = os.environ.get("AAS_WEB_DIR", "")
FRESH_SETUP = os.environ.get("AAS_FRESH_SETUP")=="1" and bool(WEB_DIR)

_state = {}


def conn():
    if "conn" not in _state:
        c = db.connect(os.path.join(DATA_DIR, "aas.sqlite3"))
        db.init(c)
        if FRESH_SETUP and fresh.is_active(c):
            menu_update.apply_once(c)
        _state["conn"] = c
    return _state["conn"]


@asynccontextmanager
async def lifespan(_app):
    conn()
    if os.environ.get("AAS_WORKERS", "1") == "1":
        threading.Thread(target=mirror.loop, args=(DATA_DIR,), daemon=True, name="sheet-mirror").start()
        threading.Thread(target=backup.loop, args=(DATA_DIR,), daemon=True, name="nightly-backup").start()
        threading.Thread(target=notify.loop, args=(DATA_DIR,), daemon=True, name="booking-alerts").start()
    yield


app = FastAPI(title="AAS ONE POS", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


def cors(request: Request, response: Response) -> Response:
    origin = request.headers.get("origin")
    if origin and origin in ORIGINS:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"
    return response


def reply(request, body):
    return cors(request, JSONResponse(body, headers={"Cache-Control": "no-store"}))


@app.options("/{path:path}")
def preflight(request: Request, path: str):
    r = Response(status_code=204)
    r.headers["Access-Control-Allow-Methods"] = "GET, POST"
    r.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return cors(request, r)


@app.get("/")
@app.get("/exec")
def do_get(request: Request, action: str = ""):
    if action != "menu":
        if not action and request.url.path == "/":
            if FRESH_SETUP:
                return RedirectResponse("/pos/" if fresh.is_active(conn()) else "/setup")
            return PlainTextResponse("AAS ONE POS server")
        return reply(request, {"ok": False, "error": "Unknown action."})
    try:
        return reply(request, {"ok": True, "menu": service.public_menu(service.latest_menu(conn()))})
    except AppError as e:
        return reply(request, {"ok": False, "error": str(e)})


@app.post("/")
@app.post("/exec")
async def do_post(request: Request):
    raw = await request.body()
    return await run_in_threadpool(post_sync, request, raw)


def post_sync(request: Request, raw: bytes):
    started = time.monotonic()
    action = "?"
    try:
        if not raw or len(raw) > MAX_BODY:
            raise AppError("Invalid request size.")
        try:
            body = json.loads(raw)
        except ValueError:
            raise AppError("Invalid request.")
        action = body.get("action") if isinstance(body, dict) else "?"
        if len(raw) > MAX_SMALL and action != "attachPaymentProof":
            raise AppError("Invalid request size.")
        base_url = os.environ.get("PUBLIC_URL") or str(request.base_url)
        c = conn()
        error = None
        with db.write(c) as tx:
            try:
                result = service.handle(tx, body, data_dir=DATA_DIR, base_url=base_url)
            except (AppError, auth.Denied) as e:
                # Commit what ran (e.g. a wrong-PIN count), as Apps Script did, then report.
                error = str(e)
        if error is not None:
            raise AppError(error)
        return reply(request, {"ok": True, **result})
    except AppError as e:
        return reply(request, {"ok": False, "error": str(e)})
    except Exception:  # never leak internals to the POS
        log.exception("action %s failed", action)
        return reply(request, {"ok": False, "error": "Server error. Try again."})
    finally:
        log.info("%s %.0f ms", action, (time.monotonic() - started) * 1000)


@app.get("/proofs/{proof_id}")
def proof(proof_id: str, sig: str = ""):
    c = conn()
    row = c.execute("SELECT * FROM payment_proofs WHERE id=?", (proof_id,)).fetchone()
    expected = service.proof_url("", c, proof_id).split("sig=")[1]
    if not row or not hmac.compare_digest(expected, sig):
        return PlainTextResponse("Not found", status_code=404)
    return FileResponse(row["file_path"], media_type=row["mime"], headers={"Cache-Control": "private, max-age=3600"})


@app.get("/health")
def health():
    c = conn()
    out = c.execute("SELECT COUNT(*) n, MIN(enqueued_at) oldest FROM sheet_outbox WHERE sent_at IS NULL").fetchone()
    return {"ok": True, "menuVersion": service.latest_version(c),
            "sheetMirror": {"enabled": mirror.enabled(), "waiting": out["n"], "oldestWaiting": out["oldest"],
                            "lastError": db.get_setting(c, "mirror_last_error")},
            "backup": {"last": db.get_setting(c, "backup_last"), "lastBytes": db.get_setting(c, "backup_last_bytes"),
                       "lastError": db.get_setting(c, "backup_last_error"),
                       "lastOffsite": db.get_setting(c, "backup_last_offsite"),
                       "offsiteEnabled": offsite.enabled(),
                       "offsiteError": db.get_setting(c, "backup_offsite_error")}}


app.include_router(booking_api.router(conn))   # website / Messenger bookings

if FRESH_SETUP:
    @app.get("/setup", response_class=HTMLResponse)
    def setup_page():
        if fresh.is_active(conn()):
            return RedirectResponse("/pos/")
        return FileResponse(os.path.join(WEB_DIR,"setup.html"),headers={"Cache-Control":"no-store","Referrer-Policy":"no-referrer","X-Frame-Options":"DENY"})

    @app.post("/activate")
    async def activate(request: Request):
        raw=await request.body()
        if not raw or len(raw)>4096:
            return JSONResponse({"ok":False,"error":"Invalid request."},status_code=400)
        try:
            payload=json.loads(raw)
            if not isinstance(payload,dict): raise ValueError()
        except ValueError:
            return JSONResponse({"ok":False,"error":"Invalid request."},status_code=400)
        c=conn()
        with db.write(c) as tx:
            try:
                return JSONResponse(fresh.activate(tx,payload,WEB_DIR,os.environ.get("AAS_SETUP_CODE")),headers={"Cache-Control":"no-store"})
            except auth.Denied as exc:
                return JSONResponse({"ok":False,"error":str(exc)},status_code=400,headers={"Cache-Control":"no-store"})

    @app.middleware("http")
    async def security_headers(request, call_next):
        response=await call_next(request)
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["X-Frame-Options"]="DENY"
        response.headers["Referrer-Policy"]="no-referrer"
        return response

    app.mount("/pos",StaticFiles(directory=WEB_DIR,html=True),name="pos")
