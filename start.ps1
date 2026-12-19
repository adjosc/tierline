# Start Tierline and open it in the browser.
#   powershell -ExecutionPolicy Bypass -File .\start.ps1
Set-Location $PSScriptRoot
Start-Job { Start-Sleep 3; Start-Process "http://127.0.0.1:8000" } | Out-Null
& .\.venv\Scripts\python.exe -m tierline
