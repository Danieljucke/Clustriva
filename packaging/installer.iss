; Clustriva per-user installer (Inno Setup 6).
; Build with build_release.ps1, or: ISCC.exe /DAppVersion=<from src/__init__.py> /DSourceDir="<folder with Clustriva.exe>" /DOutputDir="<output folder>" clustriva.iss
; Installs for the current user only (no administrator rights). Uninstall removes program files only;
; user data in %USERPROFILE%\.clustriva is never deleted by the installer.

#ifndef AppVersion
  #error AppVersion must be passed on the ISCC command line (packaging/build.ps1 reads it from src/__init__.py)
#endif
#ifndef SourceDir
  #error SourceDir must be passed on the ISCC command line
#endif
#ifndef OutputDir
  #define OutputDir "."
#endif
#ifndef IconFile
  #error IconFile must be passed on the ISCC command line
#endif

[Setup]
AppId={{6F0C2B7E-3D2A-4B8E-9C61-5A1D7E2F4B90}
AppName=Clustriva
AppVersion={#AppVersion}
AppVerName=Clustriva {#AppVersion}
AppPublisher=Mélo Technology
LicenseFile=..\LICENSE
DefaultDirName={autopf}\Clustriva
DefaultGroupName=Clustriva
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir={#OutputDir}
OutputBaseFilename=Clustriva-{#AppVersion}-setup
SetupIconFile={#IconFile}
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayName=Clustriva
UninstallDisplayIcon={app}\Clustriva.exe
SetupLogging=yes
CloseApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "{#SourceDir}\Clustriva.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs
#ifdef NoticesFile
Source: "{#NoticesFile}"; DestDir: "{app}"; DestName: "THIRD_PARTY_NOTICES.md"; Flags: ignoreversion
#endif

Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Clustriva"; Filename: "{app}\Clustriva.exe"; WorkingDir: "{app}"
Name: "{group}\Uninstall Clustriva"; Filename: "{uninstallexe}"

[Run]
Filename: "{app}\Clustriva.exe"; Description: "Start Clustriva"; Flags: nowait postinstall skipifsilent unchecked

[UninstallDelete]
; Only the program's own log folder inside the install directory, if any was created there.
Type: filesandordirs; Name: "{app}\logs"
