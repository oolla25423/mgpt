@echo off
cd /d "%~dp0"
node -e "require('node:sqlite')" >nul 2>nul
if errorlevel 1 (
  echo Node.js 24 LTS with node:sqlite is required.
  echo Ask Codex to locate its existing Node runtime, or install Node.js from nodejs.org and reopen.
  pause
  exit /b 1
)
node mgtu-crawler.mjs crawl
pause
