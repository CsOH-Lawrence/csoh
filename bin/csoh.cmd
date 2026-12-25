@echo off
setlocal
chcp 65001 >nul
if /I "%~1"=="--ui" (
    start "" pythonw "%~dp0..\myshell.py" %*
    exit /b 0
)
if /I "%~1"=="--gui" (
    start "" pythonw "%~dp0..\myshell.py" %*
    exit /b 0
)
title csoh
python "%~dp0..\myshell.py" %*
if errorlevel 1 pause
exit /b %ERRORLEVEL%
