// Printer discovery and raw (ESC/POS) delivery, per operating system. No npm packages.
//   macOS : USB  -> CUPS queue, sent with `lp -o raw`, then the job is watched until the printer takes it.
//           BT   -> Bluetooth serial port /dev/cu.<name> (the /dev/tty.* port waits for a carrier and can hang).
//   Windows: USB -> Windows printer queue, sent RAW through winspool (rawprint.ps1).
//           BT   -> outgoing Bluetooth COM port (\\.\COMn).
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFile, spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
export const IS_WIN = process.platform === 'win32';
export const IS_MAC = process.platform === 'darwin';

// Names that identify a receipt printer rather than an office printer.
const RECEIPT_RE = /(aas|receipt|pos|58|thermal|xprinter|xp-|zj|zijiang|officom|oc-|printer0|rpp|gprinter|mpt)/i;

function run(cmd, args, opts = {}) {
  return new Promise(resolve => {
    execFile(cmd, args, { timeout: opts.timeout || 8000, maxBuffer: 8 * 1024 * 1024, windowsHide: true, encoding: 'utf8' },
      (err, stdout, stderr) => resolve({ code: err ? (typeof err.code === 'number' ? err.code : 1) : 0, stdout: stdout || '', stderr: stderr || '', err }));
  });
}
const ps = (script, timeout) => run('powershell.exe', ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', script], { timeout });

/* ---------------- discovery ---------------- */

// [{ id, type: 'cups'|'winspool'|'serial', name, label, receipt, online, detail }]
export async function listPrinters() {
  return IS_WIN ? listWindows() : listUnix();
}

async function listUnix() {
  const out = [];
  const lp = await run('lpstat', ['-l', '-p']);
  const uris = await run('lpstat', ['-v']);
  const uriOf = {};
  for (const line of uris.stdout.split('\n')) {
    const m = line.match(/^device for (\S+):\s*(\S+)/);
    if (m) uriOf[m[1]] = m[2];
  }
  let usb = '';
  if (IS_MAC) usb = (await run('/usr/sbin/ioreg', ['-r', '-c', 'IOUSBHostDevice', '-l', '-w0'], { timeout: 5000 })).stdout;
  for (const block of lp.stdout.split(/\n(?=printer )/)) {
    const m = block.match(/^printer (\S+)\s+(?:is|now)\s+(\S+)/) || block.match(/^printer (\S+) disabled/);
    if (!m) continue;
    const name = m[1], uri = uriOf[name] || '';
    const disabled = /disabled/.test(block.split('\n')[0]);
    const serial = (uri.match(/serial=([^&]+)/) || [])[1];
    // A USB queue exists even with the cable out: count it online only when the device is on the bus.
    const plugged = uri.startsWith('usb://') ? (IS_MAC ? !!(serial && usb.includes(serial)) || (!serial && usb.length > 0) : true) : true;
    out.push({ id: 'cups:' + name, type: 'cups', name, label: name.replace(/_/g, ' '), uri,
      receipt: RECEIPT_RE.test(name + ' ' + uri) && !/epson|canon|brother|hp/i.test(name),
      online: plugged && !disabled, disabled, detail: disabled ? 'Queue paused' : plugged ? 'USB connected' : 'USB cable not detected' });
  }
  for (const f of safeReaddir('/dev')) {
    if (!f.startsWith('cu.') || /Bluetooth-Incoming|debug-console|wlan|usbmodem/i.test(f)) continue;
    const p = '/dev/' + f;
    out.push({ id: 'serial:' + p, type: 'serial', name: p, label: f.slice(3) + ' (Bluetooth)', receipt: RECEIPT_RE.test(f),
      online: true, detail: 'Paired Bluetooth port' });
  }
  return out;
}

async function listWindows() {
  const out = [];
  const r = await ps('Get-CimInstance Win32_Printer | Select-Object Name,PortName,WorkOffline,PrinterStatus,Default | ConvertTo-Json -Compress', 10000);
  let rows = [];
  try { rows = JSON.parse(r.stdout || '[]'); } catch { rows = []; }
  if (!Array.isArray(rows)) rows = [rows];
  for (const p of rows) {
    if (!p || !p.Name || /pdf|xps|onenote|fax/i.test(p.Name)) continue;
    out.push({ id: 'winspool:' + p.Name, type: 'winspool', name: p.Name, label: p.Name + (p.PortName ? ' (' + p.PortName + ')' : ''),
      receipt: RECEIPT_RE.test(p.Name), online: !p.WorkOffline, detail: p.WorkOffline ? 'Printer offline / USB unplugged' : 'Ready' });
  }
  const c = await ps('[System.IO.Ports.SerialPort]::GetPortNames() -join ","', 8000);
  for (const name of (c.stdout || '').trim().split(',').filter(Boolean)) {
    out.push({ id: 'serial:\\\\.\\' + name, type: 'serial', name: '\\\\.\\' + name, label: name + ' (Bluetooth / serial)',
      receipt: false, online: true, detail: 'COM port' });
  }
  return out;
}

function safeReaddir(d) { try { return fs.readdirSync(d); } catch { return []; } }

// Picks the printer to use: the saved choice if it is present, else the best receipt printer (USB before Bluetooth).
export function choose(printers, saved) {
  if (saved && saved !== 'auto') {
    const hit = printers.find(p => p.id === saved);
    if (hit) return hit;
  }
  const score = p => (p.receipt ? 4 : 0) + (p.online ? 2 : 0) + (p.type !== 'serial' ? 1 : 0);
  const pool = printers.filter(p => p.receipt);
  const usable = pool.length ? pool : [];
  return usable.sort((a, b) => score(b) - score(a))[0] || null;
}

/* ---------------- delivery ---------------- */

export function send(printer, data, opts = {}) {
  // Dry run (diagnostics / tests): write each job to a file instead of the printer.
  if (process.env.AAS_DRY_RUN) {
    fs.mkdirSync(process.env.AAS_DRY_RUN, { recursive: true });
    fs.writeFileSync(path.join(process.env.AAS_DRY_RUN, Date.now() + '-' + (printer ? printer.type : 'none') + '.bin'), Buffer.from(data, 'latin1'));
    return Promise.resolve();
  }
  if (!printer) return Promise.reject(new Error('No receipt printer found. Plug in the USB cable or pair Bluetooth, then choose it in Printer settings.'));
  if (printer.type === 'cups') return sendCups(printer.name, data, opts);
  if (printer.type === 'winspool') return sendWinspool(printer.name, data);
  if (printer.type === 'serial') return sendSerial(printer.name, data, opts);
  return Promise.reject(new Error('Unknown printer type ' + printer.type));
}

async function sendCups(queue, data, opts) {
  const state = await run('lpstat', ['-p', queue]);
  if (/disabled/.test(state.stdout)) {
    // A failed job pauses the queue and every later receipt waits silently: resume it first.
    await run('cupsenable', [queue]);
    const again = await run('lpstat', ['-p', queue]);
    if (/disabled/.test(again.stdout)) throw new Error('USB print queue "' + queue + '" is paused and could not be resumed. Open System Settings > Printers and click Resume.');
  }
  const id = await new Promise((resolve, reject) => {
    const p = spawn('lp', ['-d', queue, '-o', 'raw', '-t', 'AAS receipt'], { stdio: ['pipe', 'pipe', 'pipe'] });
    let so = '', se = '';
    p.stdout.on('data', c => { so += c; }); p.stderr.on('data', c => { se += c; });
    p.on('error', reject);
    p.on('close', code => code === 0 ? resolve((so.match(/request id is (\S+)/) || [])[1] || '')
      : reject(new Error('USB print failed: ' + (se.trim() || 'lp exit ' + code))));
    p.stdin.end(Buffer.from(data, 'latin1'));
  });
  if (!id) return;
  // `lp` only queues the job. Wait until the printer has taken it; a job left in the queue would print
  // minutes later (a surprise duplicate after the cashier already reprinted), so cancel it and report.
  const deadline = Date.now() + (opts.cupsWaitMs || 20000);
  while (Date.now() < deadline) {
    const q = await run('lpstat', ['-o', queue]);
    if (!q.stdout.split('\n').some(l => l.startsWith(id + ' '))) return;
    await new Promise(r => setTimeout(r, 400));
  }
  const why = (await run('lpstat', ['-l', '-p', queue])).stdout.match(/Alerts?:.*|Unable.*|Waiting.*/i);
  await run('cancel', [id]);
  throw new Error('USB printer did not take the receipt' + (why ? ' (' + why[0].trim() + ')' : '') + '. Check power, paper and the USB cable.');
}

function sendWinspool(name, data) {
  return new Promise((resolve, reject) => {
    const tmp = path.join(os.tmpdir(), 'aas-receipt-' + process.pid + '-' + Date.now() + '.bin');
    fs.writeFileSync(tmp, Buffer.from(data, 'latin1'));
    execFile('powershell.exe', ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', path.join(HERE, 'rawprint.ps1'),
      '-Printer', name, '-Path', tmp], { timeout: 30000, windowsHide: true }, (err, so, se) => {
      fs.rm(tmp, { force: true }, () => {});
      if (err) return reject(new Error('Windows print failed: ' + String(se || so || err.message).trim().split('\n')[0]));
      resolve();
    });
  });
}

function sendSerial(device, data, opts) {
  return new Promise((resolve, reject) => {
    if (!IS_WIN && !fs.existsSync(device)) return reject(new Error('Bluetooth printer not paired (' + device + ').'));
    // macOS opens the Bluetooth link on first write: wait for it, then send small chunks (the printer's buffer
    // is tiny and a big write overflows it, cutting the receipt halfway), and keep the port open while it prints.
    const OPEN_WAIT = opts.openWaitMs ?? 1500, DRAIN_WAIT = opts.drainWaitMs ?? 3000;
    const CHUNK = opts.chunk ?? 128, GAP = opts.gapMs ?? 60;
    let fd = null, done = false;
    const finish = err => {
      if (done) return; done = true; clearTimeout(timer);
      if (fd !== null) fs.close(fd, () => {});
      err ? reject(err) : resolve();
    };
    const timer = setTimeout(() => finish(new Error('Bluetooth printer did not respond. Is it switched on and within 5 metres?')), opts.timeoutMs || 40000);
    fs.open(device, IS_WIN ? 'r+' : fs.constants.O_WRONLY | fs.constants.O_NOCTTY, (err, f) => {
      if (err) return finish(new Error('Cannot open Bluetooth printer (' + err.code + '). Switch the printer off and on, then retry.'));
      fd = f;
      const buf = Buffer.from(data, 'latin1');
      let off = 0;
      const next = () => {
        if (done) return;
        if (off >= buf.length) return setTimeout(() => finish(), DRAIN_WAIT);
        const n = Math.min(CHUNK, buf.length - off);
        fs.write(fd, buf, off, n, null, (werr, written) => {
          if (werr) return finish(new Error('Bluetooth write failed (' + werr.code + ').'));
          off += written || 0;
          setTimeout(next, GAP);
        });
      };
      setTimeout(next, OPEN_WAIT);
    });
  });
}
