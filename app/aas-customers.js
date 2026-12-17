/* AAS ONE POS — Delete customer (Owner and CFO).
 * Customer profiles live on this device (db.customers). Deleting a profile removes it from Customer Records
 * and from name suggestions. Past sales are kept unchanged: each sale stores its own customer name, plate and
 * amounts, so sales reports and receipts are not affected. A customer with an unpaid (running) service order
 * cannot be deleted until that order is paid or cancelled.
 */
(function () {
  'use strict';
  function manager() {
    return typeof access !== 'undefined' && access && (access.role === 'owner' || access.role === 'cfo');
  }
  function addButtons() {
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
  function remove(id) {
    if (!manager()) { alert('Only Owner/CFO can delete a customer.'); return; }
    var c = (db.customers || []).find(function (x) { return x.id === id; });
    if (!c) return;
    var open = (db.tickets || []).filter(function (t) { return t.status === 'OPEN' && t.draft && t.draft.customerId === id; });
    if (open.length) { alert(c.name + ' has ' + open.length + ' unpaid service order(s). Receive payment or cancel the order first.'); return; }
    var visits = (db.sales || []).filter(function (s) { return s.customerId === id; }).length;
    if (!confirm('Delete customer "' + c.name + '"' + (c.phone ? ' (' + c.phone + ')' : '') + '?\n\n' +
      (visits ? visits + ' past sale(s) stay in the sales records and reports. ' : '') +
      'The profile is removed from Customer Records and suggestions. This cannot be undone.')) return;
    var before = db.customers.slice(), auditLen = (db.audit || []).length;
    db.customers = db.customers.filter(function (x) { return x.id !== id; });
    if (typeof trace === 'function') trace('CUSTOMER_DELETED', null, c.name + (c.phone ? ' · ' + c.phone : '') + ' · by ' + (access.name || access.role));
    if (typeof persist === 'function' && !persist()) { db.customers = before; if (db.audit) db.audit.length = auditLen; return; }
    if (typeof customerExpanded !== 'undefined' && customerExpanded === id) customerExpanded = null;
    if (typeof render === 'function') render();
  }
  document.addEventListener('click', function (ev) {
    var b = ev.target.closest && ev.target.closest('[data-aas-delete-customer]');
    if (b) { ev.preventDefault(); ev.stopPropagation(); remove(b.dataset.aasDeleteCustomer); }
  }, true);
  new MutationObserver(addButtons).observe(document.documentElement, { childList: true, subtree: true });
  addButtons();
})();
