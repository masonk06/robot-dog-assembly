@echo off
setlocal
cd /d "%~dp0"
title Luca IMU - supported calibration and live tilt
set "python=.venv\Scripts\python.exe"
if not exist "%python%" set "python=python"
"%python%" -u hardware\imu\pi_tilt.py
pause
