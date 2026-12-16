; Inno Setup script - AUTOPDF (CAD 도면 PDF 변환기)
#define MyAppName "AUTOPDF"
#define MyAppVersion "2.0.0"
#define MyAppExe "AUTOPDF.exe"

[Setup]
AppId={{6F3C2A51-7D2B-4E0B-9B8E-CADF0D0F1A01}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=MEGASEN
DefaultDirName={autopf}\AUTOPDF
; same AppId as the old names -> upgrade, but always into the AUTOPDF folder
UsePreviousAppDir=no
UsePreviousGroup=no
SetupIconFile=assets\autopdf.ico
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputBaseFilename=AUTOPDF_Setup_{#MyAppVersion}
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
UninstallDisplayIcon={app}\{#MyAppExe}

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#SrcDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; the bundled libraries are replaced as a whole: files an older build had but this
; one drops (e.g. PIL, PyMuPDF AI models) must not stay behind
Type: filesandordirs; Name: "{app}\_internal"
; installs under the old names (CadPdfConverter, MEGAPDF): same AppId, so this
; upgrade replaces them; remove their folders and shortcuts
Type: filesandordirs; Name: "{autopf}\CadPdfConverter"
Type: filesandordirs; Name: "{autopf}\MEGAPDF"
Type: filesandordirs; Name: "{autoprograms}\CAD 도면 PDF 변환기"
Type: filesandordirs; Name: "{autoprograms}\MEGAPDF"
Type: files; Name: "{autodesktop}\CAD 도면 PDF 변환기.lnk"
Type: files; Name: "{autodesktop}\MEGAPDF.lnk"

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExe}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent
