@echo off
set PATH=D:\ModelHub\tools\node;%USERPROFILE%\.cargo\bin;%PATH%
cd /d D:\ModelHub\modelhub-tauri
call "C:\BuildTools\VC\Auxiliary\Build\vcvars64.bat" >nul 2>&1
echo VCVARS_DONE
call npm.cmd run build
echo BUILD_EXIT=%ERRORLEVEL%
