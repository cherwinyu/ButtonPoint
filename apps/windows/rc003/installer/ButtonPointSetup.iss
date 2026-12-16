; ButtonPoint's separate, per-user installer. Compiled by the candidate
; wrapper after it verifies the exact runtime receipt and frozen source.
#ifndef CandidateDir
  #error A verified ButtonPoint runtime directory is required
#endif
#ifndef CandidateReceipt
  #error A verified ButtonPoint runtime receipt is required
#endif
#ifndef CandidateReceiptSHA256
  #error A verified ButtonPoint runtime receipt hash is required
#endif
#ifndef CandidateInventory
  #error A verified ButtonPoint runtime file inventory is required
#endif
#ifndef CandidateInventorySHA256
  #error A verified ButtonPoint inventory hash is required
#endif
#ifndef CandidateContent
  #error The ButtonPoint runtime file digests are required
#endif
#ifndef CandidateContentSHA256
  #error A verified runtime file digest list hash is required
#endif
#ifndef CandidateVersion
  #error A verified ButtonPoint version is required
#endif
#ifndef CandidateExe
  #error A verified ButtonPoint executable is required
#endif
#ifndef CandidateExeSHA256
  #error A verified ButtonPoint executable hash is required
#endif
#ifndef CandidateHelperSHA256
  #error A verified ButtonPoint helper hash is required
#endif
#ifndef CandidateOutput
  #error A fresh ButtonPoint setup output directory is required
#endif
#ifndef TransactionInputs
  #error Verified ButtonPoint transaction inputs are required
#endif
#ifndef TransactionInputsSHA256
  #error The ButtonPoint transaction input hash is required
#endif
#ifndef TransactionHelperSHA256
  #error The ButtonPoint transaction helper hash is required
#endif
#ifndef TransactionUninstall
  #error The exact uninstall paths are required
#endif

#define ProductGuid "01A26418-849E-71D0-A513-432B20153177"
#define EscapedAppId "{{" + ProductGuid + "}"
#define RuntimeHelper "app\RemoteMicRC003HidHelper.exe"
#define RuntimeReceipt "buttonpoint-candidate.json"
#define RuntimeInventory "buttonpoint-runtime-files.txt"
#define RuntimeContent "buttonpoint-runtime-sha256.txt"
#define ProductRoot "{localappdata}\Programs\ClickPilot"
#define TransactionExe "ButtonPointMaintenance.exe"

[Setup]
AppId={#EscapedAppId}
AppName=ButtonPoint
AppVersion={#CandidateVersion}
AppPublisher=ButtonPoint
DefaultDirName={#ProductRoot}
DisableDirPage=yes
UsePreviousAppDir=no
DefaultGroupName=ButtonPoint
DisableProgramGroupPage=yes
UsePreviousGroup=no
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
CloseApplications=no
RestartApplications=no
OutputBaseFilename=ButtonPointSetup-{#CandidateVersion}-unsigned
OutputDir={#CandidateOutput}
UninstallDisplayName=ButtonPoint
UninstallDisplayIcon={app}\{#CandidateExe}
SetupLogging=yes
UninstallLogMode=new
CreateUninstallRegKey=no

[Files]
Source: "{#TransactionInputs}\{#TransactionExe}"; Flags: dontcopy
Source: "{#TransactionInputs}\buttonpoint-install-inputs.json"; Flags: dontcopy
Source: "{#TransactionInputs}\buttonpoint-program.zip"; Flags: dontcopy

[Tasks]
Name: "desktopicon"; Description: "Create a ButtonPoint desktop shortcut"; Flags: unchecked

[UninstallDelete]
#include TransactionUninstall

[Code]
const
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
  Prepared, Committed, RecoveryOnly: Boolean;
  TransactionExit: Integer;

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
  Problem := 'The installed ButtonPoint file inventory or digest list could not be verified.';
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
    Problem := 'Could not verify the installed ButtonPoint file: ' + Path;
    if AllowMissing and MissingEntry(Path) and
       PlainDirectoryChain(ExtractFileDir(Path), True) then
      continue;
    if not PlainFile(Path) then
      exit;
    if CompareText(GetSHA256OfFile(Path), Digests[Index]) <> 0 then
    begin
      Problem := 'This ButtonPoint program file differs from the installed package: ' + Path +
        Chr(13) + Chr(10) + 'Move this file to a backup outside the ButtonPoint program folder, then retry uninstall.';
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
  Problem := 'The installed ButtonPoint package receipt could not be verified.';
  try
    if not PlainFile(Root + '{#RuntimeReceipt}') or
       (CompareText(GetSHA256OfFile(Root + '{#RuntimeReceipt}'), '{#CandidateReceiptSHA256}') <> 0) then
      exit;
    if not InstalledRuntimeMatches(Root, AllowMissing, Problem) then
      exit;
    if not AllowMissing then
    begin
      Problem := 'The installed ButtonPoint executable or HID helper does not match the package.';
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
    MsgBox('Open ButtonPoint Setup as the intended standard Windows user.', mbError, MB_OK);
    exit;
  end;
  for Index := 1 to ParamCount do
  begin
    Argument := Uppercase(ParamStr(Index));
    if (Argument = '/CLOSEAPPLICATIONS') or (Argument = '/FORCECLOSEAPPLICATIONS') or
       (Argument = '/RESTARTAPPLICATIONS') then
      exit;
    if Argument = '/RECOVER' then
      RecoveryOnly := True;
  end;
  Result := True;
end;

function Transaction(Action, Helper, Options: String): Boolean;
var
  Parameters, Inputs: String;
  ExitCode: Integer;
begin
  Result := False;
  if (Action <> 'check-uninstall') and (Action <> 'uninstall') then
  begin
    Inputs := ExpandConstant('{tmp}\buttonpoint-install-inputs.json');
    if not PlainFile(Inputs) or (CompareText(GetSHA256OfFile(Inputs), '{#TransactionInputsSHA256}') <> 0) then
      exit;
    Options := '--inputs "' + ExtractFileDir(Inputs) + '" ' + Options;
  end;
  Parameters := Action + ' "' + ExpandConstant('{#ProductRoot}') +
    '" "' + ExpandConstant('{userprograms}\ButtonPoint') +
    '" "' + ExpandConstant('{userdesktop}') + '" "{#CandidateVersion}" "{#CandidateExe}" ' + Options;
  ExitCode := -1;
  Result := PlainFile(Helper) and
    (CompareText(GetSHA256OfFile(Helper), '{#TransactionHelperSHA256}') = 0) and
    ExecAndLogOutput(Helper, Parameters, ExtractFileDir(Helper), SW_HIDE,
      ewWaitUntilTerminated, ExitCode, nil) and (ExitCode = 0);
  Log(Format('ButtonPoint transaction %s result: %d', [Action, ExitCode]));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Options, Temporary, Helper: String;
begin
  Result := 'Close ButtonPoint and retry. Setup cannot verify exclusive access.';
  if not AcquireBarriers() then
    exit;
  try
    Result := 'ButtonPoint Setup requires its fixed per-user installation directory.';
    if not FixedRoot() or not PlainDirectoryChain(ExpandConstant('{app}'), True) then
      exit;
    Temporary := ExpandConstant('{tmp}');
    ExtractTemporaryFile('{#TransactionExe}');
    ExtractTemporaryFile('buttonpoint-install-inputs.json');
    Helper := Temporary + '\{#TransactionExe}';
    if RecoveryOnly then
    begin
      if Transaction('recover', Helper, '') then
        Result := 'ButtonPoint recovery completed. Run Setup without /RECOVER to install.'
      else
        Result := 'ButtonPoint recovery stopped. See the setup log and ButtonPoint.installing beside the program directory.';
      exit;
    end;
    ExtractTemporaryFile('buttonpoint-program.zip');
    Result := 'ButtonPoint could not verify or stage the installation. See the setup log and ButtonPoint.installing beside the program directory.';
    Options := '';
    if WizardIsTaskSelected('desktopicon') then
      Options := Options + ' --desktop-icon';
    Prepared := Transaction('prepare', Helper, Options);
    if not Prepared then
      exit;
    Result := '';
  finally
    if Result <> '' then
      ReleaseBarriers;
  end;
end;

procedure CurStepChanged(Step: TSetupStep);
var
  Helper, Problem: String;
begin
  if not Prepared then
    exit;
  Helper := ExpandConstant('{tmp}\{#TransactionExe}');
  if (Step = ssInstall) and not Transaction('activate', Helper, '') then
  begin
    TransactionExit := 21;
    RaiseException('ButtonPoint could not activate the staged program. See the setup log.');
  end;
  if Step = ssPostInstall then
  begin
    Committed := InstalledPayloadMatches(False, Problem) and Transaction('finish', Helper, '');
    if not Committed then
    begin
      TransactionExit := 21;
      RaiseException('ButtonPoint could not commit the upgrade. See the setup log.');
    end;
  end;
end;

function GetCustomSetupExitCode(): Integer;
begin
  Result := TransactionExit;
end;

procedure DeinitializeSetup;
begin
  try
    if Prepared and not Committed then
      Transaction('recover', ExpandConstant('{tmp}\{#TransactionExe}'), '');
  finally
    ReleaseBarriers;
  end;
end;

function InitializeUninstall(): Boolean;
var
  Problem: String;
begin
  Result := False;
  if ElevatedAccount() or not FixedRoot() or
     not PlainDirectoryChain(ExpandConstant('{app}'), False) or
     not AcquireBarriers() then
  begin
    SuppressibleMsgBox('ButtonPoint could not verify the registered per-user installation or exclusive access.', mbError, MB_OK, IDOK);
    exit;
  end;
  if not InstalledPayloadMatches(True, Problem) then
  begin
    Log(Problem);
    SuppressibleMsgBox(Problem, mbError, MB_OK, IDOK);
    exit;
  end;
  if not Transaction('check-uninstall', ExpandConstant('{app}\{#TransactionExe}'), '') then
  begin
    SuppressibleMsgBox('ButtonPoint files or their recorded ownership could not be verified.', mbError, MB_OK, IDOK);
    exit;
  end;
  Result := True;
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
begin
  if (Step = usUninstall) and not Transaction('uninstall', ExpandConstant('{app}\{#TransactionExe}'), '') then
    RaiseException('ButtonPoint could not verify its uninstall chain. See the uninstall log.');
end;

procedure DeinitializeUninstall;
begin
  ReleaseBarriers;
end;
