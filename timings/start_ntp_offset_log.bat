@echo off
title NTP offset logger - close this window to stop
rem Keep this file in the same folder as ntp_offset_log.ps1.
rem Adds the Meinberg NTP folder to PATH for this window only, so ntpq is found.
set "PATH=%PATH%;C:\Program Files\NTP\bin"
where ntpq >nul 2>&1 || echo WARNING: ntpq was not found. Edit the PATH line in this file to your NTP bin folder.
echo.
echo Logging the NTP offset once a minute to C:\NINA_timing\ntp_offsets.csv
echo Close this window or press Ctrl+C to stop.
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0ntp_offset_log.ps1"
echo.
echo The logger has stopped.
pause
