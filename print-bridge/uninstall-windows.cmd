@echo off
powershell -NoProfile -Command "Unregister-ScheduledTask -TaskName 'AAS Print Bridge' -Confirm:$false -ErrorAction SilentlyContinue; Get-CimInstance Win32_Process -Filter \"Name='wscript.exe' OR Name='node.exe'\" | Where-Object { $_.CommandLine -like '*AASPrintBridge*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
echo AAS print bridge removed (settings kept in %LOCALAPPDATA%\AASPrintBridge).
pause
