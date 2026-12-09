'use strict';
/*
 * AAS ONE POS — Electron main process.
 *
 * Serves app/ from a fixed private origin (app://pos) so localStorage, the
 * offline queue, paired-device keys and local backups live in one stable
 * profile under %APPDATA%\AAS ONE POS and survive restarts and updates.
 */
const { app, BrowserWindow, Menu, ipcMain, protocol, net, shell, session, dialog } = require('electron');
const path = require('node:path');
const fs = require('node:fs');
const os = require('node:os');
const { pathToFileURL } = require('node:url');

const SCHEME = 'app';
const HOST = 'pos';
const ORIGIN = `${SCHEME}://${HOST}`;
const APP_DIR = path.join(__dirname, '..', 'app');
const SMOKE_DIR = process.env.AAS_SMOKE_TEST || '';

// Never change SCHEME/HOST after go-live: the origin is the key to saved data.
protocol.registerSchemesAsPrivileged([{
  scheme: SCHEME,
  privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true, stream: true }
}]);

app.setName('AAS ONE POS');
if (SMOKE_DIR) app.setPath('userData', path.join(SMOKE_DIR, 'userdata'));

if (!SMOKE_DIR && !app.requestSingleInstanceLock()) {
  // A second copy would share the same storage; focus the first one instead.
  app.quit();
}

/* ---------------- settings ---------------- */

const DEFAULTS = { deviceName: '', silent: true, windowMode: 'fullscreen', launchAtLogin: false, devTools: false };
let settingsFile;
let settings = { ...DEFAULTS };

function loadSettings() {
  settingsFile = path.join(app.getPath('userData'), 'aas-device-settings.json');
  try { settings = { ...DEFAULTS, ...JSON.parse(fs.readFileSync(settingsFile, 'utf8')) }; } catch { settings = { ...DEFAULTS }; }
}

function saveSettings(next) {
  const clean = {
    deviceName: typeof next.deviceName === 'string' ? next.deviceName.slice(0, 256) : settings.deviceName,
    silent: Boolean(next.silent),
    windowMode: ['fullscreen', 'kiosk', 'window'].includes(next.windowMode) ? next.windowMode : settings.windowMode,
    launchAtLogin: Boolean(next.launchAtLogin),
    devTools: settings.devTools
  };
  settings = clean;
  const tmp = settingsFile + '.tmp';
  fs.writeFileSync(tmp, JSON.stringify(settings, null, 2));
  fs.renameSync(tmp, settingsFile);
  applyWindowMode();
  if (app.isPackaged && process.platform !== 'darwin') {
    app.setLoginItemSettings({ openAtLogin: settings.launchAtLogin });
  }
  return settings;
}

/* ---------------- window ---------------- */

let win = null;
const tempFiles = new Set();
const smoke = { console: [], loadErrors: [], notFound: [] };

function applyWindowMode() {
  if (!win) return;
  const mode = settings.windowMode;
  win.setKiosk(mode === 'kiosk');
  if (mode !== 'kiosk') win.setFullScreen(mode === 'fullscreen');
  if (mode === 'window' && !win.isMaximized()) win.maximize();
}

function isAppUrl(url) {
  try { return new URL(url).origin === ORIGIN; } catch { return false; }
}

function openExternalSafe(url) {
  try {
    const u = new URL(url);
    if (u.protocol === 'https:') void shell.openExternal(u.toString());
  } catch { /* ignore malformed */ }
}

function createWindow() {
  const mode = settings.windowMode;
  win = new BrowserWindow({
    width: 1366,
    height: 800,
    minWidth: 360,
    minHeight: 560,
    show: false,
    backgroundColor: '#090b0d',
    title: 'AAS ONE POS',
    icon: path.join(__dirname, '..', 'build', 'icon.png'),
    autoHideMenuBar: true,
    fullscreen: !SMOKE_DIR && mode === 'fullscreen',
    kiosk: !SMOKE_DIR && mode === 'kiosk',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: false,
      backgroundThrottling: false
    }
  });
  if (mode === 'window' && !SMOKE_DIR) win.maximize();

  const wc = win.webContents;
  wc.setWindowOpenHandler(({ url }) => { openExternalSafe(url); return { action: 'deny' }; });
  wc.on('will-navigate', (ev, url) => { if (!isAppUrl(url)) { ev.preventDefault(); openExternalSafe(url); } });
  wc.on('before-input-event', (ev, input) => {
    if (input.type !== 'keyDown') return;
    const mod = input.control || input.meta;
    const key = input.key.toLowerCase();
    if (mod && input.shift && key === 'p') { ev.preventDefault(); wc.send('aas:open-printer-settings'); }
    else if (key === 'f11' && !win.isKiosk()) { ev.preventDefault(); win.setFullScreen(!win.isFullScreen()); }
    else if (mod && input.shift && key === 'k') { ev.preventDefault(); win.setKiosk(!win.isKiosk()); }
    else if (mod && input.shift && key === 'i' && (!app.isPackaged || settings.devTools)) { ev.preventDefault(); wc.toggleDevTools(); }
  });

  wc.on('console-message', (event) => {
    const level = event.level ?? 'info';
    smoke.console.push({ level, message: event.message, line: event.lineNumber, source: event.sourceId });
  });
  wc.on('did-fail-load', (_e, code, desc, url) => smoke.loadErrors.push({ code, desc, url }));
  wc.on('render-process-gone', (_e, details) => {
    smoke.loadErrors.push({ gone: details.reason });
    if (!SMOKE_DIR && details.reason !== 'clean-exit') wc.reload();
  });

  win.once('ready-to-show', () => { if (!SMOKE_DIR) win.show(); });
  win.on('close', () => session.defaultSession.flushStorageData());
  win.on('closed', () => { win = null; });

  void win.loadURL(`${ORIGIN}/index.html`);
  if (SMOKE_DIR) wc.once('did-finish-load', () => setTimeout(runSmokeTest, 2500));
}

/* ---------------- app:// file server ---------------- */

const CSP = [
  "default-src 'self'",
  "script-src 'self' 'unsafe-inline'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob: https:",
  "font-src 'self' data:",
  "connect-src 'self' https: http://localhost:4000 http://127.0.0.1:4000",
  "object-src 'none'",
  "base-uri 'none'",
  "frame-src 'none'"
].join('; ');

function registerAppProtocol() {
  protocol.handle(SCHEME, async (request) => {
    const url = new URL(request.url);
    if (url.host !== HOST) return new Response('Not found', { status: 404 });
    let rel = decodeURIComponent(url.pathname);
    if (rel === '/' || rel === '') rel = '/index.html';
    const file = path.normalize(path.join(APP_DIR, rel));
    if (!file.startsWith(APP_DIR + path.sep) || !fs.existsSync(file) || !fs.statSync(file).isFile()) {
      smoke.notFound.push(rel);
      return new Response('Not found', { status: 404 });
    }
    const res = await net.fetch(pathToFileURL(file).toString());
    const headers = new Headers(res.headers);
    if (file.endsWith('.html')) {
      headers.set('Content-Security-Policy', CSP);
      headers.set('Content-Type', 'text/html; charset=utf-8');
    }
    headers.set('Cache-Control', 'no-cache');
    return new Response(res.body, { status: res.status, headers });
  });
}

/* ---------------- printing ---------------- */

const MICRONS_PER_MM = 1000;

function clampMm(v, lo, hi, dflt) {
  const n = Number(v);
  return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : dflt;
}

async function receiptPdf(wc, widthMm, heightMm) {
  return wc.printToPDF({
    printBackground: true,
    preferCSSPageSize: true,
    margins: { top: 0, bottom: 0, left: 0, right: 0 },
    pageSize: { width: widthMm / 25.4, height: heightMm / 25.4 }
  });
}

async function showPreview(parent, widthMm, heightMm) {
  const pdf = await receiptPdf(parent.webContents, widthMm, heightMm);
  const file = path.join(os.tmpdir(), `aas-receipt-preview-${Date.now()}.pdf`);
  fs.writeFileSync(file, pdf);
  tempFiles.add(file);
  const pw = new BrowserWindow({
    parent,
    width: 460,
    height: 760,
    title: `Receipt preview · ${widthMm}mm × ${heightMm}mm`,
    autoHideMenuBar: true,
    backgroundColor: '#525659',
    webPreferences: { plugins: true, contextIsolation: true, sandbox: true }
  });
  pw.setMenu(null);
  await pw.loadURL(pathToFileURL(file).toString());
  return { ok: true, file };
}

ipcMain.handle('aas:print', async (event, opts = {}) => {
  const parent = BrowserWindow.fromWebContents(event.sender);
  const widthMm = clampMm(opts.widthMm, 40, 80, 58);
  const heightMm = Math.round(clampMm(opts.heightMm, 40, 3000, 160));
  if (opts.mode === 'preview') return showPreview(parent, widthMm, heightMm);

  const printers = await event.sender.getPrintersAsync();
  const named = settings.deviceName && printers.find((p) => p.name === settings.deviceName);
  // Silent only when a printer is certainly there; otherwise show the dialog.
  const silent = settings.silent && printers.length > 0 && (!settings.deviceName || Boolean(named));
  const options = {
    silent,
    printBackground: true,
    color: false,
    copies: 1,
    margins: { marginType: 'none' },
    pageSize: { width: widthMm * MICRONS_PER_MM, height: heightMm * MICRONS_PER_MM }
  };
  if (named) options.deviceName = named.name;
  return new Promise((resolve) => {
    event.sender.print(options, (success, reason) => {
      resolve(success ? { ok: true, silent } : { ok: false, error: /cancel/i.test(String(reason)) ? 'cancelled' : String(reason || 'unknown error') });
    });
  });
});

ipcMain.handle('aas:printer-settings:get', async (event) => {
  const printers = await event.sender.getPrintersAsync();
  const def = printers.find((p) => p.isDefault);
  return {
    settings,
    platform: process.platform,
    defaultPrinter: def ? (def.displayName || def.name) : '',
    printers: printers.map((p) => ({ name: p.name, displayName: p.displayName, isDefault: Boolean(p.isDefault) }))
  };
});

ipcMain.handle('aas:printer-settings:save', (_event, next) => saveSettings(next || {}));

/* ---------------- prompt() support ---------------- */

const prompts = new Map(); // prompt webContents id -> { message, defaultValue, finish }

ipcMain.on('aas:prompt', (event, message, defaultValue) => {
  const parent = BrowserWindow.fromWebContents(event.sender);
  let settled = false;
  const pw = new BrowserWindow({
    parent,
    modal: true,
    width: 460,
    height: 230,
    resizable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    title: 'AAS ONE POS',
    backgroundColor: '#15171a',
    autoHideMenuBar: true,
    show: false,
    webPreferences: { preload: path.join(__dirname, 'prompt-preload.js'), contextIsolation: true, sandbox: true, nodeIntegration: false }
  });
  pw.setMenu(null);
  const id = pw.webContents.id;
  const finish = (value) => {
    if (settled) return;
    settled = true;
    prompts.delete(id);
    event.returnValue = value === null || value === undefined ? null : String(value);
    if (!pw.isDestroyed()) pw.close();
  };
  prompts.set(id, { message: String(message ?? ''), defaultValue: String(defaultValue ?? ''), finish });
  pw.on('closed', () => finish(null));
  pw.once('ready-to-show', () => pw.show());
  void pw.loadFile(path.join(__dirname, 'prompt.html'));
  if (SMOKE_DIR) {
    pw.webContents.once('did-finish-load', () => setTimeout(() => {
      void pw.webContents.executeJavaScript("document.getElementById('val').value+='|smoke-ok';document.getElementById('f').requestSubmit()");
    }, 400));
  }
});

ipcMain.handle('aas:prompt:init', (event) => {
  const p = prompts.get(event.sender.id);
  return p ? { message: p.message, defaultValue: p.defaultValue } : { message: '', defaultValue: '' };
});

ipcMain.on('aas:prompt:done', (event, value) => {
  const p = prompts.get(event.sender.id);
  if (p) p.finish(value);
});

/* ---------------- smoke test (npm run smoke) ---------------- */

async function runSmokeTest() {
  const wc = win.webContents;
  const out = SMOKE_DIR;
  const report = { ok: false };
  try {
    fs.writeFileSync(path.join(out, '01-home.png'), (await win.capturePage()).toPNG());
    report.page = await wc.executeJavaScript(`({
      title: document.title,
      origin: location.origin,
      desktopBridge: typeof window.aasDesktop === 'object',
      printPatched: !String(window.print).includes('[native code]'),
      promptPatched: !String(window.prompt).includes('[native code]'),
      manifest: !!document.querySelector('link[rel=manifest]'),
      dialogRoot: !!document.getElementById('dialog'),
      bodyTextSample: document.body.innerText.slice(0, 160)
    })`);
    report.storage = await wc.executeJavaScript(`(() => {
      const prev = localStorage.getItem('aas_smoke_persist');
      localStorage.setItem('aas_smoke_persist', new Date().toISOString());
      return { previousRunValue: prev, keys: Object.keys(localStorage) };
    })()`);
    report.promptRoundTrip = await wc.executeJavaScript(`prompt('Saturday report date (YYYY-MM-DD)', '2026-11-28')`);
    report.printers = (await wc.getPrintersAsync()).map((p) => p.name);

    // Render a sample receipt with the POS's own renderer (display only, nothing saved).
    report.receipt = await wc.executeJavaScript(`(() => {
      thermalReceipt({ id: 'smoke', receiptNo: 'AAS-TEST-0001', createdAt: new Date().toISOString(),
        ticketNo: 'T-0001', customerName: 'Sample Customer', plate: 'ABC 1234', cashier: 'Smoke Test',
        menuVersion: 'test', items: [ { name: 'AAS Signature · MPV/Crossover', amount: 650 },
        { name: 'Tire Black add-on', amount: 80 } ], total: 730, payment: 'GCash', reference: 'REF-123456' }, 'service');
      const h = window.aasShell.preparePage();
      return { heightMm: h, pageRule: document.getElementById('aas-page-size').textContent.slice(0, 40) };
    })()`);
    await new Promise((r) => setTimeout(r, 200));
    report.receipt.buttons = await wc.executeJavaScript(
      `[...document.querySelectorAll('#dialog .modal-actions button')].map(b => b.textContent.trim())`);
    await new Promise((r) => setTimeout(r, 300));
    fs.writeFileSync(path.join(out, '02-receipt-dialog.png'), (await win.capturePage()).toPNG());
    fs.writeFileSync(path.join(out, '03-receipt-58mm.pdf'), await receiptPdf(wc, 58, report.receipt.heightMm));
    // Service ticket / service order slip handed to the washers.
    report.serviceTicket = await wc.executeJavaScript(`(() => {
      showTicket({ ticketNo: 'AAS-T-SMOKE-001', createdAt: new Date().toISOString(), cashier: 'Smoke Test',
        draft: { customerName: 'Sample Customer', plate: 'ABC 1234', model: 'Toyota Hilux', type: '' },
        items: [ { name: 'AAS WASH · Pickup/SUV', amount: 350, kind: 'package' } ], amount: 350, status: 'OPEN' });
      return { heightMm: window.aasShell.preparePage() };
    })()`);
    await new Promise((r) => setTimeout(r, 200));
    fs.writeFileSync(path.join(out, '04-service-ticket-58mm.pdf'), await receiptPdf(wc, 58, report.serviceTicket.heightMm));
    await wc.executeJavaScript(`document.getElementById('dialog').innerHTML=''`);
  } catch (err) {
    report.exception = String(err && err.stack || err);
  }
  report.console = smoke.console;
  report.loadErrors = smoke.loadErrors;
  report.notFound = smoke.notFound;
  const bad = smoke.console.filter((m) => m.level === 'error' || m.level === 3);
  report.ok = !report.exception && bad.length === 0 && smoke.loadErrors.length === 0 && smoke.notFound.length === 0;
  fs.writeFileSync(path.join(out, 'smoke-report.json'), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report, null, 2));
  session.defaultSession.flushStorageData();
  setTimeout(() => app.exit(report.ok ? 0 : 1), 300);
}

/* ---------------- lifecycle ---------------- */

app.on('second-instance', () => {
  if (!win) return;
  if (win.isMinimized()) win.restore();
  win.show();
  win.focus();
});

app.whenReady().then(() => {
  loadSettings();
  if (SMOKE_DIR) fs.mkdirSync(SMOKE_DIR, { recursive: true });
  if (process.platform === 'darwin') {
    Menu.setApplicationMenu(Menu.buildFromTemplate([{ role: 'appMenu' }, { role: 'editMenu' }, { role: 'windowMenu' }]));
  } else {
    Menu.setApplicationMenu(null);
  }
  registerAppProtocol();
  createWindow();
  // Chromium writes localStorage lazily; flush often so a power cut loses little.
  setInterval(() => session.defaultSession.flushStorageData(), 10_000);
  app.on('activate', () => { if (!win) createWindow(); });
}).catch((err) => {
  dialog.showErrorBox('AAS ONE POS failed to start', String(err && err.stack || err));
  app.exit(1);
});

app.on('before-quit', () => {
  session.defaultSession.flushStorageData();
  for (const f of tempFiles) { try { fs.unlinkSync(f); } catch { /* already gone */ } }
});

app.on('window-all-closed', () => app.quit());
