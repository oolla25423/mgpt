@echo off
cd /d "%~dp0"
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "OPENBLAS_NUM_THREADS=1"
set "OMP_NUM_THREADS=2"
set "RAG_PY="
if exist ".venv\Scripts\python.exe" set "RAG_PY=.venv\Scripts\python.exe"
if defined RAG_PY goto ready
py -3 -c "import sys; sys.exit(int(sys.version_info[:2] < (3,10)))" >nul 2>nul
if not errorlevel 1 set "RAG_PY=py -3"
if defined RAG_PY goto ready
python -c "import sys; sys.exit(int(sys.version_info[:2] < (3,10)))" >nul 2>nul
if not errorlevel 1 set "RAG_PY=python"
if not defined RAG_PY (
  echo Install Python 3.11 or 3.12 x64 from https://www.python.org/downloads/windows/
  echo Select Add Python to PATH and run this file again.
  pause
  exit /b 1
)
:ready
%RAG_PY% -c "import sqlite3; sqlite3.connect(':memory:').execute('create virtual table t using fts5(x)')"
if errorlevel 1 (
  echo This Python installation needs SQLite FTS5. Install the official Python 3.12 x64 build.
  pause
  exit /b 1
)
exit /b 0
