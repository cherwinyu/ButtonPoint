#requires -Version 5.1
<#
.SYNOPSIS
    Create a ButtonPoint settings shortcut for this checkout and current user.
#>
[CmdletBinding(DefaultParameterSetName = "Desktop")]
param(
    [Parameter(Mandatory, ParameterSetName = "Custom")]
    [ValidateNotNullOrEmpty()][string]$ShortcutPath,
    [Parameter(Mandatory, ParameterSetName = "Menu")]
    [switch]$StartMenu
)

$ErrorActionPreference = "Stop"
$ProductName = "ButtonPoint"
$RC003Root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$Pythonw = Join-Path $RC003Root ".venv\Scripts\pythonw.exe"
$Launcher = Join-Path $RC003Root "src\launcher.py"
$AppIcon = Join-Path $RC003Root "src\motedeck\assets\icons\remote-mic.ico"
foreach ($Required in @($Pythonw, $Launcher, $AppIcon)) {
    if (-not (Test-Path -LiteralPath $Required -PathType Leaf)) {
        throw "Missing ButtonPoint source dependency: $Required"
    }
}

if ($PSCmdlet.ParameterSetName -ne "Custom") {
    $Folder = if ($StartMenu) {
        [Environment]::GetFolderPath("Programs")
    } else {
        [Environment]::GetFolderPath("DesktopDirectory")
    }
    if (-not $Folder) { throw "Windows did not return the current user's shortcut folder." }
    $ShortcutPath = Join-Path $Folder "$ProductName.lnk"
}
$ShortcutPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ShortcutPath)
if ([IO.Path]::GetExtension($ShortcutPath) -ine ".lnk") { throw "Expected a .lnk path." }

$Shell = New-Object -ComObject WScript.Shell
$Arguments = '"' + $Launcher + '" --settings --remote-mic-dev-session'
function Test-ButtonPointLink($Link) {
    return ($Link.TargetPath -ieq $Pythonw -and $Link.Arguments -ceq $Arguments -and
        $Link.WorkingDirectory -ieq $RC003Root)
}

$Existing = Get-Item -LiteralPath $ShortcutPath -Force -ErrorAction SilentlyContinue
if ($Existing -and ($Existing.PSIsContainer -or ($Existing.Attributes -band [IO.FileAttributes]::ReparsePoint))) {
    throw "Refusing to replace a directory or redirected shortcut."
}
$Shortcut = $Shell.CreateShortcut($ShortcutPath)
if ($Existing -and -not (Test-ButtonPointLink $Shortcut)) {
    throw "This shortcut belongs to another target. Choose a different -ShortcutPath."
}
$Shortcut.TargetPath = $Pythonw
$Shortcut.Arguments = $Arguments
$Shortcut.WorkingDirectory = $RC003Root
$Shortcut.Description = "Open ButtonPoint settings"
$Shortcut.IconLocation = "$AppIcon,0"
$Shortcut.Save()
$Saved = $Shell.CreateShortcut($ShortcutPath)
if (-not (Test-ButtonPointLink $Saved) -or ($Saved.IconLocation -replace ',\s*0$', '') -ine $AppIcon) {
    throw "Windows did not persist the expected ButtonPoint shortcut."
}

# Retire only the exact historical desktop link generated for this checkout.
if ($PSCmdlet.ParameterSetName -eq "Desktop") {
    $DevLabel = -join @([char]0x5F00, [char]0x53D1, [char]0x7248)
    $LegacyShortcutPath = Join-Path $Folder ("Remote Mic " + $DevLabel + ".lnk")
    if (Test-Path -LiteralPath $LegacyShortcutPath -PathType Leaf) {
        try {
            $LegacyShortcut = $Shell.CreateShortcut($LegacyShortcutPath)
            $RunScript = Join-Path $PSScriptRoot "run-dev.ps1"
            $LegacyHost = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
            $ShortcutArguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $RunScript + '"'
            $LegacyMatchesThisCheckout = (
                $LegacyShortcut.TargetPath -ieq $LegacyHost -and
                $LegacyShortcut.WorkingDirectory -ieq $RC003Root -and
                $LegacyShortcut.Arguments -eq $ShortcutArguments
            )
            if ($LegacyMatchesThisCheckout) {
                Remove-Item -LiteralPath $LegacyShortcutPath -ErrorAction Stop
            }
        } catch {
            Write-Warning "Could not retire the previous development shortcut."
        }
    }
}
Write-Output $ShortcutPath
