#!/bin/bash
# Installs the AAS print bridge as a macOS login service: starts when the cashier logs in,
# restarts within seconds if it stops. Safe to run again (upgrades in place).
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
DEST="$HOME/.aas-print-bridge"
LABEL="ph.aestheticautospa.printbridge"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
NODE="$(command -v node || true)"
for n in /usr/local/bin/node /opt/homebrew/bin/node; do [ -z "$NODE" ] && [ -x "$n" ] && NODE="$n"; done
[ -n "$NODE" ] || { echo "Node.js is not installed. Install the LTS version from https://nodejs.org, then run this again."; exit 1; }

# Run from a fixed folder, so moving or updating the POS project folder never breaks printing.
mkdir -p "$DEST" "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
cp "$DIR/server.mjs" "$DIR/escpos.mjs" "$DIR/transports.mjs" "$DEST/"

cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>$NODE</string><string>$DEST/server.mjs</string></array>
  <key>WorkingDirectory</key><string>$DEST</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin:/opt/homebrew/bin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
  <key>ThrottleInterval</key><integer>5</integer>
  <key>StandardOutPath</key><string>$HOME/Library/Logs/aas-print-bridge.log</string>
  <key>StandardErrorPath</key><string>$HOME/Library/Logs/aas-print-bridge.log</string>
</dict></plist>
PL
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
sleep 1
launchctl bootstrap "gui/$(id -u)" "$PLIST"
for i in 1 2 3 4 5 6 7 8 9 10; do
  if curl -s -m 2 http://localhost:4000/health >/dev/null; then
    echo "AAS print bridge installed and running on http://localhost:4000"
    curl -s http://localhost:4000/health; echo
    exit 0
  fi
  sleep 1
done
echo "Installed, but the bridge did not answer yet. Log: $HOME/Library/Logs/aas-print-bridge.log"
exit 1
