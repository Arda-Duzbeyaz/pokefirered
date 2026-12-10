@echo off
setlocal
set /p TRAINER=Trainer name (1-7 characters):
if "%TRAINER%"=="" set TRAINER=PLAYER
set /p GDBPORT=mGBA GDB port [2345]:
if "%GDBPORT%"=="" set GDBPORT=2345
set /p WORLDHOST=World server address [127.0.0.1]:
if "%WORLDHOST%"=="" set WORLDHOST=127.0.0.1
set /p GENDER=Avatar gender, 0 male / 1 female [0]:
if "%GENDER%"=="" set GENDER=0
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-bridge.ps1" -TrainerName "%TRAINER%" -GdbPort "%GDBPORT%" -WorldHost "%WORLDHOST%" -Gender "%GENDER%"
echo.
echo FireRed multiplayer bridge stopped.
pause
