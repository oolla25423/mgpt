@echo off
setlocal
cd /d "%~dp0"
call runtime.cmd
if errorlevel 1 exit /b 1
%RAG_PY% app.py --demo --port 8751
pause
