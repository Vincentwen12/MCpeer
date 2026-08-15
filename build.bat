@echo off
rem ============================================================================
rem MCPeer 构建脚本（Windows 命令提示符）
rem 用法： build.bat
rem 输出： dist\MCPeer.exe（单文件，约 12~20MB）
rem 依赖： Python 3.10+ 与 PyInstaller（pip install pyinstaller）
rem ============================================================================
cd /d %~dp0

echo ==^> 生成图标
python tools\make_icon.py
if errorlevel 1 goto :err

echo ==^> 清理旧构建
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist

echo ==^> PyInstaller 打包（单文件）
python -m PyInstaller --noconfirm --clean --onefile --noconsole --name MCPeer --icon assets\icon.ico entry.py
if errorlevel 1 goto :err

if exist dist\MCPeer.exe (
    echo ==^> 构建完成：dist\MCPeer.exe
) else (
    echo ==^> 构建失败：未找到 dist\MCPeer.exe
    exit /b 1
)
exit /b 0

:err
echo ==^> 构建失败
exit /b 1
