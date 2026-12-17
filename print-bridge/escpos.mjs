// ESC/POS receipt layout for 58 mm (32 columns, Font A) and 80 mm (48 columns) thermal printers.
// Pure functions only: no I/O, so the layout is unit-tested (print-bridge/test/escpos.test.mjs).

export const ESC = '\x1b', GS = '\x1d';
export const INIT = ESC + '@';
// Code page 0 (PC437) and Font A at default spacing: some OC-58/XP-58 units keep a different font or
// line spacing from a previous job, which makes lines wider than the paper and clips the right edge.
const RESET = INIT + ESC + 't\x00' + ESC + 'M\x00' + ESC + '2' + ESC + ' \x00';
const CENTER = ESC + 'a\x01', LEFT = ESC + 'a\x00';
const BOLD = ESC + 'E\x01', NOBOLD = ESC + 'E\x00';
const BIG = GS + '!\x11', TALL = GS + '!\x01', NORMAL = GS + '!\x00';
const FEED = n => ESC + 'd' + String.fromCharCode(n);
const CUT = GS + 'V\x42\x00';   // partial cut; printers without a cutter (OC-58IIH) ignore it

export const columnsFor = mm => (Number(mm) >= 80 ? 48 : 32);

// Cash drawer kick through the printer's RJ11 drawer port. Drawers are wired to pin 2 or pin 5 and printers
// accept ESC p (pulse) and/or DLE DC4 (real-time). Unsupported codes are ignored by the printer.
export function drawerKick(mode = 'all') {
  const pin2 = ESC + 'p\x00\x3c\x78', pin5 = ESC + 'p\x01\x3c\x78';
  const dle2 = '\x10\x14\x01\x00\x05', dle5 = '\x10\x14\x01\x01\x05';
  const kicks = { pin2, pin5, dle: dle2 + dle5, all: pin2 + pin5 + dle2 + dle5, off: '' };
  return mode in kicks ? kicks[mode] : kicks.all;
}

// The printer's code page is plain ASCII: swap characters it cannot print.
export function ascii(v) {
  return String(v ?? '').replace(/₱/g, 'P').replace(/[–—]/g, '-').replace(/[‘’]/g, "'").replace(/[“”]/g, '"')
    .replace(/×/g, 'x').replace(/·/g, '-').replace(/ñ/g, 'n').replace(/Ñ/g, 'N')
    .normalize('NFKD').replace(/[^\x20-\x7e]/g, '');
}

// Money arrives as pesos (the POS stores pesos with 2 decimals); format from centavos to avoid float noise.
export function peso(n) {
  const c = Math.round(Number(n || 0) * 100);
  const sign = c < 0 ? '-' : '';
  const abs = Math.abs(c);
  const whole = String(Math.floor(abs / 100)).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return sign + 'P' + whole + '.' + String(abs % 100).padStart(2, '0');
}

export function wrap(text, w) {
  const out = []; let line = '';
  for (let word of ascii(text).split(/\s+/).filter(Boolean)) {
    while (word.length > w) {   // a single word longer than the line: hard-split it
      if (line) { out.push(line); line = ''; }
      out.push(word.slice(0, w)); word = word.slice(w);
    }
    if (!word) continue;
    if ((line ? line + ' ' + word : word).length > w) { out.push(line); line = word; }
    else line = line ? line + ' ' + word : word;
  }
  if (line) out.push(line);
  return out.length ? out : [''];
}

// "Label ........ value" on one line; long labels wrap, long values go on their own right-aligned line.
export function row(left, right, w) {
  left = ascii(left); right = ascii(right);
  if (left.length + right.length + 1 <= w) return left + ' '.repeat(w - left.length - right.length) + right + '\n';
  if (right.length + 1 >= w || w - right.length - 1 < 8) {
    return wrap(left, w).map(l => l + '\n').join('') +
      wrap(right, w).map(l => ' '.repeat(w - l.length) + l + '\n').join('');
  }
  const lines = wrap(left, w - right.length - 1);
  const last = lines.pop();
  return lines.map(l => l + '\n').join('') + last + ' '.repeat(w - last.length - right.length) + right + '\n';
}

export function receipt(r, opts = {}) {
  const W = columnsFor(opts.paperMm || 58), half = Math.floor(W / 2);
  const rule = ch => ch.repeat(W) + '\n';
  // Double-width text: half as many columns fit.
  const bigLines = t => wrap(t, half).join('\n') + '\n';
  let s = RESET + (opts.drawer ? drawerKick(opts.drawerMode) : '');
  s += CENTER + BOLD + BIG + bigLines('AESTHETIC') + bigLines('AUTO SPA') + NORMAL + NOBOLD +
    wrap('Premium Wash & Auto Detailing', W).join('\n') + '\n' + rule('=') + LEFT;
  if (r.reprint) s += CENTER + BOLD + '** REPRINT **\n' + NOBOLD + LEFT;
  s += BOLD + TALL + row('ORDER #', r.ticketNo || r.receiptNo || '-', W) + NORMAL + NOBOLD;
  if (r.receiptNo) s += row('Receipt', r.receiptNo, W);
  if (r.foodReceiptNo) s += row('F&B receipt', r.foodReceiptNo, W);
  s += row('Date', r.date || new Date().toLocaleString('en-PH', { timeZone: 'Asia/Manila' }), W);
  if (r.customerName) s += row('Customer', r.customerName, W);
  if (r.plate) s += row('Plate', r.plate, W);
  const car = [r.model, r.color].filter(Boolean).join(' ');
  if (car) s += row('Vehicle', car, W);
  if (r.vehicleType) s += row('Type', r.vehicleType, W);
  if (r.cashier) s += row('Cashier', r.cashier, W);
  if (r.items && r.items.length) {
    s += rule('-') + BOLD + 'SERVICES\n' + NOBOLD;
    for (const it of r.items) s += row((it.qty && it.qty !== 1 ? it.qty + ' x ' : '') + it.name, peso(it.amount), W);
  }
  if (r.food && r.food.length) {
    s += rule('-') + BOLD + 'LOUNGE F&B\n' + NOBOLD;
    for (const it of r.food) s += row((it.qty || 1) + ' x ' + it.name, peso(it.amount), W);
  }
  s += rule('=') + BOLD + TALL + row('TOTAL', peso(r.total), W) + NORMAL + NOBOLD;
  s += row('Status', r.status || 'PAID', W);
  if (r.payment) s += row('Payment', r.payment, W);
  if (r.received != null) s += row('Received', peso(r.received), W);
  if (r.change != null) s += row('Change', peso(r.change), W);
  if (r.reference) s += row('Reference', r.reference, W);
  s += rule('-') + CENTER + ['Thank you for choosing', 'AESTHETIC AUTO SPA.', 'See you for your next', 'Premium Wash!']
    .map(t => wrap(t, W).join('\n')).join('\n') + '\n' + BOLD + '#AASPremiumWash\n' + NOBOLD + LEFT;
  return s + FEED(4) + CUT;
}

// Sales reports (daily / weekly) laid out by the POS as simple lines, so the bridge needs no report logic.
// doc = { title, subtitle, lines: [ {row:[label,value], bold}, {rule:'-'|'='}, {head:'TEXT'}, {text, center} ] }
export function report(doc, opts = {}) {
  const W = columnsFor(opts.paperMm || 58);
  const lines = Array.isArray(doc && doc.lines) ? doc.lines.slice(0, 3000) : [];
  let s = RESET + CENTER + BOLD + 'AESTHETIC AUTO SPA\n' + NOBOLD;
  if (doc && doc.title) s += BOLD + TALL + wrap(doc.title, W).join('\n') + '\n' + NORMAL + NOBOLD;
  if (doc && doc.subtitle) s += wrap(doc.subtitle, W).join('\n') + '\n';
  s += '='.repeat(W) + '\n' + LEFT;
  for (const l of lines) {
    if (!l || typeof l !== 'object') continue;
    if (l.rule) s += String(l.rule).charAt(0).replace(/[^-=*.]/, '-').repeat(W) + '\n';
    else if (l.head) s += BOLD + wrap(l.head, W).join('\n') + '\n' + NOBOLD;
    else if (Array.isArray(l.row)) s += (l.bold ? BOLD : '') + row(l.row[0], l.row[1] ?? '', W) + (l.bold ? NOBOLD : '');
    else if (l.text != null) s += (l.center ? CENTER : '') + wrap(l.text, W).join('\n') + '\n' + (l.center ? LEFT : '');
  }
  return s + FEED(4) + CUT;
}

export function testSlip(info = {}, opts = {}) {
  const W = columnsFor(opts.paperMm || 58);
  const rule = ch => ch.repeat(W) + '\n';
  return RESET + CENTER + BOLD + BIG + wrap(info.label || 'PRINT TEST', Math.floor(W / 2)).join('\n') + '\n' + NORMAL + NOBOLD +
    'AESTHETIC AUTO SPA\n' + rule('-') + LEFT +
    row('Printer', info.printer || '-', W) + row('Connection', info.via || '-', W) +
    row('Paper', (W === 48 ? '80' : '58') + 'mm / ' + W + ' cols', W) +
    row('Time', new Date().toLocaleString('en-PH', { timeZone: 'Asia/Manila' }), W) + rule('-') +
    // Ruler: every column must print; if the right edge is cut, the last digits are missing.
    '1234567890'.repeat(5).slice(0, W) + '\n' + '|' + ' '.repeat(W - 2) + '|\n' +
    CENTER + 'If both | marks show, the\nlayout fits the paper.\n' + LEFT + FEED(4) + CUT;
}

// Printable text of a job, without ESC/POS control sequences; double-width runs count double.
// Used by the tests to prove no line is wider than the paper.
export function visibleLines(data) {
  const lines = []; let line = 0, wide = false, text = '';
  for (let i = 0; i < data.length; i++) {
    const ch = data[i];
    if (ch === ESC || ch === GS) {
      const cmd = data[i + 1];
      if (ch === GS && cmd === '!') { wide = (data.charCodeAt(i + 2) & 0x70) !== 0; i += 2; continue; }
      if (ch === ESC && (cmd === '@' || cmd === '2')) { if (cmd === '@') wide = false; i += 1; continue; }
      if (ch === ESC && cmd === 'p') { i += 4; continue; }
      if (ch === GS && cmd === 'V') { i += 3; continue; }
      i += 2; continue;   // ESC a n, ESC E n, ESC d n, ESC t n, ESC M n, ESC SP n
    }
    if (ch === '\x10') { i += 4; continue; }   // DLE DC4 n m t
    if (ch === '\n') { lines.push({ text, cols: line }); text = ''; line = 0; continue; }
    text += ch; line += wide ? 2 : 1;
  }
  if (text) lines.push({ text, cols: line });
  return lines;
}
