# AAS print bridge (58 mm thermal receipts)

The POS (web app or desktop app) sends each receipt to this small local service on `http://localhost:4000`. The service turns it into ESC/POS printer commands for the Officom OC-58IIH (any 58 mm or 80 mm ESC/POS printer works).

## Install on the cashier computer (once)

You need Node.js LTS from https://nodejs.org.

| Computer | Install | Remove |
|---|---|---|
| Mac | `bash print-bridge/install-mac.sh` | `bash print-bridge/uninstall-mac.sh` |
| Windows | double-click `print-bridge\install-windows.cmd` | `print-bridge\uninstall-windows.cmd` |

After installing, the bridge starts by itself whenever the cashier logs in. If it stops, it restarts within a few seconds. Nothing needs to be opened by hand.

## Printer connection

- **Automatic** (the default): the USB cable is used when it is plugged in. Otherwise the bridge uses Bluetooth.
- **Mac USB** needs the `AAS_Receipt` print queue (made by `install_oc58_printer.sh`). Receipts are sent raw to that queue.
  - If the printer does not take a job within 20 seconds, the job is cancelled and the error is shown. A late copy will not print later by surprise.
  - If a failed job has paused the queue, the bridge resumes it before printing.
- **Mac Bluetooth**: pair the printer in System Settings (it appears as `Printer001`).
- **Windows USB**: install the printer's Windows driver. The bridge sends RAW data to that printer queue.
- **Windows Bluetooth**: pair the printer. It appears as a COM port; choose that port in the POS printer settings.
- The bridge checks for printers every 5 seconds, so unplugging or replugging the printer, or switching it off and on, recovers on its own.

To choose a different printer, open the POS, tap the printer status button (bottom right), select the printer, then tap **Save**. The choice is saved in `~/.aas-print-bridge/config.json` on Mac and in `%LOCALAPPDATA%\AASPrintBridge\config.json` on Windows.

## In the POS

- **After a payment**, one receipt prints automatically. The cash drawer kick is sent in the same job: for every payment in Billing, and for cash payments in F&B.
- **Each receipt prints once.** Pressing PRINT again asks first, then prints a copy marked `** REPRINT **`. The bridge also ignores the same receipt sent twice within 30 minutes unless it is marked as a reprint.
- **Status button** (bottom right):
  - green: ready
  - amber: printer off, not found, or an error, with what to do
  - red: bridge not running
- **Printer panel**: choose the printer, Test print, Reprint last receipt, Open cash drawer, Browser print.
- **Bridge offline**: PRINT opens the normal print dialog instead (browser print), so a receipt can always be printed.
- **No internet needed**: printing works offline, because the bridge runs on the same computer.

## Check / troubleshoot

- Open `http://localhost:4000/health` in a browser to see the printer status. Open `http://localhost:4000/test-print` to print a test slip.
- Logs: `~/Library/Logs/aas-print-bridge.log` on Mac, `%LOCALAPPDATA%\AASPrintBridge\bridge.log` on Windows.
- If the right edge of the test slip is cut off, the printer is set to a different font. Switch the printer off and on: every job resets it to Font A, 32 columns.
- Cash drawer: it must be plugged into the printer's RJ11 drawer port.
  - Drawer mode `all` sends both pin 2 and pin 5 pulses.
  - Set `"drawerMode": "pin2"` (or `pin5`, or `off`) in `config.json` if needed.

## Tests

`npm test` covers:
- the layout fits 58 mm and 80 mm paper
- money formatting
- duplicate protection
- USB → Bluetooth fallback
- the origin checks

To test without paper, set `AAS_DRY_RUN=/some/folder` and run `npm run bridge`. Print jobs are then written to files instead of the printer.
