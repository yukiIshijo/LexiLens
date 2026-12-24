@echo off
setlocal
cd /d "%~dp0"
set "PYTHON=python"
where py >nul 2>nul && set "PYTHON=py -3"
if not exist ".venv\Scripts\python.exe" (
  echo [LexiLens] Creating the virtual environment...
  %PYTHON% -m venv .venv
  if errorlevel 1 goto :error
)
".venv\Scripts\python.exe" -c "import PySide6, rapidocr, onnxruntime, PIL, requests" >nul 2>nul
if errorlevel 1 (
  echo [LexiLens] Installing dependencies. This needs an Internet connection...
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
  if errorlevel 1 goto :error
)
echo [LexiLens] Ready. Run start_translator.cmd or start_ocr.cmd.
exit /b 0
:error
echo [LexiLens] Installation failed. Check Python 3.10+ and your network connection.
pause
exit /b 1
