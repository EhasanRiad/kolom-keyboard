; Kolom Keyboard installer (Inno Setup) — single KolomKeyboard-Setup.exe
; for GitHub Releases. Per-user install (no admin prompt).

#ifndef MyAppVersion
  #define MyAppVersion "1.0.0"
#endif

#define MyAppName "Kolom Keyboard"
#define MyAppExeName "KolomKeyboard.exe"

[Setup]
AppId={{7B2E5A90-4C31-4D8F-9E6A-2F5C8B1D40A7}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=Ehasan Riad
AppPublisherURL=https://facebook.com/EhasanRiad
AppSupportURL=https://facebook.com/EhasanRiad
DefaultDirName={localappdata}\Programs\KolomKeyboard
DefaultGroupName=Kolom Keyboard
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=dist-installer
OutputBaseFilename=KolomKeyboard-Setup
SetupIconFile=kolom.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
VersionInfoVersion={#MyAppVersion}
VersionInfoCompany=Ehasan Riad
VersionInfoDescription=Kolom Keyboard - Bangla typing for Windows (Bijoy, Probhat, Phonetic)

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "startup"; Description: "Start Kolom Keyboard with Windows (system tray)"; GroupDescription: "Background mode:"; Flags: unchecked

[Files]
Source: "dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Kolom Keyboard"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\Uninstall Kolom Keyboard"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Kolom Keyboard"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Kolom Keyboard"; ValueData: """{app}\{#MyAppExeName}"" --background"; Flags: uninsdeletevalue; Tasks: startup

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch Kolom Keyboard now"; Flags: nowait postinstall skipifsilent
Filename: "{app}\{#MyAppExeName}"; Parameters: "--background"; Flags: nowait skipifnotsilent
