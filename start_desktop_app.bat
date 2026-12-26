@echo off
title VidaPilot - Desktop Companion
cd /d "%~dp0"
where pythonw >nul 2>&1 && (
    start "" pythonw "%~dp0desktop_app\main.py" %*
    exit /b 0
)
python "%~dp0desktop_app\main.py" %*
if errorlevel 1 (
    echo.
    echo Desktop app exited with an error. Press any key to close.
    pause >nul
)
