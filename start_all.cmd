@echo off
setlocal
cd /d "%~dp0"
call "%~dp0start_translator.cmd"
call "%~dp0start_ocr.cmd"
