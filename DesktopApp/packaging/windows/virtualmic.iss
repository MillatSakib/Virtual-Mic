; Inno Setup 6 Wizard Script for Virtual Mic Desktop Receiver (Windows 10/11)
; Gives end users a classic Next -> Next -> Next -> Install wizard with ALL
; Python packages & native DLLs bundled (zero Python/pip needed by end users).

#ifndef MyAppVersion
  #define MyAppVersion "1.0.0"
#endif
#define MyAppName "Virtual Mic"
#define MyAppPublisher "MillatSakib"
#define MyAppURL "https://mic.millatsakib.com"
#define MyAppExeName "VirtualMic.exe"

[Setup]
AppId={{9A3E1D4C-8E21-4F7B-A45D-9C2F1E7B3A11}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\..\dist
OutputBaseFilename=VirtualMic-Setup-{#MyAppVersion}
SetupIconFile=..\..\app\assets\logo.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "autostart"; Description: "Start Virtual Mic automatically when Windows starts (minimized to tray)"; GroupDescription: "Startup:"

[Files]
; Bundle entire PyInstaller self-contained output (Python + PyQt5 + sounddevice + Whisper libs + assets)
Source: "..\..\dist\VirtualMic\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "VirtualMic"; ValueData: """{app}\{#MyAppExeName}"" --minimized"; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName} now"; Flags: nowait postinstall skipifsilent
