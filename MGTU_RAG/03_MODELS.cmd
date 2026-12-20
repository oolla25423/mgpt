@echo off
setlocal
cd /d "%~dp0"
ollama list
if errorlevel 1 (
  echo Install and start Ollama https://ollama.com/download/windows
  pause
  exit /b 1
)
echo If using your own models, press N to skip downloads.
choice /C YN /M "Download qwen3-embedding:0.6b and qwen3.5:4b"
if errorlevel 2 goto end
ollama pull qwen3-embedding:0.6b
if errorlevel 1 goto failed
ollama pull qwen3.5:4b
if errorlevel 1 goto failed
choice /C YN /M "Also download qwen3.5:9b"
if errorlevel 2 goto end
ollama pull qwen3.5:9b
if errorlevel 1 goto failed
:end
ollama list
pause
exit /b 0
:failed
echo Model download failed. Check free disk, network and local Ollama.
pause
exit /b 1
