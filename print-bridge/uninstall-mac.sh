#!/bin/bash
launchctl bootout "gui/$(id -u)/ph.aestheticautospa.printbridge" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/ph.aestheticautospa.printbridge.plist"
echo "AAS print bridge removed (settings kept in ~/.aas-print-bridge)."
