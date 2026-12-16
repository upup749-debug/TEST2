# Build: PyInstaller (onedir) -> Inno Setup installer
$ErrorActionPreference = "Continue"   # PyInstaller logs to stderr; rely on exit codes
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$py   = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
$iscc = "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
$work = Join-Path $env:TEMP "autopdf_build"   # keep build files out of OneDrive

Push-Location $here
& $py -m PyInstaller --noconfirm --clean --windowed --onedir `
    --name AUTOPDF --icon "$here\assets\autopdf.ico" --add-data "$here\assets;assets" `
    --distpath "$work\dist" --workpath "$work\build" --specpath "$work" `
    --exclude-module ezdxf.addons.drawing --exclude-module matplotlib --exclude-module PyQt5 `
    --exclude-module PySide6 --exclude-module onnxruntime --exclude-module pymupdf4llm `
    --exclude-module pymupdf.layout --exclude-module networkx --exclude-module PIL `
    app.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

# PyMuPDF ships layout/table AI models (*.onnx, ~50 MB) and a link library: never used here
Get-ChildItem "$work\dist\AUTOPDF\_internal\pymupdf" -Recurse -Include *.onnx, *.lib | Remove-Item -Force

& $iscc "/DSrcDir=$work\dist\AUTOPDF" "/O$here\output" installer.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
Pop-Location
Write-Host "Installer: $here\output"
