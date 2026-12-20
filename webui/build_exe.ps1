Set-Location D:\ModelHub\webui
Copy-Item D:\ModelHub\ModelHub.exe D:\ModelHub\ModelHub.exe.bak-20261217-2349 -Force -ErrorAction SilentlyContinue
py -3 -m PyInstaller --noconsole --onefile --name ModelHub --icon modelhub.ico --distpath D:\ModelHub --workpath D:\ModelHub\webui\build --specpath D:\ModelHub\webui ModelHub.py
Get-Item D:\ModelHub\ModelHub.exe | Select-Object Name,Length,LastWriteTime
