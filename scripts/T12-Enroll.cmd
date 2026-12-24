@echo off
setlocal
title AQS T12 - A02 Local Enrollment
cd /d "%~dp0.." || exit /b 2
set "LAB_OFFLINE=1"
set "AQS_PROFILE=LAB_OFFLINE"
set "PYTHONUTF8=1"
echo AQS T12 - Local enrollment only. No model access, no payments.
echo Checking the local account and isolated Docker services...
"%USERPROFILE%\.conda\envs\p311\python.exe" -I -B scripts\t12_enroll.py bind
set "result=%errorlevel%"
if "%result%"=="0" (
    echo Local enrollment verified. Model calls remain disabled.
) else (
    echo Enrollment did not finish. Do not delete any records. Contact the operator.
)
pause
exit /b %result%
