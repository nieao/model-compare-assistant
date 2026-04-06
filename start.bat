@echo off
setlocal enabledelayedexpansion
title Dual Model Teaching Assistant - Startup

echo.
echo   ========================================
echo     Dual Model Teaching Assistant
echo     Gemma 4 vs Qwen 3.5 vs Claude
echo   ========================================
echo.

set "SCRIPT_DIR=%~dp0"

:: 1. Check and clean port 8100
echo [1/4] Checking port 8100...
for /f "tokens=5" %%a in ('netstat -ano 2^>nul ^| findstr ":8100 " ^| findstr "LISTENING"') do (
    echo   Port 8100 in use ^(PID: %%a^), killing...
    taskkill /F /PID %%a >nul 2>&1
)
echo   Port check done
echo.

:: 2. Check Ollama
echo [2/4] Checking Ollama service...
curl -s http://localhost:11434/api/tags >nul 2>&1
if errorlevel 1 (
    echo   WARNING: Ollama is not running!
    echo   Please start Ollama first, then retry.
    pause
    exit /b 1
)
echo   Ollama OK
echo.

:: 3. Check dependencies
echo [3/4] Checking Python dependencies...
pip show flask >nul 2>&1
if errorlevel 1 (
    echo   Installing Flask...
    pip install flask flask-cors
    if errorlevel 1 (
        echo   ERROR: Failed to install dependencies
        pause
        exit /b 1
    )
)
echo   Dependencies OK
echo.

:: 4. Start server
echo [4/4] Starting Teaching Assistant server...
cd /d "%SCRIPT_DIR%"
start "Teaching Assistant" cmd /k "python app.py"
timeout /t 3 /nobreak >nul
echo   Server started
echo.

echo   ========================================
echo     Startup complete!
echo     Main UI:  http://localhost:8100
echo     API:      http://localhost:8100/health
echo   ========================================
echo.

:: Auto open browser
echo Opening browser...
timeout /t 2 /nobreak >nul
start "" "http://localhost:8100"

echo Press any key to close this window...
pause >nul

endlocal
