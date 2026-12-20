@echo off
cd /d "%~dp0"
node mgtu-crawler.mjs report
if exist data\export\report.json explorer "%~dp0data\export"
pause
