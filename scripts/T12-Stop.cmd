@echo off
setlocal
title AQS T12 - A02 Stop
cd /d "%~dp0.." || exit /b 2
set "LAB_OFFLINE="
set "AQS_PROFILE=CONTROLLED_HOST"
echo AQS T12 - Emergency stop. No new request.
"%USERPROFILE%\.conda\envs\p311\python.exe" -I -B scripts\t12_operator.py stop
set "result=%errorlevel%"
if not "%result%"=="0" echo Operation incomplete. Do not retry. Keep all records for the operator.
pause
exit /b %result%
