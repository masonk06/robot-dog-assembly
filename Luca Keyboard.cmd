@echo off
setlocal
cd /d "%~dp0"
set "pi=masonkmarsden@luca.local"
set "installed="
set "python=.venv\Scripts\python.exe"
if not exist "%python%" set "python=python"
:menu
echo.
echo Luca keyboard   W forward   S back   A left   D right
echo 1  Preview on this PC
echo 2  Preview the 38 mm experimental gait over SSH
echo 3  Preview over SSH with saved Pi limits
echo 4  Supported hardware test - W/S 16 mm, 4-second cycle
echo 5  Preview high step - W/S 36 mm stroke, 15 mm lift
echo 6  Supported high step - W/S 36 mm stroke, 15 mm lift
echo 7  Upload and verify high step on the Pi without motion
if defined installed echo Options 5 and 6 are using the uploaded worker.
echo Q  Quit
choice /c 1234567Q /n /m "Select 1-7 or Q: "
if not errorlevel 1 exit /b 1
if errorlevel 8 exit /b 0
if errorlevel 7 goto upload
set "stroke=16"
set "mode="
if errorlevel 6 goto highstep
if errorlevel 5 goto highpreview
if errorlevel 4 goto supported
if errorlevel 3 goto remote
if errorlevel 2 goto experimental
"%python%" hardware\keyboard_crawl.py --local-preview
goto menu
:experimental
"%python%" hardware\keyboard_crawl.py --pi %pi% --stroke-mm 38
goto menu
:remote
"%python%" hardware\keyboard_crawl.py --pi %pi%
goto menu
:highpreview
"%python%" hardware\keyboard_crawl.py --pi %pi% --stroke-mm 36 %installed%
goto menu
:upload
"%python%" hardware\keyboard_crawl.py --pi %pi% --upload
if errorlevel 1 (
  echo Upload failed. Check the error above before retrying.
  goto menu
)
set "installed=--installed"
goto menu
:highstep
set "stroke=36"
set "mode=%installed%"
:supported
echo Secure Luca with feet clear and the physical cutoff within reach.
echo Verify all 12 directions and limits, guarded firmware and an idle USB port.
echo Stop the ROS bridge. Confirm the Pi preview passed.
choice /c NY /n /m "Checks complete and ready for powered movement? [N/Y] "
if errorlevel 3 exit /b 1
if not errorlevel 2 goto menu
"%python%" hardware\keyboard_crawl.py --pi %pi% --supported --stroke-mm %stroke% %mode%
goto menu
