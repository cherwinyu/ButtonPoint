#requires -Version 5.1
[CmdletBinding()]
param(
    [string]$RepoRoot,
    [string]$Python,
    [switch]$Check,
    [switch]$EnableLocal,
    [switch]$DisableLocal,
    [switch]$Recent,
    [switch]$OpenRecordings,
    [switch]$LegacyCycle
)
$ErrorActionPreference = 'Stop'
if (-not $RepoRoot) { $RepoRoot = Join-Path $PSScriptRoot '..\..' }
$modeCount = @(@($Check, $EnableLocal, $DisableLocal, ($Recent -or $OpenRecordings)) | Where-Object { $_ }).Count
if ($modeCount -gt 1) { throw 'Choose one action per invocation.' }
$privateRoot = Join-Path $env:LOCALAPPDATA 'ClickPilot'
$marker = Join-Path $privateRoot 'WeTypeAutoContinuation.enabled'
$disabledMarker = Join-Path $privateRoot 'WeTypeAutoContinuation.disabled'
if ($DisableLocal) {
    [IO.Directory]::CreateDirectory($privateRoot) | Out-Null
    $file = [IO.File]::Open($disabledMarker, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::Write, [IO.FileShare]::Read)
    $file.Dispose()
    if ([IO.File]::Exists($marker)) { [IO.File]::Delete($marker) }
    Write-Output 'Local continuation disabled. Restart ButtonPoint to apply.'
    return
}
$recordings = Join-Path $env:LOCALAPPDATA 'ClickPilot\WeTypeRecovery'
if ($Recent -or $OpenRecordings) {
    if ($Recent) {
        $journal = Join-Path $recordings 'recent.json'
        if (Test-Path -LiteralPath $journal) { Get-Content -Encoding UTF8 -Raw -LiteralPath $journal | ConvertFrom-Json | Format-Table time,result -Wrap }
        else { Write-Output 'No completed continuations recorded yet.' }
    }
    if ($OpenRecordings) {
        [IO.Directory]::CreateDirectory($recordings) | Out-Null
        Invoke-Item -LiteralPath $recordings
    }
    return
}
$rcRoot = Join-Path (Resolve-Path -LiteralPath $RepoRoot).Path 'apps\windows\rc003'
$src = Join-Path $rcRoot 'src'
if (-not $Python) {
    $binary = if ($Check -or $EnableLocal) { 'python.exe' } else { 'pythonw.exe' }
    $Python = Join-Path $rcRoot ".venv\Scripts\$binary"
    if (-not (Test-Path -LiteralPath $Python)) { $Python = Join-Path $RepoRoot ".venv\Scripts\$binary" }
}
$exe = (Resolve-Path -LiteralPath $Python).Path
$start = New-Object System.Diagnostics.ProcessStartInfo
$start.FileName = $exe
$start.WorkingDirectory = $rcRoot
$start.UseShellExecute = $false
$start.CreateNoWindow = $true
$start.EnvironmentVariables['PYTHONPATH'] = $src
$start.EnvironmentVariables['CLICKPILOT_WETYPE_AUTO_CONTINUATION'] = '1'
$start.EnvironmentVariables['CLICKPILOT_WETYPE_CYCLE'] = if ($LegacyCycle) { '1' } else { '0' }
if ($Check -or $EnableLocal) {
    $start.Arguments = '-c "from motedeck.app import RC003App; from motedeck.wetype_continuation.continuation import Continuation; from motedeck.wetype_continuation import cycle_windows; cycle_windows.ensure_probe_executable(); assert cycle_windows.probe_responds()"'
    $child = [Diagnostics.Process]::Start($start)
    try {
        $child.WaitForExit()
        if ($child.ExitCode -ne 0) { throw "Built-in WeType runtime check failed ($($child.ExitCode))." }
        Write-Output 'Built-in continuation and microphone probe verified. No bridge was started.'
        if ($EnableLocal) {
            [IO.Directory]::CreateDirectory($privateRoot) | Out-Null
            $file = [IO.File]::Open($marker, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::Write, [IO.FileShare]::Read)
            $file.Dispose()
            if ([IO.File]::Exists($disabledMarker)) { [IO.File]::Delete($disabledMarker) }
            Write-Output 'Local opt-in enabled for the normal ButtonPoint launcher. Restart ButtonPoint to apply.'
        }
    } finally { $child.Dispose() }
} else {
    $start.Arguments = '-m motedeck'
    $child = [Diagnostics.Process]::Start($start)
    $child.Dispose()
}
