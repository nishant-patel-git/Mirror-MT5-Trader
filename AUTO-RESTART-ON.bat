@echo off
REM  MT5-Trader - start the desk by itself whenever you sign in to
REM  Windows (after a restart, a Windows update, a power cut).
REM
REM  It puts a small file in YOUR Startup folder that runs
REM  START-TRADING.bat - the same start as a double-click: the
REM  connection check and the safety tests first, and every ladder
REM  with LIVE OFF, as after any restart. No administrator rights,
REM  nothing outside your own account.
REM  AUTO-RESTART-OFF.bat takes it away again.
REM
REM  The MT5 terminals are separate: the engine opens and signs in the
REM  ones whose folder is set in config.json, and waits for the others.
REM
REM  Plain ASCII on purpose, like START-TRADING.bat.

setlocal
cd /d "%~dp0"
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "ENTRY=%STARTUP%\MT5-Trader.cmd"
if not exist "%STARTUP%" (
  echo   [X] Windows has no Startup folder at:
  echo       %STARTUP%
  echo       Nothing was changed.
  pause
  exit /b 1
)
(
  echo @echo off
  echo REM Written by AUTO-RESTART-ON.bat - AUTO-RESTART-OFF.bat removes it.
  echo cd /d "%~dp0"
  echo start "MT5-Trader" "%~dp0START-TRADING.bat"
) > "%ENTRY%"
if errorlevel 1 (
  echo   [X] Could not write %ENTRY% - nothing was changed.
  pause
  exit /b 1
)
echo.
echo   Auto restart is ON. MT5-Trader will start by itself when you sign
echo   in to Windows, from:
echo       %~dp0
echo.
echo   If the desk stops unexpectedly while running, its window starts
echo   it again within 15 seconds. Closing the window stops it.
echo   Every ladder comes back with LIVE OFF - switch it on yourself.
echo   To turn this off: AUTO-RESTART-OFF.bat
echo.
pause
