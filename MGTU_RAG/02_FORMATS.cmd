@echo off
setlocal
cd /d "%~dp0"
call runtime.cmd
if errorlevel 1 exit /b 1
echo Install optional packages for PDF and faster vector search in .venv
if exist ".venv\Scripts\python.exe" goto install
%RAG_PY% -m venv .venv
if errorlevel 1 goto failed
:install
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto failed
echo Done. Restart 01_START.cmd
pause
exit /b 0
:failed
echo Could not install optional packages. See README.md
pause
exit /b 1
