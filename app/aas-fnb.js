/* AAS ONE POS — quick F&B item manager for the Owner and CFO, on the F&B Checkout screen.
 * Inventory is counted by hand (Owner decision 2026-12-18), so an item needs only a name and a selling price.
 * Cost and stock are kept at 0. Saving publishes a new menu version through the same server "menuEdit" action
 * as the Owner Control Center; items are hidden (not deleted) so past receipts keep their names.
 */
(function () {
  'use strict';
  function e(s) { return typeof esc === 'function' ? esc(s) : String(s == null ? '' : s); }
  function canManage() { return typeof managerSignedIn === 'function' && managerSignedIn(); }
  function newId() { return 'item_' + (typeof uid === 'function' ? uid() : Date.now().toString(36)); }

  function addPanel() {
    var form = document.getElementById('foodCheckout');
    if (!form || document.getElementById('aasFnbManage') || !canManage()) return;
    var p = document.createElement('div');
    p.id = 'aasFnbManage';
    p.className = 'panel';
    p.style.cssText = 'display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between;margin-bottom:12px';
    p.innerHTML = '<div><b>F&amp;B items</b><div class="help" style="margin:2px 0 0">Owner / CFO · name and price only</div></div>' +
      '<div class="buttons"><button type="button" class="btn gold" data-aas-fnb="add">＋ Add item</button>' +
      '<button type="button" class="btn" data-aas-fnb="edit">✎ Edit prices</button></div>';
    form.parentNode.insertBefore(p, form);
  }

  function rowHtml(item, isNew) {
    return '<div class="aas-fnb-row" data-id="' + e(item.id) + '"' + (isNew ? ' data-new="1"' : '') +
      ' style="display:grid;grid-template-columns:minmax(0,1fr) 96px;gap:8px;align-items:end;padding:8px 0;border-bottom:1px solid #e3e3e3">' +
      '<label style="margin:0">' + (isNew ? 'New item name' : 'Name') +
      '<input data-f="name" maxlength="60" value="' + e(item.name) + '" placeholder="e.g. Coke Mismo" autocomplete="off"></label>' +
      '<label style="margin:0">Price ₱<input data-f="price" type="number" inputmode="decimal" min="0" step="0.01" value="' +
      (isNew ? '' : e(item.price)) + '" placeholder="0"></label>' +
      (isNew ? '' : '<label style="grid-column:1/-1;display:flex;gap:8px;align-items:center;margin:0;font-weight:600">' +
        '<input data-f="active" type="checkbox" style="width:20px;height:20px;min-height:0" ' + (item.active !== false ? 'checked' : '') + '> Show on F&amp;B Checkout</label>') +
      '</div>';
  }

  function open(mode) {
    if (!canManage()) { alert('Sign in as Owner or CFO to add F&B items.'); return; }
    if (!navigator.onLine) { alert('Connect to the internet to change F&B items.'); return; }
    var root = document.getElementById('dialog');
    root.innerHTML = '<div class="modal-cover"><div class="modal" role="dialog" aria-modal="true" aria-label="F&B items">' +
      '<h2>' + (mode === 'add' ? 'Add F&amp;B item' : 'F&amp;B items') + '</h2><p class="note" id="aasFnbStatus">Loading the current menu…</p>' +
      '<div id="aasFnbRows"></div><div class="buttons"><button type="button" class="btn gold" id="aasFnbSave" disabled>Save</button>' +
      (mode === 'add' ? '<button type="button" class="btn" id="aasFnbMore" disabled>＋ Another</button>' : '') +
      '<button type="button" class="btn" data-action="close">Cancel</button></div></div></div>';
    var status = root.querySelector('#aasFnbStatus'), rows = root.querySelector('#aasFnbRows');
    var save = root.querySelector('#aasFnbSave'), more = root.querySelector('#aasFnbMore'), full = null;

    menuRequest({ action: 'ownerMenu', pin: access.accessKey }, accessEndpoint).then(function (res) {
      full = res.menu;
      var food = full.food || [];
      if (mode === 'add') {
        rows.innerHTML = rowHtml({ id: newId(), name: '', price: '' }, true);
        status.textContent = food.length ? 'Already on the menu: ' + food.filter(function (f) { return f.active !== false; }).map(function (f) { return f.name; }).join(', ') : '';
      } else {
        rows.innerHTML = food.length ? food.map(function (f) { return rowHtml(f, false); }).join('') : '';
        status.textContent = food.length ? 'Change a price or untick to hide an item. Inventory stays manual.' : 'No items yet. Use ＋ Add item.';
      }
      save.disabled = false; if (more) more.disabled = false;
      var first = rows.querySelector('input'); if (first) first.focus();
    }).catch(function (err) { status.textContent = 'Could not load the menu: ' + (err && err.message || err); });

    if (more) more.onclick = function () {
      rows.insertAdjacentHTML('beforeend', rowHtml({ id: newId(), name: '', price: '' }, true));
      var inputs = rows.querySelectorAll('[data-new] [data-f=name]'); inputs[inputs.length - 1].focus();
    };

    save.onclick = function () {
      if (!full) return;
      var food = (full.food || []).map(function (f) { return Object.assign({}, f); });
      var names = {}, error = '', added = 0, changed = 0;
      food.forEach(function (f) { names[f.name.trim().toLowerCase()] = f.id; });
      rows.querySelectorAll('.aas-fnb-row').forEach(function (r) {
        if (error) return;
        var name = r.querySelector('[data-f=name]').value.trim().replace(/\s+/g, ' ');
        var rawPrice = r.querySelector('[data-f=price]').value.trim();
        var price = Math.round(Number(rawPrice) * 100) / 100;
        if (r.dataset.new) {
          if (!name && !rawPrice) return;   // blank extra row
          if (!name) { error = 'Type the item name.'; return; }
          if (rawPrice === '' || !isFinite(price) || price <= 0) { error = 'Enter the price of ' + name + '.'; return; }
          if (names[name.toLowerCase()]) { error = name + ' is already on the menu. Use ✎ Edit prices.'; return; }
          names[name.toLowerCase()] = r.dataset.id;
          food.push({ id: r.dataset.id, name: name, active: true, price: price, cost: 0, stock: 0, lowStock: 0 });
          added++;
          return;
        }
        var f = food.filter(function (x) { return x.id === r.dataset.id; })[0];
        if (!f) return;
        var active = r.querySelector('[data-f=active]').checked;
        if (!name) { error = 'An item name is empty.'; return; }
        if (!isFinite(price) || price <= 0) { error = 'Enter a valid price for ' + name + '.'; return; }
        if (names[name.toLowerCase()] && names[name.toLowerCase()] !== f.id) { error = 'Two items are named ' + name + '.'; return; }
        if (f.name !== name || f.price !== price || (f.active !== false) !== active) changed++;
        f.name = name; f.price = price; f.active = active;
        ['cost', 'stock', 'lowStock'].forEach(function (k) { if (typeof f[k] !== 'number' || !(f[k] >= 0)) f[k] = 0; });
      });
      if (error) { status.textContent = error; return; }
      if (!added && !changed) { status.textContent = mode === 'add' ? 'Type the item name and price.' : 'Nothing changed.'; return; }
      food.forEach(function (f) { delete f.stockCountedAt; });
      var proposed = {};
      Object.keys(full).forEach(function (k) { if (k !== 'version' && k !== 'updatedAt') proposed[k] = full[k]; });
      proposed.food = food;
      save.disabled = true; status.textContent = 'Saving…';
      menuRequest({ action: 'menuEdit', menu: proposed, version: full.version, pin: access.accessKey }, accessEndpoint)
        .then(function (res) {
          adoptMenu(res.menu);
          try { localStorage.setItem(MENU_CACHE, JSON.stringify(menu)); } catch (x) { /* ignore */ }
          if (typeof updateOperations === 'function') updateOperations();
          root.innerHTML = '';
          if (typeof render === 'function') render();
          alert((added ? added + ' item' + (added === 1 ? '' : 's') + ' added' : '') + (added && changed ? ', ' : '') +
            (changed ? changed + ' updated' : '') + '. Other devices get it after ↻ Refresh / Update POS.');
        })
        .catch(function (err) { save.disabled = false; status.textContent = 'Not saved: ' + (err && err.message || err); });
    };
  }

  document.addEventListener('click', function (ev) {
    var b = ev.target.closest && ev.target.closest('[data-aas-fnb]');
    if (b) { ev.preventDefault(); open(b.dataset.aasFnb); }
  });
  document.addEventListener('keydown', function (ev) {
    if (ev.key === 'Enter' && ev.target.closest && ev.target.closest('.aas-fnb-row')) {
      ev.preventDefault(); var s = document.getElementById('aasFnbSave'); if (s && !s.disabled) s.click();
    }
  });
  new MutationObserver(addPanel).observe(document.documentElement, { childList: true, subtree: true });
  addPanel();
})();
