@echo off
setlocal
title AQS T12 - A02 Verify
cd /d "%~dp0.." || exit /b 2
set "LAB_OFFLINE="
set "AQS_PROFILE=CONTROLLED_HOST"
echo AQS T12 - One synthetic A02 request. No payment until personal confirmation.
"%USERPROFILE%\.conda\envs\p311\python.exe" -I -B scripts\t12_operator.py run
set "result=%errorlevel%"
if not "%result%"=="0" echo Operation incomplete. Do not retry. Keep all records for the operator.
pause
exit /b %result%
