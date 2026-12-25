@echo off
setlocal
title AQS T12 - A02 Result
cd /d "%~dp0.." || exit /b 2
set "LAB_OFFLINE=1"
set "AQS_PROFILE=LAB_OFFLINE"
"%USERPROFILE%\.conda\envs\p311\python.exe" -I -B scripts\t12_operator.py report
set "result=%errorlevel%"
pause
exit /b %result%
