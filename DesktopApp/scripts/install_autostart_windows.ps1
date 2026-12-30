$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppDir = Split-Path -Parent $ScriptDir
$VbsPath = Join-Path $ScriptDir "run_windows.vbs"
$PythonW = Join-Path $AppDir ".venv\Scripts\pythonw.exe"

if (-not (Test-Path $PythonW)) {
    throw "Virtual environment missing. Run scripts\setup_windows.ps1 first."
}

# Generate a multi-size .ico from app/assets/logo.png if Pillow/PyQt5 is available
$IcoPath = Join-Path $AppDir "app\assets\logo.ico"
& "$AppDir\.venv\Scripts\python.exe" -c "
from PyQt5.QtGui import QImage
from PyQt5.QtWidgets import QApplication
app = QApplication([])
img = QImage(r'$AppDir\app\assets\logo.png')
if not img.isNull():
    img.scaled(256, 256).save(r'$IcoPath', 'ICO')
" 2>$null

# 1. Zero-admin HKCU Run autostart (launches minimized to system tray)
$RunKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
Set-ItemProperty -Path $RunKey -Name "VirtualMic" -Value "wscript.exe `"$VbsPath`" --minimized"

# 2. Start Menu shortcut (brings running tray instance forward via loopback IPC)
$StartMenu = [Environment]::GetFolderPath("Programs")
$ShortcutPath = Join-Path $StartMenu "Virtual Mic.lnk"
$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = "wscript.exe"
$Shortcut.Arguments = "`"$VbsPath`""
$Shortcut.WorkingDirectory = $AppDir
if (Test-Path $IcoPath) {
    $Shortcut.IconLocation = $IcoPath
}
$Shortcut.Save()

Write-Host "Autostart & Start Menu shortcut installed (zero admin needed)!"
Write-Host "Launching Virtual Mic now..."
Start-Process "wscript.exe" -ArgumentList "`"$VbsPath`""
