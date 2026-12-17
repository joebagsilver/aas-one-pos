/* AAS ONE POS — PRINT DAILY SALES / PRINT WEEKLY SALES (Owner and CFO).
 * Figures come from the central ledger (server action "salesReport"), so every device's sales are included.
 * 58mm: sent to the thermal printer through the local print bridge (POST /print-report); the bridge lays the
 * lines out for the connected printer's paper width. Without the bridge, or on A4, the browser print dialog is used.
 */
(function () {
  'use strict';
  var BRIDGE = 'http://localhost:4000';
  var BUSINESS = 'AESTHETIC AUTO SPA';
  var WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

  function e(x) { return String(x == null ? '' : x).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  // Centavos → "P1,234.50" (integer maths; never floats for money).
  function peso(cents) {
    cents = Math.round(Number(cents) || 0);
    var sign = cents < 0 ? '-' : '', abs = Math.abs(cents);
    return sign + 'P' + String(Math.floor(abs / 100)).replace(/\B(?=(\d{3})+(?!\d))/g, ',') + '.' + String(abs % 100).padStart(2, '0');
  }
  function signedIn() { return typeof access !== 'undefined' && access && (access.role === 'owner' || access.role === 'cfo'); }
  function today() { return typeof manilaDay === 'function' ? manilaDay() : new Date().toISOString().slice(0, 10); }
  function parseDay(s) { var p = s.split('-').map(Number); return new Date(Date.UTC(p[0], p[1] - 1, p[2])); }
  function fmtDay(d) { return d.toISOString().slice(0, 10); }
  function addDays(s, n) { var d = parseDay(s); d.setUTCDate(d.getUTCDate() + n); return fmtDay(d); }
  function mondayOf(s) { var d = parseDay(s); return addDays(s, -((d.getUTCDay() + 6) % 7)); }
  function longDay(s) { return parseDay(s).toLocaleDateString('en-PH', { timeZone: 'UTC', weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' }); }
  function shortDay(s) { return parseDay(s).toLocaleDateString('en-PH', { timeZone: 'UTC', month: 'short', day: 'numeric', year: 'numeric' }); }
  function clock(iso) { try { return new Date(iso).toLocaleTimeString('en-PH', { timeZone: 'Asia/Manila', hour: 'numeric', minute: '2-digit' }); } catch (x) { return ''; } }
  function printedAt() { return new Date().toLocaleString('en-PH', { timeZone: 'Asia/Manila', month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit' }); }

  /* ---------- report → printable lines (shared by thermal, 58mm browser and A4) ---------- */

  function summary(L, t) {
    L.push({ head: 'SALES SUMMARY' });
    L.push({ row: ['Gross sales', peso(t.grossCents)], bold: true });
    L.push({ row: ['Voided sales (' + t.voidCount + ')', t.voidCents ? '-' + peso(t.voidCents) : peso(0)] });
    L.push({ rule: '=' });
    L.push({ row: ['NET SALES', peso(t.netCents)], bold: true });
    L.push({ rule: '=' });
    L.push({ row: ['Transactions (paid)', String(t.count)] });
    L.push({ row: ['Auto Spa', peso(t.serviceCents)] });
    L.push({ row: ['Lounge F&B', peso(t.foodCents)] });
    if (t.reviewCount) L.push({ row: ['Held for review (' + t.reviewCount + ')', peso(t.reviewCents)] }, { text: 'Held sales failed a price/data check and are not in the totals until corrected.' });
  }
  function payments(L, r) {
    L.push({ rule: '-' }, { head: 'PAYMENT METHODS (NET)' });
    r.payments.forEach(function (p) { L.push({ row: [p.method, peso(p.cents)] }); });
  }
  function cashiers(L, r) {
    L.push({ rule: '-' }, { head: 'SALES PER CASHIER' });
    if (!r.cashiers.length) L.push({ text: 'No sales.' });
    r.cashiers.forEach(function (c) {
      L.push({ row: [c.cashier + ' (' + c.count + ')', peso(c.netCents)], bold: true });
      if (c.voidCount) L.push({ row: ['  voided ' + c.voidCount, '-' + peso(c.voidCents)] });
    });
  }
  function exceptions(L, r) {
    var odd = r.transactions.filter(function (t) { return t.status !== 'PAID'; });
    if (!odd.length) return;
    L.push({ rule: '-' }, { head: 'VOIDED / HELD SALES' });
    odd.forEach(function (t) {
      L.push({ row: [t.status + ' ' + t.receipt, peso(t.amountCents)] });
      L.push({ text: '  ' + (t.day !== r.start || r.start !== r.end ? shortDay(t.day) + ' ' : '') + clock(t.time) + ' - ' + t.cashier + (t.note ? ' - ' + t.note : '') });
    });
  }
  function details(L, r) {
    L.push({ rule: '-' }, { head: 'TRANSACTION DETAILS' });
    var paid = r.transactions.filter(function (t) { return t.status === 'PAID'; });
    if (!paid.length) L.push({ text: 'No paid transactions.' });
    paid.forEach(function (t) {
      L.push({ row: [clock(t.time) + ' ' + t.receipt, peso(t.amountCents)] });
      L.push({ text: '  ' + t.method + ' - ' + t.cashier + ' - ' + (t.kind === 'food' ? 'F&B' : 'Auto Spa') });
    });
  }
  function footer(L) { L.push({ rule: '-' }, { text: 'Printed ' + printedAt() + ' by ' + (access && access.name || ''), center: true }, { text: 'End of report', center: true }); }

  function dailyDoc(r, withDetails) {
    var L = [];
    summary(L, r.totals); payments(L, r); cashiers(L, r); exceptions(L, r);
    if (withDetails) details(L, r);
    footer(L);
    return { title: 'DAILY SALES REPORT', subtitle: longDay(r.start), lines: L };
  }
  function weeklyDoc(r, withDetails) {
    var L = [{ head: 'DAILY BREAKDOWN (NET)' }];
    r.days.forEach(function (d) {
      L.push({ row: [d.weekday.slice(0, 3) + ' ' + shortDay(d.day).replace(/, \d{4}$/, '') + ' (' + d.count + ')', peso(d.netCents)] });
      if (d.voidCount) L.push({ row: ['  voided ' + d.voidCount, '-' + peso(d.voidCents)] });
    });
    L.push({ rule: '-' });
    summary(L, r.totals); payments(L, r); cashiers(L, r); exceptions(L, r);
    if (withDetails) details(L, r);
    footer(L);
    return { title: 'WEEKLY SALES REPORT', subtitle: shortDay(r.start) + ' to ' + shortDay(r.end), lines: L };
  }

  /* ---------- output ---------- */

  function html(doc, paper) {
    var a4 = paper === 'a4';
    var css = a4
      ? '@page{size:A4;margin:14mm}body{font:11pt/1.45 Arial,Helvetica,sans-serif;color:#000;max-width:150mm;margin:0 auto}h1{font-size:15pt}'
      : '@page{size:58mm auto;margin:0}body{font:9pt/1.3 "Courier New",monospace;color:#000;width:48mm;margin:0 auto;padding:2mm 0}h1{font-size:11pt}';
    var body = doc.lines.map(function (l) {
      if (l.rule) return '<hr class="' + (l.rule === '=' ? 'd' : '') + '">';
      if (l.head) return '<h2>' + e(l.head) + '</h2>';
      if (l.row) return '<div class="r' + (l.bold ? ' b' : '') + '"><span>' + e(l.row[0]) + '</span><span>' + e(l.row[1]) + '</span></div>';
      return '<p' + (l.center ? ' class="c"' : '') + '>' + e(l.text) + '</p>';
    }).join('');
    return '<!DOCTYPE html><html><head><meta charset="utf-8"><title>' + e(doc.title) + '</title><style>' + css +
      'h1,h2,p{margin:0}.top{text-align:center;margin-bottom:4px}h1{margin-top:2px}h2{font-size:1em;margin-top:6px}' +
      '.r{display:flex;justify-content:space-between;gap:8px}.r span:last-child{white-space:nowrap;text-align:right}.b{font-weight:700}' +
      'hr{border:0;border-top:1px dashed #000;margin:4px 0}hr.d{border-top:2px solid #000}.c{text-align:center}</style></head><body>' +
      '<div class="top"><b>' + BUSINESS + '</b><h1>' + e(doc.title) + '</h1><p>' + e(doc.subtitle) + '</p></div><hr class="d">' + body + '</body></html>';
  }
  function browserPrint(doc, paper) {
    var frame = document.createElement('iframe');
    frame.setAttribute('aria-hidden', 'true');
    frame.style.cssText = 'position:fixed;right:0;bottom:0;width:0;height:0;border:0';
    document.body.appendChild(frame);
    var w = frame.contentWindow;
    w.document.open(); w.document.write(html(doc, paper)); w.document.close();
    setTimeout(function () {
      try { w.focus(); w.print(); } finally { setTimeout(function () { frame.remove(); }, 60000); }
    }, 250);
  }
  function bridgeReady() {
    var ctl = window.AbortController ? new AbortController() : null;
    var t = setTimeout(function () { if (ctl) ctl.abort(); }, 1500);
    return fetch(BRIDGE + '/health', { cache: 'no-store', signal: ctl ? ctl.signal : undefined })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) { clearTimeout(t); return j && j.ok && j.connected ? j : null; })
      .catch(function () { clearTimeout(t); return null; });
  }
  // Resolves to a status line. Thermal first; the browser dialog when the bridge is off or too old for reports.
  function output(doc, paper) {
    if (paper === 'a4') { browserPrint(doc, 'a4'); return Promise.resolve('A4 print dialog opened.'); }
    return bridgeReady().then(function (h) {
      if (!h) { browserPrint(doc, '58'); return 'Receipt printer bridge not reachable - print dialog opened instead.'; }
      return fetch(BRIDGE + '/print-report', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(doc) })
        .then(function (r) { return r.json().catch(function () { return { ok: r.ok, status: r.status }; }).then(function (j) { j.status = r.status; return j; }); })
        .then(function (j) {
          if (j.ok) return '✓ Sent to receipt printer (' + (h.paperMm || 58) + 'mm).';
          if (j.status === 404) { browserPrint(doc, '58'); return 'Print bridge needs update 2.1 for reports - print dialog opened instead.'; }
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
      '<div class="field"><label for="aasRepPaper">Paper</label><select id="aasRepPaper"><option value="58">58mm receipt printer</option><option value="a4">A4 / regular printer</option></select></div>' +
      '<label class="note" style="display:flex;gap:8px;align-items:center"><input type="checkbox" id="aasRepDetails"' + (weekly ? '' : ' checked') + '> Include transaction details</label>' +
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
          if (!r || !Array.isArray(r.days)) throw Error('Sales report is unavailable. Refresh / Update POS.');
          var withDetails = form.querySelector('#aasRepDetails').checked;
          status.textContent = 'Printing…';
          return output(weekly ? weeklyDoc(r, withDetails) : dailyDoc(r, withDetails), form.querySelector('#aasRepPaper').value);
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
      '<p class="note">From the central ledger: all devices and cashiers. 58mm receipt printer or A4.</p>';
    var breakdown = dash.querySelector('#managerSalesBreakdown');
    if (breakdown) breakdown.after(panel); else dash.appendChild(panel);
  }
  document.addEventListener('click', function (ev) {
    var b = ev.target.closest && ev.target.closest('[data-aas-report]');
    if (b) { ev.preventDefault(); open(b.dataset.aasReport); }
  });
  new MutationObserver(addButtons).observe(document.documentElement, { childList: true, subtree: true });
  addButtons();
  window.aasSalesReport = { open: open, dailyDoc: dailyDoc, weeklyDoc: weeklyDoc, html: html };
})();
