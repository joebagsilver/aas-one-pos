# Installs the AAS print bridge on the Windows cashier PC: starts at logon, restarts if it stops.
# Run once:  right-click install-windows.cmd > Run (no admin rights needed).
$ErrorActionPreference = 'Stop'
$src  = Split-Path -Parent $MyInvocation.MyCommand.Path
$dest = Join-Path $env:LOCALAPPDATA 'AASPrintBridge'
$node = (Get-Command node.exe -ErrorAction SilentlyContinue).Source
if (-not $node) { $p = Join-Path $env:ProgramFiles 'nodejs\node.exe'; if (Test-Path $p) { $node = $p } }
if (-not $node) { Write-Host 'Node.js is not installed. Install the LTS version from https://nodejs.org, then run this again.' -ForegroundColor Red; exit 1 }

New-Item -ItemType Directory -Force -Path $dest | Out-Null
Copy-Item -Force (Join-Path $src 'server.mjs'), (Join-Path $src 'escpos.mjs'), (Join-Path $src 'transports.mjs'), (Join-Path $src 'rawprint.ps1') $dest

# Hidden runner: keeps the bridge alive (restarts 5 s after any exit) and writes a log.
$runner = @"
Set sh = CreateObject("WScript.Shell")
Do
  sh.Run "cmd /c ""$node"" ""$dest\server.mjs"" >> ""$dest\bridge.log"" 2>&1", 0, True
  WScript.Sleep 5000
Loop
"@
Set-Content -Path (Join-Path $dest 'run-bridge.vbs') -Value $runner -Encoding ASCII

$task = 'AAS Print Bridge'
Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
$action   = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument ('"' + (Join-Path $dest 'run-bridge.vbs') + '"')
$trigger  = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName $task -Action $action -Trigger $trigger -Settings $settings -Description 'AAS ONE POS receipt printer bridge (http://localhost:4000)' | Out-Null
Start-ScheduledTask -TaskName $task

for ($i = 0; $i -lt 15; $i++) {
  try { $h = Invoke-RestMethod -Uri 'http://localhost:4000/health' -TimeoutSec 2; Write-Host 'AAS print bridge installed and running on http://localhost:4000' -ForegroundColor Green; $h | ConvertTo-Json; exit 0 } catch { Start-Sleep -Seconds 1 }
}
Write-Host "Installed, but the bridge did not answer yet. Log: $dest\bridge.log" -ForegroundColor Yellow
exit 1
