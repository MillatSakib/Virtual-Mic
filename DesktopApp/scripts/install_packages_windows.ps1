<#
.SYNOPSIS
    Installs all required Windows packages, Python dependencies, and optional build tools
    for Virtual Mic Desktop Receiver (Windows 10/11, x64).

.PARAMETER SkipBuildTools
    Skip installing Inno Setup 6, PyInstaller, and Pillow (use if only running from source).

.PARAMETER WithAutostart
    Also run install_autostart_windows.ps1 after installing packages.

.PARAMETER BuildExe
    Also run build_exe_windows.ps1 to build VirtualMic-Setup-<Version>.exe after setup.

.PARAMETER Version
    Version passed to build_exe_windows.ps1 when -BuildExe is specified.
#>
param(
    [switch]$SkipBuildTools,
    [switch]$WithAutostart,
    [switch]$BuildExe,
    [string]$Version = "1.0.0"
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppDir = Split-Path -Parent $ScriptDir
Set-Location $AppDir

function Refresh-SessionPath {
    $machinePath = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = ($machinePath, $userPath | Where-Object { $_ }) -join ";"
}

function Find-CompatiblePython {
    # Prefer Python 3.11 / 3.12 (best prebuilt wheel support for PyQt5, ctranslate2, onnxruntime, av)
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        foreach ($ver in @("-3.11", "-3.12")) {
            $out = & $pyLauncher.Source $ver -c "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')" 2>$null
            if ($LASTEXITCODE -eq 0 -and $out) {
                return @{ Exe = $pyLauncher.Source; Args = @($ver); Version = $out.Trim() }
            }
        }
    }

    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($pyCmd) {
        $verText = & $pyCmd.Source -c "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')" 2>$null
        if ($LASTEXITCODE -eq 0 -and $verText -match '^(3\.(10|11|12))$') {
            return @{ Exe = $pyCmd.Source; Args = @(); Version = $verText.Trim() }
        }
    }
    return $null
}

function Find-InnoSetup {
    $candidates = @(
        (Get-Command ISCC.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue),
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "${env:ProgramFiles}\Inno Setup 6\ISCC.exe",
        "${env:LOCALAPPDATA}\Programs\Inno Setup 6\ISCC.exe"
    ) | Where-Object { $_ -and (Test-Path $_) }
    return ($candidates | Select-Object -First 1)
}

function Install-WingetPackage {
    param(
        [Parameter(Mandatory = $true)][string]$Id,
        [Parameter(Mandatory = $true)][string]$Label,
        [string]$ManualUrl = "",
        [string]$Scope = ""
    )
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if (-not $winget) {
        Write-Warning "winget not found. Please install $Label manually from: $ManualUrl"
        return $false
    }

    Write-Host "Installing $Label ($Id) via winget..."
    $wgArgs = @(
        "install", "-e", "--id", $Id,
        "--accept-package-agreements",
        "--accept-source-agreements"
    )
    if ($Scope) {
        $wgArgs += @("--scope", $Scope)
    }
    & $winget.Source @wgArgs
    # 0 = installed, -1978335189 (0x8A15002B) = already installed / no applicable update
    if ($LASTEXITCODE -ne 0 -and $LASTEXITCODE -ne -1978335189) {
        Write-Warning "winget returned exit code $LASTEXITCODE for $Label. If needed, install manually: $ManualUrl"
        return $false
    }
    Refresh-SessionPath
    return $true
}

Write-Host "=== [1/5] Checking Python 3.11/3.12 (x64) ==="
$pyInfo = Find-CompatiblePython
if (-not $pyInfo) {
    $installed = Install-WingetPackage `
        -Id "Python.Python.3.11" `
        -Label "Python 3.11 (64-bit)" `
        -ManualUrl "https://www.python.org/downloads/windows/" `
        -Scope "user"
    if ($installed) {
        $pyInfo = Find-CompatiblePython
    }
}
if (-not $pyInfo) {
    throw "Compatible Python (3.10-3.12, 64-bit) not found. Install Python 3.11 with 'Add python.exe to PATH' checked, then re-run this script."
}
Write-Host "  [OK] Python $($pyInfo.Version): $($pyInfo.Exe) $($pyInfo.Args -join ' ')"

Write-Host "=== [2/5] Checking build tools (Inno Setup 6) ==="
if ($SkipBuildTools) {
    Write-Host "  [SKIP] -SkipBuildTools specified."
} else {
    $iscc = Find-InnoSetup
    if (-not $iscc) {
        $null = Install-WingetPackage `
            -Id "JRSoftware.InnoSetup" `
            -Label "Inno Setup 6" `
            -ManualUrl "https://jrsoftware.org/isinfo.php"
        $iscc = Find-InnoSetup
    }
    if ($iscc) {
        Write-Host "  [OK] Inno Setup 6: $iscc"
    } else {
        Write-Warning "Inno Setup 6 (ISCC.exe) still not detected. Needed only to compile the .exe setup wizard."
    }
}

Write-Host "=== [3/5] Creating .venv and installing Python packages ==="
$venvPy = Join-Path $AppDir ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    & $pyInfo.Exe @($pyInfo.Args) -m venv (Join-Path $AppDir ".venv")
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to create Python virtual environment at $AppDir\.venv"
    }
}

& $venvPy -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) {
    throw "Failed to upgrade pip"
}

& $venvPy -m pip install -r (Join-Path $AppDir "requirements.txt")
if ($LASTEXITCODE -ne 0) {
    throw "Failed to install packages from requirements.txt"
}

if (-not $SkipBuildTools) {
    & $venvPy -m pip install "pyinstaller>=6.10.0,<6.18.0" "pillow>=10.0.0,<12.0.0"
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to install PyInstaller / Pillow"
    }
}

Write-Host "=== [4/5] Verifying installed Python packages ==="
$checkBuild = if ($SkipBuildTools) { "0" } else { "1" }
$env:VMIC_CHECK_BUILD = $checkBuild
& $venvPy -c @'
import importlib
import os
import sys

required = [
    "PyQt5.QtWidgets",
    "PyQt5.QtCore",
    "PyQt5.QtGui",
    "numpy",
    "requests",
    "socketio",
    "websocket",
    "keyring",
    "keyring.backends.Windows",
    "sounddevice",
    "faster_whisper",
    "ctranslate2",
    "onnxruntime",
    "tokenizers",
    "av",
    "huggingface_hub",
]
if os.environ.get("VMIC_CHECK_BUILD") == "1":
    required += ["PIL", "PyInstaller"]

failed = []
for mod in required:
    try:
        importlib.import_module(mod)
        print(f"  [OK] {mod}")
    except Exception as exc:
        print(f"  [FAIL] {mod}: {exc}")
        failed.append(mod)

if failed:
    sys.exit(1)
'@
Remove-Item Env:VMIC_CHECK_BUILD -ErrorAction SilentlyContinue
if ($LASTEXITCODE -ne 0) {
    throw "One or more Python packages failed import verification."
}

Write-Host "=== [5/5] Checking VB-CABLE virtual audio driver ==="
$hasCable = & $venvPy -c @'
import sounddevice as sd
devs = sd.query_devices()
found = any(d.get("max_output_channels", 0) > 0 and "cable input" in str(d.get("name", "")).lower() for d in devs)
print("YES" if found else "NO")
'@ 2>$null
$cableLine = "$($hasCable | Select-Object -Last 1)".Trim()
if ($LASTEXITCODE -eq 0 -and $cableLine -eq "YES") {
    Write-Host "  [OK] VB-CABLE ('CABLE Input') detected!"
} else {
    Write-Warning "VB-CABLE is not installed yet (it has no official winget package)."
    Write-Host "  Manual steps (one-time):"
    Write-Host "    1. Download ZIP from: https://vb-audio.com/Cable/"
    Write-Host "    2. Extract the ZIP to a normal folder"
    Write-Host "    3. Right-click VBCABLE_Setup_x64.exe -> Run as administrator"
    Write-Host "    4. Restart Windows, then select 'CABLE Input' in Virtual Mic Settings"
}

if ($WithAutostart) {
    Write-Host ""
    Write-Host "=== Installing Windows autostart & Start Menu shortcut ==="
    & (Join-Path $ScriptDir "install_autostart_windows.ps1")
}

if ($BuildExe) {
    Write-Host ""
    Write-Host "=== Building VirtualMic-Setup-$Version.exe ==="
    & (Join-Path $ScriptDir "build_exe_windows.ps1") -Version $Version
}

Write-Host ""
Write-Host "All Windows packages installed and verified!"
Write-Host "Next steps:"
Write-Host "  Run app (no console) : wscript.exe `"$ScriptDir\run_windows.vbs`""
Write-Host "  Enable autostart     : .\scripts\install_autostart_windows.ps1"
if (-not $SkipBuildTools) {
    Write-Host "  Build .exe installer : .\scripts\build_exe_windows.ps1 -Version $Version"
}
