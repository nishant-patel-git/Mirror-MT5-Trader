@echo off
REM  MT5-Trader - stop starting the desk at Windows sign-in. Removes
REM  only the file AUTO-RESTART-ON.bat wrote; the desk itself is
REM  untouched.

setlocal
set "ENTRY=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\MT5-Trader.cmd"
if exist "%ENTRY%" (
  del "%ENTRY%"
  echo.
  echo   Auto restart is OFF. MT5-Trader will not start at sign-in.
) else (
  echo.
  echo   Auto restart was already off - nothing to remove.
)
echo.
pause
