/* AAS ONE POS — Customer Records shared by every device, plus Delete customer (Owner and CFO).
 * Customer profiles used to live only on the device that rang the sale (db.customers), so a new phone, an
 * installed app or cleared browser data showed an empty list. The server now rebuilds the list from every
 * synced paid sale (action "customers"); this file merges it with the device's own profiles in Customer
 * Records and in the Service Order name suggestions.
 * Delete: a shared customer is hidden on the server for every device (past sales stay in reports); a profile
 * that exists only on this device is removed from this device. Customers with an unpaid (running) service
 * order cannot be deleted until that order is paid or cancelled.
 */
(function () {
  'use strict';
  var CACHE = 'aasSharedCustomers';
  var shared = [];
  var loadedAt = 0, loading = false, openKey = null;
  try { shared = (JSON.parse(localStorage.getItem(CACHE) || '{}').list) || []; } catch (e) { shared = []; }

  function manager() {
    return typeof access !== 'undefined' && access && (access.role === 'owner' || access.role === 'cfo');
  }
  function h(s) { return typeof esc === 'function' ? esc(s) : String(s == null ? '' : s); }
  function peso(c) { return typeof php === 'function' ? php((c || 0) / 100) : '₱' + ((c || 0) / 100).toFixed(2); }
  function nm(s) { return String(s || '').toLowerCase().split(/\s+/).filter(Boolean).join(' '); }
  function keyOf(name, phone) { return nm(name) + '|' + String(phone || '').replace(/\D/g, '').slice(-10); }
  function day(d) {
    var t = new Date(String(d || '') + 'T00:00:00');
    return isNaN(t) ? String(d || '') : t.toLocaleDateString('en-PH', { month: 'short', day: 'numeric', year: 'numeric' });
  }
  function online() {
    return typeof access !== 'undefined' && access && typeof hasPOSConnection === 'function' && hasPOSConnection() &&
      typeof menuRequest === 'function' && typeof accessFields === 'function';
  }
  function save() {
    try { localStorage.setItem(CACHE, JSON.stringify({ at: new Date().toISOString(), list: shared })); } catch (e) { /* storage full */ }
  }

  function load(force) {
    if (!online() || loading || (!force && Date.now() - loadedAt < 60000)) return;
    loading = true;
    menuRequest(Object.assign({ action: 'customers' }, accessFields()), accessEndpoint).then(function (res) {
      shared = (res && res.customers) || [];
      loadedAt = Date.now();
      save();
      refreshScreen();
    }).catch(function () { loadedAt = Date.now() - 45000; }).then(function () { loading = false; });
  }

  function refreshScreen() {
    var results = document.getElementById('customerResults');
    if (results) results.innerHTML = window.customerCards();
    if (document.getElementById('customerSuggestions') && typeof window.customerSuggestions === 'function') window.customerSuggestions();
  }

  /* ---------- merge ---------- */
  function localFor(s) {
    var keys = [s.key].concat(s.merged || []);
    return (db.customers || []).filter(function (c) { return keys.indexOf(keyOf(c.name, c.phone)) >= 0; });
  }
  function entries(filter) {
    var q = nm(filter), raw = String(filter || '').trim(), used = {}, out = [];
    function hit(name, phone) { return !q || nm(name).indexOf(q) >= 0 || (raw && String(phone || '').indexOf(raw) >= 0); }
    shared.forEach(function (s) {
      var locals = localFor(s);
      locals.forEach(function (c) { used[c.id] = 1; });
      if (hit(s.name, s.phone)) out.push({ shared: s, local: locals[0] || null });
    });
    (db.customers || []).forEach(function (c) {
      if (!used[c.id] && hit(c.name, c.phone)) out.push({ shared: null, local: c });
    });
    return out.sort(function (a, b) {
      return (a.shared || a.local).name.localeCompare((b.shared || b.local).name);
    });
  }

  function plural(n, word) { return n + ' ' + word + (n === 1 ? '' : 's'); }

  function sharedCard(e) {
    var s = e.shared, open = openKey === s.key;
    var html = '<div class="profile"><div class="buttons" style="align-items:center;justify-content:space-between"><div>' +
      '<h3>' + h(s.name) + '</h3><div class="meta">' + h(s.phone || 'No mobile number') + ' · ' + plural(s.visits, 'visit') +
      ' · ' + plural(s.vehicles.length, 'vehicle') + ' · last ' + h(day(s.lastDay)) +
      (manager() ? ' · ' + peso(s.totalCents) + ' total' : '') + '</div></div><div class="buttons">' +
      '<button class="btn" type="button" data-aas-cust-open="' + h(s.key) + '">' + (open ? 'Hide history' : 'View history') + '</button>' +
      '<button class="btn gold" type="button" data-aas-cust-sale="' + h(s.key) + '">New Sale</button>' +
      (manager() ? '<button class="btn danger" type="button" data-aas-cust-hide="' + h(s.key) + '">Delete</button>' : '') +
      '</div></div>';
    if (open) {
      html += '<div class="tags">' + (s.vehicles.length ? s.vehicles.map(function (v) {
        return '<div class="tag">🚗 <b>' + h(v.plate) + '</b> · ' + h(v.model || '—') + ' · ' + plural(v.visits, 'visit') + '</div>';
      }).join('') : 'No vehicles yet') + '</div>' +
        '<div class="table-scroll"><table><thead><tr><th>Date</th><th>Vehicle</th><th>Services</th><th>Amount</th><th>Receipt</th></tr></thead><tbody>' +
        s.recent.map(function (r) {
          return '<tr><td>' + h(day(r.day)) + '</td><td>' + h(r.plate) + '<br><small>' + h(r.model) + '</small></td><td>' + h(r.services) +
            '</td><td>' + peso(r.amountCents) + '</td><td>' + h(r.receipt || '') + '</td></tr>';
        }).join('') + '</tbody></table></div>' +
        (s.visits > s.recent.length ? '<p class="help">Showing the latest ' + s.recent.length + ' of ' + s.visits + ' visits.</p>' : '');
    }
    return html + '</div>';
  }

  var originalCards = window.customerCards;
  window.customerCards = function () {
    var filter = typeof customerFilter !== 'undefined' ? customerFilter : '';
    var list = entries(filter);
    var note = '<p class="help" style="margin:0 0 10px">' + (online()
      ? 'Shared list from all devices' + (loading && !loadedAt ? ' — loading…' : '') + ' · ' + plural(list.length, 'customer')
      : 'Offline: showing the last saved list and this device\'s customers.') + '</p>';
    if (!list.length) {
      return note + '<div class="empty">' + (filter ? 'No matching customers.' : 'No customers yet.<br>Paid sales create customer records automatically.') + '</div>';
    }
    return note + list.map(function (e) {
      return e.shared ? sharedCard(e) : originalCards([e.local]);
    }).join('');
  };

  /* ---------- Service Order suggestions ---------- */
  var originalSuggestions = window.customerSuggestions;
  window.customerSuggestions = function () {
    originalSuggestions();
    var place = document.getElementById('customerSuggestions');
    if (!place || typeof cart === 'undefined' || cart.customerId) return;
    var q = nm(cart.customerName);
    if (!q) return;
    var typed = String(cart.customerName).trim(), current = keyOf(cart.customerName, cart.phone);
    var shown = place.querySelectorAll('button').length;
    var localKeys = (db.customers || []).map(function (c) { return keyOf(c.name, c.phone); });
    var extra = shared.filter(function (s) {
      return s.key !== current && localKeys.indexOf(s.key) < 0 &&
        (nm(s.name).indexOf(q) >= 0 || (s.phone && String(s.phone).indexOf(typed) >= 0));
    }).slice(0, Math.max(0, 6 - shown));
    place.insertAdjacentHTML('beforeend', extra.map(function (s) {
      var car = s.vehicles[0] ? ' · ' + s.vehicles[0].plate : '';
      return '<button type="button" data-aas-cust-pick="' + h(s.key) + '">👤 ' + h(s.name) + (s.phone ? ' · ' + h(s.phone) : '') + h(car) + '</button>';
    }).join(''));
  };

  function find(key) { return shared.filter(function (s) { return s.key === key; })[0]; }

  function fillCart(s) {
    var local = localFor(s)[0];
    cart.customerId = local ? local.id : null;
    cart.customerName = local ? local.name : s.name;
    cart.phone = (local && local.phone) || s.phone || '';
  }

  function startSale(s) {
    fillCart(s);
    cart.plate = ''; cart.model = ''; cart.type = ''; cart.vehicleId = null; cart.addons = {};
    if (typeof setTab === 'function') setTab('checkout'); else { tab = 'checkout'; render(); }
  }

  function openOrders(ids, name) {
    return (db.tickets || []).filter(function (t) {
      return t.status === 'OPEN' && t.draft && (ids.indexOf(t.draft.customerId) >= 0 || (name && nm(t.draft.customerName) === nm(name)));
    });
  }

  function hideShared(s) {
    if (!manager()) { alert('Only Owner/CFO can delete a customer.'); return; }
    if (!online()) { alert('Connect to the internet to delete a customer from all devices.'); return; }
    var locals = localFor(s), ids = locals.map(function (c) { return c.id; });
    var open = openOrders(ids, s.name);
    if (open.length) { alert(s.name + ' has ' + open.length + ' unpaid service order(s). Receive payment or cancel the order first.'); return; }
    if (!confirm('Delete customer "' + s.name + '"' + (s.phone ? ' (' + s.phone + ')' : '') + ' from ALL devices?\n\n' +
      plural(s.visits, 'past sale') + ' stay in the sales records and reports. If this customer comes back, a new record starts.')) return;
    menuRequest(Object.assign({ action: 'hideCustomer', key: s.key, merged: s.merged || [], name: s.name }, accessFields()), accessEndpoint)
      .then(function () {
        shared = shared.filter(function (x) { return x.key !== s.key; });
        save();
        if (ids.length) {
          db.customers = db.customers.filter(function (c) { return ids.indexOf(c.id) < 0; });
          if (typeof trace === 'function') trace('CUSTOMER_DELETED', null, s.name + (s.phone ? ' · ' + s.phone : '') + ' · all devices · by ' + (access.name || access.role));
          if (typeof persist === 'function') persist();
        }
        if (openKey === s.key) openKey = null;
        refreshScreen();
      })
      .catch(function (err) { alert('Could not delete: ' + (err && err.message || err)); });
  }

  /* ---------- delete a profile that exists only on this device ---------- */
  function addLocalDeleteButtons() {
    if (!manager() || typeof db === 'undefined' || !db) return;
    document.querySelectorAll('#content .profile [data-action=revisit]').forEach(function (b) {
      if (b.parentNode.querySelector('[data-aas-delete-customer]')) return;
      var del = document.createElement('button');
      del.type = 'button'; del.className = 'btn danger';
      del.dataset.aasDeleteCustomer = b.dataset.id;
      del.textContent = 'Delete';
      b.after(del);
    });
  }
  function removeLocal(id) {
    if (!manager()) { alert('Only Owner/CFO can delete a customer.'); return; }
    var c = (db.customers || []).find(function (x) { return x.id === id; });
    if (!c) return;
    var open = openOrders([id], '');
    if (open.length) { alert(c.name + ' has ' + open.length + ' unpaid service order(s). Receive payment or cancel the order first.'); return; }
    var visits = (db.sales || []).filter(function (s) { return s.customerId === id; }).length;
    if (!confirm('Delete customer "' + c.name + '"' + (c.phone ? ' (' + c.phone + ')' : '') + '?\n\n' +
      (visits ? plural(visits, 'past sale') + ' stay in the sales records and reports. ' : '') +
      'The profile is removed from Customer Records and suggestions on this device. This cannot be undone.')) return;
    var before = db.customers.slice(), auditLen = (db.audit || []).length;
    db.customers = db.customers.filter(function (x) { return x.id !== id; });
    if (typeof trace === 'function') trace('CUSTOMER_DELETED', null, c.name + (c.phone ? ' · ' + c.phone : '') + ' · by ' + (access.name || access.role));
    if (typeof persist === 'function' && !persist()) { db.customers = before; if (db.audit) db.audit.length = auditLen; return; }
    if (typeof customerExpanded !== 'undefined' && customerExpanded === id) customerExpanded = null;
    if (typeof render === 'function') render();
  }

  document.addEventListener('click', function (ev) {
    var t = ev.target.closest && ev.target.closest('[data-aas-delete-customer],[data-aas-cust-open],[data-aas-cust-sale],[data-aas-cust-hide],[data-aas-cust-pick]');
    if (!t) return;
    ev.preventDefault(); ev.stopPropagation();
    if (t.dataset.aasDeleteCustomer) { removeLocal(t.dataset.aasDeleteCustomer); return; }
    var s = find(t.dataset.aasCustOpen || t.dataset.aasCustSale || t.dataset.aasCustHide || t.dataset.aasCustPick);
    if (!s) return;
    if (t.dataset.aasCustOpen) { openKey = openKey === s.key ? null : s.key; refreshScreen(); }
    else if (t.dataset.aasCustSale) startSale(s);
    else if (t.dataset.aasCustHide) hideShared(s);
    else { fillCart(s); render(); }
  }, true);

  new MutationObserver(function () {
    addLocalDeleteButtons();
    if (document.getElementById('customerResults') || document.getElementById('customerName')) load(false);
  }).observe(document.documentElement, { childList: true, subtree: true });
  addLocalDeleteButtons();
  window.aasCustomers = { load: load, list: function () { return shared; } };
})();
