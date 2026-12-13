// Recherche et reprise des donnees d'une ancienne copie portable de Scan SC.
// Inclus par installer.iss. Un dossier de donnees contient state.json, reglages.json ou scan_cache.json.

const
  DOSSIER_INSTALLE = '{localappdata}\Scan SC\data';

var
  PageDonnees: TInputDirWizardPage;
  MeilleurDossier: String;
  MeilleureDate: Int64;

function DateFichier(Chemin: String): Int64;
var
  FR: TFindRec;
begin
  Result := -1;
  if FindFirst(Chemin, FR) then
  try
    Result := Int64(FR.LastWriteTime.dwHighDateTime) * 4294967296 + FR.LastWriteTime.dwLowDateTime;
  finally
    FindClose(FR);
  end;
end;

function DateDonnees(Dossier: String): Int64;
var
  D: Int64;
begin
  Result := DateFichier(Dossier + '\state.json');
  D := DateFichier(Dossier + '\reglages.json');
  if D > Result then Result := D;
  D := DateFichier(Dossier + '\scan_cache.json');
  if D > Result then Result := D;
end;

function EstDossierDonnees(Dossier: String): Boolean;
begin
  Result := (Dossier <> '') and (DateDonnees(Dossier) >= 0);
end;

{ Accepte le dossier data lui-meme ou le dossier de l'application qui le contient. }
function DossierDonnees(Dossier: String): String;
begin
  Dossier := RemoveBackslashUnlessRoot(Trim(Dossier));
  Result := '';
  if EstDossierDonnees(Dossier + '\data') then
    Result := Dossier + '\data'
  else if EstDossierDonnees(Dossier) then
    Result := Dossier;
end;

procedure Envisager(Dossier: String);
var
  Donnees: String;
  D: Int64;
begin
  Donnees := DossierDonnees(Dossier);
  if (Donnees = '') or (CompareText(Donnees, ExpandConstant(DOSSIER_INSTALLE)) = 0) then
    Exit;
  { Garde la copie la plus recemment utilisee. }
  D := DateDonnees(Donnees);
  if D > MeilleureDate then
  begin
    MeilleureDate := D;
    MeilleurDossier := Donnees;
  end;
end;

{ Parcourt Base jusqu'a Profondeur niveaux et envisage chaque dossier dont le nom contient "scan". }
procedure Parcourir(Base: String; Profondeur: Integer);
var
  FR: TFindRec;
  Sous: String;
begin
  if (Base = '') or not DirExists(Base) then
    Exit;
  if FindFirst(AddBackslash(Base) + '*', FR) then
  try
    repeat
      if ((FR.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0) and
         ((FR.Attributes and FILE_ATTRIBUTE_REPARSE_POINT) = 0) and
         (FR.Name <> '.') and (FR.Name <> '..') and (Copy(FR.Name, 1, 1) <> '$') then
      begin
        Sous := AddBackslash(Base) + FR.Name;
        if Pos('scan', Lowercase(FR.Name)) > 0 then
          Envisager(Sous);
        if Profondeur > 1 then
          Parcourir(Sous, Profondeur - 1);
      end;
    until not FindNext(FR);
  finally
    FindClose(FR);
  end;
end;

function ChercherDonnees(): String;
var
  Lettre: Integer;
  Profil: String;
begin
  MeilleurDossier := '';
  MeilleureDate := -1;
  Profil := GetEnv('USERPROFILE');
  { L'installateur peut etre lance depuis la copie portable elle-meme. }
  Envisager(ExpandConstant('{src}'));
  Envisager(ExtractFileDir(ExpandConstant('{src}')));
  Parcourir(ExpandConstant('{userdesktop}'), 2);
  Parcourir(ExpandConstant('{userdocs}'), 2);
  Parcourir(Profil + '\Downloads', 2);
  Parcourir(GetEnv('OneDrive'), 2);
  Parcourir(Profil, 1);
  { Dossiers places a la racine d'un disque, par exemple D:\Jeux\Scan SC.
    Seulement si rien n'a ete trouve : un disque dur en veille peut mettre plusieurs secondes a repondre. }
  if MeilleurDossier = '' then
    for Lettre := Ord('C') to Ord('Z') do
    Parcourir(Chr(Lettre) + ':\', 2);
  Result := MeilleurDossier;
end;

function DonneesDejaInstallees(): Boolean;
begin
  Result := EstDossierDonnees(ExpandConstant(DOSSIER_INSTALLE));
end;

procedure CreerPageDonnees(Apres: Integer);
begin
  PageDonnees := CreateInputDirPage(Apres,
    'Données existantes',
    'Reprendre les données d''une ancienne copie de Scan SC ?',
    'Ces données (réglages, plans cochés, rangs, cache) seront copiées dans le dossier de l''application installée. ' +
    'Le dossier d''origine n''est pas modifié.'#13#10#13#10 +
    'Vide ce champ pour partir de zéro.',
    False, '');
  PageDonnees.Add('Dossier « data » ou dossier de Scan SC :');
  { Mise a jour : les donnees sont deja installees, inutile de fouiller le PC. }
  if not DonneesDejaInstallees() then
    PageDonnees.Values[0] := ChercherDonnees();
end;

function PasserPageDonnees(PageID: Integer): Boolean;
begin
  { Des donnees sont deja installees : elles ne sont jamais ecrasees. }
  Result := (PageDonnees <> nil) and (PageID = PageDonnees.ID) and DonneesDejaInstallees();
end;

function ValiderPageDonnees(PageID: Integer): Boolean;
begin
  Result := True;
  if (PageDonnees = nil) or (PageID <> PageDonnees.ID) or (Trim(PageDonnees.Values[0]) = '') then
    Exit;
  if DossierDonnees(PageDonnees.Values[0]) = '' then
  begin
    MsgBox('Aucune donnée de Scan SC dans ce dossier.'#13#10 +
           'Choisis le dossier « data » (il contient state.json ou reglages.json), ou vide le champ.',
           mbError, MB_OK);
    Result := False;
  end;
end;

procedure CopierArbre(Source, Destination: String);
var
  FR: TFindRec;
begin
  ForceDirectories(Destination);
  if FindFirst(Source + '\*', FR) then
  try
    repeat
      if (FR.Name <> '.') and (FR.Name <> '..') then
      begin
        if (FR.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then
          CopierArbre(Source + '\' + FR.Name, Destination + '\' + FR.Name)
        else if not FileExists(Destination + '\' + FR.Name) then
          FileCopy(Source + '\' + FR.Name, Destination + '\' + FR.Name, True);
      end;
    until not FindNext(FR);
  finally
    FindClose(FR);
  end;
end;

procedure ReprendreDonnees();
var
  Source: String;
begin
  if (PageDonnees = nil) or DonneesDejaInstallees() then
    Exit;
  Source := DossierDonnees(PageDonnees.Values[0]);
  if Source = '' then
    Exit;
  WizardForm.StatusLabel.Caption := 'Reprise des données de ' + Source + '…';
  CopierArbre(Source, ExpandConstant(DOSSIER_INSTALLE));
end;
