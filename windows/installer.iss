[Setup]
AppName=Clicker's Key
AppVersion=0.40.7
DefaultDirName={autopf}\ClickersKey
DefaultGroupName=Clicker's Key
OutputBaseFilename=ClickersKey-Setup
PrivilegesRequired=lowest
Compression=lzma2
[Tasks]
Name: autostart; Description: "Start with Windows"
[Files]
Source: "dist\ClickersKey\*"; DestDir: "{app}"; Flags: recursesubdirs
[Icons]
Name: "{group}\Clicker's Key"; Filename: "{app}\ClickersKey.exe"
[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "ClickersKey"; ValueData: """{app}\ClickersKey.exe"" --hidden"; Tasks: autostart
[Run]
Filename: "{app}\ClickersKey.exe"; Flags: nowait postinstall skipifsilent
