# =============================================================================
# MCPeer 构建脚本（Windows PowerShell）
# 用法：  powershell -ExecutionPolicy Bypass -File build.ps1
# 输出：  dist/MCPeer.exe（单文件，约 12~20MB）
# 依赖：  Python 3.10+ 与 PyInstaller（pip install pyinstaller）
# =============================================================================
param([switch]$KeepConsole)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

Write-Host "==> 生成图标" -ForegroundColor Cyan
python tools\make_icon.py

Write-Host "==> 清理旧构建" -ForegroundColor Cyan
Remove-Item -Recurse -Force build, dist -ErrorAction SilentlyContinue

Write-Host "==> PyInstaller 打包（单文件）" -ForegroundColor Cyan
$args = @("--noconfirm", "--clean", "--onefile", "--name", "MCPeer",
          "--icon", "assets\icon.ico")
if (-not $KeepConsole) { $args += "--noconsole" }
python -m PyInstaller @args entry.py

$exe = Join-Path $root "dist\MCPeer.exe"
if (Test-Path $exe) {
    $size = (Get-Item $exe).Length / 1MB
    Write-Host "==> 构建完成：$exe（$([math]::Round($size,1)) MB）" -ForegroundColor Green
} else {
    Write-Error "构建失败：未找到 dist\MCPeer.exe"
}
