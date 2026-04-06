@echo off
setlocal enabledelayedexpansion
title Dual Model Teaching Assistant - Stop

echo.
echo   ========================================
echo     Stopping Teaching Assistant
echo   ========================================
echo.

echo Stopping server (port 8100)...
for /f "tokens=5" %%a in ('netstat -ano 2^>nul ^| findstr ":8100 " ^| findstr "LISTENING"') do (
    taskkill /F /PID %%a >nul 2>&1
    echo   Killed PID %%a
)

echo.
echo   Service stopped.
echo.
pause

endlocal
