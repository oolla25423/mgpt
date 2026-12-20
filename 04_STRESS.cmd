@echo off
setlocal
cd /d "%~dp0MGTU_RAG"
call runtime.cmd
if errorlevel 1 exit /b 1
%RAG_PY% -X utf8 -m tests.simulate4 10000 --auto-batch
set "RC=%errorlevel%"
if not "%RC%"=="0" echo Stopped. See diagnostics above.
pause
exit /b %RC%
