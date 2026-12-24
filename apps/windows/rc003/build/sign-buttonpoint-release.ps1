#requires -Version 5.1
<#
.SYNOPSIS
    Signs copies of a verified unsigned ButtonPoint Windows installer and runtime executables.
.DESCRIPTION
    The development build entries deliberately produce unsigned artifacts and keep
    checking that they stay unsigned. This separate, explicit step copies those
    artifacts, signs only the copies with Authenticode, verifies each signature,
    and writes a signing receipt next to the signed copies.

    Signing material is never stored in the repository. Use either a certificate
    already installed in the Windows certificate store (for example a hardware
    token or HSM visible as a store certificate), selected by SHA-1 thumbprint, or
    a PFX file outside the repository whose password is read from an environment
    variable. Nothing is signed unless -Sign is passed.
.EXAMPLE
    .\apps\windows\rc003\build\sign-buttonpoint-release.ps1 -InstallerPath <...\ButtonPointSetup-0.8.106-unsigned.exe> -CertificateThumbprint <sha1> -Sign
.EXAMPLE
    .\apps\windows\rc003\build\sign-buttonpoint-release.ps1 -InstallerPath <...> -PfxPath D:\secure\buttonpoint.pfx -PfxPasswordEnvironment BUTTONPOINT_WINDOWS_PFX_PASSWORD -Sign
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$InstallerPath,
    [string[]]$AdditionalFiles = @(),
    [string]$OutputDirectory,
    [string]$CertificateThumbprint = $env:BUTTONPOINT_WINDOWS_SIGN_THUMBPRINT,
    [string]$PfxPath = $env:BUTTONPOINT_WINDOWS_SIGN_PFX,
    [string]$PfxPasswordEnvironment = 'BUTTONPOINT_WINDOWS_PFX_PASSWORD',
    [string]$TimestampUrl = 'http://timestamp.digicert.com',
    [string]$SignToolPath,
    [switch]$Sign
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Resolve-SignTool([string]$Explicit) {
    if ($Explicit) {
        $item = Get-Item -LiteralPath $Explicit -Force
        if ($item.PSIsContainer -or $item.Name -ine 'signtool.exe') { throw 'SignToolPath must point to signtool.exe.' }
        return $item.FullName
    }
    $command = Get-Command signtool.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($command) { return $command.Source }
    $kits = Join-Path ${env:ProgramFiles(x86)} 'Windows Kits\10\bin'
    if (Test-Path -LiteralPath $kits) {
        $found = Get-ChildItem -LiteralPath $kits -Directory | Sort-Object Name -Descending |
            ForEach-Object { Join-Path $_.FullName 'x64\signtool.exe' } |
            Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
        if ($found) { return $found }
    }
    throw 'signtool.exe was not found. Install the Windows SDK signing tools or pass -SignToolPath.'
}

$installer = Get-Item -LiteralPath $InstallerPath -Force
if ($installer.PSIsContainer -or $installer.Name -notmatch '^ButtonPointSetup-(?<version>[0-9][A-Za-z0-9.\-]*)-unsigned\.exe$') {
    throw 'InstallerPath must be a ButtonPointSetup-<version>-unsigned.exe produced by build-buttonpoint-installer.ps1.'
}
$version = $Matches['version']
if ((Get-AuthenticodeSignature -LiteralPath $installer.FullName).Status -ne 'NotSigned') {
    throw 'The input installer must be unsigned.'
}
$receiptPath = Join-Path $installer.DirectoryName 'buttonpoint-installer.json'
if (-not (Test-Path -LiteralPath $receiptPath)) { throw 'buttonpoint-installer.json is missing next to the installer.' }
$installerReceipt = Get-Content -LiteralPath $receiptPath -Raw | ConvertFrom-Json
$installerHash = (Get-FileHash -LiteralPath $installer.FullName -Algorithm SHA256).Hash
if ($installerReceipt.sha256 -ine $installerHash) { throw 'The installer does not match its build receipt SHA-256.' }
if ($installerReceipt.version -ne $version) { throw 'The installer version does not match its build receipt.' }

$inputs = @($installer)
foreach ($extra in $AdditionalFiles) {
    $item = Get-Item -LiteralPath $extra -Force
    if ($item.PSIsContainer -or $item.Extension -ine '.exe') { throw "AdditionalFiles entries must be .exe files: $extra" }
    if ((Get-AuthenticodeSignature -LiteralPath $item.FullName).Status -ne 'NotSigned') { throw "Additional file must be unsigned: $extra" }
    $inputs += $item
}

if (-not $OutputDirectory) { $OutputDirectory = Join-Path $installer.DirectoryName 'signed' }

$useThumbprint = -not [string]::IsNullOrWhiteSpace($CertificateThumbprint)
$usePfx = -not [string]::IsNullOrWhiteSpace($PfxPath)
if ($useThumbprint -and $usePfx) { throw 'Choose either a certificate thumbprint or a PFX file, not both.' }
if (-not $useThumbprint -and -not $usePfx) { throw 'Provide -CertificateThumbprint or -PfxPath (or the matching BUTTONPOINT_WINDOWS_SIGN_* environment variable).' }
if ($useThumbprint) {
    $CertificateThumbprint = ($CertificateThumbprint -replace '\s', '').ToUpperInvariant()
    if ($CertificateThumbprint -notmatch '^[0-9A-F]{40}$') { throw 'CertificateThumbprint must be a 40-character SHA-1 thumbprint.' }
}
if ($usePfx) {
    $pfx = Get-Item -LiteralPath $PfxPath -Force
    $repoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..\..\..')).Path
    if ($pfx.FullName.StartsWith($repoRoot + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Keep the PFX file outside the repository.'
    }
}

$plan = foreach ($item in $inputs) {
    $name = if ($item.FullName -eq $installer.FullName) { "ButtonPointSetup-$version-signed.exe" } else { $item.Name }
    [ordered]@{ source = $item.FullName; signed_name = $name; unsigned_sha256 = (Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash }
}

if (-not $Sign) {
    Write-Host "Signing preflight passed for ButtonPoint $version. Pass -Sign to create signed copies in $OutputDirectory."
    $plan | ForEach-Object { Write-Host ("  {0} -> {1}" -f $_['source'], $_['signed_name']) }
    return
}

$signtool = Resolve-SignTool $SignToolPath
New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
$results = @()
foreach ($entry in $plan) {
    $target = Join-Path $OutputDirectory $entry['signed_name']
    if (Test-Path -LiteralPath $target) { throw "Refusing to overwrite an existing signed copy: $target" }
    Copy-Item -LiteralPath $entry['source'] -Destination $target
    if ($useThumbprint) {
        & $signtool sign /sha1 $CertificateThumbprint /fd SHA256 /td SHA256 /tr $TimestampUrl $target
    } else {
        $password = [Environment]::GetEnvironmentVariable($PfxPasswordEnvironment)
        if ([string]::IsNullOrEmpty($password)) { throw "Environment variable $PfxPasswordEnvironment is not set." }
        & $signtool sign /f $pfx.FullName /p $password /fd SHA256 /td SHA256 /tr $TimestampUrl $target
        $password = $null
    }
    if ($LASTEXITCODE -ne 0) { throw "signtool sign failed for $target (exit $LASTEXITCODE)." }
    & $signtool verify /pa /all $target
    if ($LASTEXITCODE -ne 0) { throw "signtool verify failed for $target (exit $LASTEXITCODE)." }
    $signature = Get-AuthenticodeSignature -LiteralPath $target
    if ($signature.Status -ne 'Valid') { throw "Signed copy is not valid: $target ($($signature.Status))." }
    $results += [ordered]@{
        source = $entry['source']
        unsigned_sha256 = $entry['unsigned_sha256']
        signed_file = $entry['signed_name']
        signed_sha256 = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash
        signature_status = [string]$signature.Status
        signer_subject = [string]$signature.SignerCertificate.Subject
        signer_thumbprint = [string]$signature.SignerCertificate.Thumbprint
        timestamp_subject = if ($signature.TimeStamperCertificate) { [string]$signature.TimeStamperCertificate.Subject } else { $null }
    }
}

$receipt = [ordered]@{
    source_commit = $installerReceipt.source_commit
    source_tree = $installerReceipt.source_tree
    version = $version
    signing = 'authenticode'
    digest = 'SHA256'
    timestamp_url = $TimestampUrl
    installer_receipt_sha256 = (Get-FileHash -LiteralPath $receiptPath -Algorithm SHA256).Hash
    files = $results
} | ConvertTo-Json -Depth 4
[IO.File]::WriteAllText((Join-Path $OutputDirectory 'buttonpoint-signing.json'), $receipt + [Environment]::NewLine, [Text.UTF8Encoding]::new($false))
Write-Host "Signed ButtonPoint $version copies and receipt: $OutputDirectory"
