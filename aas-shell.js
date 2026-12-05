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
    '#aas-measure .modal-actions,#aas-measure .field{display:none!important}' +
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
