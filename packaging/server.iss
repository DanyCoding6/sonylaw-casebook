; Vellum Server: install on the ONE main office PC that keeps all the files.
; Internal names (CasebookServer.exe, C:\ProgramData\Casebook, the "Casebook Server"/"Casebook Update" tasks,
; the firewall rule and the installer file name) stay as they are so existing installs keep updating.
#define AppVer GetEnv("CASEBOOK_VERSION")
; the commit this installer was built from, so the nightly update knows which code is built in
#define Commit GetEnv("GITHUB_SHA")
#if AppVer == ""
  #define AppVer "0.1.0"
#endif

[Setup]
AppId={{6A0F2C1E-4C7B-4D1A-9E39-CASEBOOKSRV1}
AppName=Vellum Server
AppVersion={#AppVer}
AppPublisher=Sony Law
DefaultDirName={autopf}\Casebook Server
DisableProgramGroupPage=yes
OutputBaseFilename=Casebook-Main-PC-Setup
OutputDir=..\dist-installers
SetupIconFile=casebook.ico
UninstallDisplayIcon={app}\CasebookServer.exe
PrivilegesRequired=admin
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=no

[Messages]
WelcomeLabel2=This installs Vellum on this computer as the MAIN office PC.%n%nAll client files will be kept on this computer, encrypted, and backed up every night. Install this on one computer only. Other computers get the "Vellum App" installer.%n%nThis computer needs to stay switched on and signed in during office hours.

[Files]
Source: "..\dist\CasebookServer\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
Source: "casebook.ico"; DestDir: "{app}"
Source: "phone-access.ps1"; DestDir: "{app}"
Source: "update.ps1"; DestDir: "{app}"
Source: "server-task.ps1"; DestDir: "{app}"
; the Python packages built in: newer code fetched at night is only used if it needs the same ones
Source: "..\requirements.txt"; DestDir: "{app}"
; The Vellum app for Windows (built from desktop/). The server also offers it to the other office PCs from Settings.
Source: "..\dist-desktop\Vellum-Setup.exe"; DestDir: "{app}\desktop"; Flags: ignoreversion
; what the app's quiet updates read from this server
Source: "..\dist-desktop\latest.yml"; DestDir: "{app}\desktop"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\dist-desktop\Vellum-Setup.exe.blockmap"; DestDir: "{app}\desktop"; Flags: ignoreversion skipifsourcedoesntexist

[InstallDelete]
; a new installer always brings newer code than anything the nightly update fetched before it
Type: files; Name: "{commonappdata}\Casebook\code\current.txt"
; shortcuts from before the app was called Vellum
Type: files; Name: "{autodesktop}\Casebook.lnk"
Type: files; Name: "{autoprograms}\Casebook.lnk"
Type: files; Name: "{autoprograms}\Casebook phone access (Tailscale).lnk"
; older versions opened Vellum in a browser window from these; the app makes its own shortcuts.
; Left alone by the nightly update, which can't install the app for the person signed in.
Type: files; Name: "{autodesktop}\Vellum.lnk"; Check: not IsUpdate
Type: files; Name: "{autoprograms}\Vellum.lnk"; Check: not IsUpdate

[UninstallDelete]
Type: files; Name: "{commonappdata}\Vellum\server.txt"

[Icons]
Name: "{autoprograms}\Vellum phone access (Tailscale)"; Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\phone-access.ps1"""; IconFilename: "{app}\casebook.ico"

[Run]
; make the office's own certificates, then trust them on this PC
Filename: "{app}\CasebookServer.exe"; Parameters: "--init"; Flags: runhidden waituntilterminated runasoriginaluser; Check: not IsUpdate
; only this Windows user, administrators and the system can open the data folder
Filename: "icacls.exe"; Parameters: """{commonappdata}\Casebook"" /inheritance:r /grant:r ""{username}:(OI)(CI)F"" ""*S-1-5-18:(OI)(CI)F"" ""*S-1-5-32-544:(OI)(CI)F"""; Flags: runhidden waituntilterminated; Check: not IsUpdate
Filename: "certutil.exe"; Parameters: "-f -addstore Root ""{commonappdata}\Casebook\certs\casebook-ca.crt"""; Flags: runhidden waituntilterminated; Check: not IsUpdate
; let the other office PCs reach it (private/office network only)
Filename: "netsh.exe"; Parameters: "advfirewall firewall delete rule name=""Casebook"""; Flags: runhidden waituntilterminated; Check: not IsUpdate
Filename: "netsh.exe"; Parameters: "advfirewall firewall add rule name=""Casebook"" dir=in action=allow protocol=TCP localport=8765 profile=private,domain"; Flags: runhidden waituntilterminated; Check: not IsUpdate
; start when someone signs in to this PC, check every 5 minutes that it's still running, never time it out
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\server-task.ps1"" -Create -Exe ""{app}\CasebookServer.exe"""; Flags: runhidden waituntilterminated; Check: not IsUpdate
; check for a new version every night at 3am (after the 1am backup) and install it
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\update.ps1"" -Register"; Flags: runhidden waituntilterminated; Check: not IsUpdate
Filename: "{app}\CasebookServer.exe"; Flags: nowait runasoriginaluser; Check: not IsUpdate
Filename: "schtasks.exe"; Parameters: "/Run /TN ""Casebook Server"""; Flags: runhidden waituntilterminated; Check: IsUpdate
; install the Vellum app for the person signed in (it updates itself after this), then open it
Filename: "{app}\desktop\Vellum-Setup.exe"; Parameters: "{code:AppArgs}"; StatusMsg: "Installing the Vellum app..."; BeforeInstall: SaveServer; Flags: waituntilterminated runasoriginaluser; Check: not IsUpdate

[UninstallRun]
Filename: "schtasks.exe"; Parameters: "/Delete /F /TN ""Casebook Server"""; Flags: runhidden; RunOnceId: "task"
Filename: "taskkill.exe"; Parameters: "/F /IM CasebookServer.exe"; Flags: runhidden; RunOnceId: "kill"
Filename: "netsh.exe"; Parameters: "advfirewall firewall delete rule name=""Casebook"""; Flags: runhidden; RunOnceId: "fw"
Filename: "schtasks.exe"; Parameters: "/Delete /F /TN ""Casebook Update"""; Flags: runhidden; RunOnceId: "upd"

[Code]
function IsUpdate: Boolean;
begin
  Result := ExpandConstant('{param:UPDATE|0}') = '1';
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  { stop the running server so its files can be replaced }
  Exec('taskkill.exe', '/F /IM CasebookServer.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Sleep(1500);
  Result := '';
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    SaveStringToFile(ExpandConstant('{app}\version.txt'), '{#AppVer}', False);
    SaveStringToFile(ExpandConstant('{app}\commit.txt'), Copy('{#Commit}', 1, 12), False);
  end;
end;

// The app reads this on first start, so it opens this PC's Vellum without asking.
procedure SaveServer;
begin
  ForceDirectories(ExpandConstant('{commonappdata}\Vellum'));
  SaveStringToFile(ExpandConstant('{commonappdata}\Vellum\server.txt'), 'https://localhost:8765', False);
end;

function AppArgs(Param: String): String;
begin
  Result := '/S';
  if not WizardSilent then
    Result := Result + ' --force-run';
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpFinished then
    WizardForm.FinishedLabel.Caption :=
      'Vellum is installed. Your client files are kept in C:\ProgramData\Casebook and will NOT be removed if you uninstall.' + #13#10 + #13#10 +
      'This computer''s name is:  ' + GetComputerNameString + #13#10 +
      'Type this name when installing the Vellum App on the other office computers.' + #13#10 + #13#10 +
      'IMPORTANT: copy the file C:\ProgramData\Casebook\casebook.key to a USB stick and keep it somewhere safe. Without it the files and backups cannot be opened.';
end;
