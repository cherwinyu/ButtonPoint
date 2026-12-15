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
#ifndef TransactionInputs
  #error Verified ClickPilot transaction inputs are required
#endif
#ifndef TransactionInputsSHA256
  #error The ClickPilot transaction input hash is required
#endif
#ifndef TransactionHelperSHA256
  #error The ClickPilot transaction helper hash is required
#endif
#ifndef TransactionUninstall
  #error The exact uninstall paths are required
#endif

#define ProductGuid "01A26418-849E-71D0-A513-432B20153177"
#define EscapedAppId "{{" + ProductGuid + "}"
#define RuntimeHelper "app\RemoteMicRC003HidHelper.exe"
#define RuntimeReceipt "clickpilot-candidate.json"
#define RuntimeInventory "clickpilot-runtime-files.txt"
#define RuntimeContent "clickpilot-runtime-sha256.txt"
#define ProductRoot "{localappdata}\Programs\ClickPilot"
#define TransactionExe "ClickPilotMaintenance.exe"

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
UninstallLogMode=new
CreateUninstallRegKey=no

[Files]
Source: "{#TransactionInputs}\{#TransactionExe}"; Flags: dontcopy
Source: "{#TransactionInputs}\clickpilot-install-inputs.json"; Flags: dontcopy
Source: "{#TransactionInputs}\clickpilot-program.zip"; Flags: dontcopy

[Tasks]
Name: "desktopicon"; Description: "Create a ClickPilot desktop shortcut"; Flags: unchecked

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

function PlainFile(Path: String): Boolean;
var
  Attributes: LongWord;
begin
  Attributes := EntryAttributes(Path);
  Result := (Attributes <> InvalidAttributes) and
            ((Attributes and (DirectoryAttribute or ReparseAttribute)) = 0) and
            PlainDirectoryChain(ExtractFileDir(Path), False);
end;

function InstalledRuntimeMatches(Root: String): Boolean;
var
  InventoryPath, ContentPath, Entry: String;
  Paths, Digests: TArrayOfString;
  Index: Integer;
begin
  Result := False;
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
       (Pos('\..\', '\' + Entry + '\') <> 0) or not PlainFile(Root + Entry) then
      exit;
    if CompareText(GetSHA256OfFile(Root + Entry), Digests[Index]) <> 0 then
      exit;
  end;
  Result := True;
end;

function FixedRoot(): Boolean;
begin
  Result := CompareText(
    RemoveBackslashUnlessRoot(ExpandFileName(ExpandConstant('{app}'))),
    RemoveBackslashUnlessRoot(ExpandFileName(ExpandConstant('{#ProductRoot}')))) = 0;
end;

function InstalledPayloadMatches(): Boolean;
var
  Root: String;
begin
  Result := False;
  Root := ExpandConstant('{app}\');
  try
    Result := InstalledRuntimeMatches(Root) and PlainFile(Root + '{#RuntimeReceipt}') and
              (CompareText(GetSHA256OfFile(Root + '{#CandidateExe}'), '{#CandidateExeSHA256}') = 0) and
              (CompareText(GetSHA256OfFile(Root + '{#RuntimeHelper}'), '{#CandidateHelperSHA256}') = 0) and
              (CompareText(GetSHA256OfFile(Root + '{#RuntimeReceipt}'), '{#CandidateReceiptSHA256}') = 0);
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
    Inputs := ExpandConstant('{tmp}\clickpilot-install-inputs.json');
    if not PlainFile(Inputs) or (CompareText(GetSHA256OfFile(Inputs), '{#TransactionInputsSHA256}') <> 0) then
      exit;
    Options := '--inputs "' + ExtractFileDir(Inputs) + '" ' + Options;
  end;
  Parameters := Action + ' "' + ExpandConstant('{#ProductRoot}') +
    '" "' + ExpandConstant('{userprograms}\ClickPilot') +
    '" "' + ExpandConstant('{userdesktop}') + '" "{#CandidateVersion}" "{#CandidateExe}" ' + Options;
  ExitCode := -1;
  Result := PlainFile(Helper) and
    (CompareText(GetSHA256OfFile(Helper), '{#TransactionHelperSHA256}') = 0) and
    ExecAndLogOutput(Helper, Parameters, ExtractFileDir(Helper), SW_HIDE,
      ewWaitUntilTerminated, ExitCode, nil) and (ExitCode = 0);
  Log(Format('ClickPilot transaction %s result: %d', [Action, ExitCode]));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Options, Temporary, Helper: String;
begin
  Result := 'Close ClickPilot and retry. Setup cannot verify exclusive access.';
  if not AcquireBarriers() then
    exit;
  try
    Result := 'ClickPilot Setup requires its fixed per-user installation directory.';
    if not FixedRoot() or not PlainDirectoryChain(ExpandConstant('{app}'), True) then
      exit;
    Temporary := ExpandConstant('{tmp}');
    ExtractTemporaryFile('{#TransactionExe}');
    ExtractTemporaryFile('clickpilot-install-inputs.json');
    Helper := Temporary + '\{#TransactionExe}';
    if RecoveryOnly then
    begin
      if Transaction('recover', Helper, '') then
        Result := 'ClickPilot recovery completed. Run Setup without /RECOVER to install.'
      else
        Result := 'ClickPilot recovery stopped. See the setup log and ClickPilot.installing beside the program directory.';
      exit;
    end;
    ExtractTemporaryFile('clickpilot-program.zip');
    Result := 'ClickPilot could not verify or stage the installation. See the setup log and ClickPilot.installing beside the program directory.';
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
  Helper: String;
begin
  if not Prepared then
    exit;
  Helper := ExpandConstant('{tmp}\{#TransactionExe}');
  if (Step = ssInstall) and not Transaction('activate', Helper, '') then
  begin
    TransactionExit := 21;
    RaiseException('ClickPilot could not activate the staged program. See the setup log.');
  end;
  if Step = ssPostInstall then
  begin
    Committed := InstalledPayloadMatches() and Transaction('finish', Helper, '');
    if not Committed then
    begin
      TransactionExit := 21;
      RaiseException('ClickPilot could not commit the upgrade. See the setup log.');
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
begin
  Result := False;
  if ElevatedAccount() or not FixedRoot() or
     not PlainDirectoryChain(ExpandConstant('{app}'), False) or
     not AcquireBarriers() then
  begin
    SuppressibleMsgBox('ClickPilot could not verify the registered per-user installation or exclusive access.', mbError, MB_OK, IDOK);
    exit;
  end;
  if not InstalledPayloadMatches() or not Transaction('check-uninstall',
      ExpandConstant('{app}\{#TransactionExe}'), '') then
  begin
    SuppressibleMsgBox('ClickPilot files or their recorded ownership could not be verified.', mbError, MB_OK, IDOK);
    exit;
  end;
  Result := True;
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
begin
  if (Step = usUninstall) and not Transaction('uninstall', ExpandConstant('{app}\{#TransactionExe}'), '') then
    RaiseException('ClickPilot could not verify its uninstall chain. See the uninstall log.');
end;

procedure DeinitializeUninstall;
begin
  ReleaseBarriers;
end;
