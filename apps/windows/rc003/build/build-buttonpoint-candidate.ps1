#requires -Version 5.1
<#
.SYNOPSIS
    Verifies the ButtonPoint public source and optionally builds an unsigned
    Windows runtime directory in a new local candidate cache.
.DESCRIPTION
    Requires an exact clean commit, a prepared Python 3.12 x64 environment,
    and the repository-pinned Frida Gadget. No downloads or setup actions
    take place here. Passing -Build explicitly runs both full test suites
    and creates a local unsigned runtime with a source/contents receipt.
#>
param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[a-f0-9]{40}$')]
    [string]$SourceCommit,
    [Parameter(Mandatory = $true)]
    [string]$PythonExecutable,
    [switch]$Build
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$RC003Root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$RepoRoot = (Resolve-Path -LiteralPath (Join-Path $RC003Root '..\..\..')).Path
$RootMarker = '.clickpilot-public-source'
$PublicMarker = '.buttonpoint-public-source'
$MarkerPath = Join-Path $RepoRoot $PublicMarker

function Assert-ExitCode([string]$Step) {
    if ($LASTEXITCODE -ne 0) { throw "$Step failed (exit $LASTEXITCODE)." }
}

function Assert-ExactSource {
    $head = git -C $RepoRoot rev-parse HEAD
    Assert-ExitCode 'git rev-parse'
    if ($head -cne $SourceCommit) { throw 'The checkout must match -SourceCommit.' }
    $rootCommits = @(git -C $RepoRoot rev-list --max-parents=0 HEAD)
    Assert-ExitCode 'git rev-list'
    if ($rootCommits.Count -ne 1) { throw 'The public source must have a single, independent root.' }
    $rootMarkerValue = git -C $RepoRoot show ("{0}:{1}" -f $rootCommits[0], $RootMarker)
    Assert-ExitCode 'read public root marker'
    if ($rootMarkerValue -cne 'clickpilot-public-source-v1') { throw 'The public root source marker is invalid.' }
    $status = @(git -C $RepoRoot status --porcelain=v1 --untracked-files=all)
    Assert-ExitCode 'git status'
    if ($status.Count -ne 0) { throw 'Candidate source must be clean.' }
}

function Invoke-LoggedPython([string]$Name, [string[]]$Arguments, [switch]$StrictLog) {
    $path = Join-Path $run.FullName "$Name.log"
    $previousPolicy = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        & $python @Arguments 2>&1 | ForEach-Object { [string]$_ } | Out-File -LiteralPath $path -Encoding utf8
        $result = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previousPolicy
    }
    if ($result -ne 0) { throw "$Name failed (exit $result). See $path." }
    if ($StrictLog -and (Select-String -LiteralPath $path -SimpleMatch -Quiet -Pattern @(
        'ResourceWarning:', 'unclosed event loop', 'unclosed <socket.socket', 'QObject::killTimer', 'QObject::~QObject'
    ))) { throw "$Name reported a resource leak. See $path." }
}

if (-not (Test-Path -LiteralPath $MarkerPath -PathType Leaf) -or
    (Get-Content -LiteralPath $MarkerPath -Raw).Trim() -cne 'buttonpoint-public-source-v1') {
    throw 'ButtonPoint candidates require the independent public source tree.'
}
Assert-ExactSource
if ($env:RC003_BUILD_SOURCE_ROOT -or $env:RC003_BUILD_LEGACY_COMPARISON) {
    throw 'Candidate source overrides are unavailable.'
}
$python = (Get-Command $PythonExecutable -CommandType Application).Source
& $python -c 'import sys; sys.exit(not (sys.version_info[:2] == (3, 12) and sys.maxsize > 2**32))'
Assert-ExitCode 'Python 3.12 x64 check'
& $python (Join-Path $RepoRoot 'tools/check_public_source.py')
Assert-ExitCode 'public source distribution evidence'
if (-not $Build) {
    Write-Host "ButtonPoint source preflight passed for $SourceCommit."
    return
}

# The optional legacy binaries have separate distribution and provenance gates.
$optionalInputs = Join-Path $PSScriptRoot 'third_party'
if ((Test-Path -LiteralPath $optionalInputs) -and @(Get-ChildItem -LiteralPath $optionalInputs -Force).Count -gt 0) {
    throw 'This candidate entry requires an empty optional driver staging directory.'
}

$cacheRoot = Join-Path $RC003Root '.build'
$cache = New-Item -ItemType Directory -Path $cacheRoot -Force
if ($cache.Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'The build cache cannot be a junction or symbolic link.'
}
$run = New-Item -ItemType Directory -Path (Join-Path $cacheRoot ("buttonpoint-candidate-" + [guid]::NewGuid().ToString('N')))
$stage = Join-Path $run.FullName 'native-stage'
$stageSrc = Join-Path $stage 'src'
$dist = Join-Path $run.FullName 'dist'
$runtime = Join-Path $dist 'RemoteMicRC003'
. (Join-Path $PSScriptRoot 'build-provenance.ps1')

$envBefore = @{}
foreach ($name in @('PYTHONPATH', 'PYTHONUTF8', 'LOCALAPPDATA', 'RC003_BUILD_SOURCE_ROOT',
                        'RC003_DISABLE_LIVE_INPUT', 'RC003_ALLOW_LIVE_INPUT_TESTS', 'QT_QPA_PLATFORM')) {
    $envBefore[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}
$buildGate = Enter-RC003BuildGate -RC003Root $RC003Root
Push-Location -LiteralPath $RC003Root
try {
    $env:PYTHONPATH = Join-Path $RC003Root 'src'
    $env:PYTHONUTF8 = '1'
    $env:LOCALAPPDATA = (New-Item -ItemType Directory -Path (Join-Path $run.FullName 'appdata')).FullName
    $env:QT_QPA_PLATFORM = 'offscreen'
    $env:RC003_DISABLE_LIVE_INPUT = '1'
    $env:RC003_ALLOW_LIVE_INPUT_TESTS = '0'
    Invoke-LoggedPython 'licenses' @('build/check-third-party-notices.py')
    Invoke-LoggedPython 'source-readiness' @('build/check-release-readiness.py', '--source-candidate')
    Invoke-LoggedPython 'helper-generation' @('build/check-helper-generation.py')
    Invoke-LoggedPython 'source-import' @('-c', 'import pathlib, sys, motedeck; p = pathlib.Path(motedeck.__file__).resolve(); print(sys.executable, p); assert p.is_relative_to(pathlib.Path.cwd() / "src")')
    Invoke-LoggedPython 'source-syntax' @('-m', 'compileall', '-q', 'src', 'tests')
    Invoke-LoggedPython 'source-tests' @('-u', '-W', 'error::ResourceWarning', '-m', 'unittest',
        'discover', '-s', 'tests', '-t', '.', '-p', 'test_*.py', '-v') -StrictLog
    Invoke-LoggedPython 'native-build' @('build/prepare-cython-core.py', '--stage', $stage,
        '--work', (Join-Path $run.FullName 'native-work'))
    Invoke-LoggedPython 'native-tests' @('-u', '-W', 'error::ResourceWarning',
        'build/check_native.py', '--stage', $stage, '--tests') -StrictLog
    $env:PYTHONPATH = $stageSrc
    Invoke-LoggedPython 'native-helper' @((Join-Path $stageSrc 'hid_helper_launcher.py'), '--self-check')
    $env:RC003_BUILD_SOURCE_ROOT = $stageSrc
    Invoke-LoggedPython 'freeze' @('-m', 'PyInstaller', 'build/RemoteMicRC003.spec', '--distpath', $dist,
        '--workpath', (Join-Path $run.FullName 'pyinstaller-work'))
    Invoke-LoggedPython 'frozen-stage' @('build/check_native.py', '--stage', $stage, '--artifact', $runtime)
    Assert-RC003ExecutableMetadata -RC003Root $RC003Root -BuildRoot $runtime -PythonExecutable $python
    $paths = Get-RC003BuildProductPaths -RC003Root $RC003Root -BuildRoot $runtime -PythonExecutable $python
    foreach ($check in @(
        @{ Path = $paths.HidHelper; Argument = '--self-check' },
        @{ Path = $paths.MainExecutable; Argument = '--dry-run' },
        @{ Path = $paths.MainExecutable; Argument = '--qt-runtime-check' }
    )) {
        $name = $check.Argument.TrimStart('-')
        $stdout = Join-Path $run.FullName "frozen-$name.stdout.log"
        $stderr = Join-Path $run.FullName "frozen-$name.stderr.log"
        $process = Start-Process -FilePath $check.Path -ArgumentList $check.Argument -WorkingDirectory $runtime `
            -Wait -PassThru -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr
        if ($process.ExitCode -ne 0) {
            throw "Frozen smoke check $($check.Argument) failed (exit $($process.ExitCode)). See $stdout and $stderr."
        }
        if (Select-String -LiteralPath @($stdout, $stderr) -SimpleMatch -Quiet -Pattern @(
            'ResourceWarning:', 'unclosed event loop', 'unclosed <socket.socket', 'QObject::killTimer', 'QObject::~QObject'
        )) { throw "Frozen smoke check $($check.Argument) reported a resource leak. See $stdout and $stderr." }
    }
    Assert-ExactSource
    $artifact = Get-RC003ArtifactState -BuildRoot $runtime -ProvenanceFile $paths.ProvenanceFile
    $tree = git -C $RepoRoot rev-parse 'HEAD^{tree}'
    Assert-ExitCode 'git rev-parse tree'
    $receipt = [ordered]@{
        source_commit = $SourceCommit
        source_tree = $tree
        distribution_evidence_sha256 = (Get-FileHash -LiteralPath (Join-Path $RepoRoot '.buttonpoint-public-distribution.json') -Algorithm SHA256).Hash
        version = $paths.Presentation.version
        signing = 'unsigned'
        format = 'windows-runtime-directory'
        fingerprint_sha256 = $artifact.FingerprintSha256
        file_count = $artifact.FileCount
        main_exe_sha256 = (Get-FileHash -LiteralPath $paths.MainExecutable -Algorithm SHA256).Hash
        hid_helper_sha256 = (Get-FileHash -LiteralPath $paths.HidHelper -Algorithm SHA256).Hash
    } | ConvertTo-Json
    [IO.File]::WriteAllText((Join-Path $run.FullName 'buttonpoint-candidate.json'), "$receipt`n",
        [Text.UTF8Encoding]::new($false))
    Write-Host "Unsigned ButtonPoint runtime: $runtime"
    Write-Host "Verification logs and receipt: $($run.FullName)"
} finally {
    Pop-Location
    foreach ($name in $envBefore.Keys) {
        [Environment]::SetEnvironmentVariable($name, $envBefore[$name], 'Process')
    }
    Exit-RC003BuildGate -Mutex $buildGate
}
