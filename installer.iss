; Inno Setup script for Local AI / System Monitor.  Built by build.py (needs Inno Setup 6: ISCC.exe).
; Installs to Program Files, adds a Start menu shortcut, optional desktop icon and "Start with Windows",
; and a normal uninstaller (Settings > Apps) that also removes the startup entry and settings.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppName "Local AI / System Monitor"
#define AppExe "LocalAISystemMonitor.exe"
; Shortcut name: no "/" (Windows reads it as a folder separator)
#define ShortcutName "Local AI System Monitor"

[Setup]
AppId={{6B0E3F2A-8C4D-4E7B-9A51-2F6D8C3B1E47}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=jeff829921
AppPublisherURL=https://github.com/StudioUsing/local-ai-system-monitor
AppSupportURL=https://github.com/StudioUsing/local-ai-system-monitor/issues
AppUpdatesURL=https://github.com/StudioUsing/local-ai-system-monitor/releases
DefaultDirName={autopf}\Local AI System Monitor
DisableProgramGroupPage=yes
; The FPS / CPU-temperature helper runs as admin anyway, so install machine-wide.
PrivilegesRequired=admin
UsedUserAreasWarning=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=dist
OutputBaseFilename=LocalAISystemMonitor-{#AppVersion}-Setup
SetupIconFile=assets\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
VersionInfoVersion={#AppVersion}
VersionInfoCopyright=(c) 2026 jeff829921 - MIT license
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
CloseApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "startup"; Description: "Start with Windows"; GroupDescription: "Options:"
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Options:"; Flags: unchecked

[Files]
Source: "dist\LocalAISystemMonitor\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#ShortcutName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#ShortcutName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Registry]
; Same entry the app's own "Run at startup" menu item uses, so the two stay in sync.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; \
  ValueName: "LocalAISystemMonitor"; ValueData: """{app}\{#AppExe}"""; Tasks: startup; Flags: uninsdeletevalue

[Run]
Filename: "{app}\{#AppExe}"; Description: "Start {#AppName} now"; Flags: nowait postinstall skipifsilent runasoriginaluser

[UninstallDelete]
Type: filesandordirs; Name: "{localappdata}\LocalAISystemMonitor"
Type: filesandordirs; Name: "{app}"

[Code]
{ Close the app, its admin helper and the tools it started - only programs running from the install folder,
  so a separate copy of LibreHardwareMonitor or PresentMon the user runs is left alone. }
procedure StopAppProcesses(Dir: String);
var
  Code: Integer;
begin
  Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    '-NoProfile -ExecutionPolicy Bypass -Command "$d = ''' + Dir + '\''; ' +
    'Get-Process | Where-Object { $_.Path -and $_.Path.StartsWith($d, [StringComparison]::OrdinalIgnoreCase) } | ' +
    'Stop-Process -Force; Start-Sleep -Milliseconds 800"',
    '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopAppProcesses(ExpandConstant('{app}'));
  Result := '';
end;

function InitializeUninstall(): Boolean;
begin
  StopAppProcesses(ExpandConstant('{app}'));
  Result := True;
end;
