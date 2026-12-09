#!/bin/bash
# Installs the AAS print bridge as a background service that starts at login and restarts if it stops.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
NODE="$(command -v node)"
PLIST="$HOME/Library/LaunchAgents/ph.aestheticautospa.printbridge.plist"
mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>ph.aestheticautospa.printbridge</string>
  <key>ProgramArguments</key><array><string>$NODE</string><string>$DIR/server.mjs</string></array>
  <key>EnvironmentVariables</key><dict>
    <key>AAS_PRINTER</key><string>${AAS_PRINTER:-/dev/tty.Printer001}</string>
    <key>AAS_PAPER_MM</key><string>${AAS_PAPER_MM:-58}</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$HOME/Library/Logs/aas-print-bridge.log</string>
  <key>StandardErrorPath</key><string>$HOME/Library/Logs/aas-print-bridge.log</string>
</dict></plist>
PL
launchctl bootout "gui/$(id -u)/ph.aestheticautospa.printbridge" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "AAS print bridge installed and running on http://localhost:4000"
