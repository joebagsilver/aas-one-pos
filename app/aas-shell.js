/*
 * AAS ONE POS — app shell (Electron desktop + PWA tablets).
 *
 * Loaded in <head> before the POS scripts. It never touches POS data or
 * business logic; it only:
 *   1. sizes the printed page to the receipt (58 mm wide, exact length),
 *   2. routes window.print() to silent thermal printing inside Electron,
 *   3. provides window.prompt() inside Electron (Electron has no prompt()),
 *   4. adds Preview / Printer buttons to receipt dialogs (Electron only),
 *   5. registers the PWA service worker and asks for persistent storage,
 *   6. fills in the built-in Google backend address and hides that field,
 *      so staff sign in with only their access type and PIN / access key,
 *   7. suggests car brands in "Vehicle make / model" as you type (To → Toyota, Hn → Honda).
 */
(function () {
  'use strict';

  var desktop = window.aasDesktop || null;     // exposed by electron/preload.js
  var nativePrint = window.print.bind(window);
  var PAPER_MM = 58;                           // roll width
  var MIN_MM = 60;                             // shortest page we send
  var FEED_MM = 8;                             // blank tail so the cutter clears the text
  var PX_TO_MM = 25.4 / 96;

  /* ---------- 58 mm page sizing ---------- */

  // Print-time geometry the POS stylesheet applies (see its @media print).
  // Reproduced only for measuring, inside an off-screen box.
  var MEASURE_CSS =
    '#aas-measure{position:absolute;left:-10000px;top:0;visibility:hidden;pointer-events:none}' +
    '#aas-measure .modal{width:58mm!important;max-width:58mm!important;padding:2mm!important;border:0!important;box-shadow:none!important;max-height:none!important;overflow:visible!important}' +
    '#aas-measure .receipt{width:48mm!important;max-width:48mm!important;padding:0!important;margin:auto!important}' +
    '#aas-measure .thermal .receipt,#aas-measure.thermal .receipt{font-size:9pt}' +
    '#aas-measure .modal-actions,#aas-measure .field,#aas-measure .aas-paybar,#aas-measure .aas-print-note{display:none!important}' +
    '#aas-measure .receipt .rr b{white-space:nowrap}';

  // Applied on paper: strict 58 mm, no margins, hide upload controls.
  function pageCss(heightMm) {
    return '@page{size:' + PAPER_MM + 'mm ' + heightMm + 'mm;margin:0}' +
      '@media print{html,body{width:' + PAPER_MM + 'mm!important;margin:0!important;padding:0!important}' +
      '.modal .field,.modal input[type=file],#aas-shell-bar{display:none!important}' +
      '.modal{max-height:none!important;overflow:visible!important;background:#fff!important;border-radius:0!important;margin:0!important}' +
      '.modal .receipt{background:#fff!important;color:#000!important}' +
      '.modal .receipt .rr b{white-space:nowrap}}';
  }

  function styleEl(id) {
    var el = document.getElementById(id);
    if (!el) {
      el = document.createElement('style');
      el.id = id;
      (document.head || document.documentElement).appendChild(el);
    }
    // Keep it last so its @page rule wins over the POS default (58mm x 160mm).
    if (el.parentNode && el !== el.parentNode.lastElementChild) el.parentNode.appendChild(el);
    return el;
  }

  function receiptHeightMm() {
    var modal = document.querySelector('#dialog .modal');
    if (!modal) return 160;
    styleEl('aas-measure-style').textContent = MEASURE_CSS;
    var box = document.createElement('div');
    box.id = 'aas-measure';
    box.appendChild(modal.cloneNode(true));
    document.body.appendChild(box);
    var px = box.firstChild.getBoundingClientRect().height;
    box.remove();
    var mm = Math.ceil(px * PX_TO_MM) + FEED_MM;
    return Math.max(MIN_MM, Math.min(mm, 3000));
  }

  function preparePage() {
    var h = receiptHeightMm();
    styleEl('aas-page-size').textContent = pageCss(h);
    return h;
  }

  /* ---------- print routing ---------- */

  var printing = false;

  async function desktopPrint(mode) {
    if (printing) return;
    printing = true;
    try {
      var heightMm = preparePage();
      var res = await desktop.print({ heightMm: heightMm, widthMm: PAPER_MM, mode: mode || 'auto' });
      if (res && !res.ok && res.error && res.error !== 'cancelled') {
        alert('Printing failed: ' + res.error +
          '\n\nCheck that the 58mm printer is on, has paper, and is selected in Printer settings (Ctrl+Shift+P).');
      }
    } catch (err) {
      alert('Printing failed: ' + (err && err.message ? err.message : err));
    } finally {
      printing = false;
    }
  }

  window.print = function () {
    if (desktop) { void desktopPrint('auto'); return; }
    preparePage();
    nativePrint();
  };

  /* ---------- prompt() for Electron ---------- */

  if (desktop && desktop.promptSync) {
    window.prompt = function (message, defaultValue) {
      return desktop.promptSync(
        message == null ? '' : String(message),
        defaultValue == null ? '' : String(defaultValue));
    };
  }

  /* ---------- Electron UI: Preview + Printer settings ---------- */

  var BTN_CSS =
    '.aas-shell-btn{margin-left:0}' +
    '#aas-printer{position:fixed;inset:0;z-index:2147483000;background:rgba(0,0,0,.72);display:flex;align-items:center;justify-content:center;padding:16px}' +
    '#aas-printer form{background:#15171a;color:#f9f9fa;border:1px solid #343638;border-radius:16px;padding:22px;width:min(460px,100%);display:grid;gap:14px;font-family:inherit}' +
    '#aas-printer h2{margin:0;font-size:20px}#aas-printer label{display:grid;gap:6px;font-size:13px;color:#a6a9ad}' +
    '#aas-printer label.check{display:flex;align-items:center;gap:10px;color:#f9f9fa;font-size:14px}' +
    '#aas-printer select{min-height:44px;border-radius:11px;background:#1d2024;color:#f9f9fa;border:1px solid #343638;padding:0 10px}' +
    '#aas-printer input[type=checkbox]{width:20px;height:20px;accent-color:#ffd24b}' +
    '#aas-printer .row{display:flex;gap:8px;justify-content:flex-end;flex-wrap:wrap}' +
    '#aas-printer button{min-height:44px;border-radius:11px;padding:0 16px;border:1px solid #343638;background:#1d2024;color:#f9f9fa}' +
    '#aas-printer button.gold{background:#ffd24b;color:#111;border-color:#ffd24b;font-weight:700}' +
    '#aas-printer p{margin:0;font-size:12px;line-height:1.5;color:#a6a9ad}' +
    '@media print{#aas-printer{display:none!important}}';

  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  async function openPrinterSettings() {
    if (!desktop || document.getElementById('aas-printer')) return;
    var data = await desktop.getPrinterSettings();
    var s = data.settings, printers = data.printers || [];
    var opts = '<option value="">System default printer' +
      (data.defaultPrinter ? ' (' + esc(data.defaultPrinter) + ')' : '') + '</option>' +
      printers.map(function (p) {
        return '<option value="' + esc(p.name) + '"' + (p.name === s.deviceName ? ' selected' : '') + '>' +
          esc(p.displayName || p.name) + (p.isDefault ? ' · default' : '') + '</option>';
      }).join('');
    var wrap = document.createElement('div');
    wrap.id = 'aas-printer';
    wrap.innerHTML =
      '<form role="dialog" aria-modal="true" aria-label="Printer settings">' +
      '<h2>Printer settings</h2>' +
      '<label>58mm receipt printer<select name="deviceName">' + opts + '</select></label>' +
      '<label class="check"><input type="checkbox" name="silent"' + (s.silent ? ' checked' : '') + '> Silent printing (no print dialog)</label>' +
      '<label>Window mode<select name="windowMode">' +
      ['fullscreen', 'kiosk', 'window'].map(function (m) {
        return '<option value="' + m + '"' + (m === s.windowMode ? ' selected' : '') + '>' +
          { fullscreen: 'Full screen (F11 to toggle)', kiosk: 'Kiosk (locked full screen)', window: 'Normal window' }[m] + '</option>';
      }).join('') + '</select></label>' +
      (data.platform === 'darwin' ? '' :
        '<label class="check"><input type="checkbox" name="launchAtLogin"' + (s.launchAtLogin ? ' checked' : '') + '> Start AAS ONE POS when Windows starts</label>') +
      '<p>' + (printers.length ? printers.length + ' printer(s) found.' : 'No printers found. Install the 58mm printer driver, then reopen this window.') +
      ' Set the printer driver paper to 58mm roll (48mm printable). Shortcut: Ctrl+Shift+P.</p>' +
      '<div class="row"><button type="button" data-x="cancel">Cancel</button><button type="submit" class="gold">Save</button></div>' +
      '</form>';
    document.body.appendChild(wrap);
    var form = wrap.querySelector('form');
    wrap.querySelector('[data-x=cancel]').onclick = function () { wrap.remove(); };
    form.onsubmit = async function (ev) {
      ev.preventDefault();
      await desktop.savePrinterSettings({
        deviceName: form.deviceName.value,
        silent: form.silent.checked,
        windowMode: form.windowMode.value,
        launchAtLogin: form.launchAtLogin ? form.launchAtLogin.checked : false
      });
      wrap.remove();
    };
    form.deviceName.focus();
  }

  function addReceiptButtons(root) {
    root.querySelectorAll('.modal-actions').forEach(function (bar) {
      if (!bar.querySelector('[data-action=print]') || bar.querySelector('.aas-shell-btn')) return;
      var preview = document.createElement('button');
      preview.type = 'button';
      preview.className = 'btn aas-shell-btn';
      preview.textContent = 'Preview';
      preview.title = 'Show the 58mm receipt as a PDF before printing';
      preview.addEventListener('click', function (ev) { ev.stopPropagation(); void desktopPrint('preview'); });
      var setup = document.createElement('button');
      setup.type = 'button';
      setup.className = 'btn aas-shell-btn';
      setup.textContent = 'Printer…';
      setup.title = 'Printer settings (Ctrl+Shift+P)';
      setup.addEventListener('click', function (ev) { ev.stopPropagation(); void openPrinterSettings(); });
      var printBtn = bar.querySelector('[data-action=print]');
      printBtn.after(preview, setup);
    });
  }

  function initDesktopUi() {
    styleEl('aas-shell-style').textContent = BTN_CSS;
    var dialog = document.getElementById('dialog');
    if (dialog) {
      new MutationObserver(function () { addReceiptButtons(dialog); })
        .observe(dialog, { childList: true, subtree: true });
      addReceiptButtons(dialog);
    }
    desktop.onOpenPrinterSettings(function () { void openPrinterSettings(); });
  }

  /* ---------- PWA ---------- */

  function initPwa() {
    if (navigator.storage && navigator.storage.persist) {
      navigator.storage.persisted().then(function (yes) { if (!yes) return navigator.storage.persist(); })
        .catch(function () {});
    }
    var local = /^(localhost|127\.0\.0\.1|\[::1\])$/.test(location.hostname);
    if (!desktop && 'serviceWorker' in navigator && (location.protocol === 'https:' || local)) {
      navigator.serviceWorker.register('sw.js').catch(function (err) {
        console.warn('AAS service worker not registered:', err);
      });
    }
  }

  /* ---------- Built-in backend (hidden from sign-in) ---------- */

  // The Google Apps Script /exec address, stored lightly encoded so it is not
  // shown on screen. It is not a secret: access still needs the Owner PIN,
  // a staff access key and a paired device. To change backend, replace this value.
  var BACKEND = 'Y2V4ZS93V3J3d2VRNURHazE5RkY5RE1UdGxPVmNkR1I2ZzZiSms3ZDg2RTRpSEp4anNGZkpranBPYmtXSWY3SFZJV0pGMlZfeGJjeWZLQS9zL3NvcmNhbS9tb2MuZWxnb29nLnRwaXJjcy8vOnNwdHRo';
  function backendUrl() {
    try { return atob(BACKEND).split('').reverse().join(''); } catch (e) { return ''; }
  }

  function lockEndpoint(root) {
    var url = backendUrl();
    if (!url) return;
    root.querySelectorAll('input[name="endpoint"], input#endpoint').forEach(function (input) {
      if (input.dataset.aasLocked) return;
      input.dataset.aasLocked = '1';
      input.value = url;
      input.readOnly = true;
      var box = input.closest('label, .field') || input;
      box.hidden = true;
      box.style.display = 'none';
    });
  }

  // Sign-in "Access" list: Cashier, CFO and Owner as separate choices.
  // Cashier and CFO both sign in with their own access key; the key decides what opens.
  function splitAccessChoices(root) {
    root.querySelectorAll('#staffLogin select[name="role"]').forEach(function (select) {
      if (select.dataset.aasSplit) return;
      select.dataset.aasSplit = '1';
      select.innerHTML =
        '<option value="staff">Cashier</option>' +
        '<option value="staff">CFO</option>' +
        '<option value="owner">Owner</option>';
      var secret = select.form && select.form.elements.secret;
      var label = secret && secret.closest('label');
      var text = label && label.firstChild;
      function relabel() {
        var choice = select.options[select.selectedIndex].text;
        if (text) text.textContent = (choice === 'Owner' ? 'Owner PIN' : choice + ' access key') + ' ';
      }
      select.addEventListener('change', relabel);
      relabel();
    });
  }

  function initBackendLock() {
    lockEndpoint(document);
    splitAccessChoices(document);
    new MutationObserver(function () { lockEndpoint(document); splitAccessChoices(document); })
      .observe(document.body, { childList: true, subtree: true });
  }

  /* ---------- Car brand suggestions (Vehicle make / model) ---------- */

  // Ordered by how common they are in the Philippines; ties go to the earlier brand.
  var BRANDS = ['Toyota', 'Mitsubishi', 'Nissan', 'Honda', 'Ford', 'Isuzu', 'Suzuki', 'Hyundai', 'Kia',
    'Mazda', 'Chevrolet', 'Subaru', 'Geely', 'Chery', 'MG', 'BYD', 'GAC', 'Changan', 'Foton', 'JAC',
    'Jetour', 'GWM', 'Haval', 'Tank', 'Maxus', 'Kaicene', 'Lexus', 'BMW', 'Mercedes-Benz', 'Audi',
    'Volkswagen', 'Volvo', 'Porsche', 'Land Rover', 'Jaguar', 'Jeep', 'Dodge', 'RAM', 'Peugeot', 'Mini',
    'Tesla', 'Tata', 'Mahindra', 'Hino', 'Fuso', 'Yamaha', 'Kawasaki', 'Ducati', 'Harley-Davidson',
    'KTM', 'Royal Enfield'];

  // Score: 0 = starts with what was typed, 1 = typed letters appear in order (Hn → Honda).
  function brandMatches(query) {
    var q = query.toLowerCase().replace(/[^a-z0-9]/g, '');
    if (!q) return BRANDS.slice();
    var hits = [];
    BRANDS.forEach(function (name, order) {
      var n = name.toLowerCase().replace(/[^a-z0-9]/g, '');
      if (n === q) return;                                     // already complete
      if (n.indexOf(q) === 0) { hits.push([0, order, name]); return; }
      if (n.charAt(0) !== q.charAt(0)) return;
      var i = 0;
      for (var k = 0; k < n.length && i < q.length; k++) if (n.charAt(k) === q.charAt(i)) i++;
      if (i === q.length) hits.push([1, order, name]);
    });
    hits.sort(function (a, b) { return a[0] - b[0] || a[1] - b[1]; });
    return hits.map(function (h) { return h[2]; });
  }

  var BRAND_CSS =
    '.aas-brands{position:absolute;left:0;right:0;top:100%;z-index:50;margin-top:4px;max-height:240px;overflow:auto;' +
    'background:#15171a;border:1px solid rgba(214,174,82,.55);border-radius:10px;box-shadow:0 10px 30px rgba(0,0,0,.5)}' +
    '.aas-brands button{display:block;width:100%;text-align:left;padding:10px 12px;border:0;background:none;color:#f3f3f3;font:inherit;cursor:pointer}' +
    '.aas-brands button.on,.aas-brands button:hover{background:rgba(214,174,82,.22);color:#fff}' +
    '.aas-brands b{color:#e2b85c}';

  var brandBox = null, brandIndex = 0;

  function closeBrands() { if (brandBox) { brandBox.remove(); brandBox = null; } }

  function pickBrand(input, name) {
    var rest = input.value.replace(/^\S*\s*/, '');            // keep any model already typed
    input.value = name + ' ' + rest;
    closeBrands();
    input.focus();
    input.setSelectionRange(input.value.length, input.value.length);
    input.dispatchEvent(new Event('input', { bubbles: true })); // POS saves it as usual
  }

  function showBrands(input) {
    var value = input.value;
    var typing = value.indexOf(' ') === -1;                    // only while on the first word
    var list = typing ? brandMatches(value) : [];
    if (!list.length) { closeBrands(); return; }
    var field = input.closest('.field') || input.parentNode;
    if (getComputedStyle(field).position === 'static') field.style.position = 'relative';
    if (!brandBox || brandBox.parentNode !== field) {
      closeBrands();
      brandBox = document.createElement('div');
      brandBox.className = 'aas-brands';
      brandBox.setAttribute('role', 'listbox');
      field.appendChild(brandBox);
    }
    brandIndex = 0;
    var q = value.trim().length;
    brandBox.innerHTML = list.map(function (name, i) {
      var shown = name.toLowerCase().indexOf(value.trim().toLowerCase()) === 0 && q
        ? '<b>' + esc(name.slice(0, q)) + '</b>' + esc(name.slice(q)) : esc(name);
      return '<button type="button" role="option" data-brand="' + esc(name) + '"' + (i === 0 ? ' class="on"' : '') + '>' + shown + '</button>';
    }).join('');
  }

  function moveBrand(step) {
    var items = brandBox.querySelectorAll('button');
    items[brandIndex].classList.remove('on');
    brandIndex = (brandIndex + step + items.length) % items.length;
    items[brandIndex].classList.add('on');
    items[brandIndex].scrollIntoView({ block: 'nearest' });
  }

  function initBrandSuggest() {
    styleEl('aas-brand-style').textContent = BRAND_CSS;
    function isModel(el) { return el && el.id === 'model' && el.tagName === 'INPUT'; }
    document.addEventListener('focusin', function (ev) { if (isModel(ev.target)) showBrands(ev.target); });
    document.addEventListener('input', function (ev) { if (isModel(ev.target)) showBrands(ev.target); });
    document.addEventListener('focusout', function (ev) { if (isModel(ev.target)) setTimeout(closeBrands, 150); });
    document.addEventListener('keydown', function (ev) {
      if (!brandBox || !isModel(ev.target)) return;
      if (ev.key === 'ArrowDown') { ev.preventDefault(); moveBrand(1); }
      else if (ev.key === 'ArrowUp') { ev.preventDefault(); moveBrand(-1); }
      else if (ev.key === 'Enter' || ev.key === 'Tab') {
        if (ev.target.value.trim() === '' && ev.key === 'Tab') { closeBrands(); return; }
        ev.preventDefault();
        pickBrand(ev.target, brandBox.querySelectorAll('button')[brandIndex].dataset.brand);
      } else if (ev.key === 'Escape') closeBrands();
    }, true);
    // pointerdown fires before the input loses focus, so the tap always lands.
    document.addEventListener('pointerdown', function (ev) {
      var btn = ev.target.closest && ev.target.closest('.aas-brands [data-brand]');
      if (!btn) return;
      ev.preventDefault();
      pickBrand(document.getElementById('model'), btn.dataset.brand);
    });
  }

  window.aasShell = Object.freeze({ preparePage: preparePage, openPrinterSettings: openPrinterSettings });

  document.addEventListener('DOMContentLoaded', function () {
    if (desktop) initDesktopUi();
    initBackendLock();
    initBrandSuggest();
    initPwa();
  });
})();

/* 1.0.3: every sidebar item gets an icon so the menu lines up (display only). */
(function () {
  var ICONS = { finance: '₱', food: '☕', chemicals: '⚗' };
  var BY_TEXT = [[/incentive/i, '★'], [/finance/i, '₱'], [/f&b|food/i, '☕'], [/chemical/i, '⚗']];
  function addIcons() {
    document.querySelectorAll('.side nav button, .side button[data-tab]').forEach(function (b) {
      if (b.querySelector('.ico')) return;
      var icon = ICONS[b.getAttribute('data-tab')];
      if (!icon) {
        var t = b.textContent || '';
        for (var i = 0; i < BY_TEXT.length; i++) if (BY_TEXT[i][0].test(t)) { icon = BY_TEXT[i][1]; break; }
      }
      var s = document.createElement('span');
      s.className = 'ico';
      s.textContent = icon || '•';
      b.insertBefore(s, b.firstChild);
    });
  }
  function start() {
    addIcons();
    var side = document.querySelector('.side');
    if (side && window.MutationObserver) new MutationObserver(addIcons).observe(side, { childList: true, subtree: true });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();

/* 1.0.3: Service Order — ONE copy, for the washer / detailer (display/print only; ticket and payment logic unchanged).
   Every washed car has one numbered order; it comes back to the cashier, who takes payment and gives the receipt.
   Orders still OPEN in Service Tickets are cars washed but not yet paid, so the Owner can spot missing payments. */
(function () {
  function install() {
    if (typeof window.showTicket !== 'function' || window.showTicket.aasServiceOrder) return;
    var serviceOrder = function (ticket) {
      var target = document.getElementById('dialog');
      var vehicle = esc(ticket.draft.model || types[ticket.draft.type]);
      var assigned = !!(ticket.work && ticket.work.staff && ticket.work.staff.length);
      var mustAssign = !assigned && ticket.status === 'OPEN' && !!ticket.work;
      var notes = ticket.draft.notes ? '<div class="rr"><span>Notes</span><b>' + esc(ticket.draft.notes) + '</b></div>' : '';
      var head = function (copy) {
        return '<img src="' + logo + '" alt="AAS logo"><h3 style="margin:8px 0">SERVICE ORDER</h3>' +
          '<p style="font-size:12px;font-weight:900;letter-spacing:1px">' + copy + '</p><hr>' +
          '<div class="rr"><span>Order</span><b>' + esc(ticket.ticketNo) + '</b></div>' +
          '<div class="rr"><span>Date / Time</span><b>' + esc(humanDate(ticket.createdAt)) + '</b></div>';
      };
      var washer = head('WASHER / DETAILER COPY') +
        '<div style="font-size:22px;font-weight:900;text-align:center;margin:8px 0">' + esc(ticket.draft.plate) + '</div>' +
        '<div style="text-align:center;font-weight:700">' + vehicle + ' · ' + esc(types[ticket.draft.type] || '') + '</div><hr>' +
        '<div style="font-weight:900;margin-bottom:4px">SERVICES TO DO</div>' +
        ticket.items.map(function (x, i) {
          var line = ticket.work && ticket.work.lines && ticket.work.lines[i];
          var who = line && line.shares ? line.shares.map(function (sh) {
            var p = (ticket.work.staff || []).find(function (st) { return st.id === sh.id; });
            return p ? p.name : '';
          }).filter(Boolean).join(', ') : '';
          return '<div style="font-size:15px;font-weight:700;margin:5px 0">☐ ' + esc(x.name) +
            (who ? '<div style="font-size:12px;font-weight:600">→ ' + esc(who) + '</div>' : '') + '</div>';
        }).join('') +
        notes + '<hr><div class="rr"><span>Washer / Detailer</span><b>' +
        (assigned ? esc(ticket.work.staff.map(function (p) { return p.name; }).join(', ')) : '______________') + '</b></div>' +
        '<div class="rr"><span>Done (time)</span><b>______________</b></div>' +
        '<div style="font-size:12px;font-weight:900;margin-top:8px;text-align:center">PAYMENT AT THE CASHIER ONLY</div>' +
        '<div style="font-size:11px;margin-top:4px">Do only the services listed. Washers / detailers must not accept payment. ' +
        'Return this order to the cashier when done; the customer pays there and receives the receipt.</div>';
      target.innerHTML = '<div class="modal-cover" role="dialog" aria-modal="true" aria-label="Service order"><div class="modal">' +
        '<div class="receipt aas-order-copy">' + washer + '</div>' +
        (mustAssign ? '<p style="color:#f3dda4;font-weight:700">Choose the washer / detailer first, then print. ' +
          'Their incentive is tracked from this order.</p>' : '') +
        '<div class="modal-actions">' +
        (mustAssign ? '<button class="btn gold" data-assign="' + esc(ticket.id) + '">Choose washer / detailer</button>'
                    : '<button class="btn gold" data-action="print">Print Service Order</button>') +
        '<button class="btn" data-action="close">Close</button></div></div></div>';
    };
    serviceOrder.aasServiceOrder = true;
    window.showTicket = serviceOrder;
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', install); else install();
  window.addEventListener('load', install);
})();

/* 1.0.3: washers can work together on one car. In "Assign washers" the cashier picks a team from a dropdown
   (one person, or two or more together) and it is applied to the main wash and every add-on; the boxes below
   can still be changed per service. Incentive is split equally (custom split still needs the Owner PIN). */
(function () {
  function enhance(form) {
    if (form.querySelector('#aasTeamPick')) return;
    var boxes = form.querySelectorAll('fieldset input[type=checkbox][name^="line"]');
    if (!boxes.length) return;
    var people = [];
    boxes.forEach(function (b) {
      if (!people.some(function (p) { return p.id === b.value; })) {
        people.push({ id: b.value, name: (b.parentElement.textContent || '').trim() });
      }
    });
    var wrap = document.createElement('fieldset');
    wrap.innerHTML = '<legend>Who will work on this car?</legend><select id="aasTeamPick" style="width:100%;padding:8px;margin:4px 0">' +
      '<option value="">Choose…</option>' +
      people.map(function (p) { return '<option value="' + esc(p.id) + '">' + esc(p.name) + ' (solo)</option>'; }).join('') +
      '<option value="__team">Team: two or more washers together…</option></select>' +
      '<div id="aasTeamBoxes" hidden>' + people.map(function (p) {
        return '<label style="display:block"><input type="checkbox" data-team="' + esc(p.id) + '"> ' + esc(p.name) + '</label>';
      }).join('') + '<small>Ticked people share the incentive equally.</small></div>';
    var anchor = form.querySelector('fieldset');
    anchor.parentNode.insertBefore(wrap, anchor);
    var pick = wrap.querySelector('#aasTeamPick');
    var teamBoxes = wrap.querySelector('#aasTeamBoxes');
    function apply(ids) {
      boxes.forEach(function (b) { b.checked = ids.indexOf(b.value) !== -1; });
      form.dispatchEvent(new Event('change', { bubbles: true }));
    }
    pick.addEventListener('change', function (event) {
      event.stopPropagation();
      teamBoxes.hidden = pick.value !== '__team';
      if (pick.value && pick.value !== '__team') apply([pick.value]);
    });
    teamBoxes.addEventListener('change', function (event) {
      event.stopPropagation();
      apply([].map.call(teamBoxes.querySelectorAll('input:checked'), function (b) { return b.dataset.team; }));
    });
  }
  function watch() {
    var dialog = document.getElementById('dialog');
    if (!dialog || !window.MutationObserver) return;
    new MutationObserver(function () {
      var h = dialog.querySelector('form.modal h2');
      if (h && /^Assign washers/.test(h.textContent)) enhance(h.closest('form'));
    }).observe(dialog, { childList: true, subtree: true });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', watch); else watch();
})();

/* 1.0.3: Lounge running tab. While the car is being washed, F&B the customer orders is added to the
   car's open service order ("Add to running tab"). At Receive Payment the cashier collects service + tab
   in one payment: the service sale and the F&B sale are both recorded (separate ledgers, as before),
   and one combined receipt is printed. Tabs are kept on this cashier device until paid. */
(function () {
  var KEY = 'aas_fnb_tabs_v1';
  function tabs() { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch (e) { return {}; } }
  function saveTabs(t) { localStorage.setItem(KEY, JSON.stringify(t)); }
  function priced(lines) { // price at today's menu; null if an item is no longer sold
    var out = [];
    for (var i = 0; i < lines.length; i++) {
      var item = ((typeof menu !== 'undefined' && menu && menu.food) || []).find(function (f) { return f.id === lines[i].id && f.active !== false; });
      if (!item) return null;
      var found = out.find(function (o) { return o.id === item.id; });
      if (found) { found.qty += lines[i].qty; found.amount = Math.round(item.price * 100) * found.qty / 100; continue; }
      out.push({ id: item.id, name: item.name, price: item.price, qty: lines[i].qty, amount: Math.round(item.price * 100) * lines[i].qty / 100 });
    }
    return out;
  }
  function tabFor(ticketId) { var t = tabs()[ticketId]; return t && t.length ? t : null; }
  function tabTotal(lines) { return lines ? foodTotal(lines) : 0; }
  window.aasTabTotal = function (ticketId) { var t = tabFor(ticketId); var p = t && priced(t); return p ? tabTotal(p) : 0; };

  // F&B page: "Add to running tab" for open service orders.
  function enhanceFood() {
    var form = document.getElementById('foodCheckout');
    if (!form || form.querySelector('#aasTabPanel')) return;
    var open = (db.tickets || []).filter(function (t) { return t.status === 'OPEN'; });
    var panel = document.createElement('div');
    panel.className = 'panel field';
    panel.id = 'aasTabPanel';
    panel.innerHTML = '<label for="aasTabTicket">Customer waiting in the lounge? Add to their running tab (pay later with the wash)</label>' +
      (open.length ? '<select id="aasTabTicket"><option value="">Choose the car / open service order…</option>' +
        open.map(function (t) {
          var cur = window.aasTabTotal(t.id);
          return '<option value="' + esc(t.id) + '">' + esc(t.draft.plate) + ' · ' + esc(t.draft.customerName) +
            (cur ? ' · tab ' + php(cur) : '') + '</option>';
        }).join('') + '</select><button type="button" class="btn" id="aasAddTab">Add to running tab</button>'
        : '<small>No open service orders right now.</small>');
    var payPanel = [].slice.call(form.children).reverse().find(function (el) { return el.classList.contains('panel'); });
    form.insertBefore(panel, payPanel || null);
    var btn = panel.querySelector('#aasAddTab');
    if (btn) btn.addEventListener('click', function () {
      if (!ensureCashier()) return;
      var id = panel.querySelector('#aasTabTicket').value;
      var ticket = db.tickets.find(function (t) { return t.id === id && t.status === 'OPEN'; });
      var lines = currentFood();
      if (!ticket) { alert('Choose the car / open service order.'); return; }
      if (!lines.length) { alert('Enter the F&B quantities first.'); return; }
      var all = tabs();
      all[id] = (all[id] || []).concat(lines.map(function (l) { return { id: l.id, qty: l.qty, at: new Date().toISOString(), cashier: actingStaff }; }));
      saveTabs(all);
      foodDraft = { qty: {}, payment: 'Cash', tendered: '', reference: '' };
      render();
      alert('Added ' + php(foodTotal(lines)) + ' to the running tab of ' + ticket.draft.plate + '. Running tab: ' + php(window.aasTabTotal(id)) + '. It will be collected with the wash payment.');
    });
  }

  // Receive Payment page: show the tab and the amount to collect.
  function enhanceCheckout() {
    var content = document.getElementById('content');
    if (!content || content.querySelector('#aasTabNotice') || !window.activeTicketId && typeof activeTicketId === 'undefined') return;
    if (!activeTicketId) return;
    var t = tabFor(activeTicketId); if (!t) return;
    var lines = priced(t); var ticket = currentTicket(); if (!ticket) return;
    var div = document.createElement('div');
    div.id = 'aasTabNotice';
    div.className = 'security-note';
    div.innerHTML = lines ? '<strong>Lounge running tab: ' + php(tabTotal(lines)) + '</strong><br>' +
      lines.map(function (l) { return esc(l.qty + ' × ' + l.name) + ' ' + php(l.amount); }).join(' · ') +
      '<br><strong>Collect service ' + php(ticket.amount) + ' + tab ' + php(tabTotal(lines)) + ' = ' +
      php(Math.round((ticket.amount + tabTotal(lines)) * 100) / 100) + '</strong>' +
      ' <button type="button" class="btn" id="aasClearTab">Remove tab items</button>'
      : '<strong>Lounge tab has an item that is no longer on the menu.</strong> Remove the tab and re-add the F&B.' +
        ' <button type="button" class="btn" id="aasClearTab">Remove tab items</button>';
    var h = content.querySelector('h1, h2');
    (h && h.parentElement ? h.parentElement : content).insertAdjacentElement('afterend', div);
    div.querySelector('#aasClearTab').addEventListener('click', function () {
      if (!confirm('Remove all lounge tab items from this order? Nothing will be charged for them.')) return;
      var all = tabs(); delete all[activeTicketId]; saveTabs(all); render();
    });
  }

  function combinedReceipt(service, food, tendered) {
    var grand = Math.round((service.total + food.total) * 100) / 100;
    var line = function (a, b) { return '<div class="rr"><span>' + esc(a) + '</span><b>' + esc(b) + '</b></div>'; };
    document.getElementById('dialog').innerHTML = '<div class="modal-cover" role="dialog" aria-modal="true" aria-label="Receipt"><div class="modal thermal"><div class="receipt">' +
      '<img src="' + logo + '" alt="Aesthetic Auto Spa logo"><div><b>AESTHETIC AUTO SPA</b></div><small>Premium Wash and Auto Detailing</small>' +
      '<h3>RECEIPT</h3>' + line('Receipt', service.receiptNo) + line('F&B receipt', food.receiptNo) + line('Date', humanDate(service.createdAt)) +
      line('Order', service.ticketNo || '') + line('Customer', service.customerName) + line('Plate', service.plate) + line('Cashier', service.cashier || '—') +
      '<hr><b>Car wash</b>' + service.items.map(function (i) { return line(i.name, php(i.amount)); }).join('') + line('Subtotal', php(service.total)) +
      '<hr><b>Lounge F&B</b>' + food.items.map(function (i) { return line(i.qty + ' × ' + i.name, php(i.amount)); }).join('') + line('Subtotal', php(food.total)) +
      '<hr>' + line('TOTAL', php(grand)) + line('Payment', service.payment) +
      (service.payment === 'Cash' ? line('Received', php(tendered)) + line('Change', php(Math.round((tendered - grand) * 100) / 100)) : '') +
      (service.reference ? line('Reference', service.reference) : '') + '<hr><small>Transaction record</small></div>' +
      '<div class="modal-actions"><button class="btn gold" data-action="print">Print / Save PDF</button><button class="btn" data-action="close">Close</button></div></div></div>';
  }

  function install() {
    if (typeof window.completeSale !== 'function' || window.completeSale.aasTab) return;
    var original = window.completeSale;
    var wrapped = function () {
      var ticket = typeof currentTicket === 'function' ? currentTicket() : null;
      var tab = ticket && tabFor(ticket.id);
      if (!tab) return original.apply(this, arguments);
      var lines = priced(tab);
      if (!lines) { alert('A lounge tab item is no longer on the menu. Remove the tab items and re-add them.'); return; }
      var tabSum = tabTotal(lines), grand = Math.round((total() + tabSum) * 100) / 100;
      var method = cart.payment, reference = (cart.reference || '').trim(), tendered = Number(cart.tendered);
      if (method === 'Cash' && (!String(cart.tendered).trim() || !Number.isFinite(tendered) || tendered < grand)) {
        alert('Cash received must cover the wash and the lounge tab: at least ' + php(grand) + '.'); return;
      }
      if (method === 'Cash') cart.tendered = String(Math.round((tendered - tabSum) * 100) / 100);
      original.apply(this, arguments);
      var paid = db.tickets.find(function (t) { return t.id === ticket.id; });
      if (!paid || paid.status !== 'PAID') { if (method === 'Cash') cart.tendered = String(tendered); return; }
      var id = uid();
      var food = { id: id, queued: true, receiptNo: makeReceiptNo('FNB', id), createdAt: new Date().toISOString(), menuVersion: menu.version,
        items: lines, total: tabSum, payment: method, tendered: method === 'Cash' ? tabSum : null, change: method === 'Cash' ? 0 : null,
        reference: method === 'Cash' ? '' : reference, cashier: actingStaff };
      if (!localWrite('food', food)) { alert('The wash was paid but the lounge tab could not be saved. Record it in F&B Checkout.'); return; }
      var all = tabs(); delete all[ticket.id]; saveTabs(all);
      var service = db.sales.find(function (s) { return s.id === paid.saleId; });
      if (service) combinedReceipt(service, food, tendered);
    };
    wrapped.aasTab = true;
    window.completeSale = wrapped;
  }
  function watch() {
    install();
    var content = document.getElementById('content');
    if (content && window.MutationObserver) new MutationObserver(function () { enhanceFood(); enhanceCheckout(); })
      .observe(content, { childList: true, subtree: true });
    enhanceFood(); enhanceCheckout();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', watch); else watch();
  window.addEventListener('load', install);
})();

/* 1.0.4: Simple flow — one transaction, no printed detailer copy.
   1. Cashier enters the order and taps "Save Service Order".
   2. Tap the detailer(s) who will do the car (e.g. JR, JAY). New staff added in Owner Control Center
      (role Wash or Detail) appear here automatically.
   3. When the car is done, "Receive Payment" marks it done and records the payment in one step.
   Incentives stay tracked per detailer (equal share when two or more work on one car). */
(function () {
  function roster() {
    return ((typeof ops !== 'undefined' && ops && ops.staff) || []).filter(function (p) { return /wash|detail/i.test(p.role || ''); });
  }
  function names(ticket) {
    return ticket.work && ticket.work.staff && ticket.work.staff.length
      ? ticket.work.staff.map(function (p) { return p.name; }).join(' + ') : '';
  }
  function close() { document.getElementById('dialog').innerHTML = ''; }

  // Detailer picker. onSaved runs after a successful save (used to continue straight to payment).
  function pickDetailer(ticket, onSaved) {
    if (!ticket || !ticket.work || ticket.status !== 'OPEN') return;
    var people = roster();
    if (!people.length) {
      alert('No detailers yet. Owner: Owner Control Center → Add staff (role: Detailer), publish, then sync this device.');
      return;
    }
    var chosen = (ticket.work.staff || []).map(function (p) { return p.id; });
    var root = document.getElementById('dialog');
    function draw() {
      root.innerHTML = '<div class="modal-cover" role="dialog" aria-modal="true" aria-label="Assign detailer"><div class="modal">' +
        '<h2>Assign Detailer</h2><p style="font-size:20px;font-weight:900;margin:4px 0 12px">' + esc(ticket.draft.plate) + '</p>' +
        '<div class="aas-detailers">' + people.map(function (p) {
          var on = chosen.indexOf(p.id) !== -1;
          return '<button type="button" class="btn' + (on ? ' gold' : '') + '" data-detailer="' + esc(p.id) + '" aria-pressed="' + on + '">' +
            (on ? '✓ ' : '') + esc(p.name) + '</button>';
        }).join('') + '</div>' +
        '<p class="note">Tap one, or tap two to share the car.</p>' +
        '<div class="modal-actions"><button type="button" class="btn gold" id="aasSaveDetailer"' + (chosen.length ? '' : ' disabled') + '>' +
        (onSaved ? 'Save & Receive Payment' : 'Save') + '</button>' +
        '<button type="button" class="btn" id="aasCancelDetailer">Cancel</button></div></div></div>';
      root.querySelectorAll('[data-detailer]').forEach(function (b) {
        b.onclick = function () {
          var id = b.getAttribute('data-detailer'), i = chosen.indexOf(id);
          if (i === -1) chosen.push(id); else chosen.splice(i, 1);
          draw();
        };
      });
      root.querySelector('#aasCancelDetailer').onclick = close;
      root.querySelector('#aasSaveDetailer').onclick = function () {
        if (!chosen.length) return;
        var team = people.filter(function (p) { return chosen.indexOf(p.id) !== -1; });
        var shares = team.map(function (p, j) {
          return { id: p.id, bps: Math.round((j + 1) * 10000 / team.length) - Math.round(j * 10000 / team.length) };
        });
        var lines = ticket.items.map(function (item) { return { id: item.id, shares: shares.map(function (s) { return { id: s.id, bps: s.bps }; }) }; });
        var work = Object.assign({}, ticket.work, { staff: team, lines: lines });
        delete work.splitProof;
        if (!saveWork(ticket, { work: work }, 'WASHERS_ASSIGNED')) return;
        close();
        if (onSaved) onSaved();
      };
    }
    draw();
  }

  function install() {
    if (typeof window.completeSale !== 'function' || window.completeSale.aasSimple) return;
    window.openAssignment = function (ticket) { pickDetailer(ticket); };

    // On-screen order only; nothing to print for the detailer.
    window.showTicket = function (ticket) {
      var open = ticket.status === 'OPEN';
      document.getElementById('dialog').innerHTML = '<div class="modal-cover" role="dialog" aria-modal="true" aria-label="Service order"><div class="modal">' +
        '<h2>Service Order</h2><p style="font-size:20px;font-weight:900;margin:4px 0">' + esc(ticket.draft.plate) + '</p>' +
        '<p>' + esc(ticket.draft.customerName) + ' · ' + esc(ticket.draft.model || types[ticket.draft.type] || '') + '</p>' +
        '<div class="ticket-items">' + orderSummary(ticket) + '</div>' +
        '<p><strong>Detailer:</strong> ' + esc(names(ticket) || 'not assigned') + '</p>' +
        '<div class="modal-actions">' + (open ? '<button class="btn" data-assign="' + esc(ticket.id) + '">Change detailer</button>' : '') +
        '<button class="btn" data-action="close">Close</button></div></div></div>';
    };
    window.showTicket.aasServiceOrder = true;

    // Service Tickets list: detailer name + change; no separate "Mark Service Done" step.
    window.workControls = function (ticket) {
      if (!ticket.work) return '';
      var who = names(ticket);
      return '<p><strong>Detailer:</strong> ' + esc(who || 'not assigned') + '</p>' +
        (ticket.status === 'OPEN' ? '<div class="buttons"><button class="btn" data-assign="' + esc(ticket.id) + '">' +
          (who ? 'Change detailer' : 'Assign detailer') + '</button></div>' : '');
    };

    // Receive Payment = service done + payment, one step.
    var inner = window.completeSale;
    var wrapped = function () {
      var self = this, args = arguments;
      var ticket = typeof currentTicket === 'function' ? currentTicket() : null;
      if (!ticket || ticket.status !== 'OPEN' || !ticket.work) return inner.apply(self, args);
      if (!ticket.work.staff || !ticket.work.staff.length) {
        pickDetailer(ticket, function () { window.completeSale.apply(self, args); });
        return;
      }
      if (!ticket.doneAt && !saveWork(ticket, { doneAt: new Date().toISOString() }, 'SERVICE_DONE')) return;
      return inner.apply(self, args);
    };
    wrapped.aasSimple = true;
    wrapped.aasTab = true;
    window.completeSale = wrapped;
  }

  // Wording + remove the extra instruction blocks.
  function tidy() {
    var c = document.getElementById('content');
    if (!c) return;
    c.querySelectorAll('.security-note').forEach(function (n) {
      if (/^Step 1: cashier saves/.test(n.textContent)) n.remove();
    });
    c.querySelectorAll('section.panel').forEach(function (p) {
      var t = p.querySelector('.ptitle');
      if (t && /^Cashier \/ Service Intake/.test(t.textContent)) p.remove();
    });
    c.querySelectorAll('button').forEach(function (b) {
      var t = b.textContent.trim();
      if (t === '1. Create Service Ticket (Before Wash)') b.textContent = 'Save Service Order';
      else if (t === 'Show customer service ticket' || t === 'Service Ticket') b.textContent = 'View order';
      else if (t === '+ New Service Ticket') b.textContent = '+ New Service Order';
      else if (t === '✓ Complete Sale & Receipt' && typeof activeTicketId !== 'undefined' && activeTicketId) b.textContent = '✓ Done — Receive Payment';
    });
  }

  function start() {
    install();
    var c = document.getElementById('content');
    if (c && window.MutationObserver) new MutationObserver(tidy).observe(c, { childList: true, subtree: true });
    tidy();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
  window.addEventListener('load', install);
})();

/* 1.0.4: customer receipt footer. Detailer names never print; who washed stays internal (incentive tracking). */
(function () {
  function footer() {
    var d = document.getElementById('dialog');
    if (!d) return;
    d.querySelectorAll('.receipt').forEach(function (r) {
      r.querySelectorAll('.rr').forEach(function (row) {
        if (/washer|detailer/i.test((row.querySelector('span') || {}).textContent || '')) row.remove();
      });
      if (r.querySelector('.aas-thanks')) return;
      var f = document.createElement('div');
      f.className = 'aas-thanks';
      f.style.cssText = 'text-align:center;margin-top:8px;font-size:11px;line-height:1.4';
      f.innerHTML = 'Thank you for choosing AESTHETIC AUTO SPA.<br>See you for your next Premium Wash!<br><b>#AASPremiumWash</b>';
      r.appendChild(f);
    });
  }
  function start() {
    var d = document.getElementById('dialog');
    if (d && window.MutationObserver) new MutationObserver(footer).observe(d, { childList: true, subtree: true });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();

/* 1.0.5: Dashboard for Owner, Cashier and CFO — two big buttons:
     SERVICE ORDER  → new car / new client (wash, detailing, add-ons)
     BILLING        → cars waiting for payment; Receive Payment from here
   "Service Ticket" is now called "Service Order" everywhere. CFO can also take orders and payments
   (needs the matching Code.gs update: cashierAccess allows 'cfo'). */
(function () {
  var signedIn = false;

  function canOperate() { return !!(access && ['owner', 'cashier', 'cfo'].indexOf(access.role) !== -1); }

  function openOrders() { return (db.tickets || []).filter(function (t) { return t.status === 'OPEN'; }); }

  function dashboard() {
    var open = openOrders().length;
    document.getElementById('content').innerHTML =
      '<h1 style="margin-bottom:4px">Hello, ' + esc(access.name || '') + '</h1>' +
      '<p class="note" style="margin-top:0">' + esc(access.role === 'cfo' ? 'CFO' : access.role === 'owner' ? 'Owner' : 'Cashier') + ' · What do you need?</p>' +
      '<div class="aas-dash">' +
      '<button type="button" class="aas-big gold" data-aas-go="order"><span class="aas-big-ico">✦</span>SERVICE ORDER<small>New client · wash, detailing, add-ons</small></button>' +
      '<button type="button" class="aas-big" data-aas-go="billing"><span class="aas-big-ico">₱</span>BILLING<small>Receive payment' +
      (open ? ' · <b>' + open + ' car' + (open > 1 ? 's' : '') + ' waiting</b>' : '') + '</small></button></div>';
  }

  // Client name big first, then brand / model + color, then plate.
  function carHead(t) {
    var color = window.aasCarColor ? window.aasCarColor(t) : '';
    var car = [t.draft.model || types[t.draft.type] || '', color].filter(Boolean).join(' · ');
    return '<h3 class="aas-client">' + esc(t.draft.customerName) + '</h3>' +
      '<p class="aas-car">' + esc(car) + '</p>' +
      '<p class="aas-plate">' + esc(t.draft.plate) + '</p>';
  }

  function billing() {
    var open = openOrders().sort(function (a, b) { return a.createdAt.localeCompare(b.createdAt); });
    var today = typeof manilaDay === 'function' ? manilaDay() : '';
    var paidAt = function (t) { var sl = (db.sales || []).find(function (x) { return x.id === t.saleId; }); return sl ? sl.createdAt : t.createdAt; };
    var paid = (db.tickets || []).filter(function (t) { return t.status === 'PAID' && (!today || localDate(paidAt(t)) === today); })
      .sort(function (a, b) { return paidAt(b).localeCompare(paidAt(a)); });
    var who = function (t) { return t.work && t.work.staff && t.work.staff.length ? t.work.staff.map(function (p) { return p.name; }).join(' + ') : ''; };
    return '<h1>Billing</h1><p class="note">Cars waiting for payment. Tap <b>Receive Payment</b> when the car is done.</p>' +
      '<div class="buttons" style="margin:8px 0 14px"><button class="btn gold" data-aas-go="order">+ New Service Order</button></div>' +
      (open.length ? open.map(function (t) {
        return '<div class="ticket-panel"><div class="ticket-row"><div>' + carHead(t) +
          '<p>' + esc(t.items.map(function (x) { return x.name; }).join(' + ')) + '</p>' +
          '<p><strong>Detailer:</strong> ' + esc(who(t) || 'not assigned') + ' · ' + esc(humanDate(t.createdAt)) + '</p></div>' +
          '<div><strong style="font-size:24px;color:#ffd24b">' + php(t.amount) + '</strong></div></div>' +
          '<div class="buttons"><button class="btn gold" data-action="payTicket" data-id="' + esc(t.id) + '">Receive Payment</button>' +
          '<button class="btn" data-assign="' + esc(t.id) + '">' + (who(t) ? 'Change detailer' : 'Assign detailer') + '</button>' +
          (access && access.role === 'owner' ? '<button class="btn warn" data-action="cancelTicket" data-id="' + esc(t.id) + '">Cancel order</button>' : '') +
          '</div></div>';
      }).join('') : '<div class="empty">No cars waiting for payment.</div>') +
      (paid.length ? '<h2 style="margin-top:22px">Paid today (' + paid.length + ')</h2>' + paid.map(function (t) {
        return '<div class="ticket-panel"><div class="ticket-row"><div>' + carHead(t) +
          '<p><span class="status-label paid">PAID</span> ' + php(t.amount) + ' · ' + esc(humanDate(paidAt(t))) + '</p></div></div>' +
          '<div class="buttons"><button class="btn gold" data-action="ticketReceipt" data-id="' + esc(t.id) + '">🖨 Print customer copy</button></div></div>';
      }).join('') : '');
  }

  function install() {
    if (window.render && window.render.aasDash) return;

    // CFO may operate the cashier device too.
    window.ensureCashier = function () {
      if (canOperate() && pairing && pairing.endpoint === accessEndpoint && menu) return true;
      alert('Pair this device in Settings before recording live transactions.');
      return false;
    };
    window.showTickets = billing;

    // Orders are final once saved. Only the Owner can cancel one.
    window.cancelTicket = function (id) {
      if (!access || access.role !== 'owner') { alert('Only the Owner can cancel a service order.'); return; }
      var t = db.tickets.find(function (x) { return x.id === id; });
      if (!t || t.status !== 'OPEN') return;
      var reason = prompt('Reason for cancelling ' + t.draft.plate + ' (' + t.draft.customerName + '):');
      if (reason === null) return;
      if (reason.trim().length < 5) { alert('Enter a reason of at least 5 characters.'); return; }
      if (!confirm('Cancel the service order for ' + t.draft.plate + '? This cannot be undone.')) return;
      t.status = 'CANCELLED'; t.cancellationReason = reason.trim(); t.cancelledAt = new Date().toISOString();
      trace('CANCELLED_REVIEW', t, 'Owner: ' + reason.trim());
      persist();
      if (activeTicketId === id) activeTicketId = null;
      render();
    };
    var origLoadFinance = window.loadFinance;
    if (origLoadFinance) window.loadFinance = function () {
      if (!document.getElementById('financeResults')) return Promise.resolve();
      return origLoadFinance.apply(this, arguments);
    };

    var r = function () {
      var owner = access && access.role === 'owner';
      var cfo = access && access.role === 'cfo';
      if (access && !signedIn) {
        signedIn = true;
        if (tab === 'checkout') tab = 'home';
        if (cfo && pairing && pairing.endpoint === accessEndpoint && typeof syncMenu === 'function') {
          Promise.resolve(syncMenu()).then(function () { if (typeof drainQueue === 'function') drainQueue(); }).catch(function () {});
        }
      }
      if (!access) signedIn = false;
      var side = document.querySelector('.side');
      side.style.display = canOperate() ? '' : 'none';
      side.querySelectorAll('[data-tab=settings],[data-tab=audit],[data-tab=reports],[data-tab=finance],[data-action=weeklyIncentives]').forEach(function (b) {
        b.style.display = owner || (cfo && b.getAttribute('data-tab') === 'finance') ? '' : 'none';
      });
      document.querySelector('[data-connection]').style.display = owner ? '' : 'none';
      document.getElementById('queueStatus').hidden = !canOperate();
      document.getElementById('menuStatus').hidden = !canOperate();
      document.getElementById('staffSignOut').hidden = !access;
      document.getElementById('staffAccounts').hidden = !owner;
      document.querySelectorAll('.side [data-tab]').forEach(function (n) { n.classList.toggle('active', n.dataset.tab === tab); });
      if (!access) { signInScreen(); return; }
      // 1.0.12: Settings (device pairing, backup), Audit and Reports are Owner-only, even if opened directly.
      if (!owner && ['settings', 'audit', 'reports'].indexOf(tab) !== -1) tab = 'home';
      if (tab === 'finance' && !owner && !cfo) tab = 'home';
      if (tab === 'finance') { financeScreen(); return; }
      if (tab === 'home') { dashboard(); return; }
      accessRender();
    };
    r.aasDash = true;
    window.render = r;

    // After a payment, go back to the Dashboard (receipt stays on screen).
    var pay = window.completeSale;
    var afterPay = function () {
      var t = typeof currentTicket === 'function' ? currentTicket() : null;
      var out = pay.apply(this, arguments);
      if (t && t.status === 'PAID') { tab = 'home'; render(); }
      return out;
    };
    afterPay.aasSimple = afterPay.aasTab = true;
    window.completeSale = afterPay;

    // Sidebar: Dashboard on top; "New Checkout" → Service Order; "Service Tickets" → Billing.
    var nav = document.getElementById('nav');
    if (nav && !nav.querySelector('[data-tab=home]')) {
      var home = document.createElement('button');
      home.setAttribute('data-tab', 'home');
      home.innerHTML = '<span class="ico">⌂</span>Dashboard';
      nav.insertBefore(home, nav.firstChild);
      var co = nav.querySelector('[data-tab=checkout]');
      if (co) co.innerHTML = '<span class="ico">✦</span>Service Order';
      var tk = nav.querySelector('[data-tab=tickets]');
      if (tk) { tk.innerHTML = '<span class="ico">₱</span>Billing'; nav.insertBefore(tk, co ? co.nextSibling : null); }
    }
    document.getElementById('staffSignOut').addEventListener('click', function () { tab = 'home'; signedIn = false; });
  }

  document.addEventListener('click', function (e) {
    var b = e.target.closest('[data-aas-go]');
    if (!b) return;
    if (b.getAttribute('data-aas-go') === 'order') {
      if (typeof activeTicketId !== 'undefined' && activeTicketId) resetCart();
      setTab('checkout');
    } else setTab('tickets');
  });

  // "Service Ticket" → "Service Order" in all wording.
  function words(root) {
    if (!root) return;
    var w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
    var n;
    while ((n = w.nextNode())) {
      if (/[Ss]ervice [Tt]icket|\b[Tt]icket\b|^New Checkout$/.test(n.nodeValue)) {
        n.nodeValue = n.nodeValue.replace(/SERVICE TICKET/g, 'SERVICE ORDER').replace(/[Ss]ervice ticket/g, function (m) { return m[0] + 'ervice order'; })
          .replace(/Service Ticket/g, 'Service Order').replace(/\bLeave payment \/ new ticket\b/, 'New service order')
          .replace(/Back to all tickets/, 'Back to Billing').replace(/Checked-in ticket/, 'Service order')
          .replace(/^Ticket$/, 'Order').replace(/^New Checkout$/, 'Service Order');
      }
    }
  }
  function start() {
    install();
    ['content', 'dialog'].forEach(function (id) {
      var el = document.getElementById(id);
      if (el && window.MutationObserver) new MutationObserver(function () { words(el); }).observe(el, { childList: true, subtree: true, characterData: false });
    });
    if (typeof tab !== 'undefined' && tab === 'checkout' && !access) tab = 'home';
    render();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();

/* 1.0.5: Car color. Asked on the Service Order next to make / model, remembered per plate on this device,
   and shown in Billing. Stored with the order on the device only (not sent to the Google Sheet). */
(function () {
  var KEY = 'aas_vehicle_colors_v1';
  function colors() { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch (e) { return {}; } }
  function plateKey(p) { return String(p || '').toUpperCase().replace(/[^A-Z0-9]/g, ''); }
  window.aasCarColor = function (ticket) {
    return (ticket && ticket.draft && ticket.draft.color) || colors()[plateKey(ticket && ticket.draft && ticket.draft.plate)] || '';
  };

  function addField() {
    var model = document.getElementById('model');
    if (!model || document.getElementById('aasColor')) return;
    if (typeof cart === 'undefined') return;
    if (!cart.color) cart.color = colors()[plateKey(cart.plate)] || '';
    var f = document.createElement('div');
    f.className = 'field';
    f.innerHTML = '<label for="aasColor">Car color</label><input id="aasColor" placeholder="White" maxlength="40" list="aasColorList">' +
      '<datalist id="aasColorList">' + ['White', 'Black', 'Silver', 'Gray', 'Red', 'Blue', 'Pearl White', 'Brown', 'Beige', 'Green', 'Orange', 'Yellow', 'Maroon']
        .map(function (c) { return '<option value="' + c + '">'; }).join('') + '</datalist>';
    var input = f.querySelector('input');
    input.value = cart.color || '';
    input.addEventListener('input', function () { cart.color = input.value; });
    model.closest('.field').insertAdjacentElement('afterend', f);
  }

  function install() {
    if (typeof window.createTicket !== 'function' || window.createTicket.aasColor) return;
    var orig = window.createTicket;
    var wrapped = function () {
      var color = (typeof cart !== 'undefined' && cart.color ? String(cart.color) : '').trim();
      var before = db.tickets.length;
      var out = orig.apply(this, arguments);
      if (color && db.tickets.length > before) {
        var t = db.tickets[db.tickets.length - 1];
        t.draft.color = color;
        cart.color = color;
        persist();
        var all = colors(); all[plateKey(t.draft.plate)] = color;
        try { localStorage.setItem(KEY, JSON.stringify(all)); } catch (e) {}
      }
      return out;
    };
    wrapped.aasColor = true;
    window.createTicket = wrapped;
  }

  function start() {
    install();
    var c = document.getElementById('content');
    if (c && window.MutationObserver) new MutationObserver(addField).observe(c, { childList: true, subtree: true });
    addField();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
  window.addEventListener('load', install);
})();

/* 2.0 (printer integration): thermal printing through the local print bridge (print-bridge/server.mjs, http://localhost:4000).
   - One receipt prints automatically after every payment (Billing → Receive Payment, lounge tab, F&B checkout),
     with the cash drawer kick in the same job. Each receipt prints once: a second press asks before a REPRINT.
   - Printer status pill (bottom right) checks the bridge every few seconds and says what to do when it is not ready.
   - Printer panel: choose the printer, Test print, Open drawer, Reprint last receipt, Browser print.
   - Bridge offline → the normal print dialog (browser / Electron) is the fallback. */
(function () {
  // Override only for testing a second bridge: localStorage 'aas.bridgeUrl' = 'http://localhost:4001'.
  var BRIDGE = (function () { try { return localStorage.getItem('aas.bridgeUrl') || 'http://localhost:4000'; } catch (e) { return 'http://localhost:4000'; } })();
  var PRINTED_KEY = 'aas.printedReceipts';
  var last = null;          // receipt payload currently on screen
  var lastPrinted = null;   // last receipt sent to the printer (for "Reprint last receipt")
  var justPaid = false;
  var busy = false;         // a print job from this screen is running
  var status = { state: 'checking', text: 'Checking printer…', health: null };

  /* ---------- small helpers ---------- */
  function req(path, opts, ms) {
    var ctl = window.AbortController ? new AbortController() : null;
    var t = setTimeout(function () { if (ctl) ctl.abort(); }, ms || 3000);
    opts = opts || {};
    if (ctl) opts.signal = ctl.signal;
    opts.cache = 'no-store';
    return fetch(BRIDGE + path, opts)
      .then(function (r) { return r.json().catch(function () { return { ok: r.ok }; }); })
      .then(function (j) { clearTimeout(t); return j; }, function (e) { clearTimeout(t); throw e; });
  }
  function post(path, body, ms) {
    return req(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) }, ms);
  }
  function printedMap() { try { return JSON.parse(localStorage.getItem(PRINTED_KEY) || '{}') || {}; } catch (e) { return {}; } }
  function markPrinted(key) {
    if (!key) return;
    var m = printedMap(); m[key] = new Date().toISOString();
    var keys = Object.keys(m).sort(function (a, b) { return m[a].localeCompare(m[b]); });
    while (keys.length > 500) delete m[keys.shift()];
    try { localStorage.setItem(PRINTED_KEY, JSON.stringify(m)); } catch (e) { /* storage full: bridge still de-duplicates */ }
  }
  function wasPrinted(key) { return !!(key && printedMap()[key]); }
  function manila(iso) {
    try { return new Date(iso).toLocaleString('en-PH', { timeZone: 'Asia/Manila', month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit' }); }
    catch (e) { return iso; }
  }
  var round2 = function (n) { return Math.round(Number(n || 0) * 100) / 100; };

  /* ---------- receipt payloads ---------- */
  function payload(sale, food) {
    var ticket = sale.ticketId ? (db.tickets || []).find(function (t) { return t.id === sale.ticketId; }) : null;
    var foodTotal = food ? food.total : 0;
    return {
      key: sale.receiptNo + (food ? '+' + food.receiptNo : ''),
      ticketNo: sale.ticketNo || '', receiptNo: sale.receiptNo || '', foodReceiptNo: food ? food.receiptNo : '',
      date: manila(sale.createdAt), customerName: sale.customerName || '', plate: sale.plate || '', model: sale.model || '',
      color: ticket && window.aasCarColor ? window.aasCarColor(ticket) : '',
      vehicleType: (typeof types !== 'undefined' && types[sale.vehicleType]) || '',
      cashier: sale.cashier || '',
      items: (sale.items || []).map(function (i) { return { name: i.name, amount: i.amount }; }),
      food: food ? food.items.map(function (i) { return { name: i.name, qty: i.qty, amount: i.amount }; }) : [],
      total: round2(sale.total + foodTotal), status: sale.voidedAt ? 'VOIDED' : 'PAID', payment: sale.payment,
      received: sale.payment === 'Cash' && sale.tendered != null ? round2(food ? Number(sale.tendered) + foodTotal : sale.tendered) : null,
      change: sale.payment === 'Cash' && sale.change != null ? sale.change : null,
      reference: sale.reference || ''
    };
  }
  function foodPayload(sale) {
    return {
      key: sale.receiptNo, ticketNo: '', receiptNo: sale.receiptNo || '', date: manila(sale.createdAt), cashier: sale.cashier || '',
      items: [], food: (sale.items || []).map(function (i) { return { name: i.name, qty: i.qty, amount: i.amount }; }),
      total: sale.total, status: sale.voidedAt ? 'VOIDED' : 'PAID', payment: sale.payment,
      received: sale.payment === 'Cash' ? sale.tendered : null, change: sale.payment === 'Cash' ? sale.change : null,
      reference: sale.reference || ''
    };
  }

  /* ---------- printing ---------- */
  function note(text, bad) {
    var d = document.querySelector('#dialog .modal');
    if (!d) return;
    var n = d.querySelector('.aas-print-note');
    if (!n) {
      n = document.createElement('p');
      n.className = 'aas-print-note';
      n.setAttribute('role', 'status');
      var bar = d.querySelector('.aas-paybar');
      if (bar) bar.appendChild(n); else d.appendChild(n);
    }
    n.style.cssText = 'font-weight:700;margin:8px 0 0;text-align:center;color:' + (bad ? '#ff9b9b' : '#9be39b');
    n.textContent = text;
  }
  function browserPrint() {
    var b = document.querySelector('#dialog [data-action=print]');
    if (b) { b.dataset.aasFallback = '1'; b.click(); } else window.print();
  }
  // opts: { reprint, openDrawer, auto }
  function printReceipt(p, opts) {
    opts = opts || {};
    if (!p) { browserPrint(); return Promise.resolve(false); }
    if (busy) return Promise.resolve(false);
    busy = true; refreshBar();
    note(opts.reprint ? 'Reprinting…' : 'Printing receipt…');
    var body = Object.assign({}, p, { reprint: !!opts.reprint, openDrawer: !!opts.openDrawer });
    return post('/print-receipt', body, 60000).then(function (r) {
      if (r && r.ok) {
        markPrinted(p.key); lastPrinted = p;
        note(r.duplicate ? '✓ Already printed — press REPRINT for another copy' : '✓ Receipt printed' + (r.via ? ' (' + r.via + ')' : ''));
        return true;
      }
      var err = (r && r.error) || 'Printer error';
      note('✗ ' + err + ' — fix it and press PRINT, or use Browser print.', true);
      return false;
    }, function () {
      note('✗ Print bridge not reachable. ' + bridgeHelp() + ' Or press Browser print.', true);
      return false;
    }).then(function (ok) { busy = false; refreshBar(); void check(); return ok; });
  }
  function bridgeHelp() {
    return /Win/.test(navigator.platform) ? 'Restart the cashier PC, or run print-bridge\\install-windows.cmd.'
      : 'Restart the cashier Mac, or run print-bridge/install-mac.sh.';
  }

  /* ---------- receipt top bar ---------- */
  function topBar() {
    var modal = document.querySelector('#dialog .modal');
    if (!modal || !modal.querySelector('.receipt') || modal.querySelector('.aas-paybar')) return;
    var bar = document.createElement('div');
    bar.className = 'aas-paybar';
    bar.innerHTML = (justPaid ? '<div class="aas-paid">✓ PAYMENT RECEIVED' + (last && last.plate ? ' · ' + esc(last.plate) : '') + '</div>' : '') +
      '<div class="aas-paybtns"><button type="button" class="btn gold" data-aas-print></button>' +
      '<button type="button" class="btn" data-action="close">Done</button></div>' +
      '<div class="aas-paybtns aas-paybtns-small"><button type="button" class="btn" data-aas-browser-print>Browser print</button>' +
      '<button type="button" class="btn" data-aas-printer-panel>Printer…</button></div>';
    modal.insertBefore(bar, modal.firstChild);
    modal.scrollTop = 0;
    refreshBar();
  }
  function refreshBar() {
    var b = document.querySelector('#dialog [data-aas-print]');
    if (!b) return;
    var again = last && wasPrinted(last.key);
    b.disabled = busy;
    b.textContent = busy ? '⏳ PRINTING…' : again ? '🖨 REPRINT CUSTOMER COPY' : '🖨 PRINT CUSTOMER COPY';
  }

  /* ---------- printer status pill + panel ---------- */
  function check() {
    return req('/health', null, 2500).then(function (h) {
      var p = h && h.printer;
      if (!p) status = { state: 'warn', text: 'No receipt printer found', health: h,
        help: 'Turn the printer on. Plug in its USB cable, or pair Bluetooth “Printer001”. Then choose it in Printer settings.' };
      else if (!p.online) status = { state: 'warn', text: 'Printer offline · ' + p.label, health: h,
        help: (p.detail || 'Printer is offline') + '. Check power, paper and the cable / Bluetooth.' };
      else if (h.lastError) status = { state: 'warn', text: 'Printer problem · ' + p.label, health: h, help: h.lastError };
      else status = { state: 'ok', text: 'Printer ready · ' + (h.via === 'bluetooth' ? 'Bluetooth' : 'USB'), health: h, help: p.label };
    }, function () {
      status = { state: 'down', text: 'Print bridge offline', health: null,
        help: bridgeHelp() + ' If Chrome asks to allow access to devices on your local network, click Allow. Receipts use Browser print until then.' };
    }).then(drawPill);
  }
  var pillCss = '#aas-print-pill{position:fixed;right:12px;bottom:12px;z-index:2147482000;border:0;border-radius:999px;padding:8px 14px;' +
    'font:700 13px/1.2 system-ui,sans-serif;box-shadow:0 2px 10px rgba(0,0,0,.4);cursor:pointer;max-width:70vw;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}' +
    '#aas-print-pill.ok{background:#1f6b35;color:#fff}#aas-print-pill.warn{background:#b7791f;color:#111}#aas-print-pill.down{background:#9b2c2c;color:#fff}' +
    '#aas-print-pill.checking{background:#333;color:#ddd}' +
    '#aas-print-panel{position:fixed;inset:0;z-index:2147483000;background:rgba(0,0,0,.72);display:flex;align-items:center;justify-content:center;padding:16px}' +
    '#aas-print-panel form{background:#15171a;color:#f9f9fa;border:1px solid #343638;border-radius:16px;padding:22px;width:min(480px,100%);display:grid;gap:12px;font-family:inherit;max-height:92vh;overflow:auto}' +
    '#aas-print-panel h2{margin:0;font-size:20px}#aas-print-panel label{display:grid;gap:6px;font-size:13px;color:#a6a9ad}' +
    '#aas-print-panel select{min-height:44px;border-radius:11px;background:#1d2024;color:#f9f9fa;border:1px solid #343638;padding:0 10px}' +
    '#aas-print-panel .row{display:flex;gap:8px;flex-wrap:wrap}#aas-print-panel .row button{flex:1}' +
    '#aas-print-panel button{min-height:44px;border-radius:11px;padding:0 14px;border:1px solid #343638;background:#1d2024;color:#f9f9fa;font-weight:700}' +
    '#aas-print-panel button.gold{background:#ffd24b;color:#111;border-color:#ffd24b}' +
    '#aas-print-panel p{margin:0;font-size:13px;line-height:1.5;color:#c9ccd0}#aas-print-panel .msg{font-weight:700;min-height:1.5em}' +
    '.aas-paybtns-small{margin-top:8px}.aas-paybtns-small .btn{min-height:40px!important;font-size:14px!important;font-weight:700!important}' +
    '@media print{#aas-print-pill,#aas-print-panel{display:none!important}}';
  function drawPill() {
    if (!document.body) return;
    if (!document.getElementById('aas-print-pill-css')) {
      var st = document.createElement('style'); st.id = 'aas-print-pill-css'; st.textContent = pillCss; document.head.appendChild(st);
    }
    // Only for signed-in staff screens (hidden on the sign-in page).
    var signedIn = !document.getElementById('staffLogin');
    var pill = document.getElementById('aas-print-pill');
    if (!pill) {
      pill = document.createElement('button');
      pill.id = 'aas-print-pill'; pill.type = 'button';
      pill.addEventListener('click', openPanel);
      document.body.appendChild(pill);
    }
    pill.hidden = !signedIn;
    pill.className = status.state;
    pill.textContent = (status.state === 'ok' ? '🟢 ' : status.state === 'checking' ? '… ' : '⚠️ ') + status.text;
    pill.title = status.help || '';
    var panelMsg = document.querySelector('#aas-print-panel .state');
    if (panelMsg) panelMsg.textContent = status.text + (status.help ? ' — ' + status.help : '');
  }
  function openPanel() {
    if (document.getElementById('aas-print-panel')) return;
    var wrap = document.createElement('div');
    wrap.id = 'aas-print-panel';
    wrap.innerHTML = '<form role="dialog" aria-modal="true" aria-label="Receipt printer">' +
      '<h2>Receipt printer</h2><p class="state"></p>' +
      '<label>Printer<select name="printer"><option value="auto">Automatic (USB first, then Bluetooth)</option></select></label>' +
      '<div class="row"><button type="button" class="gold" data-p="save">Save</button><button type="button" data-p="test">Test print</button></div>' +
      '<div class="row"><button type="button" data-p="reprint">Reprint last receipt</button><button type="button" data-p="drawer">Open cash drawer</button></div>' +
      '<div class="row"><button type="button" data-p="browser">Browser print</button><button type="button" data-p="close">Close</button></div>' +
      '<p class="msg" role="status"></p>' +
      '<p>58 mm paper, 32 characters per line. USB is used when the cable is in; otherwise Bluetooth. The bridge reconnects by itself when the printer is switched back on.</p>' +
      '</form>';
    document.body.appendChild(wrap);
    drawPill();
    var form = wrap.querySelector('form'), sel = form.querySelector('select'), msg = form.querySelector('.msg');
    var say = function (t, bad) { msg.textContent = t; msg.style.color = bad ? '#ff9b9b' : '#9be39b'; };
    req('/printers', null, 15000).then(function (d) {
      (d.printers || []).forEach(function (p) {
        var o = document.createElement('option');
        o.value = p.id; o.textContent = p.label + (p.receipt ? '' : ' (not a receipt printer?)') + ' — ' + (p.online ? 'ready' : p.detail || 'offline');
        sel.appendChild(o);
      });
      sel.value = d.selected || 'auto';
    }, function () { say('Print bridge offline: ' + bridgeHelp(), true); });
    wrap.addEventListener('click', function (e) { if (e.target === wrap) wrap.remove(); });
    form.addEventListener('click', function (e) {
      var b = e.target.closest('button[data-p]');
      if (!b) return;
      var act = b.dataset.p;
      if (act === 'close') { wrap.remove(); return; }
      if (act === 'browser') { wrap.remove(); browserPrint(); return; }
      if (act === 'reprint') {
        var p = lastPrinted || last;
        if (!p) { say('No receipt printed yet in this session. Open the receipt from Billing → Paid today.', true); return; }
        say('Reprinting ' + (p.ticketNo || p.receiptNo) + '…');
        post('/print-receipt', Object.assign({}, p, { reprint: true }), 60000)
          .then(function (r) { r && r.ok ? say('✓ Reprinted') : say('✗ ' + ((r && r.error) || 'failed'), true); }, function () { say('✗ Print bridge offline', true); });
        return;
      }
      b.disabled = true;
      var done = function () { b.disabled = false; void check(); };
      if (act === 'save') {
        post('/config', { printer: sel.value }, 15000).then(function (r) {
          var h = r && r.health;
          say(h && h.printer ? '✓ Using ' + h.printer.label + (h.printer.online ? '' : ' (offline now)') : '✗ That printer is not available', !(h && h.printer && h.printer.online));
        }, function () { say('✗ Print bridge offline', true); }).then(done);
      } else if (act === 'test') {
        say('Printing test slip…');
        post('/test-print', {}, 60000).then(function (r) {
          r && r.ok ? say('✓ Test slip sent' + (r.via ? ' to ' + r.via : '') + '. Both | marks at the edges must be visible.') : say('✗ ' + ((r && r.error) || 'failed'), true);
        }, function () { say('✗ Print bridge offline', true); }).then(done);
      } else if (act === 'drawer') {
        post('/open-drawer', {}, 30000).then(function (r) {
          r && r.ok ? say(r.drawer === 'disabled' ? 'Cash drawer is switched off in the bridge settings.' : '✓ Drawer signal sent. If it did not open, the drawer is not connected to the printer’s RJ11 port.')
            : say('✗ ' + ((r && r.error) || 'failed'), true);
        }, function () { say('✗ Print bridge offline', true); }).then(done);
      }
    });
  }
  window.aasPrinterPanel = openPanel;
  window.aasOpenDrawer = function () { return post('/open-drawer', {}, 30000).catch(function () { return { ok: false }; }); };

  /* ---------- hooks into the POS ---------- */
  function keepFlags(from, to) { Object.keys(from).forEach(function (k) { to[k] = from[k]; }); return to; }
  function install() {
    if (typeof window.receiptModal === 'function' && !window.receiptModal.aasBridge) {
      var rm = window.receiptModal;
      window.receiptModal = keepFlags(rm, function (s) { last = s && s.items ? payload(s) : null; justPaid = false; return rm.apply(this, arguments); });
      window.receiptModal.aasBridge = true;
    }
    if (typeof window.thermalReceipt === 'function' && !window.thermalReceipt.aasBridge) {
      var tr = window.thermalReceipt;
      window.thermalReceipt = keepFlags(tr, function (sale, kind) {
        last = sale && sale.items ? (kind === 'food' ? foodPayload(sale) : payload(sale)) : null; justPaid = false;
        return tr.apply(this, arguments);
      });
      window.thermalReceipt.aasBridge = true;
    }
    if (typeof window.completeSale === 'function' && !window.completeSale.aasBridge) {
      var pay = window.completeSale, paidAt = 0;
      var wrapped = function () {
        // Double tap on Receive Payment: the tap right after a payment is ignored (no second sale, no error popup).
        if (Date.now() - paidAt < 2500) return;
        var t = typeof currentTicket === 'function' ? currentTicket() : null;
        var foodBefore = ((db.operations && db.operations.food) || []).length;
        var out = pay.apply(this, arguments);
        var paid = t && db.tickets.find(function (x) { return x.id === t.id; });
        if (paid && paid.status === 'PAID') {
          var sale = db.sales.find(function (s) { return s.id === paid.saleId; });
          // Lounge tab paid with the wash: the F&B record written during this payment.
          var foods = (db.operations && db.operations.food) || [];
          var food = foods.length > foodBefore ? foods[foods.length - 1] : null;
          paidAt = Date.now();
          if (sale) {
            last = payload(sale, food); justPaid = true; topBar();
            var p1 = last;
            // One job: drawer kick + customer copy. Printed once per receipt (bridge and this device both check).
            if (!wasPrinted(p1.key)) void printReceipt(p1, { openDrawer: true, auto: true });
          }
        }
        return out;
      };
      keepFlags(pay, wrapped);
      wrapped.aasBridge = wrapped.aasSimple = wrapped.aasTab = true;
      window.completeSale = wrapped;
    }
    if (typeof window.finishFood === 'function' && !window.finishFood.aasBridge) {
      var ff = window.finishFood, foodPaidAt = 0;
      var fw = function () {
        if (Date.now() - foodPaidAt < 2500) return;   // double tap on F&B checkout
        var list = function () { return (db.operations && db.operations.food) || []; };
        var before = list().length;
        var out = ff.apply(this, arguments);
        if (list().length > before) {
          var sale = list()[list().length - 1];
          foodPaidAt = Date.now();
          last = foodPayload(sale); justPaid = true; topBar();
          if (!wasPrinted(last.key)) void printReceipt(last, { openDrawer: sale.payment === 'Cash', auto: true });
        }
        return out;
      };
      keepFlags(ff, fw);
      fw.aasBridge = fw.aasDrawer = true;
      window.finishFood = fw;
    }
  }

  window.addEventListener('click', function (e) {
    if (!e.target.closest) return;
    if (e.target.closest('#dialog [data-aas-printer-panel]')) { e.preventDefault(); openPanel(); return; }
    if (e.target.closest('#dialog [data-aas-browser-print]')) { e.preventDefault(); browserPrint(); return; }
    var big = e.target.closest('#dialog [data-aas-print]');
    var b = big || e.target.closest('#dialog [data-action=print]');
    if (!b) return;
    if (!big) {
      if (b.dataset.aasFallback) { delete b.dataset.aasFallback; return; }   // our own fallback click → normal print dialog
      if (!last || !document.querySelector('#dialog .receipt')) return;       // not a receipt (e.g. reports): untouched
    }
    e.preventDefault(); e.stopImmediatePropagation();
    var p = last;
    if (!p) { browserPrint(); return; }
    var again = wasPrinted(p.key);
    if (again && !confirm('This receipt was already printed.\n\nPrint another copy? It will be marked REPRINT.')) return;
    if (status.state === 'down') {
      // Bridge offline: check once more, then fall back to the print dialog.
      check().then(function () { if (status.state === 'down') browserPrint(); else void printReceipt(p, { reprint: again }); });
      return;
    }
    void printReceipt(p, { reprint: again });
  }, true);

  function loop() {
    check().then(function () { setTimeout(loop, status.state === 'ok' ? 8000 : 4000); });
  }
  function start() {
    install();
    var dlg = document.getElementById('dialog');
    if (dlg && window.MutationObserver) new MutationObserver(function () {
      if (!dlg.querySelector('.receipt')) { last = null; justPaid = false; } else topBar();
    }).observe(dlg, { childList: true, subtree: true });
    drawPill();
    if (window.MutationObserver) new MutationObserver(function () {
      var pill = document.getElementById('aas-print-pill');
      var signedIn = !document.getElementById('staffLogin');
      if (pill && pill.hidden === signedIn) drawPill();
    }).observe(document.getElementById('content') || document.body, { childList: true });
    loop();
    document.addEventListener('visibilitychange', function () { if (!document.hidden) void check(); });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
  window.addEventListener('load', function () { install(); setTimeout(install, 50); setTimeout(install, 1500); });
})();

/* 1.0.6: Service Order screen has no payment options — payment is taken in Billing only. */
(function () {
  function install() {
    if (typeof window.renderCart !== 'function' || window.renderCart.aasNoPay) return;
    var orig = window.renderCart;
    var wrapped = function () {
      var html = orig.apply(this, arguments);
      if (typeof activeTicketId !== 'undefined' && activeTicketId) return html;   // Billing → Receive Payment keeps it
      return html
        .replace(/<div class="ptitle">Payment[\s\S]*?(?=<div class="sepline"><\/div><button class="btn gold block")/, '')
        .replace(/<p class="smallprint">[\s\S]*?<\/p>/, '')
        .replace('Reset current checkout', 'Clear form');
    };
    wrapped.aasNoPay = true;
    window.renderCart = wrapped;
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', install); else install();
  window.addEventListener('load', install);
})();
