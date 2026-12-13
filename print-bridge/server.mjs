// AAS ONE POS — local thermal print bridge (macOS).
// POST http://localhost:4000/print-receipt  {receipt JSON}  → raw ESC/POS to the printer port
// GET  http://localhost:4000/test-print                       → prints a test slip
// GET  http://localhost:4000/health                           → {ok, port, exists}
// No npm packages: the Bluetooth printer is a serial device file, written directly.
import http from 'node:http';
import fs from 'node:fs';
import { spawn, spawnSync } from 'node:child_process';

const PORT = Number(process.env.AAS_PRINT_PORT || 4000);
// Bluetooth: prefer the macOS "call-out" port (/dev/cu.*). The /dev/tty.* port waits for a carrier signal
// these printers never send, so writes can hang without printing.
const DEVICE = process.env.AAS_PRINTER && !/^\/dev\/tty\.Printer001$/.test(process.env.AAS_PRINTER) ? process.env.AAS_PRINTER
  : (fs.existsSync('/dev/cu.Printer001') ? '/dev/cu.Printer001' : '/dev/tty.Printer001');
// USB first: the CUPS queue made by install_oc58_printer.sh, sent RAW (ESC/POS bytes as-is, no PDF/raster filters).
const QUEUE = process.env.AAS_QUEUE || 'AAS_Receipt';
const LP = fs.existsSync('/usr/bin/lp') ? '/usr/bin/lp' : 'lp';
// USB counts only when the cable is really plugged in (printer's USB serial visible), not just when the queue exists;
// otherwise receipts would sit in the USB queue while the cable is out. No cable → Bluetooth.
const USB_ID = process.env.AAS_USB_SERIAL || 'FA1B9DF23105';
let usbCache = { v: false, t: 0 };
function usbReady() {
  if (Date.now() - usbCache.t < 3000) return usbCache.v;
  usbCache = { v: usbCheck(), t: Date.now() };
  return usbCache.v;
}
function usbCheck() {
  try {
    if (spawnSync('/usr/bin/lpstat', ['-p', QUEUE], { timeout: 3000 }).status !== 0) return false;
    // Newer Macs list USB devices as IOUSBHostDevice in the IOService plane (the old IOUSB plane can be empty).
    for (const args of [['-r', '-c', 'IOUSBHostDevice', '-l', '-w0'], ['-p', 'IOUSB', '-l', '-w0']]) {
      const r = spawnSync('/usr/sbin/ioreg', args, { timeout: 3000, encoding: 'utf8', maxBuffer: 32 * 1024 * 1024 });
      if (r.status === 0 && r.stdout.includes(USB_ID)) return true;
    }
    return false;
  } catch { return false; }
}
function sendUsb(data) {
  return new Promise((resolve, reject) => {
    const p = spawn(LP, ['-d', QUEUE, '-o', 'raw', '-t', 'AAS receipt'], { stdio: ['pipe', 'ignore', 'pipe'] });
    let err = '';
    p.stderr.on('data', c => { err += c; });
    p.on('error', reject);
    p.on('close', code => code === 0 ? resolve() : reject(new Error('USB print failed: ' + (err.trim() || 'lp exit ' + code))));
    p.stdin.end(Buffer.from(data, 'latin1'));
  });
}
const WIDTH = Number(process.env.AAS_PAPER_MM || 58) >= 80 ? 48 : 32;   // characters per line (Font A)
// Detailer name and detailer stub are OFF: receipts are customer copies only; who washed stays internal.
const DETAILER_STUB = process.env.AAS_DETAILER_STUB === '1';
const ALLOWED = [/^https:\/\/joebagsilver\.github\.io$/, /^app:\/\/pos$/, /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/];

const ESC = '\x1b', GS = '\x1d';
const INIT = ESC + '@', CENTER = ESC + 'a\x01', LEFT = ESC + 'a\x00';
const BOLD = ESC + 'E\x01', NOBOLD = ESC + 'E\x00';
const BIG = GS + '!\x11', TALL = GS + '!\x01', NORMAL = GS + '!\x00';
const FEED = n => ESC + 'd' + String.fromCharCode(n);
const CUT = GS + 'V\x42\x00';   // partial cut; printers without a cutter ignore it

// Printer code page is plain ASCII: swap characters it cannot print.
function ascii(v) {
  return String(v ?? '').replace(/₱/g, 'P').replace(/[–—]/g, '-').replace(/[‘’]/g, "'").replace(/[“”]/g, '"')
    .replace(/×/g, 'x').replace(/·/g, '-').normalize('NFKD').replace(/[^\x20-\x7e]/g, '');
}
function peso(n) {
  const c = Math.round(Number(n || 0) * 100);
  return 'P' + (c / 100).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}
function row(left, right, w = WIDTH) {
  left = ascii(left); right = ascii(right);
  if (left.length + right.length + 1 > w) {
    if (right.length + 1 >= w || left.length <= w / 2) {   // long value: label on its own line, value right-aligned below
      return wrap(left, w).map(l => l + '\n').join('') +
        (right.match(new RegExp('.{1,' + w + '}', 'g')) || ['']).map(l => ' '.repeat(w - l.length) + l + '\n').join('');
    }
    const lines = wrap(left, w - right.length - 1);
    const last = lines.pop();
    return lines.map(l => l + '\n').join('') + last + ' '.repeat(w - last.length - right.length) + right + '\n';
  }
  return left + ' '.repeat(w - left.length - right.length) + right + '\n';
}
function wrap(text, w = WIDTH) {
  const out = []; let line = '';
  for (const word of ascii(text).split(/\s+/).filter(Boolean)) {
    if ((line + ' ' + word).trim().length > w) { if (line) out.push(line); line = word.slice(0, w); }
    else line = (line + ' ' + word).trim();
  }
  if (line) out.push(line);
  return out.length ? out : [''];
}
const rule = ch => ch.repeat(WIDTH) + '\n';

function receipt(r) {
  let s = INIT + CENTER + BOLD + BIG + 'AESTHETIC\nAUTO SPA\n' + NORMAL + NOBOLD +
    'Premium Wash & Auto Detailing\n' + rule('=') + LEFT;
  s += BOLD + TALL + row('ORDER #', r.ticketNo || r.receiptNo || '-', WIDTH) + NORMAL + NOBOLD;
  if (r.receiptNo) s += row('Receipt', r.receiptNo);
  s += row('Date', r.date || new Date().toLocaleString('en-PH', { timeZone: 'Asia/Manila' }));
  s += row('Customer', r.customerName || '-');
  s += row('Plate', r.plate || '-');
  const car = [r.model, r.color].filter(Boolean).join(' ');
  if (car) s += row('Vehicle', car);
  if (r.vehicleType) s += row('Type', r.vehicleType);
  if (r.cashier) s += row('Cashier', r.cashier);
  if (DETAILER_STUB && r.detailer) s += row('Detailer', r.detailer);
  s += rule('-') + BOLD + 'SERVICES\n' + NOBOLD;
  for (const it of r.items || []) s += row((it.qty && it.qty !== 1 ? it.qty + ' x ' : '') + it.name, peso(it.amount));
  if (r.food && r.food.length) {
    s += rule('-') + BOLD + 'LOUNGE F&B\n' + NOBOLD;
    for (const it of r.food) s += row((it.qty || 1) + ' x ' + it.name, peso(it.amount));
  }
  s += rule('=') + BOLD + TALL + row('TOTAL', peso(r.total)) + NORMAL + NOBOLD;
  s += row('Status', r.status || 'PAID');
  if (r.payment) s += row('Payment', r.payment);
  if (r.received != null) s += row('Received', peso(r.received));
  if (r.change != null) s += row('Change', peso(r.change));
  if (r.reference) s += row('Reference', r.reference);
  s += rule('-') + CENTER + 'Thank you for choosing\nAESTHETIC AUTO SPA.\nSee you for your next\nPremium Wash!\n' + BOLD + '#AASPremiumWash\n' + NOBOLD;
  if (DETAILER_STUB) {
    s += FEED(2) + LEFT + '- - - - - - - cut here - - - - - - -'.slice(0, WIDTH) + '\n' + CENTER + BOLD + 'DETAILER STUB\n' + NOBOLD + LEFT +
      row('Order #', r.ticketNo || '-') + row('Plate', r.plate || '-') + row('Detailer', r.detailer || '-') +
      wrap((r.items || []).map(i => i.name).join(', ')).join('\n') + '\n';
  }
  return s + FEED(4) + CUT;
}

function testSlip() {
  return INIT + CENTER + BOLD + BIG + 'AAS PRINT TEST\n' + NORMAL + NOBOLD + rule('-') +
    'Printer: ' + ascii(usbReady() ? 'USB ' + QUEUE : DEVICE) + '\n' + 'Paper: ' + (WIDTH === 48 ? '80' : '58') + 'mm (' + WIDTH + ' chars)\n' +
    new Date().toLocaleString('en-PH', { timeZone: 'Asia/Manila' }) + '\n' + rule('-') + '0123456789'.repeat(5).slice(0, WIDTH) + '\n' +
    'Bridge is working.\n' + FEED(4) + CUT;
}

let queue = Promise.resolve();
function send(data, opts = {}) {
  const job = queue.then(() => !opts.forceBt && usbReady()
    ? sendUsb(data).catch(e => { console.error(e.message, '- trying Bluetooth'); return sendBt(data, opts); })
    : sendBt(data, opts));
  queue = job.catch(() => {});
  return job;
}
function sendBt(data, opts = {}) {
  return new Promise((resolve, reject) => {
    if (!fs.existsSync(DEVICE)) return reject(new Error('Printer not connected (' + DEVICE + '). Turn it on / pair Bluetooth.'));
    // macOS opens the Bluetooth link lazily: wait for it before writing, and keep the port open afterwards
    // so the bytes actually reach the printer (closing at once drops them).
    const OPEN_WAIT = Number(process.env.AAS_BT_OPEN_MS || 1500), DRAIN_WAIT = Number(process.env.AAS_BT_DRAIN_MS || 4000);
    let fd = null, done = false;
    const finish = err => {
      if (done) return; done = true; clearTimeout(timer);
      if (fd !== null) fs.close(fd, () => {});
      err ? reject(err) : resolve();
    };
    const timer = setTimeout(() => finish(new Error('Printer did not respond (is it on and in range?)')), 60000);
    fs.open(DEVICE, fs.constants.O_WRONLY | fs.constants.O_NOCTTY, (err, f) => {
      if (err) return finish(err);
      fd = f;
      setTimeout(() => {
        // Small chunks with pauses: the printer's Bluetooth buffer is tiny, and one big write overflows it
        // (the receipt stops halfway). Keep the port open until the last chunk has had time to print.
        const buf = Buffer.from(data, 'latin1');
        const CHUNK = opts.chunk != null ? opts.chunk : Number(process.env.AAS_BT_CHUNK || 128), GAP = Number(process.env.AAS_BT_GAP_MS || 80);
        let off = 0;
        const next = () => {
          if (off >= buf.length) return setTimeout(() => finish(), DRAIN_WAIT);
          const n = CHUNK > 0 ? Math.min(CHUNK, buf.length - off) : buf.length - off;
          fs.write(fd, buf, off, n, null, (werr, written) => {
            if (werr) return finish(werr);
            off += written || n;
            setTimeout(next, GAP);
          });
        };
        next();
      }, OPEN_WAIT);
    });
  });
}

function reply(req, res, code, body) {
  const origin = req.headers.origin || '';
  const headers = { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' };
  if (ALLOWED.some(re => re.test(origin))) {
    headers['Access-Control-Allow-Origin'] = origin;
    headers['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS';
    headers['Access-Control-Allow-Headers'] = 'Content-Type';
    headers['Access-Control-Allow-Private-Network'] = 'true';
    headers['Vary'] = 'Origin';
  }
  res.writeHead(code, headers);
  res.end(body === undefined ? '' : JSON.stringify(body));
}

http.createServer((req, res) => {
  const url = new URL(req.url, 'http://localhost');
  const origin = req.headers.origin;
  if (origin && !ALLOWED.some(re => re.test(origin))) return reply(req, res, 403, { ok: false, error: 'Origin not allowed' });
  if (req.method === 'OPTIONS') return reply(req, res, 204);
  if (req.method === 'GET' && url.pathname === '/health') { const usb = usbReady(); return reply(req, res, 200, { ok: true, via: usb ? 'usb:' + QUEUE : 'bluetooth', device: usb ? QUEUE : DEVICE, connected: usb || fs.existsSync(DEVICE) }); }
  if (req.method === 'GET' && url.pathname === '/test-print') {
    const o = {};
    if (url.searchParams.has('chunk')) o.chunk = Math.max(0, Number(url.searchParams.get('chunk')) || 0);
    if (url.searchParams.get('bt') === '1') o.forceBt = true;
    const label = url.searchParams.get('label');
    const slip = label ? testSlip().replace('AAS PRINT TEST\n', ascii(label).slice(0, 16) + '\n') : testSlip();
    return send(slip, o).then(() => reply(req, res, 200, { ok: true, printed: 'test' }), e => reply(req, res, 500, { ok: false, error: e.message }));
  }
  // Cash drawer on the printer's drawer port (RJ11, 12V). Drawers are wired to pin 2 or pin 5 and printers accept
  // either ESC p (pulse) or DLE DC4 (real-time); 'all' sends every variant with a strong 120 ms pulse.
  // POST only (with the allowed-origin check above), so a random web page cannot pop the drawer.
  if (req.method === 'POST' && url.pathname === '/open-drawer') {
    const mode = process.env.AAS_DRAWER_MODE || url.searchParams.get('mode') || 'all';
    const pin2 = ESC + 'p\x00\x3c\x78', pin5 = ESC + 'p\x01\x3c\x78';
    const dle2 = '\x10\x14\x01\x00\x05', dle5 = '\x10\x14\x01\x01\x05';
    const kick = { pin2, pin5, dle: dle2 + dle5, all: pin2 + pin5 + dle2 + dle5 }[mode] || (pin2 + pin5 + dle2 + dle5);
    return send(kick).then(() => reply(req, res, 200, { ok: true, drawer: 'opened', mode }), e => reply(req, res, 500, { ok: false, error: e.message }));
  }
  if (req.method === 'POST' && url.pathname === '/print-receipt') {
    let body = '';
    req.on('data', c => { body += c; if (body.length > 100000) req.destroy(); });
    req.on('end', () => {
      let r;
      try { r = JSON.parse(body); } catch { return reply(req, res, 400, { ok: false, error: 'Invalid JSON' }); }
      const copies = Math.min(Math.max(Number(r.copies) || 1, 1), 3);
      send(receipt(r).repeat(copies)).then(() => reply(req, res, 200, { ok: true }), e => reply(req, res, 500, { ok: false, error: e.message }));
    });
    return;
  }
  reply(req, res, 404, { ok: false, error: 'Not found' });
}).listen(PORT, '127.0.0.1', () => console.log(`AAS print bridge on http://localhost:${PORT} → USB ${QUEUE} (raw), Bluetooth fallback ${DEVICE}`));
