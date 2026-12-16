/**
 * AAS POS · Off-site backup receiver (private Google Drive).
 *
 * A STANDALONE Apps Script project, separate from the POS / Sheets project. It only creates,
 * reads and deletes files inside its own Drive folder (scope drive.file), so it cannot see or
 * change any other file in the Drive, including the production Sheet.
 *
 * Setup (once, by the owner):
 * 1. script.google.com → New project → name it "AAS POS Backup Receiver".
 * 2. Paste this file as Code.gs. Project Settings → "Show appsscript.json" → paste appsscript.json.
 * 3. Project Settings → Script Properties → add BACKUP_SECRET (the value given to you).
 * 4. Run `setup` once from the editor and allow the access asked for. It creates the private folder.
 * 5. Deploy → New deployment → Web app → Execute as: Me, Who has access: Anyone → Deploy.
 *    Copy the /exec URL. Railway variables: BACKUP_RECEIVER_URL = that URL, BACKUP_SECRET = same value.
 *
 * Every request is signed with HMAC-SHA256 over its fields and a timestamp (±10 minutes),
 * so the URL alone is useless and a captured request cannot be replayed later.
 */
const FOLDER_NAME = 'AAS POS Backups (private, automatic)';
const MAX_SKEW_MS = 10 * 60 * 1000;
const NAME_RE = /^[A-Za-z0-9._-]{1,120}$/;

function setup() {
  const folder = backupFolder_();
  Logger.log('Backup folder ready: ' + folder.getName() + ' (' + folder.getId() + ')');
}

function doPost(e) {
  try {
    const body = JSON.parse(e.postData.contents);
    authorise_(body);
    const folder = backupFolder_();
    if (body.action === 'put') return reply_(put_(folder, body));
    if (body.action === 'get') return reply_(get_(folder, body.name));
    if (body.action === 'list') return reply_({ok: true, files: list_(folder)});
    if (body.action === 'delete') return reply_(remove_(folder, body.name));
    return reply_({ok: false, error: 'Unknown action.'});
  } catch (err) {
    return reply_({ok: false, error: String(err && err.message || err)});
  }
}

function authorise_(body) {
  const secret = PropertiesService.getScriptProperties().getProperty('BACKUP_SECRET');
  if (!secret || secret.length < 32) throw new Error('Receiver not configured.');
  const ts = Number(body.ts);
  if (!isFinite(ts) || Math.abs(Date.now() - ts) > MAX_SKEW_MS) throw new Error('Not allowed.');
  const message = [body.action, String(body.ts), body.name || '', body.sha256 || ''].join('\n');
  const expected = hex_(Utilities.computeHmacSha256Signature(message, secret));
  if (typeof body.sig !== 'string' || !equalText_(body.sig, expected)) throw new Error('Not allowed.');
  if (body.name !== undefined && !NAME_RE.test(body.name)) throw new Error('Bad file name.');
}

function put_(folder, body) {
  const bytes = Utilities.base64Decode(body.data);
  const sha = hex_(Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, bytes));
  if (sha !== body.sha256) throw new Error('Checksum mismatch on arrival.');
  const existing = folder.getFilesByName(body.name);
  if (existing.hasNext()) {
    const f = existing.next();
    const old = hex_(Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, f.getBlob().getBytes()));
    if (old !== sha) throw new Error('A different file with this name already exists.');
    return {ok: true, id: f.getId(), name: f.getName(), size: f.getSize(), sha256: old, existed: true};
  }
  const file = folder.createFile(Utilities.newBlob(bytes, 'application/octet-stream', body.name));
  return {ok: true, id: file.getId(), name: file.getName(), size: file.getSize(), sha256: sha, existed: false};
}

function get_(folder, name) {
  const files = folder.getFilesByName(name);
  if (!files.hasNext()) return {ok: false, error: 'Not found.'};
  const bytes = files.next().getBlob().getBytes();
  return {ok: true, name: name, size: bytes.length,
          sha256: hex_(Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, bytes)),
          data: Utilities.base64Encode(bytes)};
}

function list_(folder) {
  const out = [];
  const it = folder.getFiles();
  while (it.hasNext()) {
    const f = it.next();
    out.push({name: f.getName(), size: f.getSize(), created: f.getDateCreated().toISOString()});
  }
  return out.sort((a, b) => a.name < b.name ? -1 : 1);
}

function remove_(folder, name) {
  const files = folder.getFilesByName(name);
  let n = 0;
  while (files.hasNext()) { files.next().setTrashed(true); n++; }
  return {ok: true, trashed: n};
}

function backupFolder_() {
  const props = PropertiesService.getScriptProperties();
  const id = props.getProperty('FOLDER_ID');
  if (id) {
    try { const f = DriveApp.getFolderById(id); if (!f.isTrashed()) return f; } catch (err) {}
  }
  const folder = DriveApp.createFolder(FOLDER_NAME);   // private: owner only, never shared
  props.setProperty('FOLDER_ID', folder.getId());
  return folder;
}

function hex_(bytes) {
  return bytes.map(b => ((b + 256) % 256).toString(16).padStart(2, '0')).join('');
}

function equalText_(a, b) {
  if (a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

function reply_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}
