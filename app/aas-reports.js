/* AAS ONE POS — PRINT DAILY SALES / PRINT WEEKLY SALES (Owner and CFO).
 * Figures come from the central ledger (server action "salesReport"), so every device's sales are included.
 * A4: a formal sales report (summary, services availed, payments, cashiers, washers, transaction register
 *     with client, vehicle and washer, voids, sign-off) printed through the browser print dialog.
 * 58mm: a compact slip sent to the thermal printer through the local print bridge (POST /print-report);
 *     without the bridge the same slip opens in the print dialog.
 */
(function () {
  'use strict';
  var BRIDGE = 'http://localhost:4000';
  var BUSINESS = 'AESTHETIC AUTO SPA';

  function e(x) { return String(x == null ? '' : x).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  // Centavos → "P1,234.50" for the thermal printer (ASCII only) and "₱1,234.50" on A4. Integer maths only.
  function money(cents, sign) {
    cents = Math.round(Number(cents) || 0);
    var neg = cents < 0 ? '-' : '', abs = Math.abs(cents);
    return neg + sign + String(Math.floor(abs / 100)).replace(/\B(?=(\d{3})+(?!\d))/g, ',') + '.' + String(abs % 100).padStart(2, '0');
  }
  function peso(c) { return money(c, 'P'); }
  function pesoA4(c) { return money(c, '₱'); }
  function pct(part, whole) { return whole ? (Math.round(part * 1000 / whole) / 10).toFixed(1) + '%' : '0.0%'; }
  function signedIn() { return typeof access !== 'undefined' && access && (access.role === 'owner' || access.role === 'cfo'); }
  function today() { return typeof manilaDay === 'function' ? manilaDay() : new Date().toISOString().slice(0, 10); }
  function parseDay(s) { var p = s.split('-').map(Number); return new Date(Date.UTC(p[0], p[1] - 1, p[2])); }
  function fmtDay(d) { return d.toISOString().slice(0, 10); }
  function addDays(s, n) { var d = parseDay(s); d.setUTCDate(d.getUTCDate() + n); return fmtDay(d); }
  function mondayOf(s) { var d = parseDay(s); return addDays(s, -((d.getUTCDay() + 6) % 7)); }
  function longDay(s) { return parseDay(s).toLocaleDateString('en-PH', { timeZone: 'UTC', weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' }); }
  function shortDay(s) { return parseDay(s).toLocaleDateString('en-PH', { timeZone: 'UTC', month: 'short', day: 'numeric', year: 'numeric' }); }
  function clock(iso) { try { return new Date(iso).toLocaleTimeString('en-PH', { timeZone: 'Asia/Manila', hour: 'numeric', minute: '2-digit' }); } catch (x) { return ''; } }
  function printedAt() { return new Date().toLocaleString('en-PH', { timeZone: 'Asia/Manila', month: 'long', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit' }); }
  function who() { return (access && access.name) || ''; }
  function roleName() { return access && access.role === 'owner' ? 'Owner' : 'CFO'; }
  function vehicle(t) { return [t.vehicle, t.plate].filter(Boolean).join(' · '); }
  function serviceList(t) { return (t.services || []).map(function (s) { return (s.qty > 1 ? s.qty + ' × ' : '') + s.name; }).join(', '); }
  function orderNo(t) { return t.ticket || t.receipt; }
  function title(r) { return r.start === r.end ? 'DAILY SALES REPORT' : 'WEEKLY SALES REPORT'; }
  function period(r) { return r.start === r.end ? longDay(r.start) : shortDay(r.start) + ' to ' + shortDay(r.end); }
  function methodCounts(r) {
    var n = {};
    r.transactions.forEach(function (t) { if (t.status === 'PAID') n[t.method] = (n[t.method] || 0) + 1; });
    return n;
  }
  function carsWashed(r) { return r.transactions.filter(function (t) { return t.status === 'PAID' && t.kind === 'service'; }).length; }

  /* ---------- 58mm slip: simple lines the bridge lays out for the paper width ---------- */

  function slip(r, weekly, withDetails) {
    var t = r.totals, L = [];
    if (weekly) {
      L.push({ head: 'DAILY BREAKDOWN (NET)' });
      r.days.forEach(function (d) {
        L.push({ row: [d.weekday.slice(0, 3) + ' ' + shortDay(d.day).replace(/, \d{4}$/, '') + ' (' + d.count + ')', peso(d.netCents)] });
        if (d.voidCount) L.push({ row: ['  voided ' + d.voidCount, '-' + peso(d.voidCents)] });
      });
      L.push({ rule: '-' });
    }
    L.push({ head: 'SALES SUMMARY' },
      { row: ['Gross sales', peso(t.grossCents)], bold: true },
      { row: ['Less voided (' + t.voidCount + ')', t.voidCents ? '-' + peso(t.voidCents) : peso(0)] },
      { rule: '=' }, { row: ['NET SALES', peso(t.netCents)], bold: true }, { rule: '=' },
      { row: ['Transactions (paid)', String(t.count)] }, { row: ['Cars washed', String(carsWashed(r))] },
      { row: ['Auto Spa', peso(t.serviceCents)] }, { row: ['Lounge F&B', peso(t.foodCents)] });
    if (t.reviewCount) L.push({ row: ['Held for review (' + t.reviewCount + ')', peso(t.reviewCents)] }, { text: 'Held sales are not in the totals until corrected.' });
    L.push({ rule: '-' }, { head: 'SERVICES AVAILED' });
    if (!r.services.length) L.push({ text: 'None.' });
    r.services.forEach(function (s) { L.push({ row: [s.count + ' x ' + s.name, peso(s.cents)] }); });
    L.push({ rule: '-' }, { head: 'PAYMENT METHODS (NET)' });
    r.payments.forEach(function (p) { L.push({ row: [p.method, peso(p.cents)] }); });
    L.push({ rule: '-' }, { head: 'SALES PER CASHIER' });
    if (!r.cashiers.length) L.push({ text: 'None.' });
    r.cashiers.forEach(function (c) {
      L.push({ row: [c.cashier + ' (' + c.count + ')', peso(c.netCents)], bold: true });
      if (c.voidCount) L.push({ row: ['  voided ' + c.voidCount, '-' + peso(c.voidCents)] });
    });
    if (r.washers.length) {
      L.push({ rule: '-' }, { head: 'CARS PER WASHER' });
      r.washers.forEach(function (w) { L.push({ row: [w.washer, String(w.cars)] }); });
    }
    var odd = r.transactions.filter(function (x) { return x.status !== 'PAID'; });
    if (odd.length) {
      L.push({ rule: '-' }, { head: 'VOIDED / HELD SALES' });
      odd.forEach(function (x) {
        L.push({ row: [x.status + ' ' + orderNo(x), peso(x.amountCents)] });
        L.push({ text: [weekly ? shortDay(x.day) : '', clock(x.time), x.customer, x.cashier, x.note].filter(Boolean).join(' - ') });
      });
    }
    var running = r.running || [];
    if (running.length) {
      L.push({ rule: '-' }, { head: 'RUNNING ORDERS (UNPAID)' });
      running.forEach(function (x) {
        L.push({ row: [x.ticket, peso(x.balanceCents)] }, { text: [x.customer, vehicle(x)].filter(Boolean).join(' - ') });
      });
      L.push({ row: ['Balance (not in sales)', peso(running.reduce(function (n, x) { return n + x.balanceCents; }, 0))], bold: true });
    }
    if (withDetails) {
      L.push({ rule: '-' }, { head: 'TRANSACTIONS' });
      var paid = r.transactions.filter(function (x) { return x.status === 'PAID'; });
      if (!paid.length) L.push({ text: 'None.' });
      paid.forEach(function (x) {
        L.push({ row: [(weekly ? shortDay(x.day).replace(/, \d{4}$/, '') + ' ' : '') + clock(x.time) + ' ' + orderNo(x), peso(x.amountCents)], bold: true });
        if (x.customer || x.plate) L.push({ text: [x.customer, vehicle(x)].filter(Boolean).join(' - ') });
        L.push({ text: serviceList(x) });
        L.push({ text: [x.method, 'Cashier ' + x.cashier, x.washers.length ? 'Washer ' + x.washers.join(' + ') : ''].filter(Boolean).join(' - ') });
      });
    }
    L.push({ rule: '-' }, { text: 'Printed ' + printedAt() + ' by ' + who(), center: true }, { text: 'End of report', center: true });
    return { title: title(r), subtitle: period(r), lines: L };
  }

  function slipHtml(doc) {
    var body = doc.lines.map(function (l) {
      if (l.rule) return '<hr class="' + (l.rule === '=' ? 'd' : '') + '">';
      if (l.head) return '<h2>' + e(l.head) + '</h2>';
      if (l.row) return '<div class="r' + (l.bold ? ' b' : '') + '"><span>' + e(l.row[0]) + '</span><span>' + e(l.row[1]) + '</span></div>';
      return '<p' + (l.center ? ' class="c"' : '') + '>' + e(l.text) + '</p>';
    }).join('');
    return '<!DOCTYPE html><html><head><meta charset="utf-8"><title>' + e(doc.title) + '</title><style>' +
      '@page{size:58mm auto;margin:0}body{font:9pt/1.3 "Courier New",monospace;color:#000;width:48mm;margin:0 auto;padding:2mm 0}' +
      'h1,h2,p{margin:0}h1{font-size:11pt;margin-top:2px}h2{font-size:1em;margin-top:6px}.top{text-align:center;margin-bottom:4px}' +
      '.r{display:flex;justify-content:space-between;gap:8px}.r span:last-child{white-space:nowrap;text-align:right}.b{font-weight:700}' +
      'hr{border:0;border-top:1px dashed #000;margin:4px 0}hr.d{border-top:2px solid #000}.c{text-align:center}</style></head><body>' +
      '<div class="top"><b>' + BUSINESS + '</b><h1>' + e(doc.title) + '</h1><p>' + e(doc.subtitle) + '</p></div><hr class="d">' + body + '</body></html>';
  }

  /* ---------- A4 formal report ---------- */

  function table(head, rows, foot, cls) {
    return '<table class="' + (cls || '') + '"><thead><tr>' + head.map(function (h) { return '<th' + (h.n ? ' class="n"' : '') + '>' + e(h.t) + '</th>'; }).join('') + '</tr></thead><tbody>' +
      (rows.length ? rows.join('') : '<tr><td colspan="' + head.length + '" class="none">None</td></tr>') + '</tbody>' + (foot ? '<tfoot>' + foot + '</tfoot>' : '') + '</table>';
  }
  function tr(cells) { return '<tr>' + cells.map(function (c) { return typeof c === 'object' ? '<td class="' + (c.c || '') + '">' + c.h + '</td>' : '<td>' + e(c) + '</td>'; }).join('') + '</tr>'; }
  function num(v) { return { c: 'n', h: e(v) }; }

  // Unpaid service orders on this device: work still running, not sales. Their balance is shown apart.
  function runningOrders(endDay) {
    var list = (typeof db !== 'undefined' && db && Array.isArray(db.tickets)) ? db.tickets : [];
    return list.filter(function (t) { return t.status === 'OPEN' && (!endDay || (typeof localDate === 'function' ? localDate(t.createdAt) : t.createdAt.slice(0, 10)) <= endDay); })
      .map(function (t) {
        var d = t.draft || {};
        return { time: t.createdAt, ticket: t.ticketNo, customer: d.customerName || '', vehicle: d.model || '', plate: d.plate || '',
          services: (t.items || []).map(function (i) { return { name: i.name, qty: 1 }; }),
          washers: ((t.work && t.work.staff) || []).map(function (p) { return p.name; }), cashier: t.cashier || '',
          balanceCents: Math.round((Number(t.amount) || 0) * 100) };
      })
      .sort(function (a, b) { return a.time.localeCompare(b.time); });
  }

  function a4Html(r, weekly, withDetails) {
    var t = r.totals, counts = methodCounts(r), cars = carsWashed(r);
    var logo = new URL('img/logo.png', location.href).href;
    var paid = r.transactions.filter(function (x) { return x.status === 'PAID'; });
    var odd = r.transactions.filter(function (x) { return x.status !== 'PAID'; });
    var running = r.running || [];
    var balance = running.reduce(function (n, x) { return n + x.balanceCents; }, 0);
    var s = '';

    s += '<header><img src="' + e(logo) + '" alt=""><div><div class="biz">' + BUSINESS + '</div><div class="tag">Premium Wash and Auto Detailing</div></div>' +
      '<div class="doc"><div class="title">' + title(r) + '</div><div>' + e(period(r)) + '</div></div></header>';

    s += '<div class="cards">' + [['Gross sales', pesoA4(t.grossCents)], ['Less voided', (t.voidCents ? '-' : '') + pesoA4(t.voidCents)], ['Net sales (paid)', pesoA4(t.netCents)],
      ['Paid transactions', t.count], ['Cars washed', cars], ['Running balance', pesoA4(balance)]].map(function (c, i) {
      return '<div class="card' + (i === 2 ? ' main' : '') + '"><span>' + e(c[0]) + '</span><b>' + e(c[1]) + '</b></div>';
    }).join('') + '</div>';
    s += '<p class="note">Sales count only orders paid ' + (weekly ? 'within the period' : 'on this day') + '. Unpaid service orders are running and appear under Running orders with their balance, not as sales.</p>';

    s += '<div class="three"><div><h2>Sales summary</h2>' + table([{ t: 'Particulars' }, { t: 'Amount', n: true }], [
      tr(['Auto Spa services', num(pesoA4(t.serviceCents))]),
      tr(['Lounge F&B', num(pesoA4(t.foodCents))]),
      tr(['Voided sales (' + t.voidCount + ')', num(pesoA4(t.voidCents))]),
      tr([{ h: '<b>Gross sales</b>' }, { c: 'n', h: '<b>' + pesoA4(t.grossCents) + '</b>' }]),
      tr(['Less: voided', num('(' + pesoA4(t.voidCents) + ')')])
    ], tr([{ h: 'NET SALES' }, num(pesoA4(t.netCents))])) +
      (t.reviewCount ? '<p class="note">' + t.reviewCount + ' sale(s), ' + pesoA4(t.reviewCents) + ', held for review — not included.</p>' : '') + '</div>';
    s += '<div><h2>Payment methods</h2>' + table([{ t: 'Method' }, { t: 'Txns', n: true }, { t: 'Amount', n: true }, { t: '%', n: true }],
      r.payments.map(function (p) { return tr([p.method, num(counts[p.method] || 0), num(pesoA4(p.cents)), num(pct(p.cents, t.netCents))]); }),
      tr(['TOTAL', num(t.count), num(pesoA4(t.netCents)), num(t.netCents ? '100%' : '0%')])) + '</div>';
    s += '<div><h2>Sales per cashier</h2>' + table([{ t: 'Cashier' }, { t: 'Txns', n: true }, { t: 'Voided', n: true }, { t: 'Net', n: true }],
      r.cashiers.map(function (c) { return tr([c.cashier, num(c.count), num(c.voidCount ? '(' + pesoA4(c.voidCents) + ')' : '—'), num(pesoA4(c.netCents))]); }),
      tr(['TOTAL', num(t.count), num('(' + pesoA4(t.voidCents) + ')'), num(pesoA4(t.netCents))])) + '</div></div>';

    var groups = {};
    r.services.forEach(function (x) { (groups[x.group] = groups[x.group] || []).push(x); });
    var svcRows = [];
    Object.keys(groups).forEach(function (g) {
      var qty = 0, amt = 0;
      svcRows.push('<tr class="grp"><td colspan="4">' + e(g) + '</td></tr>');
      groups[g].forEach(function (x) { qty += x.count; amt += x.cents; svcRows.push(tr([x.name, num(x.count), num(pesoA4(x.cents)), num(pct(x.cents, t.netCents))])); });
      svcRows.push('<tr class="sub"><td>Subtotal</td><td class="n">' + qty + '</td><td class="n">' + pesoA4(amt) + '</td><td class="n">' + pct(amt, t.netCents) + '</td></tr>');
    });
    s += '<div class="two"><div><h2>Services availed</h2>' + table([{ t: 'Service' }, { t: 'Qty', n: true }, { t: 'Amount', n: true }, { t: '% net', n: true }], svcRows) + '</div><div>';
    if (weekly) {
      s += '<h2>Daily breakdown</h2>' + table([{ t: 'Day' }, { t: 'Txns', n: true }, { t: 'Voided', n: true }, { t: 'Net', n: true }],
        r.days.map(function (d) { return tr([d.weekday.slice(0, 3) + ' ' + shortDay(d.day).replace(/, \d{4}$/, ''), num(d.count), num(d.voidCents ? '(' + pesoA4(d.voidCents) + ')' : '—'), num(pesoA4(d.netCents))]); }),
        tr(['TOTAL', num(t.count), num('(' + pesoA4(t.voidCents) + ')'), num(pesoA4(t.netCents))]));
    }
    s += '<h2>Cars per washer</h2>' + table([{ t: 'Washer / detailer' }, { t: 'Cars', n: true }],
      r.washers.map(function (w) { return tr([w.washer, num(w.cars)]); })) +
      '<p class="note">A car washed by two washers counts for each.</p></div></div>';

    if (withDetails) {
      s += '<h2>Paid transactions</h2>' + table(
        [{ t: '#' }, { t: weekly ? 'Date / time' : 'Time' }, { t: 'Order no.' }, { t: 'Client' }, { t: 'Vehicle · plate' }, { t: 'Services' }, { t: 'Washer(s)' }, { t: 'Payment' }, { t: 'Cashier' }, { t: 'Amount', n: true }],
        paid.map(function (x, i) {
          return tr([num(i + 1), (weekly ? shortDay(x.day).replace(/, \d{4}$/, '') + ' ' : '') + clock(x.time), { c: 'id', h: e(orderNo(x)) }, x.customer || (x.kind === 'food' ? 'Walk-in (F&B)' : '—'),
            vehicle(x) || '—', serviceList(x), x.washers.join(', ') || '—', x.method + (x.reference ? ' · ' + x.reference : ''), x.cashier, num(pesoA4(x.amountCents))]);
        }), '<tr><td colspan="9">TOTAL · ' + paid.length + ' paid</td><td class="n">' + pesoA4(t.netCents) + '</td></tr>', 'reg');
    }

    s += '<h2>Running orders (unpaid — balance, not sales)</h2>' + table(
      [{ t: 'Ordered' }, { t: 'Order no.' }, { t: 'Client' }, { t: 'Vehicle · plate' }, { t: 'Services' }, { t: 'Washer(s)' }, { t: 'Cashier' }, { t: 'Balance', n: true }],
      running.map(function (x) { return tr([shortDay(x.time.slice(0, 10)).replace(/, \d{4}$/, '') + ' ' + clock(x.time), { c: 'id', h: e(x.ticket) }, x.customer || '—', vehicle(x) || '—', serviceList(x), x.washers.join(', ') || '—', x.cashier, num(pesoA4(x.balanceCents))]); }),
      running.length ? '<tr><td colspan="7">TOTAL BALANCE · ' + running.length + ' running</td><td class="n">' + pesoA4(balance) + '</td></tr>' : '', 'reg') +
      '<p class="note">Open orders saved on this device.</p>';

    if (odd.length) {
      s += '<h2>Voided and held sales</h2>' + table([{ t: 'Status' }, { t: 'Date / time' }, { t: 'Order no.' }, { t: 'Client' }, { t: 'Cashier' }, { t: 'Reason' }, { t: 'Amount', n: true }],
        odd.map(function (x) { return tr([x.status === 'VOID' ? 'Voided' : 'Held', shortDay(x.day).replace(/, \d{4}$/, '') + ' ' + clock(x.time), { c: 'id', h: e(orderNo(x)) }, x.customer || '—', x.cashier, x.note || '—', num(pesoA4(x.amountCents))]); }), '', 'reg');
    }

    s += '<div class="sign">' + [['Prepared by', who() + ' (' + roleName() + ')'], ['Checked by', ''], ['Approved by', 'Owner']].map(function (p) {
      return '<div><div class="line"></div><b>' + e(p[0]) + '</b><span>' + e(p[1]) + '</span></div>';
    }).join('') + '</div>';
    s += '<p class="foot">Generated ' + e(printedAt()) + ' from the AAS ONE POS central sales ledger (all devices). Amounts in Philippine pesos. Internal report — not an official receipt.</p>';

    var css =
      '@page{size:A4 portrait;margin:0}html,body{margin:0;padding:0}' +
      '*{box-sizing:border-box}body{font:8.5pt/1.3 Arial,Helvetica,sans-serif;color:#111;-webkit-print-color-adjust:exact;print-color-adjust:exact}' +
      // One sheet: the content is scaled down (see fitOnePage) until it fits inside 210 x 297 mm.
      '.sheet{width:210mm;padding:9mm 10mm;overflow:hidden}' +
      'header{display:flex;align-items:center;gap:10px;border-bottom:3px solid #111;padding-bottom:6px;margin-bottom:7px}header img{width:46px;height:46px;object-fit:contain}' +
      '.biz{font-size:14pt;font-weight:800;letter-spacing:.06em}.tag{color:#555;font-size:8pt}.doc{margin-left:auto;text-align:right}.title{font-size:12pt;font-weight:800;letter-spacing:.04em}' +
      '.cards{display:grid;grid-template-columns:repeat(6,1fr);gap:5px}.card{border:1px solid #bbb;border-radius:4px;padding:4px 6px}' +
      '.card span{display:block;font-size:6.8pt;color:#555;text-transform:uppercase;letter-spacing:.03em}.card b{font-size:10.5pt}.card.main{background:#111;color:#fff;border-color:#111}.card.main span{color:#ddd}' +
      'h2{font-size:8.5pt;margin:8px 0 3px;text-transform:uppercase;letter-spacing:.04em;border-bottom:1px solid #111;padding-bottom:1px}' +
      'table{width:100%;border-collapse:collapse}th{background:#eee;text-align:left;font-size:7.3pt;padding:2px 4px;border:1px solid #ccc}' +
      'td{padding:2px 4px;border:1px solid #ddd;vertical-align:top}.n{text-align:right;white-space:nowrap}' +
      'tfoot td{font-weight:800;background:#f4f4f4;border-top:2px solid #111}.grp td{font-weight:700;background:#fafafa}.sub td{font-weight:700}.none{color:#777;text-align:center}' +
      'table.reg{font-size:7.3pt}table.reg td{padding:1px 3px}.id{word-break:break-all;max-width:26mm;font-size:6.8pt}' +
      '.two{display:grid;grid-template-columns:3fr 2fr;gap:10px}.three{display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px}.note{color:#555;font-size:7.2pt;margin:2px 0}' +
      '.sign{display:grid;grid-template-columns:repeat(3,1fr);gap:22px;margin-top:22px}.sign .line{border-bottom:1px solid #111;height:22px;margin-bottom:2px}.sign span{display:block;color:#555}' +
      '.foot{margin-top:8px;color:#666;font-size:6.8pt;text-align:center}';
    return '<!DOCTYPE html><html><head><meta charset="utf-8"><title>' + e(title(r) + ' · ' + period(r)) + '</title><style>' + css + '</style></head><body>' +
      '<div class="sheet">' + s + '</div></body></html>';
  }

  // Scale the A4 sheet so everything prints on one page (297 mm tall).
  function fitOnePage(doc) {
    var sheet = doc.querySelector('.sheet');
    if (!sheet) return 1;
    var mm = 96 / 25.4, limit = 294 * mm;
    function tall(z) { sheet.style.zoom = String(z); sheet.style.width = (210 / z) + 'mm'; return sheet.getBoundingClientRect().height; }
    if (tall(1) <= limit) return 1;
    // Narrower zoom widens the columns and shortens the page, so search for the largest zoom that fits.
    var lo = 0.3, hi = 1;
    for (var i = 0; i < 10; i++) { var mid = (lo + hi) / 2; if (tall(mid) <= limit) lo = mid; else hi = mid; }
    tall(lo);
    return lo;
  }


  /* ---------- output ---------- */

  function browserPrint(markup, onePage) {
    var frame = document.createElement('iframe');
    frame.setAttribute('aria-hidden', 'true');
    // Laid out at real A4 width off screen, so the one-page fit can measure it.
    frame.style.cssText = 'position:fixed;left:-10000px;top:0;width:210mm;height:297mm;border:0;visibility:hidden';
    document.body.appendChild(frame);
    var w = frame.contentWindow;
    w.document.open(); w.document.write(markup); w.document.close();
    var go = function () {
      try { if (onePage) fitOnePage(w.document); w.focus(); w.print(); }
      finally { setTimeout(function () { frame.remove(); }, 60000); }
    };
    var img = w.document.images[0];
    if (img && !img.complete) { img.onload = img.onerror = function () { setTimeout(go, 50); }; setTimeout(go, 2500); }
    else setTimeout(go, 250);
  }
  function bridgeReady() {
    var ctl = window.AbortController ? new AbortController() : null;
    var t = setTimeout(function () { if (ctl) ctl.abort(); }, 1500);
    return fetch(BRIDGE + '/health', { cache: 'no-store', signal: ctl ? ctl.signal : undefined })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) { clearTimeout(t); return j && j.ok && j.connected ? j : null; })
      .catch(function () { clearTimeout(t); return null; });
  }
  function output(r, weekly, paper, withDetails) {
    if (paper === 'a4') {
      r.running = runningOrders(r.end);
      browserPrint(a4Html(r, weekly, withDetails), true);
      return Promise.resolve('A4 report opened in the print dialog.');
    }
    r.running = runningOrders(r.end);
    return sendSlip(slip(r, weekly, withDetails));
  }
  // 58mm: thermal printer through the bridge; the print dialog when the bridge is off or older than 2.1.
  function sendSlip(doc) {
    return bridgeReady().then(function (h) {
      if (!h) { browserPrint(slipHtml(doc)); return 'Receipt printer bridge not reachable - print dialog opened instead.'; }
      return fetch(BRIDGE + '/print-report', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(doc) })
        .then(function (res) { return res.json().catch(function () { return { ok: res.ok }; }).then(function (j) { j.status = res.status; return j; }); })
        .then(function (j) {
          if (j.ok) return '✓ Sent to receipt printer (' + (h.paperMm || 58) + 'mm).';
          if (j.status === 404) { browserPrint(slipHtml(doc)); return 'Print bridge needs update 2.1 for reports - print dialog opened instead.'; }
          throw Error(j.error || 'Printer error');
        });
    });
  }

  /* ---------- dialog ---------- */

  function open(kind) {
    if (!signedIn()) { alert('Only Owner/CFO can print sales reports.'); return; }
    var weekly = kind === 'weekly';
    var day = (document.getElementById('managerSalesDate') || {}).value || today();
    var root = document.getElementById('dialog');
    root.innerHTML = '<div class="modal-cover"><form class="modal" role="dialog" aria-modal="true" aria-label="' + (weekly ? 'Print weekly sales' : 'Print daily sales') + '">' +
      '<h2>' + (weekly ? 'PRINT WEEKLY SALES' : 'PRINT DAILY SALES') + '</h2>' +
      (weekly
        ? '<div class="field"><label for="aasRepFrom">From (Monday by default)</label><input id="aasRepFrom" type="date" required value="' + mondayOf(day) + '"></div>' +
          '<div class="field"><label for="aasRepTo">To</label><input id="aasRepTo" type="date" required value="' + addDays(mondayOf(day), 6) + '"></div>' +
          '<p class="note">Choosing a From date fills Monday–Sunday of that week. Edit To for a custom range (up to 31 days).</p>'
        : '<div class="field"><label for="aasRepFrom">Sales date</label><input id="aasRepFrom" type="date" required value="' + e(day) + '"></div>') +
      '<div class="field"><label for="aasRepPaper">Paper</label><select id="aasRepPaper"><option value="a4">A4 formal report (regular printer)</option><option value="58">58mm receipt printer</option></select></div>' +
      '<label class="note" style="display:flex;gap:8px;align-items:center"><input type="checkbox" id="aasRepDetails" checked> Include every transaction (client, vehicle, washer)</label>' +
      '<p class="note" role="status" aria-live="polite"></p>' +
      '<div class="buttons"><button class="btn gold">Print</button><button type="button" class="btn" data-action="close">Close</button></div></form></div>';
    var form = root.querySelector('form'), status = form.querySelector('[role=status]');
    var from = form.querySelector('#aasRepFrom'), to = form.querySelector('#aasRepTo');
    if (to) from.onchange = function () { if (from.value) { from.value = mondayOf(from.value); to.value = addDays(from.value, 6); } };
    form.onsubmit = function (ev) {
      ev.preventDefault();
      var button = form.querySelector('button.gold');
      var start = from.value, end = to ? to.value : from.value;
      if (!start || !end) return;
      button.disabled = true; status.textContent = 'Loading central sales ledger…';
      menuRequest(Object.assign({ action: 'salesReport', start: start, end: end }, accessFields()), accessEndpoint)
        .then(function (res) {
          var r = res.report;
          if (!r || !Array.isArray(r.days) || !Array.isArray(r.services)) throw Error('Sales report is unavailable. Refresh / Update POS.');
          status.textContent = 'Printing…';
          return output(r, weekly, form.querySelector('#aasRepPaper').value, form.querySelector('#aasRepDetails').checked);
        })
        .then(function (msg) { status.textContent = msg; })
        .catch(function (err) { status.textContent = 'Not printed: ' + err.message; })
        .finally(function () { button.disabled = false; });
    };
  }

  /* ---------- buttons on the Owner / CFO dashboard ---------- */

  function addButtons() {
    var dash = document.getElementById('managerDashboard');
    if (!dash || dash.querySelector('#aasSalesPrint') || !signedIn()) return;
    var panel = document.createElement('section');
    panel.className = 'panel'; panel.id = 'aasSalesPrint';
    panel.innerHTML = '<div class="ptitle">Sales reports</div><div class="buttons">' +
      '<button type="button" class="btn gold" data-aas-report="daily">🖨 PRINT DAILY SALES</button>' +
      '<button type="button" class="btn gold" data-aas-report="weekly">🖨 PRINT WEEKLY SALES</button></div>' +
      '<p class="note">From the central ledger: all devices and cashiers. A4 formal report or 58mm receipt printer.</p>';
    var breakdown = dash.querySelector('#managerSalesBreakdown');
    if (breakdown) breakdown.after(panel); else dash.appendChild(panel);
  }
  document.addEventListener('click', function (ev) {
    var b = ev.target.closest && ev.target.closest('[data-aas-report]');
    if (b) { ev.preventDefault(); open(b.dataset.aasReport); }
  });
  new MutationObserver(addButtons).observe(document.documentElement, { childList: true, subtree: true });
  addButtons();
  window.aasSalesReport = { open: open, slip: slip, slipHtml: slipHtml, a4Html: a4Html, fitOnePage: fitOnePage, runningOrders: runningOrders, sendSlip: sendSlip, browserPrint: browserPrint };
})();
