$dir='D:\ModelHub\webui'
$py=(& py -3 -c "import sys;print(sys.executable)").Trim()
$pyw=$py -replace 'python\.exe$','pythonw.exe'
$action=New-ScheduledTaskAction -Execute $pyw -Argument "`"$dir\app.py`"" -WorkingDirectory $dir
Set-ScheduledTask -TaskName 'ModelHubWebUI' -Action $action | Out-Null
(Get-ScheduledTask ModelHubWebUI).Actions | Format-List Execute,Arguments
Get-NetTCPConnection -LocalPort 8901 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }
Start-Sleep 1
Start-ScheduledTask -TaskName 'ModelHubWebUI'
for($i=0;$i -lt 20;$i++){ try{$r=Invoke-WebRequest 'http://127.0.0.1:8901/' -UseBasicParsing -TimeoutSec 3; if($r.StatusCode -eq 200){"HOME 200 $($r.RawContentLength)";break}}catch{Start-Sleep 1} }
Invoke-RestMethod 'http://127.0.0.1:8901/api/status' | ConvertTo-Json -Compress
Invoke-RestMethod 'http://127.0.0.1:8901/api/models' | ConvertTo-Json -Compress -Depth 3
Invoke-RestMethod 'http://127.0.0.1:8901/api/engines' | ConvertTo-Json -Compress -Depth 3
Get-Process pythonw -ErrorAction SilentlyContinue | Select-Object Id,ProcessName,MainWindowTitle | Format-Table -Auto
Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object LocalPort -in 8901,8080,3425 | Select-Object LocalPort,OwningProcess
