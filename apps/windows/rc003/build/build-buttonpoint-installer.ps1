#requires -Version 5.1
<#
.SYNOPSIS
    Checks a verified ButtonPoint Windows runtime candidate for installer use.
.DESCRIPTION
    By default this is a read-only check. -Build compiles the independently
    named unsigned ButtonPoint setup, using the explicitly provided ISCC.exe.
    This entry point never runs the installer.
#>
param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[a-f0-9]{40}$')]
    [string]$SourceCommit,
    [Parameter(Mandatory = $true)]
    [string]$PythonExecutable,
    [Parameter(Mandatory = $true)]
    [string]$CandidateDirectory,
    [string]$CompilerPath,
    [string]$LegacyCatalogue,
    [switch]$Build
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$RC003Root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$RepoRoot = (Resolve-Path -LiteralPath (Join-Path $RC003Root '..\..\..')).Path
$cache = Join-Path $RC003Root '.build'
$sourceCheck = Join-Path $PSScriptRoot 'build-buttonpoint-candidate.ps1'

function Assert-DirectPath([string]$Path) {
    $entry = Get-Item -LiteralPath $Path -Force
    while ($null -ne $entry) {
        if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Candidate inputs cannot follow symbolic links or junctions.'
        }
        if ($entry -is [System.IO.DirectoryInfo]) {
            $entry = $entry.Parent
        } else {
            $entry = $entry.Directory
        }
    }
}

function Assert-PlainTree([string]$Root) {
    $pending = [System.Collections.Generic.Stack[string]]::new()
    $pending.Push($Root)
    while ($pending.Count -gt 0) {
        foreach ($entry in Get-ChildItem -LiteralPath ($pending.Pop()) -Force) {
            if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw 'The candidate runtime contains a symbolic link or junction.'
            }
            if ($entry.PSIsContainer) {
                $pending.Push($entry.FullName)
            }
        }
    }
}

& $sourceCheck -SourceCommit $SourceCommit -PythonExecutable $PythonExecutable
. (Join-Path $PSScriptRoot 'build-provenance.ps1')

$candidate = Get-Item -LiteralPath $CandidateDirectory -Force
if (-not $candidate.PSIsContainer -or $candidate.Parent.FullName -ine $cache -or
    $candidate.Name -notmatch '^buttonpoint-candidate-[0-9a-f]{32}$') {
    throw 'Select an exact ButtonPoint candidate build directory in this checkout.'
}
Assert-DirectPath $candidate.FullName
$receiptPath = Join-Path $candidate.FullName 'buttonpoint-candidate.json'
$runtime = Join-Path $candidate.FullName 'dist\RemoteMicRC003'
Assert-DirectPath $receiptPath
Assert-DirectPath $runtime
Assert-PlainTree $runtime
$receiptFileHash = (Get-FileHash -LiteralPath $receiptPath -Algorithm SHA256).Hash
$receipt = Get-Content -LiteralPath $receiptPath -Raw -Encoding UTF8 | ConvertFrom-Json
$tree = git -C $RepoRoot rev-parse 'HEAD^{tree}'
if ($LASTEXITCODE -ne 0 -or $receipt.source_commit -cne $SourceCommit -or $receipt.source_tree -cne $tree -or
    $receipt.format -cne 'windows-runtime-directory' -or $receipt.signing -cne 'unsigned') {
    throw 'The candidate receipt does not match this source and unsigned runtime format.'
}
$paths = Get-RC003BuildProductPaths -RC003Root $RC003Root -BuildRoot $runtime -PythonExecutable $PythonExecutable
$version = [string]$paths.Presentation.version
if ($receipt.version -cne $version -or $version -notmatch '^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$') {
    throw 'The candidate receipt does not match the current application version.'
}

function Assert-CandidateContent {
    Assert-DirectPath $runtime
    Assert-DirectPath $receiptPath
    Assert-PlainTree $runtime
    $artifact = Get-RC003ArtifactState -BuildRoot $runtime -ProvenanceFile $paths.ProvenanceFile
    if ((Test-Path -LiteralPath $paths.ProvenanceFile) -or
        (Test-Path -LiteralPath (Join-Path $runtime 'buttonpoint-candidate.json')) -or
        (Test-Path -LiteralPath (Join-Path $runtime 'buttonpoint-runtime-files.txt')) -or
        (Test-Path -LiteralPath (Join-Path $runtime 'buttonpoint-runtime-sha256.txt')) -or
        $artifact.FingerprintSha256 -ine $receipt.fingerprint_sha256 -or
        $artifact.FileCount -ne $receipt.file_count -or
        (Get-FileHash -LiteralPath $paths.MainExecutable -Algorithm SHA256).Hash -ine $receipt.main_exe_sha256 -or
        (Get-FileHash -LiteralPath $paths.HidHelper -Algorithm SHA256).Hash -ine $receipt.hid_helper_sha256 -or
        (Get-FileHash -LiteralPath $receiptPath -Algorithm SHA256).Hash -ine $receiptFileHash) {
        throw 'The runtime or source receipt changed after candidate verification.'
    }
}

Assert-CandidateContent
Assert-RC003ExecutableMetadata -RC003Root $RC003Root -BuildRoot $runtime -PythonExecutable $PythonExecutable
if (-not $Build) {
    Write-Host "Verified ButtonPoint Windows installer inputs for $SourceCommit."
    return
}

if (-not $CompilerPath) { throw 'Pass the absolute path to Inno Setup ISCC.exe with -Build.' }
$compiler = Get-Item -LiteralPath $CompilerPath -Force
if ($compiler.PSIsContainer -or $compiler.Name -ine 'ISCC.exe') { throw 'Expected Inno Setup ISCC.exe.' }
$setup = Join-Path $RC003Root 'installer\ButtonPointSetup.iss'
$installerDir = Join-Path $candidate.FullName 'installer'
if (Test-Path -LiteralPath $installerDir) {
    throw 'This candidate already has an installer output directory.'
}
$inventoryPath = Join-Path $installerDir 'buttonpoint-runtime-files.txt'
$contentPath = Join-Path $installerDir 'buttonpoint-runtime-sha256.txt'
$definitions = @(
    "/DCandidateDir=$runtime"
    "/DCandidateReceipt=$receiptPath"
    "/DCandidateReceiptSHA256=$receiptFileHash"
    "/DCandidateInventory=$inventoryPath"
    "/DCandidateContent=$contentPath"
    "/DCandidateVersion=$version"
    "/DCandidateExe=$($paths.Presentation.main_executable_name)"
    "/DCandidateExeSHA256=$($receipt.main_exe_sha256)"
    "/DCandidateHelperSHA256=$($receipt.hid_helper_sha256)"
    "/DCandidateOutput=$installerDir"
)
if ($definitions -match '[{}"\x00-\x1f]') {
    throw 'Source or candidate path contains unsupported Inno Setup characters.'
}
$runtimePaths = @(
    Get-ChildItem -LiteralPath $runtime -File -Force -Recurse | ForEach-Object {
        (Get-RC003NormalizedRelativePath -BasePath $runtime -FilePath $_.FullName).Replace('/', '\')
    }
)
if ($runtimePaths.Count -ne $receipt.file_count -or $runtimePaths -match '[\x00-\x1f]') {
    throw 'The runtime file inventory could not be reproduced.'
}
[System.Array]::Sort($runtimePaths, [System.StringComparer]::Ordinal)
$runtimeHashes = foreach ($relative in $runtimePaths) {
    (Get-RC003FileState -Path (Join-Path $runtime $relative)).Sha256
}
New-Item -ItemType Directory -Path $installerDir | Out-Null
[IO.File]::WriteAllLines($inventoryPath, [string[]]$runtimePaths, [Text.UTF8Encoding]::new($false))
[IO.File]::WriteAllLines($contentPath, [string[]]$runtimeHashes, [Text.UTF8Encoding]::new($false))
$inventoryHash = (Get-FileHash -LiteralPath $inventoryPath -Algorithm SHA256).Hash
$contentHash = (Get-FileHash -LiteralPath $contentPath -Algorithm SHA256).Hash
$transactionScript = Join-Path $RC003Root 'installer\install_transaction.py'
$helperWork = Join-Path $installerDir 'maintenance-build'
& $PythonExecutable -m PyInstaller --onefile --name ButtonPointMaintenance --distpath $installerDir `
    --workpath $helperWork --specpath $helperWork $transactionScript
if ($LASTEXITCODE -ne 0) { throw "ButtonPoint maintenance helper freeze failed (exit $LASTEXITCODE)." }
$prepareArguments = @($runtime, $receiptPath, $installerDir)
if ($LegacyCatalogue) {
    Assert-DirectPath $LegacyCatalogue
    $prepareArguments += @('--legacy-catalogue', (Resolve-Path -LiteralPath $LegacyCatalogue).Path)
}
& $PythonExecutable (Join-Path $PSScriptRoot 'prepare-buttonpoint-install.py') @prepareArguments
if ($LASTEXITCODE -ne 0) { throw "ButtonPoint transaction payload preparation failed (exit $LASTEXITCODE)." }
$inputHash = (Get-FileHash -LiteralPath (Join-Path $installerDir 'buttonpoint-install-inputs.json') -Algorithm SHA256).Hash
$maintenanceHash = (Get-FileHash -LiteralPath (Join-Path $installerDir 'ButtonPointMaintenance.exe') -Algorithm SHA256).Hash
$transactionDefinitions = @(
    "/DTransactionInputs=$installerDir"
    "/DTransactionInputsSHA256=$inputHash"
    "/DTransactionHelperSHA256=$maintenanceHash"
    "/DTransactionUninstall=$(Join-Path $installerDir 'buttonpoint-uninstall.iss')"
)
& $compiler.FullName @definitions @transactionDefinitions "/DCandidateInventorySHA256=$inventoryHash" "/DCandidateContentSHA256=$contentHash" $setup
if ($LASTEXITCODE -ne 0) { throw "ButtonPoint Setup compilation failed (exit $LASTEXITCODE)." }

Assert-CandidateContent
if ((Get-FileHash -LiteralPath $inventoryPath -Algorithm SHA256).Hash -ine $inventoryHash -or
    (Get-FileHash -LiteralPath $contentPath -Algorithm SHA256).Hash -ine $contentHash) {
    throw 'The runtime inventory changed during installer compilation.'
}
& $sourceCheck -SourceCommit $SourceCommit -PythonExecutable $PythonExecutable
$installer = Get-Item -LiteralPath (Join-Path $installerDir "ButtonPointSetup-$version-unsigned.exe")
if ((Get-AuthenticodeSignature -LiteralPath $installer.FullName).Status -ne 'NotSigned') {
    throw 'The development installer must be unsigned.'
}
$installerReceipt = [ordered]@{
    source_commit = $SourceCommit
    source_tree = $tree
    version = $version
    signing = 'unsigned'
    runtime_receipt_sha256 = $receiptFileHash
    runtime_inventory_sha256 = $inventoryHash
    runtime_content_sha256 = $contentHash
    transaction_inputs_sha256 = $inputHash
    maintenance_exe_sha256 = $maintenanceHash
    installer = $installer.Name
    sha256 = (Get-FileHash -LiteralPath $installer.FullName -Algorithm SHA256).Hash
} | ConvertTo-Json
[IO.File]::WriteAllText((Join-Path $installerDir 'buttonpoint-installer.json'), $installerReceipt + [Environment]::NewLine,
    [Text.UTF8Encoding]::new($false))
Write-Host "Unsigned ButtonPoint setup: $($installer.FullName)"
