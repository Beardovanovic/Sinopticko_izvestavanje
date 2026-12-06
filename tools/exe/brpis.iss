; BRPIS – program za instalaciju (setup .exe) za ZAVRŠENU verziju, samo kada Bojan to zatraži.
;
; Pravi ga ručno pokretanje ".github/workflows/exe.yml" (polje "verzija") od zip-a koji je već objavljen u
; Release-u te verzije: u .exe su TAČNO isti fajlovi kao u zip-u (bez Whisper modela). Zip i običan Release
; se ne menjaju. Uputstvo: tools/exe/README.md
;
;   ISCC.exe /DAppVer=0.122.0 /DSrc=C:\put\do\raspakovanog\BRPIS /DOutDir=C:\izlaz tools\exe\brpis.iss
;
; Šta program za instalaciju radi i šta NE dira:
;   - instalira u izabrani folder (podrazumevano C:\BRPIS; sledeći put nudi folder iz prošle instalacije);
;     može i preko starog foldera programa (npr. Desktop\Sinoptik): tada briše samo stare delove programa
;     (python\, sinoptik\, protocols\, licence\, tesseract\) i stavlja nove;
;   - NIKADA ne dira modeli\, sinoptik.ini, diktiranje_recnik.txt, diktiranje_uzorci\, verzije\ (ni pri
;     instalaciji ni pri deinstalaciji), ni bazu, ključ, dnevnike i indekse – oni su van foldera programa
;     (%APPDATA%\IOV\Sinoptik, C:\ProgramData\Sinoptik, %LOCALAPPDATA%\Sinoptik, deljeni folder);
;   - ne gasi otvoren BRPIS: traži da se prvo zatvori (da se ne izgubi upisan tekst);
;   - ne traži administratorska prava (instalira za korisnika; administrator može izabrati "za sve korisnike").
; Starter (sinoptik/update.py, v0.54.0) pokreće najnoviju od: verzije u folderu, verzije iz verzije\trenutna.txt
; i objavljene verzije – zato instalacija preko starog foldera radi i sa prinudnim ažuriranjem.

#ifndef AppVer
  #error "Zadati verziju: /DAppVer=0.122.0"
#endif
#ifndef Src
  #error "Zadati raspakovan folder iz zip-a: /DSrc=..."
#endif
#ifndef OutDir
  #define OutDir "."
#endif

[Setup]
; AppId se NIKADA ne menja: po njemu Windows zna da je to isti program (nadogradnja, folder iz prošle instalacije)
AppId={{F482AB3E-2FDB-4257-9287-A13EF833B96F}
AppName=BRPIS
AppVersion={#AppVer}
AppVerName=BRPIS {#AppVer}
VersionInfoVersion={#AppVer}
VersionInfoProductName=BRPIS – Patološki informacioni sistem
VersionInfoDescription=BRPIS {#AppVer} – instalacija
DefaultDirName=C:\BRPIS
UsePreviousAppDir=yes
DirExistsWarning=no
DefaultGroupName=BRPIS
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutDir}
OutputBaseFilename=BRPIS-{#AppVer}-setup-win64
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; otvoren BRPIS se ne gasi (Restart Manager bi ga zatvorio bez čuvanja); proverava se u [Code]
CloseApplications=no
RestartApplications=no
UninstallDisplayName=BRPIS {#AppVer}
UninstallDisplayIcon={app}\python\pythonw.exe
SetupLogging=yes

[Languages]
Name: "sr"; MessagesFile: "SerbianLatin.isl"

[Messages]
WelcomeLabel2=Instaliraće se BRPIS [name/ver] (Patološki informacioni sistem).%n%nMože se izabrati i postojeći folder programa (npr. stari folder Sinoptik): tada se menjaju samo delovi programa, a ostaju modeli\, sinoptik.ini, diktiranje_recnik.txt, diktiranje_uzorci\ i verzije\. Baza i ključ nisu u folderu programa i ne diraju se.%n%nPre nastavka zatvorite BRPIS na ovom računaru.

[Tasks]
Name: "desktopicon"; Description: "Prečica BRPIS na radnoj površini (Desktop)"

[InstallDelete]
; samo stari delovi programa (da ne ostanu fajlovi koje nova verzija više nema); podaci korisnika ostaju
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\sinoptik"
Type: filesandordirs; Name: "{app}\protocols"
Type: filesandordirs; Name: "{app}\licence"
Type: filesandordirs; Name: "{app}\tesseract"

[Files]
; ceo raspakovan folder iz zip-a; ono što pripada korisniku se nikada ne kopira preko (i nije u zip-u)
Source: "{#Src}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "\modeli,\sinoptik.ini,\diktiranje_recnik.txt,\diktiranje_uzorci,\verzije"

[Icons]
Name: "{autoprograms}\BRPIS"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\main.py"""; WorkingDir: "{app}"; Comment: "BRPIS – Patološki informacioni sistem"
Name: "{autodesktop}\BRPIS"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\main.py"""; WorkingDir: "{app}"; Comment: "BRPIS – Patološki informacioni sistem"; Tasks: desktopicon

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\main.py"""; WorkingDir: "{app}"; Description: "Pokreni BRPIS"; Flags: postinstall nowait skipifsilent

[UninstallDelete]
; .pyc fajlovi koje Python napravi u radu; samo folderi programa, nikada modeli\, verzije\ ni podešavanja
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\sinoptik"
Type: filesandordirs; Name: "{app}\protocols"
Type: filesandordirs; Name: "{app}\licence"
Type: filesandordirs; Name: "{app}\tesseract"

[Code]
{ Da li je BRPIS iz foldera Dir upravo pokrenut (program, zakazano indeksiranje, server_task): bilo koji
  python.exe / pythonw.exe iz Dir\python\. Procesi drugih korisnika bez administratorskih prava ne pokazuju
  putanju; tada ih Windows ionako ne bi pustio da se fajlovi zamene (Inno pita "Pokušaj ponovo"). }
function BrpisRunning(Dir: String): Boolean;
var
  Locator, Service, Procs, P: Variant;
  I: Integer;
  Prefix, Path: String;
begin
  Result := False;
  Prefix := Lowercase(AddBackslash(Dir) + 'python\');
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Service := Locator.ConnectServer('.', 'root\CIMV2');
    Procs := Service.ExecQuery('SELECT ExecutablePath FROM Win32_Process WHERE Name = ''python.exe'' OR Name = ''pythonw.exe''');
    for I := 0 to Procs.Count - 1 do
    begin
      P := Procs.ItemIndex(I);
      if not VarIsNull(P.ExecutablePath) then
      begin
        Path := P.ExecutablePath;      { Variant -> String, pa tek onda Lowercase }
        Path := Lowercase(Path);
        if Pos(Prefix, Path) = 1 then
        begin
          Result := True;
          Exit;
        end;
      end;
    end;
  except
    Log('Provera pokrenutog BRPIS-a nije uspela: ' + GetExceptionMessage);
  end;
end;

function WaitUntilClosed(Dir: String): Boolean;
begin
  Result := True;
  while BrpisRunning(Dir) do
  begin
    if SuppressibleMsgBox('BRPIS iz foldera' + #13#10 + Dir + #13#10 +
        'je sada otvoren (ili radi zakazano indeksiranje / rezervna kopija).' + #13#10#13#10 +
        'Sačuvajte rad i zatvorite BRPIS, pa kliknite "Pokušaj ponovo".',
        mbError, MB_RETRYCANCEL, IDCANCEL) <> IDRETRY then
    begin
      Result := False;
      Exit;
    end;
  end;
end;

{ Folder mora biti prazan, nov, ili folder programa (ima main.py): da se slučajno ne izabere npr. C:\ ili
  Dokumenti, gde bi se brisali tuđi folderi "python" ili "licence". }
function SuitableDir(Dir: String): Boolean;
var
  F: TFindRec;
  Empty: Boolean;
begin
  Result := True;
  if not DirExists(Dir) then Exit;
  if FileExists(AddBackslash(Dir) + 'main.py') then Exit;
  Empty := True;
  if FindFirst(AddBackslash(Dir) + '*', F) then
  begin
    try
      repeat
        if (F.Name <> '.') and (F.Name <> '..') then Empty := False;
      until (not Empty) or (not FindNext(F));
    finally
      FindClose(F);
    end;
  end;
  Result := Empty;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if CurPageID = wpSelectDir then
  begin
    if not SuitableDir(WizardDirValue) then
    begin
      SuppressibleMsgBox('Folder' + #13#10 + WizardDirValue + #13#10 +
        'nije prazan, a nije ni folder programa BRPIS/Sinoptik (nema main.py).' + #13#10#13#10 +
        'Izaberite prazan ili nov folder (npr. C:\BRPIS), ili stari folder programa.',
        mbError, MB_OK, IDOK);
      Result := False;
    end;
  end
  else if CurPageID = wpReady then
    Result := WaitUntilClosed(WizardDirValue);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  { tiha instalacija (/VERYSILENT) ne prolazi kroz stranice: iste provere ovde }
  if WizardSilent then
  begin
    if not SuitableDir(WizardDirValue) then
      Result := 'Folder ' + WizardDirValue + ' nije prazan, a nije ni folder programa BRPIS (nema main.py).'
    else if BrpisRunning(WizardDirValue) then
      Result := 'BRPIS iz foldera ' + WizardDirValue + ' je otvoren; zatvorite ga pa pokrenite instalaciju ponovo.';
  end;
end;

function InitializeUninstall(): Boolean;
begin
  Result := WaitUntilClosed(ExpandConstant('{app}'));
end;
