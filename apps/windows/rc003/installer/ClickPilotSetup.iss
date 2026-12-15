; ClickPilot's separate, per-user installer. Compiled by the candidate
; wrapper after it verifies the exact runtime receipt and frozen source.
#ifndef CandidateDir
  #error A verified ClickPilot runtime directory is required
#endif
#ifndef CandidateReceipt
  #error A verified ClickPilot runtime receipt is required
#endif
#ifndef CandidateReceiptSHA256
  #error A verified ClickPilot runtime receipt hash is required
#endif
#ifndef CandidateInventory
  #error A verified ClickPilot runtime file inventory is required
#endif
#ifndef CandidateInventorySHA256
  #error A verified ClickPilot inventory hash is required
#endif
#ifndef CandidateContent
  #error The ClickPilot runtime file digests are required
#endif
#ifndef CandidateContentSHA256
  #error A verified runtime file digest list hash is required
#endif
#ifndef CandidateVersion
  #error A verified ClickPilot version is required
#endif
#ifndef CandidateExe
  #error A verified ClickPilot executable is required
#endif
#ifndef CandidateExeSHA256
  #error A verified ClickPilot executable hash is required
#endif
#ifndef CandidateHelperSHA256
  #error A verified ClickPilot helper hash is required
#endif
#ifndef CandidateOutput
  #error A fresh ClickPilot setup output directory is required
#endif

#define ProductGuid "01A26418-849E-71D0-A513-432B20153177"
#define EscapedAppId "{{" + ProductGuid + "}"
#define RuntimeHelper "app\RemoteMicRC003HidHelper.exe"
#define RuntimeReceipt "clickpilot-candidate.json"
#define RuntimeInventory "clickpilot-runtime-files.txt"
#define RuntimeContent "clickpilot-runtime-sha256.txt"
#define ProductRoot "{localappdata}\Programs\ClickPilot"
#define StartLink "{userprograms}\ClickPilot\ClickPilot"
#define DesktopLink "{userdesktop}\ClickPilot"

[Setup]
AppId={#EscapedAppId}
AppName=ClickPilot
AppVersion={#CandidateVersion}
AppPublisher=ClickPilot
DefaultDirName={#ProductRoot}
DisableDirPage=yes
UsePreviousAppDir=no
DefaultGroupName=ClickPilot
DisableProgramGroupPage=yes
UsePreviousGroup=no
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
CloseApplications=no
RestartApplications=no
OutputBaseFilename=ClickPilotSetup-{#CandidateVersion}-unsigned
OutputDir={#CandidateOutput}
UninstallDisplayName=ClickPilot
UninstallDisplayIcon={app}\{#CandidateExe}
SetupLogging=yes

[Files]
Source: "{#CandidateDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "{#CandidateReceipt}"; DestDir: "{app}"; DestName: "{#RuntimeReceipt}"; Flags: ignoreversion
Source: "{#CandidateInventory}"; DestDir: "{app}"; DestName: "{#RuntimeInventory}"; Flags: ignoreversion
Source: "{#CandidateContent}"; DestDir: "{app}"; DestName: "{#RuntimeContent}"; Flags: ignoreversion

[Tasks]
Name: "desktopicon"; Description: "Create a ClickPilot desktop shortcut"; Flags: unchecked

[Icons]
Name: "{#StartLink}"; Filename: "{app}\{#CandidateExe}"; Parameters: "--settings"
Name: "{#DesktopLink}"; Filename: "{app}\{#CandidateExe}"; Parameters: "--settings"; Tasks: desktopicon

[Code]
const
  ProductRegistryKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{{#ProductGuid}}_is1';
  RunRegistryKey = 'Software\Microsoft\Windows\CurrentVersion\Run';
  OwnStartupValue = 'MoteDeckMouseControlPrivate';
  MaintenanceName = 'Global\MoteDeckMouseControlPrivate_InstallerMaintenance';
  SettingsName = 'Local\MoteDeckMouseControlPrivate_SettingsInstance';
  BridgeName = 'Local\MoteDeckMouseControlPrivate_BridgeInstance';
  HandoffName = 'Local\MoteDeckMouseControlPrivate_ApplicationHandoff';
  NavigationName = 'Local\MoteDeckMouseControlPrivate_ElementNavigationInstance';
  ErrorAlreadyExists = 183;
  ErrorFileNotFound = 2;
  ErrorPathNotFound = 3;
  InvalidAttributes = $FFFFFFFF;
  DirectoryAttribute = $10;
  ReparseAttribute = $400;

var
  MaintenanceHandle, SettingsHandle, BridgeHandle, HandoffHandle, NavigationHandle: LongWord;

function CreateNamedMutex(SecurityAttributes: LongWord; InitialOwner: Boolean;
  Name: String): LongWord;
  external 'CreateMutexW@kernel32.dll stdcall';
function CloseKernelHandle(Handle: LongWord): Boolean;
  external 'CloseHandle@kernel32.dll stdcall';
function EntryAttributes(Entry: String): LongWord;
  external 'GetFileAttributesW@kernel32.dll stdcall';
function ElevatedAccount(): Boolean;
  external 'IsUserAnAdmin@shell32.dll stdcall';

procedure ReleaseBarrier(var Handle: LongWord);
begin
  if Handle <> 0 then
  begin
    CloseKernelHandle(Handle);
    Handle := 0;
  end;
end;

procedure ReleaseBarriers;
begin
  ReleaseBarrier(NavigationHandle);
  ReleaseBarrier(HandoffHandle);
  ReleaseBarrier(BridgeHandle);
  ReleaseBarrier(SettingsHandle);
  ReleaseBarrier(MaintenanceHandle);
end;

function AcquireBarrier(Name: String; var Handle: LongWord): Boolean;
var
  ErrorCode: LongWord;
begin
  Handle := CreateNamedMutex(0, False, Name);
  ErrorCode := DLLGetLastError;
  Result := (Handle <> 0) and (ErrorCode <> ErrorAlreadyExists);
  if not Result then
    ReleaseBarrier(Handle);
end;

function AcquireBarriers(): Boolean;
begin
  Result := True;
  if MaintenanceHandle <> 0 then
    exit;

  Result := AcquireBarrier(MaintenanceName, MaintenanceHandle);
  if Result then
    Result := AcquireBarrier(SettingsName, SettingsHandle);
  if Result then
    Result := AcquireBarrier(BridgeName, BridgeHandle);
  if Result then
    Result := AcquireBarrier(HandoffName, HandoffHandle);
  if Result then
    Result := AcquireBarrier(NavigationName, NavigationHandle);
  if not Result then
    ReleaseBarriers;
end;

function PlainDirectoryChain(Path: String; AllowMissing: Boolean): Boolean;
var
  Attributes, ErrorCode: LongWord;
  Parent: String;
begin
  Result := False;
  while Path <> '' do
  begin
    Attributes := EntryAttributes(Path);
    if Attributes = InvalidAttributes then
    begin
      ErrorCode := DLLGetLastError;
      if not AllowMissing or ((ErrorCode <> ErrorFileNotFound) and
         (ErrorCode <> ErrorPathNotFound)) then
        exit;
    end
    else if ((Attributes and ReparseAttribute) <> 0) or
            ((Attributes and DirectoryAttribute) = 0) then
      exit;
    Parent := ExtractFileDir(Path);
    if Parent = Path then
      break;
    Path := Parent;
  end;
  Result := True;
end;

function MissingEntry(Path: String): Boolean;
var
  Attributes, ErrorCode: LongWord;
begin
  Attributes := EntryAttributes(Path);
  ErrorCode := DLLGetLastError;
  Result := (Attributes = InvalidAttributes) and
            ((ErrorCode = ErrorFileNotFound) or (ErrorCode = ErrorPathNotFound));
end;

function PlainFile(Path: String): Boolean;
var
  Attributes: LongWord;
begin
  Attributes := EntryAttributes(Path);
  Result := (Attributes <> InvalidAttributes) and
            ((Attributes and (DirectoryAttribute or ReparseAttribute)) = 0) and
            PlainDirectoryChain(ExtractFileDir(Path), False);
end;

function InstalledRuntimeMatches(Root: String; AllowMissing: Boolean; var Problem: String): Boolean;
var
  InventoryPath, ContentPath, Entry, Path: String;
  Paths, Digests: TArrayOfString;
  Index: Integer;
begin
  Result := False;
  Problem := 'The installed ClickPilot file inventory or digest list could not be verified.';
  InventoryPath := Root + '{#RuntimeInventory}';
  ContentPath := Root + '{#RuntimeContent}';
  if not PlainFile(InventoryPath) or not PlainFile(ContentPath) or
     (CompareText(GetSHA256OfFile(InventoryPath), '{#CandidateInventorySHA256}') <> 0) or
     (CompareText(GetSHA256OfFile(ContentPath), '{#CandidateContentSHA256}') <> 0) or
     not LoadStringsFromFile(InventoryPath, Paths) or (GetArrayLength(Paths) = 0) or
     not LoadStringsFromFile(ContentPath, Digests) or (GetArrayLength(Paths) <> GetArrayLength(Digests)) then
    exit;
  for Index := 0 to GetArrayLength(Paths) - 1 do
  begin
    Entry := Paths[Index];
    if Entry = '' then
      exit;
    if (Entry[1] = '\') or (Pos(':', Entry) <> 0) or
       (Pos('\..\', '\' + Entry + '\') <> 0) then
      exit;
    Path := Root + Entry;
    Problem := 'Could not verify the installed ClickPilot file: ' + Path;
    if AllowMissing and MissingEntry(Path) and
       PlainDirectoryChain(ExtractFileDir(Path), True) then
      continue;
    if not PlainFile(Path) then
      exit;
    if CompareText(GetSHA256OfFile(Path), Digests[Index]) <> 0 then
    begin
      Problem := 'This ClickPilot program file differs from the installed package: ' + Path +
        Chr(13) + Chr(10) + 'Move this file to a backup outside the ClickPilot program folder, then retry uninstall.';
      exit;
    end;
  end;
  Problem := '';
  Result := True;
end;

function FixedRoot(): Boolean;
begin
  Result := CompareText(
    RemoveBackslashUnlessRoot(ExpandFileName(ExpandConstant('{app}'))),
    RemoveBackslashUnlessRoot(ExpandFileName(ExpandConstant('{#ProductRoot}')))) = 0;
end;

function InstalledPayloadMatches(AllowMissing: Boolean; var Problem: String): Boolean;
var
  Root: String;
begin
  Result := False;
  Root := ExpandConstant('{app}\');
  Problem := 'The installed ClickPilot package receipt could not be verified.';
  try
    if not PlainFile(Root + '{#RuntimeReceipt}') or
       (CompareText(GetSHA256OfFile(Root + '{#RuntimeReceipt}'), '{#CandidateReceiptSHA256}') <> 0) then
      exit;
    if not InstalledRuntimeMatches(Root, AllowMissing, Problem) then
      exit;
    if not AllowMissing then
    begin
      Problem := 'The installed ClickPilot executable or HID helper does not match the package.';
      if (CompareText(GetSHA256OfFile(Root + '{#CandidateExe}'), '{#CandidateExeSHA256}') <> 0) or
         (CompareText(GetSHA256OfFile(Root + '{#RuntimeHelper}'), '{#CandidateHelperSHA256}') <> 0) then
        exit;
    end;
    Result := True;
  except
    Result := False;
  end;
end;

function InitializeSetup(): Boolean;
var
  Index: Integer;
  Argument: String;
begin
  Result := False;
  if ElevatedAccount() then
  begin
    MsgBox('Open ClickPilot Setup as the intended standard Windows user.', mbError, MB_OK);
    exit;
  end;
  for Index := 1 to ParamCount do
  begin
    Argument := Uppercase(ParamStr(Index));
    if (Argument = '/CLOSEAPPLICATIONS') or (Argument = '/FORCECLOSEAPPLICATIONS') or
       (Argument = '/RESTARTAPPLICATIONS') then
      exit;
  end;
  Result := True;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := 'Close ClickPilot and retry. Setup cannot verify exclusive access.';
  if not AcquireBarriers() then
    exit;
  try
    Result := 'ClickPilot Setup requires its fixed per-user installation directory.';
    if not FixedRoot() or not PlainDirectoryChain(ExpandConstant('{app}'), True) then
      exit;
    Result := 'An existing ClickPilot installation or directory requires a verified upgrade path.';
    if RegKeyExists(HKCU, ProductRegistryKey) or not MissingEntry(ExpandConstant('{app}')) then
      exit;
    Result := 'ClickPilot Setup cannot use an existing shortcut or a redirected shortcut directory.';
    if not PlainDirectoryChain(ExtractFileDir(ExpandConstant('{#StartLink}')), True) or
       not MissingEntry(ExpandConstant('{#StartLink}.lnk')) then
      exit;
    if WizardIsTaskSelected('desktopicon') and
       (not PlainDirectoryChain(ExtractFileDir(ExpandConstant('{#DesktopLink}')), False) or
        not MissingEntry(ExpandConstant('{#DesktopLink}.lnk'))) then
      exit;
    Result := '';
  finally
    if Result <> '' then
      ReleaseBarriers;
  end;
end;

procedure CurStepChanged(Step: TSetupStep);
var
  Problem: String;
begin
  if (Step = ssPostInstall) and not InstalledPayloadMatches(False, Problem) then
    RaiseException(Problem);
end;

procedure DeinitializeSetup;
begin
  ReleaseBarriers;
end;

function OwnStartupDisabled(): Boolean;
var
  Startup: String;
begin
  if not RegValueExists(HKCU, RunRegistryKey, OwnStartupValue) then
  begin
    Result := True;
    exit;
  end;
  Result := RegQueryStringValue(HKCU, RunRegistryKey, OwnStartupValue, Startup) and
            (CompareText(Trim(Startup), '"' + ExpandConstant('{app}\{#CandidateExe}') + '" --background') <> 0);
end;

function ShortcutStillOwned(Path: String): Boolean;
var
  Shell, Shortcut: Variant;
begin
  Result := True;
  if MissingEntry(Path) then
    exit;
  Result := False;
  if not PlainFile(Path) then
    exit;
  try
    Shell := CreateOleObject('WScript.Shell');
    Shortcut := Shell.CreateShortcut(Path);
    Result := (CompareText(Shortcut.TargetPath, ExpandConstant('{app}\{#CandidateExe}')) = 0) and
              (Shortcut.Arguments = '--settings');
  except
    Result := False;
  end;
end;

function InitializeUninstall(): Boolean;
var
  RegisteredRoot, Problem: String;
begin
  Result := False;
  if ElevatedAccount() or not FixedRoot() or
     not PlainDirectoryChain(ExpandConstant('{app}'), False) or
     not RegQueryStringValue(HKCU, ProductRegistryKey, 'InstallLocation', RegisteredRoot) or
     (CompareText(RemoveBackslashUnlessRoot(RegisteredRoot), ExpandConstant('{app}')) <> 0) or
     not AcquireBarriers() then
  begin
    MsgBox('ClickPilot could not verify the registered per-user installation or exclusive access.', mbError, MB_OK);
    exit;
  end;
  if not InstalledPayloadMatches(True, Problem) then
  begin
    Log(Problem);
    SuppressibleMsgBox(Problem, mbError, MB_OK, IDOK);
    exit;
  end;
  if not ShortcutStillOwned(ExpandConstant('{#StartLink}.lnk')) or
     not ShortcutStillOwned(ExpandConstant('{#DesktopLink}.lnk')) then
  begin
    MsgBox('A ClickPilot shortcut has been replaced. Move the replacement before uninstalling.', mbError, MB_OK);
    exit;
  end;
  if not OwnStartupDisabled() then
  begin
    MsgBox('Disable Start with Windows in this ClickPilot installation, close ClickPilot, and retry.', mbError, MB_OK);
    exit;
  end;
  Result := True;
end;

procedure DeinitializeUninstall;
begin
  ReleaseBarriers;
end;
