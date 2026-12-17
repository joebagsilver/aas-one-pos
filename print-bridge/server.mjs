// AAS ONE POS — local thermal print bridge (macOS + Windows), http://localhost:4000. No npm packages.
//   GET  /health         → printer status (cached, answers instantly)
//   GET  /printers       → printers found + the one in use
//   POST /config         → {printer: '<id>'|'auto', paperMm, drawerMode}
//   POST /print-receipt  → {…receipt, key, reprint, openDrawer}  (same key twice = printed once unless reprint)
//   POST /test-print     → test slip (GET also works when typed in the address bar)
//   POST /open-drawer    → cash drawer kick
// Printer layout: escpos.mjs. Printer delivery per OS: transports.mjs.
import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import * as escpos from './escpos.mjs';
import * as tx from './transports.mjs';

export const VERSION = '2.1.0';
const PORT = Number(process.env.AAS_PRINT_PORT || 4000);
const HOME = process.env.AAS_BRIDGE_HOME || (tx.IS_WIN
  ? path.join(process.env.LOCALAPPDATA || os.homedir(), 'AASPrintBridge')
  : path.join(os.homedir(), '.aas-print-bridge'));
const CONFIG = path.join(HOME, 'config.json');
const PRINTED = path.join(HOME, 'printed.json');
// Sites allowed to print. The cashiers' POS is the Railway app; GitHub Pages and the desktop app also work.
// More can be added without code: "allowedOrigins": ["https://…"] in config.json.
const BUILT_IN = [/^https:\/\/aas-one-pos-v2-production\.up\.railway\.app$/, /^https:\/\/joebagsilver\.github\.io$/,
  /^app:\/\/pos$/, /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/];
const allowed = origin => BUILT_IN.some(re => re.test(origin)) ||
  (Array.isArray(config.allowedOrigins) && config.allowedOrigins.includes(origin));
const DEDUPE_MS = 30 * 60 * 1000;   // a receipt key printed in the last 30 minutes is not printed again without "reprint"

function readJson(f, d) { try { return JSON.parse(fs.readFileSync(f, 'utf8')); } catch { return d; } }
function writeJson(f, v) { try { fs.mkdirSync(path.dirname(f), { recursive: true }); fs.writeFileSync(f, JSON.stringify(v, null, 2)); } catch (e) { console.error('save', f, e.message); } }

const config = Object.assign({ printer: 'auto', paperMm: Number(process.env.AAS_PAPER_MM) || 58, drawerMode: process.env.AAS_DRAWER_MODE || 'all' }, readJson(CONFIG, {}));
const printed = new Map(Object.entries(readJson(PRINTED, {})));   // key → time printed (ms)
const inflight = new Map();                                       // key → Promise of the running job

const state = { printers: [], printer: null, lastError: '', lastPrintAt: null, checkedAt: 0 };

// Tests replace the OS layer with a fake printer.
let transport = tx;
export function _setTransport(t) { transport = t; state.checkedAt = 0; }

/* ---------- printer monitor: rediscovers every few seconds, so unplug / replug / re-pair recovers by itself ---------- */
let refreshing = null;
export function refresh() {
  if (refreshing) return refreshing;
  refreshing = transport.listPrinters().then(list => {
    const before = state.printer && state.printer.id + state.printer.online;
    state.printers = list;
    state.printer = transport.choose(list, config.printer);
    state.checkedAt = Date.now();
    const after = state.printer && state.printer.id + state.printer.online;
    if (before !== after) console.log(new Date().toISOString(), 'printer:', state.printer ? state.printer.label + ' — ' + state.printer.detail : 'none found');
  }).catch(e => { state.lastError = 'Printer scan failed: ' + e.message; })
    .finally(() => { refreshing = null; });
  return refreshing;
}

/* ---------- one job at a time; auto mode falls back from USB to Bluetooth ---------- */
let queue = Promise.resolve();
function deliver(data) {
  const job = queue.then(async () => {
    await refresh();
    const first = state.printer;
    try {
      await transport.send(first, data);
    } catch (e) {
      const bt = config.printer === 'auto' && first && first.type !== 'serial'
        ? state.printers.find(p => p.type === 'serial' && p.receipt) : null;
      if (!bt) throw e;
      console.error(e.message, '— trying', bt.label);
      await transport.send(bt, data);
      return bt;
    }
    return first;
  }).then(p => { state.lastError = ''; state.lastPrintAt = new Date().toISOString(); return p; },
    e => { state.lastError = e.message; throw e; });
  queue = job.catch(() => {});
  return job;
}

function remember(key) {
  printed.set(key, Date.now());
  const cutoff = Date.now() - 24 * 3600 * 1000;
  for (const [k, t] of printed) if (t < cutoff) printed.delete(k);
  writeJson(PRINTED, Object.fromEntries(printed));
}

// Idempotent receipt print: a retry, a double tap, or two tabs sending the same receipt print it once.
export async function printReceipt(r) {
  const key = r.key ? String(r.key).slice(0, 120) : '';
  if (key && !r.reprint) {
    if (inflight.has(key)) { const ok = await inflight.get(key); if (ok) return { ok: true, duplicate: true }; }
    const t = printed.get(key);
    if (t && Date.now() - t < DEDUPE_MS) return { ok: true, duplicate: true, printedAt: new Date(t).toISOString() };
  }
  const data = escpos.receipt(r, { paperMm: config.paperMm, drawer: !!r.openDrawer && config.drawerMode !== 'off', drawerMode: config.drawerMode });
  const p = deliver(data);
  if (key) inflight.set(key, p.then(() => true, () => false));
  try {
    const used = await p;
    if (key) remember(key);
    return { ok: true, via: used && used.label };
  } finally { if (key) inflight.delete(key); }
}

export function health() {
  const p = state.printer;
  return {
    ok: true, version: VERSION, platform: process.platform, paperMm: config.paperMm,
    connected: !!(p && p.online), selected: config.printer,
    printer: p ? { id: p.id, label: p.label, type: p.type, online: p.online, detail: p.detail } : null,
    via: p ? (p.type === 'serial' ? 'bluetooth' : 'usb') : null,
    lastError: state.lastError, lastPrintAt: state.lastPrintAt, checkedAt: new Date(state.checkedAt || Date.now()).toISOString()
  };
}

/* ---------- HTTP ---------- */
function reply(req, res, code, body) {
  const origin = req.headers.origin || '';
  const headers = { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' };
  if (allowed(origin)) {
    headers['Access-Control-Allow-Origin'] = origin;
    headers['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS';
    headers['Access-Control-Allow-Headers'] = 'Content-Type';
    headers['Access-Control-Allow-Private-Network'] = 'true';
    headers['Vary'] = 'Origin';
  }
  res.writeHead(code, headers);
  res.end(body === undefined ? '' : JSON.stringify(body));
}
function readBody(req) {
  return new Promise((resolve, reject) => {
    let b = '';
    req.on('data', c => { b += c; if (b.length > 400000) { reject(new Error('Too large')); req.destroy(); } });
    req.on('end', () => { try { resolve(b ? JSON.parse(b) : {}); } catch { reject(new Error('Invalid JSON')); } });
  });
}
const fail = (req, res) => e => reply(req, res, 500, { ok: false, error: e.message, health: health() });

export function handler(req, res) {
  const url = new URL(req.url, 'http://localhost');
  const origin = req.headers.origin;
  if (origin && !allowed(origin)) return reply(req, res, 403, { ok: false, error: 'Origin not allowed' });
  if (req.method === 'OPTIONS') return reply(req, res, 204);
  const route = req.method + ' ' + url.pathname;

  if (route === 'GET /health') {
    if (Date.now() - state.checkedAt > 4000) void refresh();
    return reply(req, res, 200, health());
  }
  if (route === 'GET /printers') {
    return refresh().then(() => reply(req, res, 200, { ok: true, selected: config.printer, active: state.printer && state.printer.id, printers: state.printers }));
  }
  if (route === 'POST /config') {
    return readBody(req).then(c => {
      if (typeof c.printer === 'string') config.printer = c.printer.slice(0, 300) || 'auto';
      if ([58, 80].includes(Number(c.paperMm))) config.paperMm = Number(c.paperMm);
      if (['all', 'pin2', 'pin5', 'dle', 'off'].includes(c.drawerMode)) config.drawerMode = c.drawerMode;
      writeJson(CONFIG, config);
      state.checkedAt = 0;
      return refresh().then(() => reply(req, res, 200, { ok: true, config, health: health() }));
    }, e => reply(req, res, 400, { ok: false, error: e.message }));
  }
  // GET only when typed in the address bar / curl (no cross-site page can trigger it with an <img>).
  const typed = !origin && (!req.headers['sec-fetch-site'] || req.headers['sec-fetch-site'] === 'none');
  if (route === 'POST /test-print' || (route === 'GET /test-print' && typed)) {
    return refresh().then(() => deliver(escpos.testSlip({ printer: state.printer && state.printer.label, via: health().via }, { paperMm: config.paperMm })))
      .then(p => reply(req, res, 200, { ok: true, printed: 'test', via: p && p.label }), fail(req, res));
  }
  if (route === 'POST /open-drawer') {
    if (config.drawerMode === 'off') return reply(req, res, 200, { ok: true, drawer: 'disabled' });
    return deliver(escpos.INIT + escpos.drawerKick(config.drawerMode))
      .then(() => reply(req, res, 200, { ok: true, drawer: 'opened', mode: config.drawerMode }), fail(req, res));
  }
  if (route === 'POST /print-report') {
    return readBody(req).then(doc => deliver(escpos.report(doc, { paperMm: config.paperMm }))
      .then(used => reply(req, res, 200, { ok: true, printed: 'report', via: used && used.label }), fail(req, res)),
      e => reply(req, res, 400, { ok: false, error: e.message }));
  }
  if (route === 'POST /print-receipt') {
    return readBody(req).then(r => printReceipt(r).then(out => reply(req, res, 200, out), fail(req, res)),
      e => reply(req, res, 400, { ok: false, error: e.message }));
  }
  reply(req, res, 404, { ok: false, error: 'Not found' });
}

export function start(port = PORT) {
  const server = http.createServer(handler);
  server.on('error', e => {
    // Another bridge already owns the port: exit cleanly so launchd / Task Scheduler do not restart-loop.
    if (e.code === 'EADDRINUSE') { console.error('Port ' + port + ' is already in use — another bridge is running.'); process.exit(0); }
    throw e;
  });
  server.listen(port, '127.0.0.1', () => console.log(new Date().toISOString(), `AAS print bridge ${VERSION} on http://localhost:${port} (${process.platform}, config ${CONFIG})`));
  void refresh();
  setInterval(() => { void refresh(); }, 5000).unref();
  return server;
}

const isMain = (() => { try { return fs.realpathSync(process.argv[1]) === fs.realpathSync(fileURLToPath(import.meta.url)); } catch { return false; } })();
if (isMain) start();
