; Vellum App: install on every other office PC. Puts a Vellum icon on the desktop.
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

[InstallDelete]
Type: files; Name: "{autodesktop}\Casebook.lnk"
Type: files; Name: "{autoprograms}\Casebook.lnk"

[Icons]
Name: "{autodesktop}\Vellum"; Filename: "{code:EdgePath}"; Parameters: "--app=https://{code:Server}:8765/"; IconFilename: "{app}\casebook.ico"
Name: "{autoprograms}\Vellum"; Filename: "{code:EdgePath}"; Parameters: "--app=https://{code:Server}:8765/"; IconFilename: "{app}\casebook.ico"

[Run]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\trust-ca.ps1"" -Server ""{code:Server}"""; StatusMsg: "Connecting securely to the main office PC..."; Flags: runhidden waituntilterminated
Filename: "{code:EdgePath}"; Parameters: "--app=https://{code:Server}:8765/"; Description: "Open Vellum now"; Flags: postinstall nowait skipifsilent runasoriginaluser

[Code]
var
  ServerPage: TInputQueryWizardPage;

function EdgePath(Param: String): String;
begin
  Result := ExpandConstant('{commonpf32}\Microsoft\Edge\Application\msedge.exe');
  if not FileExists(Result) then
    Result := ExpandConstant('{commonpf64}\Microsoft\Edge\Application\msedge.exe');
end;

function Server(Param: String): String;
begin
  Result := Trim(ServerPage.Values[0]);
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
