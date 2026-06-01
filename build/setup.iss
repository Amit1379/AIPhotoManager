; AI Photo Manager — Inno Setup 6 Script
; Builds AiPhotoManager_Setup.exe (self-contained Windows installer)
;
; Called by build_windows.bat which passes the resolved absolute project root:
;   ISCC.exe /DPROJECTDIR="C:\...\PhotoSorting" setup.iss
;
; Can also be run manually:
;   "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" /DPROJECTDIR="C:\AllUserData\Amit\PhotoSorting" setup.iss

#ifndef PROJECTDIR
  ; Fallback: assume setup.iss lives inside <project>\build\
  #define PROJECTDIR SourcePath + "\.."
#endif

#define MyAppName      "AI Photo Manager"
#define MyAppVersion   "1.0.0"
#define MyAppPublisher "AI Photo Manager"
#define MyAppURL       "https://github.com/your-org/ai-photo-manager"
#define MyAppExeName   "launcher.exe"
#define DistDir        PROJECTDIR + "\dist\launcher"
#define AssetsDir      PROJECTDIR + "\assets"
#define IconFile       AssetsDir  + "\icon.ico"

[Setup]
AppId={{8F3A2C1D-4B6E-4F9A-B2D7-1C5E8A3F0D2B}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={localappdata}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir={#SourcePath}
OutputBaseFilename=AiPhotoManager_Setup
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#MyAppExeName}
SetupIconFile={#IconFile}
TimeStampsInUTC=yes
ShowLanguageDialog=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &Desktop shortcut"; GroupDescription: "Additional icons:"; Flags: unchecked

[Files]
; Compiled launcher (PyInstaller output)
Source: "{#DistDir}\{#MyAppExeName}";              DestDir: "{app}"; Flags: ignoreversion

; PyInstaller support files (_internal folder — required at runtime)
Source: "{#DistDir}\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs

; Python application sources
Source: "{#PROJECTDIR}\app.py";          DestDir: "{app}"; Flags: ignoreversion
Source: "{#PROJECTDIR}\scanner.py";      DestDir: "{app}"; Flags: ignoreversion
Source: "{#PROJECTDIR}\extractors.py";   DestDir: "{app}"; Flags: ignoreversion
Source: "{#PROJECTDIR}\semantic.py";     DestDir: "{app}"; Flags: ignoreversion
Source: "{#PROJECTDIR}\database.py";     DestDir: "{app}"; Flags: ignoreversion
Source: "{#PROJECTDIR}\config.py";       DestDir: "{app}"; Flags: ignoreversion
Source: "{#PROJECTDIR}\app_logger.py";   DestDir: "{app}"; Flags: ignoreversion
Source: "{#PROJECTDIR}\backfill.py";     DestDir: "{app}"; Flags: ignoreversion
Source: "{#PROJECTDIR}\watcher.py";      DestDir: "{app}"; Flags: ignoreversion
Source: "{#PROJECTDIR}\security.py";     DestDir: "{app}"; Flags: ignoreversion
Source: "{#PROJECTDIR}\auth_gate.py";    DestDir: "{app}"; Flags: ignoreversion
Source: "{#PROJECTDIR}\requirements.txt";DestDir: "{app}"; Flags: ignoreversion

; Streamlit configuration
Source: "{#PROJECTDIR}\.streamlit\config.toml"; DestDir: "{app}\.streamlit"; Flags: ignoreversion

; App icon (used by shortcuts)
Source: "{#IconFile}"; DestDir: "{app}\assets"; Flags: ignoreversion

[Icons]
; Start Menu
Name: "{group}\{#MyAppName}";              Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\assets\icon.ico"
Name: "{group}\Uninstall {#MyAppName}";    Filename: "{uninstallexe}"

; Desktop (optional task)
Name: "{commondesktop}\{#MyAppName}";      Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\assets\icon.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName} now"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\venv"
Type: filesandordirs; Name: "{app}\thumbnails"
Type: files;          Name: "{app}\library.db"
Type: files;          Name: "{app}\aiphotomgr.log"
Type: files;          Name: "{app}\aiphotomgr.log.1"
Type: files;          Name: "{app}\aiphotomgr.log.2"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DbPath, KeepPath: String;
begin
  DbPath   := ExpandConstant('{app}\library.db');
  KeepPath := ExpandConstant('{app}\library.db.keep');

  if CurUninstallStep = usUninstall then
  begin
    if FileExists(DbPath) then
    begin
      if MsgBox(
        'Do you want to keep your photo library database?' + #13#10 +
        '(Choose No to permanently delete all AI Photo Manager data)',
        mbConfirmation, MB_YESNO
      ) = IDYES then
        RenameFile(DbPath, KeepPath);
    end;
  end;

  if CurUninstallStep = usPostUninstall then
  begin
    if FileExists(KeepPath) then
      RenameFile(KeepPath, DbPath);
  end;
end;
