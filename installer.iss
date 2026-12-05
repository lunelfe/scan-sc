; Installateur de Scan SC. A compiler avec build_installer.bat.
#define AppVersion "1.2.0"

[Setup]
AppId={{F3B810AA-9A13-4934-A5F0-F4B14191414A}
AppName=Scan SC
AppVersion={#AppVersion}
AppVerName=Scan SC {#AppVersion}
; Installation pour l'utilisateur courant : aucun droit administrateur requis.
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\Scan SC
DisableProgramGroupPage=yes
DisableDirPage=auto
OutputDir=.
OutputBaseFilename=Installateur Scan SC
SetupIconFile=scan_sc.ico
UninstallDisplayIcon={app}\Scan SC.exe
UninstallDisplayName=Scan SC
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Meme nom que dans application.py : l'installateur demande de fermer l'app si elle tourne.
AppMutex=Local\ScanSC

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[Tasks]
Name: "desktopicon"; Description: "Créer un raccourci sur le Bureau"

[Files]
Source: "Scan SC.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\Scan SC"; Filename: "{app}\Scan SC.exe"
Name: "{userdesktop}\Scan SC"; Filename: "{app}\Scan SC.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Scan SC.exe"; Description: "Lancer Scan SC"; Flags: nowait postinstall skipifsilent

[Code]
// Recherche des donnees d'une ancienne copie portable, n'importe ou sur le PC.
#include "installer_donnees.iss"

procedure InitializeWizard();
begin
  CreerPageDonnees(wpSelectTasks);
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := PasserPageDonnees(PageID);
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := ValiderPageDonnees(CurPageID);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    ReprendreDonnees();
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and not UninstallSilent then
    if MsgBox('Supprimer aussi tes données (réglages, plans cochés, rangs, fabrication, captures) ?'#13#10#13#10'Choisis Non si tu comptes réinstaller Scan SC.',
              mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(ExpandConstant('{localappdata}\Scan SC'), True, True, True);
end;
