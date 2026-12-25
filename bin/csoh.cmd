@echo off
setlocal
chcp 65001 >nul
if /I "%~1"=="--ui" goto :launch_ui
if /I "%~1"=="--gui" goto :launch_ui
title csoh
python "%~dp0..\myshell.py" %*
if errorlevel 1 pause
exit /b %ERRORLEVEL%

:launch_ui
if exist "%~dp0..\dist\csoh\csoh.exe" (
    start "" "%~dp0..\dist\csoh\csoh.exe" %2 %3 %4 %5 %6 %7 %8 %9
) else (
    start "" pythonw "%~dp0..\myshell.py" %*
)
exit /b 0
