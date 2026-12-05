# AAS ONE POS — Desktop (Windows) + Tablet (PWA)

**Web app (install on tablet/phone):** https://joebagsilver.github.io/aas-one-pos/  
**Windows installer:** https://github.com/joebagsilver/aas-one-pos/releases/latest

The Apps Script backend (`backend/Code.gs`) is intentionally not in this public repository.

## Publishing an update
```bash
git add -A && git commit -m "Update" && git push
git push -f origin "$(git subtree split --prefix app)":gh-pages
```
Bump `CACHE` in `app/sw.js` first so installed tablets pick up the change.

Source: `AAS_ONE_POS_Management_Upgrade (3)` (the newest build, which includes payment proofs, foam-shampoo counter, Stock In and CFO keys).
The POS page is unchanged apart from 6 lines added in `<head>` (manifest, icons, `aas-signin.css`, `aas-shell.js`). Check with:
`diff source/AAS_ONE_POS.original.html app/index.html`

## Folder layout
| Path | What |
|---|---|
| `app/index.html` | The POS (all business logic, unchanged) |
| `app/aas-shell.js` | 58mm page sizing, silent print routing, `prompt()` for Electron, PWA registration |
| `app/manifest.json`, `app/sw.js`, `app/icons/` | PWA install + offline app shell |
| `electron/` | Desktop wrapper: `main.js`, `preload.js`, prompt window |
| `backend/Code.gs`, `backend/DEPLOY.md` | Google Apps Script backend (unchanged) |
| `source/` | Untouched original HTML for reference |
| `build/icon.png` | App/installer icon |
| `dist/` | Built installer (generated) |

## Daily workflow (unchanged)
Checkout → **Create Service Ticket** → print the **Service Ticket** (the service order the washer keeps) → **Assign washers** → **Mark Service Done** → **Receive Payment** → print receipt → release the car.

## Run in dev mode (Mac or Windows)
Requires Node.js 22 LTS.
```bash
cd AAS_ONE_POS_App
npm install
npm start
```
Self-test (launches the app, checks for console errors and missing files, and checks the prompt, saved data and 58mm PDF; output goes to `smoke-output/`):
```bash
npm run smoke
```

## Build the Windows installer
```bash
npm run dist:win
```
Output: `dist/AAS-ONE-POS-Setup-1.0.2.exe`. Copy it to the cashier PC and run it. It installs per user and adds Desktop and Start Menu shortcuts.
It is unsigned, so Windows SmartScreen shows "Windows protected your PC". Click **More info → Run anyway**.
Portable build (no install): `npm run dist:win:portable`.

## Cashier PC setup
1. Install the 58mm printer driver and set its paper to **58mm roll (48mm printable)**. Print a Windows test page.
2. Open AAS ONE POS and press **Ctrl+Shift+P** (or **Printer…** on any receipt). Choose the printer, keep **Silent printing** on, and choose the window mode. Tick **Start when Windows starts** if wanted.
3. Sign in with the Apps Script `/exec` URL, as before, and pair the device again (see "Moving existing data").
4. Test with **Preview** (shows a PDF at the exact 58mm size), then **Print**.

Shortcuts: **F11** full screen · **Ctrl+Shift+K** kiosk on/off · **Ctrl+Shift+P** printer settings.

If silent printing is on but the chosen printer is missing, the normal print dialog appears instead, so a receipt is never lost silently.

## Where data lives
`%APPDATA%\AAS ONE POS\` (Windows). It holds localStorage: sales, tickets, offline queue, paired-device key, menu cache and local backups. Device printer settings are in `aas-device-settings.json`.
Data survives restarts, app updates and uninstall. Storage is written to disk every 10 seconds and on close.
Do not change `SCHEME`/`HOST` in `electron/main.js` after go-live, because they key the saved data.

## Moving existing data from Chrome
Data inside Chrome does not carry over automatically. Before switching:
1. In the Chrome version: **Sync** everything, then **Export backup** (and CSV if wanted).
2. In the desktop app: **Restore backup** with that file, then sign in and pair the device.

## Tablets (PWA)
Host the `app/` folder on any **HTTPS** static host (GitHub Pages, Netlify, Vercel), then open it in a browser:
- Android Chrome: menu → **Install app**.
- iPad Safari: Share → **Add to Home Screen**.
The app shell then opens offline. Syncing still needs internet, exactly as before.
After changing `index.html`, bump `CACHE` in `app/sw.js` so tablets pick up the update.
To test locally: `npm run serve:pwa` → http://localhost:5199/
