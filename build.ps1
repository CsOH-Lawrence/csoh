# 构建独立 csoh.exe（--onedir 模式，免解压瞬开，直接嵌入多尺寸 csoh.ico）
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

pyinstaller `
    --noconfirm `
    --clean `
    --onedir `
    --windowed `
    --name csoh `
    --icon "assets\csoh.ico" `
    --add-data "assets;assets" `
    --exclude-module numpy `
    --exclude-module scipy `
    --exclude-module pandas `
    --exclude-module matplotlib `
    --exclude-module pytest `
    --exclude-module IPython `
    --exclude-module rich `
    --exclude-module pygments `
    explorer.py

Write-Output "BUILD_OK: $root\dist\csoh\csoh.exe"
