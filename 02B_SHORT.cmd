@echo off
setlocal
cd /d "%~dp0MGTU_RAG"
call runtime.cmd
if errorlevel 1 exit /b 1
echo Use only questions and documents cleared for Dot. See DOT.md.
%RAG_PY% -X utf8 launch4.py short
set "RC=%errorlevel%"
if not "%RC%"=="0" echo Stopped. See diagnostics above.
pause
exit /b %RC%
