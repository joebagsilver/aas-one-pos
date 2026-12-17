/* AAS ONE POS — CLOSE DRAWER (end-of-day cash closing).
 * Cashier, CFO or Owner counts the drawer by bill and coin. The server works out the expected cash from the
 * central ledger (opening float + cash sales of the day, voids excluded - cash paid out), saves the closing
 * with who closed it and when, and returns over / short. Cashiers count blind: the expected amount is shown
 * only after the count is saved. The closing prints on the 58mm receipt printer or on A4 with sign-off lines.
 */
(function () {
  'use strict';
  var DENOMS = [[100000, '₱1,000'], [50000, '₱500'], [20000, '₱200'], [10000, '₱100'], [5000, '₱50'], [2000, '₱20'],
    [1000, '₱10 coin'], [500, '₱5 coin'], [100, '₱1 coin'], [25, '25¢ coin']];

  function e(x) { return String(x == null ? '' : x).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  function money(cents, sign) {
    cents = Math.round(Number(cents) || 0);
    var neg = cents < 0 ? '-' : '', abs = Math.abs(cents);
    return neg + sign + String(Math.floor(abs / 100)).replace(/\B(?=(\d{3})+(?!\d))/g, ',') + '.' + String(abs % 100).padStart(2, '0');
  }
  function peso(c) { return money(c, '₱'); }
  function pesoP(c) { return money(c, 'P'); }
  function toCents(v) { var n = Number(v); return Number.isFinite(n) && n >= 0 ? Math.round(n * 100) : NaN; }
  function signedIn() { return typeof access !== 'undefined' && access && ['owner', 'cfo', 'cashier'].indexOf(access.role) !== -1; }
  function manager() { return access && (access.role === 'owner' || access.role === 'cfo'); }
  function today() { return typeof manilaDay === 'function' ? manilaDay() : new Date().toISOString().slice(0, 10); }
  function longDay(s) { var p = s.split('-').map(Number); return new Date(Date.UTC(p[0], p[1] - 1, p[2])).toLocaleDateString('en-PH', { timeZone: 'UTC', weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' }); }
  function when(iso) { try { return new Date(iso).toLocaleString('en-PH', { timeZone: 'Asia/Manila', month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit' }); } catch (x) { return iso; } }
  function verdict(v) { return v === 0 ? 'BALANCED' : v > 0 ? 'OVER' : 'SHORT'; }
  function fields() { return typeof deviceFields === 'function' ? deviceFields() : accessFields(); }

  /* ---------- printing ---------- */

  function slipDoc(c) {
    var L = [{ row: ['Closed by', c.closedBy] }, { row: ['Closed at', when(c.closedAt)] }, { rule: '-' }, { head: 'CASH COUNT' }];
    DENOMS.forEach(function (d) { var n = c.denominations[String(d[0])]; if (n) L.push({ row: [d[1].replace('₱', 'P').replace('¢', 'c') + ' x ' + n, pesoP(d[0] * n)] }); });
    L.push({ row: ['TOTAL COUNTED', pesoP(c.countedCents)], bold: true }, { rule: '-' }, { head: 'EXPECTED CASH' },
      { row: ['Opening float', pesoP(c.openingFloatCents)] }, { row: ['Cash sales', pesoP(c.cashSalesCents)] },
      { row: ['Less paid out', '-' + pesoP(c.payoutsCents)] });
    if (c.payoutsNote) L.push({ text: '  ' + c.payoutsNote });
    L.push({ row: ['EXPECTED IN DRAWER', pesoP(c.expectedCents)], bold: true }, { rule: '=' },
      { row: [verdict(c.varianceCents), pesoP(c.varianceCents)], bold: true }, { rule: '=' }, { head: 'NON-CASH (CHECK IN APPS)' });
    ['GCash', 'Maya', 'Card'].forEach(function (m) { L.push({ row: [m, pesoP(c.payments[m] || 0)] }); });
    L.push({ row: ['Paid sales', String(c.salesCount)] });
    if (c.notes) L.push({ rule: '-' }, { text: 'Notes: ' + c.notes });
    L.push({ rule: '-' }, { text: ' ' }, { text: '______________________' }, { text: 'Cashier' }, { text: ' ' }, { text: '______________________' }, { text: 'Checked by (Owner/CFO)' });
    return { title: 'DRAWER CLOSING', subtitle: longDay(c.day), lines: L };
  }

  function a4(c) {
    var logo = new URL('img/logo.png', location.href).href, v = c.varianceCents;
    var count = DENOMS.map(function (d) { var n = c.denominations[String(d[0])] || 0; return '<tr><td>' + e(d[1]) + '</td><td class="n">' + n + '</td><td class="n">' + peso(d[0] * n) + '</td></tr>'; }).join('');
    var css = '@page{size:A4 portrait;margin:0}*{box-sizing:border-box}body{margin:0;font:10pt/1.4 Arial,Helvetica,sans-serif;color:#111}' +
      '.sheet{width:210mm;padding:14mm 16mm}header{display:flex;align-items:center;gap:12px;border-bottom:3px solid #111;padding-bottom:8px;margin-bottom:12px}' +
      'header img{width:52px;height:52px;object-fit:contain}.biz{font-size:15pt;font-weight:800;letter-spacing:.06em}.doc{margin-left:auto;text-align:right}.title{font-size:13pt;font-weight:800}' +
      'h2{font-size:10pt;text-transform:uppercase;letter-spacing:.04em;border-bottom:1px solid #111;margin:14px 0 4px}table{width:100%;border-collapse:collapse}' +
      'th,td{border:1px solid #ccc;padding:4px 6px}th{background:#eee;text-align:left}.n{text-align:right;white-space:nowrap}tfoot td,.t td{font-weight:800;background:#f4f4f4}' +
      '.two{display:grid;grid-template-columns:1fr 1fr;gap:16px}.big{border:2px solid #111;border-radius:6px;padding:10px 14px;margin-top:12px;display:flex;justify-content:space-between;font-size:14pt;font-weight:800}' +
      '.short{background:#ffe9e9}.over{background:#fff7dd}.ok{background:#eaf7ea}.meta td:first-child{width:38%;color:#555}' +
      '.sign{display:grid;grid-template-columns:repeat(3,1fr);gap:24px;margin-top:40px}.sign .line{border-bottom:1px solid #111;height:30px;margin-bottom:3px}.sign span{display:block;color:#555}' +
      '.foot{margin-top:16px;color:#666;font-size:8pt;text-align:center}';
    var body = '<header><img src="' + e(logo) + '" alt=""><div><div class="biz">AESTHETIC AUTO SPA</div><div>Premium Wash and Auto Detailing</div></div>' +
      '<div class="doc"><div class="title">DRAWER CLOSING REPORT</div><div>' + e(longDay(c.day)) + '</div></div></header>' +
      '<table class="meta"><tr><td>Closed by</td><td>' + e(c.closedBy) + ' (' + e(c.role) + ')</td></tr><tr><td>Closed at</td><td>' + e(when(c.closedAt)) + '</td></tr>' +
      '<tr><td>Paid sales in the day</td><td>' + c.salesCount + '</td></tr></table>' +
      '<div class="two"><div><h2>Cash count</h2><table><thead><tr><th>Denomination</th><th class="n">Pieces</th><th class="n">Amount</th></tr></thead><tbody>' + count +
      '</tbody><tfoot><tr><td colspan="2">TOTAL COUNTED</td><td class="n">' + peso(c.countedCents) + '</td></tr></tfoot></table></div>' +
      '<div><h2>Expected cash</h2><table><tbody><tr><td>Opening float</td><td class="n">' + peso(c.openingFloatCents) + '</td></tr>' +
      '<tr><td>Add: cash sales (central ledger)</td><td class="n">' + peso(c.cashSalesCents) + '</td></tr>' +
      '<tr><td>Less: cash paid out' + (c.payoutsNote ? '<br><small>' + e(c.payoutsNote) + '</small>' : '') + '</td><td class="n">(' + peso(c.payoutsCents) + ')</td></tr>' +
      '<tr class="t"><td>EXPECTED IN DRAWER</td><td class="n">' + peso(c.expectedCents) + '</td></tr>' +
      '<tr><td>Actual counted</td><td class="n">' + peso(c.countedCents) + '</td></tr></tbody></table>' +
      '<div class="big ' + (v < 0 ? 'short' : v > 0 ? 'over' : 'ok') + '"><span>' + verdict(v) + '</span><span>' + peso(v) + '</span></div>' +
      '<h2>Non-cash payments (check in apps)</h2><table><tbody>' + ['GCash', 'Maya', 'Card'].map(function (m) { return '<tr><td>' + m + '</td><td class="n">' + peso(c.payments[m] || 0) + '</td></tr>'; }).join('') +
      '</tbody></table></div></div>' + (c.notes ? '<h2>Notes</h2><p>' + e(c.notes) + '</p>' : '') +
      '<div class="sign"><div><div class="line"></div><b>Counted by</b><span>' + e(c.closedBy) + '</span></div><div><div class="line"></div><b>Checked by</b><span>Owner / CFO</span></div><div><div class="line"></div><b>Received by</b><span>&nbsp;</span></div></div>' +
      '<p class="foot">AAS ONE POS · drawer closing #' + c.id + ' · cash sales from the central sales ledger (all devices), voided sales excluded.</p>';
    return '<!DOCTYPE html><html><head><meta charset="utf-8"><title>Drawer closing ' + e(c.day) + '</title><style>' + css + '</style></head><body><div class="sheet">' + body + '</div></body></html>';
  }

  function print(c, paper, status) {
    var R = window.aasSalesReport;
    if (!R) { status.textContent = 'Printing is unavailable. Refresh / Update POS.'; return; }
    if (paper === 'a4') { R.browserPrint(a4(c), true); status.textContent = 'A4 closing report opened in the print dialog.'; return; }
    status.textContent = 'Printing…';
    R.sendSlip(slipDoc(c)).then(function (m) { status.textContent = m; }, function (err) { status.textContent = 'Not printed: ' + err.message; });
  }

  /* ---------- result ---------- */

  function showResult(root, c) {
    var v = c.varianceCents;
    root.innerHTML = '<div class="modal-cover"><div class="modal" role="dialog" aria-modal="true" aria-label="Drawer closed" style="max-width:560px">' +
      '<h2>Drawer closed · ' + e(longDay(c.day)) + '</h2>' +
      '<div class="line"><span>Opening float</span><b>' + peso(c.openingFloatCents) + '</b></div>' +
      '<div class="line"><span>Cash sales (all devices)</span><b>' + peso(c.cashSalesCents) + '</b></div>' +
      '<div class="line"><span>Less cash paid out</span><b>-' + peso(c.payoutsCents) + '</b></div>' +
      '<div class="line"><span><b>Expected in drawer</b></span><b>' + peso(c.expectedCents) + '</b></div>' +
      '<div class="line"><span><b>Counted</b></span><b>' + peso(c.countedCents) + '</b></div>' +
      '<div class="line" style="font-size:22px;padding:10px 0;color:' + (v < 0 ? '#ff9b9b' : v > 0 ? '#ffd24b' : '#9be39b') + '"><b>' + verdict(v) + '</b><b>' + peso(v) + '</b></div>' +
      '<p class="note">GCash ' + peso(c.payments.GCash || 0) + ' · Maya ' + peso(c.payments.Maya || 0) + ' · Card ' + peso(c.payments.Card || 0) + ' — check these in the apps.</p>' +
      '<p class="note" role="status" aria-live="polite">Saved as closing #' + c.id + ' by ' + e(c.closedBy) + '.</p>' +
      '<div class="buttons"><button class="btn gold" data-aas-drawer-print="58">🖨 Print 58mm</button><button class="btn" data-aas-drawer-print="a4">🖨 Print A4</button>' +
      '<button class="btn" data-action="close">Done</button></div></div></div>';
    root.querySelectorAll('[data-aas-drawer-print]').forEach(function (b) {
      b.onclick = function () { print(c, b.dataset.aasDrawerPrint, root.querySelector('[role=status]')); };
    });
  }

  /* ---------- count dialog ---------- */

  function open() {
    if (!signedIn()) { alert('Sign in to close the drawer.'); return; }
    var root = document.getElementById('dialog'), mgr = manager();
    var rows = DENOMS.map(function (d) {
      return '<div class="line" style="gap:10px"><label for="aasDen' + d[0] + '" style="flex:1">' + e(d[1]) + '</label>' +
        '<input id="aasDen' + d[0] + '" data-den="' + d[0] + '" type="number" inputmode="numeric" min="0" step="1" placeholder="0" style="width:90px;min-height:40px;text-align:right">' +
        '<b data-sub="' + d[0] + '" style="width:110px;text-align:right">₱0.00</b></div>';
    }).join('');
    root.innerHTML = '<div class="modal-cover"><form class="modal" role="dialog" aria-modal="true" aria-label="Close drawer" style="max-width:600px;max-height:92vh;overflow:auto">' +
      '<h2>CLOSE DRAWER</h2><p class="note">Count all cash in the drawer, including the opening float.' + (mgr ? '' : ' The expected amount is shown after you save.') + '</p>' +
      '<div class="field"><label for="aasDrDay">Business day</label><input id="aasDrDay" type="date" value="' + today() + '"' + (mgr ? '' : ' readonly') + '></div>' +
      '<div class="field"><label for="aasDrFloat">Opening float (₱)</label><input id="aasDrFloat" type="number" min="0" step="0.01" inputmode="decimal" placeholder="0.00"></div>' +
      '<div class="stack" style="gap:4px">' + rows + '</div>' +
      '<div class="line" style="font-size:20px;margin-top:6px"><b>Total counted</b><b id="aasDrTotal">₱0.00</b></div>' +
      '<div class="field"><label for="aasDrOut">Cash paid out from drawer today (₱)</label><input id="aasDrOut" type="number" min="0" step="0.01" inputmode="decimal" placeholder="0.00"></div>' +
      '<div class="field"><label for="aasDrOutNote">What was paid out</label><input id="aasDrOutNote" maxlength="200" placeholder="e.g. ice, water, supplies"></div>' +
      '<div class="field"><label for="aasDrNotes">Notes</label><input id="aasDrNotes" maxlength="500"></div>' +
      '<p class="note" role="status" aria-live="polite"></p>' +
      '<div class="buttons"><button class="btn gold">Save closing</button>' + (mgr ? '<button type="button" class="btn" id="aasDrHistory">View closings for this day</button>' : '') +
      '<button type="button" class="btn" data-action="close">Cancel</button></div></form></div>';
    var form = root.querySelector('form'), status = form.querySelector('[role=status]');
    function counted() {
      var total = 0;
      form.querySelectorAll('[data-den]').forEach(function (i) {
        var n = i.value === '' ? 0 : Number(i.value), d = Number(i.dataset.den);
        var ok = Number.isInteger(n) && n >= 0;
        form.querySelector('[data-sub="' + d + '"]').textContent = ok ? peso(d * n) : '—';
        if (ok) total += d * n;
      });
      form.querySelector('#aasDrTotal').textContent = peso(total);
      return total;
    }
    form.addEventListener('input', counted);
    var hist = form.querySelector('#aasDrHistory');
    if (hist) hist.onclick = function () { history(form.querySelector('#aasDrDay').value); };
    form.onsubmit = function (ev) {
      ev.preventDefault();
      var counts = {}, bad = false;
      form.querySelectorAll('[data-den]').forEach(function (i) {
        if (i.value === '') return;
        var n = Number(i.value);
        if (!Number.isInteger(n) || n < 0) bad = true; else if (n) counts[i.dataset.den] = n;
      });
      var fl = form.querySelector('#aasDrFloat').value, out = form.querySelector('#aasDrOut').value, note = form.querySelector('#aasDrOutNote').value.trim();
      if (bad) { status.textContent = 'Bill and coin pieces must be whole numbers.'; return; }
      if ((fl && isNaN(toCents(fl))) || (out && isNaN(toCents(out)))) { status.textContent = 'Check the float and paid-out amounts.'; return; }
      if (out && Number(out) > 0 && note.length < 3) { status.textContent = 'Say what the cash paid out was for.'; return; }
      if (!confirm('Save the drawer closing with ' + peso(counted()) + ' counted?')) return;
      var button = form.querySelector('button.gold');
      button.disabled = true; status.textContent = 'Syncing sales, then saving…';
      var sync = typeof drainQueue === 'function' ? Promise.resolve(drainQueue()).catch(function () {}) : Promise.resolve();
      sync.then(function () {
        var waiting = typeof queued === 'function' ? queued().filter(function (q) { return q.kind === 'service' || q.kind === 'food'; }).length : 0;
        if (waiting && !confirm(waiting + ' sale(s) on this device have not synced yet and will not be in the expected cash. Save anyway?')) throw Error('Not saved. Connect to the internet and try again.');
        return menuRequest(Object.assign({ action: 'closeDrawer', day: form.querySelector('#aasDrDay').value, openingFloat: fl === '' ? 0 : Number(fl),
          payouts: out === '' ? 0 : Number(out), payoutsNote: note, notes: form.querySelector('#aasDrNotes').value.trim(), denominations: counts }, fields()), accessEndpoint);
      }).then(function (res) {
        if (typeof trace === 'function') trace('DRAWER_CLOSED', null, res.closing.day + ' · counted ' + peso(res.closing.countedCents) + ' · ' + verdict(res.closing.varianceCents) + ' ' + peso(res.closing.varianceCents));
        if (typeof persist === 'function') persist();
        showResult(root, res.closing);
      }).catch(function (err) { status.textContent = err.message; button.disabled = false; });
    };
  }

  function history(day) {
    var root = document.getElementById('dialog');
    menuRequest(Object.assign({ action: 'drawerClosings', day: day }, accessFields()), accessEndpoint).then(function (res) {
      root.innerHTML = '<div class="modal-cover"><div class="modal" role="dialog" aria-modal="true" aria-label="Drawer closings" style="max-width:600px">' +
        '<h2>Drawer closings · ' + e(longDay(day)) + '</h2>' +
        (res.closings.length ? res.closings.map(function (c, i) {
          return '<div class="line"><span>#' + c.id + ' · ' + e(when(c.closedAt)) + ' · ' + e(c.closedBy) + '<small style="display:block">Counted ' + peso(c.countedCents) + ' · expected ' + peso(c.expectedCents) + '</small></span>' +
            '<span><b style="color:' + (c.varianceCents < 0 ? '#ff9b9b' : c.varianceCents > 0 ? '#ffd24b' : '#9be39b') + '">' + verdict(c.varianceCents) + ' ' + peso(c.varianceCents) + '</b> ' +
            '<button class="btn" data-open="' + i + '">Open</button></span></div>';
        }).join('') : '<p class="note">No closing saved for this day.</p>') +
        '<div class="buttons"><button class="btn" data-action="close">Close</button></div></div></div>';
      root.querySelectorAll('[data-open]').forEach(function (b) { b.onclick = function () { showResult(root, res.closings[+b.dataset.open]); }; });
    }, function (err) { alert(err.message); });
  }

  /* ---------- buttons ---------- */

  function addButtons() {
    if (!signedIn()) return;
    var dash = document.querySelector('#content .aas-dash');
    if (dash && !dash.querySelector('[data-aas-drawer]')) {
      var big = document.createElement('button');
      big.type = 'button'; big.className = 'aas-big'; big.dataset.aasDrawer = '1';
      big.innerHTML = '<span class="aas-big-ico">⎙</span>CLOSE DRAWER<small>End of day · count cash, over / short</small>';
      dash.appendChild(big);
    }
    var panel = document.getElementById('aasSalesPrint');
    if (panel && !panel.querySelector('[data-aas-drawer]')) {
      var b = document.createElement('button');
      b.type = 'button'; b.className = 'btn'; b.dataset.aasDrawer = '1'; b.textContent = '⎙ CLOSE DRAWER';
      panel.querySelector('.buttons').appendChild(b);
    }
  }
  document.addEventListener('click', function (ev) {
    var b = ev.target.closest && ev.target.closest('[data-aas-drawer]');
    if (b) { ev.preventDefault(); open(); }
  });
  new MutationObserver(addButtons).observe(document.documentElement, { childList: true, subtree: true });
  addButtons();
  window.aasDrawer = { open: open, slipDoc: slipDoc, a4: a4 };
})();
