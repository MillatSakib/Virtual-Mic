param(
    [string]$Version = "1.0.0"
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppDir = Split-Path -Parent $ScriptDir
Set-Location $AppDir

Write-Host "=== [1/4] Preparing Windows Python venv & build tools ==="
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    python -m venv .venv
}
$Py = Join-Path $AppDir ".venv\Scripts\python.exe"
& $Py -m pip install --upgrade pip
& $Py -m pip install -r requirements.txt "pyinstaller>=6.10.0,<6.18.0" "pillow>=10.0.0,<12.0.0"

Write-Host "=== [2/4] Generating multi-size Windows app icon (logo.ico) ==="
$LogoPng = Join-Path $AppDir "app\assets\logo.png"
$LogoIco = Join-Path $AppDir "app\assets\logo.ico"
& $Py -c @"
from PIL import Image
img = Image.open(r'$LogoPng').convert('RGBA')
img.save(r'$LogoIco', format='ICO', sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])
"@

Write-Host "=== [3/4] Bundling ALL Python packages, DLLs & assets via PyInstaller ==="
$BuildRoot = Join-Path $AppDir "build\win-pyi"
$DistDir = Join-Path $AppDir "dist"
if (Test-Path "$DistDir\VirtualMic") {
    Remove-Item -Recurse -Force "$DistDir\VirtualMic"
}

$PyiArgs = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--clean",
    "--onedir",
    "--windowed",
    "--name", "VirtualMic",
    "--icon", $LogoIco,
    "--workpath", $BuildRoot,
    "--specpath", "$BuildRoot\spec",
    "--distpath", $DistDir,
    "--add-data", "app\assets;app\assets",
    "--hidden-import", "engineio.async_drivers.threading",
    "--hidden-import", "socketio",
    "--hidden-import", "keyring.backends.Windows",
    "--hidden-import", "PyQt5.QtWidgets",
    "--hidden-import", "PyQt5.QtCore",
    "--hidden-import", "PyQt5.QtGui",
    "--collect-all", "sounddevice",
    "--collect-all", "faster_whisper",
    "--collect-all", "ctranslate2",
    "--collect-all", "onnxruntime",
    "--collect-all", "tokenizers",
    "--collect-all", "av",
    "--collect-all", "huggingface_hub",
    "--collect-all", "tqdm",
    "--collect-all", "keyring",
    "main.py"
)

& $Py @PyiArgs
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE"
}

Write-Host "=== [4/4] Building Next->Next->Install .exe wizard with Inno Setup ==="
$IsccCandidates = @(
    (Get-Command ISCC.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue),
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles}\Inno Setup 6\ISCC.exe",
    "${env:LOCALAPPDATA}\Programs\Inno Setup 6\ISCC.exe"
) | Where-Object { $_ -and (Test-Path $_) }

$Iscc = $IsccCandidates | Select-Object -First 1
if (-not $Iscc) {
    Write-Host ""
    Write-Warning "Inno Setup 6 (ISCC.exe) not found!"
    Write-Host "PyInstaller bundle is ready at: $DistDir\VirtualMic\VirtualMic.exe"
    Write-Host "To compile the Next->Next->Install .exe setup wizard, run:"
    Write-Host "  winget install JRSoftware.InnoSetup"
    Write-Host "Then re-run: .\scripts\build_exe_windows.ps1 -Version $Version"
    exit 1
}

$IssPath = Join-Path $AppDir "packaging\windows\virtualmic.iss"
& $Iscc "/DMyAppVersion=$Version" $IssPath
if ($LASTEXITCODE -ne 0) {
    throw "Inno Setup compilation failed with exit code $LASTEXITCODE"
}

$OutExe = Join-Path $DistDir "VirtualMic-Setup-$Version.exe"
Write-Host ""
Write-Host "DONE! Self-contained Windows installer ready:"
Get-Item $OutExe | Format-Table Name, @{N='SizeMB';E={[math]::Round($_.Length/1MB,1)}}, LastWriteTime
Write-Host "Note: End users can double-click and click Next -> Next -> Install (zero Python/pip needed)."
