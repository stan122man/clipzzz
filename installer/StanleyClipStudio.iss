; Clipzzz installer (Inno Setup 6.7+).
; Built by scripts\build_installer.py, which prepares SourceDir and passes these defines.
; Installs for the current Windows user only: no admin prompt, nothing outside their profile.
; Artwork (beach + crab) comes from installer\art\make_installer_art.py.

#ifndef SourceDir
  #define SourceDir "..\build\installer\stage"
#endif
#ifndef OutputDir
  #define OutputDir "..\build\installer"
#endif
#ifndef AppVersion
  #define AppVersion "2.0.17"
#endif

#ifndef Preview
  #define AppName "Clipzzz"
#endif
#define Launcher "{app}\runtime\python\pythonw.exe"
; Single-quoted so the section line gets the doubled quotes Inno needs around a path with spaces.
#define LauncherArgs '"""{app}\Clipzzz.pyw"""'
#define AppIcon "{app}\clipzzz.ico"
; Windows names notifications and groups taskbar buttons by this ID; the shortcuts
; carry it too, so both show as "Clipzzz" (Clipzzz.pyw gives the window the same ID).
#define AppUserModel "Clipzzz.Desktop"
; Stops this copy's background server so its files can be replaced or removed.
#define StopArgs '"-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File ""{app}\stop-clipzzz.ps1"""'
#define Art "art"

; Preview build (art check only): a throwaway app that installs nothing real.
#ifdef Preview
  #define AppName "Clipzzz Preview"
#endif

[Setup]
#ifdef Preview
AppId={{0F7C5E1B-5AA0-4E35-9B1C-7C1C0D7E2B11}
Uninstallable=no
CreateAppDir=yes
#else
AppId={{1985AD16-5DBC-46DD-940F-C686CEBAFA92}
#endif
AppName={#AppName}
AppVersion={#AppVersion}
VersionInfoVersion={#AppVersion}.0
VersionInfoTextVersion={#AppVersion}
VersionInfoProductVersion={#AppVersion}.0
VersionInfoProductTextVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Clipzzz
LicenseFile=..\LICENSE
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableDirPage=no
DisableProgramGroupPage=yes
DisableReadyPage=yes
DisableWelcomePage=no
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir={#OutputDir}
#ifdef Update
; A small update: only the files changed since full release {#BaseVersion}.
OutputBaseFilename=Clipzzz Update {#AppVersion}
#else
OutputBaseFilename=Clipzzz Setup
#endif
SetupIconFile=..\assets\branding\stanley-clip-studio-crab.ico
UninstallDisplayIcon={#AppIcon}
UninstallDisplayName={#AppName}
Compression=lzma2/normal
SolidCompression=no
LZMANumBlockThreads=4
CloseApplications=yes
; Dusk-on-the-beach look in the logo's colours, whatever the PC's light/dark setting.
WizardStyle=modern dark hidebevels includetitlebar
WizardBackColor=#1d1522
WizardBackImageFile={#Art}\wizard-back-720.png,{#Art}\wizard-back-1080.png,{#Art}\wizard-back-1440.png
WizardImageFile={#Art}\wizard-image-202.png,{#Art}\wizard-image-303.png,{#Art}\wizard-image-404.png
WizardSmallImageFile={#Art}\wizard-small-58.png,{#Art}\wizard-small-87.png,{#Art}\wizard-small-116.png

[Messages]
#ifdef Update
WelcomeLabel1=Update [name] to {#AppVersion}
WelcomeLabel2=This brings your copy of [name] up to date. Your shows, clips, videos and settings stay exactly as they are.%n%nIf [name] is open, it closes for a moment and you can open it again at the end.
InstallingLabel=Hang tight while the crab brings the new bits over.
FinishedHeadingLabel=[name] is up to date!
FinishedLabel=You're on version {#AppVersion}.
#else
WelcomeLabel1=Welcome to [name]!
WelcomeLabel2=Turn long videos into short, captioned clips for TikTok, Reels and Shorts.%n%nThis takes a couple of minutes. When it opens, a short welcome helps you connect ChatGPT, Claude, Google Gemini, Grok, or a local AI model.
InstallingLabel=Hang tight while the crab carries [name] onto your computer.
FinishedHeadingLabel=[name] is ready to clip!
FinishedLabel=You'll find [name] in the Start menu (and on your desktop if you asked for a shortcut).
#endif

#ifndef Update
[Tasks]
Name: "desktopicon"; Description: "Put a shortcut on my desktop"; GroupDescription: "Shortcuts:"
#endif

#ifdef RemovedList
[InstallDelete]
; Files the new version no longer has.
#include RemovedList
#endif

[Files]
; The crab that scuttles along the beach while installing (used by [Code], never installed).
Source: "{#Art}\crab-walk-0.png"; Flags: dontcopy
Source: "{#Art}\crab-walk-1.png"; Flags: dontcopy
Source: "{#Art}\crab-walk-2.png"; Flags: dontcopy
Source: "{#Art}\crab-walk-3.png"; Flags: dontcopy
; Never replace a recipient's existing local preferences on upgrade.
Source: "{#SourceDir}\.env"; DestDir: "{app}"; Flags: onlyifdoesntexist skipifsourcedoesntexist
Source: "{#SourceDir}\*"; DestDir: "{app}"; Excludes: ".stanley-installer-stage,.env"; Flags: ignoreversion recursesubdirs createallsubdirs

#ifndef Preview
[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{#Launcher}"; Parameters: {#LauncherArgs}; WorkingDir: "{app}"; IconFilename: "{#AppIcon}"; AppUserModelID: "{#AppUserModel}"
#ifndef Update
Name: "{autodesktop}\{#AppName}"; Filename: "{#Launcher}"; Parameters: {#LauncherArgs}; WorkingDir: "{app}"; IconFilename: "{#AppIcon}"; AppUserModelID: "{#AppUserModel}"; Tasks: desktopicon
#endif

[Run]
Filename: "{#Launcher}"; Parameters: {#LauncherArgs}; WorkingDir: "{app}"; Description: "Open {#AppName} now"; Flags: nowait postinstall skipifsilent
Filename: "{#Launcher}"; Parameters: {#LauncherArgs}; WorkingDir: "{app}"; Flags: nowait skipifnotsilent; Check: IsDesktopUpdate

#endif
#ifdef Preview
[Run]
; Keeps the installing page up long enough to watch the crab.
Filename: "{sys}\cmd.exe"; Parameters: "/c ping -n 9 127.0.0.1 >nul"; Flags: runhidden
#else
[UninstallRun]
Filename: "powershell.exe"; Parameters: {#StopArgs}; Flags: runhidden waituntilterminated; RunOnceId: "StopClipzzz"

; Let Inno remove the files it installed. Never recursively erase a chosen
; destination: other files in it may belong to the user.
#endif

[Code]
const
  CrabFrameCount = 4;

var
  CrabTimer: LongWord;
  CrabFrames: array [0..3] of TBitmapImage;
  CrabFrame, CrabX, CrabDir, CrabMinX, CrabMaxX: Integer;

function SetTimer(hWnd, nIDEvent, uElapse, lpTimerFunc: LongWord): LongWord;
external 'SetTimer@user32.dll stdcall';

function KillTimer(hWnd, nIDEvent: LongWord): Boolean;
external 'KillTimer@user32.dll stdcall';

// One step of the crab's scuttle: next leg pose, a little further along the sand.
procedure CrabStep(Arg1, Arg2, Arg3, Arg4: LongWord);
begin
  CrabFrames[CrabFrame].Visible := False;
  CrabFrame := (CrabFrame + 1) mod CrabFrameCount;
  CrabX := CrabX + CrabDir * ScaleX(4);
  if CrabX >= CrabMaxX then begin
    CrabX := CrabMaxX;
    CrabDir := -1;
  end;
  if CrabX <= CrabMinX then begin
    CrabX := CrabMinX;
    CrabDir := 1;
  end;
  CrabFrames[CrabFrame].Left := CrabX;
  CrabFrames[CrabFrame].Visible := True;
end;

procedure StopCrab;
var
  I: Integer;
begin
  if CrabTimer <> 0 then begin
    KillTimer(0, CrabTimer);
    CrabTimer := 0;
  end;
  for I := 0 to CrabFrameCount - 1 do
    if CrabFrames[I] <> nil then
      CrabFrames[I].Visible := False;
end;

procedure InitializeWizard;
var
  I, CrabW, CrabH, SandTop: Integer;
begin
  // Place the animated crab directly onto InstallingPage's open beach strip
  // (below ProgressGauge) so OuterNotebook never clips the top of its claws.
  CrabH := ScaleY(56);
  CrabW := CrabH * 162 div 168;
  SandTop := WizardForm.InstallingPage.ClientHeight - CrabH - ScaleY(8);
  if SandTop < WizardForm.ProgressGauge.Top + WizardForm.ProgressGauge.Height + ScaleY(8) then
    SandTop := WizardForm.ProgressGauge.Top + WizardForm.ProgressGauge.Height + ScaleY(8);
  for I := 0 to CrabFrameCount - 1 do begin
    ExtractTemporaryFile('crab-walk-' + IntToStr(I) + '.png');
    CrabFrames[I] := TBitmapImage.Create(WizardForm);
    CrabFrames[I].Parent := WizardForm.InstallingPage;
    CrabFrames[I].Width := CrabW;
    CrabFrames[I].Height := CrabH;
    CrabFrames[I].Top := SandTop;
    CrabFrames[I].Left := ScaleX(8);
    CrabFrames[I].Stretch := True;
    CrabFrames[I].BackColor := clNone;
    CrabFrames[I].PngImage.LoadFromFile(ExpandConstant('{tmp}\crab-walk-' + IntToStr(I) + '.png'));
    CrabFrames[I].BringToFront;
    CrabFrames[I].Visible := False;
  end;
  CrabMinX := ScaleX(8);
  CrabMaxX := WizardForm.InstallingPage.ClientWidth - CrabW - ScaleX(8);
  if CrabMaxX < CrabMinX then
    CrabMaxX := CrabMinX;
  CrabX := CrabMinX;
  CrabDir := 1;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpInstalling then begin
    CrabFrames[CrabFrame].Left := CrabX;
    CrabFrames[CrabFrame].BringToFront;
    CrabFrames[CrabFrame].Visible := True;
    if CrabTimer = 0 then
      CrabTimer := SetTimer(0, 0, 70, CreateCallback(@CrabStep));
  end else
    StopCrab;
end;

procedure DeinitializeSetup;
begin
  StopCrab;
end;

#ifdef Update
// An update only holds what changed since full release {#BaseVersion}: it needs that
// release (or a later update of it) already installed.
function InitializeSetup: Boolean;
var
  Installed: AnsiString;
  InstallDir: String;
begin
  Result := False;
  if not RegQueryStringValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{1985AD16-5DBC-46DD-940F-C686CEBAFA92}_is1', 'Inno Setup: App Path', InstallDir) then
    InstallDir := ExpandConstant('{localappdata}\Programs\Clipzzz');
  if not LoadStringFromFile(AddBackslash(InstallDir) + 'version.json', Installed) then
    MsgBox('Clipzzz isn''t installed on this computer yet.' + #13#10#13#10 +
           'Install it with "Clipzzz Setup.exe" first, then run this update.', mbInformation, MB_OK)
  else if Pos('"base": "{#BaseVersion}"', String(Installed)) = 0 then
    MsgBox('This update is for a different copy of Clipzzz.' + #13#10#13#10 +
           'Download the latest "Clipzzz Setup.exe" and install that instead (your shows and clips are kept).', mbInformation, MB_OK)
  else
    Result := True;
end;

#endif
function IsDesktopUpdate: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:CLIPZZZUPDATE|0}') = '1');
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
  Arguments: String;
begin
  Result := '';
  if FileExists(ExpandConstant('{app}\stop-clipzzz.ps1')) then
  begin
    Arguments := '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' +
                 ExpandConstant('{app}\stop-clipzzz.ps1') + '"';
    if IsDesktopUpdate then
      Arguments := Arguments + ' -RequireIdle';
    if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'), Arguments, '',
                SW_HIDE, ewWaitUntilTerminated, ResultCode) or (ResultCode <> 0) then
      Result := 'Clipzzz is still busy or could not be safely stopped. Finish your work and try again.';
  end else if IsDesktopUpdate then
    Result := 'The installed copy could not be verified. Run the full installer instead.';
end;
