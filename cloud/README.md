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

## Verified backup (maintenance window)

`scripts/verified_sqlite_backup.py` takes an online-safe snapshot with SQLite's backup API, never a raw file copy.
In the Railway shell, after the owner confirms nobody is using the POS:

```bash
python scripts/verified_sqlite_backup.py backup /data/aas.sqlite3 /data/verify/aas-$(date -u +%Y%m%d-%H%MZ).sqlite3
python scripts/verified_sqlite_backup.py verify  <backup>.sqlite3 <backup>.sqlite3.manifest.json      # exact file SHA-256
python scripts/verified_sqlite_backup.py restore-test <backup>.sqlite3 /tmp/throwaway.sqlite3 <backup>.sqlite3.manifest.json
```

`backup` writes a manifest (integrity check, row count per table, SHA-256) and refuses to overwrite. `verify`
fails on any changed byte. `restore-test` restores into a new file and requires the same integrity, counts and
content checksum; the file checksum may differ only when the restoring SQLite version differs (header bytes
96–99). Copy only the `.sqlite3` and `.manifest.json` files off the server; they contain password hashes, so
keep them in a private location. Staging run: `BACKUP_VERIFICATION.md`.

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
