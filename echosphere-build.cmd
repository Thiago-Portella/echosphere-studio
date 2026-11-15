@echo off
setlocal
cd /d "%~dp0"
"C:\Python314\python.exe" "%~dp0build_exe.py" %*
exit /b %ERRORLEVEL%
