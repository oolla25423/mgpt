@echo off
setlocal
cd /d "%~dp0"
call runtime.cmd
if errorlevel 1 exit /b 1
%RAG_PY% -m unittest discover -s tests -v
pause
