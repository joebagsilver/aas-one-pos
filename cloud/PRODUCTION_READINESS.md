# aas-one-pos-v2 — production readiness (2026-12-16)

Branch `feature/aas-offsite-backup-20261216`, built on what staging runs (`feature/aas-standalone-20261216` @ `3247165`).
Nothing here is merged, deployed, or pointed at by the cashier.

## Verified facts

| Area | Fact |
|---|---|
| Staging DB | `/data/aas.sqlite3` on volume `aas-v2-data` (own disk). Backup + isolated restore verified (`BACKUP_VERIFICATION.md`). |
| Nightly backup | Already in the deployed code: 02:00 Asia/Manila, online backup API, `integrity_check`, gzip, 14 daily + 8 Sunday copies on the volume. Has not fired yet (service deployed 13:57 UTC). |
| Off-site | Not in the deployed code. Added on this branch (below). |
| Sheets copy | Off: `SHEETS_RECEIVER_URL` / `SHEETS_SECRET` not set. No Sheet ID is configured in Railway; the target is whatever Sheet the receiver Apps Script is bound to. |
| 12 queued rows | Events, voids and proofs are all 0, so the 12 rows are the 4 menu versions + 8 menu changes. |
| Tests | 41 pass (31 existing + 6 off-site + 4 backup utility). |
| Railway variables on v2 | `AAS_DATA_DIR`, `AAS_SETUP_CODE`, `AAS_WORKERS`, `TZ` only. |

## Phase 1 — off-site backups: PASS on staging (2026-12-17)

- `backup-receiver/Code.gs` + `appsscript.json`: a standalone Apps Script in the owner's Google account. Scope
  `drive.file`: it can only touch files in its own private folder, never the production Sheet or other Drive files.
  Every request is HMAC-SHA256 signed with a timestamp (no replay); the URL alone is useless.
- `aas/offsite.py`: upload → download back → SHA-256 compare. Mirrors local retention in Drive.
- `aas/backup.py`: `run_and_copy` = nightly backup + off-site copy; failures go to `/health` `backup.offsiteError`,
  the local backup is always kept.
- `/health` `backup`: adds `offsiteEnabled`, `offsiteError`; `lastOffsite` lists each file and "verified".
- Manual run: `python -m aas.admin backup-now`. Manual upload from any machine: `python -m aas.offsite push FILE`.
- The verified backup utility now ships in the image (`/srv/scripts/verified_sqlite_backup.py`).

Status 2026-12-17 (verified):
- Receiver "AAS POS Backup Receiver" deployed (v2) as a web app; private folder created by `setup`.
  Paired from the owner's Mac: secret stored only in `~/.aas-backup/backup_secret` (mode 600) and in Railway.
- Railway `aas-one-pos-staging` / `aas-one-pos-v2`: `BACKUP_RECEIVER_URL`, `BACKUP_SECRET` set (stdin, never printed).
- Branch `feature/aas-standalone-20261216` fast-forwarded to this work and redeployed (SUCCESS);
  `/health` shows `offsiteEnabled: true`, menuVersion 4, 12 rows still queued (data unchanged).
- `/data/verify/` deleted (4 named files + empty folder). Temporary SSH key removed from Railway and the Mac.
- `backup-now`: local backup OK (7,387 bytes gz). Upload to Drive OK, checksum verified on arrival by the
  receiver and by Drive's own SHA-256. 2026-12-16 staging backup also uploaded (sha `af080d53…0094`).
- Owner approved the Drive API permission (2026-12-17 01:1x Manila). Receiver re-paired after `setup` was re-run;
  Railway `BACKUP_SECRET` updated and confirmed equal to the Mac copy (compared, never printed).
- Round-trip PASS: 2026-12-16 staging backup downloaded back from Drive, sha `af080d53…0094` matches; manifest too.
- Server PASS: `backup-now` 17:16Z → `/health` `lastOffsite` "aas-2026-12-17.sqlite3.gz … verified,
  sales-2026-12-16.csv … verified", `offsiteError` empty. Nightly run: 02:00 Manila, automatic.
- Temporary SSH keys removed. Never run `setup` again unless re-pairing on purpose (it resets the secret).

## Phase 2 — Sheets copy: STOP, safety finding

The receiver (`apps-script-receiver.gs`) is designed to be added to the **existing production Apps Script project**,
and `mirrorRows` writes to that project's own Sheet. The 12 queued rows are **menu** rows: mirroring them writes
staging menus to the production `Menu` tab and moves the `MenuVersion` named range, which would change the menu
the live cashier loads.

Safe path (needs owner GO):
1. File → Make a copy of the production Sheet (with its Apps Script) → "AAS POS — STAGING".
2. Add `apps-script-receiver.gs` to the copy only, deploy it, set `MIRROR_SECRET` there.
3. Set `SHEETS_RECEIVER_URL` / `SHEETS_SECRET` on `aas-one-pos-v2` to the copy's deployment.
4. Watch `/health` `sheetMirror.waiting` go 12 → 0 with `lastError: null`; check the copy's tabs.

Automated coverage already passing: sale posting and idempotent retry (offline queue resend), concurrent devices,
price approvals, washer split, F&B stock, voids, finance and manager summaries, roles and passwords, backup and
restore, Sheets row shapes. Not automatable here: 58 mm printing and the drawer kick (local Electron + printer),
GCash proof upload with a real image. These are on the owner checklist.

## Phase 3 — owner test-day checklist (shop PC, ~10 min, staging only)

1. Open `https://aas-one-pos-v2-production.up.railway.app/pos/`, sign in as cashier.
2. Cash sale: Sedan + Daily Clean → pay cash → receipt prints on 58 mm, text fits, drawer opens.
3. GCash sale with a photo proof → saved, no error.
4. Void the cash sale as Owner → shows as voided.
5. Turn Wi-Fi off, make one sale, turn Wi-Fi on → it posts once (no duplicate).
6. Owner dashboard → today's totals = the sales you made.
7. `/health` → `ok: true`, `sheetMirror.lastError: null`.
Write down anything wrong; nothing here touches the live POS.

## Phase 3 — after-closing cutover runbook (do not run without GO)

Pre-checks: live POS shows "0 waiting to sync"; staging `/health` ok, last backup + off-site verified tonight.

1. Freeze: stop selling on the old POS. Export the production Sheet tabs to CSV.
2. Backup staging (`python -m aas.admin backup-now`) and confirm `lastOffsite` verified.
3. Clear staging test data: only with a separate GO, by restoring a fresh database (fresh setup) — never by
   deleting rows by hand. Keep the test database file as `/data/pre-cutover-test.sqlite3`.
4. Import: `python -m aas.admin import-sheet /data/import` then `python -m aas.admin totals`; totals must equal
   the Sheet per day. Copy payment-proof images into `/data/proofs/`.
5. Point the Sheets copy at production only now (README "Staging on Railway" step for the receiver).
6. Code: PR `feature/aas-offsite-backup-20261216` → `feature/aas-standalone-20261216` → `main`, reviewed, then
   `git switch main && git merge --no-ff <branch> && git push` (only with GO).
7. Staff use `https://aas-one-pos-v2-production.up.railway.app/pos/` on the cashier PC. Test sale, print, drawer.

Rollback (one step): staff close the web POS and open the old POS app, which still points to Apps Script — it is
never modified. Sales taken on v2 in the meantime are listed by `python -m aas.admin totals` and re-entered or
mirrored; Event IDs are kept so nothing is counted twice.

Open questions for the owner: does the cashier keep the Electron app (needs a new build with `BACKEND` changed)
or move to the web POS (no app change, rollback is instant)? This runbook assumes the web POS.
