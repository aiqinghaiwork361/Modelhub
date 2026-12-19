# ModelHub deploy: backup, install registry+app, pythonw hidden scheduled task, verify.
$ErrorActionPreference = 'Stop'
param([string]$Dir = $PSScriptRoot)
$dir = $Dir
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
Copy-Item "$dir\app.py" "$dir\app.py.bak-$stamp" -Force
# files app.py / engines.json / models.json / ModelHub.py are scp'd alongside before running this
$py = (& py -3 -c "import sys;print(sys.executable)").Trim()
$pyw = $py -replace 'python\.exe$', 'pythonw.exe'
if (-not (Test-Path $pyw)) { throw "pythonw not found: $pyw" }
$action = New-ScheduledTaskAction -Execute $pyw -Argument "`"$dir\app.py`"" -WorkingDirectory $dir
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit (New-TimeSpan -Hours 0)
Register-ScheduledTask -TaskName 'ModelHubWebUI' -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
# stop old webui listeners on 8901 only (never touch 8080/3425 model/gateway)
Get-NetTCPConnection -LocalPort 8901 -State Listen -ErrorAction SilentlyContinue |
  Select-Object -ExpandProperty OwningProcess -Unique |
  ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }
Start-Sleep 1
Start-ScheduledTask -TaskName 'ModelHubWebUI'
for ($i = 0; $i -lt 20; $i++) {
  try { $r = Invoke-WebRequest 'http://127.0.0.1:8901/' -UseBasicParsing -TimeoutSec 3
        if ($r.StatusCode -eq 200) { "HOME 200 $($r.RawContentLength)"; break } } catch { Start-Sleep 1 }
}
Invoke-RestMethod 'http://127.0.0.1:8901/api/status' | ConvertTo-Json -Compress
Get-Process pythonw -ErrorAction SilentlyContinue | Select-Object Id, ProcessName, MainWindowTitle | Format-Table -Auto
(Get-ScheduledTask ModelHubWebUI).Actions | Format-List Execute, Arguments
