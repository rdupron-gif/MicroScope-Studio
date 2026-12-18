; Programme d'installation de MicroScope Studio
; Compilation : "C:\Users\<vous>\AppData\Local\Programs\Inno Setup 6\ISCC.exe" installateur.iss
; ou double-clic sur fabriquer_installeur.bat

#define AppName "MicroScope Studio"
#define AppVersion "1.2.0"
#define AppPublisher "Rémy Dupron"
#define AppExe "MicroScope Studio.exe"
#define SourceDirName "dist\MicroScope Studio"

[Setup]
; Identifiant stable : c'est lui qui permet les mises à jour et la désinstallation.
AppId={{B4C1F2A6-7E3D-4B9A-9C2E-5D1A8F0C3B77}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
VersionInfoVersion=1.2.0.0
VersionInfoDescription={#AppName} — microscope USB et caméra thermique
VersionInfoProductName={#AppName}
VersionInfoCompany={#AppPublisher}

; Installation par utilisateur : aucun droit administrateur demandé.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog commandline
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
AllowNoIcons=yes
DisableProgramGroupPage=yes
DisableWelcomePage=no

ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

OutputDir=dist
OutputBaseFilename=MicroScope Studio Setup {#AppVersion}
SetupIconFile=app\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=no
CloseApplications=yes
RestartApplications=no
AllowUNCPath=no
UsePreviousAppDir=yes

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce

[Files]
Source: "{#SourceDirName}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "docs\apercu_fenetre.png"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "docs\apercu_fenetre_clair.png"; DestDir: "{app}\docs"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
; « Check: NotSilent » : pas de lancement automatique en installation silencieuse
; (skipifsilent seul ne suffit pas pour une entrée postinstall).
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent; Check: NotSilent
Filename: "{app}\README.md"; Description: "Ouvrir le mode d'emploi"; Flags: shellexec postinstall skipifsilent unchecked; Check: NotSilent

; Les captures (Images\Microscope) et les réglages (%APPDATA%\MicroScopeStudio)
; ne sont jamais touchés par la désinstallation.

[Code]
function NotSilent(): Boolean;
begin
  Result := not WizardSilent();
end;
