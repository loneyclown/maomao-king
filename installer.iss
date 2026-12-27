#ifndef MyAppVersion
  #error Build with build.ps1 to supply the application version
#endif

[Setup]
AppId={{5AE18BF9-4F24-4B71-918F-42B40EA0A358}
AppName=冒冒大王
AppVersion={#MyAppVersion}
VersionInfoVersion={#MyAppVersion}.0
DefaultDirName={localappdata}\Programs\MaoMaoKing
DefaultGroupName=冒冒大王
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=dist
OutputBaseFilename=MaoMaoKing-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=maomao\assets\maomao.ico
UninstallDisplayIcon={app}\MaoMaoKing.exe
AppMutex=Local\MaoMaoKing.Guard
CloseApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "build\app\MaoMaoKing\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\冒冒大王"; Filename: "{app}\MaoMaoKing.exe"; WorkingDir: "{localappdata}\冒冒大王"; AppUserModelID: "MaoMaoKing.Desktop"
Name: "{autodesktop}\冒冒大王"; Filename: "{app}\MaoMaoKing.exe"; WorkingDir: "{localappdata}\冒冒大王"; AppUserModelID: "MaoMaoKing.Desktop"; Tasks: desktopicon

[Run]
Filename: "{app}\MaoMaoKing.exe"; Description: "Launch 冒冒大王"; Flags: nowait postinstall skipifsilent
