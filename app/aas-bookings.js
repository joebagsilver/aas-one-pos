/* AAS ONE POS — Online & Messenger Bookings.
 * Website and Facebook Messenger bookings are stored on the server (cloud/aas/bookings.py). This file adds the
 * Bookings tab, a new-booking alert with a chime (checked every 15 seconds), and "Convert to Job Order", which
 * fills in the normal Service Order screen. The cashier still creates the order there, so every existing price,
 * plate and washer check applies. A booking is never a sale. Works on the hosted POS with a password sign-in.
 */
(function () {
  'use strict';
  var API = '/api/v1/', POLL_MS = 15000, LINKS = 'aasBookingLinks', HEARD = 'aasBookingHeard';
  var data = null, error = '', active = null, busy = false, again = false, converting = false, moving = null, audio = null, installed = false;
  var LABEL = { pending: 'NEW', confirmed: 'CONFIRMED', in_bay: 'IN BAY', completed: 'COMPLETED', cancelled: 'CANCELLED' };
  var CAR = { mpv: 'MPV', suv: 'SUV' };

  function ready() {
    return !!(access && access.passwordSession && typeof hostedPasswordPOS === 'function' && hostedPasswordPOS());
  }
  function manager() { return !!access && (access.role === 'owner' || access.role === 'cfo'); }
  function store(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* storage full */ } }
  function read(key, fallback) {
    try { var v = JSON.parse(localStorage.getItem(key)); return v === null ? fallback : v; } catch (e) { return fallback; }
  }

  function api(method, path, body) {
    return fetch(API + path, {
      method: method, cache: 'no-store', signal: AbortSignal.timeout(12000),
      headers: Object.assign({ Authorization: 'Bearer ' + access.accessKey }, body ? { 'Content-Type': 'application/json' } : {}),
      body: body ? JSON.stringify(body) : undefined
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (out) {
        if (res.ok && out.ok) return out;
        var err = new Error(out.error || 'The server could not be reached. Try again.');
        err.status = res.status;
        throw err;
      });
    });
  }

  /* ---------- text ---------- */
  function car(b) { return [CAR[b.vehicle_type] || b.vehicle_type.charAt(0).toUpperCase() + b.vehicle_type.slice(1), b.vehicle_model].filter(Boolean).join(' · '); }
  function money(b) { return b.estimated_price == null ? 'Needs a quote' : (b.price_kind === 'from' ? 'from ' : '') + php(b.estimated_price); }
  function clock(t) { var h = Number(t.slice(0, 2)); return (h % 12 || 12) + ':' + t.slice(3) + (h < 12 ? ' AM' : ' PM'); }
  function dayName(d) {
    var today = manilaDay();
    var label = new Date(d + 'T00:00:00').toLocaleDateString('en-PH', { weekday: 'short', month: 'short', day: 'numeric' });
    return d === today ? 'Today · ' + label : d < today ? 'Earlier · ' + label : label;
  }
  function local(phone) { return '0' + phone.replace(/^\+63/, ''); }

  /* ---------- alert ---------- */
  function unlock() {
    try {
      audio = audio || new (window.AudioContext || window.webkitAudioContext)();
      if (audio.state === 'suspended') audio.resume();
    } catch (e) { /* no sound on this device */ }
  }
  document.addEventListener('pointerdown', unlock, true);
  function chime() {
    window.aasBookings.chimes++;
    if (!audio || audio.state !== 'running') return;
    [880, 1174.7, 1568].forEach(function (f, i) {
      var o = audio.createOscillator(), g = audio.createGain(), t = audio.currentTime + i * 0.18;
      o.frequency.value = f; o.connect(g); g.connect(audio.destination);
      g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(0.4, t + 0.02); g.gain.exponentialRampToValueAtTime(0.0001, t + 0.5);
      o.start(t); o.stop(t + 0.55);
    });
  }

  function chrome() {
    var on = ready(), n = on && data ? Math.max(0, data.pending - (active && active.status === 'pending' ? 1 : 0)) : 0;
    var button = document.querySelector('#nav [data-tab=bookings]'), pill = document.getElementById('aasBookingPill');
    if (button) {
      button.style.display = on ? '' : 'none';
      button.classList.toggle('active', tab === 'bookings');
      var badge = button.querySelector('.aas-bk-badge');
      badge.textContent = n; badge.hidden = !n;
    }
    if (pill) {
      pill.hidden = !n || tab === 'bookings';
      pill.textContent = '🔔 ' + n + ' new booking' + (n === 1 ? '' : 's');
    }
  }

  /* ---------- polling ---------- */
  function flushLinks() {
    return read(LINKS, []).reduce(function (chain, link) {
      return chain.then(function () {
        return api('PATCH', 'online-bookings/' + link.id, { status: 'in_bay', ticket_id: link.ticketId }).catch(function (e) {
          if (!e.status || e.status === 401 || e.status >= 500) throw e;     // offline or signed out: retry later
          alert('Booking ' + link.code + ': ' + e.message + ' Check Billing for a repeated Service Order.');
        }).then(function () {
          store(LINKS, read(LINKS, []).filter(function (x) { return x.ticketId !== link.ticketId; }));
        });
      });
    }, Promise.resolve()).catch(function () { /* kept for the next check */ });
  }
  function poll() {
    if (!ready()) { data = null; chrome(); return Promise.resolve(); }
    if (busy) { again = true; return Promise.resolve(); }      // check once more when this one ends
    if (!navigator.onLine) return Promise.resolve();
    busy = true;
    return flushLinks().then(function () { return api('GET', 'online-bookings'); }).then(function (out) {
      data = out; error = '';
      if (out.latest_pending_id > read(HEARD, 0)) { store(HEARD, out.latest_pending_id); chime(); }
    }).catch(function (e) { error = e.message; }).then(function () {
      busy = false; chrome(); draw();
      if (again) { again = false; return poll(); }
    });
  }

  /* ---------- screen ---------- */
  function told(b) {
    var n = b.notice, word = n && { confirmed: 'confirmation', rescheduled: 'new time', cancelled: 'cancellation' }[n.kind];
    if (!n || b.status !== (n.kind === 'rescheduled' ? 'confirmed' : n.kind)) return '';
    if (n.status === 'sent') return '<p class="note">✓ The ' + word + ' was sent to the customer by ' + (n.channel === 'sms' ? 'text message' : 'Messenger') + '</p>';
    if (n.status === 'queued') return '<p class="note">Sending the ' + word + ' to the customer…</p>';
    return '<p class="security-note">The ' + word + ' was not sent.</p><a class="btn gold" style="display:inline-flex;align-items:center;text-decoration:none;border-radius:11px;margin:0 0 10px" href="sms:' +
      esc(b.customer_phone) + '?&body=' + encodeURIComponent(n.text || '') + '">✉ Send text (already written)</a>';
  }
  function picker(b) {
    if (!moving || moving.id !== b.id) return '';
    var now = new Date(Date.now() + 288e5).toISOString(), days = [], html;
    var chip = function (what, value, label, on) { return '<button type="button" class="chip" aria-pressed="' + !!on + '" style="' + (on ? 'border-color:#ffd24b;color:#ffd24b' : '') + '" data-aas-bk="' + what + '" data-id="' + b.id + '" data-value="' + value + '">' + label + '</button>'; };
    for (var i = 0; i < 14; i++) days.push(new Date(Date.now() + 288e5 + i * 864e5).toISOString().slice(0, 10));
    var times = function (d) { return [8, 9, 10, 11, 12, 13, 14, 15, 16, 17].map(function (h) { return (h < 10 ? '0' : '') + h + ':00'; }).filter(function (t) { return d + 'T' + t > now.slice(0, 16); }); };
    html = '<div class="aas-bk-move"><p><b>1. Tap the new day</b></p><div class="choices">' + days.filter(function (d) { return times(d).length; }).map(function (d) { return chip('day', d, esc(dayName(d)), d === moving.day); }).join('') + '</div>';
    if (moving.day) html += '<p><b>2. Tap the new time</b> — the customer is told right away</p><div class="choices">' + times(moving.day).map(function (t) { return chip('at', t, clock(t)); }).join('') + '</div>';
    return html + '</div>';
  }
  function card(b) {
    var open = b.status === 'pending' || b.status === 'confirmed';
    var act = function (name, label, cls) { return '<button type="button" class="btn ' + cls + '" data-aas-bk="' + name + '" data-id="' + b.id + '">' + label + '</button>'; };
    return '<div class="ticket-panel aas-bk-' + b.status + '"><div class="ticket-row"><div>' +
      '<p><span class="status-label">' + LABEL[b.status] + '</span> <b>' + esc(b.booking_code) + '</b> · ' + (b.source === 'messenger' ? '💬 Messenger' : '🌐 Website') + '</p>' +
      '<h3 class="aas-client">' + esc(b.customer_name) + '</h3>' +
      '<p class="aas-car">' + esc(car(b)) + (b.plate_number ? ' · ' + esc(b.plate_number) : '') + '</p>' +
      '<p>' + esc(b.service_name) + '</p>' + (b.notes ? '<p class="note">📝 ' + esc(b.notes) + '</p>' : '') + told(b) +
      '</div><div style="text-align:right"><strong style="font-size:22px;color:#ffd24b">' + clock(b.scheduled_time) + '</strong><p><b>' + money(b) + '</b></p></div></div>' +
      '<div class="buttons">' + (open ? act('convert', 'Convert to Job Order', 'gold') : '') +
      (b.status === 'pending' ? act('confirm', '✓ Confirm slot', '') : '') +
      (open ? act('move', moving && moving.id === b.id ? 'Close' : '🗓 Reschedule', '') : '') +
      (b.status === 'in_bay' ? act('complete', 'Mark completed', '') : '') +
      '<a class="btn" href="tel:' + esc(b.customer_phone) + '" style="display:inline-flex;align-items:center;justify-content:center;text-decoration:none;border-radius:11px;white-space:nowrap">📞 ' + esc(local(b.customer_phone)) + '</a>' +
      (open ? act('cancel', 'Cancel booking', 'danger') : '') + '</div>' + (open ? picker(b) : '') + '</div>';
  }
  function listHtml() {
    if (!data) return '<div class="empty">' + (error ? esc(error) : 'Loading bookings…') + '</div>';
    var out = error ? '<p class="security-note">' + esc(error) + ' Showing the last list.</p>' : '';
    var fresh = data.bookings.filter(function (b) { return b.status === 'pending'; });
    var rest = data.bookings.filter(function (b) { return b.status !== 'pending'; });
    if (fresh.length) out += '<h2>Needs confirmation (' + fresh.length + ')</h2>' + groups(fresh);
    if (rest.length) out += '<h2 style="margin-top:22px">Schedule</h2>' + groups(rest);
    return out + (data.bookings.length ? '' : '<div class="empty">No bookings yet.<br>Website and Messenger bookings appear here automatically.</div>');
  }
  function groups(list) {
    var day = '';
    return list.map(function (b) {
      var head = b.scheduled_date === day ? '' : '<h3 style="margin:14px 0 6px">' + esc(dayName(b.scheduled_date)) + '</h3>';
      day = b.scheduled_date;
      return head + card(b);
    }).join('');
  }
  function settingsHtml() {
    if (!manager() || !data) return '';
    var s = data.settings;
    return '<details class="panel" id="aasBkSettings" style="margin-top:22px"><summary>Online booking limits</summary><div class="formgrid" style="margin-top:12px">' +
      '<div class="field"><label for="aasBkSlot">Online bookings per hour (0 = no limit)</label><input id="aasBkSlot" type="number" min="0" max="20" value="' + s.slot_capacity + '"></div>' +
      '<div class="field"><label for="aasBkDay">Online bookings per day (0 = no limit)</label><input id="aasBkDay" type="number" min="0" max="200" value="' + s.daily_cap + '"></div>' +
      '<div class="field"><label for="aasBkOn">Online booking</label><select id="aasBkOn"><option value="1"' + (s.accepting ? ' selected' : '') + '>On</option><option value="0"' + (s.accepting ? '' : ' selected') + '>Off</option></select></div>' +
      '</div><button type="button" class="btn gold" data-aas-bk="settings" style="margin-top:12px">Save limits</button></details>';
  }
  function draw() {
    if (tab !== 'bookings' || !access) return;
    var list = document.getElementById('aasBkList'), html = listHtml();
    if (!list) return;
    if (list.aasHtml !== html) { list.innerHTML = html; list.aasHtml = html; }
    var box = document.getElementById('aasBkSettingsBox');
    if (box && !box.firstChild) box.innerHTML = settingsHtml();
  }
  function screen() {
    document.getElementById('content').innerHTML = head('Bookings', 'Website and Facebook Messenger bookings. New ones appear here by themselves.') +
      '<div id="aasBkList"></div><div id="aasBkSettingsBox"></div>';
    draw();
  }

  /* ---------- convert to Service Order ---------- */
  function applyServices(b) {
    var amount = function (entry) { return entry.starts ? (entry.min == null ? price(entry, cart.type) : entry.min) : price(entry, cart.type); };
    var wash = pkg(b.service_id);
    cart.addons = {}; cart.approvals = {}; serviceExplicit = false;
    if (wash && price(wash, cart.type) != null) { cart.packageId = wash.id; serviceExplicit = true; }
    (wash ? b.addons : [b.service_id].concat(b.addons)).forEach(function (id) {
      var entry = addon(id);
      if (entry && price(entry, cart.type) != null && included().indexOf(id) < 0) cart.addons[id] = amount(entry);
    });
  }
  function convert(b) {
    if (!ensureCashier()) return;
    if (!activeTicketId && (cart.customerName || cart.plate || cart.model) &&
      !confirm('Replace the unsaved Service Order on screen with booking ' + b.booking_code + '?')) return;
    converting = true;
    try {
      resetCart();
      active = b;
      cart.customerName = b.customer_name; cart.phone = local(b.customer_phone); cart.plate = b.plate_number;
      cart.notes = 'Booking ' + b.booking_code + (b.notes ? ' — ' + b.notes : '');
      var key = vehicleModelKey(b.vehicle_model);
      var listed = key && Object.keys(allVehicleModels()).find(function (name) { return vehicleModelKey(name) === key; });
      if (listed) selectVehicleModel(listed, vehicleBrandForModel(listed)); else cart.type = b.vehicle_class;
      applyServices(b);
    } finally { converting = false; }
    setTab('checkout');
    window.scrollTo(0, 0);
  }
  function banner() {
    if (activeTicketId) active = null;
    var content = document.getElementById('content');
    if (tab !== 'checkout' || !active || !content || !access) return;
    var todo = [], now = total();
    if (!classForModel(cart.model)) todo.push('choose the car brand and model');
    if (!cart.plate.trim()) todo.push('enter the plate');
    if (!serviceExplicit) todo.push('tap the main wash');
    var changed = classForModel(cart.model) && active.estimated_price != null && now !== active.estimated_price;
    content.insertAdjacentHTML('afterbegin', '<div class="panel" id="aasBkBanner" style="border-color:#665219;margin-bottom:14px"><div class="ptitle">Booking ' + esc(active.booking_code) +
      '<span>' + clock(active.scheduled_time) + '</span></div><p>' + esc(active.service_name) + ' · ' + esc(car(active)) + ' · ' + money(active) + '</p>' +
      (todo.length ? '<p><b>Still needed:</b> ' + todo.join(', ') + '.</p>' : '<p>✓ Ready. Check the details, then create the Service Order.</p>') +
      (changed ? '<p class="security-note">The total is now ' + php(now) + ', not the ' + money(active) + ' shown to the customer. Tell the customer first.</p>' : '') +
      '<button type="button" class="mini-button" data-aas-bk="unlink">Not this booking</button></div>');
  }

  function wrap(name, make) {
    var orig = window[name], next = make(orig);
    Object.keys(orig).forEach(function (k) { next[k] = orig[k]; });      // keep the markers other add-ons look for
    window[name] = next;
  }
  function install() {
    if (installed || !window.render || !window.render.aasDash || !window.createTicket.aasColor) return;
    installed = true;
    var nav = document.getElementById('nav'), after = nav.querySelector('[data-tab=tickets]');
    var button = document.createElement('button');
    button.dataset.tab = 'bookings';
    button.innerHTML = '<span class="ico">🗓</span>Online &amp; Messenger Bookings <b class="aas-bk-badge" hidden></b>';
    after.insertAdjacentElement('afterend', button);
    var pill = document.createElement('button');
    pill.id = 'aasBookingPill'; pill.type = 'button'; pill.hidden = true; pill.dataset.tab = 'bookings';
    pill.setAttribute('role', 'status');
    document.body.appendChild(pill);
    var css = document.createElement('style');
    css.textContent = '.aas-bk-badge{background:#e5484d;color:#fff;border-radius:99px;min-width:24px;padding:2px 7px;text-align:center;font-size:13px}' +
      '#aasBookingPill{position:fixed;top:calc(12px + env(safe-area-inset-top,0px));right:14px;z-index:40;background:#e5484d;color:#fff;border:0;border-radius:99px;padding:10px 18px;font-weight:800;box-shadow:0 6px 24px #000a}' +
      '#aasBookingPill[hidden],.aas-bk-badge[hidden]{display:none}.aas-bk-pending{border-color:#e5484d!important}.aas-bk-cancelled,.aas-bk-completed{opacity:.6}' +
      '@media(max-width:900px){#aasBookingPill{top:auto;bottom:calc(92px + env(safe-area-inset-bottom,0px))}}' +
      '@media print{#aasBookingPill{display:none!important}}';
    document.head.appendChild(css);

    wrap('render', function (orig) {
      return function () {
        if (tab === 'bookings' && access && !ready()) tab = 'home';
        if (tab === 'bookings' && access) {
          tab = 'home'; orig.apply(this, arguments);      // side menu and sign-out buttons as usual
          tab = 'bookings'; document.querySelectorAll('.side [data-tab]').forEach(function (n) { n.classList.toggle('active', n.dataset.tab === tab); });
          screen();
        } else { orig.apply(this, arguments); banner(); }
        chrome();
      };
    });
    wrap('resetCart', function (orig) { return function () { active = null; return orig.apply(this, arguments); }; });
    wrap('selectVehicleModel', function (orig) {
      return function () {
        var out = orig.apply(this, arguments);
        if (active && !converting && !activeTicketId && cart.type) applyServices(active);
        return out;
      };
    });
    wrap('createTicket', function (orig) {
      return function () {
        var booking = active, before = db.tickets.length, out = orig.apply(this, arguments);
        if (booking && db.tickets.length > before) {
          active = null;
          store(LINKS, read(LINKS, []).concat({ id: booking.id, code: booking.booking_code, ticketId: db.tickets[db.tickets.length - 1].id }));
          poll();
        }
        return out;
      };
    });
    setInterval(poll, POLL_MS);
    window.addEventListener('online', poll);
    document.addEventListener('visibilitychange', function () { if (!document.hidden) poll(); });
    if (access) render(); else chrome();      // never redraw the sign-in form while someone is typing
    poll();
  }

  /* ---------- buttons ---------- */
  function change(b, status) {
    return api('PATCH', 'online-bookings/' + b.id, { status: status }).catch(function (e) { alert(e.message); }).then(poll);
  }
  document.addEventListener('click', function (ev) {
    var node = ev.target.closest && ev.target.closest('[data-aas-bk]');
    if (!node) return;
    var act = node.dataset.aasBk;
    if (act === 'unlink') { active = null; render(); return; }
    if (act === 'settings') {
      api('PUT', 'booking-settings', {
        slot_capacity: Number(document.getElementById('aasBkSlot').value), daily_cap: Number(document.getElementById('aasBkDay').value),
        accepting: document.getElementById('aasBkOn').value === '1'
      }).then(function (out) { data.settings = out.settings; alert('Booking limits saved.'); }).catch(function (e) { alert(e.message); });
      return;
    }
    var b = data && data.bookings.find(function (x) { return x.id === Number(node.dataset.id); });
    if (!b) return;
    if (act === 'convert') convert(b);
    else if (act === 'confirm') change(b, 'confirmed');
    else if (act === 'move') { moving = moving && moving.id === b.id ? null : { id: b.id, day: '' }; draw(); }
    else if (act === 'day') { moving = { id: b.id, day: node.dataset.value }; draw(); }
    else if (act === 'at') {
      var day = moving && moving.day;
      if (!day) return;
      moving = null;
      api('PATCH', 'online-bookings/' + b.id, { scheduled_date: day, scheduled_time: node.dataset.value }).catch(function (e) { alert(e.message); }).then(poll);
    }
    else if (act === 'complete') change(b, 'completed');
    else if (act === 'cancel' && confirm('Cancel booking ' + b.booking_code + ' for ' + b.customer_name + '?')) change(b, 'cancelled');
  });

  window.aasBookings = { poll: poll, chimes: 0 };
  var waiting = setInterval(function () { install(); if (installed) clearInterval(waiting); }, 100);
})();
