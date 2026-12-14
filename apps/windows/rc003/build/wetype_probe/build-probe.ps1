param([string]$OutDir=(Join-Path $PSScriptRoot '..\..\.build\wetype_probe'))
$ErrorActionPreference='Stop'
$target=New-Item -ItemType Directory -Force -Path $OutDir
$compiler=Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
& $compiler /nologo /target:exe /platform:x64 /optimize+ "/out:$($target.FullName)\WeTypeMicProbe.exe" (Join-Path $PSScriptRoot 'AudioProbe.cs') (Join-Path $PSScriptRoot 'Profiles.cs') (Join-Path $PSScriptRoot 'MicBridge.cs')
if($LASTEXITCODE -ne 0){throw 'WeType microphone probe build failed'}
