# Build the onedir package, optionally followed by the NSIS installer.
#
#   .\build.ps1              -> PyInstaller onedir into dist\StardewModManager
#   .\build.ps1 -Nsis        -> also compile installer\installer.nsi
#
# Run with:  Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
#
# Overridable through environment variables:
#   SMM_PYTHON    Python interpreter to use        (default: python on PATH)
#   SMM_OUT       output directory                 (default: .\dist\StardewModManager)
#   SMM_WORK      PyInstaller work directory       (default: .\build)
#   SMM_MAKENSIS  path to makensis.exe             (default: makensis on PATH)
#
# Known trap: PyInstaller dedupes the delvewheel-hashed msvcp140 into numpy.libs,
# which breaks sentencepiece's patched _sentencepiece.pyd. The copy-back step
# below fixes it - do not remove it.
param(
    [switch]$Nsis
)

$ErrorActionPreference = "Stop"

$root = $PSScriptRoot
$py   = if ($env:SMM_PYTHON) { $env:SMM_PYTHON } else { "python" }
$out  = if ($env:SMM_OUT)    { $env:SMM_OUT }    else { Join-Path $root "dist\StardewModManager" }
$work = if ($env:SMM_WORK)   { $env:SMM_WORK }   else { Join-Path $root "build" }

# Resolve site-packages so the sentencepiece DLL copy-back works on any interpreter.
$sp = & $py -c "import sysconfig; print(sysconfig.get_paths()['purelib'])"
if ($LASTEXITCODE -ne 0 -or -not $sp) {
    Write-Host "cannot resolve site-packages from '$py'" -ForegroundColor Red
    exit 1
}
$sp = $sp.Trim()
Write-Host "python : $py"
Write-Host "site   : $sp"
Write-Host "out    : $out"

Get-Process StardewModManager -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 1

New-Item -ItemType Directory -Force $work | Out-Null

$ErrorActionPreference = "Continue"
# Runtime code imports neither PIL nor cryptography: Pillow is only used by installer/gen_assets.py
# and cryptography is only webview's optional SSL extra, so keep both out of the frozen payload.
& $py -m PyInstaller --noconfirm --windowed --name StardewModManager `
  --icon "$root\icon.ico" `
  --add-data "$root\web;web" `
  --collect-all webview --hidden-import webview.platforms.edgechromium `
  --collect-all ctranslate2 --collect-all sentencepiece `
  --exclude-module torch --exclude-module onnxruntime --exclude-module pandas --exclude-module scipy `
  --exclude-module matplotlib --exclude-module tkinter --exclude-module IPython --exclude-module pytest `
  --exclude-module PIL --exclude-module cryptography `
  --distpath (Split-Path $out -Parent) --workpath $work --specpath $work `
  "$root\app.py" *> "$work\_build.log"
if ($LASTEXITCODE -ne 0) {
    Write-Host "pyinstaller failed, see $work\_build.log" -ForegroundColor Red
    exit 1
}
$ErrorActionPreference = "Stop"

# Copy the msvcp140 that PyInstaller relocated back next to sentencepiece.
$dst = "$out\_internal\sentencepiece.libs"
New-Item -ItemType Directory -Force $dst | Out-Null
$srcDlls = "$sp\sentencepiece.libs"
if (Test-Path $srcDlls) {
    Get-ChildItem $srcDlls -Filter "*.dll" | ForEach-Object {
        if (-not (Test-Path "$dst\$($_.Name)")) { Copy-Item $_.FullName $dst }
    }
}

$files = Get-ChildItem $out -Recurse -File
Write-Host ("files={0} sizeMB={1} exe={2}" -f `
    $files.Count, `
    [math]::Round((($files | Measure-Object Length -Sum).Sum) / 1MB, 2), `
    (Get-Item "$out\StardewModManager.exe").Length)

if ($Nsis) {
    $makensis = if ($env:SMM_MAKENSIS) { $env:SMM_MAKENSIS } else { "makensis" }
    $nsi = Join-Path $root "installer\installer.nsi"
    New-Item -ItemType Directory -Force (Join-Path $root "site\download") | Out-Null
    Push-Location (Join-Path $root "installer")
    try {
        & $makensis "/DSRC_DIR=$out" $nsi
        if ($LASTEXITCODE -ne 0) {
            Write-Host "makensis failed" -ForegroundColor Red
            exit 1
        }
    } finally {
        Pop-Location
    }
    Get-ChildItem (Join-Path $root "site\download") -Filter "*.exe" |
        Sort-Object LastWriteTime -Descending |
        Select-Object -First 1 |
        ForEach-Object { Write-Host ("installer: {0} ({1:N0} bytes)" -f $_.FullName, $_.Length) }
}