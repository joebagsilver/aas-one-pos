# AAS ONE POS server (Railway)

Replaces the Google Apps Script backend. Same actions, same request and reply shapes, so the POS
only changes its server URL. Data lives in one SQLite file on a Railway volume; Google Sheets becomes
a copy filled in the background. Plan: "AAS ONE POS — Railway Migration Blueprint (Phase 0 Audit)".

| File | What |
|---|---|
| `aas/rules.py` | Price, menu, payment, F&B and washer-split checks. `money`, `validateMenu`, `validOrder` are line-for-line ports of the shared block in `app/index.html`; the rest are ports of `Code.gs`. |
| `aas/auth.py` | Owner PIN (5 tries, then 15 min lock), paired devices, staff keys, HMAC approvals. Same hash formats as `Code.gs`. |
| `aas/service.py` | All 20 actions (`checkReceipts` dropped: the POS no longer calls it). |
| `aas/mirror.py` + `apps-script-receiver.gs` | Sheets copy (option A). Off until `SHEETS_RECEIVER_URL` and `SHEETS_SECRET` are set. |
| `aas/backup.py` | 02:00 Manila backup, integrity check, gzip, 14 daily + 8 weekly, daily sales CSV. |
| `aas/admin.py` | One-time commands (set PIN, import menu or Sheet CSVs, totals, backup now). |

## Run the tests
```bash
cd cloud && pip install -r requirements.txt pytest httpx && python -m pytest -q tests
```
The tests cover idempotency (same batch 3×, changed data rejected), prices and approvals, cash balance,
F&B totals and stock, washer splits and Owner approval, PIN lockout, proofs (type, signed link), voids,
reports, two devices syncing at once, the Sheets copy, backup and restore, and run the POS's own
JavaScript checks side by side with the Python port.

## Staging on Railway
1. New project → Deploy from GitHub repo → this repo, **Root directory `cloud`** (uses `Dockerfile`).
2. Add a **Volume** mounted at `/data`. Keep **1 replica**.
3. Variables: `PUBLIC_URL=https://<service>.up.railway.app` (used in proof links).
   Optional: `CORS_ORIGINS` (default `app://pos,https://joebagsilver.github.io`).
4. Generate a domain. Check `https://<service>.up.railway.app/health`.
5. Railway shell:
   ```bash
   python -m aas.admin set-pin                    # new Owner PIN
   python -m aas.admin import-sheet /data/import  # CSV exports of the Sheet tabs, uploaded there
   python -m aas.admin totals                     # compare with the Sheet
   ```
6. POS (1.0.12 or later) accepts `https://<service>.up.railway.app/exec` as the server URL.

## Cutover (after closing, only with the owner's go-ahead)
Confirm "0 waiting to sync" → freeze Apps Script → final CSV export → `import-sheet` again (skips rows
already there) → `totals` matches the Sheet → set the POS built-in address (`BACKEND` in `app/aas-shell.js`)
→ sign in as Owner, pair the cashier Mac, issue cashier and CFO keys → test sale, print, drawer.
Rollback: point the POS back to the Apps Script URL; mirrored rows keep the same Event IDs.

## Still open
- Sheets copy method (A: Apps Script receiver, recommended and built here; B: service account).
- Off-site backup destination (backups currently stay on the volume).
- Payment-proof images already in Google Drive: copy into `/data/proofs/` during migration.

## Vehicle pricing

On the updated POS, enter or select the make and model to derive the pricing class.
For an unlisted model or alias, an Owner can add a mapping in the Owner Control
Center and publish the menu. Returning vehicles are reclassified from their model
instead of reusing an old manually selected class.

The two pricing setup buttons add Motorcycle Wash (₱150), Motorcycle Wax (₱50),
and Motorcycle Tire Black (₱50), and configure car Tire Black as a ₱100 add-on
outside Daily Wash. The Owner must save the menu before the new rates take effect.

Railway flags mismatched service-sale classes for review. Older menu versions
without an Owner catalog still accept unlisted models for existing clients and
queued receipts. Once an Owner publishes a menu with a catalog, unknown model
sales using that menu version are held for review. The catalog validates the
model selected by the cashier and cannot identify a vehicle from its plate alone.


## Password account upgrade (staged rollout)

This upgrade adds case-insensitive usernames, independently salted PBKDF2 password hashes, server-side
role checks, a five-failure lockout, expiring revocable sessions, and owner reauthentication for
sensitive actions. Cashier sessions are tied to the paired device (30 days); Owner/CFO sessions
expire after 12 hours and are held in browser memory. The Owner can create, reset, list and revoke
staff password accounts in Staff Access. Owner passwords are re-entered for protected actions;
legacy PIN/key auth remains intact until the explicit password-only cutover.

For the isolated new backend, import **only the approved current menu/staff configuration**.
The owner has declined historical sales migration: leave old Sheets and paid sale records untouched.
Resolve any unpaid/open orders and unsynced records before switch-over. Do not import historical
sales. Provision a fresh Owner account using the confidential shell prompt:

- `python -m aas.admin set-password Julesbagtas owner "Jules Bagtas"`
- `python -m aas.admin set-password Lykaoro cfo "Lyka Oro"`
- `python -m aas.admin set-password Cashier cashier "Cashier" ACTIVE_CASHIER_STAFF_ID`

Replace ACTIVE_CASHIER_STAFF_ID with the actual active cashier menu staff ID. Passwords are never
arguments or hard-coded; choose new private passwords at the prompt. Do not re-use passwords
previously shared in chat. The Owner can alternatively set staff accounts privately using the new
Staff Access form after sign-in. Fresh backend provisioning requires an authorized server operator.

The published GitHub Pages client must be configured to point to the verified NEW service
`/exec` (built-in BACKEND in `app/aas-shell.js`) and published together with the bumped service worker
only after staging validation. Do not change the existing cashier's URL or clear local queues prematurely.
Test each role in an isolated browser, including iOS Safari and Android Chrome, test cashier pairing,
offline queue and physical receipt printer, and confirm backups. Legacy app and server still work
until cutover. After successful role and cashier testing and owner approval, the operator can run
`python -m aas.admin enable-password-only` to disable old PIN/access key auth. This will invalidate
legacy access paths, so never run it before the three roles and queued transactions are verified.

## Standalone fresh Railway deployment (no Apps Script)

Deploy the repository root using the root Dockerfile. The web UI and API run at one HTTPS origin.
Attach an empty persistent volume at /data, set AAS_SETUP_CODE to a unique secret random value (at
least 32 characters), set TZ=Asia/Manila, use one replica and healthcheck /health. Do not set any
Google Apps Script mirror credentials. The root URL redirects to one-time /setup before activation.
The owner opens the private one-time setup URL (/setup#setup=SECRET) and enters three NEW account passwords; the setup secret stays in the URL fragment until read in-memory and is cleared from the address bar. No manual activation code field is shown;
this creates only the initial wash menu and named role accounts. Use the owner password to pair
the designated cashier device, review and publish prices, add actual active washer/staff records
and configure F&B/chemical items and opening stock before operational use. Unknown F&B and chemical
costs are deliberately left blank by excluding those items. No historical sales are imported.
The old app and database remain untouched as rollback. Existing outstanding records must be resolved
before switching the cashier to the new link. The backend runs daily local volume backups; independent
off-site backups still require configuration. The setup endpoint refuses reuse after activation.

## Online & Messenger bookings

Website and Facebook Messenger bookings arrive at `POST /api/v1/online-bookings`, are saved in `online_bookings`
and appear in the POS "Online & Messenger Bookings" tab. They are requests, not sales: nothing here writes to the
ledger, the live orders or the Sheets outbox. Prices are worked out on the server from the live menu. The nightly
backup covers the new tables because it copies the whole database.

| File | What |
|---|---|
| `aas/bookings.py` | Validation, slots and limits, 5-minute duplicate check, price, status changes, Messenger memory (30 days) |
| `aas/booking_api.py` | Routes under `/api/v1` |
| `aas/notify.py` | Telegram and optional ntfy alerts, sent right after saving and retried for a day |
| `aas/customer_notice.py` | Tells the customer when a booking is confirmed, moved or cancelled: Messenger, then SMS, else "call the customer" |
| `app/aas-bookings.js` | POS tab, 15-second check, chime, Convert to Job Order |

| Variable | What |
|---|---|
| `BOOKING_WEBHOOK_SECRET` | 32+ random characters, the same value on the website. Bookings are refused (503) until it is set. |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Owner alerts. Off until both are set. |
| `TELEGRAM_WEBHOOK_SECRET` | 32+ random letters/digits, given to Telegram `setWebhook` as `secret_token`, for the Confirm / Cancel buttons. |
| `META_PAGE_ACCESS_TOKEN` | Sends confirmations to Messenger customers (Facebook allows it within 24 hours of their last message). |
| `SEMAPHORE_API_KEY`, `SEMAPHORE_SENDER_NAME` | Sends confirmations by SMS (paid). The sender name is optional and must be approved by Semaphore. |
| `NTFY_TOPIC` | Optional second alert. Carries only the booking code and time, because ntfy topics are readable by anyone who knows the name. |

No limit on bookings per hour or per day by default (starts 8 AM to 5 PM). Owner/CFO can set a limit in the Bookings
tab; 0 means no limit. One phone number can hold 5 open bookings, to stop spam.
Rollback: redeploy the previous revision. The extra tables are ignored by older code.
