@echo off
set PATH=D:\ModelHub\tools\node;%USERPROFILE%\.cargo\bin;%PATH%
cd /d D:\ModelHub\modelhub-tauri
call npm.cmd install --registry=https://registry.npmmirror.com > D:\ModelHub\tauri-build.log 2>&1
echo NPM_EXIT=%ERRORLEVEL% >> D:\ModelHub\tauri-build.log
call "C:\BuildTools\VC\Auxiliary\Build\vcvars64.bat" >> D:\ModelHub\tauri-build.log 2>&1
call npm.cmd run build >> D:\ModelHub\tauri-build.log 2>&1
echo BUILD_EXIT=%ERRORLEVEL% >> D:\ModelHub\tauri-build.log
