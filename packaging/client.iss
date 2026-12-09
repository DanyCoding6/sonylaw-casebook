; Vellum App: install on every other office PC. Installs the Vellum app for Windows for the person
; running it, points it at the main office PC and puts a Vellum icon on the desktop.
; The AppId, install folder and installer file name keep their old names so existing installs update in place.
#define AppVer GetEnv("CASEBOOK_VERSION")
#if AppVer == ""
  #define AppVer "0.1.0"
#endif

[Setup]
AppId={{6A0F2C1E-4C7B-4D1A-9E39-CASEBOOKAPP1}
AppName=Vellum
AppVersion={#AppVer}
AppPublisher=Sony Law
DefaultDirName={autopf}\Casebook
DisableProgramGroupPage=yes
DisableDirPage=yes
OutputBaseFilename=Casebook-App-Setup
OutputDir=..\dist-installers
SetupIconFile=casebook.ico
UninstallDisplayIcon={app}\casebook.ico
PrivilegesRequired=admin
WizardStyle=modern

[Files]
Source: "casebook.ico"; DestDir: "{app}"
Source: "trust-ca.ps1"; DestDir: "{app}"
; The Vellum app for Windows (built from desktop/). Kept here so anyone on this PC can install it again.
Source: "..\dist-desktop\Vellum-Setup.exe"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
Type: files; Name: "{autodesktop}\Casebook.lnk"
Type: files; Name: "{autoprograms}\Casebook.lnk"
; Older versions opened Vellum in a browser window from these shortcuts. The app makes its own.
Type: files; Name: "{autodesktop}\Vellum.lnk"
Type: files; Name: "{autoprograms}\Vellum.lnk"

[UninstallDelete]
Type: files; Name: "{commonappdata}\Vellum\server.txt"

[Run]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\trust-ca.ps1"" -Server ""{code:Server}"""; StatusMsg: "Connecting securely to the main office PC..."; Flags: runhidden waituntilterminated
; Installs the app for the person who started this installer (no admin needed for its own updates), then opens it.
Filename: "{app}\Vellum-Setup.exe"; Parameters: "{code:AppArgs}"; StatusMsg: "Installing the Vellum app..."; BeforeInstall: SaveServer; Flags: waituntilterminated runasoriginaluser

[Code]
var
  ServerPage: TInputQueryWizardPage;

function Server(Param: String): String;
begin
  Result := Trim(ServerPage.Values[0]);
end;

// The app reads this on first start, so nobody has to type the address in.
procedure SaveServer;
begin
  ForceDirectories(ExpandConstant('{commonappdata}\Vellum'));
  SaveStringToFile(ExpandConstant('{commonappdata}\Vellum\server.txt'), 'https://' + Server('') + ':8765', False);
end;

function AppArgs(Param: String): String;
begin
  Result := '/S';
  if not WizardSilent then
    Result := Result + ' --force-run';
end;

procedure InitializeWizard;
begin
  ServerPage := CreateInputQueryPage(wpWelcome, 'Main office computer',
    'Which computer keeps the Vellum files?',
    'Type the name of the main office PC. It was shown at the end of installing Vellum on that computer. The main PC must be switched on.');
  ServerPage.Add('Main PC name:', False);
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = ServerPage.ID) and (Server('') = '') then begin
    MsgBox('Please type the main PC''s name.', mbError, MB_OK);
    Result := False;
  end;
end;
