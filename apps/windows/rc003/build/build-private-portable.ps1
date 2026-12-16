#requires -Version 5.1
param([string]$PythonExecutable)

$ErrorActionPreference = 'Stop'
$RC003Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$RepoRoot = (Resolve-Path (Join-Path $RC003Root '..\..\..')).Path
if (-not $PythonExecutable) {
    $PythonExecutable = Join-Path $RC003Root '.venv\Scripts\python.exe'
}
$python = (Get-Command $PythonExecutable -CommandType Application).Source
& $python -c 'import sys; sys.exit(not (sys.version_info[:2] == (3, 12) and sys.maxsize > 2**32))'
if ($LASTEXITCODE -ne 0) {
    throw 'The private portable build requires 64-bit Python 3.12 with requirements-dev.txt installed.'
}
if ($env:RC003_BUILD_SOURCE_ROOT -or $env:RC003_BUILD_LEGACY_COMPARISON) {
    throw 'The private portable build uses the current checkout as its source.'
}

$cacheRoot = Join-Path $RepoRoot '.build'
$cache = New-Item -ItemType Directory -Path $cacheRoot -Force
if ($cache.Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'The private portable build cache cannot be a junction or symbolic link.'
}
$run = New-Item -ItemType Directory -Path (Join-Path $cacheRoot ("private-portable-" + [guid]::NewGuid().ToString('N')))
$dist = Join-Path $run.FullName 'dist'
$work = Join-Path $run.FullName 'work'
. (Join-Path $PSScriptRoot 'build-provenance.ps1')

Push-Location -LiteralPath $RC003Root
try {
    & (Join-Path $PSScriptRoot 'fetch-frida-gadget.ps1')
    & $python -m PyInstaller (Join-Path $PSScriptRoot 'RemoteMicRC003.spec') --distpath $dist --workpath $work
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed with exit code $LASTEXITCODE."
    }
} finally {
    Pop-Location
}

$product = Join-Path $dist 'RemoteMicRC003'
$paths = Get-RC003BuildProductPaths -RC003Root $RC003Root -BuildRoot $product -PythonExecutable $python
Assert-RC003ExecutableMetadata -RC003Root $RC003Root -BuildRoot $product -PythonExecutable $python
foreach ($check in @('--dry-run', '--qt-runtime-check')) {
    $process = Start-Process -FilePath $paths.MainExecutable -ArgumentList $check `
        -WorkingDirectory $product -Wait -PassThru -WindowStyle Hidden
    if ($process.ExitCode -ne 0) {
        throw "Frozen ButtonPoint check $check failed with exit code $($process.ExitCode)."
    }
}

$zip = Join-Path $run.FullName ("ButtonPoint-" + $paths.Presentation.version + "-local-test.zip")
Compress-Archive -LiteralPath $product -DestinationPath $zip -CompressionLevel Optimal
Write-Host "Local test ZIP: $zip"
Write-Host "ZIP SHA-256: $((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash)"
