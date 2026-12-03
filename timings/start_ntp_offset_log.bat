@echo off
title NTP offset logger - close this window to stop
rem Keep this file in the same folder as ntp_offset_log.ps1 (for example C:\NINA_timing).
where ntpq >nul 2>&1 || echo WARNING: ntpq was not found on the PATH. The logger needs it.
echo.
echo Logging the NTP offset once a minute to C:\Users\CAS\moeller-code\timings\ntp_offsets.csv
echo Close this window or press Ctrl+C to stop.
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0ntp_offset_log.ps1"
echo.
echo The logger has stopped.
pause
