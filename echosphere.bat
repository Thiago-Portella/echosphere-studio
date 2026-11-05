@echo off
cd /d "%~dp0"
if /I "%~1"=="--debug" (
    set ECHOSPHERE_DEBUG=1
    start "" "%~dp0EchosphereStudio.exe" --debug
) else if /I "%~1"=="-d" (
    set ECHOSPHERE_DEBUG=1
    start "" "%~dp0EchosphereStudio.exe" --debug
) else if /I "%~1"=="--modo-debug" (
    set ECHOSPHERE_DEBUG=1
    start "" "%~dp0EchosphereStudio.exe" --debug
) else (
    start "" "%~dp0EchosphereStudio.exe" %*
)
