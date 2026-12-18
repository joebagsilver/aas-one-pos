/* AAS ONE POS — INSTALL APP button on the sign-in screen.
 * Android / Chrome / Edge: one tap opens the browser's own install prompt.
 * iPhone / iPad: shows the Safari "Share → Add to Home Screen" steps (iOS has no install prompt).
 * Inside Messenger / Facebook / Instagram browsers: explains how to open the link in Safari or Chrome first.
 * Hidden when the POS is already running as an installed app, and in the Windows / Mac desktop app.
 */
(function () {
  'use strict';
  var deferred = null;
  window.addEventListener('beforeinstallprompt', function (ev) { ev.preventDefault(); deferred = ev; refresh(); });
  window.addEventListener('appinstalled', function () { deferred = null; refresh(); });

  var ua = navigator.userAgent || '';
  var isIOS = /iPhone|iPad|iPod/.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  var inApp = /FBAN|FBAV|FB_IAB|Messenger|Instagram|Line\/|MicroMessenger|TikTok/i.test(ua);
  var isSafari = isIOS && /Safari/.test(ua) && !/CriOS|FxiOS|EdgiOS|GSA/.test(ua);

  function installed() {
    return !!(window.aasDesktop || navigator.standalone ||
      (window.matchMedia && (matchMedia('(display-mode: standalone)').matches || matchMedia('(display-mode: fullscreen)').matches)));
  }

  function steps(title, list, extra) {
    var root = document.getElementById('dialog');
    if (!root) return;
    root.innerHTML = '<div class="modal-cover"><div class="modal" role="dialog" aria-modal="true" aria-label="' + title + '">' +
      '<h2>' + title + '</h2><ol style="margin:8px 0 12px 20px;padding:0;line-height:1.6;font-size:16px">' +
      list.map(function (s) { return '<li style="margin-bottom:6px">' + s + '</li>'; }).join('') + '</ol>' + (extra || '') +
      '<div class="buttons"><button class="btn gold" data-action="close">OK</button></div></div></div>';
  }

  function install() {
    if (deferred) {
      var p = deferred; deferred = null;
      p.prompt();
      (p.userChoice || Promise.resolve()).finally(refresh);
      return;
    }
    var link = location.origin + location.pathname;
    var copy = '<p class="note" style="word-break:break-all">Link: <b>' + link + '</b></p>';
    if (inApp) {
      steps('Open in ' + (isIOS ? 'Safari' : 'Chrome') + ' first', [
        'Tap the <b>⋯</b> or <b>⋮</b> menu at the top of this screen.',
        'Choose <b>Open in ' + (isIOS ? 'Safari' : 'browser / Chrome') + '</b>.',
        'On the POS page, tap <b>📲 INSTALL APP</b> again.'], copy);
    } else if (isIOS) {
      steps('Install on iPhone / iPad', (isSafari ? [] : ['Open this link in <b>Safari</b> (iPhone apps can only be added from Safari).']).concat([
        'Tap the <b>Share</b> button <b>⬆</b> (bottom of the screen on iPhone, top on iPad).',
        'Scroll down and tap <b>Add to Home Screen</b>.',
        'Tap <b>Add</b>. Open <b>AestheticAutoSpaPOS</b> from the Home Screen and sign in.']), copy);
    } else {
      steps('Install the app', [
        '<b>Android Chrome:</b> tap <b>⋮</b> (top right) → <b>Install app</b> or <b>Add to Home screen</b>.',
        '<b>Computer (Chrome / Edge):</b> click the install icon at the right end of the address bar, or menu → <b>Install AestheticAutoSpaPOS</b>.',
        'Open <b>AestheticAutoSpaPOS</b> from the home screen or desktop and sign in.'], copy);
    }
  }

  function refresh() {
    var form = document.getElementById('staffLogin');
    var b = document.getElementById('aasInstall');
    if (!form || installed()) { if (b) b.remove(); return; }
    if (!b) {
      b = document.createElement('button');
      b.type = 'button'; b.id = 'aasInstall'; b.className = 'btn';
      b.style.cssText = 'width:100%;min-height:52px;font-size:17px;font-weight:900;margin-top:4px;border:2px solid #d4af37';
      b.innerHTML = '📲 INSTALL APP';
      b.onclick = install;
      form.appendChild(b);
    }
  }

  new MutationObserver(refresh).observe(document.documentElement, { childList: true, subtree: true });
  refresh();
  window.aasInstall = { install: install, installed: installed };
})();
