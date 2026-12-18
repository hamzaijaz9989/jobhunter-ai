# JobHunter AI - one-time setup (safe to re-run).
# Creates the backend venv, installs dependencies, builds the dashboard,
# and (optionally) a Desktop shortcut to the Control Center.
# It NEVER registers anything to run at Windows startup.
param([switch]$Shortcut)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$env:Path = "C:\Program Files\nodejs;$env:Path"

Write-Host "== Backend ==" -ForegroundColor Cyan
Push-Location "$root\backend"
if (-not (Test-Path .venv)) { uv venv .venv --python 3.12 }
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
Pop-Location

Write-Host "== Frontend ==" -ForegroundColor Cyan
Push-Location "$root\frontend"
npm install
npm run build
Pop-Location

if (-not (Test-Path "$root\.env")) { Copy-Item "$root\.env.example" "$root\.env" }

if ($Shortcut) {
  $lnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "JobHunter AI.lnk"
  $ws = New-Object -ComObject WScript.Shell
  $s = $ws.CreateShortcut($lnk)
  $s.TargetPath = "$root\backend\.venv\Scripts\pythonw.exe"
  $s.Arguments = "`"$root\launcher\jobhunter_launcher.pyw`""
  $s.WorkingDirectory = "$root\launcher"
  $s.Description = "JobHunter AI Control Center (START / STOP)"
  $s.IconLocation = "$env:SystemRoot\System32\imageres.dll,109"
  $s.Save()
  Write-Host "Desktop shortcut created: $lnk" -ForegroundColor Green
}
Write-Host "Done. Launch: JobHunter AI shortcut, or: backend\.venv\Scripts\pythonw.exe launcher\jobhunter_launcher.pyw" -ForegroundColor Green
