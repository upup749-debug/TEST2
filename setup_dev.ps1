# One-time developer setup on a new Windows PC: Python 3.12, Inno Setup 6, Python packages.
# AutoCAD / AutoCAD LT must be installed to convert (the app plots with accoreconsole).
# Run from this folder:  powershell -ExecutionPolicy Bypass -File .\setup_dev.ps1
$ErrorActionPreference = "Continue"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path

$py = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
if (-not (Test-Path $py)) {
    winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
}
$iscc = "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
if (-not (Test-Path $iscc)) {
    winget install -e --id JRSoftware.InnoSetup --scope user --silent --accept-package-agreements --accept-source-agreements
}

& $py -m pip install --disable-pip-version-check -r "$here\requirements.txt"
Write-Host "Done. Build the installer with:  powershell -ExecutionPolicy Bypass -File .\build.ps1"
