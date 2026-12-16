# Staging backup verification — 2026-12-16

Scope: backup verification only. No change to FONZ ERP, `main`, the cashier's backend URL, or existing sales.

## Verdict

| Step | Result | Evidence |
|---|---|---|
| 1. Utility inspected and tested | **PASS (local)** | `tests/test_verified_sqlite_backup.py`: 3 passed; full suite 21 passed |
| 2. Staging DB and volume identified | **PARTIAL** | See "Staging target". File presence on the volume not yet seen |
| 3. Maintenance procedure | **PREPARED, NOT RUN** | Below. Waiting for the owner to confirm a window |
| 4–5. Online backup + integrity/counts/SHA-256 | **NOT RUN on staging** | Blocked: no SSH access to the container |
| 6–7. Private Google Drive copy, download, verify | **NOT RUN** | Blocked: no authenticated Drive transfer set up |
| 8. Isolated restore + compare | **PASS (local) / NOT RUN on staging** | Local only |
| **Overall** | **FAIL — not yet verified on staging** | No staging backup exists that has been checked |

## Local test evidence

Utility: `cloud/scripts/verified_sqlite_backup.py` (commit 70eb5cd). Python 3.12, SQLite 3.49.1, real schema
from `aas/db.py` (11 tables, `journal_mode=wal`).

- Backup taken while a second connection committed continuously (7,145 writes during the run):
  exit 0, `integrity_check = ok`, `settings` = 7,056 rows (300–500 seed + rows committed before the snapshot), all other tables 0.
  SHA-256 `9b937ce90281950d0ae12f3d8e4169ee08178d21f43345de5f98015783344cf1`.
- `verify` of the backup and of a lone copy of the `.sqlite3` file (a download stand-in): manifest match.
- `restore-test` into a new throwaway file: counts and SHA-256 identical to the manifest.
- One flipped byte: `RuntimeError: Manifest mismatch`. Existing backup or restore target: refused.
- Live test DB after the backup: `integrity_check = ok`, still writable.

Observations (no blocker):
- The source is in WAL mode, so the backup file carries the WAL flag and opening it creates empty `-wal`/`-shm`
  files beside it. Only the `.sqlite3` file needs to travel; the checksum is unchanged.
- `with sqlite3.connect(...)` does not close connections in Python; harmless for a one-shot CLI.
- The utility does not pause writes itself; it relies on the procedure below.

## Staging target

Railway project `aas-one-pos-staging`, environment `production`:

| Service | Source | Volume | Mount | Used (Railway) | Health |
|---|---|---|---|---|---|
| `aas-one-pos-v2` | this repo, branch `feature/aas-standalone-20261216` @ `3247165` | `aas-v2-data` | `/data` | **0 MB** / 1000 MB | menuVersion 4, 12 rows waiting in Sheets outbox, no backup yet |
| `aas-pos-api` | CLI upload (no repo link), 2026-12-10 | `aas-pos-api-volume` | `/data` | 101 MB / 5000 MB | events 0, own nightly backup + offsite reported ok |

`aas-one-pos-v2` runs this repo's code (its `/health` matches `aas/main.py`), with `AAS_DATA_DIR=/data`, so the
database is `/data/aas.sqlite3` on volume `aas-v2-data`. Railway reports 0 MB used on that volume while the
service holds data. That may be a metrics lag, or the database may not be on the volume. **Until the file is
seen under `/data` inside the container, persistence is unconfirmed.**

The cashier's POS still points to Google Apps Script (`BACKEND` in `app/aas-shell.js`), not Railway.

## Maintenance-window procedure (not run)

The app has no maintenance/read-only mode. Writes are paused operationally:

1. Owner confirms the window and that nobody is using the `aas-one-pos-v2` web POS or Owner/CFO dashboards.
2. Record `/health` (`menuVersion`, `sheetMirror.waiting`). Wait 5 minutes; record again. Proceed only if unchanged.
3. Inside the container (`railway ssh --service aas-one-pos-v2`):
   ```sh
   ls -la /data && df -h /data          # confirm the DB is on the volume
   python /srv/scripts/verified_sqlite_backup.py backup /data/aas.sqlite3 /data/verify/aas-YYYYMMDD-HHMM.sqlite3
   ```
   (The deployed image copies only `cloud/aas`; the script is pasted in or run with `python -` until it ships.)
   The SQLite backup API takes a consistent snapshot even if a stray write arrives.
4. Record `/health` again; it must match step 2.
5. Transfer `.sqlite3` + `.manifest.json` to a private Drive folder (owner-only sharing) over an authenticated
   client; no public links.
6. Download to a new empty local folder; `verify` against the manifest; compare SHA-256.
7. `restore-test` into a throwaway path outside the repo; compare counts and SHA-256; delete the throwaway.
8. Owner reopens. Nothing is restored into staging.

Abort and report on any non-`ok` integrity check, count difference or checksum difference.

## Remaining blockers

1. **SSH to Railway**: `~/.ssh/id_ed25519` (registered with Railway as `FONZ-ERP-MacBook`) is passphrase-protected
   and not loaded in the SSH agent, so `railway ssh` fails with `no_ssh_key`. Owner runs
   `ssh-add --apple-use-keychain ~/.ssh/id_ed25519` in their own terminal.
2. **Google Drive transfer**: no authenticated client on this Mac (no rclone, no Drive connector). Owner chooses
   one (e.g. rclone with their own OAuth sign-in to a private folder).
3. **Maintenance window**: owner confirmation required.
4. **Volume persistence**: confirm `/data/aas.sqlite3` exists on `aas-v2-data` (0 MB reported).
5. Confirm `aas-one-pos-v2` (not `aas-pos-api`) is the database to protect.
