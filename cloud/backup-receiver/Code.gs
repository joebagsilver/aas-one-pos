/**
 * AAS POS · Off-site backup receiver (private Google Drive).
 *
 * A STANDALONE Apps Script project, separate from the POS / Sheets project. It only creates,
 * reads and deletes files inside its own Drive folder (scope drive.file, via the Drive API service), so it cannot see or
 * change any other file in the Drive, including the production Sheet.
 *
 * Setup (once):
 * 1. script.google.com → New project "AAS POS Backup Receiver"; Code.gs + appsscript.json from this folder.
 * 2. Run `setup` and allow the access asked for. It creates the private folder and opens a 30-minute
 *    pairing window.
 * 3. Deploy → New deployment → Web app → Execute as: Me, Who has access: Anyone → copy the /exec URL.
 * 4. `python -m aas.offsite pair <URL> <file>` within 30 minutes: the receiver creates its own secret and
 *    returns it once, to that first call only; it is saved to <file> and set on Railway as BACKUP_SECRET.
 *    No secret is ever typed into a web page. To re-pair, run `setup` again (it clears the old secret).
 *
 * Every request is signed with HMAC-SHA256 over its fields and a timestamp (±10 minutes),
 * so the URL alone is useless and a captured request cannot be replayed later.
 */
const FOLDER_NAME = 'AAS POS Backups (private, automatic)';
const MAX_SKEW_MS = 10 * 60 * 1000;
const NAME_RE = /^[A-Za-z0-9._-]{1,120}$/;

const PAIR_WINDOW_MS = 30 * 60 * 1000;

function setup() {
  const props = PropertiesService.getScriptProperties();
  props.deleteProperty('BACKUP_SECRET');
  props.setProperty('PAIR_OPEN_UNTIL', String(Date.now() + PAIR_WINDOW_MS));
  const folder = backupFolder_();
  Logger.log('Backup folder ready: ' + folder);
}

function doPost(e) {
  try {
    const body = JSON.parse(e.postData.contents);
    if (body.action === 'pair') return reply_(pair_());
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

function pair_() {
  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    const props = PropertiesService.getScriptProperties();
    const until = Number(props.getProperty('PAIR_OPEN_UNTIL') || 0);
    if (props.getProperty('BACKUP_SECRET') || Date.now() > until) throw new Error('Pairing closed.');
    const secret = (Utilities.getUuid() + Utilities.getUuid() + Utilities.getUuid()).replace(/-/g, '');
    props.setProperty('BACKUP_SECRET', secret);
    props.deleteProperty('PAIR_OPEN_UNTIL');
    return {ok: true, secret: secret};
  } finally {
    lock.releaseLock();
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

function find_(folderId, name) {
  const q = "name = '" + name + "' and '" + folderId + "' in parents and trashed = false";
  return (Drive.Files.list({q: q, fields: 'files(id,name,size,sha256Checksum,createdTime)'}).files || []);
}

function put_(folderId, body) {
  const bytes = Utilities.base64Decode(body.data);
  const sha = hex_(Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, bytes));
  if (sha !== body.sha256) throw new Error('Checksum mismatch on arrival.');
  const existing = find_(folderId, body.name);
  if (existing.length) {
    const f = existing[0];
    if (f.sha256Checksum !== sha) throw new Error('A different file with this name already exists.');
    return {ok: true, id: f.id, name: f.name, size: Number(f.size), sha256: f.sha256Checksum, existed: true};
  }
  const blob = Utilities.newBlob(bytes, 'application/octet-stream', body.name);
  const f = Drive.Files.create({name: body.name, parents: [folderId]}, blob,
                               {fields: 'id,name,size,sha256Checksum'});
  if (f.sha256Checksum !== sha) throw new Error('Drive stored a different checksum.');
  return {ok: true, id: f.id, name: f.name, size: Number(f.size), sha256: f.sha256Checksum, existed: false};
}

function get_(folderId, name) {
  const files = find_(folderId, name);
  if (!files.length) return {ok: false, error: 'Not found.'};
  const bytes = download_(files[0].id);
  return {ok: true, name: name, size: bytes.length,
          sha256: hex_(Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, bytes)),
          driveSha256: files[0].sha256Checksum, data: Utilities.base64Encode(bytes)};
}

function list_(folderId) {
  const out = [];
  let token;
  do {
    const r = Drive.Files.list({q: "'" + folderId + "' in parents and trashed = false", pageToken: token,
                                fields: 'nextPageToken,files(name,size,createdTime)'});
    (r.files || []).forEach(f => out.push({name: f.name, size: Number(f.size), created: f.createdTime}));
    token = r.nextPageToken;
  } while (token);
  return out.sort((a, b) => a.name < b.name ? -1 : 1);
}

function remove_(folderId, name) {
  const files = find_(folderId, name);
  files.forEach(f => Drive.Files.update({trashed: true}, f.id));
  return {ok: true, trashed: files.length};
}

// The Drive advanced service cannot return raw file bytes, so read them with the Drive API directly,
// using this script's own token (scope drive.file: only files this receiver created).
function download_(fileId) {
  const resp = UrlFetchApp.fetch('https://www.googleapis.com/drive/v3/files/' + encodeURIComponent(fileId) + '?alt=media',
                                 {headers: {Authorization: 'Bearer ' + ScriptApp.getOAuthToken()}, muteHttpExceptions: true});
  if (resp.getResponseCode() !== 200) throw new Error('Download failed: HTTP ' + resp.getResponseCode());
  return resp.getContent();
}

function backupFolder_() {
  const props = PropertiesService.getScriptProperties();
  const id = props.getProperty('FOLDER_ID');
  if (id) {
    try { if (!Drive.Files.get(id, {fields: 'trashed'}).trashed) return id; } catch (err) {}
  }
  const folder = Drive.Files.create({name: FOLDER_NAME, mimeType: 'application/vnd.google-apps.folder'}, null,
                                    {fields: 'id'});   // private: owner only, never shared
  props.setProperty('FOLDER_ID', folder.id);
  return folder.id;
}

function selfTest() {
  const id = backupFolder_();
  const bytes = [0, 1, 2, 250, 255, 128, 127];
  const f = Drive.Files.create({name: 'selftest.bin', parents: [id]},
                               Utilities.newBlob(bytes, 'application/octet-stream', 'selftest.bin'),
                               {fields: 'id,sha256Checksum'});
  const back = download_(f.id);
  const want = hex_(Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, bytes));
  const got = hex_(Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, back));
  Drive.Files.update({trashed: true}, f.id);
  Logger.log('SELFTEST ' + (want === got && f.sha256Checksum === want ? 'PASS' : 'FAIL ' + got + ' ' + f.sha256Checksum));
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
