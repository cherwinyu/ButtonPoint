#requires -Version 5.1
<#
.SYNOPSIS
    Windows packaging notes for the private mouse-control build.

.DESCRIPTION
    This recipe does not download or bundle mousemaster.exe. Mousemaster's
    repository does not state a license for the program itself.

    It also does not run the upstream Inno Setup installer. That installer
    still writes to %LOCALAPPDATA%\MoteDeck and would replace an official
    installation. Build from a separate clone and run the result from that
    clone. The private process uses %LOCALAPPDATA%\ClickPilot
    for configuration and a separate startup value.

    This file was not executed on the Linux development VM.
#>

$ErrorActionPreference = "Stop"

if ($env:OS -ne "Windows_NT") {
    throw "This recipe only runs on Windows. It was not executed while developing on Linux."
}

$official = Join-Path $env:LOCALAPPDATA "MoteDeck"
if (Test-Path -LiteralPath $official) {
    Write-Warning "官方程序目录已存在：$official。本脚本不会向该目录复制或安装。"
}

$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Write-Host "本脚本只打印说明。它不编译，也不把文件写入 %LOCALAPPDATA%\MoteDeck。"
Write-Host "源码运行（不会写入官方 RemoteMic 配置）："
Write-Host "  py -3.12 -m venv .venv"
Write-Host "  .\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt"
Write-Host "  .\.venv\Scripts\python.exe -m unittest tests.test_mouse_control tests.test_private_profile"
Write-Host "  .\.venv\Scripts\python.exe -m motedeck"

if ($args -contains "-Build") {
    throw @"
拒绝 -Build。build-candidate.ps1 会调用 installer\RemoteMicRC003Setup.iss，
安装目录是 %LOCALAPPDATA%\MoteDeck，可能覆盖正在使用的官方程序。
本脚本不编译、不调用官方安装脚本，也不下载 Mousemaster。
"@
}
Write-Host "未调用编译，也未调用官方 Inno 安装脚本。"
