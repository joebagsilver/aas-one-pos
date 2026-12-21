/* AAS ONE POS — Delete test sales (Owner only).
 * Billing gets a "Delete test sales" button for the Owner. It lists the paid sales of a chosen day from the
 * central ledger (all devices) plus any not yet synced from this device. The ticked sales are removed from the
 * ledger after the Owner re-enters the Owner password; the server keeps a full copy in its deleted-sales log.
 * The same sales and their paid orders are then removed from this device, so Billing no longer shows them.
 */
(function () {
  'use strict';
  function owner() { return typeof access !== 'undefined' && access && access.role === 'owner'; }
  function e(x) { return String(x == null ? '' : x).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  function peso(c) { return typeof php === 'function' ? php((Number(c) || 0) / 100) : (c / 100).toFixed(2); }
  function day(iso) { return typeof localDate === 'function' ? localDate(iso) : String(iso).slice(0, 10); }
  function clock(iso) { try { return new Date(iso).toLocaleTimeString('en-PH', { timeZone: 'Asia/Manila', hour: 'numeric', minute: '2-digit' }); } catch (x) { return ''; } }

  function localSales(d) {
    var out = [];
    (db.sales || []).forEach(function (s) { if (day(s.createdAt) === d) out.push({ id: s.id, kind: 'service', receipt: s.receiptNo, ticket: s.ticketNo, customer: s.customerName, plate: s.plate, vehicle: s.model, time: s.createdAt, amountCents: Math.round((Number(s.total) || 0) * 100), status: s.voidedAt ? 'VOID' : 'PAID', synced: !!s.postedAt }); });
    ((db.operations && db.operations.food) || []).forEach(function (s) { if (day(s.createdAt) === d) out.push({ id: s.id, kind: 'food', receipt: s.receiptNo, ticket: '', customer: s.customerName || 'F&B', plate: '', vehicle: '', time: s.createdAt, amountCents: Math.round((Number(s.total) || 0) * 100), status: s.voidedAt ? 'VOID' : 'PAID', synced: !!s.postedAt }); });
    return out;
  }
  // Same rule as the server: only a sale whose client name carries the word TEST is a test sale.
  function isTest(t) { return /(^|[^A-Za-z0-9])TEST([^A-Za-z0-9]|$)/i.test(String(t.customer || '')); }
  function removeLocal(kind, id) {
    if (kind === 'service') {
      var sale = (db.sales || []).find(function (s) { return s.id === id; });
      db.sales = (db.sales || []).filter(function (s) { return s.id !== id; });
      if (sale) db.tickets = (db.tickets || []).filter(function (t) { return !(t.saleId === id || (sale.ticketId && t.id === sale.ticketId)); });
    } else if (db.operations && db.operations.food) {
      db.operations.food = db.operations.food.filter(function (s) { return s.id !== id; });
    }
  }

  function open() {
    if (!owner()) { alert('Only the Owner can delete test sales.'); return; }
    var root = document.getElementById('dialog');
    var today = typeof manilaDay === 'function' ? manilaDay() : new Date().toISOString().slice(0, 10);
    root.innerHTML = '<div class="modal-cover"><form class="modal" role="dialog" aria-modal="true" aria-label="Delete test sales" style="max-width:720px">' +
      '<h2>Delete test sales</h2><p class="note">Only test sales can be deleted: the client name must contain the word <b>TEST</b>. Genuine sales cannot be deleted; void them instead. Deleted sales disappear from Billing, sales totals and reports; the server keeps a hidden copy for audit.</p>' +
      '<div class="field"><label for="aasDelDay">Paid on</label><input id="aasDelDay" type="date" value="' + today + '"></div>' +
      '<div id="aasDelList" class="stack"><p class="note">Loading…</p></div>' +
      '<div class="field"><label for="aasDelReason">Reason</label><input id="aasDelReason" value="Test transaction" minlength="5" maxlength="150" required></div>' +
      '<div class="field"><label for="aasDelPw">Owner password</label><input id="aasDelPw" type="password" autocomplete="off" required></div>' +
      '<p class="note" role="status" aria-live="polite"></p>' +
      '<div class="buttons"><button class="btn danger">Delete selected</button><button type="button" class="btn" data-action="close">Close</button></div></form></div>';
    var form = root.querySelector('form'), list = form.querySelector('#aasDelList'), status = form.querySelector('[role=status]');
    var rows = [];
    function load() {
      var d = form.querySelector('#aasDelDay').value;
      list.innerHTML = '<p class="note">Loading…</p>';
      var local = localSales(d);
      menuRequest(Object.assign({ action: 'salesReport', start: d, end: d }, accessFields()), accessEndpoint)
        .then(function (res) { return res.report.transactions; }, function () { return []; })
        .then(function (server) {
          var seen = {};
          rows = server.map(function (t) { seen[t.id] = 1; return Object.assign({ synced: true }, t); });
          local.forEach(function (l) { if (!seen[l.id]) rows.push(l); });
          rows.sort(function (a, b) { return String(a.time).localeCompare(String(b.time)); });
          list.innerHTML = rows.length ? rows.map(function (t, i) {
            var test = isTest(t);
            return '<label class="line" style="gap:10px;align-items:flex-start;cursor:' + (test ? 'pointer' : 'not-allowed') + (test ? '' : ';opacity:.6') + '"><input type="checkbox" data-row="' + i + '"' + (test ? '' : ' disabled') + ' style="width:22px;height:22px;margin-top:2px">' +
              '<span style="flex:1"><b>' + e(t.customer || '—') + '</b> · ' + e([t.vehicle, t.plate].filter(Boolean).join(' ')) +
              '<small style="display:block">' + e(clock(t.time)) + ' · ' + e(t.ticket || t.receipt) + ' · ' + (t.kind === 'food' ? 'F&B' : 'Auto Spa') +
              (t.status !== 'PAID' ? ' · ' + e(t.status) : '') + (t.synced ? '' : ' · not yet synced') + (test ? '' : ' · genuine sale: void instead') + '</small></span><b>' + peso(t.amountCents) + '</b></label>';
          }).join('') : '<p class="note">No sales on this day.</p>';
        });
    }
    form.querySelector('#aasDelDay').onchange = load;
    load();
    form.onsubmit = function (ev) {
      ev.preventDefault();
      var picked = [].slice.call(list.querySelectorAll('input:checked')).map(function (c) { return rows[+c.dataset.row]; }).filter(isTest);
      var reason = form.querySelector('#aasDelReason').value.trim(), pw = form.querySelector('#aasDelPw');
      if (!picked.length) { status.textContent = 'Tick the test sales to delete.'; return; }
      if (reason.length < 5) { status.textContent = 'Enter a reason of at least five characters.'; return; }
      var total = picked.reduce(function (n, t) { return n + (t.amountCents || 0); }, 0);
      if (!confirm('Delete ' + picked.length + ' test sale(s) totalling ' + peso(total) + '?\n\n' +
        picked.map(function (t) { return '• ' + (t.customer || '—') + ' ' + (t.plate || '') + ' ' + peso(t.amountCents); }).join('\n') +
        '\n\nThey will no longer count in sales or reports. This cannot be undone.')) return;
      var button = form.querySelector('button.danger'), secret = pw.value;
      pw.value = ''; button.disabled = true; status.textContent = 'Deleting…';
      var done = 0, failed = [];
      picked.reduce(function (p, t) {
        return p.then(function () {
          var server = t.synced ? menuRequest({ action: 'deleteTestSale', pin: secret, kind: t.kind, saleId: t.id, reason: reason }, accessEndpoint) : Promise.resolve({ deleted: false });
          return server.then(function () { removeLocal(t.kind, t.id); done++; }, function (err) { failed.push((t.customer || t.receipt) + ': ' + err.message); });
        });
      }, Promise.resolve()).then(function () {
        if (typeof trace === 'function' && done) trace('TEST_SALES_DELETED', null, done + ' sale(s) · ' + reason);
        if (typeof persist === 'function') persist();
        if (typeof render === 'function') render();
        status.textContent = (done ? '✓ Deleted ' + done + ' sale(s).' : '') + (failed.length ? ' Not deleted: ' + failed.join('; ') : '');
        button.disabled = false;
        if (done) load();
      });
    };
  }

  function addButton() {
    if (!owner()) return;
    var c = document.getElementById('content');
    if (!c || c.querySelector('[data-aas-del-test]')) return;
    var h = c.querySelector('h1');
    if (!h || h.textContent.trim() !== 'Billing') return;
    var bar = c.querySelector('.buttons');
    if (!bar) return;
    var b = document.createElement('button');
    b.type = 'button'; b.className = 'btn danger'; b.dataset.aasDelTest = '1'; b.textContent = '🗑 Delete test sales';
    bar.appendChild(b);
  }
  document.addEventListener('click', function (ev) {
    var b = ev.target.closest && ev.target.closest('[data-aas-del-test]');
    if (b) { ev.preventDefault(); open(); }
  });
  new MutationObserver(addButton).observe(document.documentElement, { childList: true, subtree: true });
  addButton();
})();
